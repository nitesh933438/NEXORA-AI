"""Phase 1D — Async Streaming Reliability, Concurrency, Cancellation & Event-Loop Hardening Tests.

Note on Scope & Execution Classification:
- These tests use controlled mocks and synchronization primitives (threading.Event,
  time delays, stubbed FastAPI/Pydantic modules, and mocked Gemini streams) to verify
  real asyncio event-loop non-blocking behavior, bounded thread-pool execution,
  progressive SSE chunk ordering, duplicate prevention, timeout/disconnect/shutdown
  cleanup, and unfinished task cancellation against isolated temporary SQLite databases.
- They are isolated code/runtime concurrency tests, NOT live external Gemini API or live
  Uvicorn/ASGI network tests (FastAPI/Uvicorn/google-genai packages are not installed in
  the container Python environment).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app import (  # noqa: E402
    agent_tools,
    conversations,
    database,
    knowledge_base,
    memory,
    personal_intelligence,
    proactive_intelligence,
    research_engine,
    task_intelligence,
)
from backend.app.security import auth as security_auth  # noqa: E402


class _StubHTTPException(Exception):
    def __init__(self, status_code: int, detail: str = "") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _StubDepends:
    dependency: object


class _StubBaseModel:
    def __init__(self, **kwargs):
        cls = type(self)
        annotations = {}
        for base in reversed(cls.__mro__):
            annotations.update(getattr(base, "__annotations__", {}))
        for field_name in annotations:
            if field_name in kwargs:
                val = kwargs[field_name]
            else:
                default = getattr(cls, field_name, None)
                if callable(default) and getattr(default, "_is_field_factory", False):
                    val = default()
                elif getattr(default, "_is_field_default", False):
                    val = default.default
                else:
                    val = default
            setattr(self, field_name, val)

    def model_dump(self) -> dict:
        return dict(self.__dict__)


class _FieldSpec:
    def __init__(self, default=None, default_factory=None) -> None:
        if default_factory is not None:
            self._is_field_factory = True
            self._is_field_default = False
            self.factory = default_factory
        else:
            self._is_field_factory = False
            self._is_field_default = True
            self.default = None if default is ... else default

    def __call__(self):
        return self.factory()


def _stub_field(default=None, *, default_factory=None, **_kwargs):
    if default_factory is not None:
        return _FieldSpec(default_factory=default_factory)
    return _FieldSpec(default=default)


def _load_main_with_stubs():
    """Load backend.app.main cleanly with stdlib FastAPI/Pydantic stubs."""
    class _StubFastAPI:
        def __init__(self, **_kwargs):
            self.routes = []
            self.events = []

        def add_middleware(self, *_args, **_kwargs):
            return None

        def mount(self, *_args, **_kwargs):
            return None

        def on_event(self, event_name: str):
            def _dec(fn):
                self.events.append((event_name, fn))
                return fn
            return _dec

        def _reg(self, method: str, path: str, **kwargs):
            def _dec(fn):
                self.routes.append((method, path, fn, kwargs))
                return fn
            return _dec

        def get(self, path: str, **kwargs):
            return self._reg("GET", path, **kwargs)

        def post(self, path: str, **kwargs):
            return self._reg("POST", path, **kwargs)

        def patch(self, path: str, **kwargs):
            return self._reg("PATCH", path, **kwargs)

        def put(self, path: str, **kwargs):
            return self._reg("PUT", path, **kwargs)

        def delete(self, path: str, **kwargs):
            return self._reg("DELETE", path, **kwargs)

    class _StubFileResponse:
        def __init__(self, path):
            self.path = Path(path)

    class _StubStreamingResponse:
        def __init__(self, content, media_type="text/event-stream", headers=None):
            self.body_iterator = content
            self.content = content
            self.media_type = media_type
            self.headers = headers or {}

    class _StubStaticFiles:
        def __init__(self, **_kwargs):
            pass

    fastapi_mod = types.ModuleType("fastapi")
    fastapi_mod.Depends = lambda dep=None: _StubDepends(dep)
    fastapi_mod.FastAPI = _StubFastAPI
    fastapi_mod.HTTPException = _StubHTTPException
    fastapi_mod.Query = lambda default=None, **_kwargs: default
    fastapi_mod.Request = object
    fastapi_mod.Response = object

    cors_mod = types.ModuleType("fastapi.middleware.cors")
    cors_mod.CORSMiddleware = object

    resp_mod = types.ModuleType("fastapi.responses")
    resp_mod.FileResponse = _StubFileResponse
    resp_mod.StreamingResponse = _StubStreamingResponse

    static_mod = types.ModuleType("fastapi.staticfiles")
    static_mod.StaticFiles = _StubStaticFiles

    pydantic_mod = types.ModuleType("pydantic")
    pydantic_mod.BaseModel = _StubBaseModel
    pydantic_mod.Field = _stub_field

    stub_names = {
        "fastapi": fastapi_mod,
        "fastapi.middleware": types.ModuleType("fastapi.middleware"),
        "fastapi.middleware.cors": cors_mod,
        "fastapi.responses": resp_mod,
        "fastapi.staticfiles": static_mod,
        "pydantic": pydantic_mod,
    }
    saved = {name: sys.modules.get(name) for name in list(stub_names) + ["backend.app.main"]}
    saved_app_mods = {
        name: sys.modules.pop(name)
        for name in list(sys.modules.keys())
        if name == "app" or name.startswith("app.")
    }
    saved_sys_path = list(sys.path)
    backend_dir_str = str((REPO_ROOT / "backend").resolve())
    try:
        sys.path = [p for p in sys.path if Path(p).resolve() != Path(backend_dir_str)]
        for name, mod in stub_names.items():
            sys.modules[name] = mod
        sys.modules.pop("backend.app.main", None)
        sys.modules.pop("backend.app.security.auth", None)
        importlib.import_module("backend.app.security.auth")
        main_mod = importlib.import_module("backend.app.main")
        return main_mod
    finally:
        sys.path = saved_sys_path
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
        for name, old in saved_app_mods.items():
            sys.modules[name] = old
        sys.modules["backend.app.security.auth"] = security_auth


class _FakeHeaders:
    def __init__(self, mapping: dict[str, str] | None = None):
        self._data = {k.lower(): v for k, v in (mapping or {}).items()}

    def get(self, key: str, default: str = "") -> str:
        return self._data.get(key.lower(), default)


class _FakeAsyncRequest:
    def __init__(self, disconnected_fn=None) -> None:
        self.method = "POST"
        self.url = types.SimpleNamespace(path="/chat/stream")
        self.headers = _FakeHeaders({})
        self.cookies = {}
        self._disconnected_fn = disconnected_fn

    async def is_disconnected(self) -> bool:
        if self._disconnected_fn is not None:
            return bool(self._disconnected_fn())
        return False


class _StubGenAITypes:
    class HttpOptions:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class GenerateContentConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class Content:
        def __init__(self, role="user", parts=None):
            self.role = role
            self.parts = parts or []

    class Part:
        @staticmethod
        def from_text(text=""):
            return {"text": text}

        @staticmethod
        def from_function_call(name="", args=None):
            return {"function_call": {"name": name, "args": args or {}}}

        @staticmethod
        def from_function_response(name="", response=None):
            return {"function_response": {"name": name, "response": response or {}}}


class _Chunk:
    def __init__(self, text=None, function_calls=None, raw_content=None):
        self.text = text
        self.function_calls = function_calls
        if raw_content is not None:
            self.candidates = [types.SimpleNamespace(content=raw_content)]
        else:
            self.candidates = None


class _FuncCall:
    def __init__(self, name: str, args: dict, call_id: str | None = None):
        self.name = name
        self.args = args
        self.id = call_id


class _ClosingIterableStream:
    """Thread-safe iterable stream supporting close() tracking."""

    def __init__(self, generator_fn):
        self._gen_fn = generator_fn
        self.closed = False
        self.close_event = threading.Event()

    def __iter__(self):
        return self._gen_fn()

    def close(self):
        self.closed = True
        self.close_event.set()


def parse_sse_frames(frames: list[str]) -> list[tuple[str, dict]]:
    parsed: list[tuple[str, dict]] = []
    for raw in frames:
        for block in raw.strip().split("\n\n"):
            if not block.strip():
                continue
            event_name = "message"
            data_obj: dict = {}
            for line in block.split("\n"):
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data_obj = json.loads(line[len("data:"):].strip())
            parsed.append((event_name, data_obj))
    return parsed


async def _collect_sse(streaming_resp) -> list[tuple[str, dict]]:
    frames: list[str] = []
    async for chunk in streaming_resp.body_iterator:
        frames.append(chunk)
    return parse_sse_frames(frames)


class Phase1DAsyncStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="nexora_p1d_")
        self.tmp = Path(self.temp_dir.name)
        self.db_path = self.tmp / "phase1d_test.db"

        self.env_patch = patch.dict(
            os.environ,
            {
                "NEXORA_ENV": "test",
                "NEXORA_DB_PATH": str(self.db_path),
                "GEMINI_API_KEY": "AIzaSyTestPhase1DMockKeyForUnitTestsOnly123",
                "NEXORA_SERVE_FRONTEND": "false",
            },
        )
        self.env_patch.start()

        self.db_patchers = [
            patch.object(database, "DB_PATH", self.db_path),
            patch.object(memory, "DB_PATH", self.db_path, create=True),
            patch.object(conversations, "DB_PATH", self.db_path, create=True),
            patch.object(knowledge_base, "DB_PATH", self.db_path, create=True),
            patch.object(personal_intelligence, "DB_PATH", self.db_path, create=True),
            patch.object(task_intelligence, "DB_PATH", self.db_path, create=True),
            patch.object(proactive_intelligence, "DB_PATH", self.db_path, create=True),
            patch.object(security_auth, "DB_PATH", self.db_path, create=True),
        ]
        for mod_name in (
            "app.database",
            "app.knowledge_base",
            "app.personal_intelligence",
            "app.task_intelligence",
            "app.proactive_intelligence",
            "app.security.auth",
        ):
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "DB_PATH"):
                self.db_patchers.append(patch.object(mod, "DB_PATH", self.db_path))
        for p in self.db_patchers:
            p.start()

        self.main = _load_main_with_stubs()
        self.main.DB_PATH = self.db_path
        database.init_db(self.db_path)
        security_auth.init_security_schema(self.db_path)
        knowledge_base.init_knowledge_schema(self.db_path)
        personal_intelligence.init_personal_intelligence_schema(self.db_path)
        task_intelligence.init_task_intelligence_schema(self.db_path)
        proactive_intelligence.init_proactive_intelligence_schema(self.db_path)
        self.main.async_runtime.startup()
        self.main.async_runtime.reset_peak_metrics()

    async def asyncTearDown(self) -> None:
        # Mirror the real application shutdown path so scheduler threads and
        # runtime workers release their SQLite handles before temp DB cleanup.
        self.main.shutdown()
        agent_tools.shutdown_tool_executor(wait=True, cancel_futures=True)
        # Restore defaults in case a test modified timeout/concurrency settings
        self.main.async_runtime.max_concurrent_streams = 12
        self.main.async_runtime.max_queued_streams = 24
        self.main.async_runtime.acquire_timeout = 2.0
        self.main.async_runtime.gemini_chunk_timeout = 60.0
        self.main.async_runtime.gemini_turn_timeout = 120.0
        self.main.async_runtime.research_timeout = 45.0
        self.main.async_runtime.startup()

        for p in reversed(self.db_patchers):
            p.stop()
        self.env_patch.stop()
        self.temp_dir.cleanup()

    def _install_mock_genai(self, stream_factory):
        clients_created = []

        class _FakeClient:
            def __init__(self, **_kwargs):
                self.closed = False
                self.models = types.SimpleNamespace(
                    generate_content_stream=lambda **call_kw: stream_factory(self, call_kw)
                )
                clients_created.append(self)

            def close(self):
                self.closed = True

        fake_genai = types.SimpleNamespace(Client=_FakeClient)
        return (
            patch.object(self.main, "genai", fake_genai, create=True),
            patch.object(self.main, "types", _StubGenAITypes, create=True),
            clients_created,
        )

    async def test_01_event_loop_responsiveness_during_slow_gemini(self) -> None:
        """Slow synchronous Gemini stream generation runs off the asyncio event loop."""
        def slow_stream(_client, _kw):
            def _gen():
                time.sleep(0.35)
                yield _Chunk("Hello ")
                time.sleep(0.10)
                yield _Chunk("from worker thread.")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(slow_stream)
        with p1, p2:
            req = _FakeAsyncRequest()
            chat_req = self.main.ChatRequest(message="Slow test", research_mode=False)
            resp = await self.main.chat_stream(req, chat_req)

            heartbeat_times: list[float] = []

            async def ticker():
                for _ in range(8):
                    t0 = time.perf_counter()
                    await asyncio.sleep(0.01)
                    heartbeat_times.append(time.perf_counter() - t0)

            events, _ = await asyncio.gather(_collect_sse(resp), ticker())

        # Every event-loop sleep(0.01) tick stayed well below the 0.35s Gemini delay
        self.assertEqual(len(heartbeat_times), 8)
        self.assertLess(max(heartbeat_times), 0.12)
        event_names = [e[0] for e in events]
        self.assertEqual(event_names[-1], "done")
        self.assertEqual(events[-1][1]["reply"], "Hello from worker thread.")

    async def test_02_concurrent_chat_requests_isolated_and_ordered(self) -> None:
        """Multiple concurrent chat streams isolate conversations and preserve chunk order."""
        def tagged_stream(_client, kw):
            prompt_text = str(kw["contents"][0].parts[0]["text"])
            delay = 0.08 if "alpha" in prompt_text else 0.02

            def _gen():
                for idx in range(3):
                    time.sleep(delay)
                    yield _Chunk(f"[{prompt_text}:{idx}] ")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(tagged_stream)
        with p1, p2:
            prompts = ["alpha-1", "beta-2", "alpha-3", "beta-4"]

            async def run_one(p: str):
                resp = await self.main.chat_stream(
                    _FakeAsyncRequest(),
                    self.main.ChatRequest(message=p, research_mode=False),
                )
                return await _collect_sse(resp)

            results = await asyncio.gather(*(run_one(p) for p in prompts))

        conv_ids = set()
        for prompt, events in zip(prompts, results):
            chunks = [e[1]["text"] for e in events if e[0] == "chunk"]
            self.assertEqual(chunks, [f"[{prompt}:0] ", f"[{prompt}:1] ", f"[{prompt}:2] "])
            done_events = [e for e in events if e[0] == "done"]
            self.assertEqual(len(done_events), 1)
            conv_ids.add(done_events[0][1]["conversation_id"])
            stored = conversations.get_conversation_messages_db(
                done_events[0][1]["conversation_id"],
                custom_db_path=self.db_path,
            )
            self.assertEqual(len(stored), 2)
            self.assertEqual(stored[0]["content"], prompt)

        self.assertEqual(len(conv_ids), 4)

    async def test_03_concurrent_research_and_chat_operations(self) -> None:
        """Blocking ResearchOrchestrator runs off event loop concurrently alongside standard chats."""
        class _FakeResearchOrchestrator:
            def __init__(self, **_kwargs):
                self.last_report = None

            def execute_research(self, question: str, is_cancelled_fn=None):
                yield conversations.format_sse_event("research_started", {"question": question})
                time.sleep(0.22)
                if is_cancelled_fn and is_cancelled_fn():
                    return {}
                yield conversations.format_sse_event(
                    "research_source_found",
                    {
                        "source_id": "S1",
                        "title": "Async Spec",
                        "domain": "example.org",
                        "url": "https://example.org/async",
                        "source_type": "official_documentation",
                    },
                )
                report = {
                    "question": question,
                    "subqueries": [question],
                    "sources": [
                        {
                            "id": "S1",
                            "source_id": "S1",
                            "title": "Async Spec",
                            "domain": "example.org",
                            "url": "https://example.org/async",
                            "source_type": "official_documentation",
                            "snippet": "Bounded pools protect the event loop.",
                            "extracted_evidence": "",
                            "read_success": False,
                        }
                    ],
                    "sources_count": 1,
                    "sources_read": 0,
                    "grounded_summaries": [],
                }
                self.last_report = report
                yield conversations.format_sse_event("research_completed", report)
                return report

        def fast_chat_stream(_client, kw):
            text = str(kw["contents"][0].parts[0]["text"])

            def _gen():
                yield _Chunk(f"Answer for {text}")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(fast_chat_stream)
        with p1, p2, patch.object(self.main, "ResearchOrchestrator", _FakeResearchOrchestrator):
            research_resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="research topic", research_mode=True),
            )
            quick_resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="quick chat", research_mode=False),
            )
            # Measure only the concurrent stream consumption, not request setup/DB work.
            t_start = time.perf_counter()

            async def timed_quick():
                ev = await _collect_sse(quick_resp)
                return time.perf_counter() - t_start, ev

            research_events, (quick_elapsed, quick_events) = await asyncio.gather(
                _collect_sse(research_resp),
                timed_quick(),
            )

        # Quick chat finished without waiting for the 0.22s blocking research sleep
        self.assertLess(quick_elapsed, 0.14)
        self.assertEqual(quick_events[-1][0], "done")

        r_names = [e[0] for e in research_events]
        self.assertIn("research_started", r_names)
        self.assertIn("research_source_found", r_names)
        self.assertIn("research_completed", r_names)
        self.assertEqual(r_names[-1], "done")
        self.assertEqual(research_events[-1][1]["research_sources_count"], 1)

    async def test_04_sse_event_ordering_and_progressive_non_buffered_streaming(self) -> None:
        """Chunks yield progressively in real time before full Gemini response finishes, and tool events stay ordered."""
        chunk1_sent = threading.Event()
        allow_chunk2 = threading.Event()
        turn_idx = 0

        def progressive_tool_then_text(_client, _kw):
            nonlocal turn_idx
            turn_idx += 1
            current_turn = turn_idx

            def _gen():
                if current_turn == 1:
                    yield _Chunk(function_calls=[_FuncCall("get_datetime", {}, call_id="c1")])
                else:
                    yield _Chunk("Part-1 ")
                    chunk1_sent.set()
                    allow_chunk2.wait(timeout=2.0)
                    yield _Chunk("Part-2")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(progressive_tool_then_text)
        with p1, p2:
            resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Tell time then stream", research_mode=False),
            )
            received: list[tuple[str, dict]] = []
            saw_part1_before_gate = False

            async for raw_frame in resp.body_iterator:
                for ev in parse_sse_frames([raw_frame]):
                    received.append(ev)
                    if ev[0] == "chunk" and ev[1]["text"] == "Part-1 ":
                        saw_part1_before_gate = True
                        allow_chunk2.set()

        self.assertTrue(chunk1_sent.is_set())
        self.assertTrue(saw_part1_before_gate, "Part-1 must arrive before Part-2 is unlocked")
        names = [e[0] for e in received]
        self.assertEqual(
            names,
            [
                "start",
                "agent_status",
                "tool_requested",
                "tool_started",
                "tool_completed",
                "agent_status",
                "chunk",
                "chunk",
                "done",
            ],
        )
        self.assertEqual(received[-1][1]["reply"], "Part-1 Part-2")

    async def test_05_provider_exception_handling_and_stream_cleanup(self) -> None:
        """Provider exceptions emit one masked error SSE, zero done events, and close stream/client."""
        streams = []

        def failing_stream(_client, _kw):
            def _gen():
                yield _Chunk("Partial ")
                raise RuntimeError("429 RESOURCE_EXHAUSTED key=AIzaSySecretLeak999")
            s = _ClosingIterableStream(_gen)
            streams.append(s)
            return s

        p1, p2, clients = self._install_mock_genai(failing_stream)
        with p1, p2:
            resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Trigger provider failure", research_mode=False),
            )
            events = await _collect_sse(resp)

        names = [e[0] for e in events]
        self.assertNotIn("done", names)
        error_events = [e for e in events if e[0] == "error"]
        self.assertEqual(len(error_events), 1)
        self.assertEqual(error_events[0][1]["code"], 429)
        self.assertNotIn("AIzaSy", error_events[0][1]["detail"])
        self.assertTrue(streams[0].closed)
        self.assertTrue(clients[0].closed)

    async def test_06_provider_timeout_emits_504_and_releases_resources(self) -> None:
        """Provider stream stall triggers chunk timeout, emits 504 error once, closes stream, releases slot."""
        self.main.async_runtime.gemini_chunk_timeout = 0.08
        release_worker = threading.Event()
        streams = []

        def hung_stream(_client, _kw):
            def _gen():
                yield _Chunk("First ")
                release_worker.wait(timeout=2.0)
                yield _Chunk("Never delivered")
            s = _ClosingIterableStream(_gen)
            streams.append(s)
            return s

        p1, p2, clients = self._install_mock_genai(hung_stream)
        try:
            with p1, p2:
                t0 = time.perf_counter()
                resp = await self.main.chat_stream(
                    _FakeAsyncRequest(),
                    self.main.ChatRequest(message="Hang mid stream", research_mode=False),
                )
                events = await _collect_sse(resp)
                elapsed = time.perf_counter() - t0
        finally:
            release_worker.set()

        self.assertLess(elapsed, 0.8)
        names = [e[0] for e in events]
        self.assertNotIn("done", names)
        error_events = [e for e in events if e[0] == "error"]
        self.assertEqual(len(error_events), 1)
        self.assertEqual(error_events[0][1]["code"], 504)
        self.assertTrue(streams[0].closed)
        self.assertTrue(clients[0].closed)
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

    async def test_07_client_disconnect_and_unfinished_task_cancellation(self) -> None:
        """Client disconnect aborts chat & task streams cleanly without marking unfinished tasks completed."""
        # Part A: chat_stream disconnect stops immediately and omits done
        disconnected = False
        unblock = threading.Event()
        streams = []

        def slow_stream(_client, _kw):
            def _gen():
                yield _Chunk("ChunkOne ")
                unblock.wait(timeout=2.0)
                yield _Chunk("ChunkTwo")
            s = _ClosingIterableStream(_gen)
            streams.append(s)
            return s

        p1, p2, clients = self._install_mock_genai(slow_stream)
        try:
            with p1, p2:
                resp = await self.main.chat_stream(
                    _FakeAsyncRequest(disconnected_fn=lambda: disconnected),
                    self.main.ChatRequest(message="Disconnect test", research_mode=False),
                )
                received = []
                async for raw in resp.body_iterator:
                    for ev in parse_sse_frames([raw]):
                        received.append(ev)
                        if ev[0] == "chunk":
                            disconnected = True
        finally:
            unblock.set()

        names = [e[0] for e in received]
        self.assertIn("chunk", names)
        self.assertNotIn("done", names)
        self.assertNotIn("error", names)
        self.assertTrue(streams[0].closed)
        self.assertTrue(clients[0].closed)
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

        # Part B: Task execution disconnect never marks an unfinished task as completed
        created_task = task_intelligence.create_task(
            title="Cancellable Runtime Inspection",
            action_type="system_info",
            execution_mode="assisted",
            custom_path=self.db_path,
        )
        task_id = created_task["id"]
        task_disconnected = False

        orig_exec = task_intelligence.execute_registered_tool

        def slow_tool_exec(tool_name, args, context=None, timeout_override=None):
            nonlocal task_disconnected
            time.sleep(0.15)
            task_disconnected = True
            return orig_exec(tool_name, args, context=context, timeout_override=timeout_override)

        with patch.object(task_intelligence, "execute_registered_tool", side_effect=slow_tool_exec):
            task_resp = await self.main.api_execute_task_stream(
                task_id,
                _FakeAsyncRequest(disconnected_fn=lambda: task_disconnected),
            )
            task_events = await _collect_sse(task_resp)

        task_event_names = [e[0] for e in task_events]
        self.assertNotIn("task_completed", task_event_names)
        stored_task = task_intelligence.get_task(task_id, custom_path=self.db_path)
        self.assertIsNotNone(stored_task)
        self.assertNotEqual(stored_task["status"], "completed")

    async def test_08_worker_cancellation_via_asyncio_task_cancel(self) -> None:
        """Cancelling the ASGI response coroutine cleans up worker, closes stream/client, and frees slot."""
        gate = threading.Event()
        streams = []

        def blocked_stream(_client, _kw):
            def _gen():
                yield _Chunk("First ")
                gate.wait(timeout=3.0)
                yield _Chunk("AfterCancel")
            s = _ClosingIterableStream(_gen)
            streams.append(s)
            return s

        p1, p2, clients = self._install_mock_genai(blocked_stream)
        got_first = asyncio.Event()

        try:
            with p1, p2:
                resp = await self.main.chat_stream(
                    _FakeAsyncRequest(),
                    self.main.ChatRequest(message="Task cancel test", research_mode=False),
                )

                async def consume():
                    async for raw in resp.body_iterator:
                        for ev in parse_sse_frames([raw]):
                            if ev[0] == "chunk":
                                got_first.set()

                consumer_task = asyncio.create_task(consume())
                await asyncio.wait_for(got_first.wait(), timeout=1.0)
                consumer_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await consumer_task
        finally:
            gate.set()

        self.assertTrue(streams[0].closed)
        self.assertTrue(clients[0].closed)
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

    async def test_09_duplicate_final_event_prevention(self) -> None:
        """Every completed, empty, or errored stream emits strictly ONE terminal event (done OR error)."""
        # Case 1: Empty text chunks -> exactly 1 error, 0 done
        def empty_stream(_client, _kw):
            return _ClosingIterableStream(lambda: iter([_Chunk(""), _Chunk("   ")]))

        p1, p2, _ = self._install_mock_genai(empty_stream)
        with p1, p2:
            resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Empty test", research_mode=False),
            )
            empty_events = await _collect_sse(resp)

        terminal_empty = [e for e in empty_events if e[0] in {"done", "error"}]
        self.assertEqual(len(terminal_empty), 1)
        self.assertEqual(terminal_empty[0][0], "error")

        # Case 2: Normal chunks -> exactly 1 done, 0 error
        def ok_stream(_client, _kw):
            return _ClosingIterableStream(lambda: iter([_Chunk("A "), _Chunk("B")]))

        p1b, p2b, _ = self._install_mock_genai(ok_stream)
        with p1b, p2b:
            resp2 = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Normal test", research_mode=False),
            )
            ok_events = await _collect_sse(resp2)

        terminal_ok = [e for e in ok_events if e[0] in {"done", "error"}]
        self.assertEqual(len(terminal_ok), 1)
        self.assertEqual(terminal_ok[0][0], "done")

    async def test_10_duplicate_tool_execution_prevention(self) -> None:
        """Duplicate identical tool calls within or across turns never execute the tool twice."""
        tool_exec_calls = []
        orig_exec = agent_tools.execute_registered_tool

        def counting_exec(tool_name, args):
            tool_exec_calls.append((tool_name, args))
            return orig_exec(tool_name, args)

        turn = 0

        def dup_tool_stream(_client, _kw):
            nonlocal turn
            turn += 1
            t = turn

            def _gen():
                if t == 1:
                    yield _Chunk(
                        function_calls=[
                            _FuncCall("get_datetime", {}, call_id="fc_1"),
                            _FuncCall("get_datetime", {}, call_id="fc_2"),
                        ]
                    )
                elif t == 2:
                    yield _Chunk(
                        function_calls=[
                            _FuncCall("get_datetime", {}, call_id="fc_1"),
                        ]
                    )
                else:
                    yield _Chunk("Time checked once cleanly.")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(dup_tool_stream)
        with p1, p2, patch.object(self.main, "execute_registered_tool", side_effect=counting_exec):
            resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Check time twice", research_mode=False),
            )
            events = await _collect_sse(resp)

        self.assertEqual(len(tool_exec_calls), 1)
        started = [e for e in events if e[0] == "tool_started"]
        failed = [e for e in events if e[0] == "tool_failed"]
        self.assertEqual(len(started), 1)
        self.assertGreaterEqual(len(failed), 2)
        self.assertEqual(events[-1][0], "done")

    async def test_11_bounded_concurrency_limit_and_503_overload(self) -> None:
        """Active streams stay capped at max_concurrent_streams and excess load fails fast with 503."""
        self.main.async_runtime.max_concurrent_streams = 2
        self.main.async_runtime.max_queued_streams = 1
        self.main.async_runtime.acquire_timeout = 0.05
        self.main.async_runtime.reset_peak_metrics()

        gate = threading.Event()

        def held_stream(_client, _kw):
            def _gen():
                gate.wait(timeout=1.5)
                yield _Chunk("Done")
            return _ClosingIterableStream(_gen)

        p1, p2, _ = self._install_mock_genai(held_stream)
        try:
            with p1, p2:
                # Start 2 streams -> holds both concurrent slots
                r1 = await self.main.chat_stream(
                    _FakeAsyncRequest(), self.main.ChatRequest(message="S1", research_mode=False)
                )
                r2 = await self.main.chat_stream(
                    _FakeAsyncRequest(), self.main.ChatRequest(message="S2", research_mode=False)
                )
                self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 2)

                # Start 1 queued waiter (max_queued=1) + 1 overloaded request -> 4th gets 503 immediately
                async def waiter():
                    return await self.main.chat_stream(
                        _FakeAsyncRequest(), self.main.ChatRequest(message="S3", research_mode=False)
                    )

                t3 = asyncio.create_task(waiter())
                await asyncio.sleep(0.01)

                with self.assertRaises(_StubHTTPException) as exc_ctx:
                    await self.main.chat_stream(
                        _FakeAsyncRequest(), self.main.ChatRequest(message="S4", research_mode=False)
                    )
                self.assertEqual(exc_ctx.exception.status_code, 503)

                # Let held streams finish and drain tasks
                gate.set()
                ev1, ev2 = await asyncio.gather(_collect_sse(r1), _collect_sse(r2))
                try:
                    r3 = await t3
                    await _collect_sse(r3)
                except _StubHTTPException:
                    pass
        finally:
            gate.set()

        metrics = self.main.async_runtime.get_metrics()
        self.assertLessEqual(metrics["peak_streams"], 2)
        self.assertEqual(metrics["active_streams"], 0)
        self.assertEqual(ev1[-1][0], "done")
        self.assertEqual(ev2[-1][0], "done")

    async def test_12_server_shutdown_cleanup(self) -> None:
        """Server shutdown cancels active streams, closes provider streams/clients, and recovers on startup."""
        release_event = threading.Event()
        streams = []

        def hanging_stream(_client, _kw):
            def _gen():
                yield _Chunk("Starting ")
                release_event.wait(timeout=3.0)
                yield _Chunk("Should never send")
            s = _ClosingIterableStream(_gen)
            streams.append(s)
            return s

        p1, p2, clients = self._install_mock_genai(hanging_stream)
        started = asyncio.Event()

        try:
            with p1, p2:
                r1 = await self.main.chat_stream(
                    _FakeAsyncRequest(), self.main.ChatRequest(message="Shut1", research_mode=False)
                )
                r2 = await self.main.chat_stream(
                    _FakeAsyncRequest(), self.main.ChatRequest(message="Shut2", research_mode=False)
                )

                async def consume(resp):
                    ev_list = []
                    async for raw in resp.body_iterator:
                        for ev in parse_sse_frames([raw]):
                            ev_list.append(ev)
                            if ev[0] == "chunk":
                                started.set()
                    return ev_list

                t1 = asyncio.create_task(consume(r1))
                t2 = asyncio.create_task(consume(r2))
                await asyncio.wait_for(started.wait(), timeout=1.0)
                await asyncio.sleep(0.05)

                # Trigger server shutdown while streams are open
                t_shut = time.perf_counter()
                release_event.set()
                self.main.shutdown()
                ev1, ev2 = await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2.0)
                self.assertLess(time.perf_counter() - t_shut, 1.5)
        finally:
            release_event.set()

        self.assertTrue(all(s.closed for s in streams))
        self.assertTrue(all(c.closed for c in clients))
        self.assertNotIn("done", [e[0] for e in ev1])
        self.assertNotIn("done", [e[0] for e in ev2])
        metrics = self.main.async_runtime.get_metrics()
        self.assertEqual(metrics["active_sessions"], 0)
        self.assertEqual(metrics["active_streams"], 0)

        # Verify runtime/schema startup recovery without leaving periodic scheduler
        # threads running against the temporary database after this isolated test.
        with (
            patch.object(self.main.automation_scheduler, "start", return_value=False),
            patch.object(self.main.DEFAULT_SCHEDULER, "start", return_value=False),
            patch.object(self.main, "start_mdns_advertisement", return_value=False),
        ):
            self.main.startup()
        self.assertFalse(self.main.async_runtime.is_shutting_down())

    async def test_13_unconsumed_streaming_response_never_leaks_slots(self) -> None:
        """Unconsumed StreamingResponses release their slot on aclose(), close(), GC, or abandonment timeout."""
        import gc
        from backend.app.async_runtime import StreamBusyError

        self.main.async_runtime.max_concurrent_streams = 1
        self.main.async_runtime.max_queued_streams = 0
        self.main.async_runtime.acquire_timeout = 0.05

        def simple_stream(_client, _kw):
            return _ClosingIterableStream(lambda: iter([_Chunk("OK")]))

        p1, p2, _ = self._install_mock_genai(simple_stream)
        with p1, p2:
            # 1. Unconsumed POST /chat/stream closed via aclose() before iteration starts
            resp_aclose = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Unconsumed aclose", research_mode=False),
            )
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 1)
            await resp_aclose.body_iterator.aclose()
            # Calling aclose() and close() again must be idempotent (no double-release race)
            await resp_aclose.body_iterator.aclose()
            resp_aclose.body_iterator.close()
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

            # 2. Unconsumed POST /task-plans/generate/stream abandoned via garbage collection
            resp_gc = await self.main.api_generate_task_plan_stream(
                self.main.TaskPlanGenerateRequest(goal="Unconsumed plan stream", use_llm=False),
                _FakeAsyncRequest(),
            )
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 1)
            del resp_gc
            gc.collect()
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)
            self.assertEqual(self.main.async_runtime.get_metrics()["active_sessions"], 0)

            # 3. Unconsumed GET /proactive/stream closed synchronously via close() before iteration
            resp_proactive = await self.main.api_proactive_stream(
                _FakeAsyncRequest(),
                force_refresh=False,
                timezone="UTC",
            )
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 1)
            resp_proactive.body_iterator.close()
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

            # 4. Unconsumed POST /tasks/{task_id}/execute held in variable but client disconnects before iteration
            created_task = task_intelligence.create_task(
                title="Unconsumed task stream",
                action_type="system_info",
                execution_mode="assisted",
                custom_path=self.db_path,
            )
            abandoned_disconnected = False
            held_resp = await self.main.api_execute_task_stream(
                created_task["id"],
                _FakeAsyncRequest(disconnected_fn=lambda: abandoned_disconnected),
            )
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 1)
            abandoned_disconnected = True

            # Subsequent request automatically reaps the disconnected unstarted response slot!
            next_resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Succeeds after reap", research_mode=False),
            )
            events = await _collect_sse(next_resp)
            self.assertEqual(events[-1][0], "done")
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

            # Attempting to iterate the already-reaped response yields 0 items cleanly
            reaped_items = await _collect_sse(held_resp)
            self.assertEqual(reaped_items, [])
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

            # 5. Held unstarted response exceeding unstarted_slot_timeout is reaped when contended
            self.main.async_runtime.unstarted_slot_timeout = 0.03
            held_stale = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Held stale", research_mode=False),
            )
            await asyncio.sleep(0.05)
            contended_resp = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Reclaims stale unstarted slot", research_mode=False),
            )
            contended_events = await _collect_sse(contended_resp)
            self.assertEqual(contended_events[-1][0], "done")
            self.assertEqual(await _collect_sse(held_stale), [])
            self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

    async def test_14_async_runtime_manager_shutdown_and_session_lifecycle(self) -> None:
        """Verify create_session() before startup, during operation, after shutdown, and after restart."""
        from backend.app.async_runtime import AsyncRuntimeManager, StreamBusyError, StreamCancelledError

        mgr = AsyncRuntimeManager(io_workers=2, stream_workers=2, max_concurrent_streams=2)
        try:
            # 1. Before explicit startup(): fresh manager allows lazy session creation
            self.assertFalse(mgr.is_shutting_down())
            self.assertFalse(mgr.is_started())
            s_pre = mgr.create_session(kind="pre_startup")
            self.assertFalse(s_pre.is_cancelled())
            self.assertEqual(mgr.get_metrics()["active_sessions"], 1)
            s_pre.close()
            self.assertEqual(mgr.get_metrics()["active_sessions"], 0)

            # 2. During normal operation after explicit startup()
            mgr.startup()
            self.assertTrue(mgr.is_started())
            self.assertFalse(mgr.is_shutting_down())
            s_op = mgr.create_session(kind="active_op")
            slot_op = await mgr.acquire_stream_slot()
            res = await mgr.run_blocking(lambda x: x * 2, 21, session=s_op)
            self.assertEqual(res, 42)
            slot_op.release()
            s_op.close()

            # 3. After shutdown(): create_session() MUST reject new sessions and MUST NOT restart executors
            s_inflight = mgr.create_session(kind="inflight")
            shut_summary = mgr.shutdown(wait=True, cancel_futures=True)
            self.assertEqual(shut_summary["cancelled_sessions"], 1)
            self.assertTrue(s_inflight.is_cancelled())
            self.assertEqual(s_inflight.cancel_reason, "server_shutdown")
            self.assertTrue(mgr.is_shutting_down())
            self.assertFalse(mgr.is_started())
            self.assertIsNone(mgr._io_executor)
            self.assertIsNone(mgr._stream_executor)

            with self.assertRaises(StreamCancelledError):
                mgr.create_session(kind="after_shutdown")

            # Verify executors were NOT silently restarted and shutdown flag was NOT cleared
            self.assertTrue(mgr.is_shutting_down())
            self.assertFalse(mgr.is_started())
            self.assertIsNone(mgr._io_executor)
            self.assertIsNone(mgr._stream_executor)
            self.assertEqual(mgr.get_metrics()["active_sessions"], 0)

            with self.assertRaises(StreamBusyError):
                await mgr.acquire_stream_slot()

            # 4. After explicitly supported restart via startup(): sessions and executors work again
            mgr.startup()
            self.assertTrue(mgr.is_started())
            self.assertFalse(mgr.is_shutting_down())
            self.assertIsNotNone(mgr._io_executor)
            self.assertIsNotNone(mgr._stream_executor)
            s_restart = mgr.create_session(kind="restarted")
            self.assertFalse(s_restart.is_cancelled())
            self.assertEqual(await mgr.run_blocking(lambda: "restarted_ok", session=s_restart), "restarted_ok")
            s_restart.close()
            self.assertEqual(mgr.get_metrics()["active_sessions"], 0)
        finally:
            mgr.shutdown(wait=True, cancel_futures=True)

    async def test_15_task_plan_generate_stream_comprehensive(self) -> None:
        """Direct tests for POST /task-plans/generate/stream: ordering, errors, masking, timeout, disconnect, slot release."""
        import sqlite3

        # 1. Normal progressive SSE events and ordering
        req_model = self.main.TaskPlanGenerateRequest(
            goal="Audit system readiness and compile report",
            use_llm=False,
        )
        resp = await self.main.api_generate_task_plan_stream(req_model, _FakeAsyncRequest())
        events = await _collect_sse(resp)
        names = [e[0] for e in events]
        self.assertEqual(names, ["task_plan_started", "task_plan_generated", "task_plan_validated"])
        self.assertIn("plan_id", events[1][1])
        self.assertIn("plan", events[2][1])
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

        # 2. Domain validation error -> emits single task_error
        bad_req = self.main.TaskPlanGenerateRequest(goal="   ", use_llm=False)
        resp_val = await self.main.api_generate_task_plan_stream(bad_req, _FakeAsyncRequest())
        val_events = await _collect_sse(resp_val)
        self.assertEqual([e[0] for e in val_events], ["task_plan_started", "task_error"])
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

        # 3. Unexpected RuntimeError with secret/stack trace -> masked task_error, no secret leak
        def boom_runtime(**_kw):
            raise RuntimeError("Traceback (most recent call last):\nSecret api_key=AIzaSySecretKey999999 leaked")

        with patch.object(self.main, "generate_task_plan", side_effect=boom_runtime):
            resp_rt = await self.main.api_generate_task_plan_stream(req_model, _FakeAsyncRequest())
            rt_events = await _collect_sse(resp_rt)
        self.assertEqual([e[0] for e in rt_events], ["task_plan_started", "task_error"])
        self.assertNotIn("AIzaSy", rt_events[-1][1]["detail"])
        self.assertNotIn("Traceback", rt_events[-1][1]["detail"])
        self.assertEqual(rt_events[-1][1]["detail"], "Task plan generation failed due to an internal error.")

        # 4. Unexpected sqlite3.Error -> safe database error message, no raw SQL/schema leak
        def boom_sqlite(**_kw):
            raise sqlite3.OperationalError("no such table: internal_secret_tokens_table")

        with patch.object(self.main, "generate_task_plan", side_effect=boom_sqlite):
            resp_sql = await self.main.api_generate_task_plan_stream(req_model, _FakeAsyncRequest())
            sql_events = await _collect_sse(resp_sql)
        self.assertEqual([e[0] for e in sql_events], ["task_plan_started", "task_error"])
        self.assertNotIn("internal_secret_tokens_table", sql_events[-1][1]["detail"])
        self.assertIn("Database error", sql_events[-1][1]["detail"])

        # 5. Timeout -> emits single task_error and releases slot
        self.main.async_runtime.gemini_turn_timeout = 0.08
        gate = threading.Event()

        def slow_plan(**_kw):
            gate.wait(timeout=1.0)
            return {"id": "p1", "tasks": [], "phases": []}

        try:
            with patch.object(self.main, "generate_task_plan", side_effect=slow_plan):
                resp_to = await self.main.api_generate_task_plan_stream(req_model, _FakeAsyncRequest())
                to_events = await _collect_sse(resp_to)
        finally:
            gate.set()
            self.main.async_runtime.gemini_turn_timeout = 5.0
        self.assertEqual([e[0] for e in to_events], ["task_plan_started", "task_error"])
        self.assertIn("timed out", to_events[-1][1]["detail"].lower())
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

        # 6. Client disconnect mid-generation -> stops without terminal event and releases slot
        disc = False
        disc_gate = threading.Event()

        def disconnecting_plan(**_kw):
            nonlocal disc
            disc = True
            disc_gate.wait(timeout=0.5)
            return {"id": "p2", "tasks": [], "phases": []}

        try:
            with patch.object(self.main, "generate_task_plan", side_effect=disconnecting_plan):
                resp_disc = await self.main.api_generate_task_plan_stream(
                    req_model,
                    _FakeAsyncRequest(disconnected_fn=lambda: disc),
                )
                disc_events = await _collect_sse(resp_disc)
        finally:
            disc_gate.set()
        disc_names = [e[0] for e in disc_events]
        self.assertNotIn("task_plan_validated", disc_names)
        self.assertNotIn("task_error", disc_names)
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

    async def test_16_proactive_and_daily_briefing_streams_comprehensive(self) -> None:
        """Direct tests for GET /proactive/stream and POST /daily-briefing/stream."""
        import sqlite3

        # Verify both routes are registered on FastAPI app
        route_pairs = {(method, path) for method, path, _fn, _kw in self.main.app.routes}
        self.assertIn(("GET", "/proactive/stream"), route_pairs)
        self.assertIn(("POST", "/daily-briefing/stream"), route_pairs)

        # 1. Normal completion ordering (GET /proactive/stream and POST /daily-briefing/stream)
        resp_get = await self.main.api_proactive_stream(_FakeAsyncRequest(), force_refresh=False, timezone="UTC")
        get_events = await _collect_sse(resp_get)
        get_names = [e[0] for e in get_events]
        self.assertEqual(get_names[0], "briefing_started")
        self.assertIn("briefing_completed", get_names)
        self.assertIn("priorities_updated", get_names)
        self.assertIn("project_health_updated", get_names)
        self.assertEqual(get_names[-1], "scheduler_status")
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

        resp_post = await self.main.api_proactive_stream(_FakeAsyncRequest(), force_refresh=True, timezone="UTC")
        post_events = await _collect_sse(resp_post)
        post_names = [e[0] for e in post_events]
        self.assertEqual(post_names[0], "briefing_started")
        self.assertEqual(post_names[-1], "scheduler_status")

        # 2. ProactiveValidationError -> emits single task_error
        with patch.object(
            self.main,
            "generate_daily_briefing",
            side_effect=proactive_intelligence.ProactiveValidationError("Invalid timezone identifier."),
        ):
            resp_val = await self.main.api_proactive_stream(_FakeAsyncRequest(), force_refresh=True, timezone="Invalid/TZ")
            val_events = await _collect_sse(resp_val)
        self.assertEqual([e[0] for e in val_events], ["briefing_started", "task_error"])
        self.assertEqual(val_events[-1][1]["detail"], "Invalid timezone identifier.")

        # 3. Unexpected RuntimeError & sqlite3.Error -> masked task_error, no secret/schema leakage
        with patch.object(
            self.main,
            "generate_daily_briefing",
            side_effect=RuntimeError("Crash with Bearer secret_jwt_token_12345"),
        ):
            resp_rt = await self.main.api_proactive_stream(_FakeAsyncRequest(), force_refresh=True, timezone="UTC")
            rt_events = await _collect_sse(resp_rt)
        self.assertEqual([e[0] for e in rt_events], ["briefing_started", "task_error"])
        self.assertNotIn("secret_jwt_token_12345", rt_events[-1][1]["detail"])
        self.assertEqual(rt_events[-1][1]["detail"], "Proactive intelligence stream encountered an internal error.")

        with patch.object(
            self.main,
            "generate_proactive_suggestions",
            side_effect=sqlite3.DatabaseError("corrupt page in confidential_table"),
        ):
            resp_sql = await self.main.api_proactive_stream(_FakeAsyncRequest(), force_refresh=False, timezone="UTC")
            sql_events = await _collect_sse(resp_sql)
        self.assertEqual(sql_events[-1][0], "task_error")
        self.assertNotIn("confidential_table", sql_events[-1][1]["detail"])
        self.assertIn("Database error", sql_events[-1][1]["detail"])

        # 4. Client disconnect mid-stream -> stops cleanly, no scheduler_status or task_error, slot released
        proactive_disc = False
        resp_disc = await self.main.api_proactive_stream(
            _FakeAsyncRequest(disconnected_fn=lambda: proactive_disc),
            force_refresh=False,
            timezone="UTC",
        )
        collected_disc = []
        async for raw in resp_disc.body_iterator:
            for ev in parse_sse_frames([raw]):
                collected_disc.append(ev)
                if ev[0] == "briefing_completed":
                    proactive_disc = True
        disc_names = [e[0] for e in collected_disc]
        self.assertIn("briefing_completed", disc_names)
        self.assertNotIn("scheduler_status", disc_names)
        self.assertNotIn("task_error", disc_names)
        self.assertEqual(self.main.async_runtime.get_metrics()["active_streams"], 0)

    async def test_17_chat_stream_normal_completion_vs_mid_stream_disconnect_persistence(self) -> None:
        """Completed chat streams persist the assistant reply; mid-stream disconnects do NOT save incomplete replies."""
        # Part A: Normal completion persists both user message and assistant reply
        def complete_stream(_client, _kw):
            return _ClosingIterableStream(lambda: iter([_Chunk("Complete "), _Chunk("assistant reply.")]))

        p1, p2, _ = self._install_mock_genai(complete_stream)
        with p1, p2:
            resp_ok = await self.main.chat_stream(
                _FakeAsyncRequest(),
                self.main.ChatRequest(message="Complete turn question", research_mode=False),
            )
            ok_events = await _collect_sse(resp_ok)

        self.assertEqual(ok_events[-1][0], "done")
        ok_conv_id = ok_events[0][1]["conversation_id"]
        ok_msgs = conversations.get_conversation_messages_db(ok_conv_id, custom_db_path=self.db_path)
        self.assertEqual(len(ok_msgs), 2)
        self.assertEqual(ok_msgs[0]["role"], "user")
        self.assertEqual(ok_msgs[0]["content"], "Complete turn question")
        self.assertEqual(ok_msgs[1]["role"], "assistant")
        self.assertEqual(ok_msgs[1]["content"], "Complete assistant reply.")

        # Part B: Mid-stream client disconnect after partial chunks does NOT persist incomplete assistant reply
        disconnected = False
        unblock = threading.Event()

        def partial_stream(_client, _kw):
            def _gen():
                yield _Chunk("Truncated half-sentence ")
                unblock.wait(timeout=2.0)
                yield _Chunk("that never finished.")
            return _ClosingIterableStream(_gen)

        p1b, p2b, _ = self._install_mock_genai(partial_stream)
        try:
            with p1b, p2b:
                resp_disc = await self.main.chat_stream(
                    _FakeAsyncRequest(disconnected_fn=lambda: disconnected),
                    self.main.ChatRequest(message="Interrupted turn question", research_mode=False),
                )
                disc_events = []
                async for raw in resp_disc.body_iterator:
                    for ev in parse_sse_frames([raw]):
                        disc_events.append(ev)
                        if ev[0] == "chunk":
                            disconnected = True
        finally:
            unblock.set()

        disc_names = [e[0] for e in disc_events]
        self.assertIn("chunk", disc_names)
        self.assertNotIn("done", disc_names)
        disc_conv_id = disc_events[0][1]["conversation_id"]
        disc_msgs = conversations.get_conversation_messages_db(disc_conv_id, custom_db_path=self.db_path)
        # Only the user prompt is stored; incomplete assistant text is NOT stored as a completed assistant message
        self.assertEqual(len(disc_msgs), 1)
        self.assertEqual(disc_msgs[0]["role"], "user")
        self.assertEqual(disc_msgs[0]["content"], "Interrupted turn question")


if __name__ == "__main__":
    unittest.main()
