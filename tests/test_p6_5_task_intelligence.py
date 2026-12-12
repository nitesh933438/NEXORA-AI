"""Phase 6.5 Comprehensive Tests: Autonomous Task Planning & Workflow Intelligence Engine."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent_tools import (
    APPROVED_TOOLS,
    ToolExecutionTimeoutError,
    execute_registered_tool,
    validate_tool_call,
)
from app.database import db
from app.knowledge_base import create_knowledge_item, init_knowledge_schema
from app.personal_intelligence import create_project, init_personal_intelligence_schema
from app.task_intelligence import (
    MAX_RETRIES_PER_STEP,
    MAX_TASKS_PER_PLAN,
    TaskDependencyError,
    TaskValidationError,
    approve_task_execution,
    approve_task_plan,
    cancel_task,
    cancel_task_execution,
    classify_action_risk,
    complete_task,
    create_task,
    delete_task,
    detect_dependency_cycles,
    execute_task_stream,
    generate_task_plan,
    get_blocked_tasks,
    get_project_task_summary,
    get_ready_tasks,
    get_task,
    get_task_execution_history,
    get_task_plan,
    get_upcoming_and_scheduled_tasks,
    init_task_intelligence_schema,
    list_task_plans,
    list_tasks,
    reject_task_plan,
    retry_failed_task,
    update_task,
    validate_task_plan_payload,
)


def _parse_sse_frames(frames: list[str]) -> list[tuple[str, dict]]:
    parsed: list[tuple[str, dict]] = []
    for raw in frames:
        event_name = "message"
        data_lines: list[str] = []
        for line in raw.strip().splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            parsed.append((event_name, json.loads("\n".join(data_lines))))
    return parsed


class TestPhase65TaskIntelligence(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_nexora_p65.db"
        init_knowledge_schema(self.db_path)
        init_personal_intelligence_schema(self.db_path)
        init_task_intelligence_schema(self.db_path)

    def tearDown(self):
        self.tmp_dir.cleanup()

    # -----------------------------------------------------------------
    # 1. PLANNING TESTS
    # -----------------------------------------------------------------
    def test_01_simple_task_and_subtask_crud_and_persistence(self):
        parent = create_task(
            title="Design SQLite backup routine",
            description="Plan safe incremental backup steps",
            action_type="analysis",
            verification_criteria="Backup design doc reviewed",
            custom_path=self.db_path,
        )
        self.assertEqual(parent["status"], "ready")
        self.assertEqual(parent["risk_level"], "low")
        self.assertFalse(parent["approval_required"])

        child = create_task(
            title="Document restore verification checklist",
            parent_task_id=parent["id"],
            dependency_ids=[parent["id"]],
            custom_path=self.db_path,
        )
        self.assertEqual(child["parent_task_id"], parent["id"])
        self.assertEqual(child["status"], "blocked")

        fetched = get_task(child["id"], custom_path=self.db_path)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["dependency_ids"], [parent["id"]])

        # Update title & verify persistence
        updated = update_task(parent["id"], title="Design verified SQLite backup routine", custom_path=self.db_path)
        self.assertEqual(updated["title"], "Design verified SQLite backup routine")

        # Delete child and verify gone
        self.assertTrue(delete_task(child["id"], custom_path=self.db_path))
        self.assertIsNone(get_task(child["id"], custom_path=self.db_path))

    def test_02_complex_goal_decomposition_and_draft_approval_workflow(self):
        t0 = time.perf_counter()
        plan = generate_task_plan(
            goal="Build and verify a FastAPI rate limiter middleware with tests",
            use_llm=False,
            custom_path=self.db_path,
        )
        plan_ms = (time.perf_counter() - t0) * 1000.0
        print(f"\n[METRIC] Plan generation latency: {plan_ms:.2f}ms")

        self.assertEqual(plan["status"], "draft")
        self.assertGreaterEqual(len(plan["tasks"]), 3)
        self.assertGreaterEqual(len(plan["phases"]), 2)
        self.assertTrue(any(t["approval_required"] for t in plan["tasks"]))

        # Draft plans must NOT auto-create tasks before approval
        self.assertEqual(len(list_tasks(plan_id=plan["id"], custom_path=self.db_path)), 0)

        # Approve plan with an edit and verify tasks are materialized with dependencies
        first_key = plan["tasks"][0]["key"]
        approved = approve_task_plan(
            plan["id"],
            task_edits={first_key: {"title": "Audit existing FastAPI middlewares", "priority": "urgent"}},
            custom_path=self.db_path,
        )
        self.assertEqual(approved["plan"]["status"], "approved")
        created_tasks = approved["created_tasks"]
        self.assertEqual(len(created_tasks), len(plan["tasks"]))
        self.assertEqual(created_tasks[0]["title"], "Audit existing FastAPI middlewares")
        self.assertEqual(created_tasks[0]["priority"], "urgent")
        # Downstream tasks depend on earlier tasks -> blocked initially
        self.assertEqual(created_tasks[0]["status"], "ready")
        self.assertEqual(created_tasks[1]["status"], "blocked")

        # Re-approving an already approved plan must fail
        with self.assertRaises(TaskValidationError):
            approve_task_plan(plan["id"], custom_path=self.db_path)

    def test_03_plan_validation_size_limit_duplicates_cycles_and_rejection(self):
        # Exceeding MAX_TASKS_PER_PLAN rejected
        oversized = {
            "goal": "Huge plan exceeding limit",
            "tasks": [
                {"key": f"T{i}", "title": f"Task number {i}", "depends_on": []}
                for i in range(MAX_TASKS_PER_PLAN + 1)
            ],
        }
        with self.assertRaises(TaskValidationError):
            validate_task_plan_payload(oversized)

        # Duplicate titles rejected
        dup_titles = {
            "goal": "Duplicate titles check",
            "tasks": [
                {"key": "T1", "title": "Same Task Name", "depends_on": []},
                {"key": "T2", "title": "same task name", "depends_on": []},
            ],
        }
        with self.assertRaises(TaskValidationError):
            validate_task_plan_payload(dup_titles)

        # Circular dependency inside plan rejected
        cyclic_plan = {
            "goal": "Cyclic plan check",
            "tasks": [
                {"key": "T1", "title": "Step One", "depends_on": ["T2"]},
                {"key": "T2", "title": "Step Two", "depends_on": ["T1"]},
            ],
        }
        with self.assertRaises(TaskDependencyError):
            validate_task_plan_payload(cyclic_plan)

        # Missing dependency inside plan rejected
        missing_dep_plan = {
            "goal": "Missing dep check",
            "tasks": [{"key": "T1", "title": "Step One", "depends_on": ["T99"]}],
        }
        with self.assertRaises(TaskDependencyError):
            validate_task_plan_payload(missing_dep_plan)

        # Rejecting a draft plan works and prevents later approval
        draft = generate_task_plan(goal="Debug broken cache invalidation", use_llm=False, custom_path=self.db_path)
        rejected = reject_task_plan(draft["id"], custom_path=self.db_path)
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(len(list_task_plans(status="rejected", custom_path=self.db_path)), 1)

    # -----------------------------------------------------------------
    # 2. DEPENDENCY, CYCLE, TRANSITION & PROJECT ISOLATION TESTS
    # -----------------------------------------------------------------
    def test_04_dependencies_cycles_unlock_and_cross_project_isolation(self):
        proj_a = create_project(title="Project Alpha", goals=["Ship API"], custom_path=self.db_path)
        proj_b = create_project(title="Project Beta", goals=["Ship UI"], custom_path=self.db_path)

        t1 = create_task(title="Alpha Spec", project_id=proj_a["id"], custom_path=self.db_path)
        t2 = create_task(title="Alpha Build", project_id=proj_a["id"], dependency_ids=[t1["id"]], custom_path=self.db_path)
        t3 = create_task(title="Alpha Verify", project_id=proj_a["id"], dependency_ids=[t2["id"]], custom_path=self.db_path)

        self.assertEqual(t1["status"], "ready")
        self.assertEqual(t2["status"], "blocked")
        self.assertEqual(t3["status"], "blocked")

        # 3-node cycle detection (T1 -> T3 -> T2 -> T1) rejected
        t0 = time.perf_counter()
        with self.assertRaises(TaskDependencyError):
            update_task(t1["id"], dependency_ids=[t3["id"]], custom_path=self.db_path)
        dep_ms = (time.perf_counter() - t0) * 1000.0
        print(f"[METRIC] Dependency cycle check latency: {dep_ms:.2f}ms")

        # Self dependency rejected
        with self.assertRaises(TaskDependencyError):
            update_task(t1["id"], dependency_ids=[t1["id"]], custom_path=self.db_path)

        # Missing dependency rejected
        with self.assertRaises(TaskDependencyError):
            create_task(title="Ghost dep task", dependency_ids=["nonexistent-id"], custom_path=self.db_path)

        # Cross-project dependency denied
        with self.assertRaises(TaskDependencyError):
            create_task(title="Beta task depending on Alpha", project_id=proj_b["id"], dependency_ids=[t1["id"]], custom_path=self.db_path)

        # Cannot complete blocked task before upstream completes
        with self.assertRaises(TaskDependencyError):
            complete_task(t2["id"], confirmed=True, custom_path=self.db_path)

        # Invalid status transition (cancelled -> completed) rejected
        t_cancelled = create_task(title="Cancelled transition check", project_id=proj_a["id"], custom_path=self.db_path)
        cancel_task(t_cancelled["id"], custom_path=self.db_path)
        with self.assertRaises(TaskValidationError):
            update_task(t_cancelled["id"], status="completed", confirmed=True, custom_path=self.db_path)

        # Completing t1 automatically unlocks t2 to ready while t3 remains blocked
        complete_task(t1["id"], confirmed=True, custom_path=self.db_path)
        t2_after = get_task(t2["id"], custom_path=self.db_path)
        t3_after = get_task(t3["id"], custom_path=self.db_path)
        self.assertEqual(t2_after["status"], "ready")
        self.assertEqual(t3_after["status"], "blocked")

        ready_ids = {t["id"] for t in get_ready_tasks(project_id=proj_a["id"], custom_path=self.db_path)}
        blocked_ids = {t["id"] for t in get_blocked_tasks(project_id=proj_a["id"], custom_path=self.db_path)}
        self.assertIn(t2["id"], ready_ids)
        self.assertIn(t3["id"], blocked_ids)

    # -----------------------------------------------------------------
    # 3. PRIORITY INTELLIGENCE & USER OVERRIDE TESTS
    # -----------------------------------------------------------------
    def test_05_priority_intelligence_and_user_override_preservation(self):
        soon_due = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
        urgent_task = create_task(
            title="Fix imminent production expiry",
            due_date=soon_due,
            estimated_duration_minutes=180,
            custom_path=self.db_path,
        )
        # Due within 24h (+3) + effort >=120m (+1) => high (auto-assigned)
        self.assertIn(urgent_task["priority"], {"high", "urgent"})
        self.assertIn("due within 24 hours", urgent_task["priority_reason"])
        self.assertFalse(urgent_task["user_priority_override"])

        # User manual priority override must be preserved even when downstream blockers are added
        overridden = create_task(
            title="Manual low priority foundation",
            priority="low",
            custom_path=self.db_path,
        )
        self.assertTrue(overridden["user_priority_override"])
        self.assertEqual(overridden["priority"], "low")

        # Add 3 downstream tasks depending on `overridden`
        for i in range(3):
            create_task(title=f"Downstream task {i}", dependency_ids=[overridden["id"]], custom_path=self.db_path)

        reloaded = get_task(overridden["id"], custom_path=self.db_path)
        self.assertEqual(reloaded["priority"], "low")  # User override preserved
        self.assertEqual(reloaded["ai_recommended_priority"], "high")  # AI recommendation updated transparently
        self.assertIn("blocks 3 downstream tasks", reloaded["priority_reason"])

    # -----------------------------------------------------------------
    # 4. BOUNDED EXECUTION, APPROVAL GATES, VERIFICATION & SECURITY TESTS
    # -----------------------------------------------------------------
    def test_06_low_risk_execution_sse_verification_and_history(self):
        proj = create_project(title="Search Knowledge Project", goals=["Verify context"], custom_path=self.db_path)
        create_knowledge_item(
            title="Architecture Note",
            content="NEXORA uses SQLite WAL mode and parameterized queries.",
            category="engineering",
            custom_path=self.db_path,
        )
        task = create_task(
            title="Architecture Note lookup",
            project_id=proj["id"],
            action_type="search_knowledge",
            verification_criteria="Knowledge base query succeeds cleanly",
            custom_path=self.db_path,
        )

        t0 = time.perf_counter()
        raw_frames = list(execute_task_stream(task["id"], custom_path=self.db_path))
        exec_ms = (time.perf_counter() - t0) * 1000.0
        print(f"[METRIC] Low-risk task bounded execution latency: {exec_ms:.2f}ms")

        events = _parse_sse_frames(raw_frames)
        event_names = [e[0] for e in events]
        self.assertIn("task_started", event_names)
        self.assertIn("task_step_started", event_names)
        self.assertIn("task_step_completed", event_names)
        self.assertIn("task_verification_started", event_names)
        self.assertIn("task_verification_completed", event_names)
        self.assertIn("task_completed", event_names)

        # Verify ordering: step completed -> verification started -> verification completed -> completed
        self.assertLess(event_names.index("task_step_completed"), event_names.index("task_verification_started"))
        self.assertLess(event_names.index("task_verification_completed"), event_names.index("task_completed"))

        done_task = get_task(task["id"], custom_path=self.db_path)
        self.assertEqual(done_task["status"], "completed")
        self.assertEqual(done_task["verification_status"], "verified")

        history = get_task_execution_history(task["id"], custom_path=self.db_path)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "completed")
        self.assertTrue(history[0]["verification_passed"])
        self.assertEqual(len(history[0]["steps"]), 1)

    def test_07_approval_gate_pauses_then_runs_draft_after_explicit_approval(self):
        write_task = create_task(
            title="Update deployment documentation file",
            action_type="write_file",
            verification_criteria="Draft specification prepared",
            custom_path=self.db_path,
        )
        self.assertEqual(write_task["status"], "awaiting_approval")
        self.assertTrue(write_task["approval_required"])
        self.assertFalse(write_task["approved_for_execution"])

        # Attempting execution without approval MUST pause and NOT execute
        events_before = _parse_sse_frames(list(execute_task_stream(write_task["id"], custom_path=self.db_path)))
        names_before = [e[0] for e in events_before]
        self.assertIn("task_approval_required", names_before)
        self.assertIn("task_execution_paused", names_before)
        self.assertNotIn("task_completed", names_before)

        # Grant explicit per-task approval
        approved = approve_task_execution(write_task["id"], approved=True, custom_path=self.db_path)
        self.assertTrue(approved["approved_for_execution"])
        self.assertEqual(approved["status"], "ready")

        # Now execution proceeds in draft-only safe mode and verifies
        events_after = _parse_sse_frames(list(execute_task_stream(write_task["id"], custom_path=self.db_path)))
        names_after = [e[0] for e in events_after]
        self.assertIn("task_completed", names_after)

    def test_08_prohibited_destructive_and_shell_actions_always_denied(self):
        shell_task = create_task(
            title="Run server shell command",
            action_type="execute_command",
            custom_path=self.db_path,
        )
        approve_task_execution(shell_task["id"], approved=True, custom_path=self.db_path)
        events = _parse_sse_frames(list(execute_task_stream(shell_task["id"], custom_path=self.db_path)))
        self.assertEqual(events[-1][0], "task_error")
        self.assertIn("prohibited", events[-1][1]["detail"].lower())
        self.assertEqual(get_task(shell_task["id"], custom_path=self.db_path)["status"], "failed")

        del_task = create_task(
            title="Delete database records permanently",
            action_type="delete_file",
            custom_path=self.db_path,
        )
        approve_task_execution(del_task["id"], approved=True, custom_path=self.db_path)
        events_del = _parse_sse_frames(list(execute_task_stream(del_task["id"], custom_path=self.db_path)))
        self.assertEqual(events_del[-1][0], "task_error")
        self.assertEqual(get_task(del_task["id"], custom_path=self.db_path)["status"], "failed")

    def test_09_failed_verification_never_marks_task_completed(self):
        task = create_task(
            title="Verify strict failure separation",
            action_type="analysis",
            custom_path=self.db_path,
        )
        events = _parse_sse_frames(
            list(
                execute_task_stream(
                    task["id"],
                    custom_verifier_fn=lambda _t, _outs: (False, "Output did not match required checksum."),
                    custom_path=self.db_path,
                )
            )
        )
        names = [e[0] for e in events]
        self.assertIn("task_step_completed", names)
        self.assertIn("task_verification_completed", names)
        self.assertNotIn("task_completed", names)
        self.assertIn("task_error", names)

        after = get_task(task["id"], custom_path=self.db_path)
        self.assertEqual(after["status"], "failed")
        self.assertEqual(after["verification_status"], "failed")

    def test_10_tool_unavailable_timeout_retry_limit_cancellation_and_concurrency(self):
        # 1. Tool unavailable (web_research without API key)
        web_task = create_task(
            title="Search live weather updates",
            action_type="web_research",
            custom_path=self.db_path,
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            events_unavail = _parse_sse_frames(list(execute_task_stream(web_task["id"], custom_path=self.db_path)))
        self.assertIn("task_step_failed", [e[0] for e in events_unavail])
        self.assertEqual(get_task(web_task["id"], custom_path=self.db_path)["status"], "failed")

        # 2. Retry limit enforcement
        retry_task = create_task(
            title="Bounded retry check",
            action_type="analysis",
            max_retries=1,
            custom_path=self.db_path,
        )
        with patch("app.task_intelligence.execute_registered_tool", side_effect=ToolExecutionTimeoutError("Tool timed out after 1s")):
            events_timeout = _parse_sse_frames(list(execute_task_stream(retry_task["id"], custom_path=self.db_path)))
        self.assertIn("task_step_failed", [e[0] for e in events_timeout])
        failed_state = get_task(retry_task["id"], custom_path=self.db_path)
        self.assertEqual(failed_state["status"], "failed")
        self.assertEqual(failed_state["retry_count"], 1)
        # max_retries=1 reached -> retry_failed_task must raise
        with self.assertRaises(TaskValidationError):
            retry_failed_task(retry_task["id"], custom_path=self.db_path)

        # 3. Retry allowed when below limit
        retry_ok = create_task(title="Retryable task", action_type="analysis", max_retries=3, custom_path=self.db_path)
        list(
            execute_task_stream(
                retry_ok["id"],
                custom_verifier_fn=lambda _t, _o: (False, "First attempt failed"),
                custom_path=self.db_path,
            )
        )
        reset = retry_failed_task(retry_ok["id"], custom_path=self.db_path)
        self.assertEqual(reset["status"], "ready")

        # 4. Cancellation stops cleanly
        cancel_t = create_task(title="Cancellable task", action_type="analysis", custom_path=self.db_path)
        events_cancel = _parse_sse_frames(
            list(execute_task_stream(cancel_t["id"], is_cancelled_fn=lambda: True, custom_path=self.db_path))
        )
        self.assertIn("task_cancelled", [e[0] for e in events_cancel])
        self.assertEqual(get_task(cancel_t["id"], custom_path=self.db_path)["status"], "cancelled")

        # 5. Concurrency limit = 1 per task
        conc_task = create_task(title="Concurrency guard task", action_type="analysis", custom_path=self.db_path)
        started_evt = threading.Event()
        release_evt = threading.Event()

        def slow_tool(*_args, **_kwargs):
            started_evt.set()
            release_evt.wait(timeout=2.0)
            return {"status": "ok", "results": []}

        holder = {}
        with patch("app.task_intelligence.execute_registered_tool", side_effect=slow_tool):
            t_bg = threading.Thread(
                target=lambda: holder.setdefault("first", list(execute_task_stream(conc_task["id"], custom_path=self.db_path)))
            )
            t_bg.start()
            self.assertTrue(started_evt.wait(timeout=2.0))
            second_events = _parse_sse_frames(list(execute_task_stream(conc_task["id"], custom_path=self.db_path)))
            release_evt.set()
            t_bg.join(timeout=3.0)
        self.assertEqual(second_events[0][0], "task_error")
        self.assertIn("already active", second_events[0][1]["detail"].lower())

    # -----------------------------------------------------------------
    # 5. SECURITY, INJECTION, SECRETS & WAL/FK INTEGRITY TESTS
    # -----------------------------------------------------------------
    def test_11_security_secrets_command_injection_and_sqlite_pragmas(self):
        # Secrets / API keys rejected in titles & descriptions
        for bad_secret in [
            "Store API key AIzaSyD9x8y7z6w5v4u3t2s1r0qP9o8n7m6l5k12345",
            "Save token sk-abcdefghijklmnopqrstuvwxyz123456",
            "Admin password=SuperSecretPassword123",
        ]:
            with self.assertRaises(TaskValidationError):
                create_task(title=bad_secret, custom_path=self.db_path)

        # Command injection escalated and blocked during execution
        inj_task = create_task(
            title="Cleanup temp folder",
            description="Run $(rm -rf /tmp/test) to clean up",
            custom_path=self.db_path,
        )
        self.assertTrue(inj_task["approval_required"])
        approve_task_execution(inj_task["id"], approved=True, custom_path=self.db_path)
        events = _parse_sse_frames(list(execute_task_stream(inj_task["id"], custom_path=self.db_path)))
        self.assertEqual(events[-1][0], "task_error")
        self.assertIn("blocked unsafe command injection", events[-1][1]["detail"].lower())

        # Verify SQLite WAL mode & foreign_keys preserved
        with db(self.db_path) as conn:
            jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
            self.assertEqual(jm.lower(), "wal")
            self.assertEqual(fk, 1)

    # -----------------------------------------------------------------
    # 6. SCHEDULING, RESEARCH-TO-TASK & INTEGRATION TESTS
    # -----------------------------------------------------------------
    def test_12_scheduling_duplicate_prevention_and_honest_daemon_status(self):
        past_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        future_ts = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()

        create_task(title="Missed backup reminder", scheduled_for=past_ts, custom_path=self.db_path)
        create_task(title="Upcoming weekly review", scheduled_for=future_ts, custom_path=self.db_path)

        # Duplicate scheduled task for identical title + scheduled_for rejected
        with self.assertRaises(TaskValidationError):
            create_task(title="Upcoming weekly review", scheduled_for=future_ts, custom_path=self.db_path)

        sched = get_upcoming_and_scheduled_tasks(within_hours=48, custom_path=self.db_path)
        self.assertFalse(sched["scheduler_status"]["daemon_running"])
        self.assertEqual(sched["scheduler_status"]["timezone"], "UTC")
        self.assertEqual(len(sched["missed_tasks"]), 1)
        self.assertEqual(len(sched["upcoming_tasks"]), 1)

    def test_13_research_to_task_project_summary_and_agent_tools(self):
        proj = create_project(
            title="Security Hardening Sprint",
            description="Harden API and SQLite persistence",
            goals=["Zero SQL injection", "Verified task execution"],
            custom_path=self.db_path,
        )
        research_report = {
            "findings": [
                "Use parameterized queries across all SQLite modules",
                "Require explicit human approval before file writes",
            ],
            "sources": [
                {"id": "S1", "domain": "owasp.org", "title": "OWASP SQLi Prevention"},
                {"id": "S2", "domain": "sqlite.org", "title": "SQLite WAL Mode"},
            ],
        }
        plan = generate_task_plan(
            goal="Apply OWASP SQLite hardening recommendations",
            project_id=proj["id"],
            source_type="research",
            research_report=research_report,
            use_llm=False,
            custom_path=self.db_path,
        )
        self.assertEqual(plan["status"], "draft")
        self.assertIn("owasp.org", plan["tasks"][0]["description"])
        approved = approve_task_plan(plan["id"], custom_path=self.db_path)
        self.assertGreaterEqual(len(approved["created_tasks"]), 3)

        # Project summary integration
        summary = get_project_task_summary(proj["id"], custom_path=self.db_path)
        self.assertEqual(summary["total_tasks"], len(approved["created_tasks"]))
        self.assertEqual(summary["progress_percent"], 0.0)
        self.assertIsNotNone(summary["next_recommended_action"])

        # Gemini allowlisted agent tools integration (list_tasks, get_project_task_summary, generate_task_plan)
        for tool_name in ("list_tasks", "get_project_task_summary", "generate_task_plan"):
            self.assertIn(tool_name, APPROVED_TOOLS)

        t_def, v_args = validate_tool_call("list_tasks", {"project_id": proj["id"], "limit": 10})
        res_list = execute_registered_tool(t_def.name, v_args, context={"custom_db_path": self.db_path})
        self.assertEqual(res_list["status"], "ok")
        self.assertEqual(res_list["count"], len(approved["created_tasks"]))

        t_def2, v_args2 = validate_tool_call("get_project_task_summary", {"project_id": proj["id"]})
        res_sum = execute_registered_tool(t_def2.name, v_args2, context={"custom_db_path": self.db_path})
        self.assertEqual(res_sum["status"], "ok")
        self.assertEqual(res_sum["total_tasks"], len(approved["created_tasks"]))

        t_def3, v_args3 = validate_tool_call(
            "generate_task_plan",
            {"goal": "Draft onboarding docs for new engineers", "project_id": proj["id"]},
        )
        res_plan = execute_registered_tool(t_def3.name, v_args3, context={"custom_db_path": self.db_path})
        self.assertEqual(res_plan["status"], "ok")
        self.assertEqual(res_plan["plan_status"], "draft")  # Strictly draft-only via agent tool


if __name__ == "__main__":
    unittest.main()
