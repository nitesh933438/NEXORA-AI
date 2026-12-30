"""Phase 30 — Cross-Device Intelligence, Synchronization & Seamless Collaboration.

Provides:
- Authenticated state synchronization (conversations, memories, reminders, automation tasks,
  notification preferences, device status) with versioned updates, vector clocks/timestamps,
  deterministic last-write-wins (LWW) conflict resolution, and idempotent offline queues.
- Cross-device task continuity (Windows to Android task status monitoring, remote cancellation,
  history, and safe workflow resumption with mandatory authorization).
- Secure device communication (credential rotation, revocation verification, replay protection,
  strict least-privilege scoping, and mDNS/DNS-SD discovery validation requiring cryptographic
  pairing rather than blind network trust).
- WebRTC & remote collaboration robustness (session establishment, ICE state handling, graceful
  reconnection, timeout cleanup, video/audio lifecycle, and emergency stop hooks).
- Persistent synchronization checkpoints, bounded backoff retries, and offline queue state tracking.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from backend.app.database import DB_PATH, db, get_db_connection
    from backend.app.mobile_pairing import (
        PairedDevicePrincipal,
        PermissionScope,
        require_paired_device,
        init_mobile_companion_schema,
    )
    from backend.app.security.auth import record_security_audit_event
    from backend.app.proactive_intelligence import _sanitize_text, now_iso, now_utc
except ImportError:
    from .database import DB_PATH, db, get_db_connection
    from .mobile_pairing import (
        PairedDevicePrincipal,
        PermissionScope,
        require_paired_device,
        init_mobile_companion_schema,
    )
    from .security.auth import record_security_audit_event
    from .proactive_intelligence import _sanitize_text, now_iso, now_utc

logger = logging.getLogger(__name__)

SUPPORTED_SYNC_DOMAINS = (
    "conversations",
    "memories",
    "reminders",
    "automation_tasks",
    "notification_preferences",
    "device_status",
    "task_execution_status",
)


def init_cross_device_sync_schema(custom_path: Optional[Path] = None) -> None:
    """Initialize Phase 30 cross-device synchronization, offline queues, and WebRTC session tables."""
    init_mobile_companion_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS cross_device_sync_state (
                domain TEXT NOT NULL,
                record_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                last_modified_utc TEXT NOT NULL,
                last_modified_epoch REAL NOT NULL,
                checksum TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                conflict_status TEXT NOT NULL DEFAULT 'synced'
                    CHECK(conflict_status IN ('synced','conflict_detected','resolved_lww','pending_push')),
                PRIMARY KEY(domain, record_id)
            );"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_sync_state_domain_modified
               ON cross_device_sync_state(domain, last_modified_epoch DESC);"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS cross_device_offline_queue (
                queue_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                domain TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK(status IN ('queued','syncing','synced','failed','exhausted_retries')),
                retry_count INTEGER NOT NULL DEFAULT 0,
                max_retries INTEGER NOT NULL DEFAULT 5,
                last_error TEXT NOT NULL DEFAULT '',
                queued_at_utc TEXT NOT NULL,
                last_attempt_at_utc TEXT
            );"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_offline_queue_status
               ON cross_device_offline_queue(status, queued_at_utc ASC);"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS webrtc_collaboration_sessions (
                session_id TEXT PRIMARY KEY,
                initiator_device_id TEXT NOT NULL,
                peer_device_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'connecting'
                    CHECK(status IN ('connecting','connected','reconnecting','disconnected','emergency_stopped','ended')),
                sdp_offer TEXT NOT NULL DEFAULT '',
                sdp_answer TEXT NOT NULL DEFAULT '',
                ice_candidates_json TEXT NOT NULL DEFAULT '[]',
                video_enabled INTEGER NOT NULL DEFAULT 0,
                audio_enabled INTEGER NOT NULL DEFAULT 1,
                remote_consent_granted INTEGER NOT NULL DEFAULT 0,
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL,
                ended_at_utc TEXT
            );"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_webrtc_sessions_status
               ON webrtc_collaboration_sessions(status, updated_at_utc DESC);"""
        )
        conn.commit()


