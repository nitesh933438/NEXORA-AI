"""Optional Redis Coordination Store for NEXORA AI (Phase 8).

Provides distributed sliding-window rate limiting, token-revocation cache, and cross-worker
pubsub fanout when `REDIS_URL` and the `redis` package are present.
Degrades cleanly to in-process/SQLite behavior when unconfigured or offline.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Optional

logger = logging.getLogger("nexora.redis_store")


class RedisCoordinationStore:
    def __init__(self, redis_url: Optional[str] = None) -> None:
        self._explicit_url = redis_url
        self._lock = threading.RLock()
        self._client: Any = None
        self._local_revocations: dict[str, float] = {}

    @property
    def redis_url(self) -> str:
        if self._explicit_url is not None:
            return self._explicit_url.strip()
        return (os.getenv("REDIS_URL") or "").strip()

    @property
    def is_configured(self) -> bool:
        url = self.redis_url.lower()
        return url.startswith("redis://") or url.startswith("rediss://")

    def _get_client(self) -> Any:
        if not self.is_configured:
            return None
        with self._lock:
            if self._client is not None:
                return self._client
            try:
                import redis  # type: ignore
            except ImportError:
                return None
            self._client = redis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=2.0,
                socket_timeout=2.0,
            )
            return self._client

    def check_health(self) -> dict[str, Any]:
        if not self.is_configured:
            return {
                "configured": False,
                "available": False,
                "mode": "in_process_sqlite_fallback",
                "error": None,
            }
        client = self._get_client()
        if client is None:
            return {
                "configured": True,
                "available": False,
                "mode": "in_process_sqlite_fallback",
                "error": "redis Python package is not installed.",
            }
        try:
            pong = bool(client.ping())
            return {
                "configured": True,
                "available": pong,
                "mode": "redis" if pong else "in_process_sqlite_fallback",
                "error": None if pong else "PING returned falsy",
            }
        except Exception as exc:
            return {
                "configured": True,
                "available": False,
                "mode": "in_process_sqlite_fallback",
                "error": type(exc).__name__,
            }

    def sliding_window_allow(
        self,
        bucket_key: str,
        *,
        limit: int,
        window_seconds: float,
        now: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """Atomic sorted-set sliding window check in Redis; returns None if Redis is unavailable."""
        client = self._get_client()
        if client is None:
            return None
        ts = time.time() if now is None else float(now)
        cutoff = ts - float(window_seconds)
        rkey = f"nexora:rl:{bucket_key}"
        member = f"{ts:.6f}:{time.monotonic_ns()}"
        try:
            pipe = client.pipeline()
            pipe.zremrangebyscore(rkey, "-inf", cutoff)
            pipe.zcard(rkey)
            _, current_count = pipe.execute()
            count = int(current_count or 0)
            if count >= int(limit):
                oldest_items = client.zrange(rkey, 0, 0, withscores=True)
                oldest = float(oldest_items[0][1]) if oldest_items else ts
                retry_after = max(1, int((oldest + window_seconds) - ts + 0.999))
                return {
                    "allowed": False,
                    "limit": int(limit),
                    "remaining": 0,
                    "retry_after_seconds": retry_after,
                    "reset_epoch": int(oldest + window_seconds + 0.999),
                    "backend_used": "redis",
                }
            pipe2 = client.pipeline()
            pipe2.zadd(rkey, {member: ts})
            pipe2.expire(rkey, max(2, int(window_seconds) + 5))
            pipe2.execute()
            remaining = max(0, int(limit) - (count + 1))
            return {
                "allowed": True,
                "limit": int(limit),
                "remaining": remaining,
                "retry_after_seconds": 0,
                "reset_epoch": int(ts + window_seconds + 0.999),
                "backend_used": "redis",
            }
        except Exception as exc:
            logger.debug("Redis rate-limit fallback triggered: %s", type(exc).__name__)
            return None

    def mark_token_revoked(self, token_hash: str, ttl_seconds: int = 86400) -> str:
        clean_hash = (token_hash or "").strip()
        if not clean_hash:
            return "ignored"
        exp = time.time() + max(60, int(ttl_seconds))
        with self._lock:
            self._local_revocations[clean_hash] = exp
        client = self._get_client()
        if client is not None:
            try:
                client.setex(f"nexora:revoked:{clean_hash}", max(60, int(ttl_seconds)), "1")
                return "redis"
            except Exception:
                pass
        return "local_cache"

    def is_token_revoked(self, token_hash: str) -> bool:
        clean_hash = (token_hash or "").strip()
        if not clean_hash:
            return False
        now_ts = time.time()
        with self._lock:
            local_exp = self._local_revocations.get(clean_hash)
            if local_exp is not None:
                if local_exp > now_ts:
                    return True
                self._local_revocations.pop(clean_hash, None)
        client = self._get_client()
        if client is not None:
            try:
                return bool(client.exists(f"nexora:revoked:{clean_hash}"))
            except Exception:
                pass
        return False

    def publish_event(self, channel: str, payload: dict[str, Any]) -> bool:
        client = self._get_client()
        if client is None:
            return False
        try:
            client.publish(f"nexora:events:{channel}", json.dumps(payload, ensure_ascii=False))
            return True
        except Exception:
            return False


redis_coordination_store = RedisCoordinationStore()
