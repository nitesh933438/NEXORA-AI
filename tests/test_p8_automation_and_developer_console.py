"""
Phase 8 Comprehensive Integration & Security Test Suite:
Automation Engine, Developer Console Diagnostics & Hardened Remote Control Consent Challenges.

Strict safety constraints:
- Uses an isolated temporary SQLite database, workspace, and log directory.
- Never touches production databases, logs, secrets, or backups.
- Fully verifies real workflow execution, replay prevention (409), and token redaction.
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

# Isolate environment BEFORE importing NEXORA backend modules
_TMP_DIR = tempfile.TemporaryDirectory(prefix="nexora_p8_tests_")
_TMP_ROOT = Path(_TMP_DIR.name)
_TEST_DB_PATH = _TMP_ROOT / "test_p8_nexora.db"
_TEST_WORKSPACE = _TMP_ROOT / "workspace"
_TEST_WORKSPACE.mkdir(parents=True, exist_ok=True)
_TEST_LOGS = _TMP_ROOT / "logs"
_TEST_LOGS.mkdir(parents=True, exist_ok=True)

os.environ["NEXORA_DB_PATH"] = str(_TEST_DB_PATH)
os.environ["NEXORA_WORKSPACE_ROOT"] = str(_TEST_WORKSPACE)
os.environ["NEXORA_LOG_DIR"] = str(_TEST_LOGS)
os.environ["NEXORA_SECRET"] = "p8-test-signing-secret-0123456789abcdef"
os.environ["NEXORA_PAIRING_SECRET"] = "p8-test-pairing-secret-0123456789abcdef"
os.environ.pop("NEXORA_AGENT_TOKEN", None)

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from fastapi.testclient import TestClient  # noqa: E402
    import app.main as main_mod  # noqa: E402
    HAS_FASTAPI = True
except (ImportError, NameError):
    TestClient = None
    main_mod = None
    HAS_FASTAPI = False

from app.automation_engine import (  # noqa: E402
    automation_engine,
    init_automation_schema,
    seed_default_automations_if_empty,
)
from app.database import get_db_connection, init_db  # noqa: E402
from app.mobile_pairing import (  # noqa: E402
    init_mobile_companion_schema,
)
from app.remote_control import (  # noqa: E402
    init_remote_control_schema,
    remote_session_manager,
)
from app.security.auth import (  # noqa: E402
    PermissionScope,
    init_security_schema,
    issue_session_token,
)


@unittest.skipIf(not HAS_FASTAPI, "FastAPI / TestClient not installed in local environment")
class TestPhase8AutomationAndDevConsole(unittest.TestCase):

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
        remote_session_manager.reset_for_tests()
        automation_engine.reset_for_tests()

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
            client_label="p8-test-owner",
        )
        self.owner_token = sess["token"]
        self.owner_headers = {
            "Authorization": f"Bearer {self.owner_token}",
            "Content-Type": "application/json",
        }

    # =========================================================================
    # PART 1: PHASE 7 HARDENED REMOTE CONTROL CONSENT CHALLENGE
    # =========================================================================

    def _pair_mobile_device(self, name: str = "Test Phone") -> dict:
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

    def _create_paired_device_and_remote_session(self) -> tuple[str, str]:
        """Helper to create an active paired device and screen sharing session."""
        dev = self._pair_mobile_device()
        dev_id = dev["device_id"]

        start_res = self.client.post(
            "/remote/sessions",
            headers=self.owner_headers,
            json={
                "device_id": dev_id,
                "screen_width": 1920,
                "screen_height": 1080,
                "ttl_seconds": 300,
            },
        )
        self.assertEqual(start_res.status_code, 201, start_res.text)
        session_id = start_res.json()["session_id"]
        return dev_id, session_id

    def test_01_consent_challenge_generation_and_binding(self):
        """Requesting POST /remote/sessions/{id}/remote-control/challenge binds challenge to session and device."""
        dev_id, sid = self._create_paired_device_and_remote_session()

        res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/challenge",
            headers=self.owner_headers,
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertTrue(data["challenge_id"].startswith("rch_"))
        self.assertEqual(data["session_id"], sid)
        self.assertEqual(data["device_id"], dev_id)
        self.assertEqual(data["expires_in_seconds"], 60)
        self.assertIn("OS keyboard text injection", data["os_focus_notice"])

    def test_02_consent_challenge_single_use_and_replay_rejection_409(self):
        """Enabling remote control with a challenge redeems it; replay of the same challenge is rejected with 409."""
        dev_id, sid = self._create_paired_device_and_remote_session()

        # Step 1: Issue challenge
        chal_res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/challenge",
            headers=self.owner_headers,
        )
        self.assertEqual(chal_res.status_code, 200)
        cid = chal_res.json()["challenge_id"]

        # Step 2: Redeem challenge
        enable_res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.owner_headers,
            json={
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "challenge_id": cid,
                "allow_mouse": True,
                "allow_keyboard": True,
            },
        )
        self.assertEqual(enable_res.status_code, 200, enable_res.text)
        self.assertTrue(enable_res.json()["remote_control_enabled"])

        # Step 3: Replay same challenge -> Must be rejected with HTTP 409 Conflict
        replay_res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.owner_headers,
            json={
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "challenge_id": cid,
                "allow_mouse": True,
                "allow_keyboard": True,
            },
        )
        self.assertEqual(replay_res.status_code, 409, replay_res.text)
        self.assertIn("already been used", replay_res.json()["detail"])

    def test_03_invalid_or_mismatched_challenge_rejected_400(self):
        """Providing an invalid challenge_id returns 400 Bad Request."""
        _, sid = self._create_paired_device_and_remote_session()

        bad_res = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.owner_headers,
            json={
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "challenge_id": "rch_fake_nonexistent_challenge_token",
                "allow_mouse": True,
                "allow_keyboard": True,
            },
        )
        self.assertEqual(bad_res.status_code, 400)
        self.assertIn("Invalid or unknown", bad_res.json()["detail"])

    # =========================================================================
    # PART 2: AUTOMATION ENGINE CRUD & REAL WORKFLOWS
    # =========================================================================

    def test_04_default_automations_seeded_and_listed(self):
        """Default automations are seeded into database and returned via GET /automation/jobs."""
        res = self.client.get("/automation/jobs", headers=self.owner_headers)
        self.assertEqual(res.status_code, 200, res.text)
        jobs = res.json()["jobs"]
        self.assertGreaterEqual(len(jobs), 4)

        workflow_types = {j["workflow_type"] for j in jobs}
        self.assertIn("daily_briefing", workflow_types)
        self.assertIn("system_health_check", workflow_types)
        self.assertIn("task_followup", workflow_types)
        self.assertIn("memory_digest", workflow_types)

    def test_05_create_update_and_delete_automation_job(self):
        """Complete CRUD lifecycle for user-created automation job."""
        # 1. Create
        create_res = self.client.post(
            "/automation/jobs",
            headers=self.owner_headers,
            json={
                "name": "Custom Health Monitor",
                "description": "Periodically probes system health.",
                "workflow_type": "system_health_check",
                "schedule_interval_minutes": 30,
                "enabled": True,
                "requires_approval": False,
            },
        )
        self.assertEqual(create_res.status_code, 200, create_res.text)
        created = create_res.json()
        job_id = created["job_id"]
        self.assertEqual(created["name"], "Custom Health Monitor")
        self.assertEqual(created["schedule_interval_minutes"], 30)

        # 2. Update
        update_res = self.client.patch(
            f"/automation/jobs/{job_id}",
            headers=self.owner_headers,
            json={
                "name": "Updated Health Monitor",
                "schedule_interval_minutes": 45,
                "requires_approval": True,
            },
        )
        self.assertEqual(update_res.status_code, 200, update_res.text)
        updated = update_res.json()
        self.assertEqual(updated["name"], "Updated Health Monitor")
        self.assertEqual(updated["schedule_interval_minutes"], 45)
        self.assertTrue(updated["requires_approval"])

        # 3. Delete
        del_res = self.client.delete(f"/automation/jobs/{job_id}", headers=self.owner_headers)
        self.assertEqual(del_res.status_code, 200, del_res.text)

        # Verify not found
        get_res = self.client.get(f"/automation/jobs/{job_id}", headers=self.owner_headers)
        self.assertEqual(get_res.status_code, 404)

    def test_06_real_workflow_execution_system_health_check(self):
        """Executing 'system_health_check' workflow dispatches real SQLite check and records run."""
        run_res = self.client.post(
            "/automation/jobs/auto_health_check/run",
            headers=self.owner_headers,
            json={"triggered_by": "manual"},
        )
        self.assertEqual(run_res.status_code, 200, run_res.text)
        run_data = run_res.json()
        self.assertEqual(run_data["status"], "succeeded")
        self.assertIn("System health verified", run_data["output_summary"])
        self.assertTrue(run_data["output_details"]["database_integrity"])
        self.assertGreaterEqual(run_data["duration_ms"], 0)

        # Verify run appears in historical logs
        hist_res = self.client.get("/automation/runs?job_id=auto_health_check", headers=self.owner_headers)
        self.assertEqual(hist_res.status_code, 200)
        runs = hist_res.json()["runs"]
        self.assertTrue(any(r["run_id"] == run_data["run_id"] for r in runs))

    def test_07_real_workflow_execution_daily_briefing(self):
        """Executing 'daily_briefing' workflow dispatches intelligence briefing generator."""
        run_res = self.client.post(
            "/automation/jobs/auto_briefing/run",
            headers=self.owner_headers,
            json={"triggered_by": "manual"},
        )
        self.assertEqual(run_res.status_code, 200, run_res.text)
        run_data = run_res.json()
        self.assertEqual(run_data["status"], "succeeded")
        self.assertIn("priorities_count", run_data["output_details"])

    def test_08_approval_required_guard_rejects_unconfirmed_run_400(self):
        """Jobs with requires_approval=True reject client booleans alone and require a server-issued approval_id."""
        # 'auto_workspace_sync' requires approval by default
        run_res = self.client.post(
            "/automation/jobs/auto_workspace_sync/run",
            headers=self.owner_headers,
            json={"approval_confirmed": False},
        )
        self.assertEqual(run_res.status_code, 400, run_res.text)
        self.assertIn("approval", run_res.json()["detail"].lower())

        # Client boolean alone (without server-issued approval_id) must ALSO be rejected
        spoof_res = self.client.post(
            "/automation/jobs/auto_workspace_sync/run",
            headers=self.owner_headers,
            json={"approval_confirmed": True},
        )
        self.assertEqual(spoof_res.status_code, 400, spoof_res.text)

        # Request server-issued parameter-bound approval, explicitly approve it, then run with approval_id
        req_apr = self.client.post(
            "/automation/jobs/auto_workspace_sync/request-approval",
            headers=self.owner_headers,
        )
        self.assertEqual(req_apr.status_code, 201, req_apr.text)
        apr = req_apr.json()

        approve_res = self.client.post(
            f"/automation/approvals/{apr['approval_id']}/approve",
            headers=self.owner_headers,
            json={"expected_params_hash": apr["params_hash"]},
        )
        self.assertEqual(approve_res.status_code, 200, approve_res.text)

        confirmed_res = self.client.post(
            "/automation/jobs/auto_workspace_sync/run",
            headers=self.owner_headers,
            json={"approval_id": apr["approval_id"], "expected_params_hash": apr["params_hash"]},
        )
        self.assertEqual(confirmed_res.status_code, 200, confirmed_res.text)
        self.assertEqual(confirmed_res.json()["status"], "succeeded")

    def test_09_run_cancellation(self):
        """Cancelling a run marks it as cancelled and records audit event."""
        # Create a run in running state
        run_id = f"run_{secrets.token_urlsafe(8)}"
        with get_db_connection() as conn:
            conn.execute(
                """
                INSERT INTO automation_runs (run_id, job_id, workflow_type, triggered_by, status, started_at_utc)
                VALUES (?, 'auto_health_check', 'system_health_check', 'test', 'running', '2026-12-05T00:00:00Z');
                """,
                (run_id,),
            )
            conn.commit()

        cancel_res = self.client.post(f"/automation/runs/{run_id}/cancel", headers=self.owner_headers)
        self.assertEqual(cancel_res.status_code, 200, cancel_res.text)
        self.assertTrue(cancel_res.json()["cancelled"])

        # Verify DB status updated
        with get_db_connection() as conn:
            row = conn.execute("SELECT status FROM automation_runs WHERE run_id = ?", (run_id,)).fetchone()
            self.assertEqual(row[0], "cancelled")

    # =========================================================================
    # PART 3: DEVELOPER CONSOLE TELEMETRY & SECRET REDACTION
    # =========================================================================

    def test_10_dev_console_diagnostics_completeness(self):
        """GET /diagnostics/dev-console returns comprehensive, secret-free diagnostics."""
        res = self.client.get("/diagnostics/dev-console?probe_local_agent=false", headers=self.owner_headers)
        self.assertEqual(res.status_code, 200, res.text)
        payload = res.json()

        # Check top-level sections
        self.assertIn("health", payload)
        self.assertIn("system", payload)
        self.assertIn("database", payload)
        self.assertIn("desktop_agent", payload)
        self.assertIn("mobile_pairing", payload)
        self.assertIn("remote_control", payload)
        self.assertIn("automations", payload)
        self.assertIn("routes", payload)
        self.assertIn("audit_logs", payload)

        # Check database table list is present
        tables = payload["database"].get("tables", [])
        self.assertIsInstance(tables, list)
        table_names = {t["name"] for t in tables}
        self.assertIn("automation_jobs", table_names)
        self.assertIn("automation_runs", table_names)
        self.assertIn("remote_sessions", table_names)
        self.assertIn("paired_devices", table_names)

        # Check routes registry includes /automation and /diagnostics
        endpoints = [e["path"] for e in payload["routes"].get("endpoints", [])]
        self.assertIn("/automation/jobs", endpoints)
        self.assertIn("/diagnostics/dev-console", endpoints)

    def test_11_dev_console_secret_redaction(self):
        """Ensure no raw tokens, passwords, HMAC keys, or secrets are exposed in diagnostics."""
        res = self.client.get("/diagnostics/dev-console", headers=self.owner_headers)
        self.assertEqual(res.status_code, 200)
        raw_text = res.text

        # Ensure no private secret constants or raw token patterns are leaked
        for forbidden in ["p8-test-signing-secret", "p8-test-pairing-secret", "capability_secret"]:
            self.assertNotIn(forbidden, raw_text)


if __name__ == "__main__":
    unittest.main()
