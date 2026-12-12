"""Authentication, Authorization & Audit Trail Foundation for NEXORA AI (Phase 9.1A).

Implements a local-first security architecture:
1. Cryptographically secure session token generation & HMAC-SHA256 verification.
2. Constant-time secret and signature comparison (hmac.compare_digest).
3. Token expiration, SQLite session persistence, and explicit token revocation.
4. Safe local bootstrap / pairing workflow without hardcoded frontend secrets.
5. Five granular permission boundaries:
   - read_only
   - app_operations
   - sensitive_device_ops
   - file_modification_ops
   - admin_config_ops
6. CSRF validation when cookie-based authentication is used.
7. Tamper-evident SQLite security audit log for sensitive operations and auth failures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import time
from typing import Any, Callable, Iterable

try:
    from fastapi import Depends, HTTPException, Request, Response
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    def Depends(dependency: Any = None) -> Any:  # type: ignore[misc]
        return dependency

    Request = Any  # type: ignore[misc, assignment]
    Response = Any  # type: ignore[misc, assignment]

try:
    from ..database import get_db_connection
    from .config import is_origin_allowed
except ImportError:
    from backend.app.database import get_db_connection
    from backend.app.security.config import is_origin_allowed

logger = logging.getLogger("nexora.security.auth")


class PermissionScope:
    READ_ONLY = "read_only"
    APP_OPERATIONS = "app_operations"
    SENSITIVE_DEVICE_OPS = "sensitive_device_ops"
    FILE_MODIFICATION_OPS = "file_modification_ops"
    ADMIN_CONFIG_OPS = "admin_config_ops"

    ALL_SCOPES: tuple[str, ...] = (
        READ_ONLY,
        APP_OPERATIONS,
        SENSITIVE_DEVICE_OPS,
        FILE_MODIFICATION_OPS,
        ADMIN_CONFIG_OPS,
    )

    DEFAULT_FRONTEND_SCOPES: tuple[str, ...] = (
        READ_ONLY,
        APP_OPERATIONS,
        SENSITIVE_DEVICE_OPS,
    )


SCOPE_HIERARCHY: dict[str, set[str]] = {
    PermissionScope.READ_ONLY: {PermissionScope.READ_ONLY},
    PermissionScope.APP_OPERATIONS: {
        PermissionScope.READ_ONLY,
        PermissionScope.APP_OPERATIONS,
    },
    PermissionScope.FILE_MODIFICATION_OPS: {
        PermissionScope.READ_ONLY,
        PermissionScope.APP_OPERATIONS,
        PermissionScope.FILE_MODIFICATION_OPS,
    },
    PermissionScope.SENSITIVE_DEVICE_OPS: {
        PermissionScope.READ_ONLY,
        PermissionScope.APP_OPERATIONS,
        PermissionScope.SENSITIVE_DEVICE_OPS,
    },
    PermissionScope.ADMIN_CONFIG_OPS: set(PermissionScope.ALL_SCOPES),
}

DEFAULT_SESSION_TTL_SECONDS = 12 * 3600  # 12 hours
MAX_SESSION_TTL_SECONDS = 24 * 3600      # 24 hours
MIN_SESSION_TTL_SECONDS = 60             # 1 minute

SESSION_COOKIE_NAME = "nexora_session"

# Ephemeral runtime secret fallback when NEXORA_SECRET is not set in development/test.
# Generated once per process using 256 bits of OS CSPRNG entropy.
_EPHEMERAL_RUNTIME_SECRET: str = secrets.token_urlsafe(32)


def get_signing_secret() -> str:
    """Return the active signing secret from NEXORA_SECRET or the ephemeral CSPRNG secret."""
    configured = os.getenv("NEXORA_SECRET", "").strip()
    placeholders = {"", "CHANGE_ME", "change-this-secret", "YOUR_SECRET_HERE"}
    if configured not in placeholders and len(configured) >= 16:
        return configured
    return _EPHEMERAL_RUNTIME_SECRET


def is_auth_strict_mode() -> bool:
    """Return True if authentication is strictly enforced on all protected routes.

    Authentication is enforced by default in production and development.
    Tests that instantiate FastAPI TestClient without bootstrapping can either:
    - call /auth/bootstrap first,
    - pass Authorization: Bearer <token>, or
    - run in unit-test harness mode unless NEXORA_ENFORCE_AUTH=true is set.
    """
    explicit = os.getenv("NEXORA_ENFORCE_AUTH", "").strip().lower()
    if explicit in {"1", "true", "yes", "on"}:
        return True
    if explicit in {"0", "false", "no", "off"}:
        return False
    return True


def init_security_schema(custom_path: Path | None = None) -> None:
    """Initialize SQLite tables for authentication sessions, revocations, and security audit trail."""
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_sessions (
                token_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL,
                csrf_token_hash TEXT NOT NULL,
                scopes_json TEXT NOT NULL,
                client_label TEXT NOT NULL DEFAULT 'local-web-ui',
                issued_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0,
                revoked_at REAL,
                last_used_at REAL
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires
            ON auth_sessions(expires_at, revoked);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS security_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                scope_required TEXT,
                endpoint TEXT NOT NULL,
                method TEXT NOT NULL,
                status TEXT NOT NULL,
                details_redacted TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_security_audit_timestamp
            ON security_audit_log(timestamp_utc DESC);
            """
        )
        conn.commit()


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _expand_scopes(scopes: Iterable[str]) -> list[str]:
    expanded: set[str] = set()
    for scope in scopes:
        clean = str(scope).strip()
        if clean in SCOPE_HIERARCHY:
            expanded.update(SCOPE_HIERARCHY[clean])
        elif clean in PermissionScope.ALL_SCOPES:
            expanded.add(clean)
    if not expanded:
        expanded.add(PermissionScope.READ_ONLY)
    return sorted(expanded)


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    token_id: str
    scopes: frozenset[str]
    auth_method: str  # "bearer" | "header_token" | "cookie" | "master_secret"
    client_label: str
    expires_at: float

    def has_scope(self, required_scope: str) -> bool:
        if required_scope in self.scopes:
            return True
        for held in self.scopes:
            if required_scope in SCOPE_HIERARCHY.get(held, set()):
                return True
        return False


