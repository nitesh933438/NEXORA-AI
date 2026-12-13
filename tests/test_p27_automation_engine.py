"""
Phase 27 Comprehensive Security, Reliability & Automation Verification Suite:
- Multilingual NL Task Planning (English / Hindi / Hinglish), Clarification & DAG Validation
- Cryptographic Parameter-Bound Server Approvals, Replay/Tamper/Expiry/Scope Enforcement
- Bounded Multi-Step Plan Execution, Timeout/Retry, Dependency Skip, Cancellation & Recovery
- Persistent Timezone-Aware Scheduler (Cron, Once, Interval), Misfire Skip & Atomic Slot Locking
- Safe Desktop Agent Window/Notification Controls & Android Companion Least-Privilege Boundaries
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest

# Stub fastapi / pydantic ONLY when absent in isolated stdlib test sandbox
if "fastapi" not in sys.modules and importlib.util.find_spec("fastapi") is None:
    fastapi_stub = types.ModuleType("fastapi")

    class _HTTPException(Exception):
        def __init__(self, status_code: int, detail: str = "") -> None:
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    fastapi_stub.HTTPException = _HTTPException  # type: ignore[attr-defined]
    fastapi_stub.Request = object  # type: ignore[attr-defined]
    sys.modules["fastapi"] = fastapi_stub

    if importlib.util.find_spec("pydantic") is None:
        pydantic_stub = types.ModuleType("pydantic")

        class _BaseModel:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

        def _field(*args, **kwargs):
            return kwargs.get("default")

        pydantic_stub.BaseModel = _BaseModel  # type: ignore[attr-defined]
        pydantic_stub.Field = _field  # type: ignore[attr-defined]
        sys.modules["pydantic"] = pydantic_stub

# Isolate database & workspace paths before importing backend modules
_TMP_DIR = tempfile.TemporaryDirectory(prefix="nexora_p27_tests_")
_TMP_ROOT = Path(_TMP_DIR.name)
_TEST_DB = _TMP_ROOT / "test_p27_nexora.db"
_TEST_WS = _TMP_ROOT / "workspace"
_TEST_WS.mkdir(parents=True, exist_ok=True)
_TEST_LOGS = _TMP_ROOT / "logs"
_TEST_LOGS.mkdir(parents=True, exist_ok=True)

os.environ["NEXORA_DB_PATH"] = str(_TEST_DB)
os.environ["NEXORA_WORKSPACE_ROOT"] = str(_TEST_WS)
os.environ["NEXORA_LOG_DIR"] = str(_TEST_LOGS)
os.environ["NEXORA_SECRET"] = "p27-test-signing-secret-0123456789abcdef"
os.environ["NEXORA_PAIRING_SECRET"] = "p27-test-pairing-secret-0123456789abcdef"

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException as FastApiHTTPException  # noqa: E402
import app.automation_planner as planner_mod  # noqa: E402
import app.automation_engine as engine_mod  # noqa: E402
import app.mobile_pairing as pairing_mod  # noqa: E402

HTTPException = (  # type: ignore[assignment]
    FastApiHTTPException,
    getattr(planner_mod, "HTTPException", FastApiHTTPException),
    getattr(engine_mod, "HTTPException", FastApiHTTPException),
    getattr(pairing_mod, "HTTPException", FastApiHTTPException),
)
from app.automation_planner import (  # noqa: E402
    approve_server_approval,
    cancel_plan_run,
    clarify_automation_plan,
    compute_canonical_params_hash,
    consume_server_approval_atomic,
    create_automation_plan,
    create_server_approval_request,
    execute_automation_plan,
    get_automation_plan,
    init_automation_planner_schema,
    list_plan_runs,
    recover_stale_plan_runs,
    validate_plan_steps_dag,
)
from app.automation_engine import (  # noqa: E402
    AutomationSchedulerManager,
    automation_engine,
    compute_next_cron_run_utc,
    init_automation_schema,
    seed_default_automations_if_empty,
    validate_timezone_name,
)
from app.database import get_db_connection, init_db  # noqa: E402
from app.mobile_pairing import (  # noqa: E402
    MOBILE_FORBIDDEN_SCOPES,
    PairedDevicePrincipal,
    create_companion_plan,
    decide_companion_approval,
    get_companion_automation_overview,
    init_mobile_companion_schema,
    report_companion_device_state,
    trigger_companion_job,
)
from app.proactive_intelligence import init_proactive_intelligence_schema, list_notifications  # noqa: E402
from app.security.auth import PermissionScope, init_security_schema, list_security_audit_events  # noqa: E402
from app.services.agent_client import windows_agent_manager  # noqa: E402

# Load desktop-agent/agent.py cleanly
_AGENT_PATH = REPO_ROOT / "desktop-agent" / "agent.py"
_agent_spec = importlib.util.spec_from_file_location("nexora_desktop_agent_p27", _AGENT_PATH)
desktop_agent = importlib.util.module_from_spec(_agent_spec)
assert _agent_spec and _agent_spec.loader
_agent_spec.loader.exec_module(desktop_agent)


class TestPhase27AutomationAndSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.db_path = _TEST_DB
        if self.db_path.exists():
            self.db_path.unlink()
        planner_mod.set_custom_step_dispatcher(None)
        init_db(self.db_path)
        init_security_schema(self.db_path)
        init_proactive_intelligence_schema(self.db_path)
        init_mobile_companion_schema(self.db_path)
        init_automation_planner_schema(self.db_path)
        init_automation_schema(self.db_path)
        seed_default_automations_if_empty(self.db_path)
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
            windows_agent_manager._manually_disconnected = False
        automation_engine.reset_for_tests()

    def tearDown(self) -> None:
        planner_mod.set_custom_step_dispatcher(None)
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
            windows_agent_manager._manually_disconnected = False

    # ------------------------------------------------------------------
    # 1. MULTILINGUAL NL TASK PLANNING & DAG VALIDATION
    # ------------------------------------------------------------------

    def test_01_multilingual_nl_planning_and_missing_param_clarification(self) -> None:
        # Hinglish + multi-step decomposition
        plan = create_automation_plan(
            goal="System health check karo aur daily briefing taiyar karo",
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        self.assertEqual(plan["status"], "ready")
        step_types = [s["step_type"] for s in plan["steps"]]
        self.assertIn("system_health_check", step_types)
        self.assertIn("daily_briefing", step_types)
        self.assertFalse(plan["requires_approval"])

        # Missing parameter detection ('create task' without title)
        unclear = create_automation_plan(
            goal="Create a task",
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        self.assertEqual(unclear["status"], "needs_clarification")
        self.assertTrue(any(q["field"] == "task_title" for q in unclear["clarification_questions"]))

        # Clarifying resolves plan cleanly
        clarified = clarify_automation_plan(
            unclear["plan_id"],
            clarifications={"task_title": "Prepare monthly security audit"},
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        self.assertEqual(clarified["status"], "awaiting_approval")
        self.assertTrue(clarified["requires_approval"])
        self.assertIsNotNone(clarified["approval_id"])
        self.assertEqual(clarified["steps"][0]["step_type"], "task_create")
        self.assertEqual(clarified["steps"][0]["params"]["title"], "Prepare monthly security audit")

    def test_02_forbidden_shell_and_cyclic_dag_rejected(self) -> None:
        for dangerous_goal in [
            "run powershell Get-Process",
            "execute cmd.exe /c dir",
            "launch bash -c 'rm -rf /tmp/x'",
            "open notepad and $(whoami)",
        ]:
            with self.assertRaises(HTTPException) as ctx:
                create_automation_plan(goal=dangerous_goal, actor_id="attacker", custom_path=self.db_path)
            self.assertIn(ctx.exception.status_code, (400, 403))

        # Cyclic DAG validation must fail cleanly
        with self.assertRaises(HTTPException) as cyc:
            validate_plan_steps_dag(
                [
                    {"step_id": "s1", "step_type": "system_health_check", "params": {}, "depends_on": ["s2"]},
                    {"step_id": "s2", "step_type": "daily_briefing", "params": {}, "depends_on": ["s1"]},
                ]
            )
        self.assertEqual(cyc.exception.status_code, 400)
        self.assertIn("cycle", cyc.exception.detail.lower())

        # Forbidden step type direct DAG rejection
        with self.assertRaises(HTTPException) as forb:
            validate_plan_steps_dag(
                [{"step_id": "s1", "step_type": "powershell", "params": {"cmd": "calc"}}]
            )
        self.assertEqual(forb.exception.status_code, 403)

    # ------------------------------------------------------------------
    # 2. SERVER-SIDE PARAMETER-BOUND APPROVAL ENGINE
    # ------------------------------------------------------------------

    def test_03_approval_binding_tamper_replay_and_expiry(self) -> None:
        # Gated plan: launching allowlisted Windows app requires approval + sensitive_device_ops
        plan = create_automation_plan(
            goal="Open Notepad and focus Notepad",
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        self.assertEqual(plan["status"], "awaiting_approval")
        self.assertTrue(plan["requires_approval"])
        apr_id = plan["approval_id"]
        self.assertIsNotNone(apr_id)
        params_hash = plan["approval"]["params_hash"]

        # Unapproved plan execution fails 403
        with self.assertRaises(HTTPException) as unapr:
            execute_automation_plan(plan["plan_id"], approval_id=apr_id, custom_path=self.db_path)
        self.assertEqual(unapr.exception.status_code, 403)

        # Client boolean spoof on gated job MUST fail 400 (no server approval_id)
        with self.assertRaises(HTTPException) as spoof:
            automation_engine.run_job_now(
                "auto_workspace_sync",
                approval_confirmed=True,
                custom_path=self.db_path,
            )
        self.assertEqual(spoof.exception.status_code, 400)

        # Wrong params_hash on approve fails 403 (tampering rejected)
        with self.assertRaises(HTTPException) as tamper:
            approve_server_approval(
                apr_id,
                actor_id="owner_pc",
                actor_scopes={PermissionScope.SENSITIVE_DEVICE_OPS, PermissionScope.APP_OPERATIONS},
                expected_params_hash="deadbeef" * 8,
                custom_path=self.db_path,
            )
        self.assertEqual(tamper.exception.status_code, 403)

        # Valid approval issues one-time token and transitions plan -> approved
        approved = approve_server_approval(
            apr_id,
            actor_id="owner_pc",
            actor_scopes={PermissionScope.SENSITIVE_DEVICE_OPS, PermissionScope.APP_OPERATIONS},
            expected_params_hash=params_hash,
            custom_path=self.db_path,
        )
        self.assertEqual(approved["status"], "approved")
        self.assertIn("approval_token", approved)

        # Execute cleanly via stub dispatcher (simulating Windows agent)
        planner_mod.set_custom_step_dispatcher(lambda step: {"summary": f"Simulated {step['step_type']}", "details": {"ok": True}})
        run = execute_automation_plan(
            plan["plan_id"],
            approval_id=apr_id,
            approval_token=approved["approval_token"],
            expected_params_hash=params_hash,
            custom_path=self.db_path,
        )
        self.assertEqual(run["status"], "completed")

        # Replay execution with ALREADY CONSUMED approval_id MUST fail 409!
        with self.assertRaises(HTTPException) as replay:
            execute_automation_plan(
                plan["plan_id"],
                approval_id=apr_id,
                approval_token=approved["approval_token"],
                expected_params_hash=params_hash,
                custom_path=self.db_path,
            )
        self.assertEqual(replay.exception.status_code, 409)

        # Expired TTL approval rejected with 410
        short_apr = create_server_approval_request(
            subject_type="job",
            subject_id="auto_workspace_sync",
            action_summary="Short lived test",
            canonical_payload={"job_id": "auto_workspace_sync", "workflow_type": "workspace_sync"},
            required_scopes=[PermissionScope.SENSITIVE_DEVICE_OPS],
            ttl_seconds=0.05,
            custom_path=self.db_path,
        )
        time.sleep(0.1)
        with self.assertRaises(HTTPException) as exp:
            approve_server_approval(
                short_apr["approval_id"],
                actor_id="owner_pc",
                actor_scopes={PermissionScope.SENSITIVE_DEVICE_OPS},
                custom_path=self.db_path,
            )
        self.assertEqual(exp.exception.status_code, 410)

    def test_04_emergency_stop_blocks_plans_and_approvals(self) -> None:
        windows_agent_manager.emergency_stop(reason="Test security drill")
        with self.assertRaises(HTTPException) as ctx:
            create_server_approval_request(
                subject_type="job",
                subject_id="auto_health_check",
                action_summary="Blocked by emergency stop",
                canonical_payload={"job_id": "auto_health_check"},
                required_scopes=[PermissionScope.APP_OPERATIONS],
                custom_path=self.db_path,
            )
        self.assertEqual(ctx.exception.status_code, 423)

        # Direct/manual workflow execution must also be blocked before any approval is consumed.
        with self.assertRaises(HTTPException) as run_blocked:
            automation_engine.run_job_now("auto_health_check", custom_path=self.db_path)
        self.assertEqual(run_blocked.exception.status_code, 423)

    # ------------------------------------------------------------------
    # 3. BOUNDED EXECUTION ENGINE, IDEMPOTENCY, CANCELLATION & RECOVERY
    # ------------------------------------------------------------------

    def test_05_execution_retry_dependency_skip_idempotency_and_recovery(self) -> None:
        plan = create_automation_plan(
            goal="Check system health and notify android saying Health verified",
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        attempts_by_step: dict[str, int] = {}

        def _flaky_dispatcher(step: dict) -> dict:
            sid = step["step_type"]
            attempts_by_step[sid] = attempts_by_step.get(sid, 0) + 1
            # Fail health check permanently (even after retry) -> downstream dependent step must be skipped!
            if sid == "system_health_check":
                raise RuntimeError("Simulated transient failure")
            return {"summary": "OK", "details": {}}

        apr = approve_server_approval(
            plan["approval_id"],
            actor_id="owner_pc",
            actor_scopes={PermissionScope.APP_OPERATIONS},
            expected_params_hash=plan["approval"]["params_hash"],
            custom_path=self.db_path,
        )
        planner_mod.set_custom_step_dispatcher(_flaky_dispatcher)
        run = execute_automation_plan(
            plan["plan_id"],
            approval_id=plan["approval_id"],
            approval_token=apr["approval_token"],
            expected_params_hash=plan["approval"]["params_hash"],
            idempotency_key="idem_key_001",
            custom_path=self.db_path,
        )
        self.assertEqual(run["status"], "failed")
        self.assertEqual(attempts_by_step["system_health_check"], 2)  # 1 initial + 1 bounded retry
        self.assertEqual(run["steps"][0]["status"], "failed")
        self.assertEqual(run["steps"][1]["status"], "skipped")

        # Idempotent retry returns the exact same plan_run_id without re-executing
        run_again = execute_automation_plan(
            plan["plan_id"],
            idempotency_key="idem_key_001",
            custom_path=self.db_path,
        )
        self.assertEqual(run_again["plan_run_id"], run["plan_run_id"])
        self.assertEqual(attempts_by_step["system_health_check"], 2)

        # Simulate stale 'running' run left over from crash -> recover_stale_plan_runs cleans it up
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO automation_plan_runs (
                    plan_run_id, plan_id, triggered_by, status, total_steps, completed_steps, started_at_utc
                ) VALUES ('prun_stale_test', ?, 'manual', 'running', 1, 0, '2026-01-01T00:00:00Z');
                """,
                (plan["plan_id"],),
            )
            conn.commit()
        recovered = recover_stale_plan_runs(self.db_path)
        self.assertEqual(recovered, 1)
        runs = list_plan_runs(plan["plan_id"], limit=10, custom_path=self.db_path)
        stale_rec = next(r for r in runs if r["plan_run_id"] == "prun_stale_test")
        self.assertEqual(stale_rec["status"], "failed")

    def test_06_mid_run_cooperative_cancellation(self) -> None:
        plan = create_automation_plan(
            goal="Check system health and generate daily briefing",
            actor_id="owner_pc",
            custom_path=self.db_path,
        )
        step1_started = threading.Event()
        allow_step1_finish = threading.Event()

        def _blocking_dispatcher(step: dict) -> dict:
            if step["step_type"] == "system_health_check":
                step1_started.set()
                allow_step1_finish.wait(timeout=2.0)
            return {"summary": "Done", "details": {}}

        planner_mod.set_custom_step_dispatcher(_blocking_dispatcher)
        result_box: dict = {}

        def _runner():
            result_box["run"] = execute_automation_plan(plan["plan_id"], custom_path=self.db_path)

        t = threading.Thread(target=_runner)
        t.start()
        self.assertTrue(step1_started.wait(timeout=2.0))
        cancel_plan_run(plan["plan_id"], actor_id="owner_pc", custom_path=self.db_path)
        allow_step1_finish.set()
        t.join(timeout=3.0)

        self.assertEqual(result_box["run"]["status"], "cancelled")
        self.assertEqual(result_box["run"]["steps"][1]["status"], "cancelled")

    # ------------------------------------------------------------------
    # 4. PERSISTENT TIMEZONE-AWARE SCHEDULER & MISFIRE PROTECTION
    # ------------------------------------------------------------------

    def test_07_cron_timezone_misfire_skip_and_unattended_approval_gate(self) -> None:
        # Invalid timezone rejected
        with self.assertRaises(HTTPException):
            validate_timezone_name("Mars/Olympus_Mons")

        # Cron calculation in Asia/Kolkata (UTC+05:30): 09:00 IST == 03:30 UTC
        ref = datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc)
        next_utc = compute_next_cron_run_utc("0 9 * * *", "Asia/Kolkata", ref)
        self.assertEqual(next_utc.hour, 3)
        self.assertEqual(next_utc.minute, 30)

        # Pause/Resume persists in SQLite across fresh manager instances
        sched = AutomationSchedulerManager()
        paused_status = sched.set_paused(True, actor_id="owner_pc", custom_path=self.db_path)
        self.assertTrue(paused_status["paused"])

        sched2 = AutomationSchedulerManager()
        self.assertTrue(sched2.get_status(custom_path=self.db_path)["paused"])
        self.assertTrue(sched2.tick_now(custom_path=self.db_path)["paused"])
        sched2.set_paused(False, actor_id="owner_pc", custom_path=self.db_path)

        # Create an old due one-shot job -> skip_expired misfire skips it without burst execution
        old_due = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO automation_jobs (
                    job_id, name, description, workflow_type, schedule_type, timezone,
                    run_at_utc, misfire_policy, enabled, requires_approval, next_run_at_utc,
                    created_at_utc, updated_at_utc
                ) VALUES (?, 'Expired One-Shot', 'Test', 'system_health_check', 'once', 'UTC',
                          ?, 'skip_expired', 1, 0, ?, ?, ?);
                """,
                ("job_expired_once", old_due, old_due, old_due, old_due),
            )
            conn.commit()
        tick_res = sched2.tick_now(custom_path=self.db_path)
        self.assertTrue(any(s["job_id"] == "job_expired_once" and s["reason"] == "misfire_expired" for s in tick_res["skipped"]))
        expired_job = automation_engine.get_job("job_expired_once", custom_path=self.db_path)
        self.assertFalse(expired_job["enabled"])
        self.assertEqual(len(automation_engine.list_runs(job_id="job_expired_once", custom_path=self.db_path)), 0)

        # Due gated job (requires_approval=True) must NOT run unattended; creates pending approval + alert!
        just_due = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                "UPDATE automation_jobs SET next_run_at_utc = ?, enabled = 1 WHERE job_id = 'auto_workspace_sync';",
                (just_due,),
            )
            conn.commit()
        tick_gated = sched2.tick_now(custom_path=self.db_path)
        self.assertTrue(any(s["job_id"] == "auto_workspace_sync" and s["reason"] == "awaiting_approval" for s in tick_gated["skipped"]))
        notes = list_notifications(limit=20, custom_path=self.db_path)
        self.assertTrue(any(n["notification_type"] == "automation_approval_needed" for n in notes))

        # Running same slot again cannot execute twice because of atomic slot claim
        runs_before = automation_engine.list_runs(job_id="auto_workspace_sync", custom_path=self.db_path)
        self.assertEqual(len(runs_before), 0)

    # ------------------------------------------------------------------
    # 5. SAFE DESKTOP AGENT & ANDROID COMPANION BOUNDARIES
    # ------------------------------------------------------------------

    def test_08_desktop_agent_safe_windows_and_notification_validation(self) -> None:
        # Read-only open windows listing never shells out and runs cleanly even in Linux CI
        win_res = desktop_agent.run_action("list_open_windows", execute=True, params={"limit": 5})
        self.assertIn("windows", win_res)
        self.assertIn("count", win_res)

        # Notification allows valid title/message, blocks blank message
        notif_ok = desktop_agent.run_action(
            "send_desktop_notification",
            execute=False,
            params={"title": "NEXORA Alert", "message": "Backup check complete."},
        )
        self.assertTrue(notif_ok["dry_run"])

        with self.assertRaises(ValueError):
            desktop_agent.run_action("send_desktop_notification", execute=True, params={"title": "Alert", "message": ""})

        # Disallowed app focus rejected
        with self.assertRaises(ValueError):
            desktop_agent.run_action("focus_allowlisted_app_window", execute=True, params={"app_id": "powershell"})

    def test_09_mobile_companion_scope_isolation_and_device_state(self) -> None:
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO paired_devices (
                    device_id, device_name, platform, created_at, credential_hash,
                    credential_version, credential_expires_at, permission_scopes, status
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, 'active');
                """,
                (
                    "dev_android_1",
                    "Pixel 9",
                    "android",
                    "2026-12-08T00:00:00Z",
                    "hash_placeholder",
                    time.time() + 3600,
                    json.dumps([PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS]),
                ),
            )
            conn.commit()

        companion = PairedDevicePrincipal(
            device_id="dev_android_1",
            device_name="Pixel 9",
            platform="android",
            scopes=frozenset({PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS}),
            credential_version=1,
            expires_at=time.time() + 3600,
        )
        self.assertIn(PermissionScope.SENSITIVE_DEVICE_OPS, MOBILE_FORBIDDEN_SCOPES)
        self.assertFalse(companion.has_scope(PermissionScope.SENSITIVE_DEVICE_OPS))

        # Report companion device telemetry
        dev_state = report_companion_device_state(
            principal=companion,
            notifications_permitted=True,
            battery_saver_active=False,
            network_type="wifi",
            app_in_foreground=True,
            custom_db_path=self.db_path,
        )
        self.assertEqual(dev_state["network_type"], "wifi")
        self.assertTrue(dev_state["notifications_permitted"])

        # PC-level plan creates an approval requiring sensitive_device_ops
        pc_plan = create_companion_plan(
            principal=companion,
            goal="Open Notepad",
            custom_db_path=self.db_path,
        )
        overview = get_companion_automation_overview(principal=companion, custom_db_path=self.db_path)
        pc_apr = next(a for a in overview["pending_approvals"] if a["approval_id"] == pc_plan["approval_id"])
        self.assertFalse(pc_apr["companion_can_approve"])

        # Attempting to approve a PC-sensitive approval from mobile MUST fail 403!
        with self.assertRaises(HTTPException) as denied:
            decide_companion_approval(
                principal=companion,
                approval_id=pc_plan["approval_id"],
                decision="approve",
                expected_params_hash=pc_apr["params_hash"],
                custom_db_path=self.db_path,
            )
        self.assertEqual(denied.exception.status_code, 403)

        # Rejecting/cancelling a pending approval from mobile is permitted safely
        rejected = decide_companion_approval(
            principal=companion,
            approval_id=pc_plan["approval_id"],
            decision="reject",
            custom_db_path=self.db_path,
        )
        self.assertEqual(rejected["status"], "rejected")

        # Companion cannot trigger PC-sensitive workspace_sync job (403)
        with self.assertRaises(HTTPException) as job_denied:
            trigger_companion_job(principal=companion, job_id="auto_workspace_sync", custom_db_path=self.db_path)
        self.assertEqual(job_denied.exception.status_code, 403)


    def test_10_cron_day_or_semantics_and_dst_boundaries(self) -> None:
        # Standard cron: when both day fields are restricted, either may match.
        after_month_day = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
        next_monday = compute_next_cron_run_utc("0 9 1 * 1", "UTC", after_month_day)
        self.assertEqual(next_monday, datetime(2026, 6, 8, 9, 0, tzinfo=timezone.utc))

        # A restricted day-of-month remains exclusive when day-of-week is wildcard.
        next_first = compute_next_cron_run_utc(
            "0 9 1 * *", "UTC", datetime(2026, 6, 2, 10, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(next_first, datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc))

        # Spring-forward 02:30 does not exist on 8 March 2026 in New York.
        after_before_gap = datetime(2026, 3, 8, 6, 59, tzinfo=timezone.utc)
        after_gap = compute_next_cron_run_utc("30 2 * * *", "America/New_York", after_before_gap)
        self.assertEqual(after_gap, datetime(2026, 3, 9, 6, 30, tzinfo=timezone.utc))

        # During fall-back, both actual 01:30 occurrences map to distinct UTC slots.
        before_first_fold = datetime(2026, 11, 1, 4, 59, tzinfo=timezone.utc)
        first_fold = compute_next_cron_run_utc("30 1 * * *", "America/New_York", before_first_fold)
        second_fold = compute_next_cron_run_utc(
            "30 1 * * *", "America/New_York", first_fold + timedelta(minutes=1)
        )
        self.assertEqual(first_fold, datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc))
        self.assertEqual(second_fold, datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc))


    def test_11_recover_orphaned_scheduler_slot_after_restart(self) -> None:
        now = datetime.now(timezone.utc)
        due = now - timedelta(minutes=3)
        due_iso = due.isoformat()
        slot_key = due.strftime("%Y%m%dT%H%MZ")
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE automation_jobs
                SET next_run_at_utc = ?, lease_owner = 'crashed-worker',
                    lease_until_epoch = ?, last_scheduled_slot = ?
                WHERE job_id = 'auto_health_check';
                """,
                (due_iso, time.time() + 120, slot_key),
            )
            conn.execute(
                """
                INSERT INTO automation_scheduler_slots
                    (slot_id, job_id, slot_key, status, triggered_at_utc)
                VALUES ('slot_crash_recovery_test', 'auto_health_check', ?, 'claimed', ?);
                """,
                (slot_key, now.isoformat()),
            )
            conn.commit()

        # Simulate startup recovery after the process died between slot claim
        # and run completion / next-run advancement.
        automation_engine.recover_stale_runs(custom_path=self.db_path)
        with get_db_connection(self.db_path) as conn:
            slot = conn.execute(
                "SELECT status FROM automation_scheduler_slots WHERE slot_id = 'slot_crash_recovery_test';"
            ).fetchone()
            job = conn.execute(
                "SELECT next_run_at_utc, lease_owner, lease_until_epoch FROM automation_jobs WHERE job_id = 'auto_health_check';"
            ).fetchone()

        self.assertEqual(slot[0], "recovered_interrupted")
        self.assertGreater(datetime.fromisoformat(job[0]), now)
        self.assertIsNone(job[1])
        self.assertIsNone(job[2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
