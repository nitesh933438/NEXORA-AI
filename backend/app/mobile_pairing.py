"""Phase 6 — Secure Mobile Pairing, Paired Device Registry & Companion Voice Security.

Implements:
1. Cryptographically random one-time QR pairing challenges (default 120s TTL)
   bound to the issuing server origin and primary session, containing ONLY
   opaque single-use challenge/token references (never API keys, agent tokens,
   session cookies, or permanent device credentials).
2. Two-step trust approval:
   Phone claims challenge (reporting device_name + platform) -> Primary user
   explicitly approves or rejects -> Phone atomically redeems approved challenge
   once for a least-privilege per-device credential.
3. Persistent SQLite paired device registry storing PBKDF2-HMAC-SHA256 salted
   credential hashes (never plaintext), least-privilege permission scopes,
   revocation, and credential rotation.
4. Per-device authentication, cross-device isolation, replay/idempotency
   protection, Emergency Stop enforcement, and Phase 4/5 permission-gated
   mobile voice command execution.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Iterable
from urllib.parse import quote, urlparse

try:
    from fastapi import HTTPException, Request
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    Request = Any  # type: ignore[misc, assignment]

try:
    from .database import DB_PATH, db, get_db_connection
    from .personal_intelligence import create_personal_memory
    from .proactive_intelligence import generate_daily_briefing
    from .security.auth import (
        PermissionScope,
        init_security_schema,
        record_security_audit_event,
    )
    from .security.config import is_origin_allowed
    from .security.rate_limit import resolve_client_ip
    from .services.agent_client import windows_agent_manager
    from .task_intelligence import create_task, list_tasks
except ImportError:
    from backend.app.database import DB_PATH, db, get_db_connection
    from backend.app.personal_intelligence import create_personal_memory
    from backend.app.proactive_intelligence import generate_daily_briefing
    from backend.app.security.auth import (
        PermissionScope,
        init_security_schema,
        record_security_audit_event,
    )
    from backend.app.security.config import is_origin_allowed
    from backend.app.security.rate_limit import resolve_client_ip
    from backend.app.services.agent_client import windows_agent_manager
    from backend.app.task_intelligence import create_task, list_tasks

logger = logging.getLogger("nexora.mobile_pairing")

DEFAULT_PAIRING_TTL_SECONDS = 120.0
MIN_PAIRING_TTL_SECONDS = 0.05
MAX_PAIRING_TTL_SECONDS = 300.0
DEFAULT_PAIRING_MAX_ATTEMPTS = 5

DEFAULT_DEVICE_CREDENTIAL_TTL_SECONDS = 30 * 24 * 3600  # 30 days
PBKDF2_ITERATIONS = 100_000

# Strict least-privilege scope ceiling for paired mobile devices.
# Paired mobile devices MUST NEVER hold admin_config_ops, file_modification_ops,
# or direct sensitive_device_ops approval/execution privileges.
MOBILE_ALLOWED_SCOPES: tuple[str, ...] = (
    PermissionScope.READ_ONLY,
    PermissionScope.APP_OPERATIONS,
)
DEFAULT_MOBILE_SCOPES: tuple[str, ...] = (
    PermissionScope.READ_ONLY,
    PermissionScope.APP_OPERATIONS,
)
MOBILE_FORBIDDEN_SCOPES: frozenset[str] = frozenset(
    {
        PermissionScope.SENSITIVE_DEVICE_OPS,
        PermissionScope.FILE_MODIFICATION_OPS,
        PermissionScope.ADMIN_CONFIG_OPS,
    }
)

ALLOWED_MOBILE_PLATFORMS: frozenset[str] = frozenset(
    {
        "android",
        "ios",
        "ipados",
        "mobile_web",
        "pwa",
        "other",
    }
)

# Sliding-window rate limiting buckets (in-process)
_RATE_LOCK = threading.Lock()
_PAIRING_OP_LOCK = threading.RLock()
_RATE_BUCKETS: dict[str, deque[float]] = {}
_DEVICE_REVOCATION_HOOKS: list[Any] = []


def register_device_revocation_hook(hook: Any) -> None:
    """Register a callback(device_id, reason) invoked whenever a paired device is revoked."""
    if callable(hook) and hook not in _DEVICE_REVOCATION_HOOKS:
        _DEVICE_REVOCATION_HOOKS.append(hook)

MAX_CHALLENGES_PER_MINUTE = 15
MAX_CLAIMS_PER_MINUTE_PER_IP = 20
MAX_VOICE_COMMANDS_PER_MINUTE_PER_DEVICE = 40

UNSAFE_VOICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(rm\s+-rf|rmdir\s+/s|del\s+/f|format\s+[a-z]:|mkfs)\b", re.IGNORECASE),
    re.compile(r"\b(powershell|pwsh|cmd\.exe|/bin/sh|/bin/bash|bash\s+-c|sh\s+-c|sudo\s+|su\s+-)\b", re.IGNORECASE),
    re.compile(r"\b(eval\s*\(|new\s+Function\s*\(|execSync|child_process|os\.system|subprocess\.)\b", re.IGNORECASE),
    re.compile(r"<\s*script\b|javascript:", re.IGNORECASE),
    re.compile(r"\b(drop\s+table|delete\s+from\s+\w+|truncate\s+table|union\s+select)\b", re.IGNORECASE),
    re.compile(r"\b(regedit|netsh|sc\s+delete|shutdown\s+-[sr]|taskkill\s+/f)\b", re.IGNORECASE),
    re.compile(r"(?:&&|\|\||;\s*(?:rm|del|curl|wget|bash|sh|python|node|powershell)\b|`[^`]+`|\$\([^)]+\))", re.IGNORECASE),
)

SENSITIVE_VOICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(api[_-]?key|apikey|secret[_-]?key|private[_-]?key|access[_-]?token|session[_-]?token|pairing[_-]?secret)\s*[:=is]+\s*\S+", re.IGNORECASE),
    re.compile(r"\b(password|passcode|pin)\s*(?:is|[:=])\s*\S+", re.IGNORECASE),
    re.compile(r"\b(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|nxr_dev_[0-9A-Za-z._-]+)\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}\b", re.IGNORECASE),
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_json_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return _sha256_hex(encoded)


def _hash_device_credential(raw_credential: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        raw_credential.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def _verify_device_credential_hash(raw_credential: str, stored_hash: str) -> bool:
    parts = (stored_hash or "").split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    salt_hex, expected_hex = parts[1], parts[2]
    try:
        candidate = _hash_device_credential(raw_credential, salt_hex=salt_hex)
    except ValueError:
        return False
    candidate_parts = candidate.split("$")
    if len(candidate_parts) != 3:
        return False
    return hmac.compare_digest(candidate_parts[2].encode("utf-8"), expected_hex.encode("utf-8"))


def reset_mobile_rate_limiters() -> None:
    """Clear in-memory rate limit buckets (intended for isolated test suites)."""
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()


def _check_rate_limit(bucket_key: str, *, limit: int, window_seconds: float = 60.0) -> None:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _RATE_LOCK:
        dq = _RATE_BUCKETS.get(bucket_key)
        if dq is None:
            dq = deque()
            _RATE_BUCKETS[bucket_key] = dq
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded for mobile pairing or companion operation. Please wait and retry.",
            )
        dq.append(now)


def normalize_server_origin(raw_origin: str) -> str:
    clean = (raw_origin or "").strip().rstrip("/")
    if not clean:
        raise ValueError("Server origin cannot be empty.")
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Server origin must be a valid http(s) origin.")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def resolve_bound_server_origin(request: Request, explicit_origin: str | None = None) -> str:
    """Resolve and validate the server origin bound to a pairing challenge."""
    if explicit_origin and explicit_origin.strip():
        candidate = normalize_server_origin(explicit_origin)
        if not is_origin_allowed(candidate):
            req_origin = request.headers.get("origin")
            req_host_origin = f"{request.url.scheme}://{request.url.netloc}".lower()
            if candidate != req_host_origin and candidate != (req_origin or "").strip().rstrip("/").lower():
                raise HTTPException(status_code=403, detail="Requested server_origin is not an allowed NEXORA origin.")
        return candidate

    header_origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if header_origin:
        return normalize_server_origin(header_origin)

    host_header = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip()
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").strip().lower()
    if host_header:
        return normalize_server_origin(f"{proto}://{host_header}")

    return normalize_server_origin(f"{request.url.scheme}://{request.url.netloc}")


def sanitize_device_name(raw_name: str) -> str:
    cleaned = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", (raw_name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 2 or len(cleaned) > 80:
        raise HTTPException(
            status_code=400,
            detail="Device name must be between 2 and 80 printable characters.",
        )
    return cleaned


def normalize_mobile_platform(raw_platform: str) -> str:
    clean = (raw_platform or "").strip().lower().replace(" ", "_")
    if clean in {"iphone", "ios_safari"}:
        clean = "ios"
    elif clean in {"android_chrome", "android_pwa"}:
        clean = "android"
    if clean not in ALLOWED_MOBILE_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported mobile platform '{raw_platform}'. Allowed: {sorted(ALLOWED_MOBILE_PLATFORMS)}",
        )
    return clean


def normalize_mobile_scopes(requested_scopes: Iterable[str] | None) -> list[str]:
    """Validate and bound scopes granted to a paired mobile device."""
    if requested_scopes is None:
        return sorted(DEFAULT_MOBILE_SCOPES)
    raw_list = [str(s).strip() for s in requested_scopes if str(s).strip()]
    if not raw_list:
        raise HTTPException(status_code=400, detail="At least one mobile permission scope is required.")

    for scope in raw_list:
        if scope in MOBILE_FORBIDDEN_SCOPES:
            raise HTTPException(
                status_code=403,
                detail=f"Scope '{scope}' cannot be granted to paired mobile devices.",
            )
        if scope not in MOBILE_ALLOWED_SCOPES:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown or unsupported mobile scope '{scope}'. Allowed: {list(MOBILE_ALLOWED_SCOPES)}",
            )

    normalized = set(raw_list)
    if PermissionScope.APP_OPERATIONS in normalized:
        normalized.add(PermissionScope.READ_ONLY)
    return sorted(normalized)


def init_mobile_companion_schema(custom_path: Path | None = None) -> None:
    """Safely initialize additive SQLite tables for Phase 6 mobile pairing and companion devices."""
    init_security_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS mobile_pairing_challenges (
                challenge_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL,
                poll_secret_hash TEXT NOT NULL,
                server_origin TEXT NOT NULL,
                created_by_token_id TEXT NOT NULL,
                requested_scopes_json TEXT NOT NULL,
                approved_scopes_json TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                attempt_count INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 5,
                claiming_device_name TEXT,
                claiming_platform TEXT,
                claim_secret_hash TEXT,
                paired_device_id TEXT,
                created_at_utc TEXT NOT NULL,
                created_at_epoch REAL NOT NULL,
                expires_at_utc TEXT NOT NULL,
                expires_at_epoch REAL NOT NULL,
                approved_by_token_id TEXT,
                approved_at_utc TEXT,
                redeemed_at_utc TEXT,
                notes TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_mobile_pairing_status_exp
            ON mobile_pairing_challenges(status, expires_at_epoch);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS paired_devices (
                device_id TEXT PRIMARY KEY,
                device_name TEXT NOT NULL,
                platform TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT,
                credential_hash TEXT NOT NULL,
                credential_version INTEGER NOT NULL DEFAULT 1,
                credential_expires_at REAL NOT NULL,
                permission_scopes TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                revoked_at TEXT,
                revoked_reason TEXT,
                paired_via_challenge_id TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_paired_devices_status
            ON paired_devices(status);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS mobile_voice_commands (
                command_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                command_text TEXT NOT NULL,
                intent_type TEXT NOT NULL,
                action_category TEXT NOT NULL,
                params_json TEXT NOT NULL,
                params_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                linked_action_id TEXT,
                result_json TEXT,
                created_at TEXT NOT NULL,
                confirmed_at TEXT,
                executed_at TEXT,
                UNIQUE(device_id, request_id),
                FOREIGN KEY(device_id) REFERENCES paired_devices(device_id) ON DELETE CASCADE
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_mobile_voice_commands_device
            ON mobile_voice_commands(device_id, created_at DESC);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS mobile_companion_device_states (
                device_id TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                notifications_permitted INTEGER NOT NULL DEFAULT 0,
                battery_saver_active INTEGER NOT NULL DEFAULT 0,
                network_type TEXT NOT NULL DEFAULT 'unknown',
                app_in_foreground INTEGER NOT NULL DEFAULT 1,
                reported_at_utc TEXT NOT NULL,
                FOREIGN KEY(device_id) REFERENCES paired_devices(device_id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()


def _client_ip(request: Request) -> str:
    return resolve_client_ip(request)


def _verify_challenge_origin_binding(
    request: Request,
    bound_origin: str,
    supplied_origin: str | None = None,
) -> None:
    """Verify request host / explicit server_origin matches the challenge's bound origin."""
    try:
        expected_norm = normalize_server_origin(bound_origin)
        expected_parsed = urlparse(expected_norm)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if supplied_origin and supplied_origin.strip():
        try:
            actual_norm = normalize_server_origin(supplied_origin)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if actual_norm != expected_norm:
            raise HTTPException(
                status_code=403,
                detail="Pairing challenge is bound to a different NEXORA server origin.",
            )

    req_origin = (request.headers.get("origin") or "").strip()
    if req_origin:
        if not is_origin_allowed(req_origin):
            raise HTTPException(status_code=403, detail="Cross-origin mobile pairing request denied.")
        req_origin_norm = normalize_server_origin(req_origin)
        if req_origin_norm == expected_norm:
            return

    host_header = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip().lower()
    if host_header and host_header != expected_parsed.netloc:
        raise HTTPException(
            status_code=403,
            detail="Pairing challenge cannot be redeemed against a different server host.",
        )