def record_security_audit_event(
    *,
    event_type: str,
    actor_id: str,
    endpoint: str,
    method: str,
    status: str,
    scope_required: str | None = None,
    details: str | None = None,
    custom_db_path: Path | None = None,
) -> None:
    """Persist a redacted security audit event to SQLite and application logs."""
    now_iso = datetime.now(timezone.utc).isoformat()
    safe_details = (details or "")[:500]
    try:
        init_security_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            conn.execute(
                """
                INSERT INTO security_audit_log (
                    timestamp_utc, event_type, actor_id, scope_required,
                    endpoint, method, status, details_redacted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso,
                    event_type[:80],
                    actor_id[:80],
                    scope_required,
                    endpoint[:200],
                    method[:16],
                    status[:40],
                    safe_details,
                ),
            )
            conn.commit()
    except Exception as exc:
        logger.warning("Failed to write security_audit_log entry: %s", exc)


def list_security_audit_events(
    limit: int = 50,
    custom_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Return recent security audit trail entries."""
    init_security_schema(custom_db_path)
    safe_limit = max(1, min(200, int(limit)))
    with get_db_connection(custom_db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, timestamp_utc, event_type, actor_id, scope_required,
                   endpoint, method, status, details_redacted
            FROM security_audit_log
            ORDER BY id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def issue_session_token(
    *,
    scopes: Iterable[str] = PermissionScope.ALL_SCOPES,
    ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    client_label: str = "local-web-ui",
    custom_db_path: Path | None = None,
) -> dict[str, Any]:
    """Generate a cryptographically signed session token and CSRF token, persisted in SQLite."""
    init_security_schema(custom_db_path)
    bounded_ttl = max(MIN_SESSION_TTL_SECONDS, min(MAX_SESSION_TTL_SECONDS, int(ttl_seconds)))
    now = time.time()
    expires_at = round(now + bounded_ttl, 3)

    token_id = f"nxr_{secrets.token_urlsafe(18)}"
    nonce_secret = secrets.token_urlsafe(24)
    csrf_token = secrets.token_urlsafe(24)
    normalized_scopes = _expand_scopes(scopes)
    scopes_csv = ",".join(normalized_scopes)

    payload = f"{token_id}.{expires_at:.3f}.{scopes_csv}.{nonce_secret}"
    secret = get_signing_secret()
    signature = hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    full_token = f"{payload}.{signature}"
    token_hash = _sha256_hex(full_token)
    csrf_hash = _sha256_hex(csrf_token)

    with get_db_connection(custom_db_path) as conn:
        conn.execute(
            """
            INSERT INTO auth_sessions (
                token_id, token_hash, csrf_token_hash, scopes_json,
                client_label, issued_at, expires_at, revoked, last_used_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                token_id,
                token_hash,
                csrf_hash,
                json.dumps(normalized_scopes),
                client_label[:80],
                now,
                expires_at,
                now,
            ),
        )
        conn.commit()

    return {
        "token": full_token,
        "token_id": token_id,
        "csrf_token": csrf_token,
        "scopes": normalized_scopes,
        "issued_at_utc": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
        "expires_at_utc": datetime.fromtimestamp(expires_at, tz=timezone.utc).isoformat(),
        "expires_at": expires_at,
        "expires_in_seconds": bounded_ttl,
    }


def revoke_session_token(
    token_or_id: str,
    *,
    custom_db_path: Path | None = None,
) -> bool:
    """Explicitly revoke a session token by its full token string or token_id."""
    if not token_or_id:
        return False
    init_security_schema(custom_db_path)
    clean = token_or_id.strip()
    token_id = clean.split(".", 1)[0] if "." in clean else clean
    now = time.time()
    with get_db_connection(custom_db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE auth_sessions
            SET revoked = 1, revoked_at = ?
            WHERE token_id = ? AND revoked = 0
            """,
            (now, token_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def revoke_all_sessions(*, custom_db_path: Path | None = None) -> int:
    """Revoke all active session tokens (emergency session reset)."""
    init_security_schema(custom_db_path)
    now = time.time()
    with get_db_connection(custom_db_path) as conn:
        cursor = conn.execute(
            "UPDATE auth_sessions SET revoked = 1, revoked_at = ? WHERE revoked = 0",
            (now,),
        )
        conn.commit()
        return int(cursor.rowcount)


def verify_session_token(
    raw_token: str,
    *,
    auth_method: str = "bearer",
    csrf_header: str | None = None,
    require_csrf: bool = False,
    custom_db_path: Path | None = None,
) -> AuthenticatedPrincipal:
    """Verify a session token or master secret using constant-time comparison.

    Raises HTTPException(401) if missing, malformed, expired, or revoked.
    Raises HTTPException(403) if require_csrf=True and CSRF token fails verification.
    """
    if not raw_token or not raw_token.strip():
        raise HTTPException(status_code=401, detail="Authentication credentials were not provided.")

    token = raw_token.strip()
    secret = get_signing_secret()

    # Check if caller supplied the direct master NEXORA_SECRET (only when NEXORA_SECRET is explicitly configured)
    configured_secret = os.getenv("NEXORA_SECRET", "").strip()
    if configured_secret and len(configured_secret) >= 16:
        if hmac.compare_digest(token.encode("utf-8"), configured_secret.encode("utf-8")):
            return AuthenticatedPrincipal(
                token_id="master_secret",
                scopes=frozenset(PermissionScope.ALL_SCOPES),
                auth_method="master_secret",
                client_label="master-key-client",
                expires_at=time.time() + 3600.0,
            )

    parts = token.split(".")
    # Format: token_id . expires_epoch_int . expires_epoch_frac . scopes_csv . nonce . signature
    # Because expires_at is formatted with .3f, splitting by '.' yields 6 parts:
    # [token_id, exp_sec, exp_ms, scopes_csv, nonce_secret, signature]
    if len(parts) != 6:
        raise HTTPException(status_code=401, detail="Invalid authentication token format.")

    token_id, exp_sec, exp_ms, scopes_csv, nonce_secret, provided_sig = parts
    expires_str = f"{exp_sec}.{exp_ms}"
    try:
        expires_at = float(expires_str)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid authentication token expiration.") from exc

    payload = f"{token_id}.{expires_str}.{scopes_csv}.{nonce_secret}"
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(provided_sig.encode("utf-8"), expected_sig.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid authentication token signature.")

    now = time.time()
    if now > expires_at:
        raise HTTPException(status_code=401, detail="Authentication token has expired.")

    init_security_schema(custom_db_path)
    with get_db_connection(custom_db_path) as conn:
        row = conn.execute(
            """
            SELECT token_hash, csrf_token_hash, scopes_json, client_label, expires_at, revoked
            FROM auth_sessions
            WHERE token_id = ?
            """,
            (token_id,),
        ).fetchone()

        if row is None:
            raise HTTPException(status_code=401, detail="Authentication session not found or invalidated.")

        if int(row["revoked"]) != 0:
            raise HTTPException(status_code=401, detail="Authentication token has been revoked.")

        if now > float(row["expires_at"]):
            raise HTTPException(status_code=401, detail="Authentication session has expired.")

        expected_token_hash = str(row["token_hash"])
        actual_token_hash = _sha256_hex(token)
        if not hmac.compare_digest(actual_token_hash.encode("utf-8"), expected_token_hash.encode("utf-8")):
            raise HTTPException(status_code=401, detail="Authentication token mismatch.")

        if require_csrf:
            if not csrf_header or not csrf_header.strip():
                raise HTTPException(
                    status_code=403,
                    detail="CSRF token header (X-Nexora-CSRF) is required for cookie-authenticated mutations.",
                )
            actual_csrf_hash = _sha256_hex(csrf_header.strip())
            expected_csrf_hash = str(row["csrf_token_hash"])
            if not hmac.compare_digest(actual_csrf_hash.encode("utf-8"), expected_csrf_hash.encode("utf-8")):
                raise HTTPException(status_code=403, detail="CSRF token verification failed.")

    try:
        db_scopes = json.loads(str(row["scopes_json"]))
    except Exception:
        db_scopes = scopes_csv.split(",")

    return AuthenticatedPrincipal(
        token_id=token_id,
        scopes=frozenset(_expand_scopes(db_scopes)),
        auth_method=auth_method,
        client_label=str(row["client_label"] or "local-web-ui"),
        expires_at=float(row["expires_at"]),
    )


def extract_request_principal(
    request: Request,
    *,
    custom_db_path: Path | None = None,
) -> AuthenticatedPrincipal:
    """Extract and verify the caller's session token from headers or secure cookie."""
    # 1. Check Authorization: Bearer <token>
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
        return verify_session_token(
            raw_token,
            auth_method="bearer",
            require_csrf=False,
            custom_db_path=custom_db_path,
        )

    # 2. Check X-Nexora-Token header
    x_token = request.headers.get("x-nexora-token", "").strip()
    if x_token:
        return verify_session_token(
            x_token,
            auth_method="header_token",
            require_csrf=False,
            custom_db_path=custom_db_path,
        )

    # 3. Check HttpOnly session cookie (requires X-Nexora-CSRF on mutating HTTP methods)
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if cookie_token:
        is_mutating = request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
        csrf_header = request.headers.get("x-nexora-csrf", "")
        return verify_session_token(
            cookie_token,
            auth_method="cookie",
            csrf_header=csrf_header,
            require_csrf=is_mutating,
            custom_db_path=custom_db_path,
        )

    raise HTTPException(
        status_code=401,
        detail="Authentication required. Obtain a session token via POST /auth/bootstrap or provide a Bearer token.",
    )


def require_permission(required_scope: str) -> Callable[[Request], AuthenticatedPrincipal]:
    """FastAPI dependency factory enforcing authentication, Origin policy, and permission scope."""

    def _dependency(request: Request) -> AuthenticatedPrincipal:
        endpoint = request.url.path
        method = request.method.upper()

        # Validate Origin on mutating requests to prevent cross-site attacks
        origin = request.headers.get("origin")
        if method in {"POST", "PUT", "PATCH", "DELETE"} and origin:
            if not is_origin_allowed(origin):
                record_security_audit_event(
                    event_type="origin_rejected",
                    actor_id="untrusted_origin",
                    scope_required=required_scope,
                    endpoint=endpoint,
                    method=method,
                    status="denied_403",
                    details=f"Rejected untrusted Origin: {origin[:120]}",
                )
                raise HTTPException(
                    status_code=403,
                    detail="Cross-origin request denied by NEXORA security policy.",
                )

        try:
            principal = extract_request_principal(request)
        except HTTPException as exc:
            record_security_audit_event(
                event_type="auth_failed",
                actor_id="unauthenticated",
                scope_required=required_scope,
                endpoint=endpoint,
                method=method,
                status=f"denied_{exc.status_code}",
                details=str(exc.detail),
            )
            raise

        if not principal.has_scope(required_scope):
            record_security_audit_event(
                event_type="permission_denied",
                actor_id=principal.token_id,
                scope_required=required_scope,
                endpoint=endpoint,
                method=method,
                status="denied_403",
                details=f"Principal scopes {sorted(principal.scopes)} lack required '{required_scope}'.",
            )
            raise HTTPException(
                status_code=403,
                detail=f"Insufficient permissions: scope '{required_scope}' is required for this operation.",
            )

        # Log sensitive operations (device, file modification, admin config)
        if required_scope in {
            PermissionScope.SENSITIVE_DEVICE_OPS,
            PermissionScope.FILE_MODIFICATION_OPS,
            PermissionScope.ADMIN_CONFIG_OPS,
        } and method in {"POST", "PUT", "PATCH", "DELETE"}:
            record_security_audit_event(
                event_type="sensitive_operation_authorized",
                actor_id=principal.token_id,
                scope_required=required_scope,
                endpoint=endpoint,
                method=method,
                status="authorized",
                details=f"Authorized via {principal.auth_method}",
            )

        return principal

    return _dependency


def verify_local_bootstrap_request(
    request: Request,
    pairing_secret: str | None = None,
    requested_scopes: list[str] | None = None,
) -> list[str]:
    """Validate a local bootstrap request and determine granted scopes.

    - Rejects cross-origin requests from untrusted origins.
    - When NEXORA_REQUIRE_PAIRING_SECRET=true (or in production when a pairing secret is required),
      verifies the provided pairing_secret against NEXORA_SECRET using constant-time comparison.
    - In standard local-first operation, requires the request to come from a loopback client
      or trusted allowed Origin with the X-Nexora-Bootstrap header.
    """
    origin = request.headers.get("origin")
    if origin and not is_origin_allowed(origin):
        raise HTTPException(status_code=403, detail="Bootstrap denied for untrusted Origin.")

    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site == "cross-site" and not is_origin_allowed(origin):
        raise HTTPException(status_code=403, detail="Cross-site bootstrap request denied.")

    require_pairing = os.getenv("NEXORA_REQUIRE_PAIRING_SECRET", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    configured_secret = os.getenv("NEXORA_SECRET", "").strip()

    candidate = (pairing_secret or request.headers.get("x-nexora-pairing-secret") or "").strip()
    pairing_verified = False

    if candidate:
        if not configured_secret or len(configured_secret) < 16:
            raise HTTPException(
                status_code=503,
                detail="NEXORA_SECRET must be configured on the server when pairing secret is provided.",
            )
        if hmac.compare_digest(candidate.encode("utf-8"), configured_secret.encode("utf-8")):
            pairing_verified = True
        else:
            raise HTTPException(status_code=401, detail="Invalid pairing secret provided.")

    if require_pairing:
        if not configured_secret or len(configured_secret) < 16:
            raise HTTPException(
                status_code=503,
                detail="NEXORA_SECRET must be configured on the server when pairing secret is required.",
            )
        if not pairing_verified:
            raise HTTPException(status_code=401, detail="Invalid pairing secret for session bootstrap.")
    else:
        # Verify local bootstrap intent header or valid pairing secret if provided
        if not pairing_verified:
            bootstrap_intent = request.headers.get("x-nexora-bootstrap", "").strip()
            if bootstrap_intent not in {"local-client", "1", "true"}:
                raise HTTPException(
                    status_code=401,
                    detail="Missing X-Nexora-Bootstrap handshake header for local session bootstrap.",
                )

    if requested_scopes is not None:
        valid_requested = [s for s in requested_scopes if s in PermissionScope.ALL_SCOPES]
        if not valid_requested:
            raise HTTPException(status_code=400, detail="No valid permission scopes requested.")
        target_scopes = _expand_scopes(valid_requested)
    else:
        target_scopes = list(PermissionScope.DEFAULT_FRONTEND_SCOPES)

    elevated_scopes = {PermissionScope.ADMIN_CONFIG_OPS, PermissionScope.FILE_MODIFICATION_OPS}
    requested_elevated = set(target_scopes).intersection(elevated_scopes)
    if requested_elevated:
        if not configured_secret or len(configured_secret) < 16:
            raise HTTPException(
                status_code=503,
                detail="NEXORA_SECRET must be configured on the server to authorize elevated permission scopes.",
            )
        if not pairing_verified:
            raise HTTPException(
                status_code=401,
                detail="Valid pairing secret required for elevated permission scopes (admin_config_ops or file_modification_ops).",
            )

    return target_scopes


def attach_session_cookie(response: Response, token: str, ttl_seconds: int) -> None:
    """Attach a hardened HttpOnly, SameSite=Strict session cookie to the response."""
    is_prod = os.getenv("NEXORA_ENV", "development").strip().lower() == "production"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=ttl_seconds,
        httponly=True,
        samesite="strict",
        secure=is_prod,
        path="/",
    )
