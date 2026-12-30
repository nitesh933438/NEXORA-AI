"""Phase 3 — Universal Connectivity, Outbound WSS Agent Tunnel, Companion Push Hub & FCM HTTP v1 Dispatch.

Architecture & Security Guarantees:
- Windows Desktop Agent connects OUTBOUND over WSS (wss://) to the cloud control plane
  (/ws/agent/tunnel), eliminating unauthenticated inbound port exposure on the PC.
- Local loopback HTTP bridge (127.0.0.1:8765) remains the preferred fast-path when available;
  authenticated outbound WSS tunnel acts as the seamless remote control-plane fallback.
- Paired mobile companions subscribe to real-time events over authenticated WebSocket
  (/ws/companion/events) using PBKDF2-verified device credentials (never primary session secrets).
- Undelivered companion events queue in SQLite (companion_event_outbox) with delivery ACKs.
- FCM HTTP v1 push notifications are dispatched only when real FCM_PROJECT_ID and Google service
  account credentials (GOOGLE_APPLICATION_CREDENTIALS or FCM_SERVICE_ACCOUNT_JSON) are configured.
  Never fabricates delivery success when unconfigured.
- Device revocation immediately deletes push tokens and disconnects active companion sockets.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.parse
import urllib.request

try:
    from .database import get_db_connection
    from .mobile_pairing import register_device_revocation_hook
    from .security.auth import record_security_audit_event
except ImportError:
    from backend.app.database import get_db_connection
    from backend.app.mobile_pairing import register_device_revocation_hook
    from backend.app.security.auth import record_security_audit_event

logger = logging.getLogger("nexora.cloud_connectivity")

DEFAULT_TUNNEL_RPC_TIMEOUT_SECONDS = 8.0
MAX_OUTBOX_EVENTS_PER_DEVICE = 100


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_cloud_connectivity_schema(custom_path: Optional[Path] = None) -> None:
    """Create additive SQLite tables for cloud tunnel registrations, FCM push tokens, and companion event outbox."""
    with get_db_connection(custom_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cloud_agent_tunnels (
                agent_id TEXT PRIMARY KEY,
                device_name TEXT NOT NULL,
                platform TEXT NOT NULL,
                app_version TEXT NOT NULL DEFAULT '1.0.0',
                capabilities_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'offline',
                connected_at_utc TEXT,
                last_heartbeat_utc TEXT,
                disconnected_at_utc TEXT,
                rtt_ms REAL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS companion_push_tokens (
                device_id TEXT PRIMARY KEY,
                fcm_token TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'android',
                app_version TEXT NOT NULL DEFAULT '1.0.0',
                updated_at_utc TEXT NOT NULL,
                last_push_status TEXT,
                last_push_at_utc TEXT
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS companion_event_outbox (
                event_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at_utc TEXT NOT NULL,
                created_at_epoch REAL NOT NULL,
                delivered_at_utc TEXT,
                acked_at_utc TEXT
            );
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_companion_outbox_device_status
            ON companion_event_outbox(device_id, status, created_at_epoch ASC);
            """
        )
        conn.commit()


@dataclass
class ConnectedTunnelAgent:
    agent_id: str
    device_name: str
    platform: str
    app_version: str
    capabilities: list[str]
    connected_at_utc: str
    last_heartbeat_utc: str
    last_heartbeat_epoch: float
    send_json_fn: Callable[[dict[str, Any]], Any]
    event_loop: Optional[asyncio.AbstractEventLoop] = None
    rtt_ms: Optional[float] = None
    active: bool = True


@dataclass
class PendingTunnelRpc:
    request_id: str
    agent_id: str
    done_event: threading.Event = field(default_factory=threading.Event)
    acked: bool = False
    response_status: int = 500
    response_body: dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


