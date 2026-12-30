"""Persistent, Trusted-Proxy-Aware API Request Throttling for NEXORA AI (Phase 24).

Security & Architecture Properties:
- Shared SQLite WAL storage backend by default (`api_rate_limit_events`) using
  atomic `BEGIN IMMEDIATE` transactions so limits remain consistent across
  multiple worker processes on the same host.
  (Deployment note: for multi-host horizontal scaling behind a load balancer,
  configure a shared network store such as Redis or upstream edge throttling.)
- Trusted proxy enforcement (`NEXORA_TRUSTED_PROXIES`): NEVER trusts arbitrary
  `X-Forwarded-For` or `X-Real-IP` headers unless the direct peer socket IP is
  explicitly listed in `NEXORA_TRUSTED_PROXIES`.
- Safe storage-failure handling (`NEXORA_RATE_LIMIT_FAILURE_MODE`):
  * `degrade_memory` (default): degrades to a bounded in-process sliding window
    and emits a redacted warning so rate limits remain active during transient
    storage errors (never fails wide-open).
  * `fail_closed`: rejects requests with HTTP 503 when rate-limit storage fails.
- Route-dependency integration (`require_rate_limit`): runs strictly BEFORE
  route execution so SSE `StreamingResponse` connections on `/chat/stream` are
  never buffered or interrupted by ASGI middleware.
- Zero sensitive-data logging: never logs credentials, Bearer tokens, cookies,
  or user prompts; hashes client identifiers before persisting bucket keys.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import ipaddress
import logging
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable

try:
    from fastapi import Depends, HTTPException, Request
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(
            self,
            status_code: int,
            detail: str = "",
            headers: dict[str, str] | None = None,
        ):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail
            self.headers = headers or {}

    def Depends(dependency: Any = None) -> Any:  # type: ignore[misc]
        return dependency

    Request = Any  # type: ignore[misc, assignment]

try:
    from ..database import get_db_connection
    from .auth import record_security_audit_event
except ImportError:
    from backend.app.database import get_db_connection
    from backend.app.security.auth import record_security_audit_event

logger = logging.getLogger("nexora.security.rate_limit")


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    default_limit: int
    default_window_seconds: float
    env_limit_var: str
    env_window_var: str
    scope_by_principal: bool = False


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: int
    reset_epoch: int
    backend_used: str
    degraded: bool = False


RATE_LIMIT_POLICIES: dict[str, RateLimitPolicy] = {
    "auth_bootstrap": RateLimitPolicy(
        name="auth_bootstrap",
        default_limit=10,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_AUTH_BOOTSTRAP_LIMIT",
        env_window_var="NEXORA_RL_AUTH_BOOTSTRAP_WINDOW",
        scope_by_principal=False,
    ),
    "auth_revoke": RateLimitPolicy(
        name="auth_revoke",
        default_limit=20,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_AUTH_REVOKE_LIMIT",
        env_window_var="NEXORA_RL_AUTH_REVOKE_WINDOW",
        scope_by_principal=True,
    ),
    "ai_chat": RateLimitPolicy(
        name="ai_chat",
        default_limit=30,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_AI_CHAT_LIMIT",
        env_window_var="NEXORA_RL_AI_CHAT_WINDOW",
        scope_by_principal=True,
    ),
    "ai_research": RateLimitPolicy(
        name="ai_research",
        default_limit=10,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_AI_RESEARCH_LIMIT",
        env_window_var="NEXORA_RL_AI_RESEARCH_WINDOW",
        scope_by_principal=True,
    ),
    "mobile_disconnect": RateLimitPolicy(
        name="mobile_disconnect",
        default_limit=20,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_MOBILE_DISCONNECT_LIMIT",
        env_window_var="NEXORA_RL_MOBILE_DISCONNECT_WINDOW",
        scope_by_principal=False,
    ),
    "sensitive_ops": RateLimitPolicy(
        name="sensitive_ops",
        default_limit=30,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_SENSITIVE_OPS_LIMIT",
        env_window_var="NEXORA_RL_SENSITIVE_OPS_WINDOW",
        scope_by_principal=True,
    ),
    "file_upload": RateLimitPolicy(
        name="file_upload",
        default_limit=20,
        default_window_seconds=60.0,
        env_limit_var="NEXORA_RL_FILE_UPLOAD_LIMIT",
        env_window_var="NEXORA_RL_FILE_UPLOAD_WINDOW",
        scope_by_principal=True,
    ),
}


def is_rate_limiting_enabled() -> bool:
    # Production throttling is a security control, not an optional performance
    # setting. Ignore attempts to disable it in production deployments.
    if (os.getenv("NEXORA_ENV") or "development").strip().lower() == "production":
        return True
    raw = (os.getenv("NEXORA_RATE_LIMIT_ENABLED") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def get_rate_limit_backend_name() -> str:
    raw = (os.getenv("NEXORA_RATE_LIMIT_BACKEND") or "sqlite").strip().lower()
    if raw in {"sqlite", "memory", "redis"}:
        return raw
    return "sqlite"


def get_rate_limit_failure_mode() -> str:
    raw = (os.getenv("NEXORA_RATE_LIMIT_FAILURE_MODE") or "degrade_memory").strip().lower()
    return raw if raw in {"degrade_memory", "fail_closed"} else "degrade_memory"


def _parse_positive_int(raw: str | None, default: int, *, minimum: int = 1, maximum: int = 10000) -> int:
    if not raw or not raw.strip():
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def _parse_positive_float(
    raw: str | None,
    default: float,
    *,
    minimum: float = 1.0,
    maximum: float = 86400.0,
) -> float:
    if not raw or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, val))


def resolve_policy_limits(policy_name: str) -> tuple[int, float]:
    policy = RATE_LIMIT_POLICIES.get(policy_name)
    if policy is None:
        return 30, 60.0
    limit = _parse_positive_int(os.getenv(policy.env_limit_var), policy.default_limit)
    window = _parse_positive_float(os.getenv(policy.env_window_var), policy.default_window_seconds)
    return limit, window


def _parse_trusted_proxy_networks(
    raw_proxies: str | None = None,
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    raw = raw_proxies if raw_proxies is not None else (os.getenv("NEXORA_TRUSTED_PROXIES") or "")
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw.split(","):
        clean = item.strip()
        if not clean:
            continue
        try:
            networks.append(ipaddress.ip_network(clean, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid entry in NEXORA_TRUSTED_PROXIES.")
    return networks


def _parse_ip(raw_ip: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not raw_ip:
        return None
    clean = raw_ip.strip()
    if clean.startswith("[") and "]" in clean:
        clean = clean[1 : clean.index("]")]
    if "%" in clean:
        clean = clean.split("%", 1)[0]
    try:
        return ipaddress.ip_address(clean)
    except ValueError:
        return None


def _is_trusted_proxy(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if ip_obj is None or not trusted_networks:
        return False
    return any(ip_obj in net for net in trusted_networks)


def resolve_client_ip(
    request: Request,
    *,
    trusted_proxies_override: str | None = None,
) -> str:
    """Resolve client IP safely, trusting forwarded headers ONLY from configured trusted proxies."""
    client = getattr(request, "client", None)
    peer_host = (getattr(client, "host", None) or "").strip()
    peer_ip = _parse_ip(peer_host)
    trusted_networks = _parse_trusted_proxy_networks(trusted_proxies_override)

    # Default / untrusted direct peer: NEVER trust arbitrary X-Forwarded-For or X-Real-IP headers.
    if not _is_trusted_proxy(peer_ip, trusted_networks):
        return (str(peer_ip) if peer_ip is not None else (peer_host or "unknown"))[:64]

    headers = getattr(request, "headers", None) or {}
    xff = (headers.get("x-forwarded-for") or "").strip()
    if xff:
        # Walk right-to-left: skip trusted proxies to find the first untrusted client IP.
        candidates = [part.strip() for part in xff.split(",") if part.strip()]
        for raw_candidate in reversed(candidates):
            parsed = _parse_ip(raw_candidate)
            if parsed is None:
                continue
            if not _is_trusted_proxy(parsed, trusted_networks):
                return str(parsed)[:64]

    x_real_ip = _parse_ip(headers.get("x-real-ip"))
    if x_real_ip is not None and not _is_trusted_proxy(x_real_ip, trusted_networks):
        return str(x_real_ip)[:64]

    return (str(peer_ip) if peer_ip is not None else (peer_host or "unknown"))[:64]


def _hash_identifier(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _extract_non_secret_principal_fingerprint(request: Request) -> str:
    """Derive an opaque, non-reversible fingerprint for per-client rate isolation without storing secrets."""
    headers = getattr(request, "headers", None) or {}
    auth_header = (headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return f"tok:{_hash_identifier(token)}"
    x_token = (headers.get("x-nexora-token") or "").strip()
    if x_token:
        return f"tok:{_hash_identifier(x_token)}"
    dev_token = (headers.get("x-nexora-device-token") or "").strip()
    if dev_token:
        return f"dev:{_hash_identifier(dev_token)}"
    return "anon"


def init_rate_limit_schema(custom_db_path: Path | None = None) -> None:
    """Initialize SQLite sliding-window throttling table in the shared WAL database."""
    with get_db_connection(custom_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_rate_limit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bucket_key TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_rate_limit_bucket_time
            ON api_rate_limit_events(bucket_key, created_at);
            """
        )
        conn.commit()


