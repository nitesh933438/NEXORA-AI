"""Bounded async runtime, thread-pool offloading, stream cancellation, and shutdown
management for NEXORA AI (Phase 1D).

Uses only Python standard library primitives so it works identically under live
FastAPI/Uvicorn ASGI execution and isolated unittest suites.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
import uuid
import weakref
from typing import Any, AsyncGenerator, Callable, Iterable, Optional

logger = logging.getLogger("nexora.async_runtime")


def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def _bounded_env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


DEFAULT_IO_WORKERS = _bounded_env_int("NEXORA_IO_WORKERS", 16, 2, 64)
DEFAULT_STREAM_WORKERS = _bounded_env_int("NEXORA_STREAM_WORKERS", 12, 2, 64)
DEFAULT_MAX_CONCURRENT_STREAMS = _bounded_env_int("NEXORA_MAX_CONCURRENT_STREAMS", 12, 1, 64)
DEFAULT_MAX_QUEUED_STREAMS = _bounded_env_int("NEXORA_MAX_QUEUED_STREAMS", 24, 0, 128)
DEFAULT_STREAM_ACQUIRE_TIMEOUT = _bounded_env_float("NEXORA_STREAM_ACQUIRE_TIMEOUT", 2.0, 0.05, 60.0)
DEFAULT_GEMINI_CHUNK_TIMEOUT = _bounded_env_float("NEXORA_GEMINI_CHUNK_TIMEOUT_SECONDS", 60.0, 0.05, 300.0)
DEFAULT_GEMINI_TURN_TIMEOUT = _bounded_env_float("NEXORA_GEMINI_TURN_TIMEOUT_SECONDS", 120.0, 0.1, 600.0)
DEFAULT_RESEARCH_TIMEOUT = _bounded_env_float("NEXORA_RESEARCH_TIMEOUT_SECONDS", 45.0, 0.05, 300.0)
DEFAULT_TOOL_EXECUTION_TIMEOUT = _bounded_env_float("NEXORA_TOOL_EXECUTION_TIMEOUT_SECONDS", 12.0, 0.05, 120.0)
DEFAULT_DISCONNECT_POLL_INTERVAL = _bounded_env_float("NEXORA_DISCONNECT_POLL_INTERVAL", 0.08, 0.01, 2.0)

CLIENT_GONE_REASONS = frozenset({"client_disconnected", "server_shutdown", "client_cancelled"})


class StreamCancelledError(Exception):
    """Raised when an active stream or blocking task is cancelled due to disconnect or shutdown."""


class StreamBusyError(RuntimeError):
    """Raised when concurrent stream capacity and queue limits are exceeded."""


def _safe_close(obj: Any) -> None:
    """Best-effort resource close without raising across thread boundaries."""
    if obj is None:
        return
    close_fn = getattr(obj, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


async def _safe_is_disconnected(request: Any) -> bool:
    """Safely check FastAPI/Starlette or mock Request disconnect status."""
    if request is None:
        return False
    checker = getattr(request, "is_disconnected", None)
    if not callable(checker):
        return False
    try:
        result = checker()
        if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
            return bool(await result)
        return bool(result)
    except Exception:
        return False


class StreamSession:
    """Tracks cooperative cancellation, client disconnect, and closable resources for a stream."""

    def __init__(
        self,
        manager: "AsyncRuntimeManager",
        kind: str = "chat_stream",
        request: Any = None,
    ) -> None:
        self.session_id = str(uuid.uuid4())
        self.kind = kind
        self._manager = manager
        self.request = request
        self.cancel_event = threading.Event()
        self.cancel_reason: Optional[str] = None
        self._lock = threading.Lock()
        self._closables: list[Any] = []
        self._closed = False

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set() or self._manager.is_shutting_down()

    def client_gone(self) -> bool:
        return (
            self._manager.is_shutting_down()
            or self.cancel_reason in CLIENT_GONE_REASONS
        )

    def register_closable(self, obj: Any) -> None:
        if obj is None:
            return
        with self._lock:
            if self._closed or self.cancel_event.is_set():
                _safe_close(obj)
                return
            if obj not in self._closables:
                self._closables.append(obj)

    def unregister_closable(self, obj: Any) -> None:
        if obj is None:
            return
        with self._lock:
            if obj in self._closables:
                self._closables.remove(obj)

    async def check_disconnected(self) -> bool:
        if self.is_cancelled():
            if self._manager.is_shutting_down() and self.cancel_reason is None:
                self.cancel("server_shutdown")
            return True
        if await _safe_is_disconnected(self.request):
            self.cancel("client_disconnected")
            return True
        return False

    def cancel(self, reason: str = "cancelled") -> None:
        closables_to_close: list[Any] = []
        with self._lock:
            if self.cancel_reason is None:
                self.cancel_reason = reason
            self.cancel_event.set()
            closables_to_close = list(self._closables)
            self._closables.clear()
        for obj in closables_to_close:
            _safe_close(obj)

    def close(self) -> None:
        closables_to_close: list[Any] = []
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self.cancel_reason is None:
                self.cancel_reason = "finished"
            self.cancel_event.set()
            closables_to_close = list(self._closables)
            self._closables.clear()
        for obj in closables_to_close:
            _safe_close(obj)
        self._manager._unregister_session(self)


import gc

DEFAULT_UNSTARTED_SLOT_TIMEOUT = _bounded_env_float("NEXORA_UNSTARTED_SLOT_TIMEOUT", 2.0, 0.02, 60.0)


class _LoopConcurrencyGate:
    """Per-event-loop bounded semaphore + bounded queue gate."""

    def __init__(self, loop: asyncio.AbstractEventLoop, max_concurrent: int, max_queued: int) -> None:
        self.loop = loop
        self.max_concurrent = max_concurrent
        self.max_queued = max_queued
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.waiting = 0


class StreamSlot:
    """Thread-safe, idempotent lease representing one active bounded stream concurrency slot."""

    def __init__(
        self,
        manager: "AsyncRuntimeManager",
        gate: _LoopConcurrencyGate,
        request: Any = None,
    ) -> None:
        self._manager = manager
        self._gate = gate
        self.request = request
        self.created_at = time.monotonic()
        self._lock = threading.Lock()
        self._released = False
        self._started = False
        self._abandoned_reason: Optional[str] = None
        self._bound_session: Optional[StreamSession] = None

    @property
    def is_released(self) -> bool:
        with self._lock:
            return self._released

    @property
    def started(self) -> bool:
        with self._lock:
            return self._started

    @property
    def abandoned_reason(self) -> Optional[str]:
        with self._lock:
            return self._abandoned_reason

    def mark_started(self) -> bool:
        """Mark that stream iteration has started. Returns False if slot was already released/abandoned."""
        with self._lock:
            if self._released:
                return False
            self._started = True
            return True

    def bind_session(self, session: Optional[StreamSession]) -> None:
        with self._lock:
            self._bound_session = session

    def abandon(self, reason: str = "response_abandoned") -> None:
        session_to_close: Optional[StreamSession] = None
        with self._lock:
            if self._released:
                return
            self._abandoned_reason = reason
            session_to_close = self._bound_session
        if session_to_close is not None:
            session_to_close.cancel(reason)
            session_to_close.close()
        self.release()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
            session_to_close = self._bound_session
            self._bound_session = None

        if session_to_close is not None:
            try:
                session_to_close.close()
            except Exception:
                pass

        self._manager._unregister_slot(self)
        self._manager._decrement_active_streams()
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        gate_loop = self._gate.loop
        try:
            if running_loop is gate_loop or gate_loop.is_closed() or not gate_loop.is_running():
                self._gate.semaphore.release()
            else:
                gate_loop.call_soon_threadsafe(self._gate.semaphore.release)
        except Exception:
            pass


def _finalize_stream_slot_and_session(
    slot: StreamSlot,
    session: Optional[StreamSession],
) -> None:
    """Finalizer callback invoked if a StreamingResponse / SlotBoundAsyncStream is garbage-collected unconsumed."""
    try:
        if session is not None:
            session.cancel("response_abandoned")
            session.close()
    except Exception:
        pass
    try:
        slot.release()
    except Exception:
        pass


class SlotBoundAsyncStream:
    """Async iterator wrapper binding a StreamingResponse body to a StreamSlot and optional StreamSession.

    Guarantees that `slot.release()` and `session.close()` execute exactly once even if:
    - Iteration never starts and `aclose()` or `close()` is called.
    - Iteration never starts and the `StreamingResponse` object is abandoned/garbage-collected.
    - Iteration completes normally (`StopAsyncIteration`).
    - Iteration raises an exception, times out, disconnects, or is cancelled.
    """

    def __init__(
        self,
        gen: AsyncGenerator[Any, None],
        slot: StreamSlot,
        session: Optional[StreamSession] = None,
    ) -> None:
        self._gen = gen
        self._slot = slot
        self._session = session
        self._closed = False
        self._iteration_entered = False
        self._lock = threading.Lock()
        self._slot.bind_session(session)
        self._finalizer = weakref.finalize(
            self,
            _finalize_stream_slot_and_session,
            slot,
            session,
        )

    def __aiter__(self) -> "SlotBoundAsyncStream":
        return self

    async def __anext__(self) -> Any:
        if self._closed or self._slot.is_released:
            self._cleanup_sync()
            raise StopAsyncIteration

        if not self._iteration_entered:
            if not self._slot.mark_started():
                self._cleanup_sync()
                raise StopAsyncIteration
            self._iteration_entered = True

        try:
            return await self._gen.__anext__()
        except StopAsyncIteration:
            await self.aclose()
            raise
        except BaseException:
            await self.aclose()
            raise

    def _cleanup_sync(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            if self._finalizer.alive:
                self._finalizer.detach()
        except Exception:
            pass
        try:
            if self._session is not None:
                self._session.close()
        finally:
            self._slot.release()

    def close(self) -> None:
        """Synchronous close hook for callers/tests dropping an unconsumed response."""
        self._cleanup_sync()

    async def aclose(self) -> None:
        """Async close hook invoked by ASGI servers (Starlette/Uvicorn) or callers."""
        try:
            if self._iteration_entered:
                aclose_fn = getattr(self._gen, "aclose", None)
                if callable(aclose_fn):
                    await aclose_fn()
            else:
                # Generator body was never entered; close coroutine frame if possible
                aclose_fn = getattr(self._gen, "aclose", None)
                if callable(aclose_fn):
                    try:
                        await aclose_fn()
                    except Exception:
                        pass
        finally:
            self._cleanup_sync()


class AsyncRuntimeManager:
    """Manages bounded worker pools, concurrency limits, active streams, and clean shutdown."""

    def __init__(
        self,
        io_workers: int = DEFAULT_IO_WORKERS,
        stream_workers: int = DEFAULT_STREAM_WORKERS,
        max_concurrent_streams: int = DEFAULT_MAX_CONCURRENT_STREAMS,
        max_queued_streams: int = DEFAULT_MAX_QUEUED_STREAMS,
        acquire_timeout: float = DEFAULT_STREAM_ACQUIRE_TIMEOUT,
        gemini_chunk_timeout: float = DEFAULT_GEMINI_CHUNK_TIMEOUT,
        gemini_turn_timeout: float = DEFAULT_GEMINI_TURN_TIMEOUT,
        research_timeout: float = DEFAULT_RESEARCH_TIMEOUT,
        tool_execution_timeout: float = DEFAULT_TOOL_EXECUTION_TIMEOUT,
        disconnect_poll_interval: float = DEFAULT_DISCONNECT_POLL_INTERVAL,
        unstarted_slot_timeout: float = DEFAULT_UNSTARTED_SLOT_TIMEOUT,
    ) -> None:
        self.io_workers = max(2, int(io_workers))
        self.stream_workers = max(2, int(stream_workers))
        self.max_concurrent_streams = max(1, int(max_concurrent_streams))
        self.max_queued_streams = max(0, int(max_queued_streams))
        self.acquire_timeout = max(0.01, float(acquire_timeout))
        self.gemini_chunk_timeout = max(0.02, float(gemini_chunk_timeout))
        self.gemini_turn_timeout = max(0.05, float(gemini_turn_timeout))
        self.research_timeout = max(0.02, float(research_timeout))
        self.tool_execution_timeout = max(0.05, float(tool_execution_timeout))
        self.disconnect_poll_interval = max(0.01, float(disconnect_poll_interval))
        self.unstarted_slot_timeout = max(0.01, float(unstarted_slot_timeout))

        self._lock = threading.Lock()
        self._started = False
        self._shutdown_event = threading.Event()
        self._io_executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._stream_executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._active_sessions: set[StreamSession] = set()
        self._active_slots: set[StreamSlot] = set()
        self._loop_gates: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopConcurrencyGate]" = (
            weakref.WeakKeyDictionary()
        )
        self._active_streams_count = 0
        self._peak_streams_count = 0

    def is_shutting_down(self) -> bool:
        return self._shutdown_event.is_set()

    def is_started(self) -> bool:
        with self._lock:
            return self._started and not self._shutdown_event.is_set()

    def _ensure_executors_locked(self) -> None:
        """Ensure thread pool executors exist while holding self._lock. Raises if shut down."""
        if self._shutdown_event.is_set():
            raise StreamCancelledError("server_shutdown")
        if self._io_executor is None:
            self._io_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=self.io_workers,
                thread_name_prefix="nexora-io",
            )
        if self._stream_executor is None:
            self._stream_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=self.stream_workers,
                thread_name_prefix="nexora-stream",
            )

    def startup(self) -> None:
        """Explicitly start (or restart after shutdown) the runtime and its bounded executors."""
        with self._lock:
            self._shutdown_event.clear()
            self._started = True
            self._ensure_executors_locked()

    def _get_executor(self, kind: str = "io") -> concurrent.futures.ThreadPoolExecutor:
        with self._lock:
            self._ensure_executors_locked()
            if kind == "stream":
                assert self._stream_executor is not None
                return self._stream_executor
            assert self._io_executor is not None
            return self._io_executor

    def _get_loop_gate(self) -> _LoopConcurrencyGate:
        loop = asyncio.get_running_loop()
        with self._lock:
            gate = self._loop_gates.get(loop)
            if gate is None or gate.max_concurrent != self.max_concurrent_streams or gate.max_queued != self.max_queued_streams:
                gate = _LoopConcurrencyGate(
                    loop=loop,
                    max_concurrent=self.max_concurrent_streams,
                    max_queued=self.max_queued_streams,
                )
                self._loop_gates[loop] = gate
            return gate

    def _increment_active_streams(self) -> None:
        with self._lock:
            self._active_streams_count += 1
            if self._active_streams_count > self._peak_streams_count:
                self._peak_streams_count = self._active_streams_count

    def _decrement_active_streams(self) -> None:
        with self._lock:
            if self._active_streams_count > 0:
                self._active_streams_count -= 1

    def _unregister_slot(self, slot: StreamSlot) -> None:
        with self._lock:
            self._active_slots.discard(slot)

    async def reap_abandoned_slots(self, max_unstarted_age: Optional[float] = None) -> int:
        """Reclaim slots held by unconsumed StreamingResponses that were dropped, disconnected, or timed out."""
        with self._lock:
            has_unstarted = any(not s.started and not s.is_released for s in self._active_slots)
        if has_unstarted:
            gc.collect()

        age_limit = self.unstarted_slot_timeout if max_unstarted_age is None else max(0.0, float(max_unstarted_age))
        now = time.monotonic()
        with self._lock:
            candidates = [s for s in self._active_slots if not s.started and not s.is_released]

        reaped = 0
        for slot in candidates:
            if slot.started or slot.is_released:
                continue
            disconnected = await _safe_is_disconnected(slot.request)
            timed_out = (now - slot.created_at) >= age_limit
            if disconnected or timed_out:
                slot.abandon("client_disconnected" if disconnected else "unstarted_response_abandoned")
                reaped += 1
        return reaped

    async def acquire_stream_slot(
        self,
        timeout: Optional[float] = None,
        request: Any = None,
    ) -> StreamSlot:
        if self.is_shutting_down():
            raise StreamBusyError("Server is shutting down.")

        gate = self._get_loop_gate()
        if gate.semaphore.locked():
            await self.reap_abandoned_slots()

        # Fast-path: immediate availability check when semaphore is still contended
        if gate.semaphore.locked() and gate.waiting >= gate.max_queued:
            raise StreamBusyError(
                "Server is at maximum concurrent stream capacity. Please retry shortly."
            )

        wait_budget = self.acquire_timeout if timeout is None else max(0.01, float(timeout))
        gate.waiting += 1
        acquired = False
        try:
            await asyncio.wait_for(gate.semaphore.acquire(), timeout=wait_budget)
            acquired = True
        except asyncio.TimeoutError as exc:
            # One final reap attempt in case an unstarted response expired during our wait_budget
            reaped = await self.reap_abandoned_slots()
            if reaped > 0 and not self.is_shutting_down():
                try:
                    await asyncio.wait_for(gate.semaphore.acquire(), timeout=0.02)
                    acquired = True
                except asyncio.TimeoutError:
                    pass
            if not acquired:
                raise StreamBusyError(
                    "Timed out waiting for an available streaming slot. Please retry shortly."
                ) from exc
        finally:
            gate.waiting = max(0, gate.waiting - 1)
            if acquired and self.is_shutting_down():
                gate.semaphore.release()
                raise StreamBusyError("Server is shutting down.")

        slot = StreamSlot(self, gate, request=request)
        with self._lock:
            self._active_slots.add(slot)
        self._increment_active_streams()
        return slot

    def bind_stream_slot(
        self,
        gen: AsyncGenerator[Any, None],
        slot: StreamSlot,
        session: Optional[StreamSession] = None,
    ) -> SlotBoundAsyncStream:
        """Bind an async SSE generator to a StreamSlot and optional StreamSession."""
        return SlotBoundAsyncStream(gen=gen, slot=slot, session=session)

    def create_session(self, kind: str = "chat_stream", request: Any = None) -> StreamSession:
        """Create a tracked StreamSession.

        Rejects session creation if the runtime has been shut down until an explicit
        `startup()` call restarts the runtime. Never silently restarts executors after shutdown.
        """
        with self._lock:
            if self._shutdown_event.is_set():
                raise StreamCancelledError(
                    "Cannot create stream session after runtime shutdown. Call startup() to restart."
                )
            self._ensure_executors_locked()
            session = StreamSession(self, kind=kind, request=request)
            self._active_sessions.add(session)
            return session

    def _unregister_session(self, session: StreamSession) -> None:
        with self._lock:
            self._active_sessions.discard(session)

    def shutdown(self, wait: bool = True, cancel_futures: bool = True) -> dict[str, int]:
        with self._lock:
            self._shutdown_event.set()
            self._started = False
            active = list(self._active_sessions)
            active_slots = list(self._active_slots)
            io_exec = self._io_executor
            stream_exec = self._stream_executor
            self._io_executor = None
            self._stream_executor = None

        cancelled_count = 0
        for session in active:
            session.cancel("server_shutdown")
            session.close()
            cancelled_count += 1

        for slot in active_slots:
            slot.release()

        if stream_exec is not None:
            stream_exec.shutdown(wait=wait, cancel_futures=cancel_futures)
        if io_exec is not None:
            io_exec.shutdown(wait=wait, cancel_futures=cancel_futures)

        return {
            "cancelled_sessions": cancelled_count,
        }

    def get_metrics(self) -> dict[str, Any]:
        with self._lock:
            has_unstarted = any(not s.started and not s.is_released for s in self._active_slots)
        if has_unstarted:
            gc.collect()
        with self._lock:
            return {
                "io_workers": self.io_workers,
                "stream_workers": self.stream_workers,
                "max_concurrent_streams": self.max_concurrent_streams,
                "max_queued_streams": self.max_queued_streams,
                "active_streams": self._active_streams_count,
                "peak_streams": self._peak_streams_count,
                "active_sessions": len(self._active_sessions),
                "shutting_down": self._shutdown_event.is_set(),
                "started": self._started and not self._shutdown_event.is_set(),
            }

    def reset_peak_metrics(self) -> None:
        with self._lock:
            self._peak_streams_count = self._active_streams_count

    async def run_blocking(
        self,
        func: Callable[..., Any],
        *args: Any,
        executor_kind: str = "io",
        timeout: Optional[float] = None,
        session: Optional[StreamSession] = None,
        request: Any = None,
        **kwargs: Any,
    ) -> Any:
        """Execute a synchronous callable off the asyncio event loop using a bounded pool."""
        if session is not None and await session.check_disconnected():
            raise StreamCancelledError(session.cancel_reason or "cancelled")
        if request is not None and await _safe_is_disconnected(request):
            if session is not None:
                session.cancel("client_disconnected")
            raise StreamCancelledError("client_disconnected")
        if self.is_shutting_down():
            raise StreamCancelledError("server_shutdown")

        loop = asyncio.get_running_loop()
        executor = self._get_executor(executor_kind)
        call_fn = (lambda: func(*args, **kwargs)) if kwargs else (lambda: func(*args))
        fut = loop.run_in_executor(executor, call_fn)

        deadline = (time.monotonic() + timeout) if timeout is not None else None
        poll_interval = self.disconnect_poll_interval

        try:
            while not fut.done():
                if session is not None and await session.check_disconnected():
                    fut.cancel()
                    raise StreamCancelledError(session.cancel_reason or "cancelled")
                if request is not None and await _safe_is_disconnected(request):
                    if session is not None:
                        session.cancel("client_disconnected")
                    fut.cancel()
                    raise StreamCancelledError("client_disconnected")
                if self.is_shutting_down():
                    fut.cancel()
                    raise StreamCancelledError("server_shutdown")

                wait_slice = poll_interval
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        fut.cancel()
                        raise TimeoutError("Operation timed out.")
                    wait_slice = min(wait_slice, remaining)

                await asyncio.wait({fut}, timeout=wait_slice)

            return fut.result()
        except asyncio.CancelledError:
            if session is not None and not session.is_cancelled():
                session.cancel("client_cancelled")
            fut.cancel()
            raise

    async def iter_sync_generator(
        self,
        iterable_factory: Callable[[], Iterable[Any]],
        session: StreamSession,
        *,
        chunk_timeout: Optional[float] = None,
        total_timeout: Optional[float] = None,
        queue_maxsize: int = 64,
    ) -> AsyncGenerator[tuple[str, Any], None]:
        """Bridge a blocking synchronous iterator/generator into async chunks without buffering.

        Yields tuples:
        - ("item", value) as each item is produced in real time
        - ("return", stop_iteration_value) if the generator returned a value
        Raises StreamCancelledError on disconnect/shutdown, TimeoutError on chunk/total timeout,
        or the original provider/generator exception on failure.
        """
        if await session.check_disconnected():
            raise StreamCancelledError(session.cancel_reason or "cancelled")

        loop = asyncio.get_running_loop()
        out_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=max(4, queue_maxsize))
        executor = self._get_executor("stream")
        worker_done = threading.Event()

        def _push_threadsafe(kind: str, payload: Any) -> bool:
            """Enqueue an item onto the loop queue with cooperative cancellation."""
            while not session.is_cancelled():
                if loop.is_closed():
                    return False
                try:
                    enqueue_fut = asyncio.run_coroutine_threadsafe(
                        out_queue.put((kind, payload)),
                        loop,
                    )
                except RuntimeError:
                    return False

                while not enqueue_fut.done():
                    if session.is_cancelled() or loop.is_closed():
                        enqueue_fut.cancel()
                        return False
                    done_set, _ = concurrent.futures.wait({enqueue_fut}, timeout=0.05)
                    if done_set:
                        break
                try:
                    enqueue_fut.result(timeout=0.05)
                    return True
                except Exception:
                    return False
            return False

        def _force_eof() -> None:
            if loop.is_closed():
                return
            try:
                loop.call_soon_threadsafe(lambda: _put_nowait_safe(out_queue, ("eof", None)))
            except RuntimeError:
                pass

        def _worker() -> None:
            raw_stream = None
            iterator = None
            return_value: Any = None
            try:
                if session.is_cancelled():
                    return
                raw_stream = iterable_factory()
                if session.is_cancelled():
                    _safe_close(raw_stream)
                    return
                session.register_closable(raw_stream)
                iterator = iter(raw_stream)

                while not session.is_cancelled():
                    try:
                        item = next(iterator)
                    except StopIteration as stop:
                        return_value = stop.value
                        if not session.is_cancelled():
                            _push_threadsafe("return", return_value)
                        break

                    if session.is_cancelled():
                        break
                    if not _push_threadsafe("item", item):
                        break
            except Exception as exc:
                if not session.is_cancelled():
                    _push_threadsafe("error", exc)
            finally:
                session.unregister_closable(raw_stream)
                _safe_close(iterator)
                if iterator is not raw_stream:
                    _safe_close(raw_stream)
                worker_done.set()
                _force_eof()

        worker_fut = loop.run_in_executor(executor, _worker)
        start_time = time.monotonic()
        last_activity = start_time
        poll_interval = self.disconnect_poll_interval

        try:
            while True:
                if await session.check_disconnected():
                    raise StreamCancelledError(session.cancel_reason or "cancelled")

                # Drain immediately available queued items first
                if out_queue.empty():
                    get_task: Optional[asyncio.Task[tuple[str, Any]]] = asyncio.ensure_future(out_queue.get())
                    try:
                        while not get_task.done():
                            if await session.check_disconnected():
                                get_task.cancel()
                                raise StreamCancelledError(session.cancel_reason or "cancelled")

                            now = time.monotonic()
                            if total_timeout is not None and (now - start_time) >= total_timeout:
                                get_task.cancel()
                                session.cancel("timeout")
                                raise TimeoutError("Streaming operation exceeded total timeout.")
                            if chunk_timeout is not None and (now - last_activity) >= chunk_timeout:
                                get_task.cancel()
                                session.cancel("timeout")
                                raise TimeoutError("Streaming provider timed out waiting for next chunk.")

                            if worker_done.is_set() and out_queue.empty():
                                # Worker finished; give the loop one micro-slice to deliver _force_eof
                                await asyncio.wait({get_task}, timeout=0.02)
                                if not get_task.done() and out_queue.empty():
                                    get_task.cancel()
                                    return
                                break

                            wait_slice = poll_interval
                            if total_timeout is not None:
                                wait_slice = min(wait_slice, max(0.005, total_timeout - (now - start_time)))
                            if chunk_timeout is not None:
                                wait_slice = min(wait_slice, max(0.005, chunk_timeout - (now - last_activity)))

                            await asyncio.wait({get_task}, timeout=wait_slice)

                        kind, payload = get_task.result()
                    except asyncio.CancelledError:
                        get_task.cancel()
                        raise
                    except Exception:
                        if not get_task.done():
                            get_task.cancel()
                        raise
                else:
                    kind, payload = out_queue.get_nowait()

                last_activity = time.monotonic()

                if kind == "eof":
                    break
                if kind == "error":
                    raise payload
                if kind == "return":
                    yield ("return", payload)
                    break
                if kind == "item":
                    yield ("item", payload)
        except asyncio.CancelledError:
            if not session.is_cancelled():
                session.cancel("client_cancelled")
            raise
        finally:
            if session.is_cancelled():
                worker_fut.cancel()


def _put_nowait_safe(q: asyncio.Queue[tuple[str, Any]], item: tuple[str, Any]) -> None:
    try:
        q.put_nowait(item)
    except asyncio.QueueFull:
        pass


async_runtime = AsyncRuntimeManager()
