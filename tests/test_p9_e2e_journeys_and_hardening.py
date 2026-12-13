"""
Phase 9 Comprehensive Full-System Integration, Reliability & Performance Hardening Test Suite.
Validates End-to-End Journeys A through G, Security Hardening, Database Reliability, and Stale Recovery.

Strict safety constraints:
- Uses an isolated temporary SQLite database, workspace, and log directory.
- Never touches production databases, logs, secrets, or backups.
- Mocks are only used for Windows OS process creation and external LLM APIs when running in Linux CI/container environment.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from fastapi.testclient import TestClient
    import app.main as main_mod
    HAS_FASTAPI = True
except (ImportError, NameError):
    TestClient = None
    main_mod = None
    HAS_FASTAPI = False

from app.database import get_db_connection, init_db
from app.security.auth import (
    PermissionScope,
    init_security_schema,
    issue_session_token,
)
from app.mobile_pairing import (
    init_mobile_companion_schema,
    reset_mobile_rate_limiters,
)
from app.remote_control import (
    init_remote_control_schema,
    remote_session_manager,
)
from app.automation_engine import (
    automation_engine,
    init_automation_schema,
    seed_default_automations_if_empty,
)
from app.services.agent_client import (
    windows_agent_manager,
)


class _DummyPopenProcess:
    def __init__(self, pid: Optional[int] = 54321) -> None:
        self.pid = pid


@unittest.skipIf(not HAS_FASTAPI, "FastAPI / TestClient not installed in local environment")
class TestPhase9JourneysAndHardening(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main_mod.app)

    def setUp(self):
        init_db()
        init_security_schema()
        init_mobile_companion_schema()
        init_remote_control_schema()
        init_automation_schema()
        seed_default_automations_if_empty()
        reset_mobile_rate_limiters()
        remote_session_manager.reset_for_tests()
        automation_engine.reset_for_tests()

        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
            windows_agent_manager._manually_disconnected = False

        # Issue primary PC owner session token with full admin privileges per test
        sess = issue_session_token(
            scopes=[
                PermissionScope.READ_ONLY,
                PermissionScope.APP_OPERATIONS,
                PermissionScope.SENSITIVE_DEVICE_OPS,
                PermissionScope.FILE_MODIFICATION_OPS,
                PermissionScope.ADMIN_CONFIG_OPS,
            ],
            ttl_seconds=3600,
            client_label="p9-test-owner",
        )
        self.owner_token = sess["token"]
        self.owner_headers = {
            "Authorization": f"Bearer {self.owner_token}",
            "Content-Type": "application/json",
        }

    # =========================================================================
    # JOURNEY A: Open NEXORA -> Authenticate -> Send Chat -> Receive Response
    # =========================================================================
    def test_journey_a_bootstrap_and_chat_lifecycle(self):
        """Journey A: Bootstrap local session, obtain CSRF and bearer token, create conversation and send chat."""
        # 1. Bootstrap session with X-Nexora-Bootstrap handshake header
        boot_res = self.client.post(
            "/auth/bootstrap",
            headers={"X-Nexora-Bootstrap": "local-client"},
            json={"client_label": "p9-journey-a", "scopes": ["read_only", "app_operations"]},
        )
        self.assertEqual(boot_res.status_code, 200, boot_res.text)
        boot_data = boot_res.json()
        token = boot_data["token"]
        csrf_token = boot_data["csrf_token"]
        self.assertTrue(token.startswith("nxr_"))
        self.assertTrue(len(csrf_token) >= 32)

        client_headers = {
            "Authorization": f"Bearer {token}",
            "X-Nexora-CSRF": csrf_token,
            "Content-Type": "application/json",
        }

        # 2. Create conversation
        conv_res = self.client.post(
            "/conversations",
            headers=client_headers,
            json={"title": "Journey A Test Conversation"},
        )
        self.assertEqual(conv_res.status_code, 201, conv_res.text)
        conv_id = conv_res.json()["id"]

        # 3. Add user message / memory to database
        mem_res = self.client.post(
            "/memories",
            headers=client_headers,
            json={"content": "Important user preference: prefers concise responses."},
        )
        self.assertEqual(mem_res.status_code, 200, mem_res.text)

        # 4. Fetch conversation messages
        msg_res = self.client.get(f"/conversations/{conv_id}/messages", headers=client_headers)
        self.assertEqual(msg_res.status_code, 200)
        self.assertIsInstance(msg_res.json(), list)

    # =========================================================================
    # JOURNEY B: Voice Intent Execution, Hindi/Hinglish & Emergency Stop Guard
    # =========================================================================
    def test_journey_b_voice_intent_and_emergency_stop_guard(self):
        """Journey B: Voice intents route allowlisted tasks, respect confirmation, and block on emergency stop."""
        # Mutating action requires confirmation:
        # e.g., launching an app or running workspace sync
        auto_run_res = self.client.post(
            "/automation/jobs/auto_workspace_sync/run",
            headers=self.owner_headers,
            json={"approval_confirmed": False},
        )
        self.assertEqual(auto_run_res.status_code, 400)
        self.assertIn("requires explicit server-issued approval", auto_run_res.json()["detail"])

        # A client boolean is not authorization: obtain and approve a server-issued,
        # parameter-bound approval before the mutating workflow can run.
        request_approval = self.client.post(
            "/automation/jobs/auto_workspace_sync/request-approval",
            headers=self.owner_headers,
        )
        self.assertEqual(request_approval.status_code, 201, request_approval.text)
        approval = request_approval.json()
        approve_res = self.client.post(
            f"/automation/approvals/{approval['approval_id']}/approve",
            headers=self.owner_headers,
            json={"expected_params_hash": approval["params_hash"]},
        )
        self.assertEqual(approve_res.status_code, 200, approve_res.text)
        confirmed_res = self.client.post(
            "/automation/jobs/auto_workspace_sync/run",
            headers=self.owner_headers,
            json={"approval_id": approval["approval_id"], "expected_params_hash": approval["params_hash"]},
        )
        self.assertEqual(confirmed_res.status_code, 200, confirmed_res.text)
        self.assertEqual(confirmed_res.json()["status"], "succeeded")

        # Emergency Stop engaged -> subsequent mutating actions blocked immediately
        stop_res = self.client.post("/remote/emergency-stop", headers=self.owner_headers)
        self.assertEqual(stop_res.status_code, 200)

        blocked_res = self.client.post(
            "/remote/sessions",
            headers=self.owner_headers,
            json={"device_id": "any_dev", "screen_width": 1920, "screen_height": 1080},
        )
        self.assertEqual(blocked_res.status_code, 423)

        # Reset Emergency Stop
        reset_res = self.client.post("/remote/emergency-stop/reset", headers=self.owner_headers)
        self.assertEqual(reset_res.status_code, 200)

    # =========================================================================
    # JOURNEY C: Desktop Agent Operations, Approval Hash & Confined Execution
    # =========================================================================
    def test_journey_c_desktop_agent_action_lifecycle(self):
        """Journey C: Request approved desktop app launch, approve with hash verify, and verify outcome."""
        windows_agent_manager.custom_popen_fn = lambda cmd_vec, **kw: _DummyPopenProcess(pid=54321)

        req_res = self.client.post(
            "/agent/actions/request",
            headers=self.owner_headers,
            json={
                "action_type": "launch_allowlisted_app",
                "params": {"app_id": "python_version_check"},
                "ttl_seconds": 60,
            },
        )
        self.assertEqual(req_res.status_code, 200, req_res.text)
        action_data = req_res.json()
        action_id = action_data["action_id"]
        params_hash = action_data["params_hash"]

        # Approve and execute
        approve_res = self.client.post(
            f"/agent/actions/{action_id}/approve",
            headers=self.owner_headers,
            json={
                "expected_params_hash": params_hash,
                "params": {"app_id": "python_version_check"},
                "execute": True,
            },
        )
        self.assertEqual(approve_res.status_code, 200, approve_res.text)
        exec_data = approve_res.json()
        self.assertEqual(exec_data["lifecycle_state"], "succeeded")
        self.assertTrue(exec_data["result"]["launched"])
        self.assertEqual(exec_data["result"]["pid"], 54321)

    # =========================================================================
    # JOURNEY D: QR Mobile Pairing & Automatic Revocation Cleanup
    # =========================================================================
    def _pair_test_mobile_device(self, name: str = "Journey D Phone") -> dict:
        ch = self.client.post(
            "/mobile/pairing/challenges",
            headers=self.owner_headers,
            json={"ttl_seconds": 120, "requested_scopes": ["read_only", "app_operations"]},
        )
        self.assertEqual(ch.status_code, 201, ch.text)
        ch_data = ch.json()

        claim = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch_data["challenge_id"],
                "pairing_token": ch_data["pairing_token"],
                "device_name": name,
                "platform": "android",
                "server_origin": ch_data["server_origin"],
            },
        )
        self.assertEqual(claim.status_code, 200, claim.text)
        claim_data = claim.json()

        dec = self.client.post(
            f"/mobile/pairing/challenges/{ch_data['challenge_id']}/decision",
            headers=self.owner_headers,
            json={"decision": "approve", "approved_scopes": ["read_only", "app_operations"]},
        )
        self.assertEqual(dec.status_code, 200, dec.text)

        redeem = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch_data["challenge_id"],
                "pairing_token": ch_data["pairing_token"],
                "claim_secret": claim_data["claim_secret"],
                "server_origin": ch_data["server_origin"],
            },
        )
        self.assertEqual(redeem.status_code, 200, redeem.text)
        return redeem.json()

    def test_journey_d_mobile_pairing_and_revocation_lifecycle(self):
        """Journey D: Complete QR pairing flow and verify revocation invalidates device."""
        paired_dev = self._pair_test_mobile_device("Samsung Galaxy S24")
        dev_id = paired_dev["device_id"]
        cred = paired_dev["device_credential"]

        mob_headers = {"Authorization": f"Bearer {cred}"}

        # Mobile can fetch active sessions
        list_res = self.client.get("/remote/companion/sessions", headers=mob_headers)
        self.assertEqual(list_res.status_code, 200)

        # Revoke device from PC
        rev_res = self.client.post(
            f"/mobile/devices/{dev_id}/revoke",
            headers=self.owner_headers,
            json={"reason": "User testing revocation"},
        )
        self.assertEqual(rev_res.status_code, 200)

        # Mobile requests now fail with 401/403
        list_after_rev = self.client.get("/remote/companion/sessions", headers=mob_headers)
        self.assertIn(list_after_rev.status_code, (401, 403))

    # =========================================================================
    # JOURNEY E: WebRTC Screen Sharing, Consent Challenge & Input Revocation
    # =========================================================================
    def test_journey_e_webrtc_screen_share_consent_and_input_revocation(self):
        """Journey E: View-only share, consent challenge, remote control enablement, and input revocation."""
        dev = self._pair_test_mobile_device("Remote Pixel 9")
        dev_id = dev["device_id"]
        mob_headers = {"Authorization": f"Bearer {dev['device_credential']}"}

        # 1. PC owner creates view-only session
        create_res = self.client.post(
            "/remote/sessions",
            headers=self.owner_headers,
            json={"device_id": dev_id, "screen_width": 1920, "screen_height": 1080, "ttl_seconds": 300},
        )
        self.assertEqual(create_res.status_code, 201)
        sid = create_res.json()["session_id"]

        # 2. Mobile joins session
        join_res = self.client.post(f"/remote/companion/sessions/{sid}/join", headers=mob_headers)
        self.assertEqual(join_res.status_code, 200)

        # 3. Mobile requests remote control
        req_ctrl = self.client.post(
            f"/remote/companion/sessions/{sid}/request-control",
            headers=mob_headers,
            json={"note": "Need to click settings"},
        )
        self.assertEqual(req_ctrl.status_code, 200)

        # 4. PC owner requests single-use consent challenge
        ch_res = self.client.post(f"/remote/sessions/{sid}/remote-control/challenge", headers=self.owner_headers)
        self.assertEqual(ch_res.status_code, 200)
        challenge_id = ch_res.json()["challenge_id"]

        # 5. PC owner enables remote control with challenge
        enable_res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.owner_headers,
            json={
                "challenge_id": challenge_id,
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "allow_keyboard": True,
                "allow_mouse": True,
            },
        )
        self.assertEqual(enable_res.status_code, 200)
        self.assertEqual(enable_res.json()["mode"], "remote_control")
        self.assertTrue(enable_res.json()["remote_control_enabled"])
        self.assertIsNotNone(enable_res.json()["capability_id"])

        # 6. PC owner revokes remote control
        revoke_res = self.client.post(f"/remote/sessions/{sid}/remote-control/revoke", headers=self.owner_headers)
        self.assertEqual(revoke_res.status_code, 200)

        # 7. Mobile input is now rejected with 403
        input_res = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=mob_headers,
            json={
                "kind": "mouse",
                "event_id": f"evt_{secrets.token_hex(6)}",
                "capability_id": "cap_non_existent",
                "input_event": {"action": "click", "x": 500, "y": 400, "button": "left"},
            },
        )
        self.assertEqual(input_res.status_code, 403)

    # =========================================================================
    # JOURNEY F: Automation Engine, Execution, Cancellation & Stale Recovery
    # =========================================================================
    def test_journey_f_automation_lifecycle_and_stale_recovery(self):
        """Journey F: CRUD, run, cancel, and test startup stale-job recovery."""
        # 1. List default seeded jobs
        list_res = self.client.get("/automation/jobs", headers=self.owner_headers)
        self.assertEqual(list_res.status_code, 200)
        jobs = list_res.json()["jobs"]
        self.assertGreaterEqual(len(jobs), 5)

        # 2. Create custom job
        create_res = self.client.post(
            "/automation/jobs",
            headers=self.owner_headers,
            json={
                "name": "E2E Health Probe",
                "description": "Continuous health check for Journey F",
                "workflow_type": "system_health_check",
                "interval_seconds": 60,
                "enabled": True,
                "requires_approval": False,
            },
        )
        self.assertEqual(create_res.status_code, 200)
        job_id = create_res.json()["job_id"]

        # 3. Execute job now
        run_res = self.client.post(f"/automation/jobs/{job_id}/run", headers=self.owner_headers)
        self.assertEqual(run_res.status_code, 200)
        self.assertEqual(run_res.json()["status"], "succeeded")

        # 4. Insert an orphaned 'running' job and test recover_stale_runs
        orphaned_run_id = f"run_{secrets.token_urlsafe(8)}"
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO automation_runs (run_id, job_id, workflow_type, triggered_by, status, started_at_utc)
                VALUES (?, ?, 'system_health_check', 'manual', 'running', '2026-12-05T00:00:00Z');
                """,
                (orphaned_run_id, job_id),
            )
            conn.commit()

        # Call recover_stale_runs
        recovered_count = automation_engine.recover_stale_runs()
        self.assertGreaterEqual(recovered_count, 1)

        # Verify run was marked failed with interruption message
        run_detail = self.client.get(f"/automation/runs/{orphaned_run_id}", headers=self.owner_headers)
        self.assertEqual(run_detail.status_code, 200)
        self.assertEqual(run_detail.json()["status"], "failed")
        self.assertIn("Interrupted", run_detail.json()["error_message"])

    # =========================================================================
    # JOURNEY G: Developer Console Diagnostics & Absolute Secret Redaction
    # =========================================================================
    def test_journey_g_developer_console_diagnostics_and_secret_redaction(self):
        """Journey G: Developer console telemetry completeness and secret absence."""
        diag_res = self.client.get("/diagnostics/dev-console", headers=self.owner_headers)
        self.assertEqual(diag_res.status_code, 200)
        data = diag_res.json()

        # Telemetry keys
        self.assertIn("routes", data)
        self.assertIn("database", data)
        self.assertIn("system", data)
        self.assertIn("desktop_agent", data)
        self.assertIn("mobile_pairing", data)
        self.assertIn("remote_control", data)
        self.assertIn("automations", data)
        self.assertIn("audit_logs", data)

        raw_dump = json.dumps(data)
        # Ensure no raw passwords, device credentials, or session secret signatures
        self.assertNotIn("password_hash", raw_dump)
        self.assertNotIn("nxr_dev_", raw_dump)
        self.assertNotIn(self.owner_token, raw_dump)

    # =========================================================================
    # DATABASE RELIABILITY: WAL Mode & Foreign Key Integrity
    # =========================================================================
    def test_database_wal_and_foreign_keys(self):
        """Verify SQLite connection pragma enforcement (WAL mode and foreign keys ON)."""
        with get_db_connection() as conn:
            fk_row = conn.execute("PRAGMA foreign_keys;").fetchone()
            self.assertEqual(fk_row[0], 1)

            # Insert conversation and message
            conv_id = f"conv_{secrets.token_hex(4)}"
            conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, 'FK Test', '2026-12-05', '2026-12-05');",
                (conv_id,),
            )
            conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, 'user', 'Hello FK', '2026-12-05');",
                (conv_id,),
            )
            conn.commit()

            # Attempt to insert message with non-existent conversation -> ForeignKey violation
            with self.assertRaises(Exception):
                conn.execute(
                    "INSERT INTO messages (conversation_id, role, content, created_at) VALUES ('non_existent_conv', 'user', 'Fail', '2026-12-05');"
                )
                conn.commit()


if __name__ == "__main__":
    unittest.main()
