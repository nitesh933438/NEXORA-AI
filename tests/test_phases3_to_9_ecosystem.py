import importlib.util
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from urllib.error import URLError

import backend.app.database as db_mod
from backend.app.agent_tools import APPROVED_TOOLS, execute_registered_tool
from backend.app.cloud_connectivity import (
    CloudAgentTunnelRegistry,
    CompanionPushHub,
    FcmPushNotifier,
    get_universal_connectivity_status,
    init_cloud_connectivity_schema,
)
from backend.app.cross_device_sync import (
    enqueue_offline_sync_action,
    get_sync_domain_state,
    init_cross_device_sync_schema,
    replay_offline_sync_queue,
)
from backend.app.database import get_db_connection, init_db
from backend.app.memory import init_memory_settings_schema
from backend.app.mobile_pairing import (
    PairedDevicePrincipal,
    create_companion_memory,
    delete_companion_memory,
    get_companion_preferences,
    init_mobile_companion_schema,
    list_companion_memories,
    update_companion_preferences,
)
from backend.app.observability import get_readiness_snapshot, init_observability_schema, render_prometheus_metrics
from backend.app.personal_intelligence import init_personal_intelligence_schema
from backend.app.postgres_migration import build_migration_plan, detect_database_backend, get_migration_files
from backend.app.redis_store import RedisCoordinationStore
from backend.app.security.auth import PermissionScope, init_security_schema
from backend.app.services.agent_client import WindowsAgentBridgeManager
from backend.app.smart_reminders import (
    dispatch_proactive_notification,
    init_smart_reminders_schema,
    update_extended_intelligence_preferences,
)


