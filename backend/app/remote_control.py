"""Phase 7 — Secure WebRTC Screen Sharing, Authenticated Signaling & Consent-Based Remote PC Control.

Security architecture:
1. Separate authentication:
   - PC owner endpoints require primary session authentication with `sensitive_device_ops`.
   - Mobile companion endpoints require paired device credential (`nxr_dev_...`) verified against
     `paired_devices` in SQLite.
2. Session binding & least privilege:
   - Every screen-sharing session is explicitly initiated locally by the PC owner and bound to ONE
     active paired `device_id`.
   - Default mode is strictly `view_only` with `allow_mouse = False`, `allow_keyboard = False`.
   - Short-lived session IDs + one-time `session_auth_token` required for mobile join.
   - Cross-device access, replay of signaling/input messages, expired sessions, and invalid SDP/ICE
     payloads are rejected and audited.
3. Ephemeral signaling & TURN credential hygiene:
   - WebRTC SDP offers/answers and ICE candidate queues live strictly in memory and are wiped
     immediately when a session ends, expires, revokes, or hits Emergency Stop.
   - SQLite `remote_sessions` persists ONLY minimal non-sensitive lifecycle metadata (never SDP,
     ICE candidates, session auth tokens, or capability secrets).
   - Default ICE config uses host-only local/LAN candidates (no unsolicited public STUN/TURN).
     If `NEXORA_TURN_URL` + `NEXORA_TURN_SHARED_SECRET` are configured, short-lived HMAC-SHA1
     ephemeral TURN credentials (10-min TTL) are minted; permanent secrets are never returned.
4. Two-step local consent for remote mouse/keyboard input:
   - Enabling remote control requires explicit local PC owner confirmation (`warning_acknowledged`
     AND `explicit_confirm`) bound to the specific `session_id` and `device_id`.
   - Mints a dedicated session-scoped capability (`capability_id` + backend-only `capability_secret`),
     registered with the loopback desktop agent (`/remote-input/grant`) via `NEXORA_AGENT_TOKEN`.
   - Browser and mobile NEVER receive `NEXORA_AGENT_TOKEN` or `capability_secret`.
5. Global Emergency Stop:
   - Terminates all active sessions, wipes SDP/ICE buffers, revokes all remote-input capabilities
     locally and on the desktop agent, blocks new sessions until explicitly reset by the PC owner,
     and records a redacted security audit event.
"""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any, Callable, Optional

try:
    from fastapi import HTTPException
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

try:
    from .database import get_db_connection
    from .mobile_pairing import (
        PairedDevicePrincipal,
        init_mobile_companion_schema,
        register_device_revocation_hook,
    )
    from .security.auth import (
        PermissionScope,
        init_security_schema,
        record_security_audit_event,
    )
    from .services.agent_client import windows_agent_manager
except ImportError:
    from backend.app.database import get_db_connection
    from backend.app.mobile_pairing import (
        PairedDevicePrincipal,
        init_mobile_companion_schema,
        register_device_revocation_hook,
    )
    from backend.app.security.auth import (
        PermissionScope,
        init_security_schema,
        record_security_audit_event,
    )
    from backend.app.services.agent_client import windows_agent_manager

logger = logging.getLogger("nexora.remote_control")

DEFAULT_SESSION_TTL_SECONDS = 900.0  # 15 minutes
MIN_SESSION_TTL_SECONDS = 0.05
MAX_SESSION_TTL_SECONDS = 3600.0  # 1 hour max

DEFAULT_CAPABILITY_TTL_SECONDS = 600.0  # 10 minutes max per consent grant
MIN_CAPABILITY_TTL_SECONDS = 0.05
MAX_CAPABILITY_TTL_SECONDS = 1800.0

MAX_SDP_BYTES = 32 * 1024
MAX_ICE_CANDIDATE_BYTES = 2048
MAX_ICE_QUEUE_PER_SIDE = 120
MAX_SIGNAL_REQUESTS_PER_MIN = 180
MAX_INPUT_EVENTS_PER_MIN = 240