class MemorySlidingWindowStore:
    """Thread-safe in-process sliding-window rate limiter (used for memory mode or degraded fallback)."""

    def __init__(self, max_buckets: int = 10_000) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_buckets = max_buckets

    def check_and_record(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: float,
        now: float | None = None,
    ) -> RateLimitDecision:
        ts = time.time() if now is None else float(now)
        cutoff = ts - window_seconds
        with self._lock:
            if len(self._buckets) >= self._max_buckets and bucket_key not in self._buckets:
                # Prune stale buckets before accepting new keys to bound memory usage
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
                if len(self._buckets) >= self._max_buckets:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]

            dq = self._buckets.get(bucket_key)
            if dq is None:
                dq = deque()
                self._buckets[bucket_key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                oldest = dq[0]
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - ts)))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    reset_epoch=int(math.ceil(oldest + window_seconds)),
                    backend_used="memory",
                )

            dq.append(ts)
            remaining = max(0, limit - len(dq))
            reset_epoch = int(math.ceil(dq[0] + window_seconds))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_seconds=0,
                reset_epoch=reset_epoch,
                backend_used="memory",
            )

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


class SqliteSlidingWindowStore:
    """Multi-worker-safe SQLite WAL sliding-window rate limiter using atomic transactions."""

    def __init__(self, custom_db_path: Path | None = None) -> None:
        self._custom_db_path = custom_db_path
        self._schema_lock = threading.Lock()
        self._initialized_paths: set[str] = set()

    def _ensure_schema(self, db_path: Path | None) -> None:
        key = str(db_path or "default")
        if key in self._initialized_paths:
            return
        with self._schema_lock:
            if key not in self._initialized_paths:
                init_rate_limit_schema(db_path)
                self._initialized_paths.add(key)

    def check_and_record(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: float,
        now: float | None = None,
        custom_db_path: Path | None = None,
    ) -> RateLimitDecision:
        target_db = custom_db_path if custom_db_path is not None else self._custom_db_path
        self._ensure_schema(target_db)
        ts = time.time() if now is None else float(now)
        cutoff = ts - window_seconds

        conn = get_db_connection(target_db)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM api_rate_limit_events WHERE bucket_key = ? AND created_at <= ?",
                (bucket_key, cutoff),
            )
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(created_at) AS oldest
                FROM api_rate_limit_events
                WHERE bucket_key = ? AND created_at > ?
                """,
                (bucket_key, cutoff),
            ).fetchone()
            count = int(row["cnt"]) if row is not None else 0
            oldest = float(row["oldest"]) if (row is not None and row["oldest"] is not None) else ts

            if count >= limit:
                conn.commit()
                retry_after = max(1, int(math.ceil((oldest + window_seconds) - ts)))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    retry_after_seconds=retry_after,
                    reset_epoch=int(math.ceil(oldest + window_seconds)),
                    backend_used="sqlite",
                )

            conn.execute(
                "INSERT INTO api_rate_limit_events (bucket_key, created_at) VALUES (?, ?)",
                (bucket_key, ts),
            )
            conn.commit()
            remaining = max(0, limit - (count + 1))
            earliest_after = oldest if count > 0 else ts
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                retry_after_seconds=0,
                reset_epoch=int(math.ceil(earliest_after + window_seconds)),
                backend_used="sqlite",
            )
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def clear(self, custom_db_path: Path | None = None) -> None:
        target_db = custom_db_path if custom_db_path is not None else self._custom_db_path
        try:
            self._ensure_schema(target_db)
            with get_db_connection(target_db) as conn:
                conn.execute("DELETE FROM api_rate_limit_events")
                conn.commit()
        except sqlite3.Error as exc:
            logger.warning("Failed to clear SQLite rate limit store: %s", exc)


_MEMORY_STORE = MemorySlidingWindowStore()
_SQLITE_STORE = SqliteSlidingWindowStore()


def reset_rate_limiter(custom_db_path: Path | None = None) -> None:
    """Clear both in-memory and SQLite rate-limit state (intended for isolated test suites)."""
    _MEMORY_STORE.clear()
    _SQLITE_STORE._initialized_paths.clear()
    _SQLITE_STORE.clear(custom_db_path=custom_db_path)


def check_request_rate_limit(
    request: Request,
    *,
    policy_name: str,
    limit: int | None = None,
    window_seconds: float | None = None,
    now: float | None = None,
    custom_db_path: Path | None = None,
    backend_override: str | None = None,
    failure_mode_override: str | None = None,
    trusted_proxies_override: str | None = None,
) -> RateLimitDecision:
    """Evaluate and enforce rate limits for an incoming request, raising HTTP 429 or 503 on violation/failure."""
    effective_limit, effective_window = resolve_policy_limits(policy_name)
    if limit is not None:
        effective_limit = max(1, int(limit))
    if window_seconds is not None:
        effective_window = max(1.0, float(window_seconds))

    if not is_rate_limiting_enabled():
        return RateLimitDecision(
            allowed=True,
            limit=effective_limit,
            remaining=effective_limit,
            retry_after_seconds=0,
            reset_epoch=int(time.time() + effective_window),
            backend_used="disabled",
        )

    policy = RATE_LIMIT_POLICIES.get(policy_name)
    client_ip = resolve_client_ip(request, trusted_proxies_override=trusted_proxies_override)
    ip_hash = _hash_identifier(client_ip)

    if policy and policy.scope_by_principal:
        principal_fp = _extract_non_secret_principal_fingerprint(request)
        bucket_key = f"{policy_name}:ip:{ip_hash}:{principal_fp}"
    else:
        bucket_key = f"{policy_name}:ip:{ip_hash}"

    backend = backend_override or get_rate_limit_backend_name()
    failure_mode = failure_mode_override or get_rate_limit_failure_mode()

    decision: RateLimitDecision | None = None
    if backend == "redis":
        try:
            try:
                from ..redis_store import redis_coordination_store
            except ImportError:
                from backend.app.redis_store import redis_coordination_store
            redis_res = redis_coordination_store.sliding_window_allow(
                bucket_key,
                limit=effective_limit,
                window_seconds=effective_window,
                now=now,
            )
            if redis_res is not None:
                decision = RateLimitDecision(
                    allowed=bool(redis_res["allowed"]),
                    limit=int(redis_res["limit"]),
                    remaining=int(redis_res["remaining"]),
                    retry_after_seconds=int(redis_res["retry_after_seconds"]),
                    reset_epoch=int(redis_res["reset_epoch"]),
                    backend_used="redis",
                )
        except Exception:
            decision = None

    if decision is not None:
        pass
    elif backend == "redis" and failure_mode == "fail_closed":
        # Redis is the configured shared limiter in production. Do not silently
        # fall back to per-process SQLite when the shared store is unavailable.
        raise HTTPException(
            status_code=503,
            detail="Shared request-throttling storage is temporarily unavailable. Please retry shortly.",
            headers={"Retry-After": "5"},
        )
    elif backend == "memory":
        decision = _MEMORY_STORE.check_and_record(
            bucket_key,
            limit=effective_limit,
            window_seconds=effective_window,
            now=now,
        )
    else:
        try:
            decision = _SQLITE_STORE.check_and_record(
                bucket_key,
                limit=effective_limit,
                window_seconds=effective_window,
                now=now,
                custom_db_path=custom_db_path,
            )
        except Exception as exc:
            logger.warning(
                "Rate-limit SQLite backend failed for policy=%s mode=%s error=%s",
                policy_name,
                failure_mode,
                type(exc).__name__,
            )
            if failure_mode == "fail_closed":
                raise HTTPException(
                    status_code=503,
                    detail="Request throttling storage is temporarily unavailable. Please retry shortly.",
                    headers={"Retry-After": "5"},
                ) from exc
            mem_decision = _MEMORY_STORE.check_and_record(
                bucket_key,
                limit=effective_limit,
                window_seconds=effective_window,
                now=now,
            )
            decision = RateLimitDecision(
                allowed=mem_decision.allowed,
                limit=mem_decision.limit,
                remaining=mem_decision.remaining,
                retry_after_seconds=mem_decision.retry_after_seconds,
                reset_epoch=mem_decision.reset_epoch,
                backend_used="memory_degraded",
                degraded=True,
            )

    if not decision.allowed:
        endpoint = getattr(getattr(request, "url", None), "path", f"policy:{policy_name}")
        method = str(getattr(request, "method", "POST")).upper()
        record_security_audit_event(
            event_type="rate_limit_exceeded",
            actor_id=f"ip_hash:{ip_hash[:12]}",
            scope_required=policy_name,
            endpoint=str(endpoint),
            method=method,
            status="denied_429",
            details=(
                f"policy={policy_name} limit={decision.limit}/{int(effective_window)}s "
                f"retry_after={decision.retry_after_seconds}s backend={decision.backend_used}"
            ),
            custom_db_path=custom_db_path,
        )
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded for {policy_name}. "
                f"Retry after {decision.retry_after_seconds} seconds."
            ),
            headers={
                "Retry-After": str(decision.retry_after_seconds),
                "X-RateLimit-Limit": str(decision.limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(decision.reset_epoch),
            },
        )

    return decision


def require_rate_limit(policy_name: str) -> Callable[[Request], RateLimitDecision]:
    """FastAPI route dependency enforcing request throttling prior to handler execution."""

    def _dependency(request: Request) -> RateLimitDecision:
        return check_request_rate_limit(request, policy_name=policy_name)

    return _dependency