def _load_module(name: str, rel_path: str):
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(name, root / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPhases3To9Ecosystem(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phases3_to_9.db"
        self.ws_dir = Path(self.temp_dir.name) / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self._orig_db_path = db_mod.DB_PATH
        db_mod.DB_PATH = self.db_path

        init_db(self.db_path)
        init_security_schema(self.db_path)
        init_memory_settings_schema(self.db_path)
        init_personal_intelligence_schema(self.db_path)
        init_smart_reminders_schema(self.db_path)
        init_cross_device_sync_schema(self.db_path)
        init_mobile_companion_schema(self.db_path)
        init_cloud_connectivity_schema(self.db_path)
        init_observability_schema(self.db_path)

        # Seed an active paired Android device for companion tests
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """INSERT INTO paired_devices(
                    device_id, device_name, platform, created_at, credential_hash,
                    credential_version, credential_expires_at, permission_scopes, status
                ) VALUES (?, ?, ?, '2026-12-30T00:00:00+00:00', ?, 1, 4102444800.0, ?, 'active')""",
                (
                    "dev_android_1",
                    "Pixel Test",
                    "android",
                    "pbkdf2_sha256$1$salt$hash",
                    json.dumps(["read_only", "app_operations", "sensitive_device_ops"]),
                ),
            )
            conn.commit()

        self.principal = PairedDevicePrincipal(
            device_id="dev_android_1",
            device_name="Pixel Test",
            platform="android",
            scopes=frozenset(
                {
                    PermissionScope.READ_ONLY,
                    PermissionScope.APP_OPERATIONS,
                    PermissionScope.SENSITIVE_DEVICE_OPS,
                }
            ),
            credential_version=1,
            expires_at=4102444800.0,
        )

    def tearDown(self) -> None:
        db_mod.DB_PATH = self._orig_db_path
        self.temp_dir.cleanup()

    def test_phase3_cloud_tunnel_rpc_and_bridge_fallback(self) -> None:
        agent_mod = _load_module("test_desktop_agent_p3", "desktop-agent/agent.py")
        # Enforce WSS for remote hosts while allowing loopback ws:// for tests
        self.assertEqual(
            agent_mod.validate_cloud_wss_url("wss://nexora.example.com/ws/agent/tunnel"),
            "wss://nexora.example.com/ws/agent/tunnel",
        )
        self.assertEqual(
            agent_mod.validate_cloud_wss_url("ws://127.0.0.1:8000/ws/agent/tunnel"),
            "ws://127.0.0.1:8000/ws/agent/tunnel",
        )
        with self.assertRaises(ValueError):
            agent_mod.validate_cloud_wss_url("ws://nexora.example.com/ws/agent/tunnel")

        registry = CloudAgentTunnelRegistry()
        bridge_server = agent_mod.DesktopAgentBridgeServer(
            auth_token="test-agent-token-1234",
            workspace_root=self.ws_dir,
        )
        sent_frames: list[dict[str, Any]] = []

        def _fake_agent_send(frame: dict[str, Any]) -> None:
            sent_frames.append(frame)
            if frame.get("type") == "rpc_request":
                req_id = frame["request_id"]
                registry.handle_agent_frame("win_pc_1", {"type": "rpc_ack", "request_id": req_id})
                status, body = bridge_server.dispatch_rpc_request(
                    method=frame.get("method", "GET"),
                    path=frame.get("path", "/heartbeat"),
                    payload=frame.get("payload"),
                )
                registry.handle_agent_frame(
                    "win_pc_1",
                    {
                        "type": "rpc_response",
                        "request_id": req_id,
                        "status_code": status,
                        "body": body,
                    },
                )

        reg = registry.register_agent(
            agent_id="win_pc_1",
            device_name="Office Workstation",
            platform="windows",
            app_version="1.0.0",
            capabilities=["system_info", "workspace_list_files"],
            send_json_fn=_fake_agent_send,
            custom_db_path=self.db_path,
        )
        self.assertEqual(reg["agent_id"], "win_pc_1")
        self.assertTrue(registry.has_connected_agent())

        # Verify RPC invocation directly via tunnel
        rpc_res = registry.dispatch_rpc(method="GET", path="/heartbeat", timeout_seconds=2.0)
        self.assertIn("agent_version", rpc_res)
        self.assertIn("last_heartbeat_utc", rpc_res)

        # Verify WindowsAgentBridgeManager falls back seamlessly when local loopback fails with URLError
        import backend.app.cloud_connectivity as cc_mod
        orig_registry = cc_mod.cloud_agent_tunnel_registry
        cc_mod.cloud_agent_tunnel_registry = registry
        try:
            mgr = WindowsAgentBridgeManager(
                bridge_url="http://127.0.0.1:59999",
                auth_token="test-agent-token-1234",
                workspace_root=self.ws_dir,
            )
            out = mgr._request_bridge("GET", "/heartbeat")
            self.assertIn("agent_version", out)
            snap = mgr.get_ui_status_snapshot()
            self.assertEqual(snap["transport_mode"], "cloud_wss_tunnel")
            self.assertTrue(snap["cloud_tunnel_connected"])
            # Emergency stop broadcasts to online cloud tunnel
            stop_cnt = registry.broadcast_emergency_stop("Unit test kill switch")
            self.assertEqual(stop_cnt, 1)
            self.assertEqual(sent_frames[-1]["type"], "emergency_stop")
        finally:
            cc_mod.cloud_agent_tunnel_registry = orig_registry
            registry.unregister_agent("win_pc_1", custom_db_path=self.db_path)

    def test_phase3_push_hub_and_fcm_honest_unconfigured(self) -> None:
        hub = CompanionPushHub()
        received: list[dict[str, Any]] = []
        hub.register_connection(
            device_id="dev_android_1",
            connection_id="ws_1",
            send_json_fn=lambda msg: received.append(msg),
        )
        emit_res = hub.emit_to_device(
            device_id="dev_android_1",
            event_type="remote.offer",
            payload={"session_id": "sess_1"},
            custom_db_path=self.db_path,
        )
        self.assertEqual(emit_res["ws_delivered_connections"], 1)
        self.assertEqual(len(received), 1)
        event_id = emit_res["event_id"]
        self.assertEqual(len(hub.list_pending_events("dev_android_1", custom_db_path=self.db_path)), 1)
        self.assertTrue(hub.acknowledge_event(device_id="dev_android_1", event_id=event_id, custom_db_path=self.db_path))
        self.assertEqual(len(hub.list_pending_events("dev_android_1", custom_db_path=self.db_path)), 0)

        notifier = FcmPushNotifier()
        reg_tok = notifier.register_token(
            device_id="dev_android_1",
            fcm_token="fcm_test_token_1234567890_abcdef",
            custom_db_path=self.db_path,
        )
        self.assertEqual(reg_tok["registered"], True)
        # Never fabricates delivery when FCM_PROJECT_ID / service account are unset
        prev_pid = os.environ.pop("FCM_PROJECT_ID", None)
        try:
            push_res = notifier.send_to_device(
                device_id="dev_android_1",
                title="Reminder",
                body="Due now",
                custom_db_path=self.db_path,
            )
            self.assertFalse(push_res["sent"])
            self.assertFalse(push_res["configured"])
        finally:
            if prev_pid is not None:
                os.environ["FCM_PROJECT_ID"] = prev_pid

        status = get_universal_connectivity_status()
        self.assertIn("agent_tunnels", status)
        self.assertIn("fcm", status)
        self.assertIn("fcm_configured", status["fcm"])

    def test_phase6_companion_memory_prefs_and_offline_queue_replay(self) -> None:
        # 1. Companion memories CRUD + credential rejection + push sync
        created = create_companion_memory(
            principal=self.principal,
            content="Always respond in Hinglish for quick reminders",
            category="user_preferences",
            custom_db_path=self.db_path,
        )
        self.assertEqual(created["category"], "user_preferences")
        listed = list_companion_memories(principal=self.principal, custom_db_path=self.db_path)
        self.assertGreaterEqual(listed["count"], 1)

        with self.assertRaises(Exception):
            create_companion_memory(
                principal=self.principal,
                content="My API key is AIzaSyDummySecretKey12345678901234567",
                custom_db_path=self.db_path,
            )

        deleted = delete_companion_memory(
            principal=self.principal,
            memory_id=str(created["id"]),
            custom_db_path=self.db_path,
        )
        self.assertTrue(deleted["deleted"])

        # 2. Companion preferences update
        updated_prefs = update_companion_preferences(
            principal=self.principal,
            updates={"android_notifications_enabled": True, "reminders_enabled": True},
            custom_db_path=self.db_path,
        )
        self.assertTrue(updated_prefs["android_notifications_enabled"])
        fetched_prefs = get_companion_preferences(principal=self.principal, custom_db_path=self.db_path)
        self.assertTrue(fetched_prefs["reminders_enabled"])

        # 3. Reminder dispatch emits companion outbox event cleanly
        update_extended_intelligence_preferences({"android_notifications_enabled": True}, custom_path=self.db_path)
        notif = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Review Deployment",
            body="Check host build checklist",
            priority="high",
            target_type="reminder",
            target_id="rem_1",
            custom_path=self.db_path,
        )
        self.assertTrue(str(notif["delivery_status"]).startswith("delivered"))

        # 4. Offline queue idempotent enqueue & replay
        q1 = enqueue_offline_sync_action(
            principal=self.principal,
            domain="memories",
            action_type="create_memory",
            payload={"content": "Offline queued Hinglish preference", "category": "user_preferences"},
            idempotency_key="idem_key_001",
            custom_path=self.db_path,
        )
        q2 = enqueue_offline_sync_action(
            principal=self.principal,
            domain="memories",
            action_type="create_memory",
            payload={"content": "Offline queued Hinglish preference", "category": "user_preferences"},
            idempotency_key="idem_key_001",
            custom_path=self.db_path,
        )
        self.assertEqual(q1["queue_id"], q2["queue_id"])

        enqueue_offline_sync_action(
            principal=self.principal,
            domain="device_status",
            action_type="sync_record",
            payload={"record_id": "rec_pixel", "version": 2, "payload": {"battery": 88}},
            idempotency_key="idem_key_002",
            custom_path=self.db_path,
        )

        replay_res = replay_offline_sync_queue(principal=self.principal, custom_path=self.db_path)
        self.assertEqual(replay_res["replayed_count"], 2)
        self.assertEqual(replay_res["failed_count"], 0)
        # Re-running replay is idempotent (no remaining queued items)
        replay_res2 = replay_offline_sync_queue(principal=self.principal, custom_path=self.db_path)
        self.assertEqual(replay_res2["replayed_count"], 0)

        synced_state = get_sync_domain_state(principal=self.principal, domain="device_status", custom_path=self.db_path)
        self.assertEqual(len(synced_state), 1)
        self.assertEqual(synced_state[0]["payload"]["battery"], 88)

    def test_phase7_safe_browser_dom_and_form_guardrails(self) -> None:
        browser_mod = _load_module("test_browser_agent_p7", "browser-agent/browser_agent.py")
        sample_html = """
        <html>
          <head><title>Example Docs Portal</title><script>alert('xss')</script></head>
          <body>
            <form>
              <input id="search_box" name="query" type="text" placeholder="Search documentation" />
              <input id="user_pass" name="password" type="password" placeholder="Enter secret password" />
              <input id="otp_code" name="otp_token" type="text" placeholder="Enter 2FA OTP" />
              <button id="go_btn" type="submit">Search Docs</button>
            </form>
          </body>
        </html>
        """
        dom = browser_mod.inspect_approved_dom(
            "https://example.com/docs",
            fetcher_fn=lambda u: (u, 200, sample_html),
        )
        self.assertEqual(dom["status"], "inspected")
        self.assertEqual(dom["title"], "Example Docs Portal")
        self.assertGreaterEqual(dom["elements_count"], 4)

        by_id = {e.get("id"): e for e in dom["elements"]}
        self.assertTrue(by_id["search_box"]["automation_allowed"])
        self.assertFalse(by_id["search_box"]["sensitive_redacted"])
        self.assertFalse(by_id["user_pass"]["automation_allowed"])
        self.assertTrue(by_id["user_pass"]["sensitive_redacted"])
        self.assertEqual(by_id["user_pass"]["placeholder"], "[REDACTED]")
        self.assertFalse(by_id["otp_code"]["automation_allowed"])

        # Blocking password / OTP / payment / CAPTCHA form fields & selectors
        for bad_field in ("password", "otp_code", "card_cvv", "recaptcha_response", "api_key"):
            with self.assertRaises(PermissionError):
                browser_mod.validate_safe_form_fields({bad_field: "abc"})
            with self.assertRaises(PermissionError):
                browser_mod.validate_safe_selector(f"input[name='{bad_field}']")

        with self.assertRaises(PermissionError):
            browser_mod.validate_safe_form_fields({"query": "<script>alert(1)</script>"})

        # Unallowlisted domain rejected
        with self.assertRaises(ValueError):
            browser_mod.inspect_approved_dom("https://evil.invalid/form")

        # Tool registration keeps exact 34 tools and requires approval
        self.assertEqual(len(APPROVED_TOOLS), 34)
        mgr = WindowsAgentBridgeManager(workspace_root=self.ws_dir)
        tool_res = execute_registered_tool(
            "request_browser_action",
            {
                "mode": "fill_form",
                "url": "https://example.com/docs",
                "fields_json": json.dumps({"query": "fastapi websocket"}),
                "selector": "#go_btn",
                "submit": False,
            },
            context={"agent_manager": mgr},
        )
        self.assertEqual(tool_res["status"], "approval_required")
        self.assertTrue(tool_res["approval_required"])

    def test_phase8_postgres_redis_and_observability_and_exclusions(self) -> None:
        # 1. Postgres DDL & dry-run migration plan
        migrations = get_migration_files()
        self.assertTrue(any(p.name == "001_initial_postgres.sql" for p in migrations))
        ddl_text = migrations[0].read_text(encoding="utf-8")
        self.assertIn("CREATE EXTENSION IF NOT EXISTS vector", ddl_text)
        self.assertIn("embedding vector(768)", ddl_text)

        plan = build_migration_plan(
            source_sqlite_path=self.db_path,
            target_dsn="postgresql://nexora:pass@localhost:5432/nexora",
        )
        self.assertTrue(plan["dry_run"])
        self.assertTrue(plan["dsn_valid"])
        self.assertGreaterEqual(plan["source_sqlite"]["tables"].get("paired_devices", 0), 1)
        self.assertEqual(detect_database_backend("")["backend"], "sqlite")

        # 2. Redis store graceful fallback when unconfigured
        redis_store = RedisCoordinationStore(redis_url="")
        health = redis_store.check_health()
        self.assertFalse(health["configured"])
        self.assertEqual(health["mode"], "in_process_sqlite_fallback")
        self.assertIsNone(redis_store.sliding_window_allow("bucket", limit=5, window_seconds=60))
        redis_store.mark_token_revoked("tokhash_1", ttl_seconds=120)
        self.assertTrue(redis_store.is_token_revoked("tokhash_1"))

        # 3. Readiness & Prometheus metrics
        snap = get_readiness_snapshot(custom_path=self.db_path)
        self.assertTrue(snap["ready"])
        metrics_txt = render_prometheus_metrics(custom_path=self.db_path)
        self.assertIn("nexora_backend_up 1", metrics_txt)
        self.assertIn("nexora_cloud_agent_tunnels_online", metrics_txt)

        # 4. Gmail and Google Calendar strictly excluded
        for tool_name in APPROVED_TOOLS:
            self.assertNotIn("gmail", tool_name.lower())
            self.assertNotIn("calendar", tool_name.lower())


if __name__ == "__main__":
    unittest.main()