def create_pairing_challenge(
    *,
    request: Request,
    actor_token_id: str,
    ttl_seconds: float = DEFAULT_PAIRING_TTL_SECONDS,
    requested_scopes: Iterable[str] | None = None,
    server_origin: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Create a cryptographically random one-time QR pairing challenge."""
    _check_rate_limit(f"create_challenge:{actor_token_id}", limit=MAX_CHALLENGES_PER_MINUTE)
    init_mobile_companion_schema(custom_db_path)

    bounded_ttl = max(MIN_PAIRING_TTL_SECONDS, min(MAX_PAIRING_TTL_SECONDS, float(ttl_seconds)))
    bound_origin = resolve_bound_server_origin(request, server_origin)
    scopes = normalize_mobile_scopes(requested_scopes)

    challenge_id = f"pair_{secrets.token_urlsafe(12)}"
    pairing_token = secrets.token_urlsafe(24)  # 192 bits entropy, opaque single-use
    poll_secret = secrets.token_urlsafe(20)

    now_epoch = time.time()
    expires_epoch = now_epoch + bounded_ttl
    created_utc = datetime.fromtimestamp(now_epoch, tz=timezone.utc).isoformat()
    expires_utc = datetime.fromtimestamp(expires_epoch, tz=timezone.utc).isoformat()

    with get_db_connection(custom_db_path) as conn:
        conn.execute(
            """
            INSERT INTO mobile_pairing_challenges (
                challenge_id, token_hash, poll_secret_hash, server_origin,
                created_by_token_id, requested_scopes_json, status,
                attempt_count, max_attempts, created_at_utc, created_at_epoch,
                expires_at_utc, expires_at_epoch
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?, ?)
            """,
            (
                challenge_id,
                _sha256_hex(pairing_token),
                _sha256_hex(poll_secret),
                bound_origin,
                actor_token_id[:80],
                json.dumps(scopes),
                DEFAULT_PAIRING_MAX_ATTEMPTS,
                created_utc,
                now_epoch,
                expires_utc,
                expires_epoch,
            ),
        )
        conn.commit()

    qr_uri = (
        f"nexora://pair?v=1"
        f"&cid={quote(challenge_id, safe='')}"
        f"&t={quote(pairing_token, safe='')}"
        f"&origin={quote(bound_origin, safe='')}"
    )

    record_security_audit_event(
        event_type="mobile_pairing_challenge_created",
        actor_id=actor_token_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint="/mobile/pairing/challenges",
        method="POST",
        status="issued",
        details=f"challenge_id={challenge_id} origin={bound_origin} ttl={bounded_ttl}s",
        custom_db_path=custom_db_path,
    )

    return {
        "challenge_id": challenge_id,
        "pairing_token": pairing_token,
        "poll_secret": poll_secret,
        "server_origin": bound_origin,
        "requested_scopes": scopes,
        "status": "pending",
        "max_attempts": DEFAULT_PAIRING_MAX_ATTEMPTS,
        "created_at_utc": created_utc,
        "expires_at_utc": expires_utc,
        "expires_in_seconds": round(bounded_ttl, 2),
        "qr_uri": qr_uri,
        "qr_payload": {
            "v": 1,
            "challenge_id": challenge_id,
            "pairing_token": pairing_token,
            "server_origin": bound_origin,
            "expires_at_utc": expires_utc,
        },
    }


def _sync_expiry_if_needed(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    status = str(row["status"])
    now = time.time()
    if status in {"pending", "claimed_awaiting_approval", "approved"} and now > float(row["expires_at_epoch"]):
        conn.execute(
            "UPDATE mobile_pairing_challenges SET status = 'expired' WHERE challenge_id = ?",
            (row["challenge_id"],),
        )
        conn.commit()
        return "expired"
    return status


def _serialize_challenge_for_primary(row: sqlite3.Row, status_override: str | None = None) -> dict[str, Any]:
    effective_status = status_override or str(row["status"])
    try:
        req_scopes = json.loads(str(row["requested_scopes_json"]))
    except Exception:
        req_scopes = list(DEFAULT_MOBILE_SCOPES)
    try:
        app_scopes = json.loads(str(row["approved_scopes_json"])) if row["approved_scopes_json"] else None
    except Exception:
        app_scopes = None

    return {
        "challenge_id": str(row["challenge_id"]),
        "server_origin": str(row["server_origin"]),
        "status": effective_status,
        "requested_scopes": req_scopes,
        "approved_scopes": app_scopes,
        "attempt_count": int(row["attempt_count"]),
        "max_attempts": int(row["max_attempts"]),
        "claiming_device_name": row["claiming_device_name"],
        "claiming_platform": row["claiming_platform"],
        "paired_device_id": row["paired_device_id"],
        "created_at_utc": str(row["created_at_utc"]),
        "expires_at_utc": str(row["expires_at_utc"]),
        "approved_at_utc": row["approved_at_utc"],
        "redeemed_at_utc": row["redeemed_at_utc"],
    }


def list_pairing_challenges(
    *,
    limit: int = 20,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    init_mobile_companion_schema(custom_db_path)
    safe_limit = max(1, min(50, int(limit)))
    with get_db_connection(custom_db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM mobile_pairing_challenges
            ORDER BY created_at_epoch DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            st = _sync_expiry_if_needed(conn, r)
            out.append(_serialize_challenge_for_primary(r, status_override=st))
        return out


def get_pairing_challenge_status(
    challenge_id: str,
    *,
    poll_secret: str | None = None,
    pairing_token: str | None = None,
    is_primary_authenticated: bool = False,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    with get_db_connection(custom_db_path) as conn:
        row = conn.execute(
            "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Pairing challenge not found.")

        status = _sync_expiry_if_needed(conn, row)

        if not is_primary_authenticated:
            authorized_poll = False
            if poll_secret:
                authorized_poll = hmac.compare_digest(
                    _sha256_hex(poll_secret.strip()).encode("utf-8"),
                    str(row["poll_secret_hash"]).encode("utf-8"),
                )
            elif pairing_token:
                authorized_poll = hmac.compare_digest(
                    _sha256_hex(pairing_token.strip()).encode("utf-8"),
                    str(row["token_hash"]).encode("utf-8"),
                )
            if not authorized_poll:
                raise HTTPException(status_code=401, detail="Authentication or valid pairing poll token required.")

            return {
                "challenge_id": str(row["challenge_id"]),
                "status": status,
                "server_origin": str(row["server_origin"]),
                "claiming_device_name": row["claiming_device_name"],
                "claiming_platform": row["claiming_platform"],
                "approved_scopes": json.loads(str(row["approved_scopes_json"])) if row["approved_scopes_json"] else None,
                "expires_at_utc": str(row["expires_at_utc"]),
            }

        return _serialize_challenge_for_primary(row, status_override=status)


def cancel_pairing_challenge(
    challenge_id: str,
    *,
    actor_token_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Pairing challenge not found.")

            if str(row["status"]) in {"redeemed", "rejected", "cancelled"}:
                conn.rollback()
                return _serialize_challenge_for_primary(row)

            conn.execute(
                "UPDATE mobile_pairing_challenges SET status = 'cancelled' WHERE challenge_id = ?",
                (challenge_id,),
            )
            conn.commit()

            updated = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()

    record_security_audit_event(
        event_type="mobile_pairing_challenge_cancelled",
        actor_id=actor_token_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint=f"/mobile/pairing/challenges/{challenge_id}/cancel",
        method="POST",
        status="cancelled",
        details=f"challenge_id={challenge_id}",
        custom_db_path=custom_db_path,
    )
    return _serialize_challenge_for_primary(updated)


def claim_pairing_challenge(
    *,
    request: Request,
    challenge_id: str,
    pairing_token: str,
    device_name: str,
    platform: str,
    server_origin: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Step 1 by phone: validate QR challenge/token, bind device identity, await primary approval."""
    ip = _client_ip(request)
    _check_rate_limit(f"claim_ip:{ip}", limit=MAX_CLAIMS_PER_MINUTE_PER_IP)
    init_mobile_companion_schema(custom_db_path)

    clean_name = sanitize_device_name(device_name)
    clean_platform = normalize_mobile_platform(platform)
    clean_token = (pairing_token or "").strip()
    if not clean_token:
        raise HTTPException(status_code=400, detail="Pairing token is required.")

    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Pairing challenge not found.")

            status = str(row["status"])
            now = time.time()
            if status in {"pending", "claimed_awaiting_approval", "approved"} and now > float(row["expires_at_epoch"]):
                conn.execute(
                    "UPDATE mobile_pairing_challenges SET status = 'expired' WHERE challenge_id = ?",
                    (challenge_id,),
                )
                conn.commit()
                raise HTTPException(status_code=410, detail="Pairing challenge has expired. Generate a new QR code.")

            if status in {"expired", "cancelled", "rejected", "redeemed", "locked_attempts"}:
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=f"Pairing challenge is no longer usable (status={status}).",
                )

            _verify_challenge_origin_binding(request, str(row["server_origin"]), supplied_origin=server_origin)

            token_ok = hmac.compare_digest(
                _sha256_hex(clean_token).encode("utf-8"),
                str(row["token_hash"]).encode("utf-8"),
            )
            if not token_ok:
                new_attempts = int(row["attempt_count"]) + 1
                max_attempts = int(row["max_attempts"])
                next_status = "locked_attempts" if new_attempts >= max_attempts else status
                conn.execute(
                    "UPDATE mobile_pairing_challenges SET attempt_count = ?, status = ? WHERE challenge_id = ?",
                    (new_attempts, next_status, challenge_id),
                )
                conn.commit()
                record_security_audit_event(
                    event_type="mobile_pairing_claim_failed",
                    actor_id=f"ip:{ip}",
                    scope_required="pairing_token",
                    endpoint="/mobile/pairing/claim",
                    method="POST",
                    status="locked" if next_status == "locked_attempts" else "denied_401",
                    details=f"challenge_id={challenge_id} attempts={new_attempts}/{max_attempts}",
                    custom_db_path=custom_db_path,
                )
                if next_status == "locked_attempts":
                    raise HTTPException(
                        status_code=423,
                        detail="Pairing challenge locked due to too many invalid attempts.",
                    )
                raise HTTPException(status_code=401, detail="Invalid pairing token.")

            if status != "pending":
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=f"Pairing challenge has already been claimed (status={status}).",
                )

            claim_secret = secrets.token_urlsafe(24)
            poll_secret = secrets.token_urlsafe(20)
            cur = conn.execute(
                """
                UPDATE mobile_pairing_challenges
                SET status = 'claimed_awaiting_approval',
                    claiming_device_name = ?,
                    claiming_platform = ?,
                    claim_secret_hash = ?,
                    poll_secret_hash = ?
                WHERE challenge_id = ? AND status = 'pending'
                """,
                (
                    clean_name,
                    clean_platform,
                    _sha256_hex(claim_secret),
                    _sha256_hex(poll_secret),
                    challenge_id,
                ),
            )
            if cur.rowcount == 0:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Pairing challenge state changed concurrently.")
            conn.commit()

            updated = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()

    record_security_audit_event(
        event_type="mobile_pairing_claimed",
        actor_id=f"ip:{ip}",
        scope_required="pairing_claim",
        endpoint="/mobile/pairing/claim",
        method="POST",
        status="awaiting_primary_approval",
        details=f"challenge_id={challenge_id} device={clean_name} platform={clean_platform}",
        custom_db_path=custom_db_path,
    )

    return {
        "challenge_id": challenge_id,
        "status": str(updated["status"]),
        "device_name": clean_name,
        "platform": clean_platform,
        "claim_secret": claim_secret,
        "poll_secret": poll_secret,
        "server_origin": str(updated["server_origin"]),
        "expires_at_utc": str(updated["expires_at_utc"]),
        "message": "Pairing request submitted. Approve this device on your primary NEXORA workspace.",
    }