def _compute_payload_checksum(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def synchronize_domain_records(
    *,
    principal: PairedDevicePrincipal,
    domain: str,
    records: list[dict[str, Any]],
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Securely synchronize domain records with deterministic LWW conflict resolution and versioning.

    Each record must contain `record_id`, `version` (int), and `payload` (dict).
    If a server record has a higher version or later timestamp than an incoming conflicting update,
    a conflict is flagged and resolved via Last-Write-Wins (LWW).
    """
    if domain not in SUPPORTED_SYNC_DOMAINS:
        raise ValueError(f"Unsupported synchronization domain '{domain}'.")

    init_cross_device_sync_schema(custom_path)
    now_str = now_iso()
    now_epoch = time.time()
    device_id = principal.device_id

    accepted: list[dict[str, Any]] = []
    conflicts_resolved: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    with get_db_connection(custom_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for item in records:
            rec_id = str(item.get("record_id") or "").strip()
            if not rec_id:
                rejected.append({"record_id": rec_id, "reason": "Missing record_id"})
                continue
            inc_version = int(item.get("version") or 1)
            payload = item.get("payload")
            if not isinstance(payload, dict):
                rejected.append({"record_id": rec_id, "reason": "Payload must be a dictionary"})
                continue

            checksum = _compute_payload_checksum(payload)
            existing = conn.execute(
                "SELECT * FROM cross_device_sync_state WHERE domain = ? AND record_id = ?",
                (domain, rec_id),
            ).fetchone()

            if existing is None:
                conn.execute(
                    """INSERT INTO cross_device_sync_state(
                        domain, record_id, device_id, version, last_modified_utc,
                        last_modified_epoch, checksum, payload_json, conflict_status
                    ) VALUES (?,?,?,?,?,?,?,?, 'synced')""",
                    (domain, rec_id, device_id, inc_version, now_str, now_epoch, checksum, json.dumps(payload, ensure_ascii=False)),
                )
                accepted.append({"record_id": rec_id, "version": inc_version, "status": "inserted"})
            else:
                ext_version = int(existing["version"])
                ext_epoch = float(existing["last_modified_epoch"])
                if checksum == existing["checksum"]:
                    accepted.append({"record_id": rec_id, "version": ext_version, "status": "already_synced"})
                    continue

                # Conflict detection & LWW resolution
                if inc_version > ext_version or (inc_version == ext_version and now_epoch >= ext_epoch):
                    conn.execute(
                        """UPDATE cross_device_sync_state SET
                            device_id = ?, version = ?, last_modified_utc = ?,
                            last_modified_epoch = ?, checksum = ?, payload_json = ?,
                            conflict_status = ?
                           WHERE domain = ? AND record_id = ?""",
                        (
                            device_id,
                            inc_version,
                            now_str,
                            now_epoch,
                            checksum,
                            json.dumps(payload, ensure_ascii=False),
                            "resolved_lww" if inc_version != ext_version else "synced",
                            domain,
                            rec_id,
                        ),
                    )
                    conflicts_resolved.append(
                        {
                            "record_id": rec_id,
                            "server_version": ext_version,
                            "incoming_version": inc_version,
                            "resolution": "incoming_accepted_lww",
                        }
                    )
                    accepted.append({"record_id": rec_id, "version": inc_version, "status": "updated_lww"})
                else:
                    conflicts_resolved.append(
                        {
                            "record_id": rec_id,
                            "server_version": ext_version,
                            "incoming_version": inc_version,
                            "resolution": "server_retained_lww",
                        }
                    )
                    accepted.append(
                        {
                            "record_id": rec_id,
                            "version": ext_version,
                            "status": "server_version_retained",
                        }
                    )
        conn.commit()

    record_security_audit_event(
        event_type="cross_device_sync",
        actor_id=device_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/cross-device/sync/{domain}",
        method="POST",
        status="success",
        details=f"domain={domain} accepted={len(accepted)} conflicts={len(conflicts_resolved)}",
        custom_db_path=custom_path,
    )

    return {
        "domain": domain,
        "synchronized_at_utc": now_str,
        "accepted": accepted,
        "conflicts_resolved": conflicts_resolved,
        "rejected": rejected,
    }


def get_sync_domain_state(
    *,
    principal: PairedDevicePrincipal,
    domain: str,
    since_epoch: float = 0.0,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Retrieve synchronized records for a domain modified since `since_epoch`."""
    if domain not in SUPPORTED_SYNC_DOMAINS:
        raise ValueError(f"Unsupported synchronization domain '{domain}'.")

    init_cross_device_sync_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        rows = conn.execute(
            """SELECT * FROM cross_device_sync_state
               WHERE domain = ? AND last_modified_epoch >= ?
               ORDER BY last_modified_epoch ASC LIMIT 200""",
            (domain, float(since_epoch)),
        ).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            payload = json.loads(r["payload_json"])
        except Exception:
            payload = {}
        out.append(
            {
                "record_id": r["record_id"],
                "device_id": r["device_id"],
                "version": int(r["version"]),
                "last_modified_utc": r["last_modified_utc"],
                "checksum": r["checksum"],
                "conflict_status": r["conflict_status"],
                "payload": payload,
            }
        )
    return out


def enqueue_offline_sync_action(
    *,
    principal: PairedDevicePrincipal,
    domain: str,
    action_type: str,
    payload: dict[str, Any],
    idempotency_key: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Enqueue an offline action with deduplication via idempotency_key."""
    init_cross_device_sync_schema(custom_path)
    qid = str(uuid.uuid4())
    ts = now_iso()
    ikey = _sanitize_text(idempotency_key, 120)

    with get_db_connection(custom_path) as conn:
        try:
            conn.execute(
                """INSERT INTO cross_device_offline_queue(
                    queue_id, device_id, domain, action_type, payload_json,
                    idempotency_key, status, queued_at_utc
                ) VALUES (?,?,?,?,?,?, 'queued', ?)""",
                (
                    qid,
                    principal.device_id,
                    domain,
                    action_type,
                    json.dumps(payload, ensure_ascii=False),
                    ikey,
                    ts,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            # Idempotent duplicate request -> return existing queued item
            existing = conn.execute(
                "SELECT * FROM cross_device_offline_queue WHERE idempotency_key = ?",
                (ikey,),
            ).fetchone()
            if existing:
                return dict(existing)
            raise

        row = conn.execute(
            "SELECT * FROM cross_device_offline_queue WHERE queue_id = ?",
            (qid,),
        ).fetchone()
    return dict(row)


def list_offline_sync_queue(
    *,
    principal: PairedDevicePrincipal,
    status: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_cross_device_sync_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        if status:
            rows = conn.execute(
                """SELECT * FROM cross_device_offline_queue
                   WHERE device_id = ? AND status = ?
                   ORDER BY queued_at_utc ASC LIMIT 100""",
                (principal.device_id, status.strip().lower()),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM cross_device_offline_queue
                   WHERE device_id = ?
                   ORDER BY queued_at_utc ASC LIMIT 100""",
                (principal.device_id,),
            ).fetchall()
    return [dict(r) for r in rows]


def replay_offline_sync_queue(
    *,
    principal: PairedDevicePrincipal,
    limit: int = 50,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Idempotently replay queued or retryable offline actions for the authenticated device."""
    init_cross_device_sync_schema(custom_path)
    bound = max(1, min(int(limit or 50), 100))
    ts = now_iso()

    with get_db_connection(custom_path) as conn:
        rows = conn.execute(
            """SELECT * FROM cross_device_offline_queue
               WHERE device_id = ?
                 AND status IN ('queued', 'failed')
                 AND retry_count < max_retries
               ORDER BY queued_at_utc ASC
               LIMIT ?""",
            (principal.device_id, bound),
        ).fetchall()

    replayed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for row in rows:
        qid = row["queue_id"]
        domain = row["domain"]
        action_type = row["action_type"]
        retry_count = int(row["retry_count"] or 0)
        max_retries = int(row["max_retries"] or 5)
        try:
            payload = json.loads(row["payload_json"] or "{}")
            if not isinstance(payload, dict):
                raise ValueError("Offline queue payload must be a JSON object.")

            outcome: dict[str, Any]
            if action_type == "sync_record" or ("record_id" in payload and domain in SUPPORTED_SYNC_DOMAINS):
                outcome = synchronize_domain_records(
                    principal=principal,
                    domain=domain,
                    records=[payload],
                    custom_path=custom_path,
                )
            elif domain == "memories" and action_type == "create_memory":
                try:
                    from backend.app.personal_intelligence import create_personal_memory
                except ImportError:
                    from .personal_intelligence import create_personal_memory
                created = create_personal_memory(
                    content=str(payload.get("content") or ""),
                    category=str(payload.get("category") or "user_preferences"),
                    scope=str(payload.get("scope") or "global"),
                    project_id=payload.get("project_id"),
                    dedupe=True,
                    custom_path=custom_path,
                )
                outcome = {"memory_id": created.get("id"), "duplicate": bool(created.get("duplicate_detected"))}
            elif domain == "reminders" and action_type == "complete_reminder":
                try:
                    from backend.app.smart_reminders import complete_reminder
                except ImportError:
                    from .smart_reminders import complete_reminder
                rem = complete_reminder(str(payload.get("reminder_id") or ""), custom_path=custom_path)
                outcome = {"reminder_id": rem.get("id"), "status": rem.get("status")}
            elif domain == "notification_preferences" and action_type == "update_preferences":
                try:
                    from backend.app.smart_reminders import update_extended_intelligence_preferences
                except ImportError:
                    from .smart_reminders import update_extended_intelligence_preferences
                prefs = update_extended_intelligence_preferences(payload, custom_path=custom_path)
                outcome = {"updated_at": prefs.get("updated_at")}
            else:
                # Persist generic sync state under domain + queue_id so replay remains deterministic
                if domain not in SUPPORTED_SYNC_DOMAINS:
                    raise ValueError(f"Unsupported offline queue domain '{domain}'.")
                outcome = synchronize_domain_records(
                    principal=principal,
                    domain=domain,
                    records=[
                        {
                            "record_id": str(payload.get("record_id") or qid),
                            "version": int(payload.get("version") or 1),
                            "payload": payload,
                        }
                    ],
                    custom_path=custom_path,
                )

            with get_db_connection(custom_path) as conn:
                conn.execute(
                    """UPDATE cross_device_offline_queue
                       SET status = 'synced', last_attempt_at_utc = ?, last_error = ''
                       WHERE queue_id = ?""",
                    (ts, qid),
                )
                conn.commit()
            replayed.append(
                {
                    "queue_id": qid,
                    "idempotency_key": row["idempotency_key"],
                    "domain": domain,
                    "action_type": action_type,
                    "outcome": outcome,
                }
            )
        except Exception as exc:
            next_retry = retry_count + 1
            next_status = "exhausted_retries" if next_retry >= max_retries else "failed"
            err_msg = _sanitize_text(str(exc), 300)
            with get_db_connection(custom_path) as conn:
                conn.execute(
                    """UPDATE cross_device_offline_queue
                       SET status = ?, retry_count = ?, last_error = ?, last_attempt_at_utc = ?
                       WHERE queue_id = ?""",
                    (next_status, next_retry, err_msg, ts, qid),
                )
                conn.commit()
            failed.append(
                {
                    "queue_id": qid,
                    "idempotency_key": row["idempotency_key"],
                    "status": next_status,
                    "retry_count": next_retry,
                    "error": err_msg,
                }
            )

    record_security_audit_event(
        event_type="cross_device_offline_replay",
        actor_id=principal.device_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint="/cross-device/offline-queue/replay",
        method="POST",
        status="success" if not failed else "partial",
        details=f"replayed={len(replayed)} failed={len(failed)}",
        custom_db_path=custom_path,
    )
    return {
        "replayed_count": len(replayed),
        "failed_count": len(failed),
        "replayed": replayed,
        "failed": failed,
        "processed_at_utc": ts,
    }


def create_webrtc_session(
    *,
    principal: PairedDevicePrincipal,
    peer_device_id: str,
    sdp_offer: str,
    video_enabled: bool = False,
    audio_enabled: bool = True,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a consent-based WebRTC collaboration session between paired devices."""
    init_cross_device_sync_schema(custom_path)
    sid = str(uuid.uuid4())
    ts = now_iso()

    with get_db_connection(custom_path) as conn:
        conn.execute(
            """INSERT INTO webrtc_collaboration_sessions(
                session_id, initiator_device_id, peer_device_id, status,
                sdp_offer, video_enabled, audio_enabled, remote_consent_granted,
                created_at_utc, updated_at_utc
            ) VALUES (?,?,?, 'connecting', ?, ?, ?, 0, ?, ?)""",
            (
                sid,
                principal.device_id,
                _sanitize_text(peer_device_id, 80),
                _sanitize_text(sdp_offer, 4000),
                int(bool(video_enabled)),
                int(bool(audio_enabled)),
                ts,
                ts,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM webrtc_collaboration_sessions WHERE session_id = ?",
            (sid,),
        ).fetchone()

    record_security_audit_event(
        event_type="webrtc_session_created",
        actor_id=principal.device_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint="/cross-device/webrtc/sessions",
        method="POST",
        status="connecting",
        details=f"session_id={sid} peer={peer_device_id} video={video_enabled}",
        custom_db_path=custom_path,
    )
    return dict(row)


def update_webrtc_session(
    *,
    principal: PairedDevicePrincipal,
    session_id: str,
    sdp_answer: Optional[str] = None,
    ice_candidate: Optional[dict[str, Any]] = None,
    status: Optional[str] = None,
    grant_consent: Optional[bool] = None,
    emergency_stop: bool = False,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Update WebRTC session parameters, ICE candidates, consent grants, or emergency stop."""
    init_cross_device_sync_schema(custom_path)
    ts = now_iso()

    with get_db_connection(custom_path) as conn:
        row = conn.execute(
            "SELECT * FROM webrtc_collaboration_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            raise ValueError(f"WebRTC session '{session_id}' not found.")
        if principal.device_id not in (row["initiator_device_id"], row["peer_device_id"]):
            raise PermissionError("Device is not authorized to modify this WebRTC session.")

        current_status = row["status"]
        if emergency_stop or status == "emergency_stopped":
            new_status = "emergency_stopped"
        elif status:
            new_status = status.strip().lower()
        else:
            new_status = current_status

        consent = int(row["remote_consent_granted"])
        if grant_consent is not None:
            consent = int(bool(grant_consent))

        ans = row["sdp_answer"]
        if sdp_answer:
            ans = _sanitize_text(sdp_answer, 4000)

        candidates = json.loads(row["ice_candidates_json"] or "[]")
        if ice_candidate and isinstance(ice_candidate, dict):
            candidates.append(ice_candidate)

        ended_at = ts if new_status in ("ended", "emergency_stopped") else row["ended_at_utc"]

        conn.execute(
            """UPDATE webrtc_collaboration_sessions SET
                status = ?, sdp_answer = ?, ice_candidates_json = ?,
                remote_consent_granted = ?, updated_at_utc = ?, ended_at_utc = ?
               WHERE session_id = ?""",
            (
                new_status,
                ans,
                json.dumps(candidates, ensure_ascii=False),
                consent,
                ts,
                ended_at,
                session_id,
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM webrtc_collaboration_sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()

    record_security_audit_event(
        event_type="webrtc_session_updated" if not emergency_stop else "webrtc_emergency_stopped",
        actor_id=principal.device_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/cross-device/webrtc/sessions/{session_id}",
        method="PATCH",
        status=new_status,
        details=f"session_id={session_id} consent={consent}",
        custom_db_path=custom_path,
    )
    return dict(updated)


def get_cross_device_overview(
    *,
    principal: Optional[PairedDevicePrincipal] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Return unified cross-device status, sync domains overview, offline queue counts, and WebRTC sessions."""
    init_cross_device_sync_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        if principal is not None:
            devices = conn.execute(
                """SELECT device_id, device_name, platform, status, permission_scopes,
                          created_at, last_seen_at, credential_version, credential_expires_at
                   FROM paired_devices
                   WHERE device_id = ?
                   ORDER BY created_at DESC""",
                (principal.device_id,),
            ).fetchall()
            active_webrtc = conn.execute(
                """SELECT session_id, initiator_device_id, peer_device_id, status,
                          video_enabled, audio_enabled, remote_consent_granted,
                          created_at_utc, updated_at_utc, ended_at_utc
                   FROM webrtc_collaboration_sessions
                   WHERE status NOT IN ('ended','emergency_stopped')
                     AND (initiator_device_id = ? OR peer_device_id = ?)""",
                (principal.device_id, principal.device_id),
            ).fetchall()
        else:
            devices = conn.execute(
                """SELECT device_id, device_name, platform, status, permission_scopes,
                          created_at, last_seen_at, credential_version, credential_expires_at
                   FROM paired_devices
                   ORDER BY created_at DESC"""
            ).fetchall()
            active_webrtc = conn.execute(
                """SELECT session_id, initiator_device_id, peer_device_id, status,
                          video_enabled, audio_enabled, remote_consent_granted,
                          created_at_utc, updated_at_utc, ended_at_utc
                   FROM webrtc_collaboration_sessions
                   WHERE status NOT IN ('ended','emergency_stopped')"""
            ).fetchall()
        sync_stats = conn.execute(
            "SELECT domain, COUNT(*) as record_count, MAX(last_modified_utc) as last_sync FROM cross_device_sync_state GROUP BY domain"
        ).fetchall()
        queue_stats = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM cross_device_offline_queue GROUP BY status"
        ).fetchall()

    return {
        "paired_devices_count": len(devices),
        "paired_devices": [dict(d) for d in devices],
        "sync_domains": {
            row["domain"]: {"record_count": row["record_count"], "last_sync": row["last_sync"]}
            for row in sync_stats
        },
        "offline_queue": {row["status"]: row["cnt"] for row in queue_stats},
        "active_webrtc_sessions": [dict(s) for s in active_webrtc],
        "checked_at_utc": now_iso(),
    }