class CloudAgentTunnelRegistry:
    """Thread-safe registry for authenticated outbound Windows Desktop Agent WSS connections."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._agents: dict[str, ConnectedTunnelAgent] = {}
        self._pending_rpcs: dict[str, PendingTunnelRpc] = {}

    def register_agent(
        self,
        *,
        agent_id: str,
        device_name: str,
        platform: str,
        app_version: str,
        capabilities: Optional[list[str]],
        send_json_fn: Callable[[dict[str, Any]], Any],
        event_loop: Optional[asyncio.AbstractEventLoop] = None,
        custom_db_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        clean_id = (agent_id or "").strip()[:80]
        if not clean_id:
            raise ValueError("agent_id is required for cloud tunnel registration.")
        clean_name = (device_name or "Windows PC").strip()[:80]
        clean_platform = (platform or "windows").strip()[:32]
        clean_ver = (app_version or "1.0.0").strip()[:32]
        clean_caps = [str(c)[:64] for c in (capabilities or []) if str(c).strip()][:50]
        now_iso = _now_utc_iso()
        now_epoch = time.time()

        entry = ConnectedTunnelAgent(
            agent_id=clean_id,
            device_name=clean_name,
            platform=clean_platform,
            app_version=clean_ver,
            capabilities=clean_caps,
            connected_at_utc=now_iso,
            last_heartbeat_utc=now_iso,
            last_heartbeat_epoch=now_epoch,
            send_json_fn=send_json_fn,
            event_loop=event_loop,
            active=True,
        )
        with self._lock:
            self._agents[clean_id] = entry

        try:
            init_cloud_connectivity_schema(custom_db_path)
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO cloud_agent_tunnels (
                        agent_id, device_name, platform, app_version, capabilities_json,
                        status, connected_at_utc, last_heartbeat_utc, disconnected_at_utc, rtt_ms
                    )
                    VALUES (?, ?, ?, ?, ?, 'online', ?, ?, NULL, NULL)
                    ON CONFLICT(agent_id) DO UPDATE SET
                        device_name = excluded.device_name,
                        platform = excluded.platform,
                        app_version = excluded.app_version,
                        capabilities_json = excluded.capabilities_json,
                        status = 'online',
                        connected_at_utc = excluded.connected_at_utc,
                        last_heartbeat_utc = excluded.last_heartbeat_utc,
                        disconnected_at_utc = NULL
                    """,
                    (clean_id, clean_name, clean_platform, clean_ver, json.dumps(clean_caps), now_iso, now_iso),
                )
                conn.commit()
        except Exception as exc:
            logger.debug("Non-fatal: failed to persist tunnel registration: %s", exc)

        record_security_audit_event(
            event_type="cloud_agent_tunnel_connected",
            actor_id=clean_id,
            scope_required="agent_tunnel",
            endpoint="/ws/agent/tunnel",
            method="WS",
            status="connected",
            details=f"device_name={clean_name} platform={clean_platform}",
            custom_db_path=custom_db_path,
        )
        companion_push_hub.broadcast_event(
            event_type="agent.connectivity_changed",
            payload={
                "agent_id": clean_id,
                "device_name": clean_name,
                "status": "online",
                "transport": "cloud_wss_tunnel",
            },
            custom_db_path=custom_db_path,
        )
        return self.serialize_agent(entry)

    def unregister_agent(
        self,
        agent_id: str,
        *,
        reason: str = "disconnected",
        custom_db_path: Optional[Path] = None,
    ) -> None:
        clean_id = (agent_id or "").strip()
        if not clean_id:
            return
        removed: Optional[ConnectedTunnelAgent] = None
        with self._lock:
            removed = self._agents.pop(clean_id, None)
            if removed is not None:
                removed.active = False
            for rpc in list(self._pending_rpcs.values()):
                if rpc.agent_id == clean_id:
                    rpc.error = f"Agent tunnel disconnected ({reason})."
                    rpc.response_status = 503
                    rpc.done_event.set()

        now_iso = _now_utc_iso()
        try:
            init_cloud_connectivity_schema(custom_db_path)
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    "UPDATE cloud_agent_tunnels SET status = 'offline', disconnected_at_utc = ? WHERE agent_id = ?",
                    (now_iso, clean_id),
                )
                conn.commit()
        except Exception:
            pass

        if removed is not None:
            record_security_audit_event(
                event_type="cloud_agent_tunnel_disconnected",
                actor_id=clean_id,
                scope_required="agent_tunnel",
                endpoint="/ws/agent/tunnel",
                method="WS",
                status="offline",
                details=f"reason={reason[:120]}",
                custom_db_path=custom_db_path,
            )
            companion_push_hub.broadcast_event(
                event_type="agent.connectivity_changed",
                payload={
                    "agent_id": clean_id,
                    "device_name": removed.device_name,
                    "status": "offline",
                    "reason": reason[:120],
                },
                custom_db_path=custom_db_path,
            )

    def record_heartbeat(
        self,
        agent_id: str,
        *,
        rtt_ms: Optional[float] = None,
        custom_db_path: Optional[Path] = None,
    ) -> None:
        now_iso = _now_utc_iso()
        now_epoch = time.time()
        with self._lock:
            agent = self._agents.get(agent_id)
            if agent is None:
                return
            agent.last_heartbeat_utc = now_iso
            agent.last_heartbeat_epoch = now_epoch
            if rtt_ms is not None and rtt_ms >= 0:
                agent.rtt_ms = round(float(rtt_ms), 2)
        try:
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    "UPDATE cloud_agent_tunnels SET last_heartbeat_utc = ?, rtt_ms = ? WHERE agent_id = ?",
                    (now_iso, rtt_ms, agent_id),
                )
                conn.commit()
        except Exception:
            pass

    def handle_agent_frame(self, agent_id: str, frame: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Process incoming JSON message from an authenticated outbound desktop agent tunnel."""
        if not isinstance(frame, dict):
            return None
        ftype = str(frame.get("type") or "").strip().lower()
        if ftype == "ping":
            client_ts = frame.get("client_ts_ms")
            rtt = None
            if isinstance(client_ts, (int, float)):
                rtt = max(0.0, (time.time() * 1000.0) - float(client_ts))
            self.record_heartbeat(agent_id, rtt_ms=rtt)
            return {
                "type": "pong",
                "server_ts_utc": _now_utc_iso(),
                "rtt_ms": rtt,
            }
        if ftype == "heartbeat":
            self.record_heartbeat(agent_id, rtt_ms=frame.get("rtt_ms"))
            return {"type": "heartbeat_ack", "server_ts_utc": _now_utc_iso()}
        if ftype == "rpc_ack":
            req_id = str(frame.get("request_id") or "").strip()
            with self._lock:
                rpc = self._pending_rpcs.get(req_id)
                if rpc is not None and rpc.agent_id == agent_id:
                    rpc.acked = True
            return None
        if ftype == "rpc_response":
            req_id = str(frame.get("request_id") or "").strip()
            with self._lock:
                rpc = self._pending_rpcs.get(req_id)
                if rpc is not None and rpc.agent_id == agent_id:
                    rpc.acked = True
                    rpc.response_status = int(frame.get("status_code") or 200)
                    body = frame.get("body")
                    rpc.response_body = body if isinstance(body, dict) else {"data": body}
                    rpc.error = str(frame.get("error")) if frame.get("error") else None
                    rpc.done_event.set()
            return None
        return None

    def _dispatch_send(self, agent: ConnectedTunnelAgent, envelope: dict[str, Any]) -> None:
        if agent.event_loop is not None and agent.event_loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(agent.send_json_fn(envelope), agent.event_loop)
            fut.result(timeout=3.0)
        else:
            res = agent.send_json_fn(envelope)
            if asyncio.iscoroutine(res):
                raise RuntimeError("Coroutine send function requires an active event_loop reference.")

    def has_connected_agent(self, agent_id: Optional[str] = None) -> bool:
        with self._lock:
            if agent_id:
                agent = self._agents.get(agent_id)
                return bool(agent and agent.active)
            return any(a.active for a in self._agents.values())

    def get_primary_agent(self, preferred_agent_id: Optional[str] = None) -> Optional[ConnectedTunnelAgent]:
        with self._lock:
            if preferred_agent_id:
                agent = self._agents.get(preferred_agent_id)
                if agent and agent.active:
                    return agent
            active_agents = [a for a in self._agents.values() if a.active]
            if not active_agents:
                return None
            active_agents.sort(key=lambda a: a.last_heartbeat_epoch, reverse=True)
            return active_agents[0]

    def dispatch_rpc(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        *,
        preferred_agent_id: Optional[str] = None,
        timeout_seconds: float = DEFAULT_TUNNEL_RPC_TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        """Dispatch an RPC envelope to a connected outbound desktop agent over its WSS tunnel."""
        agent = self.get_primary_agent(preferred_agent_id)
        if agent is None:
            raise ConnectionError("No outbound Windows Desktop Agent WSS tunnel is currently connected.")

        req_id = f"trpc_{secrets.token_urlsafe(12)}"
        rpc = PendingTunnelRpc(request_id=req_id, agent_id=agent.agent_id)
        with self._lock:
            self._pending_rpcs[req_id] = rpc

        envelope = {
            "type": "rpc_request",
            "request_id": req_id,
            "method": method.upper(),
            "path": path,
            "payload": payload or {},
            "timestamp": _now_utc_iso(),
        }
        try:
            self._dispatch_send(agent, envelope)
            completed = rpc.done_event.wait(timeout=max(0.2, float(timeout_seconds)))
            if not completed:
                raise TimeoutError(f"Cloud WSS agent tunnel RPC timed out after {timeout_seconds}s ({method} {path}).")
            if rpc.error and rpc.response_status >= 400:
                if rpc.response_status in {403, 423}:
                    raise RuntimeError(rpc.error)
                raise RuntimeError(f"Agent tunnel RPC failed ({rpc.response_status}): {rpc.error}")
            if rpc.response_status >= 400:
                detail = rpc.response_body.get("error") or rpc.response_body.get("detail") or f"HTTP {rpc.response_status}"
                if rpc.response_status in {403, 423}:
                    raise RuntimeError(str(detail))
                raise RuntimeError(f"Agent tunnel error {rpc.response_status}: {detail}")
            return rpc.response_body
        finally:
            with self._lock:
                self._pending_rpcs.pop(req_id, None)

    def broadcast_emergency_stop(self, reason: str = "Emergency Stop engaged.") -> int:
        sent_count = 0
        with self._lock:
            agents = [a for a in self._agents.values() if a.active]
        for agent in agents:
            try:
                self._dispatch_send(
                    agent,
                    {
                        "type": "emergency_stop",
                        "reason": reason[:200],
                        "timestamp_utc": _now_utc_iso(),
                    },
                )
                sent_count += 1
            except Exception as exc:
                logger.warning("Failed pushing emergency stop to agent %s: %s", agent.agent_id, exc)
        return sent_count

    @staticmethod
    def serialize_agent(agent: ConnectedTunnelAgent) -> dict[str, Any]:
        return {
            "agent_id": agent.agent_id,
            "device_name": agent.device_name,
            "platform": agent.platform,
            "app_version": agent.app_version,
            "capabilities": list(agent.capabilities),
            "status": "online" if agent.active else "offline",
            "connected_at_utc": agent.connected_at_utc,
            "last_heartbeat_utc": agent.last_heartbeat_utc,
            "rtt_ms": agent.rtt_ms,
        }

    def list_tunnels(self, custom_db_path: Optional[Path] = None) -> dict[str, Any]:
        with self._lock:
            live = [self.serialize_agent(a) for a in self._agents.values() if a.active]
        live_ids = {item["agent_id"] for item in live}
        historical: list[dict[str, Any]] = []
        try:
            init_cloud_connectivity_schema(custom_db_path)
            with get_db_connection(custom_db_path) as conn:
                rows = conn.execute(
                    "SELECT * FROM cloud_agent_tunnels ORDER BY last_heartbeat_utc DESC LIMIT 20"
                ).fetchall()
                for row in rows:
                    aid = str(row["agent_id"])
                    if aid in live_ids:
                        continue
                    try:
                        caps = json.loads(str(row["capabilities_json"] or "[]"))
                    except Exception:
                        caps = []
                    historical.append(
                        {
                            "agent_id": aid,
                            "device_name": str(row["device_name"]),
                            "platform": str(row["platform"]),
                            "app_version": str(row["app_version"]),
                            "capabilities": caps,
                            "status": "offline",
                            "connected_at_utc": row["connected_at_utc"],
                            "last_heartbeat_utc": row["last_heartbeat_utc"],
                            "disconnected_at_utc": row["disconnected_at_utc"],
                            "rtt_ms": row["rtt_ms"],
                        }
                    )
        except Exception:
            pass
        return {
            "connected_count": len(live),
            "active_tunnels": live,
            "recent_offline_tunnels": historical,
        }


@dataclass
class ConnectedCompanionSocket:
    device_id: str
    connection_id: str
    send_json_fn: Callable[[dict[str, Any]], Any]
    event_loop: Optional[asyncio.AbstractEventLoop] = None
    connected_at_utc: str = field(default_factory=_now_utc_iso)


class CompanionPushHub:
    """Real-time WebSocket event hub + persistent delivery outbox for paired Android/mobile companions."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sockets: dict[str, dict[str, ConnectedCompanionSocket]] = {}

    def register_connection(
        self,
        *,
        device_id: str,
        connection_id: str,
        send_json_fn: Callable[[dict[str, Any]], Any],
        event_loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        with self._lock:
            dev_map = self._sockets.setdefault(device_id, {})
            dev_map[connection_id] = ConnectedCompanionSocket(
                device_id=device_id,
                connection_id=connection_id,
                send_json_fn=send_json_fn,
                event_loop=event_loop,
            )

    def unregister_connection(self, device_id: str, connection_id: str) -> None:
        with self._lock:
            dev_map = self._sockets.get(device_id)
            if dev_map is not None:
                dev_map.pop(connection_id, None)
                if not dev_map:
                    self._sockets.pop(device_id, None)

    def disconnect_device(self, device_id: str) -> int:
        with self._lock:
            dev_map = self._sockets.pop(device_id, {})
            return len(dev_map)

    def active_device_ids(self) -> list[str]:
        with self._lock:
            return [did for did, socks in self._sockets.items() if socks]

    def _enqueue_outbox(
        self,
        *,
        device_id: str,
        event_type: str,
        payload: dict[str, Any],
        custom_db_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        event_id = f"cev_{secrets.token_urlsafe(12)}"
        now_iso = _now_utc_iso()
        now_epoch = time.time()
        envelope = {
            "type": "companion_event",
            "event_id": event_id,
            "event_type": event_type,
            "device_id": device_id,
            "payload": payload,
            "timestamp_utc": now_iso,
        }
        try:
            init_cloud_connectivity_schema(custom_db_path)
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO companion_event_outbox (
                        event_id, device_id, event_type, payload_json, status,
                        created_at_utc, created_at_epoch
                    )
                    VALUES (?, ?, ?, ?, 'pending', ?, ?)
                    """,
                    (event_id, device_id, event_type, json.dumps(payload, ensure_ascii=False), now_iso, now_epoch),
                )
                # Keep outbox bounded per device
                conn.execute(
                    """
                    DELETE FROM companion_event_outbox
                    WHERE device_id = ?
                      AND event_id NOT IN (
                        SELECT event_id FROM companion_event_outbox
                        WHERE device_id = ?
                        ORDER BY created_at_epoch DESC
                        LIMIT ?
                      )
                    """,
                    (device_id, device_id, MAX_OUTBOX_EVENTS_PER_DEVICE),
                )
                conn.commit()
        except Exception as exc:
            logger.debug("Non-fatal: failed persisting companion outbox event: %s", exc)
        return envelope

    def _deliver_to_sockets(self, device_id: str, envelope: dict[str, Any]) -> int:
        with self._lock:
            sockets = list((self._sockets.get(device_id) or {}).values())
        delivered = 0
        for sock in sockets:
            try:
                if sock.event_loop is not None and sock.event_loop.is_running():
                    asyncio.run_coroutine_threadsafe(sock.send_json_fn(envelope), sock.event_loop)
                else:
                    sock.send_json_fn(envelope)
                delivered += 1
            except Exception as exc:
                logger.debug("Failed sending companion WS event to %s: %s", device_id, exc)
        return delivered

    def emit_to_device(
        self,
        *,
        device_id: str,
        event_type: str,
        payload: dict[str, Any],
        send_fcm_fallback: bool = False,
        fcm_title: Optional[str] = None,
        fcm_body: Optional[str] = None,
        custom_db_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        envelope = self._enqueue_outbox(
            device_id=device_id,
            event_type=event_type,
            payload=payload,
            custom_db_path=custom_db_path,
        )
        ws_delivered = self._deliver_to_sockets(device_id, envelope)
        if ws_delivered > 0:
            try:
                with get_db_connection(custom_db_path) as conn:
                    conn.execute(
                        "UPDATE companion_event_outbox SET delivered_at_utc = ? WHERE event_id = ?",
                        (_now_utc_iso(), envelope["event_id"]),
                    )
                    conn.commit()
            except Exception:
                pass
        fcm_result = None
        if send_fcm_fallback and ws_delivered == 0:
            fcm_result = fcm_push_notifier.send_to_device(
                device_id=device_id,
                title=fcm_title or "NEXORA AI",
                body=fcm_body or event_type.replace(".", " ").title(),
                data={"event_type": event_type, "event_id": envelope["event_id"]},
                custom_db_path=custom_db_path,
            )
        return {
            "event_id": envelope["event_id"],
            "ws_delivered_connections": ws_delivered,
            "fcm": fcm_result,
        }

    def broadcast_event(
        self,
        *,
        event_type: str,
        payload: dict[str, Any],
        send_fcm_fallback: bool = False,
        fcm_title: Optional[str] = None,
        fcm_body: Optional[str] = None,
        custom_db_path: Optional[Path] = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        target_ids = set(self.active_device_ids())
        try:
            with get_db_connection(custom_db_path) as conn:
                rows = conn.execute(
                    "SELECT device_id FROM paired_devices WHERE status = 'active' AND revoked_at IS NULL"
                ).fetchall()
                for row in rows:
                    target_ids.add(str(row["device_id"]))
        except Exception:
            pass
        for did in sorted(target_ids):
            results.append(
                self.emit_to_device(
                    device_id=did,
                    event_type=event_type,
                    payload=payload,
                    send_fcm_fallback=send_fcm_fallback,
                    fcm_title=fcm_title,
                    fcm_body=fcm_body,
                    custom_db_path=custom_db_path,
                )
            )
        return results

    def list_pending_events(
        self,
        device_id: str,
        *,
        limit: int = 50,
        custom_db_path: Optional[Path] = None,
    ) -> list[dict[str, Any]]:
        init_cloud_connectivity_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            rows = conn.execute(
                """
                SELECT event_id, event_type, payload_json, created_at_utc, status
                FROM companion_event_outbox
                WHERE device_id = ? AND status = 'pending'
                ORDER BY created_at_epoch ASC
                LIMIT ?
                """,
                (device_id, max(1, min(int(limit), 100))),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(str(row["payload_json"] or "{}"))
            except Exception:
                payload = {}
            events.append(
                {
                    "type": "companion_event",
                    "event_id": str(row["event_id"]),
                    "event_type": str(row["event_type"]),
                    "device_id": device_id,
                    "payload": payload,
                    "timestamp_utc": str(row["created_at_utc"]),
                }
            )
        return events

    def acknowledge_event(
        self,
        *,
        device_id: str,
        event_id: str,
        custom_db_path: Optional[Path] = None,
    ) -> bool:
        clean_eid = (event_id or "").strip()
        if not clean_eid:
            return False
        init_cloud_connectivity_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            cur = conn.execute(
                """
                UPDATE companion_event_outbox
                SET status = 'acked', acked_at_utc = ?
                WHERE event_id = ? AND device_id = ?
                """,
                (_now_utc_iso(), clean_eid, device_id),
            )
            conn.commit()
            return cur.rowcount > 0


class FcmPushNotifier:
    """FCM HTTP v1 token registry & sender (strictly honors real configuration; never fakes delivery)."""

    def _load_service_account(self) -> Optional[dict[str, Any]]:
        inline_json = (os.getenv("FCM_SERVICE_ACCOUNT_JSON") or "").strip()
        if inline_json:
            try:
                parsed = json.loads(inline_json)
                if isinstance(parsed, dict) and parsed.get("private_key") and parsed.get("client_email"):
                    return parsed
            except Exception:
                return None
        cred_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
        if cred_path:
            p = Path(cred_path)
            if p.is_file():
                try:
                    parsed = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict) and parsed.get("private_key") and parsed.get("client_email"):
                        return parsed
                except Exception:
                    return None
        return None

    def get_configuration_status(self) -> dict[str, Any]:
        project_id = (os.getenv("FCM_PROJECT_ID") or "").strip()
        sa = self._load_service_account()
        sa_project = str((sa or {}).get("project_id") or "").strip()
        effective_project = project_id or sa_project
        configured = bool(effective_project and sa is not None)
        return {
            "fcm_configured": configured,
            "fcm_project_id_present": bool(effective_project),
            "service_account_present": sa is not None,
        }

    def register_token(
        self,
        *,
        device_id: str,
        fcm_token: str,
        platform: str = "android",
        app_version: str = "1.0.0",
        custom_db_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        clean_token = (fcm_token or "").strip()
        if len(clean_token) < 16 or len(clean_token) > 4096 or any(ch.isspace() for ch in clean_token):
            raise ValueError("Invalid FCM registration token format.")
        now_iso = _now_utc_iso()
        init_cloud_connectivity_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            conn.execute(
                """
                INSERT INTO companion_push_tokens (
                    device_id, fcm_token, platform, app_version, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    fcm_token = excluded.fcm_token,
                    platform = excluded.platform,
                    app_version = excluded.app_version,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (device_id, clean_token, (platform or "android")[:32], (app_version or "1.0.0")[:32], now_iso),
            )
            conn.commit()
        record_security_audit_event(
            event_type="companion_fcm_token_registered",
            actor_id=device_id,
            scope_required="mobile_companion",
            endpoint="/mobile/companion/push-token",
            method="POST",
            status="registered",
            details=f"platform={platform} token_len={len(clean_token)}",
            custom_db_path=custom_db_path,
        )
        return {
            "registered": True,
            "device_id": device_id,
            "updated_at_utc": now_iso,
            **self.get_configuration_status(),
        }

    def delete_token(self, device_id: str, custom_db_path: Optional[Path] = None) -> bool:
        init_cloud_connectivity_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            cur = conn.execute("DELETE FROM companion_push_tokens WHERE device_id = ?", (device_id,))
            conn.commit()
            return cur.rowcount > 0

    def _mint_fcm_access_token(self, sa: dict[str, Any]) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT"}
        claims = {
            "iss": sa["client_email"],
            "scope": "https://www.googleapis.com/auth/firebase.messaging",
            "aud": "https://oauth2.googleapis.com/token",
            "iat": now,
            "exp": now + 3600,
        }

        def _b64url(data: bytes) -> str:
            return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

        signing_input = f"{_b64url(json.dumps(header).encode('utf-8'))}.{_b64url(json.dumps(claims).encode('utf-8'))}"
        private_key = serialization.load_pem_private_key(
            str(sa["private_key"]).encode("utf-8"),
            password=None,
        )
        signature = private_key.sign(signing_input.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr]
        assertion = f"{signing_input}.{_b64url(signature)}"

        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
        access_token = str(tok_data.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("OAuth token endpoint returned empty access_token for FCM.")
        return access_token

    def send_to_device(
        self,
        *,
        device_id: str,
        title: str,
        body: str,
        data: Optional[dict[str, str]] = None,
        custom_db_path: Optional[Path] = None,
    ) -> dict[str, Any]:
        init_cloud_connectivity_schema(custom_db_path)
        with get_db_connection(custom_db_path) as conn:
            row = conn.execute(
                "SELECT fcm_token FROM companion_push_tokens WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        if row is None:
            return {"sent": False, "configured": self.get_configuration_status()["fcm_configured"], "reason": "no_device_push_token"}

        sa = self._load_service_account()
        project_id = (os.getenv("FCM_PROJECT_ID") or "").strip() or str((sa or {}).get("project_id") or "").strip()
        if not project_id or sa is None:
            return {
                "sent": False,
                "configured": False,
                "reason": "FCM_PROJECT_ID or service account credentials are not configured.",
            }

        fcm_token = str(row["fcm_token"])
        try:
            access_token = self._mint_fcm_access_token(sa)
            endpoint = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
            safe_data = {str(k): str(v)[:500] for k, v in (data or {}).items()}
            payload = {
                "message": {
                    "token": fcm_token,
                    "notification": {
                        "title": title[:120],
                        "body": body[:240],
                    },
                    "data": safe_data,
                    "android": {
                        "priority": "high",
                        "notification": {
                            "channel_id": "nexora_companion_alerts",
                        },
                    },
                }
            }
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
            now_iso = _now_utc_iso()
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    "UPDATE companion_push_tokens SET last_push_status = 'sent', last_push_at_utc = ? WHERE device_id = ?",
                    (now_iso, device_id),
                )
                conn.commit()
            return {"sent": True, "configured": True, "message_name": resp_json.get("name")}
        except Exception as exc:
            now_iso = _now_utc_iso()
            with get_db_connection(custom_db_path) as conn:
                conn.execute(
                    "UPDATE companion_push_tokens SET last_push_status = ?, last_push_at_utc = ? WHERE device_id = ?",
                    (f"error:{type(exc).__name__}", now_iso, device_id),
                )
                conn.commit()
            return {"sent": False, "configured": True, "reason": str(exc)[:240]}


cloud_agent_tunnel_registry = CloudAgentTunnelRegistry()
companion_push_hub = CompanionPushHub()
fcm_push_notifier = FcmPushNotifier()


def _on_device_revoked_cleanup(device_id: str, reason: str) -> None:
    companion_push_hub.disconnect_device(device_id)
    fcm_push_notifier.delete_token(device_id)


register_device_revocation_hook(_on_device_revoked_cleanup)


def get_universal_connectivity_status(custom_db_path: Optional[Path] = None) -> dict[str, Any]:
    """Return non-secret connectivity posture across LAN/loopback, outbound WSS tunnel, WebSocket companions, and FCM."""
    tunnels = cloud_agent_tunnel_registry.list_tunnels(custom_db_path=custom_db_path)
    turn_urls = [u.strip() for u in (os.getenv("NEXORA_TURN_URLS") or "").split(",") if u.strip()]
    turn_secret_set = bool((os.getenv("NEXORA_TURN_SECRET") or "").strip())
    public_cloud_url = (os.getenv("NEXORA_CLOUD_URL") or "").strip() or None
    return {
        "cloud_url": public_cloud_url,
        "agent_tunnels": tunnels,
        "connected_companions_ws": len(companion_push_hub.active_device_ids()),
        "turn_configured": bool(turn_urls and turn_secret_set),
        "turn_server_count": len(turn_urls),
        "fcm": fcm_push_notifier.get_configuration_status(),
        "timestamp_utc": _now_utc_iso(),
    }