def decide_pairing_challenge(
    *,
    challenge_id: str,
    decision: str,
    actor_token_id: str,
    approved_scopes: Iterable[str] | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Primary device explicitly approves or rejects a claimed mobile pairing request."""
    init_mobile_companion_schema(custom_db_path)
    clean_decision = (decision or "").strip().lower()
    if clean_decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be 'approve' or 'reject'.")

    bounded_scopes = normalize_mobile_scopes(approved_scopes) if clean_decision == "approve" else None

    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Pairing challenge not found.")

            status = str(row["status"])
            if time.time() > float(row["expires_at_epoch"]) and status in {"pending", "claimed_awaiting_approval", "approved"}:
                conn.execute(
                    "UPDATE mobile_pairing_challenges SET status = 'expired' WHERE challenge_id = ?",
                    (challenge_id,),
                )
                conn.commit()
                raise HTTPException(status_code=410, detail="Pairing challenge has expired.")

            if status == "pending":
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Cannot approve before a mobile device claims this QR challenge.",
                )

            if status != "claimed_awaiting_approval":
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=f"Pairing challenge cannot be decided in state '{status}'.",
                )

            now_utc = _now_iso()
            if clean_decision == "reject":
                conn.execute(
                    """
                    UPDATE mobile_pairing_challenges
                    SET status = 'rejected',
                        approved_by_token_id = ?,
                        approved_at_utc = ?
                    WHERE challenge_id = ? AND status = 'claimed_awaiting_approval'
                    """,
                    (actor_token_id[:80], now_utc, challenge_id),
                )
                conn.commit()
            else:
                conn.execute(
                    """
                    UPDATE mobile_pairing_challenges
                    SET status = 'approved',
                        approved_scopes_json = ?,
                        approved_by_token_id = ?,
                        approved_at_utc = ?
                    WHERE challenge_id = ? AND status = 'claimed_awaiting_approval'
                    """,
                    (json.dumps(bounded_scopes), actor_token_id[:80], now_utc, challenge_id),
                )
                conn.commit()

            updated = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()

    record_security_audit_event(
        event_type="mobile_pairing_decision",
        actor_id=actor_token_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint=f"/mobile/pairing/challenges/{challenge_id}/decision",
        method="POST",
        status="approved" if clean_decision == "approve" else "rejected",
        details=(
            f"challenge_id={challenge_id} device={updated['claiming_device_name']} "
            f"scopes={bounded_scopes}"
        ),
        custom_db_path=custom_db_path,
    )
    return _serialize_challenge_for_primary(updated)


def redeem_pairing_challenge(
    *,
    request: Request,
    challenge_id: str,
    pairing_token: str,
    claim_secret: str,
    server_origin: str | None = None,
    credential_ttl_seconds: float = DEFAULT_DEVICE_CREDENTIAL_TTL_SECONDS,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Single-use atomic redemption issuing a per-device credential ONLY after primary approval."""
    ip = _client_ip(request)
    _check_rate_limit(f"redeem_ip:{ip}", limit=MAX_CLAIMS_PER_MINUTE_PER_IP)
    init_mobile_companion_schema(custom_db_path)

    clean_token = (pairing_token or "").strip()
    clean_claim = (claim_secret or "").strip()
    if not clean_token or not clean_claim:
        raise HTTPException(status_code=400, detail="Both pairing_token and claim_secret are required.")

    bounded_cred_ttl = max(60.0, min(90 * 24 * 3600.0, float(credential_ttl_seconds)))

    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Pairing challenge not found.")

            status = str(row["status"])
            now_epoch = time.time()
            if status in {"pending", "claimed_awaiting_approval", "approved"} and now_epoch > float(row["expires_at_epoch"]):
                conn.execute(
                    "UPDATE mobile_pairing_challenges SET status = 'expired' WHERE challenge_id = ?",
                    (challenge_id,),
                )
                conn.commit()
                raise HTTPException(status_code=410, detail="Pairing challenge has expired.")

            if status == "redeemed":
                conn.rollback()
                raise HTTPException(status_code=409, detail="Pairing challenge has already been redeemed.")

            if status in {"rejected", "cancelled", "expired", "locked_attempts"}:
                conn.rollback()
                raise HTTPException(status_code=403, detail=f"Pairing challenge is not valid (status={status}).")

            _verify_challenge_origin_binding(request, str(row["server_origin"]), supplied_origin=server_origin)

            token_ok = hmac.compare_digest(
                _sha256_hex(clean_token).encode("utf-8"),
                str(row["token_hash"]).encode("utf-8"),
            )
            claim_hash_stored = str(row["claim_secret_hash"] or "")
            claim_ok = bool(claim_hash_stored) and hmac.compare_digest(
                _sha256_hex(clean_claim).encode("utf-8"),
                claim_hash_stored.encode("utf-8"),
            )
            if not (token_ok and claim_ok):
                new_attempts = int(row["attempt_count"]) + 1
                max_attempts = int(row["max_attempts"])
                next_status = "locked_attempts" if new_attempts >= max_attempts else status
                conn.execute(
                    "UPDATE mobile_pairing_challenges SET attempt_count = ?, status = ? WHERE challenge_id = ?",
                    (new_attempts, next_status, challenge_id),
                )
                conn.commit()
                record_security_audit_event(
                    event_type="mobile_pairing_redeem_failed",
                    actor_id=f"ip:{ip}",
                    scope_required="pairing_redeem",
                    endpoint="/mobile/pairing/redeem",
                    method="POST",
                    status="locked" if next_status == "locked_attempts" else "denied_401",
                    details=f"challenge_id={challenge_id} attempts={new_attempts}/{max_attempts}",
                    custom_db_path=custom_db_path,
                )
                if next_status == "locked_attempts":
                    raise HTTPException(status_code=423, detail="Pairing challenge locked after repeated invalid attempts.")
                raise HTTPException(status_code=401, detail="Invalid pairing or claim credentials.")

            if status != "approved":
                conn.rollback()
                raise HTTPException(
                    status_code=403,
                    detail="Pairing has not been approved on the primary NEXORA device yet.",
                )

            try:
                approved_scopes = normalize_mobile_scopes(json.loads(str(row["approved_scopes_json"] or "[]")))
            except Exception:
                approved_scopes = sorted(DEFAULT_MOBILE_SCOPES)

            device_id = f"dev_{secrets.token_urlsafe(12)}"
            raw_secret = secrets.token_urlsafe(32)
            device_credential = f"nxr_dev_{device_id}.{raw_secret}"
            credential_hash = _hash_device_credential(device_credential)

            now_utc = _now_iso()
            cred_expires_epoch = now_epoch + bounded_cred_ttl
            cred_expires_utc = datetime.fromtimestamp(cred_expires_epoch, tz=timezone.utc).isoformat()
            device_name = str(row["claiming_device_name"] or "Mobile Companion")
            platform = str(row["claiming_platform"] or "mobile_web")

            # Mark redeemed atomically BEFORE inserting device (single-use enforcement)
            cursor = conn.execute(
                """
                UPDATE mobile_pairing_challenges
                SET status = 'redeemed',
                    paired_device_id = ?,
                    redeemed_at_utc = ?
                WHERE challenge_id = ? AND status = 'approved'
                """,
                (device_id, now_utc, challenge_id),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Pairing challenge was already redeemed concurrently.")

            conn.execute(
                """
                INSERT INTO paired_devices (
                    device_id, device_name, platform, created_at, last_seen_at,
                    credential_hash, credential_version, credential_expires_at,
                    permission_scopes, status, paired_via_challenge_id
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 'active', ?)
                """,
                (
                    device_id,
                    device_name,
                    platform,
                    now_utc,
                    now_utc,
                    credential_hash,
                    cred_expires_epoch,
                    json.dumps(approved_scopes),
                    challenge_id,
                ),
            )
            conn.commit()

    record_security_audit_event(
        event_type="mobile_device_paired",
        actor_id=device_id,
        scope_required="pairing_redeem",
        endpoint="/mobile/pairing/redeem",
        method="POST",
        status="paired",
        details=f"challenge_id={challenge_id} name={device_name} platform={platform} scopes={approved_scopes}",
        custom_db_path=custom_db_path,
    )

    return {
        "device_id": device_id,
        "device_name": device_name,
        "platform": platform,
        "device_credential": device_credential,
        "credential_version": 1,
        "permission_scopes": approved_scopes,
        "status": "active",
        "paired_at_utc": now_utc,
        "expires_at_utc": cred_expires_utc,
        "server_origin": str(row["server_origin"]),
    }


def _serialize_device_public(row: sqlite3.Row) -> dict[str, Any]:
    try:
        scopes = json.loads(str(row["permission_scopes"]))
    except Exception:
        scopes = []
    return {
        "device_id": str(row["device_id"]),
        "device_name": str(row["device_name"]),
        "platform": str(row["platform"]),
        "created_at": str(row["created_at"]),
        "last_seen_at": row["last_seen_at"],
        "credential_version": int(row["credential_version"]),
        "credential_expires_at_utc": datetime.fromtimestamp(
            float(row["credential_expires_at"]), tz=timezone.utc
        ).isoformat(),
        "permission_scopes": scopes,
        "status": str(row["status"]),
        "revoked_at": row["revoked_at"],
        "revoked_reason": row["revoked_reason"],
        "paired_via_challenge_id": row["paired_via_challenge_id"],
    }


def list_paired_devices(*, custom_db_path: Path | None = None) -> list[dict[str, Any]]:
    init_mobile_companion_schema(custom_db_path)
    with get_db_connection(custom_db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM paired_devices ORDER BY created_at DESC"
        ).fetchall()
        return [_serialize_device_public(r) for r in rows]


def rename_paired_device(
    device_id: str,
    new_name: str,
    *,
    actor_token_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    clean_name = sanitize_device_name(new_name)
    with get_db_connection(custom_db_path) as conn:
        cursor = conn.execute(
            "UPDATE paired_devices SET device_name = ? WHERE device_id = ?",
            (clean_name, device_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Paired device not found.")
        row = conn.execute(
            "SELECT * FROM paired_devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()

    record_security_audit_event(
        event_type="mobile_device_renamed",
        actor_id=actor_token_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint=f"/mobile/devices/{device_id}",
        method="PATCH",
        status="updated",
        details=f"device_id={device_id} new_name={clean_name}",
        custom_db_path=custom_db_path,
    )
    return _serialize_device_public(row)


def revoke_paired_device(
    device_id: str,
    *,
    actor_id: str,
    reason: str = "Revoked by user",
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    now_utc = _now_iso()
    clean_reason = (reason or "Revoked by user").strip()[:200]
    already_revoked = False
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Paired device not found.")
            already_revoked = str(row["status"]) == "revoked" or row["revoked_at"] is not None
            if not already_revoked:
                conn.execute(
                    """
                    UPDATE paired_devices
                    SET status = 'revoked',
                        revoked_at = COALESCE(revoked_at, ?),
                        revoked_reason = ?
                    WHERE device_id = ?
                    """,
                    (now_utc, clean_reason, device_id),
                )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()

    record_security_audit_event(
        event_type="mobile_device_revoked_idempotent" if already_revoked else "mobile_device_revoked",
        actor_id=actor_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint=f"/mobile/devices/{device_id}/revoke",
        method="POST",
        status="already_revoked" if already_revoked else "revoked",
        details=f"device_id={device_id} reason={clean_reason}",
        custom_db_path=custom_db_path,
    )
    if not already_revoked:
        for hook in list(_DEVICE_REVOCATION_HOOKS):
            try:
                hook(device_id, clean_reason)
            except Exception:
                pass
        try:
            try:
                from backend.app.smart_reminders import trigger_contextual_workflow_event
            except ImportError:
                from .smart_reminders import trigger_contextual_workflow_event
            trigger_contextual_workflow_event(
                "event_device_disconnected",
                {
                    "device_id": device_id,
                    "device_name": str(updated["device_name"]) if updated else device_id,
                    "reason": clean_reason,
                },
                custom_path=custom_db_path,
            )
        except Exception:
            pass
    return _serialize_device_public(updated)


def rotate_paired_device_credential(
    device_id: str,
    *,
    actor_token_id: str,
    credential_ttl_seconds: float = DEFAULT_DEVICE_CREDENTIAL_TTL_SECONDS,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    bounded_cred_ttl = max(60.0, min(90 * 24 * 3600.0, float(credential_ttl_seconds)))

    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Paired device not found.")
            if str(row["status"]) != "active" or row["revoked_at"] is not None:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Cannot rotate credentials for a revoked device.")

            next_version = int(row["credential_version"]) + 1
            raw_secret = secrets.token_urlsafe(32)
            new_credential = f"nxr_dev_{device_id}.{raw_secret}"
            new_hash = _hash_device_credential(new_credential)
            now_epoch = time.time()
            expires_epoch = now_epoch + bounded_cred_ttl
            expires_utc = datetime.fromtimestamp(expires_epoch, tz=timezone.utc).isoformat()

            conn.execute(
                """
                UPDATE paired_devices
                SET credential_hash = ?,
                    credential_version = ?,
                    credential_expires_at = ?,
                    last_seen_at = ?
                WHERE device_id = ? AND status = 'active'
                """,
                (new_hash, next_version, expires_epoch, _now_iso(), device_id),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()

    record_security_audit_event(
        event_type="mobile_device_credential_rotated",
        actor_id=actor_token_id,
        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
        endpoint=f"/mobile/devices/{device_id}/rotate",
        method="POST",
        status="rotated",
        details=f"device_id={device_id} version={next_version}",
        custom_db_path=custom_db_path,
    )

    data = _serialize_device_public(updated)
    data["device_credential"] = new_credential
    data["expires_at_utc"] = expires_utc
    return data


@dataclass(frozen=True)
class PairedDevicePrincipal:
    device_id: str
    device_name: str
    platform: str
    scopes: frozenset[str]
    credential_version: int
    expires_at: float

    def has_scope(self, required_scope: str) -> bool:
        if required_scope in MOBILE_FORBIDDEN_SCOPES:
            return False
        if required_scope in self.scopes:
            return True
        if required_scope == PermissionScope.READ_ONLY and PermissionScope.APP_OPERATIONS in self.scopes:
            return True
        return False


def _extract_raw_device_credential(request: Request) -> str:
    dev_header = (request.headers.get("x-nexora-device-token") or "").strip()
    if dev_header:
        return dev_header
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    raise HTTPException(
        status_code=401,
        detail="Paired device credential required via Authorization: Bearer or X-Nexora-Device-Token.",
    )


def authenticate_paired_device_token(
    raw_cred: str,
    *,
    endpoint: str = "websocket",
    method: str = "WS",
    custom_db_path: Path | None = None,
) -> PairedDevicePrincipal:
    """Authenticate a paired mobile companion credential string using PBKDF2-HMAC-SHA256."""
    clean_cred = (raw_cred or "").strip()
    if not clean_cred.startswith("nxr_dev_") or "." not in clean_cred:
        record_security_audit_event(
            event_type="mobile_auth_failed",
            actor_id="malformed_device_token",
            scope_required="mobile_companion",
            endpoint=endpoint,
            method=method,
            status="denied_401",
            details="Malformed mobile device credential format.",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(status_code=401, detail="Invalid mobile device credential format.")

    prefix_part = clean_cred.split(".", 1)[0]
    device_id = prefix_part[len("nxr_dev_"):]
    if not device_id:
        raise HTTPException(status_code=401, detail="Invalid mobile device identifier.")

    init_mobile_companion_schema(custom_db_path)
    with get_db_connection(custom_db_path) as conn:
        row = conn.execute(
            "SELECT * FROM paired_devices WHERE device_id = ?",
            (device_id,),
        ).fetchone()
        if row is None:
            record_security_audit_event(
                event_type="mobile_auth_failed",
                actor_id=device_id,
                scope_required="mobile_companion",
                endpoint=endpoint,
                method=method,
                status="denied_401",
                details="Unknown paired device_id.",
                custom_db_path=custom_db_path,
            )
            raise HTTPException(status_code=401, detail="Paired device not found.")

        if str(row["status"]) != "active" or row["revoked_at"] is not None:
            record_security_audit_event(
                event_type="mobile_auth_revoked_rejected",
                actor_id=device_id,
                scope_required="mobile_companion",
                endpoint=endpoint,
                method=method,
                status="denied_401",
                details="Revoked mobile device attempted access.",
                custom_db_path=custom_db_path,
            )
            raise HTTPException(status_code=401, detail="This paired device has been revoked.")

        now_epoch = time.time()
        if now_epoch > float(row["credential_expires_at"]):
            raise HTTPException(status_code=401, detail="Paired device credential has expired. Re-pair or rotate credential.")

        if not _verify_device_credential_hash(clean_cred, str(row["credential_hash"])):
            record_security_audit_event(
                event_type="mobile_auth_failed",
                actor_id=device_id,
                scope_required="mobile_companion",
                endpoint=endpoint,
                method=method,
                status="denied_401",
                details="Invalid or rotated mobile device credential.",
                custom_db_path=custom_db_path,
            )
            raise HTTPException(status_code=401, detail="Invalid or rotated mobile device credential.")

        conn.execute(
            "UPDATE paired_devices SET last_seen_at = ? WHERE device_id = ?",
            (_now_iso(), device_id),
        )
        conn.commit()

    try:
        scopes_raw = json.loads(str(row["permission_scopes"]))
    except Exception:
        scopes_raw = [PermissionScope.READ_ONLY]
    bounded_scopes = frozenset(s for s in scopes_raw if s in MOBILE_ALLOWED_SCOPES)

    return PairedDevicePrincipal(
        device_id=str(row["device_id"]),
        device_name=str(row["device_name"]),
        platform=str(row["platform"]),
        scopes=bounded_scopes,
        credential_version=int(row["credential_version"]),
        expires_at=float(row["credential_expires_at"]),
    )


def verify_paired_device_request(
    request: Request,
    *,
    custom_db_path: Path | None = None,
) -> PairedDevicePrincipal:
    """Authenticate a paired mobile companion device credential from headers."""
    endpoint = request.url.path
    method = request.method.upper()
    origin = request.headers.get("origin")
    if method in {"POST", "PUT", "PATCH", "DELETE"} and origin and not is_origin_allowed(origin):
        record_security_audit_event(
            event_type="mobile_origin_rejected",
            actor_id="untrusted_origin",
            scope_required="mobile_companion",
            endpoint=endpoint,
            method=method,
            status="denied_403",
            details=f"Rejected untrusted Origin: {origin[:120]}",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(status_code=403, detail="Cross-origin mobile companion request denied.")

    raw_cred = _extract_raw_device_credential(request)
    return authenticate_paired_device_token(
        raw_cred,
        endpoint=endpoint,
        method=method,
        custom_db_path=custom_db_path,
    )


def require_paired_device(request: Request) -> PairedDevicePrincipal:
    return verify_paired_device_request(request)


def disconnect_paired_device_by_request(
    request: Request,
    *,
    reason: str = "Disconnected and revoked by mobile companion user.",
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Authenticate device ownership and idempotently revoke the exact paired device credential.

    Security properties:
    - Enforces Origin allowlist on cross-origin mutating requests.
    - Always verifies PBKDF2-HMAC-SHA256 credential hash in constant time BEFORE checking
      revocation state so forged, unknown, or rotated-away tokens always receive HTTP 401.
    - Allows the exact owning credential to retry disconnect idempotently (HTTP 200 with
      already_revoked=True) if an earlier network response was lost after server-side commit.
    - Never returns or logs raw device credentials.
    """
    endpoint = getattr(getattr(request, "url", None), "path", "/mobile/companion/disconnect")
    method = str(getattr(request, "method", "POST")).upper()
    origin = request.headers.get("origin")
    if method in {"POST", "PUT", "PATCH", "DELETE"} and origin and not is_origin_allowed(origin):
        record_security_audit_event(
            event_type="mobile_origin_rejected",
            actor_id="untrusted_origin",
            scope_required="mobile_companion",
            endpoint=str(endpoint),
            method=method,
            status="denied_403",
            details=f"Rejected untrusted Origin on disconnect: {origin[:120]}",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(status_code=403, detail="Cross-origin mobile companion request denied.")

    raw_cred = _extract_raw_device_credential(request)
    if not raw_cred.startswith("nxr_dev_") or "." not in raw_cred:
        record_security_audit_event(
            event_type="mobile_disconnect_auth_failed",
            actor_id="malformed_device_token",
            scope_required="mobile_companion",
            endpoint=str(endpoint),
            method=method,
            status="denied_401",
            details="Malformed mobile device credential format on disconnect.",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(status_code=401, detail="Invalid mobile device credential format.")

    prefix_part = raw_cred.split(".", 1)[0]
    device_id = prefix_part[len("nxr_dev_"):]
    if not device_id:
        raise HTTPException(status_code=401, detail="Invalid mobile device identifier.")

    init_mobile_companion_schema(custom_db_path)
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            row = conn.execute(
                "SELECT * FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
            if row is None:
                record_security_audit_event(
                    event_type="mobile_disconnect_auth_failed",
                    actor_id=device_id[:80],
                    scope_required="mobile_companion",
                    endpoint=str(endpoint),
                    method=method,
                    status="denied_401",
                    details="Unknown paired device_id on disconnect.",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(status_code=401, detail="Paired device not found.")

            # Always verify credential ownership first (constant-time PBKDF2-HMAC-SHA256)
            if not _verify_device_credential_hash(raw_cred, str(row["credential_hash"])):
                record_security_audit_event(
                    event_type="mobile_disconnect_auth_failed",
                    actor_id=device_id[:80],
                    scope_required="mobile_companion",
                    endpoint=str(endpoint),
                    method=method,
                    status="denied_401",
                    details="Invalid or rotated mobile device credential on disconnect.",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(status_code=401, detail="Invalid or rotated mobile device credential.")

            already_revoked = str(row["status"]) == "revoked" or row["revoked_at"] is not None

        if already_revoked:
            record_security_audit_event(
                event_type="mobile_companion_disconnect_idempotent",
                actor_id=device_id[:80],
                scope_required="mobile_companion",
                endpoint=str(endpoint),
                method=method,
                status="already_revoked",
                details=f"device_id={device_id} idempotent retry confirmed",
                custom_db_path=custom_db_path,
            )
            serialized = _serialize_device_public(row)
            return {
                "disconnected": True,
                "revoked": True,
                "already_revoked": True,
                "device_id": device_id,
                "revoked_at": serialized.get("revoked_at"),
                "device": serialized,
            }

        revoked = revoke_paired_device(
            device_id,
            actor_id=device_id,
            reason=reason,
            custom_db_path=custom_db_path,
        )
        return {
            "disconnected": True,
            "revoked": True,
            "already_revoked": False,
            "device_id": device_id,
            "revoked_at": revoked.get("revoked_at"),
            "device": revoked,
        }


# =====================================================================
# REMOTE MOBILE VOICE INTENT PARSER & PERMISSION-GATED DISPATCHER
# =====================================================================

@dataclass(frozen=True)
class ParsedMobileVoiceIntent:
    intent_type: str
    action_category: str  # read_only | navigation | mutating_confirmation_required | desktop_action_approval_required
    required_scope: str
    requires_confirmation: bool
    params: dict[str, Any]
    summary: str


def _validate_mobile_command_safety(command_text: str) -> str:
    clean = (command_text or "").strip()
    if len(clean) < 2 or len(clean) > 500:
        raise HTTPException(
            status_code=400,
            detail="Voice command must be between 2 and 500 characters.",
        )
    for rx in UNSAFE_VOICE_PATTERNS:
        if rx.search(clean):
            raise HTTPException(
                status_code=400,
                detail="Blocked unsafe voice command: arbitrary shell, code, or system execution is prohibited.",
            )
    for rx in SENSITIVE_VOICE_PATTERNS:
        if rx.search(clean):
            raise HTTPException(
                status_code=400,
                detail="Blocked sensitive input: API keys, passwords, and tokens cannot be passed via voice commands.",
            )
    return clean


def parse_mobile_voice_intent(command_text: str) -> ParsedMobileVoiceIntent:
    clean = _validate_mobile_command_safety(command_text)
    stripped = re.sub(
        r"^(?:hey\s+nexora|hi\s+nexora|ok\s+nexora|nexora)[,\s]+",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    norm = re.sub(r"[?!.,;:\"'’“”]+", " ", stripped).strip().lower()
    norm = re.sub(r"\s+", " ", norm)

    # 1. Read-only system status
    if (
        re.match(r"^(?:check\s+)?(?:system|backend|server|nexora|health)\s+status$", norm)
        or norm
        in {
            "system health",
            "check system health",
            "status",
            "system ka status batao",
            "system status batao",
        }
        or re.match(r"^(?:सिस्टम\s*स्टेटस\s*(?:चेक\s*करो|बताओ)|स्टेटस\s*चेक\s*करो)$", norm)
    ):
        return ParsedMobileVoiceIntent(
            intent_type="CHECK_SYSTEM_STATUS",
            action_category="read_only",
            required_scope=PermissionScope.READ_ONLY,
            requires_confirmation=False,
            params={"include_health": True},
            summary="Check NEXORA backend and companion status",
        )

    # 2. Read-only Windows Agent status
    if (
        re.match(r"^(?:check\s+)?(?:windows\s+agent|local\s+agent|agent|desktop)\s+status$", norm)
        or norm in {"windows agent ka status batao", "agent ka status batao", "pc agent status"}
        or re.match(r"^(?:विंडोज\s*एजेंट|एजेंट)\s*स्टेटस\s*(?:बताओ|चेक\s*करो)$", norm)
    ):
        return ParsedMobileVoiceIntent(
            intent_type="CHECK_AGENT_STATUS",
            action_category="read_only",
            required_scope=PermissionScope.READ_ONLY,
            requires_confirmation=False,
            params={"probe": False},
            summary="Check Windows Local Agent bridge status",
        )

    # 3. Read-only daily briefing
    if (
        re.match(r"^(?:get|show|read|check)?\s*(?:my\s+|the\s+)?daily\s+briefing$", norm)
        or norm in {"briefing", "aaj ki briefing batao", "aaj ki briefing", "daily briefing batao"}
        or re.match(r"^(?:आज\s*की\s*ब्रीफिंग\s*(?:बताओ|सुनाओ)|डेली\s*ब्रीफिंग)$", norm)
    ):
        return ParsedMobileVoiceIntent(
            intent_type="GET_DAILY_BRIEFING",
            action_category="read_only",
            required_scope=PermissionScope.READ_ONLY,
            requires_confirmation=False,
            params={"refresh": False},
            summary="Fetch today's Daily Briefing summary",
        )

    # 4. Read-only tasks query
    if (
        re.match(r"^(?:list|show|check|get)\s+(?:my\s+)?tasks$", norm)
        or norm in {"my tasks", "tasks", "mere tasks dikhao", "tasks dikhao", "tasks batao"}
        or re.match(r"^(?:मेरे\s*)?टास्क\s*(?:दिखाओ|बताओ|लिस्ट\s*करो)$", norm)
    ):
        return ParsedMobileVoiceIntent(
            intent_type="QUERY_TASKS",
            action_category="read_only",
            required_scope=PermissionScope.READ_ONLY,
            requires_confirmation=False,
            params={"limit": 10},
            summary="List active NEXORA tasks",
        )

    # 5. Navigation command (safe read-only workspace target)
    nav_targets = {
        "overview": "Overview",
        "dashboard": "Overview",
        "daily assistant": "Daily Assistant",
        "chat": "AI Chat",
        "ai chat": "AI Chat",
        "tasks": "Tasks & Workflows",
        "voice": "Voice Assistant",
        "voice assistant": "Voice Assistant",
        "devices": "My Devices",
        "my devices": "My Devices",
        "memory": "Memory",
        "settings": "Settings",
        "companion": "Mobile Companion",
    }
    nav_match = re.match(r"^(?:open|go\s+to|switch\s+to|show)\s+(.+)$", norm)
    nav_hi_match = re.match(r"^(.+?)\s+(?:kholo|khol|dikhao|खोलो|दिखाओ)$", norm)
    if nav_match or nav_hi_match:
        target_key = (nav_match.group(1) if nav_match else nav_hi_match.group(1)).strip()
        if target_key in nav_targets:
            return ParsedMobileVoiceIntent(
                intent_type="NAVIGATE",
                action_category="navigation",
                required_scope=PermissionScope.READ_ONLY,
                requires_confirmation=False,
                params={"target_page": nav_targets[target_key]},
                summary=f"Navigate workspace to {nav_targets[target_key]}",
            )

    # 6. Mutating app action: CREATE_TASK (requires confirmation + app_operations)
    task_match = re.match(
        r"^(?:create|add|make|schedule)\s+(?:a\s+|an\s+|new\s+)?task(?:\s+to|\s+called|\s+named|\s+for)?\s+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    task_hi_match = re.match(
        r"^(?:(?:ek\s+)?(?:naya\s+)?task\s+(?:banao|add\s+karo|jodo)|(?:एक\s+)?(?:नया\s+)?टास्क\s+(?:बनाओ|जोड़ो))\s+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if task_match or task_hi_match:
        title = (task_match.group(1) if task_match else task_hi_match.group(1)).strip(" .,:;-")
        if len(title) < 2 or len(title) > 240:
            raise HTTPException(status_code=400, detail="Task title must be between 2 and 240 characters.")
        return ParsedMobileVoiceIntent(
            intent_type="CREATE_TASK",
            action_category="mutating_confirmation_required",
            required_scope=PermissionScope.APP_OPERATIONS,
            requires_confirmation=True,
            params={"title": title, "priority": "normal"},
            summary=f"Create task '{title}'",
        )

    # 7. Mutating app action: SAVE_MEMORY (requires confirmation + app_operations)
    mem_match = re.match(
        r"^(?:save\s+(?:a\s+|to\s+)?memory|remember\s+that|remember\s+this|note\s+that)\s+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    mem_hi_match = re.match(
        r"^(?:yaad\s+rakhna(?:\s+ki)?|note\s+karna(?:\s+ki)?|याद\s+रखना(?:\s+कि)?)\s+(.+)$",
        stripped,
        flags=re.IGNORECASE,
    )
    if mem_match or mem_hi_match:
        content = (mem_match.group(1) if mem_match else mem_hi_match.group(1)).strip(" .,:;-")
        if len(content) < 3 or len(content) > 1500:
            raise HTTPException(status_code=400, detail="Memory content must be between 3 and 1500 characters.")
        return ParsedMobileVoiceIntent(
            intent_type="SAVE_MEMORY",
            action_category="mutating_confirmation_required",
            required_scope=PermissionScope.APP_OPERATIONS,
            requires_confirmation=True,
            params={"content": content, "category": "context"},
            summary="Save personal memory note",
        )

    # 8. Desktop app launch request (requires mobile confirmation AND Phase 5 primary desktop approval!)
    desktop_launch_match = re.match(
        r"^(?:launch|start|open\s+desktop\s+app)\s+(notepad|calculator|calc|vscode|browser|chrome|edge|explorer)$",
        norm,
    )
    if desktop_launch_match:
        raw_app = desktop_launch_match.group(1)
        app_map = {
            "calc": "calculator",
            "chrome": "browser",
            "edge": "browser",
        }
        app_id = app_map.get(raw_app, raw_app)
        return ParsedMobileVoiceIntent(
            intent_type="DESKTOP_LAUNCH_APP",
            action_category="desktop_action_approval_required",
            required_scope=PermissionScope.APP_OPERATIONS,
            requires_confirmation=True,
            params={"action_type": "launch_allowlisted_app", "app_id": app_id},
            summary=f"Request primary approval to launch allowlisted app '{app_id}'",
        )

    raise HTTPException(
        status_code=400,
        detail="Unsupported or ambiguous mobile voice command. Use an allowlisted intent such as 'check system status', 'list tasks', 'create task ...', 'aaj ki briefing batao', or 'remember that ...'.",
    )


def _execute_parsed_intent(
    parsed: ParsedMobileVoiceIntent,
    principal: PairedDevicePrincipal,
    *,
    custom_db_path: Path | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Execute a validated (and if mutating, confirmed) mobile intent. Returns (result_dict, linked_action_id)."""
    if parsed.intent_type == "NAVIGATE":
        return (
            {
                "ok": True,
                "target_page": parsed.params["target_page"],
                "message": f"Navigation target resolved: {parsed.params['target_page']}",
            },
            None,
        )

    if parsed.intent_type == "CHECK_SYSTEM_STATUS":
        return (
            {
                "ok": True,
                # This request proves the API route is reachable; it is not
                # a comprehensive health check of the database, agent, or dependencies.
                "backend_status": "reachable",
                "emergency_stopped": windows_agent_manager.is_emergency_stopped,
                "device_id": principal.device_id,
                "device_name": principal.device_name,
            },
            None,
        )

    if parsed.intent_type == "CHECK_AGENT_STATUS":
        snap = windows_agent_manager.get_ui_status_snapshot(probe=False)
        return (
            {
                "ok": True,
                "agent_state": snap["state"],
                "ui_label": snap["ui_label"],
                "connected": snap["connected"],
                "emergency_stopped": snap.get("emergency_stopped", False),
            },
            None,
        )

    if parsed.intent_type == "GET_DAILY_BRIEFING":
        briefing = generate_daily_briefing(force_refresh=False)
        return (
            {
                "ok": True,
                "briefing_date": briefing.get("briefing_date"),
                "summary_text": briefing.get("summary_text", ""),
                "top_priorities_count": len(briefing.get("top_priorities", [])),
            },
            None,
        )

    if parsed.intent_type == "QUERY_TASKS":
        tasks = list_tasks(limit=int(parsed.params.get("limit", 10)))
        return (
            {
                "ok": True,
                "count": len(tasks),
                "tasks": [
                    {
                        "id": t["id"],
                        "title": t["title"],
                        "status": t["status"],
                        "priority": t["priority"],
                    }
                    for t in tasks[:10]
                ],
            },
            None,
        )

    if parsed.intent_type == "CREATE_TASK":
        created = create_task(
            title=parsed.params["title"],
            priority=parsed.params.get("priority", "normal"),
            task_source="mobile_companion",
            source_ref_id=principal.device_id,
        )
        return (
            {
                "ok": True,
                "task": {
                    "id": created["id"],
                    "title": created["title"],
                    "status": created["status"],
                    "priority": created["priority"],
                },
            },
            None,
        )

    if parsed.intent_type == "SAVE_MEMORY":
        created_mem = create_personal_memory(
            content=parsed.params["content"],
            category=parsed.params.get("category", "context"),
            source_type="mobile_companion",
            metadata={"device_id": principal.device_id},
        )
        return (
            {
                "ok": True,
                "memory_id": created_mem.get("id"),
                "category": created_mem.get("category"),
            },
            None,
        )

    if parsed.intent_type == "DESKTOP_LAUNCH_APP":
        # CRITICAL: Mobile devices NEVER execute desktop actions directly.
        # They can only queue an awaiting_approval Phase 5 request for the PRIMARY device.
        try:
            action_rec = windows_agent_manager.request_desktop_action(
                action_type="launch_allowlisted_app",
                params={"app_id": parsed.params["app_id"]},
                actor_id=f"mobile:{principal.device_id}",
                ttl_seconds=300.0,
            )
        except PermissionError as exc:
            code = 423 if windows_agent_manager.is_emergency_stopped else 403
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return (
            {
                "ok": True,
                "desktop_approval_required": True,
                "linked_action_id": action_rec["action_id"],
                "lifecycle_state": action_rec["lifecycle_state"],
                "message": "Desktop operation queued for explicit primary device approval. It has not executed.",
            },
            str(action_rec["action_id"]),
        )

    raise HTTPException(status_code=400, detail="Unhandled voice intent.")


def submit_mobile_voice_command(
    *,
    principal: PairedDevicePrincipal,
    command_text: str,
    request_id: str,
    target_device_id: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Process a voice command submitted by a verified paired mobile device."""
    if target_device_id and target_device_id.strip() != principal.device_id:
        record_security_audit_event(
            event_type="mobile_cross_device_violation",
            actor_id=principal.device_id,
            scope_required="device_isolation",
            endpoint="/mobile/companion/voice-command",
            method="POST",
            status="denied_403",
            details=f"Attempted target_device_id={target_device_id}",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(status_code=403, detail="Cross-device command submission is forbidden.")

    _check_rate_limit(
        f"voice_cmd:{principal.device_id}",
        limit=MAX_VOICE_COMMANDS_PER_MINUTE_PER_DEVICE,
    )

    clean_req_id = (request_id or "").strip()
    if not re.match(r"^[A-Za-z0-9_.:-]{6,120}$", clean_req_id):
        raise HTTPException(
            status_code=400,
            detail="A unique request_id (6-120 safe characters) is required to prevent command replay.",
        )

    # Respect Emergency Stop immediately
    if windows_agent_manager.is_emergency_stopped:
        record_security_audit_event(
            event_type="mobile_voice_blocked_emergency_stop",
            actor_id=principal.device_id,
            scope_required="mobile_voice",
            endpoint="/mobile/companion/voice-command",
            method="POST",
            status="blocked_423",
            details=f"request_id={clean_req_id}",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(
            status_code=423,
            detail="Emergency Stop is active. Remote mobile voice commands are locked.",
        )

    init_mobile_companion_schema(custom_db_path)

    try:
        parsed = parse_mobile_voice_intent(command_text)
    except HTTPException as exc:
        record_security_audit_event(
            event_type="mobile_voice_command_rejected",
            actor_id=principal.device_id,
            scope_required="mobile_voice",
            endpoint="/mobile/companion/voice-command",
            method="POST",
            status=f"rejected_{exc.status_code}",
            details=f"request_id={clean_req_id}: {exc.detail}",
            custom_db_path=custom_db_path,
        )
        raise

    if not principal.has_scope(parsed.required_scope):
        record_security_audit_event(
            event_type="mobile_voice_permission_denied",
            actor_id=principal.device_id,
            scope_required=parsed.required_scope,
            endpoint="/mobile/companion/voice-command",
            method="POST",
            status="denied_403",
            details=f"intent={parsed.intent_type} held_scopes={sorted(principal.scopes)}",
            custom_db_path=custom_db_path,
        )
        raise HTTPException(
            status_code=403,
            detail=f"Paired device lacks required scope '{parsed.required_scope}' for intent '{parsed.intent_type}'.",
        )

    params_hash = _canonical_json_hash({"intent": parsed.intent_type, "params": parsed.params})
    command_id = f"mvcmd_{secrets.token_urlsafe(12)}"
    now_utc = _now_iso()

    # Duplicate/replay check and atomic reservation before execution
    execute_after_reserve = False
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT command_id FROM mobile_voice_commands WHERE device_id = ? AND request_id = ?",
                (principal.device_id, clean_req_id),
            ).fetchone()
            if existing is not None:
                conn.rollback()
                record_security_audit_event(
                    event_type="mobile_voice_replay_blocked",
                    actor_id=principal.device_id,
                    scope_required=parsed.required_scope,
                    endpoint="/mobile/companion/voice-command",
                    method="POST",
                    status="denied_409",
                    details=f"duplicate request_id={clean_req_id}",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(
                    status_code=409,
                    detail="Duplicate or replayed request_id detected. Generate a fresh request_id for a new command.",
                )

            if parsed.requires_confirmation:
                # Client-supplied booleans are never authorization. Every mutating
                # voice intent must first be persisted as pending and then confirmed
                # through the device-bound /{command_id}/confirm endpoint.
                conn.execute(
                    """
                    INSERT INTO mobile_voice_commands (
                        command_id, device_id, request_id, command_text,
                        intent_type, action_category, params_json, params_hash,
                        status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_confirmation', ?)
                    """,
                    (
                        command_id,
                        principal.device_id,
                        clean_req_id,
                        command_text.strip()[:500],
                        parsed.intent_type,
                        parsed.action_category,
                        json.dumps(parsed.params),
                        params_hash,
                        now_utc,
                    ),
                )
                conn.commit()
                status_out = "awaiting_confirmation"
                result_out = None
                linked_action_id = None
            else:
                conn.execute(
                    """
                    INSERT INTO mobile_voice_commands (
                        command_id, device_id, request_id, command_text,
                        intent_type, action_category, params_json, params_hash,
                        status, created_at, confirmed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'executing', ?, ?)
                    """,
                    (
                        command_id,
                        principal.device_id,
                        clean_req_id,
                        command_text.strip()[:500],
                        parsed.intent_type,
                        parsed.action_category,
                        json.dumps(parsed.params),
                        params_hash,
                        now_utc,
                        now_utc if parsed.requires_confirmation else None,
                    ),
                )
                conn.commit()
                execute_after_reserve = True

    if execute_after_reserve:
        try:
            result_out, linked_action_id = _execute_parsed_intent(
                parsed,
                principal,
                custom_db_path=custom_db_path,
            )
        except Exception:
            with _PAIRING_OP_LOCK:
                with get_db_connection(custom_db_path) as conn:
                    conn.execute(
                        "UPDATE mobile_voice_commands SET status = 'failed' WHERE command_id = ?",
                        (command_id,),
                    )
                    conn.commit()
            raise

        status_out = "executed"
        with _PAIRING_OP_LOCK:
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    """
                    UPDATE mobile_voice_commands
                    SET status = 'executed',
                        linked_action_id = ?,
                        result_json = ?,
                        executed_at = ?
                    WHERE command_id = ? AND device_id = ?
                    """,
                    (
                        linked_action_id,
                        json.dumps(result_out),
                        now_utc,
                        command_id,
                        principal.device_id,
                    ),
                )
                conn.commit()

    record_security_audit_event(
        event_type="mobile_voice_command_submitted",
        actor_id=principal.device_id,
        scope_required=parsed.required_scope,
        endpoint="/mobile/companion/voice-command",
        method="POST",
        status=status_out,
        details=f"command_id={command_id} request_id={clean_req_id} intent={parsed.intent_type}",
        custom_db_path=custom_db_path,
    )

    return {
        "command_id": command_id,
        "request_id": clean_req_id,
        "device_id": principal.device_id,
        "intent_type": parsed.intent_type,
        "action_category": parsed.action_category,
        "required_scope": parsed.required_scope,
        "confirmation_required": status_out == "awaiting_confirmation",
        "status": status_out,
        "summary": parsed.summary,
        "params": parsed.params,
        "params_hash": params_hash,
        "linked_action_id": linked_action_id,
        "result": result_out,
        "created_at": now_utc,
    }


def confirm_mobile_voice_command(
    *,
    principal: PairedDevicePrincipal,
    command_id: str,
    expected_params_hash: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if windows_agent_manager.is_emergency_stopped:
        raise HTTPException(
            status_code=423,
            detail="Emergency Stop is active. Pending voice command confirmation is blocked.",
        )

    init_mobile_companion_schema(custom_db_path)
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_voice_commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Voice command not found.")

            # Cross-device isolation: a paired device can ONLY confirm its own commands
            if str(row["device_id"]) != principal.device_id:
                conn.rollback()
                record_security_audit_event(
                    event_type="mobile_cross_device_confirm_denied",
                    actor_id=principal.device_id,
                    scope_required="device_isolation",
                    endpoint=f"/mobile/companion/voice-command/{command_id}/confirm",
                    method="POST",
                    status="denied_403",
                    details=f"target_device={row['device_id']}",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(status_code=403, detail="Cannot confirm a voice command owned by another device.")

            if str(row["status"]) != "awaiting_confirmation":
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=f"Command cannot be confirmed in state '{row['status']}'.",
                )

            if expected_params_hash and not hmac.compare_digest(
                expected_params_hash.strip().encode("utf-8"),
                str(row["params_hash"]).encode("utf-8"),
            ):
                conn.rollback()
                raise HTTPException(status_code=400, detail="Parameter digest mismatch on command confirmation.")

            params = json.loads(str(row["params_json"]))
            parsed = ParsedMobileVoiceIntent(
                intent_type=str(row["intent_type"]),
                action_category=str(row["action_category"]),
                required_scope=PermissionScope.APP_OPERATIONS,
                requires_confirmation=True,
                params=params,
                summary=str(row["intent_type"]),
            )
            if not principal.has_scope(parsed.required_scope):
                conn.rollback()
                raise HTTPException(status_code=403, detail="Device lacks required permission scope.")

            req_id_val = str(row["request_id"])
            cur = conn.execute(
                """
                UPDATE mobile_voice_commands
                SET status = 'executing'
                WHERE command_id = ? AND device_id = ? AND status = 'awaiting_confirmation'
                """,
                (command_id, principal.device_id),
            )
            if cur.rowcount == 0:
                conn.rollback()
                raise HTTPException(status_code=409, detail="Command confirmation state changed concurrently.")
            conn.commit()

    try:
        result_out, linked_action_id = _execute_parsed_intent(
            parsed,
            principal,
            custom_db_path=custom_db_path,
        )
    except Exception:
        with _PAIRING_OP_LOCK:
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    "UPDATE mobile_voice_commands SET status = 'failed' WHERE command_id = ? AND device_id = ?",
                    (command_id, principal.device_id),
                )
                conn.commit()
        raise

    now_utc = _now_iso()
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute(
                """
                UPDATE mobile_voice_commands
                SET status = 'executed',
                    linked_action_id = ?,
                    result_json = ?,
                    confirmed_at = ?,
                    executed_at = ?
                WHERE command_id = ? AND device_id = ? AND status = 'executing'
                """,
                (
                    linked_action_id,
                    json.dumps(result_out),
                    now_utc,
                    now_utc,
                    command_id,
                    principal.device_id,
                ),
            )
            conn.commit()

    record_security_audit_event(
        event_type="mobile_voice_command_confirmed",
        actor_id=principal.device_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/mobile/companion/voice-command/{command_id}/confirm",
        method="POST",
        status="executed",
        details=f"command_id={command_id} intent={parsed.intent_type} linked_action_id={linked_action_id}",
        custom_db_path=custom_db_path,
    )

    return {
        "command_id": command_id,
        "request_id": req_id_val,
        "device_id": principal.device_id,
        "intent_type": parsed.intent_type,
        "status": "executed",
        "linked_action_id": linked_action_id,
        "result": result_out,
        "confirmed_at": now_utc,
    }


def cancel_mobile_voice_command(
    *,
    principal: PairedDevicePrincipal,
    command_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    init_mobile_companion_schema(custom_db_path)
    with _PAIRING_OP_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mobile_voice_commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise HTTPException(status_code=404, detail="Voice command not found.")
            if str(row["device_id"]) != principal.device_id:
                conn.rollback()
                raise HTTPException(status_code=403, detail="Cannot cancel a voice command owned by another device.")
            if str(row["status"]) != "awaiting_confirmation":
                conn.rollback()
                raise HTTPException(status_code=409, detail=f"Command is already '{row['status']}'.")
            conn.execute(
                "UPDATE mobile_voice_commands SET status = 'cancelled' WHERE command_id = ?",
                (command_id,),
            )
            conn.commit()

    return {
        "command_id": command_id,
        "device_id": principal.device_id,
        "status": "cancelled",
    }


def list_mobile_voice_commands_for_device(
    device_id: str,
    *,
    limit: int = 25,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    init_mobile_companion_schema(custom_db_path)
    safe_limit = max(1, min(100, int(limit)))
    with get_db_connection(custom_db_path) as conn:
        rows = conn.execute(
            """
            SELECT command_id, device_id, request_id, intent_type, action_category,
                   params_json, params_hash, status, linked_action_id, result_json,
                   created_at, confirmed_at, executed_at
            FROM mobile_voice_commands
            WHERE device_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (device_id, safe_limit),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "command_id": str(r["command_id"]),
                    "device_id": str(r["device_id"]),
                    "request_id": str(r["request_id"]),
                    "intent_type": str(r["intent_type"]),
                    "action_category": str(r["action_category"]),
                    "params": json.loads(str(r["params_json"])),
                    "params_hash": str(r["params_hash"]),
                    "status": str(r["status"]),
                    "linked_action_id": r["linked_action_id"],
                    "result": json.loads(str(r["result_json"])) if r["result_json"] else None,
                    "created_at": str(r["created_at"]),
                    "confirmed_at": r["confirmed_at"],
                    "executed_at": r["executed_at"],
                }
            )
        return out


# =====================================================================
# PHASE 27 — COMPANION AUTOMATION, DEVICE STATE & CONSENT BOUNDARIES
# =====================================================================


def _import_automation_modules():
    try:
        from app.automation_engine import automation_engine, automation_scheduler
        from app.automation_planner import (
            approve_server_approval,
            cancel_plan_run,
            clarify_automation_plan,
            create_automation_plan,
            decide_reject_or_cancel_approval,
            execute_automation_plan,
            get_automation_plan,
            list_automation_plans,
            list_plan_runs,
            list_server_approvals,
        )
    except ImportError:
        from backend.app.automation_engine import automation_engine, automation_scheduler
        from backend.app.automation_planner import (
            approve_server_approval,
            cancel_plan_run,
            clarify_automation_plan,
            create_automation_plan,
            decide_reject_or_cancel_approval,
            execute_automation_plan,
            get_automation_plan,
            list_automation_plans,
            list_plan_runs,
            list_server_approvals,
        )
    return {
        "engine": automation_engine,
        "scheduler": automation_scheduler,
        "approve_server_approval": approve_server_approval,
        "cancel_plan_run": cancel_plan_run,
        "clarify_automation_plan": clarify_automation_plan,
        "create_automation_plan": create_automation_plan,
        "decide_reject_or_cancel_approval": decide_reject_or_cancel_approval,
        "execute_automation_plan": execute_automation_plan,
        "get_automation_plan": get_automation_plan,
        "list_automation_plans": list_automation_plans,
        "list_plan_runs": list_plan_runs,
        "list_server_approvals": list_server_approvals,
    }


def _assert_companion_not_emergency_locked() -> None:
    if windows_agent_manager.is_emergency_stopped:
        raise HTTPException(
            status_code=423,
            detail="System locked by Emergency Stop. Reconnect from the primary PC first.",
        )


def report_companion_device_state(
    *,
    principal: PairedDevicePrincipal,
    notifications_permitted: bool = False,
    battery_saver_active: bool = False,
    network_type: str = "wifi",
    app_in_foreground: bool = True,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Persist verified companion device capability & connectivity state strictly for principal.device_id."""
    init_mobile_companion_schema(custom_db_path)
    clean_net = re.sub(r"[^a-zA-Z0-9_-]", "", (network_type or "unknown").strip().lower())[:24] or "unknown"
    now_iso = _now_iso()

    with get_db_connection(custom_db_path) as conn:
        conn.execute(
            """
            INSERT INTO mobile_companion_device_states (
                device_id, platform, notifications_permitted, battery_saver_active,
                network_type, app_in_foreground, reported_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                platform = excluded.platform,
                notifications_permitted = excluded.notifications_permitted,
                battery_saver_active = excluded.battery_saver_active,
                network_type = excluded.network_type,
                app_in_foreground = excluded.app_in_foreground,
                reported_at_utc = excluded.reported_at_utc;
            """,
            (
                principal.device_id,
                principal.platform,
                int(bool(notifications_permitted)),
                int(bool(battery_saver_active)),
                clean_net,
                int(bool(app_in_foreground)),
                now_iso,
            ),
        )
        conn.commit()

    return {
        "device_id": principal.device_id,
        "platform": principal.platform,
        "notifications_permitted": bool(notifications_permitted),
        "battery_saver_active": bool(battery_saver_active),
        "network_type": clean_net,
        "app_in_foreground": bool(app_in_foreground),
        "reported_at_utc": now_iso,
        "emergency_stopped": windows_agent_manager.is_emergency_stopped,
    }


def get_companion_automation_overview(
    *,
    principal: PairedDevicePrincipal,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Return scoped companion automation state: scheduler, jobs, pending approvals, plans, and runs."""
    init_mobile_companion_schema(custom_db_path)
    mods = _import_automation_modules()

    with get_db_connection(custom_db_path) as conn:
        state_row = conn.execute(
            "SELECT * FROM mobile_companion_device_states WHERE device_id = ?;",
            (principal.device_id,),
        ).fetchone()
    try:
        from app.proactive_intelligence import list_notifications
    except ImportError:
        from backend.app.proactive_intelligence import list_notifications

    pending_approvals = mods["list_server_approvals"](status="pending", limit=20, custom_path=custom_db_path)
    device_scopes = set(principal.scopes)
    for apr in pending_approvals:
        req_scopes = set(apr.get("required_scopes") or [])
        apr["companion_can_approve"] = req_scopes.issubset(device_scopes)

    return {
        "device_id": principal.device_id,
        "device_name": principal.device_name,
        "permission_scopes": sorted(principal.scopes),
        "emergency_stopped": windows_agent_manager.is_emergency_stopped,
        "scheduler": mods["scheduler"].get_status(custom_path=custom_db_path),
        "jobs": mods["engine"].list_jobs(custom_path=custom_db_path),
        "recent_runs": mods["engine"].list_runs(limit=15, custom_path=custom_db_path),
        "pending_approvals": pending_approvals,
        "plans": mods["list_automation_plans"](limit=12, custom_path=custom_db_path),
        "plan_runs": mods["list_plan_runs"](limit=12, custom_path=custom_db_path),
        "notifications": list_notifications(unread_only=False, limit=10, custom_path=custom_db_path),
        "device_state": dict(state_row) if state_row else None,
        "server_time_utc": _now_iso(),
    }


def create_companion_plan(
    *,
    principal: PairedDevicePrincipal,
    goal: str,
    clarifications: dict[str, Any] | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to create companion plans.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    return mods["create_automation_plan"](
        goal=goal,
        clarifications=clarifications,
        actor_id=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def clarify_companion_plan(
    *,
    principal: PairedDevicePrincipal,
    plan_id: str,
    clarifications: dict[str, Any],
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to clarify companion plans.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    return mods["clarify_automation_plan"](
        plan_id,
        clarifications=clarifications,
        actor_id=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def execute_companion_plan(
    *,
    principal: PairedDevicePrincipal,
    plan_id: str,
    approval_id: str | None = None,
    expected_params_hash: str | None = None,
    idempotency_key: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to execute plans.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    plan = mods["get_automation_plan"](plan_id, custom_path=custom_db_path)
    req_scopes = set(plan.get("required_permissions") or [])
    if not req_scopes.issubset(set(principal.scopes)):
        missing = sorted(req_scopes - set(principal.scopes))
        raise HTTPException(
            status_code=403,
            detail=f"Paired mobile devices lack elevated PC scopes {missing}; execute from the primary PC.",
        )
    return mods["execute_automation_plan"](
        plan_id,
        actor_id=f"mobile:{principal.device_id}",
        approval_id=approval_id,
        expected_params_hash=expected_params_hash,
        idempotency_key=idempotency_key,
        triggered_by=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def cancel_companion_plan(
    *,
    principal: PairedDevicePrincipal,
    plan_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to cancel plans.")
    mods = _import_automation_modules()
    return mods["cancel_plan_run"](
        plan_id,
        actor_id=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def decide_companion_approval(
    *,
    principal: PairedDevicePrincipal,
    approval_id: str,
    decision: str,
    expected_params_hash: str | None = None,
    reason: str = "",
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    clean_dec = (decision or "").strip().lower()
    if clean_dec == "approve":
        # Enforces principal.scopes on server side — rejects sensitive_device_ops (403) automatically!
        return mods["approve_server_approval"](
            approval_id,
            actor_id=f"mobile:{principal.device_id}",
            actor_scopes=set(principal.scopes),
            expected_params_hash=expected_params_hash,
            custom_path=custom_db_path,
        )
    if clean_dec in {"reject", "cancel"}:
        return mods["decide_reject_or_cancel_approval"](
            approval_id,
            target_status="rejected" if clean_dec == "reject" else "cancelled",
            actor_id=f"mobile:{principal.device_id}",
            reason=reason or "Declined from mobile companion.",
            custom_path=custom_db_path,
        )
    raise HTTPException(status_code=400, detail="decision must be 'approve', 'reject', or 'cancel'.")


def toggle_companion_job(
    *,
    principal: PairedDevicePrincipal,
    job_id: str,
    enabled: bool,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to toggle workflows.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    return mods["engine"].update_job(
        job_id,
        enabled=enabled,
        actor_token_id=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def trigger_companion_job(
    *,
    principal: PairedDevicePrincipal,
    job_id: str,
    approval_id: str | None = None,
    expected_params_hash: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to run workflows.")
    _assert_companion_not_emergency_locked()
    mods = _import_automation_modules()
    job = mods["engine"].get_job(job_id, custom_path=custom_db_path)
    if job["workflow_type"] == "workspace_sync" or PermissionScope.SENSITIVE_DEVICE_OPS in MOBILE_FORBIDDEN_SCOPES and job["requires_approval"] and job["workflow_type"] == "workspace_sync":
        raise HTTPException(
            status_code=403,
            detail="PC workspace automation requires primary desktop approval and execution.",
        )
    return mods["engine"].run_job_now(
        job_id,
        triggered_by=f"mobile:{principal.device_id}",
        approval_id=approval_id,
        expected_params_hash=expected_params_hash,
        actor_token_id=f"mobile:{principal.device_id}",
        custom_path=custom_db_path,
    )


def _with_companion_preview_url(record: dict[str, Any]) -> dict[str, Any]:
    out = dict(record)
    if out.get("media_category") == "image" and out.get("processing_status") == "ready":
        out["preview_url"] = f"/mobile/companion/files/{out['file_id']}/preview"
    return out


def upload_companion_file(
    *,
    principal: PairedDevicePrincipal,
    filename: str,
    raw_bytes: bytes,
    declared_mime: str | None = None,
    conversation_id: str | None = None,
    custom_db_path: Path | None = None,
    custom_upload_root: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to upload files from companion.")
    _assert_companion_not_emergency_locked()

    try:
        from app.multimodal import ingest_uploaded_file
    except ImportError:
        from backend.app.multimodal import ingest_uploaded_file

    owner_actor_id = f"mobile:{principal.device_id}"
    record = ingest_uploaded_file(
        filename=filename,
        raw_bytes=raw_bytes,
        declared_mime=declared_mime,
        owner_actor_id=owner_actor_id,
        owner_kind="mobile",
        owner_device_id=principal.device_id,
        conversation_id=conversation_id,
        custom_db_path=custom_db_path,
        custom_upload_root=custom_upload_root,
    )
    record_security_audit_event(
        event_type="mobile_companion_file_uploaded",
        actor_id=owner_actor_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint="/mobile/companion/files/upload",
        method="POST",
        status="allowed",
        details=f"file_id={record['file_id']} format={record['detected_format']} size={record['size_bytes']}",
        custom_db_path=custom_db_path,
    )
    return _with_companion_preview_url(record)


def list_companion_files(
    *,
    principal: PairedDevicePrincipal,
    conversation_id: str | None = None,
    limit: int = 50,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to view companion files.")

    try:
        from app.multimodal import list_owned_files
    except ImportError:
        from backend.app.multimodal import list_owned_files

    files = list_owned_files(
        owner_actor_id=f"mobile:{principal.device_id}",
        conversation_id=conversation_id,
        limit=limit,
        custom_db_path=custom_db_path,
    )
    return [_with_companion_preview_url(item) for item in files]


def get_companion_file(
    *,
    principal: PairedDevicePrincipal,
    file_id: str,
    include_text: bool = True,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to access companion file details.")

    try:
        from app.multimodal import get_owned_file
    except ImportError:
        from backend.app.multimodal import get_owned_file

    item = get_owned_file(
        file_id,
        owner_actor_id=f"mobile:{principal.device_id}",
        include_text=include_text,
        custom_db_path=custom_db_path,
    )
    return _with_companion_preview_url(item)


def get_companion_file_preview_path(
    *,
    principal: PairedDevicePrincipal,
    file_id: str,
    custom_db_path: Path | None = None,
    custom_upload_root: Path | None = None,
) -> tuple[Path, str, str]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to preview companion images.")

    try:
        from app.multimodal import get_owned_image_preview_path
    except ImportError:
        from backend.app.multimodal import get_owned_image_preview_path

    return get_owned_image_preview_path(
        file_id,
        owner_actor_id=f"mobile:{principal.device_id}",
        custom_db_path=custom_db_path,
        custom_upload_root=custom_upload_root,
    )


def analyze_companion_files(
    *,
    principal: PairedDevicePrincipal,
    file_id: str,
    compare_file_ids: list[str] | None = None,
    mode: str = "summarize",
    question: str | None = None,
    preferred_language: str | None = None,
    model_name: str | None = None,
    custom_db_path: Path | None = None,
    custom_upload_root: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to analyze files from companion.")
    _assert_companion_not_emergency_locked()

    try:
        from app.multimodal import analyze_uploaded_files
    except ImportError:
        from backend.app.multimodal import analyze_uploaded_files

    return analyze_uploaded_files(
        primary_file_id=file_id,
        compare_file_ids=compare_file_ids,
        mode=mode,
        question=question,
        preferred_language=preferred_language,
        model_name=model_name,
        owner_actor_id=f"mobile:{principal.device_id}",
        custom_db_path=custom_db_path,
        custom_upload_root=custom_upload_root,
    )


def cancel_companion_file_analysis(
    *,
    principal: PairedDevicePrincipal,
    file_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to cancel file operations.")

    try:
        from app.multimodal import cancel_file_operation
    except ImportError:
        from backend.app.multimodal import cancel_file_operation

    return cancel_file_operation(
        file_id,
        owner_actor_id=f"mobile:{principal.device_id}",
        custom_db_path=custom_db_path,
    )


def delete_companion_file(
    *,
    principal: PairedDevicePrincipal,
    file_id: str,
    custom_db_path: Path | None = None,
    custom_upload_root: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to delete companion files.")

    try:
        from app.multimodal import delete_owned_file
    except ImportError:
        from backend.app.multimodal import delete_owned_file

    return delete_owned_file(
        file_id,
        owner_actor_id=f"mobile:{principal.device_id}",
        custom_db_path=custom_db_path,
        custom_upload_root=custom_upload_root,
    )


# =====================================================================
# PHASE 29: COMPANION SMART REMINDERS, PROACTIVE & CONTEXTUAL WORKFLOWS
# =====================================================================


def _load_smart_reminders_module():
    try:
        from backend.app import smart_reminders as sr
    except ImportError:
        from . import smart_reminders as sr
    return sr


def list_companion_reminders(
    *,
    principal: PairedDevicePrincipal,
    status: str | None = None,
    include_completed: bool = True,
    limit: int = 50,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to view reminders.")
    sr = _load_smart_reminders_module()
    return sr.list_reminders(
        status=status,
        include_completed=include_completed,
        limit=limit,
        custom_path=custom_db_path,
    )


def parse_companion_reminder(
    *,
    principal: PairedDevicePrincipal,
    text: str,
    timezone_name: str = "UTC",
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to parse reminder drafts.")
    sr = _load_smart_reminders_module()
    try:
        return sr.parse_natural_language_reminder(text, timezone_name=timezone_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def create_companion_reminder(
    *,
    principal: PairedDevicePrincipal,
    title: str,
    due_at_utc: str | None = None,
    local_date_str: str | None = None,
    local_time_spec: str | None = None,
    timezone_name: str = "UTC",
    recurrence_type: str = "once",
    recurrence_config: dict[str, Any] | None = None,
    priority: str = "normal",
    notes: str = "",
    confirmed: bool = False,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to create reminders.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.create_reminder(
            title=title,
            due_at_utc=due_at_utc,
            local_date_str=local_date_str,
            local_time_spec=local_time_spec,
            timezone_name=timezone_name,
            recurrence_type=recurrence_type,
            recurrence_config=recurrence_config,
            priority=priority,
            notes=notes,
            source_channel="android_companion",
            created_by_device_id=principal.device_id,
            confirmed=confirmed,
            custom_path=custom_db_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def snooze_companion_reminder(
    *,
    principal: PairedDevicePrincipal,
    reminder_id: str,
    snooze_minutes: int = 15,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to snooze reminders.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.snooze_reminder(reminder_id, snooze_minutes=snooze_minutes, custom_path=custom_db_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def complete_companion_reminder(
    *,
    principal: PairedDevicePrincipal,
    reminder_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to complete reminders.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.complete_reminder(reminder_id, custom_path=custom_db_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def delete_companion_reminder(
    *,
    principal: PairedDevicePrincipal,
    reminder_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to delete reminders.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.delete_reminder(reminder_id, custom_path=custom_db_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def list_companion_contextual_workflows(
    *,
    principal: PairedDevicePrincipal,
    status: str | None = None,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to view contextual workflows.")
    sr = _load_smart_reminders_module()
    return sr.list_contextual_workflows(status=status, custom_path=custom_db_path)


def create_companion_contextual_workflow(
    *,
    principal: PairedDevicePrincipal,
    natural_language_prompt: str,
    timezone_name: str = "UTC",
    confirmed: bool = False,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to create contextual workflows.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.create_contextual_workflow(
            natural_language_prompt=natural_language_prompt,
            timezone_name=timezone_name,
            confirmed=confirmed,
            created_by_device_id=principal.device_id,
            custom_path=custom_db_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def confirm_companion_contextual_workflow(
    *,
    principal: PairedDevicePrincipal,
    workflow_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to confirm contextual workflows.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.confirm_contextual_workflow(workflow_id, custom_path=custom_db_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def handle_companion_notification_action(
    *,
    principal: PairedDevicePrincipal,
    notification_id: str,
    action: str,
    params: dict[str, Any] | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to act on notifications.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        return sr.handle_notification_action(
            notification_id,
            action=action,
            params=params,
            custom_path=custom_db_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def list_companion_memories(
    *,
    principal: PairedDevicePrincipal,
    query: str | None = None,
    category: str | None = None,
    limit: int = 50,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to view companion memories.")
    try:
        from .personal_intelligence import (
            list_personal_memories,
            retrieve_relevant_memories,
            serialize_personal_memory_for_api,
        )
    except ImportError:
        from backend.app.personal_intelligence import (
            list_personal_memories,
            retrieve_relevant_memories,
            serialize_personal_memory_for_api,
        )

    clean_q = (query or "").strip()
    retrieval_mode = "list"
    if clean_q:
        sem = retrieve_relevant_memories(
            query=clean_q,
            category=category,
            limit=limit,
            min_relevance=0.14,
            include_standing_preferences=False,
            custom_path=custom_db_path,
        )
        raw_items = sem.get("memories", [])
        retrieval_mode = str(sem.get("retrieval_mode") or "semantic")
    else:
        raw_items = list_personal_memories(
            category=category,
            approval_status="approved",
            archive_status="active",
            limit=limit,
            custom_path=custom_db_path,
        )
    items = [serialize_personal_memory_for_api(m) for m in raw_items]
    return {"memories": items, "count": len(items), "retrieval_mode": retrieval_mode}


def create_companion_memory(
    *,
    principal: PairedDevicePrincipal,
    content: str,
    category: str = "user_preferences",
    scope: str = "global",
    project_id: str | None = None,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to save memories.")
    _assert_companion_not_emergency_locked()
    try:
        from .memory import is_memory_enabled
        from .personal_intelligence import (
            create_personal_memory,
            serialize_personal_memory_for_api,
        )
    except ImportError:
        from backend.app.memory import is_memory_enabled
        from backend.app.personal_intelligence import (
            create_personal_memory,
            serialize_personal_memory_for_api,
        )

    if not is_memory_enabled(custom_db_path=custom_db_path):
        raise HTTPException(
            status_code=409,
            detail="Persistent memory is currently disabled. Enable memory settings to save new memories.",
        )
    try:
        created = create_personal_memory(
            content=content,
            category=category,
            scope=scope,
            project_id=project_id,
            source_type="explicit_user",
            metadata={"source_device_id": principal.device_id, "source_platform": principal.platform},
            dedupe=True,
            custom_path=custom_db_path,
        )
        serialized = serialize_personal_memory_for_api(created)
        try:
            from .cloud_connectivity import companion_push_hub

            companion_push_hub.broadcast_event(
                event_type="sync.memory_updated",
                payload={"action": "created", "memory_id": serialized.get("id"), "category": serialized.get("category")},
                custom_db_path=custom_db_path,
            )
        except Exception:
            pass
        return serialized
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def delete_companion_memory(
    *,
    principal: PairedDevicePrincipal,
    memory_id: str,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to delete memories.")
    _assert_companion_not_emergency_locked()
    try:
        from .personal_intelligence import delete_personal_memory
    except ImportError:
        from backend.app.personal_intelligence import delete_personal_memory

    ok = delete_personal_memory(memory_id, custom_path=custom_db_path)
    if not ok:
        raise HTTPException(status_code=404, detail="Personal memory not found.")
    try:
        from .cloud_connectivity import companion_push_hub

        companion_push_hub.broadcast_event(
            event_type="sync.memory_updated",
            payload={"action": "deleted", "memory_id": memory_id},
            custom_db_path=custom_db_path,
        )
    except Exception:
        pass
    parsed_id: int | str = int(memory_id) if str(memory_id).strip().isdigit() else memory_id
    return {"deleted": True, "id": parsed_id}


def get_companion_preferences(
    *,
    principal: PairedDevicePrincipal,
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required to view companion preferences.")
    sr = _load_smart_reminders_module()
    return sr.get_extended_intelligence_preferences(custom_path=custom_db_path)


def update_companion_preferences(
    *,
    principal: PairedDevicePrincipal,
    updates: dict[str, Any],
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required to update companion preferences.")
    _assert_companion_not_emergency_locked()
    sr = _load_smart_reminders_module()
    try:
        prefs = sr.update_extended_intelligence_preferences(updates, custom_path=custom_db_path)
        try:
            from .cloud_connectivity import companion_push_hub

            companion_push_hub.broadcast_event(
                event_type="sync.preferences_updated",
                payload={"updated_at": prefs.get("updated_at")},
                custom_db_path=custom_db_path,
            )
        except Exception:
            pass
        return prefs
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