_SENSITIVE_SIGNAL_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|"
    r"nxr_dev_[0-9A-Za-z._\-]+|nxr_[0-9A-Za-z._\-]{20,}|"
    r"Bearer\s+[A-Za-z0-9._~+/-]{16,}|-----BEGIN\s+[A-Z\s]+KEY-----)",
    re.IGNORECASE,
)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{4,120}$")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _load_desktop_agent_module():
    agent_path = Path(__file__).resolve().parents[2] / "desktop-agent" / "agent.py"
    spec = importlib.util.spec_from_file_location("nexora_desktop_agent_p7", agent_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load desktop-agent/agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def init_remote_control_schema(custom_path: Path | None = None) -> None:
    """Safely initialize additive SQLite metadata table for Phase 7 sessions (ZERO SDP/ICE/secrets stored)."""
    init_security_schema(custom_path)
    init_mobile_companion_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS remote_sessions (
                session_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                device_name TEXT NOT NULL,
                created_by_token_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'awaiting_mobile',
                mode TEXT NOT NULL DEFAULT 'view_only',
                remote_control_enabled INTEGER NOT NULL DEFAULT 0,
                allow_mouse INTEGER NOT NULL DEFAULT 0,
                allow_keyboard INTEGER NOT NULL DEFAULT 0,
                created_at_utc TEXT NOT NULL,
                expires_at_utc TEXT NOT NULL,
                ended_at_utc TEXT,
                end_reason TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_remote_sessions_device_status
            ON remote_sessions(device_id, status);
            """
        )
        conn.commit()


def build_ice_server_config(*, ttl_seconds: int = 600) -> dict[str, Any]:
    """Build WebRTC ICE server configuration with short-lived TURN credentials if configured.

    Privacy policy:
    - By default, returns NO public third-party STUN/TURN servers (host/LAN candidates only).
    - If NEXORA_STUN_URLS is configured, includes only those explicit URLs and flags privacy note.
    - If NEXORA_TURN_URL + NEXORA_TURN_SHARED_SECRET are configured, generates ephemeral HMAC-SHA1
      time-limited TURN credentials (coturn/RFC 5766 REST pattern) without exposing the shared secret.
    """
    ice_servers: list[dict[str, Any]] = []
    uses_public_stun = False
    uses_turn = False

    raw_stun = (os.getenv("NEXORA_STUN_URLS") or "").strip()
    if raw_stun:
        stun_urls = [u.strip() for u in raw_stun.split(",") if u.strip().startswith(("stun:", "stuns:"))]
        if stun_urls:
            ice_servers.append({"urls": stun_urls})
            uses_public_stun = True

    turn_url = (os.getenv("NEXORA_TURN_URL") or "").strip()
    turn_secret = (os.getenv("NEXORA_TURN_SHARED_SECRET") or "").strip()
    if turn_url and turn_secret and turn_url.startswith(("turn:", "turns:")):
        bounded_ttl = max(60, min(int(ttl_seconds), 1800))
        expiry_ts = int(time.time()) + bounded_ttl
        ephemeral_user = f"{expiry_ts}:{secrets.token_hex(6)}"
        digest = hmac.new(
            turn_secret.encode("utf-8"),
            ephemeral_user.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        ephemeral_cred = base64.b64encode(digest).decode("ascii")
        ice_servers.append(
            {
                "urls": [turn_url],
                "username": ephemeral_user,
                "credential": ephemeral_cred,
            }
        )
        uses_turn = True

    if not ice_servers:
        privacy_notice = (
            "Local host-only ICE mode (no public STUN/TURN configured). "
            "Works on same LAN/localhost without sending IP metadata to third-party relays. "
            "Configure self-hosted NEXORA_TURN_URL + NEXORA_TURN_SHARED_SECRET for cross-NAT mobile networks."
        )
    elif uses_turn:
        privacy_notice = (
            "Using configured TURN relay with short-lived ephemeral credentials (permanent TURN secret stays server-side)."
        )
    else:
        privacy_notice = (
            "Using configured STUN server(s). Note: STUN servers observe your public IP address for NAT traversal."
        )

    return {
        "iceServers": ice_servers,
        "uses_public_stun": uses_public_stun,
        "uses_turn": uses_turn,
        "privacy_notice": privacy_notice,
    }


def _contains_runtime_secrets(text: str) -> bool:
    if not text:
        return False
    if _SENSITIVE_SIGNAL_RE.search(text):
        return True
    for env_key in ("NEXORA_AGENT_TOKEN", "NEXORA_SECRET", "GEMINI_API_KEY", "NEXORA_TURN_SHARED_SECRET"):
        val = (os.getenv(env_key) or "").strip()
        if len(val) >= 12 and val in text:
            return True
    return False


def validate_sdp_payload(sdp_type: str, sdp: str, *, expected_type: str) -> tuple[str, str]:
    clean_type = (sdp_type or "").strip().lower()
    if clean_type != expected_type:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid SDP type '{sdp_type}'; expected '{expected_type}'.",
        )
    if not isinstance(sdp, str):
        raise HTTPException(status_code=400, detail="SDP body must be a string.")
    clean_sdp = sdp.strip()
    if not clean_sdp or len(clean_sdp.encode("utf-8")) > MAX_SDP_BYTES:
        raise HTTPException(status_code=400, detail="SDP payload is empty or exceeds maximum size (32 KB).")
    if "\x00" in clean_sdp:
        raise HTTPException(status_code=400, detail="Null bytes are forbidden in SDP payloads.")
    if _contains_runtime_secrets(clean_sdp):
        raise HTTPException(status_code=400, detail="Rejected SDP containing embedded credential or secret material.")

    # Verify essential RFC 4566 / WebRTC SDP structural lines
    lines = [ln.strip() for ln in clean_sdp.splitlines() if ln.strip()]
    has_v = any(ln == "v=0" for ln in lines)
    has_o = any(ln.startswith("o=") for ln in lines)
    has_s = any(ln.startswith("s=") for ln in lines)
    has_m = any(ln.startswith("m=") for ln in lines)
    if not (has_v and has_o and has_s and has_m):
        raise HTTPException(
            status_code=400,
            detail="Malformed WebRTC SDP payload: missing required v=0, o=, s=, or m= lines.",
        )
    return clean_type, clean_sdp


def validate_ice_candidate_payload(
    candidate: str,
    sdp_mid: str | None = None,
    sdp_mline_index: int | None = None,
) -> dict[str, Any]:
    if not isinstance(candidate, str):
        raise HTTPException(status_code=400, detail="ICE candidate must be a string.")
    clean_cand = candidate.strip()
    if len(clean_cand.encode("utf-8")) > MAX_ICE_CANDIDATE_BYTES:
        raise HTTPException(status_code=400, detail="ICE candidate exceeds maximum allowed length.")
    if "\x00" in clean_cand or "\r" in clean_cand or "\n" in clean_cand:
        raise HTTPException(status_code=400, detail="Control characters are forbidden in ICE candidates.")
    if _contains_runtime_secrets(clean_cand):
        raise HTTPException(status_code=400, detail="Rejected ICE candidate containing credential or secret material.")

    # Empty string denotes valid WebRTC end-of-candidates; otherwise must begin with candidate:
    if clean_cand != "":
        if not clean_cand.startswith("candidate:"):
            raise HTTPException(status_code=400, detail="Invalid ICE candidate format (must start with 'candidate:').")
        parts = clean_cand.split()
        if len(parts) < 8:
            raise HTTPException(status_code=400, detail="Malformed ICE candidate: insufficient RFC 5245 fields.")

    clean_mid = (sdp_mid or "").strip()[:64] if sdp_mid is not None else None
    if sdp_mline_index is not None:
        if not isinstance(sdp_mline_index, int) or sdp_mline_index < 0 or sdp_mline_index > 32:
            raise HTTPException(status_code=400, detail="Invalid sdpMLineIndex value.")

    return {
        "candidate": clean_cand,
        "sdpMid": clean_mid,
        "sdpMLineIndex": sdp_mline_index,
    }


@dataclass
class RemoteInputCapability:
    capability_id: str
    capability_secret: str
    session_id: str
    device_id: str
    allow_mouse: bool
    allow_keyboard: bool
    granted_by_token_id: str
    granted_at_utc: str
    expires_at_epoch: float
    expires_at_utc: str
    revoked: bool = False


CONSENT_CHALLENGE_TTL_SECONDS = 60.0


@dataclass
class ConsentChallenge:
    challenge_id: str
    session_id: str
    device_id: str
    actor_token_id: str
    created_at_epoch: float
    expires_at_epoch: float
    redeemed: bool = False
    allow_mouse: bool = True
    allow_keyboard: bool = True


@dataclass
class ActiveRemoteSession:
    session_id: str
    device_id: str
    device_name: str
    device_platform: str
    created_by_token_id: str
    session_auth_token_hash: str
    status: str  # awaiting_mobile | active | ended | expired | emergency_stopped
    mode: str  # view_only | remote_control
    created_at_epoch: float
    created_at_utc: str
    expires_at_epoch: float
    expires_at_utc: str
    screen_width: int
    screen_height: int
    mobile_joined: bool = False
    mobile_joined_at_utc: str | None = None
    ended_at_utc: str | None = None
    end_reason: str | None = None
    # Ephemeral WebRTC signaling (memory-only, NEVER persisted to DB)
    offer_sdp: dict[str, Any] | None = None
    answer_sdp: dict[str, Any] | None = None
    pc_ice_candidates: list[dict[str, Any]] = field(default_factory=list)
    mobile_ice_candidates: list[dict[str, Any]] = field(default_factory=list)
    seen_signal_message_ids: set[str] = field(default_factory=set)
    seen_input_event_ids: set[str] = field(default_factory=set)
    # Remote control consent state
    remote_control_requested: bool = False
    remote_control_requested_at_utc: str | None = None
    remote_control_request_note: str | None = None
    capability: RemoteInputCapability | None = None
    input_events_processed: int = 0


class RemoteControlSessionManager:
    """Thread-safe manager for Phase 7 WebRTC sessions, signaling, consent, and remote input."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, ActiveRemoteSession] = {}
        self._consent_challenges: dict[str, ConsentChallenge] = {}
        self._rate_buckets: dict[str, deque[float]] = {}
        self._emergency_stopped: bool = False
        self._emergency_reason: str | None = None
        # Optional test hook for deterministic remote-input execution testing
        self.custom_input_executor_fn: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None

    @property
    def is_emergency_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stopped or windows_agent_manager.is_emergency_stopped

    def reset_for_tests(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._consent_challenges.clear()
            self._rate_buckets.clear()
            self._emergency_stopped = False
            self._emergency_reason = None
            self.custom_input_executor_fn = None

    def _check_rate(self, bucket_key: str, *, limit: int, window_seconds: float = 60.0) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._rate_buckets.get(bucket_key)
            if dq is None:
                dq = deque()
                self._rate_buckets[bucket_key] = dq
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                raise HTTPException(status_code=429, detail="Rate limit exceeded for remote session operations.")
            dq.append(now)

    def _persist_session_metadata(
        self,
        sess: ActiveRemoteSession,
        *,
        custom_db_path: Path | None = None,
    ) -> None:
        """Persist strictly non-sensitive lifecycle metadata (ZERO SDP, ICE, or secrets)."""
        try:
            init_remote_control_schema(custom_db_path)
            cap = sess.capability
            cap_active = bool(cap and not cap.revoked and time.time() <= cap.expires_at_epoch)
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO remote_sessions (
                        session_id, device_id, device_name, created_by_token_id,
                        status, mode, remote_control_enabled, allow_mouse, allow_keyboard,
                        created_at_utc, expires_at_utc, ended_at_utc, end_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        status = excluded.status,
                        mode = excluded.mode,
                        remote_control_enabled = excluded.remote_control_enabled,
                        allow_mouse = excluded.allow_mouse,
                        allow_keyboard = excluded.allow_keyboard,
                        ended_at_utc = excluded.ended_at_utc,
                        end_reason = excluded.end_reason
                    """,
                    (
                        sess.session_id,
                        sess.device_id,
                        sess.device_name,
                        sess.created_by_token_id,
                        sess.status,
                        sess.mode,
                        1 if cap_active else 0,
                        1 if (cap_active and cap and cap.allow_mouse) else 0,
                        1 if (cap_active and cap and cap.allow_keyboard) else 0,
                        sess.created_at_utc,
                        sess.expires_at_utc,
                        sess.ended_at_utc,
                        sess.end_reason,
                    ),
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Failed to persist remote_sessions metadata: %s", exc)

    def _sync_agent_capability_grant(self, cap: RemoteInputCapability, screen_width: int, screen_height: int) -> bool:
        """Best-effort register session-scoped capability on loopback desktop agent if configured."""
        if not windows_agent_manager.is_token_configured():
            return False
        try:
            windows_agent_manager._request_bridge(
                "POST",
                "/remote-input/grant",
                {
                    "session_id": cap.session_id,
                    "device_id": cap.device_id,
                    "capability_id": cap.capability_id,
                    "capability_secret": cap.capability_secret,
                    "allow_mouse": cap.allow_mouse,
                    "allow_keyboard": cap.allow_keyboard,
                    "expires_at_epoch": cap.expires_at_epoch,
                    "screen_width": screen_width,
                    "screen_height": screen_height,
                },
            )
            return True
        except Exception:
            return False

    def _sync_agent_capability_revoke(self, session_id: str | None = None, reason: str = "revoked") -> None:
        if not windows_agent_manager.is_token_configured():
            return
        try:
            windows_agent_manager._request_bridge(
                "POST",
                "/remote-input/revoke",
                {"session_id": session_id, "reason": reason},
            )
        except Exception:
            pass

    def _clear_ephemeral_signals(self, sess: ActiveRemoteSession) -> None:
        sess.offer_sdp = None
        sess.answer_sdp = None
        sess.pc_ice_candidates.clear()
        sess.mobile_ice_candidates.clear()
        sess.remote_control_requested = False
        sess.remote_control_request_note = None
        if sess.capability is not None:
            sess.capability.revoked = True
            sess.capability = None
        sess.mode = "view_only"

    def _sync_session_expiry_locked(
        self,
        sess: ActiveRemoteSession,
        *,
        custom_db_path: Path | None = None,
    ) -> None:
        now = time.time()
        if sess.capability is not None and (sess.capability.revoked or now > sess.capability.expires_at_epoch):
            sess.capability.revoked = True
            sess.capability = None
            sess.mode = "view_only"
            self._sync_agent_capability_revoke(sess.session_id, reason="capability_expired")

        if sess.status in {"awaiting_mobile", "active"} and now > sess.expires_at_epoch:
            sess.status = "expired"
            sess.ended_at_utc = _now_iso()
            sess.end_reason = "Session TTL expired."
            self._clear_ephemeral_signals(sess)
            self._sync_agent_capability_revoke(sess.session_id, reason="session_expired")
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

    def _lookup_active_paired_device(
        self,
        device_id: str,
        *,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        init_mobile_companion_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            row = conn.execute(
                "SELECT device_id, device_name, platform, status, revoked_at, credential_expires_at, permission_scopes "
                "FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Target paired mobile device not found.")
        if str(row["status"]) != "active" or row["revoked_at"] is not None:
            raise HTTPException(status_code=403, detail="Target paired mobile device is revoked or inactive.")
        if time.time() > float(row["credential_expires_at"]):
            raise HTTPException(status_code=403, detail="Target paired mobile device credential has expired.")
        return dict(row)

    def _serialize_session(self, sess: ActiveRemoteSession, *, include_ice_config: bool = False) -> dict[str, Any]:
        now = time.time()
        cap = sess.capability
        cap_active = bool(
            cap is not None
            and not cap.revoked
            and now <= cap.expires_at_epoch
            and sess.status in {"awaiting_mobile", "active"}
        )
        duration_sec = (
            max(0, int(now - sess.created_at_epoch))
            if sess.status in {"awaiting_mobile", "active"}
            else 0
        )
        out: dict[str, Any] = {
            "session_id": sess.session_id,
            "device_id": sess.device_id,
            "device_name": sess.device_name,
            "device_platform": sess.device_platform,
            "status": sess.status,
            "mode": "remote_control" if cap_active else "view_only",
            "view_only": not cap_active,
            "remote_control_enabled": cap_active,
            "allow_mouse": bool(cap_active and cap and cap.allow_mouse),
            "allow_keyboard": bool(cap_active and cap and cap.allow_keyboard),
            "capability_id": cap.capability_id if cap_active and cap else None,
            "capability_expires_at_utc": cap.expires_at_utc if cap_active and cap else None,
            "mobile_joined": sess.mobile_joined,
            "mobile_joined_at_utc": sess.mobile_joined_at_utc,
            "has_offer": sess.offer_sdp is not None,
            "has_answer": sess.answer_sdp is not None,
            "pc_ice_count": len(sess.pc_ice_candidates),
            "mobile_ice_count": len(sess.mobile_ice_candidates),
            "remote_control_requested": sess.remote_control_requested and not cap_active,
            "remote_control_requested_at_utc": sess.remote_control_requested_at_utc,
            "remote_control_request_note": sess.remote_control_request_note,
            "screen_bounds": {"width": sess.screen_width, "height": sess.screen_height},
            "duration_seconds": duration_sec,
            "input_events_processed": sess.input_events_processed,
            "created_at_utc": sess.created_at_utc,
            "expires_at_utc": sess.expires_at_utc,
            "ended_at_utc": sess.ended_at_utc,
            "end_reason": sess.end_reason,
            "emergency_stopped": self.is_emergency_stopped,
        }
        if include_ice_config:
            out["ice_config"] = build_ice_server_config()
        return out

    # -----------------------------------------------------------------
    # PC OWNER OPERATIONS
    # -----------------------------------------------------------------

    def create_session(
        self,
        *,
        actor_token_id: str,
        device_id: str,
        ttl_seconds: float = DEFAULT_SESSION_TTL_SECONDS,
        screen_width: int | None = None,
        screen_height: int | None = None,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(
                status_code=423,
                detail="Emergency Stop is active. Reset Emergency Stop locally before creating a screen-sharing session.",
            )

        clean_device_id = (device_id or "").strip()
        if not clean_device_id:
            raise HTTPException(status_code=400, detail="Target paired device_id is required.")

        dev = self._lookup_active_paired_device(clean_device_id, custom_db_path=custom_db_path)

        # Resolve safe screen bounds from desktop agent or validated client dimensions
        agent_mod = _load_desktop_agent_module()
        detected_bounds = agent_mod.get_screen_bounds()
        eff_w = int(screen_width) if screen_width and 320 <= int(screen_width) <= 15360 else int(detected_bounds["width"])
        eff_h = int(screen_height) if screen_height and 240 <= int(screen_height) <= 8640 else int(detected_bounds["height"])

        bounded_ttl = max(MIN_SESSION_TTL_SECONDS, min(float(ttl_seconds), MAX_SESSION_TTL_SECONDS))
        now_epoch = time.time()
        expires_epoch = now_epoch + bounded_ttl
        created_utc = datetime.fromtimestamp(now_epoch, tz=timezone.utc).isoformat()
        expires_utc = datetime.fromtimestamp(expires_epoch, tz=timezone.utc).isoformat()

        session_id = f"rsess_{secrets.token_urlsafe(12)}"
        session_auth_token = secrets.token_urlsafe(24)

        sess = ActiveRemoteSession(
            session_id=session_id,
            device_id=clean_device_id,
            device_name=str(dev["device_name"]),
            device_platform=str(dev["platform"]),
            created_by_token_id=actor_token_id[:80],
            session_auth_token_hash=_sha256_hex(session_auth_token),
            status="awaiting_mobile",
            mode="view_only",
            created_at_epoch=now_epoch,
            created_at_utc=created_utc,
            expires_at_epoch=expires_epoch,
            expires_at_utc=expires_utc,
            screen_width=eff_w,
            screen_height=eff_h,
        )

        with self._lock:
            # Automatically end any prior active session for the same device to avoid stale duplicate streams
            for prev in self._sessions.values():
                if prev.device_id == clean_device_id and prev.status in {"awaiting_mobile", "active"}:
                    prev.status = "ended"
                    prev.ended_at_utc = created_utc
                    prev.end_reason = "Superseded by a new screen-sharing session."
                    self._clear_ephemeral_signals(prev)
                    self._sync_agent_capability_revoke(prev.session_id, reason="superseded")
                    self._persist_session_metadata(prev, custom_db_path=custom_db_path)

            self._sessions[session_id] = sess
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        record_security_audit_event(
            event_type="remote_session_created",
            actor_id=actor_token_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint="/remote/sessions",
            method="POST",
            status="created_view_only",
            details=f"session_id={session_id} device_id={clean_device_id} ttl={bounded_ttl}s mode=view_only",
            custom_db_path=custom_db_path,
        )

        payload = self._serialize_session(sess, include_ice_config=True)
        # One-time session authorization token returned at creation (never stored in plaintext)
        payload["session_auth_token"] = session_auth_token
        return payload

    def list_sessions_for_primary(self, *, custom_db_path: Path | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            for sess in sorted(self._sessions.values(), key=lambda s: s.created_at_epoch, reverse=True):
                self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
                items.append(self._serialize_session(sess))
            return items

    def get_session_for_primary(
        self,
        session_id: str,
        *,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote screen-sharing session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            return self._serialize_session(sess, include_ice_config=True)

    def submit_pc_offer(
        self,
        *,
        session_id: str,
        actor_token_id: str,
        sdp_type: str,
        sdp: str,
        message_id: str,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. Signaling is blocked.")
        self._check_rate(f"signal_pc:{actor_token_id}", limit=MAX_SIGNAL_REQUESTS_PER_MIN)
        clean_msg_id = (message_id or "").strip()
        if not _SAFE_ID_RE.match(clean_msg_id):
            raise HTTPException(status_code=400, detail="Valid unique message_id is required for signaling.")
        clean_type, clean_sdp = validate_sdp_payload(sdp_type, sdp, expected_type="offer")

        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if sess.status not in {"awaiting_mobile", "active"}:
                raise HTTPException(status_code=409, detail=f"Cannot send SDP offer in state '{sess.status}'.")
            if clean_msg_id in sess.seen_signal_message_ids:
                raise HTTPException(status_code=409, detail="Duplicate or replayed signaling message_id rejected.")

            sess.seen_signal_message_ids.add(clean_msg_id)
            sess.offer_sdp = {
                "type": clean_type,
                "sdp": clean_sdp,
                "message_id": clean_msg_id,
                "timestamp_utc": _now_iso(),
            }
            target_device_id = sess.device_id
            offer_snapshot = dict(sess.offer_sdp)
            sess_status = sess.status

        _emit_remote_companion_event(
            device_id=target_device_id,
            event_type="remote.offer",
            payload={"session_id": session_id, "offer_sdp": offer_snapshot},
            custom_db_path=custom_db_path,
        )
        return {
            "ok": True,
            "session_id": session_id,
            "message_id": clean_msg_id,
            "status": sess_status,
        }

    def submit_pc_ice_candidate(
        self,
        *,
        session_id: str,
        actor_token_id: str,
        candidate: str,
        sdp_mid: str | None,
        sdp_mline_index: int | None,
        message_id: str,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. ICE signaling is blocked.")
        self._check_rate(f"signal_pc:{actor_token_id}", limit=MAX_SIGNAL_REQUESTS_PER_MIN)
        clean_msg_id = (message_id or "").strip()
        if not _SAFE_ID_RE.match(clean_msg_id):
            raise HTTPException(status_code=400, detail="Valid unique message_id is required for ICE signaling.")
        validated_ice = validate_ice_candidate_payload(candidate, sdp_mid, sdp_mline_index)

        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if sess.status not in {"awaiting_mobile", "active"}:
                raise HTTPException(status_code=409, detail=f"Cannot send ICE candidate in state '{sess.status}'.")
            if clean_msg_id in sess.seen_signal_message_ids:
                raise HTTPException(status_code=409, detail="Duplicate or replayed ICE message_id rejected.")
            if len(sess.pc_ice_candidates) >= MAX_ICE_QUEUE_PER_SIDE:
                raise HTTPException(status_code=429, detail="Maximum ICE candidate queue size reached for session.")

            sess.seen_signal_message_ids.add(clean_msg_id)
            validated_ice["message_id"] = clean_msg_id
            validated_ice["seq"] = len(sess.pc_ice_candidates) + 1
            sess.pc_ice_candidates.append(validated_ice)
            target_device_id = sess.device_id
            ice_snapshot = dict(validated_ice)

        _emit_remote_companion_event(
            device_id=target_device_id,
            event_type="remote.ice",
            payload={"session_id": session_id, "candidate": ice_snapshot},
            custom_db_path=custom_db_path,
        )
        return {
            "ok": True,
            "session_id": session_id,
            "seq": ice_snapshot["seq"],
        }

    def poll_signals_for_primary(
        self,
        *,
        session_id: str,
        since_ice_seq: int = 0,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            new_ice = [c for c in sess.mobile_ice_candidates if int(c.get("seq", 0)) > int(since_ice_seq)]
            return {
                "session": self._serialize_session(sess),
                "answer_sdp": sess.answer_sdp,
                "mobile_ice_candidates": new_ice,
            }

    def create_consent_challenge(
        self,
        *,
        session_id: str,
        actor_token_id: str,
        allow_mouse: bool = True,
        allow_keyboard: bool = True,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Issue a short-lived one-time server-validated consent challenge (60s expiry) for enabling remote control."""
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. Cannot issue remote control challenge.")
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if sess.status not in {"awaiting_mobile", "active"}:
                raise HTTPException(status_code=409, detail=f"Cannot issue consent challenge in state '{sess.status}'.")

            # Verify target paired device is still active
            self._lookup_active_paired_device(sess.device_id, custom_db_path=custom_db_path)

            now_epoch = time.time()
            cid = f"rch_{secrets.token_urlsafe(16)}"
            exp_epoch = now_epoch + CONSENT_CHALLENGE_TTL_SECONDS
            challenge = ConsentChallenge(
                challenge_id=cid,
                session_id=session_id,
                device_id=sess.device_id,
                actor_token_id=actor_token_id[:80],
                created_at_epoch=now_epoch,
                expires_at_epoch=exp_epoch,
                allow_mouse=bool(allow_mouse),
                allow_keyboard=bool(allow_keyboard),
                redeemed=False,
            )
            self._consent_challenges[cid] = challenge

        record_security_audit_event(
            event_type="remote_control_challenge_issued",
            actor_id=actor_token_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint=f"/remote/sessions/{session_id}/remote-control/challenge",
            method="POST",
            status="issued",
            details=f"session_id={session_id} device_id={sess.device_id} challenge_id={cid}",
            custom_db_path=custom_db_path,
        )
        return {
            "challenge_id": cid,
            "session_id": session_id,
            "device_id": sess.device_id,
            "expires_at_epoch": exp_epoch,
            "expires_in_seconds": int(CONSENT_CHALLENGE_TTL_SECONDS),
            "os_focus_notice": (
                "OS keyboard text injection types into whichever element currently has focus on the PC. "
                "Password fields are never specially shielded unless enforced by OS privilege isolation. "
                "Remote input is disabled by default, and local Emergency Stop revokes control immediately."
            ),
        }

    def enable_remote_control(
        self,
        *,
        session_id: str,
        actor_token_id: str,
        warning_acknowledged: bool,
        explicit_confirm: bool,
        challenge_id: str | None = None,
        allow_mouse: bool = True,
        allow_keyboard: bool = True,
        capability_ttl_seconds: float = DEFAULT_CAPABILITY_TTL_SECONDS,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Explicit two-step local PC owner consent to enable remote mouse/keyboard for one session."""
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. Remote control cannot be enabled.")
        if not warning_acknowledged or not explicit_confirm:
            record_security_audit_event(
                event_type="remote_control_consent_rejected",
                actor_id=actor_token_id,
                scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
                endpoint=f"/remote/sessions/{session_id}/remote-control/enable",
                method="POST",
                status="denied_400",
                details="Missing warning_acknowledged or explicit_confirm local consent flags.",
                custom_db_path=custom_db_path,
            )
            raise HTTPException(
                status_code=400,
                detail="Both warning_acknowledged=true and explicit_confirm=true are required to enable remote control.",
            )
        if not (allow_mouse or allow_keyboard):
            raise HTTPException(
                status_code=400,
                detail="Select at least one input capability (allow_mouse or allow_keyboard).",
            )

        if challenge_id is not None:
            with self._lock:
                chal = self._consent_challenges.get(challenge_id)
                if chal is None:
                    raise HTTPException(status_code=400, detail="Invalid or unknown consent challenge ID.")
                if chal.session_id != session_id or chal.actor_token_id != actor_token_id[:80]:
                    raise HTTPException(status_code=400, detail="Consent challenge does not match session or actor.")
                if time.time() > chal.expires_at_epoch:
                    raise HTTPException(status_code=400, detail="Consent challenge has expired (60s lifetime).")
                if chal.redeemed:
                    record_security_audit_event(
                        event_type="remote_control_challenge_replayed",
                        actor_id=actor_token_id,
                        scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
                        endpoint=f"/remote/sessions/{session_id}/remote-control/enable",
                        method="POST",
                        status="denied_409",
                        details=f"Replay rejected for challenge_id={challenge_id}",
                        custom_db_path=custom_db_path,
                    )
                    raise HTTPException(status_code=409, detail="Consent challenge has already been used (replay rejected).")
                chal.redeemed = True

        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if sess.status not in {"awaiting_mobile", "active"}:
                raise HTTPException(status_code=409, detail=f"Cannot enable remote control in state '{sess.status}'.")

            # Verify target paired device is still active (not revoked)
            self._lookup_active_paired_device(sess.device_id, custom_db_path=custom_db_path)

            now_epoch = time.time()
            bounded_cap_ttl = max(
                MIN_CAPABILITY_TTL_SECONDS,
                min(float(capability_ttl_seconds), MAX_CAPABILITY_TTL_SECONDS),
            )
            cap_exp_epoch = min(sess.expires_at_epoch, now_epoch + bounded_cap_ttl)
            cap_exp_utc = datetime.fromtimestamp(cap_exp_epoch, tz=timezone.utc).isoformat()
            cap = RemoteInputCapability(
                capability_id=f"rcap_{secrets.token_urlsafe(12)}",
                capability_secret=secrets.token_urlsafe(32),
                session_id=session_id,
                device_id=sess.device_id,
                allow_mouse=bool(allow_mouse),
                allow_keyboard=bool(allow_keyboard),
                granted_by_token_id=actor_token_id[:80],
                granted_at_utc=_now_iso(),
                expires_at_epoch=cap_exp_epoch,
                expires_at_utc=cap_exp_utc,
            )
            sess.capability = cap
            sess.mode = "remote_control"
            sess.remote_control_requested = False
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

            # Register session-scoped capability with loopback desktop agent if configured
            agent_synced = self._sync_agent_capability_grant(cap, sess.screen_width, sess.screen_height)

        record_security_audit_event(
            event_type="remote_control_enabled",
            actor_id=actor_token_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint=f"/remote/sessions/{session_id}/remote-control/enable",
            method="POST",
            status="enabled",
            details=(
                f"session_id={session_id} device_id={sess.device_id} "
                f"mouse={allow_mouse} keyboard={allow_keyboard} agent_synced={agent_synced}"
            ),
            custom_db_path=custom_db_path,
        )
        out = self._serialize_session(sess)
        out["agent_capability_synced"] = agent_synced
        _emit_remote_companion_event(
            device_id=sess.device_id,
            event_type="remote.control_status",
            payload={
                "session_id": session_id,
                "mode": "remote_control",
                "remote_control_enabled": True,
                "allow_mouse": bool(allow_mouse),
                "allow_keyboard": bool(allow_keyboard),
                "capability_id": cap.capability_id,
            },
            send_fcm_fallback=True,
            fcm_title="NEXORA Remote Control Approved",
            fcm_body="Your PC granted temporary remote mouse/keyboard control.",
            custom_db_path=custom_db_path,
        )
        return out

    def revoke_remote_control(
        self,
        *,
        session_id: str,
        actor_token_id: str,
        reason: str = "Revoked locally by PC owner.",
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            if sess.capability is not None:
                sess.capability.revoked = True
                sess.capability = None
            sess.mode = "view_only"
            sess.remote_control_requested = False
            sess.remote_control_request_note = None
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        self._sync_agent_capability_revoke(session_id, reason=reason)
        record_security_audit_event(
            event_type="remote_control_revoked",
            actor_id=actor_token_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint=f"/remote/sessions/{session_id}/remote-control/revoke",
            method="POST",
            status="revoked_to_view_only",
            details=f"session_id={session_id} reason={reason[:160]}",
            custom_db_path=custom_db_path,
        )
        _emit_remote_companion_event(
            device_id=sess.device_id,
            event_type="remote.control_status",
            payload={
                "session_id": session_id,
                "mode": "view_only",
                "remote_control_enabled": False,
                "reason": reason[:160],
            },
            custom_db_path=custom_db_path,
        )
        return self._serialize_session(sess)

    def stop_session(
        self,
        *,
        session_id: str,
        actor_id: str,
        reason: str = "Stopped by PC owner.",
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise HTTPException(status_code=404, detail="Remote session not found.")
            if sess.status in {"awaiting_mobile", "active"}:
                sess.status = "ended"
                sess.ended_at_utc = _now_iso()
                sess.end_reason = reason[:200]
            self._clear_ephemeral_signals(sess)
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        self._sync_agent_capability_revoke(session_id, reason=reason)
        record_security_audit_event(
            event_type="remote_session_stopped",
            actor_id=actor_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint=f"/remote/sessions/{session_id}/stop",
            method="POST",
            status="ended",
            details=f"session_id={session_id} reason={reason[:160]}",
            custom_db_path=custom_db_path,
        )
        return self._serialize_session(sess)

    # -----------------------------------------------------------------
    # PAIRED MOBILE COMPANION OPERATIONS
    # -----------------------------------------------------------------

    def _require_owned_session_locked(
        self,
        session_id: str,
        principal: PairedDevicePrincipal,
        *,
        endpoint: str,
        custom_db_path: Path | None = None,
    ) -> ActiveRemoteSession:
        sess = self._sessions.get(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Remote screen-sharing session not found.")
        self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
        if sess.device_id != principal.device_id:
            record_security_audit_event(
                event_type="remote_cross_device_access_denied",
                actor_id=principal.device_id,
                scope_required="device_isolation",
                endpoint=endpoint,
                method="POST",
                status="denied_403",
                details=f"Attempted access to session_id={session_id} owned by {sess.device_id}",
                custom_db_path=custom_db_path,
            )
            raise HTTPException(status_code=403, detail="This screen-sharing session belongs to a different paired device.")
        return sess

    def list_sessions_for_mobile(
        self,
        principal: PairedDevicePrincipal,
        *,
        custom_db_path: Path | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for sess in sorted(self._sessions.values(), key=lambda s: s.created_at_epoch, reverse=True):
                self._sync_session_expiry_locked(sess, custom_db_path=custom_db_path)
                if sess.device_id != principal.device_id:
                    continue
                out.append(self._serialize_session(sess))
            return out

    def mobile_join_session(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        session_auth_token: str | None = None,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. Remote sessions are locked.")
        if not principal.has_scope(PermissionScope.READ_ONLY):
            raise HTTPException(status_code=403, detail="Paired device lacks read_only scope.")

        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/join",
                custom_db_path=custom_db_path,
            )
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote screen-sharing session has expired.")
            if sess.status != "awaiting_mobile":
                if sess.mobile_joined and sess.status == "active":
                    raise HTTPException(
                        status_code=409,
                        detail="One-time session join authorization has already been consumed.",
                    )
                raise HTTPException(status_code=409, detail=f"Session cannot be joined in state '{sess.status}'.")

            if session_auth_token is not None and session_auth_token.strip():
                candidate_hash = _sha256_hex(session_auth_token.strip())
                if not hmac.compare_digest(candidate_hash.encode("utf-8"), sess.session_auth_token_hash.encode("utf-8")):
                    record_security_audit_event(
                        event_type="remote_session_join_denied",
                        actor_id=principal.device_id,
                        scope_required=PermissionScope.READ_ONLY,
                        endpoint=f"/remote/companion/sessions/{session_id}/join",
                        method="POST",
                        status="denied_401",
                        details=f"Invalid session_auth_token for session_id={session_id}",
                        custom_db_path=custom_db_path,
                    )
                    raise HTTPException(status_code=401, detail="Invalid one-time session authorization token.")

            # Mark one-time join consumed
            sess.mobile_joined = True
            sess.mobile_joined_at_utc = _now_iso()
            sess.status = "active"
            sess.session_auth_token_hash = ""  # Single-use token burned
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        record_security_audit_event(
            event_type="remote_session_joined",
            actor_id=principal.device_id,
            scope_required=PermissionScope.READ_ONLY,
            endpoint=f"/remote/companion/sessions/{session_id}/join",
            method="POST",
            status="active_view_only",
            details=f"session_id={session_id} device={principal.device_name}",
            custom_db_path=custom_db_path,
        )
        return self._serialize_session(sess, include_ice_config=True)

    def poll_signals_for_mobile(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        since_ice_seq: int = 0,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/signals",
                custom_db_path=custom_db_path,
            )
            new_ice = [c for c in sess.pc_ice_candidates if int(c.get("seq", 0)) > int(since_ice_seq)]
            return {
                "session": self._serialize_session(sess, include_ice_config=True),
                "offer_sdp": sess.offer_sdp,
                "pc_ice_candidates": new_ice,
            }

    def submit_mobile_answer(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        sdp_type: str,
        sdp: str,
        message_id: str,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. Signaling is blocked.")
        self._check_rate(f"signal_mob:{principal.device_id}", limit=MAX_SIGNAL_REQUESTS_PER_MIN)
        clean_msg_id = (message_id or "").strip()
        if not _SAFE_ID_RE.match(clean_msg_id):
            raise HTTPException(status_code=400, detail="Valid unique message_id is required for SDP answer.")
        clean_type, clean_sdp = validate_sdp_payload(sdp_type, sdp, expected_type="answer")

        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/answer",
                custom_db_path=custom_db_path,
            )
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if not sess.mobile_joined or sess.status != "active":
                raise HTTPException(status_code=409, detail="Mobile device must join the active session before answering.")
            if clean_msg_id in sess.seen_signal_message_ids:
                raise HTTPException(status_code=409, detail="Duplicate or replayed signaling message_id rejected.")

            sess.seen_signal_message_ids.add(clean_msg_id)
            sess.answer_sdp = {
                "type": clean_type,
                "sdp": clean_sdp,
                "message_id": clean_msg_id,
                "timestamp_utc": _now_iso(),
            }
            return {
                "ok": True,
                "session_id": session_id,
                "message_id": clean_msg_id,
                "status": sess.status,
            }

    def submit_mobile_ice_candidate(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        candidate: str,
        sdp_mid: str | None,
        sdp_mline_index: int | None,
        message_id: str,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active. ICE signaling is blocked.")
        self._check_rate(f"signal_mob:{principal.device_id}", limit=MAX_SIGNAL_REQUESTS_PER_MIN)
        clean_msg_id = (message_id or "").strip()
        if not _SAFE_ID_RE.match(clean_msg_id):
            raise HTTPException(status_code=400, detail="Valid unique message_id is required for ICE signaling.")
        validated_ice = validate_ice_candidate_payload(candidate, sdp_mid, sdp_mline_index)

        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/ice",
                custom_db_path=custom_db_path,
            )
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if not sess.mobile_joined or sess.status != "active":
                raise HTTPException(status_code=409, detail="Mobile device must join the active session before sending ICE.")
            if clean_msg_id in sess.seen_signal_message_ids:
                raise HTTPException(status_code=409, detail="Duplicate or replayed ICE message_id rejected.")
            if len(sess.mobile_ice_candidates) >= MAX_ICE_QUEUE_PER_SIDE:
                raise HTTPException(status_code=429, detail="Maximum ICE candidate queue size reached.")

            sess.seen_signal_message_ids.add(clean_msg_id)
            validated_ice["message_id"] = clean_msg_id
            validated_ice["seq"] = len(sess.mobile_ice_candidates) + 1
            sess.mobile_ice_candidates.append(validated_ice)
            return {
                "ok": True,
                "session_id": session_id,
                "seq": validated_ice["seq"],
            }

    def mobile_request_remote_control(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        note: str | None = None,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Mobile requests remote control. NEVER grants permission itself — requires explicit local PC consent."""
        if self.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Emergency Stop is active.")
        if not principal.has_scope(PermissionScope.APP_OPERATIONS):
            raise HTTPException(
                status_code=403,
                detail="Paired device requires 'app_operations' scope to request remote control.",
            )

        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/request-control",
                custom_db_path=custom_db_path,
            )
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if not sess.mobile_joined or sess.status != "active":
                raise HTTPException(status_code=409, detail="Session must be active before requesting remote control.")

            sess.remote_control_requested = True
            sess.remote_control_requested_at_utc = _now_iso()
            sess.remote_control_request_note = (note or "Requested mouse & keyboard control from mobile companion.").strip()[:180]

        record_security_audit_event(
            event_type="remote_control_requested",
            actor_id=principal.device_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/remote/companion/sessions/{session_id}/request-control",
            method="POST",
            status="awaiting_pc_owner_consent",
            details=f"session_id={session_id}",
            custom_db_path=custom_db_path,
        )
        return self._serialize_session(sess)

    def submit_mobile_remote_input(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        event_id: str,
        capability_id: str | None,
        input_event: dict[str, Any],
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Validate and dispatch a narrowly scoped mouse/keyboard event for an explicitly consented session."""
        if self.is_emergency_stopped:
            raise HTTPException(
                status_code=423,
                detail="Emergency Stop is active. All remote mouse and keyboard input is locked.",
            )
        if not principal.has_scope(PermissionScope.APP_OPERATIONS):
            raise HTTPException(
                status_code=403,
                detail="Paired device lacks required 'app_operations' scope for remote input.",
            )

        self._check_rate(f"remote_input:{principal.device_id}", limit=MAX_INPUT_EVENTS_PER_MIN)
        clean_event_id = (event_id or "").strip()
        if not _SAFE_ID_RE.match(clean_event_id):
            raise HTTPException(status_code=400, detail="A unique event_id (4-120 safe chars) is required.")

        if not isinstance(input_event, dict):
            raise HTTPException(status_code=400, detail="input_event must be a JSON object.")

        agent_mod = _load_desktop_agent_module()
        kind = str(input_event.get("kind") or "").strip().lower()
        if kind not in {"mouse", "keyboard"}:
            raise HTTPException(status_code=400, detail="input_event.kind must be 'mouse' or 'keyboard'.")

        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/input",
                custom_db_path=custom_db_path,
            )
            if sess.status == "expired":
                raise HTTPException(status_code=410, detail="Remote session has expired.")
            if not sess.mobile_joined or sess.status != "active":
                raise HTTPException(status_code=409, detail=f"Remote session is not active (status={sess.status}).")

            cap = sess.capability
            if cap is None or cap.revoked:
                record_security_audit_event(
                    event_type="remote_input_denied_no_consent",
                    actor_id=principal.device_id,
                    scope_required=PermissionScope.APP_OPERATIONS,
                    endpoint=f"/remote/companion/sessions/{session_id}/input",
                    method="POST",
                    status="denied_403",
                    details=f"session_id={session_id} mode=view_only",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(
                    status_code=403,
                    detail="Remote control is disabled (session is view-only or consent was revoked).",
                )

            if time.time() > cap.expires_at_epoch:
                cap.revoked = True
                sess.capability = None
                sess.mode = "view_only"
                self._sync_agent_capability_revoke(session_id, reason="capability_expired")
                self._persist_session_metadata(sess, custom_db_path=custom_db_path)
                raise HTTPException(
                    status_code=403,
                    detail="Remote control session capability has expired. PC owner must re-enable consent.",
                )

            if cap.device_id != principal.device_id or cap.session_id != session_id:
                raise HTTPException(status_code=403, detail="Capability binding mismatch.")

            if capability_id and not hmac.compare_digest(capability_id.strip(), cap.capability_id):
                raise HTTPException(status_code=403, detail="Invalid remote control capability_id.")

            if kind == "mouse" and not cap.allow_mouse:
                raise HTTPException(status_code=403, detail="Remote mouse input is disabled for this session.")
            if kind == "keyboard" and not cap.allow_keyboard:
                raise HTTPException(status_code=403, detail="Remote keyboard input is disabled for this session.")

            if clean_event_id in sess.seen_input_event_ids:
                raise HTTPException(status_code=409, detail="Duplicate or replayed remote input event_id rejected.")

            try:
                if kind == "mouse":
                    validated_event = agent_mod.validate_remote_mouse_event(
                        input_event,
                        screen_width=sess.screen_width,
                        screen_height=sess.screen_height,
                    )
                else:
                    validated_event = agent_mod.validate_remote_keyboard_event(input_event)
            except ValueError as exc:
                record_security_audit_event(
                    event_type="remote_input_validation_rejected",
                    actor_id=principal.device_id,
                    scope_required=PermissionScope.APP_OPERATIONS,
                    endpoint=f"/remote/companion/sessions/{session_id}/input",
                    method="POST",
                    status="rejected_400",
                    details=f"session_id={session_id} kind={kind}: {exc}",
                    custom_db_path=custom_db_path,
                )
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            sess.seen_input_event_ids.add(clean_event_id)
            cap_snapshot = cap
            custom_exec = self.custom_input_executor_fn

        # Dispatch through loopback desktop agent bridge if configured (and no unit test hook overrides it)
        if custom_exec is None and windows_agent_manager.is_token_configured():
            try:
                bridge_resp = windows_agent_manager._request_bridge(
                    "POST",
                    "/remote-input/execute",
                    {
                        "session_id": session_id,
                        "device_id": principal.device_id,
                        "capability_id": cap_snapshot.capability_id,
                        "capability_secret": cap_snapshot.capability_secret,
                        "event_id": clean_event_id,
                        "input_event": validated_event,
                    },
                )
                exec_result = bridge_resp.get("data") if isinstance(bridge_resp.get("data"), dict) else bridge_resp
            except RuntimeError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(
                    status_code=503,
                    detail=f"Local desktop agent bridge unreachable for remote input: {type(exc).__name__}",
                ) from exc
        else:
            exec_result = agent_mod.execute_os_remote_input(
                validated_event,
                input_executor_fn=custom_exec,
            )

        with self._lock:
            sess_after = self._sessions.get(session_id)
            if sess_after is not None:
                sess_after.input_events_processed += 1

        return {
            "ok": True,
            "session_id": session_id,
            "event_id": clean_event_id,
            "kind": kind,
            "validated_event": {
                k: v for k, v in validated_event.items() if k != "text"
            },
            "execution": exec_result,
        }

    def mobile_disconnect_session(
        self,
        *,
        session_id: str,
        principal: PairedDevicePrincipal,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._require_owned_session_locked(
                session_id,
                principal,
                endpoint=f"/remote/companion/sessions/{session_id}/disconnect",
                custom_db_path=custom_db_path,
            )
            sess.status = "ended"
            sess.ended_at_utc = _now_iso()
            sess.end_reason = "Disconnected by mobile companion."
            self._clear_ephemeral_signals(sess)
            self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        self._sync_agent_capability_revoke(session_id, reason="mobile_disconnected")
        record_security_audit_event(
            event_type="remote_session_mobile_disconnected",
            actor_id=principal.device_id,
            scope_required=PermissionScope.READ_ONLY,
            endpoint=f"/remote/companion/sessions/{session_id}/disconnect",
            method="POST",
            status="ended",
            details=f"session_id={session_id}",
            custom_db_path=custom_db_path,
        )
        return self._serialize_session(sess)

    # -----------------------------------------------------------------
    # DEVICE REVOCATION & GLOBAL EMERGENCY STOP HOOKS
    # -----------------------------------------------------------------

    def terminate_sessions_for_device(
        self,
        device_id: str,
        *,
        reason: str = "Paired device revoked or disconnected.",
        custom_db_path: Path | None = None,
    ) -> int:
        terminated = 0
        now_utc = _now_iso()
        revoked_ids: list[str] = []
        with self._lock:
            for sess in self._sessions.values():
                if sess.device_id == device_id and sess.status in {"awaiting_mobile", "active"}:
                    sess.status = "ended"
                    sess.ended_at_utc = now_utc
                    sess.end_reason = reason[:200]
                    self._clear_ephemeral_signals(sess)
                    self._persist_session_metadata(sess, custom_db_path=custom_db_path)
                    revoked_ids.append(sess.session_id)
                    terminated += 1

        for sid in revoked_ids:
            self._sync_agent_capability_revoke(sid, reason=reason)
        return terminated

    def engage_emergency_stop(
        self,
        *,
        actor_id: str,
        reason: str = "Emergency stop triggered.",
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        now_utc = _now_iso()
        terminated = 0
        with self._lock:
            self._emergency_stopped = True
            self._emergency_reason = reason[:200]
            for sess in self._sessions.values():
                if sess.status in {"awaiting_mobile", "active"}:
                    sess.status = "emergency_stopped"
                    sess.ended_at_utc = now_utc
                    sess.end_reason = f"Emergency Stop: {reason[:160]}"
                    terminated += 1
                self._clear_ephemeral_signals(sess)
                self._persist_session_metadata(sess, custom_db_path=custom_db_path)

        # Also revoke all capabilities on desktop agent & trigger global desktop agent emergency stop
        self._sync_agent_capability_revoke(None, reason=f"emergency_stop: {reason}")
        if not windows_agent_manager.is_emergency_stopped:
            windows_agent_manager.emergency_stop(reason=reason)

        record_security_audit_event(
            event_type="remote_control_emergency_stop",
            actor_id=actor_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint="/remote/emergency-stop",
            method="POST",
            status="engaged",
            details=f"terminated_sessions={terminated} reason={reason[:160]}",
            custom_db_path=custom_db_path,
        )
        return {
            "emergency_stopped": True,
            "terminated_sessions": terminated,
            "reason": reason,
            "timestamp_utc": now_utc,
        }

    def reset_emergency_stop(
        self,
        *,
        actor_token_id: str,
        custom_db_path: Path | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._emergency_stopped = False
            self._emergency_reason = None
        # Clear global agent emergency lock when PC owner explicitly resets,
        # while preserving manual disconnection & revoked approvals until agent reconnects.
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
        record_security_audit_event(
            event_type="remote_control_emergency_stop_reset",
            actor_id=actor_token_id,
            scope_required=PermissionScope.SENSITIVE_DEVICE_OPS,
            endpoint="/remote/emergency-stop/reset",
            method="POST",
            status="reset_by_pc_owner",
            details="Local PC owner explicitly reset remote control Emergency Stop lock.",
            custom_db_path=custom_db_path,
        )
        return {
            "emergency_stopped": False,
            "agent_emergency_stopped": windows_agent_manager.is_emergency_stopped,
            "timestamp_utc": _now_iso(),
        }


def _emit_remote_companion_event(
    *,
    device_id: str,
    event_type: str,
    payload: dict[str, Any],
    send_fcm_fallback: bool = False,
    fcm_title: str | None = None,
    fcm_body: str | None = None,
    custom_db_path: Path | None = None,
) -> None:
    try:
        try:
            from .cloud_connectivity import companion_push_hub
        except ImportError:
            from backend.app.cloud_connectivity import companion_push_hub
        companion_push_hub.emit_to_device(
            device_id=device_id,
            event_type=event_type,
            payload=payload,
            send_fcm_fallback=send_fcm_fallback,
            fcm_title=fcm_title,
            fcm_body=fcm_body,
            custom_db_path=custom_db_path,
        )
    except Exception:
        pass


remote_session_manager = RemoteControlSessionManager()

# Ensure revoking or disconnecting any paired device immediately terminates its remote sessions
register_device_revocation_hook(
    lambda dev_id, reason: remote_session_manager.terminate_sessions_for_device(dev_id, reason=reason)
)
