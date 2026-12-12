import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from backend.app.database import db, init_db
from backend.app.knowledge_base import create_knowledge_item, init_knowledge_schema
from backend.app.personal_intelligence import (
    archive_personal_memory,
    create_personal_memory,
    create_project,
    init_personal_intelligence_schema,
    set_active_project_id,
    update_personal_memory,
)
from backend.app.proactive_intelligence import (
    ProactiveSchedulerManager,
    ProactiveValidationError,
    accept_suggestion,
    analyze_deadline_and_risks,
    dismiss_suggestion,
    end_focus_session,
    evaluate_project_health,
    generate_daily_briefing,
    generate_proactive_suggestions,
    get_active_focus_session,
    get_daily_priorities,
    get_daily_review,
    get_intelligence_preferences,
    get_knowledge_aware_suggestions,
    get_next_best_action,
    init_proactive_intelligence_schema,
    list_focus_sessions,
    list_notifications,
    list_proactive_suggestions,
    list_safe_personal_memories_for_proactive,
    mark_all_notifications_read,
    mark_notification_read,
    pause_focus_session,
    resume_focus_session,
    save_daily_review,
    start_focus_session,
    update_intelligence_preferences,
)
from backend.app.task_intelligence import (
    complete_task,
    create_task,
    get_task,
    update_task,
)


class TestPhase66ProactiveIntelligence(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_nexora_p66.db"
        init_proactive_intelligence_schema(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_01_empty_workspace_briefing_and_next_action_honesty(self) -> None:
        briefing = generate_daily_briefing(custom_path=self.db_path)
        self.assertIsNone(briefing["available_focus_minutes"])
        self.assertEqual(briefing["top_priorities"], [])
        self.assertEqual(briefing["overdue_tasks"], [])
        self.assertIn("no active tasks", briefing["summary_text"].lower())

        nba = get_next_best_action(custom_path=self.db_path)
        self.assertFalse(nba["has_recommendation"])
        self.assertTrue(nba["insufficient_context"])
        self.assertEqual(nba["action_type"], "clarify_focus")

        with self.assertRaises(ProactiveValidationError):
            generate_daily_briefing(timezone_name="Invalid/Nowhere", custom_path=self.db_path)

    def test_02_briefing_caching_timezone_boundaries_and_llm_fallback(self) -> None:
        # 2026-12-01T20:00:00Z -> Dec 1 in UTC, Dec 2 in Asia/Kolkata (+05:30 = 01:30 Dec 2)
        ref_utc = datetime(2026, 12, 1, 20, 0, 0, tzinfo=timezone.utc)
        create_task(
            title="Evening UTC / Early IST Task",
            due_date="2026-12-01T21:00:00+00:00",  # Dec 1 UTC, Dec 2 IST
            custom_path=self.db_path,
        )

        b_utc = generate_daily_briefing(timezone_name="UTC", ref_utc=ref_utc, custom_path=self.db_path)
        b_ist = generate_daily_briefing(timezone_name="Asia/Kolkata", ref_utc=ref_utc, custom_path=self.db_path)
        self.assertEqual(b_utc["date_local"], "2026-12-01")
        self.assertEqual(b_ist["date_local"], "2026-12-02")
        self.assertEqual(len(b_utc["due_today"]), 1)
        self.assertEqual(len(b_ist["due_today"]), 1)

        # Second call returns cached=True when workspace unchanged
        b_cached = generate_daily_briefing(timezone_name="UTC", ref_utc=ref_utc, custom_path=self.db_path)
        self.assertTrue(b_cached["cached"])

        # Force refresh recomputes cleanly and falls back deterministically when GEMINI_API_KEY absent
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            b_fresh = generate_daily_briefing(
                force_refresh=True,
                timezone_name="UTC",
                use_llm=True,
                ref_utc=ref_utc,
                custom_path=self.db_path,
            )
            self.assertFalse(b_fresh["cached"])
            self.assertEqual(b_fresh["generated_by"], "deterministic")

    def test_03_smart_priority_ranking_caps_at_3_and_preserves_overrides(self) -> None:
        proj = create_project("Core Launch", goals=["Ship security hardening"], custom_path=self.db_path)
        set_active_project_id(proj["id"], custom_path=self.db_path)

        now_dt = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        overdue = create_task(
            title="Fix critical security bug",
            project_id=proj["id"],
            priority="high",
            due_date=(now_dt - timedelta(days=2)).isoformat(),
            custom_path=self.db_path,
        )
        blocker = create_task(
            title="Prepare staging database",
            project_id=proj["id"],
            priority="normal",
            custom_path=self.db_path,
        )
        downstream = create_task(
            title="Run full integration suite",
            project_id=proj["id"],
            dependency_ids=[blocker["id"]],
            custom_path=self.db_path,
        )
        low_extra = create_task(
            title="Optional polish",
            priority="low",
            custom_path=self.db_path,
        )

        # Limit defaults to 3 max
        top3 = get_daily_priorities(limit=3, ref_utc=now_dt, custom_path=self.db_path)
        self.assertEqual(len(top3), 3)
        self.assertEqual(top3[0]["task_id"], overdue["id"])
        self.assertTrue(any("Overdue" in r for r in top3[0]["reasons"]))
        # Verify manual priority in SQLite was NOT silently mutated
        self.assertEqual(get_task(low_extra["id"], custom_path=self.db_path)["priority"], "low")
        self.assertTrue(downstream["id"] != blocker["id"])

    def test_04_project_health_covers_all_six_statuses_deterministically(self) -> None:
        now_dt = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

        p_ontrack = create_project("OnTrack Proj", custom_path=self.db_path)
        create_task(title="Ready step", project_id=p_ontrack["id"], priority="normal", custom_path=self.db_path)

        p_attention = create_project("Attention Proj", goals=["Unmapped Milestone"], custom_path=self.db_path)
        create_task(title="Important no date", project_id=p_attention["id"], priority="high", custom_path=self.db_path)

        p_blocked = create_project("Blocked Proj", custom_path=self.db_path)
        b_done_req = create_task(
            title="Requires approval gate",
            project_id=p_blocked["id"],
            action_type="write_file",
            custom_path=self.db_path,
        )
        create_task(
            title="Dependent task 1",
            project_id=p_blocked["id"],
            dependency_ids=[b_done_req["id"]],
            custom_path=self.db_path,
        )
        create_task(
            title="Dependent task 2",
            project_id=p_blocked["id"],
            dependency_ids=[b_done_req["id"]],
            custom_path=self.db_path,
        )

        p_risk = create_project("AtRisk Proj", custom_path=self.db_path)
        create_task(
            title="Overdue milestone",
            project_id=p_risk["id"],
            due_date=(now_dt - timedelta(days=1)).isoformat(),
            custom_path=self.db_path,
        )

        p_completed = create_project("Done Proj", custom_path=self.db_path)
        t_done = create_task(title="Finish report", project_id=p_completed["id"], custom_path=self.db_path)
        complete_task(t_done["id"], confirmed=True, custom_path=self.db_path)

        p_inactive = create_project("Inactive Proj", custom_path=self.db_path)
        old_iso = (now_dt - timedelta(days=10)).isoformat()
        with db(self.db_path) as conn:
            conn.execute("UPDATE projects SET updated_at = ?, created_at = ? WHERE id = ?", (old_iso, old_iso, p_inactive["id"]))

        health_list = evaluate_project_health(ref_utc=now_dt, custom_path=self.db_path)
        by_id = {h["project_id"]: h for h in health_list}

        self.assertEqual(by_id[p_ontrack["id"]]["health_status"], "On Track")
        self.assertEqual(by_id[p_attention["id"]]["health_status"], "Needs Attention")
        self.assertIn("Unmapped Milestone", by_id[p_attention["id"]]["missing_milestones"])
        self.assertEqual(by_id[p_blocked["id"]]["health_status"], "Blocked")
        self.assertEqual(by_id[p_risk["id"]]["health_status"], "At Risk")
        self.assertEqual(by_id[p_completed["id"]]["health_status"], "Completed")
        self.assertEqual(by_id[p_inactive["id"]]["health_status"], "Inactive")

    def test_05_deadline_and_risk_intelligence_null_due_date_never_overdue(self) -> None:
        now_dt = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        no_due = create_task(title="High task without due date", priority="high", custom_path=self.db_path)
        upstream = create_task(
            title="Upstream later",
            due_date=(now_dt + timedelta(days=5)).isoformat(),
            custom_path=self.db_path,
        )
        create_task(
            title="Downstream earlier",
            dependency_ids=[upstream["id"]],
            due_date=(now_dt + timedelta(days=1)).isoformat(),
            custom_path=self.db_path,
        )
        stale = create_task(title="Stale task", custom_path=self.db_path)
        with db(self.db_path) as conn:
            conn.execute(
                "UPDATE tasks SET status = 'in_progress', updated_at = ? WHERE id = ?",
                ((now_dt - timedelta(hours=60)).isoformat(), stale["id"]),
            )

        risks = analyze_deadline_and_risks(ref_utc=now_dt, custom_path=self.db_path)
        self.assertEqual(risks["counts"]["overdue"], 0)
        self.assertFalse(any(x["task_id"] == no_due["id"] for x in risks["overdue"]))
        self.assertTrue(any(x["task_id"] == no_due["id"] for x in risks["missing_deadlines"]))
        self.assertEqual(risks["counts"]["dependency_threats"], 1)
        self.assertEqual(risks["counts"]["stale_in_progress"], 1)
        self.assertEqual(risks["overall_risk_level"], "High")

    def test_06_proactive_suggestions_dedup_dismissal_expiration_and_toggle(self) -> None:
        now_dt = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        ov_task = create_task(
            title="Late deliverable",
            priority="urgent",
            due_date=(now_dt - timedelta(days=1)).isoformat(),
            estimated_duration_minutes=240,
            custom_path=self.db_path,
        )
        sugs1 = generate_proactive_suggestions(ref_utc=now_dt, custom_path=self.db_path)
        self.assertGreaterEqual(len(sugs1), 2)
        count1 = len(sugs1)

        # Regenerating must NOT create duplicates
        sugs2 = generate_proactive_suggestions(ref_utc=now_dt, custom_path=self.db_path)
        self.assertEqual(len(sugs2), count1)

        # Dismiss one suggestion -> must NOT resurface on regeneration
        dismiss_target = sugs2[0]
        dismiss_suggestion(dismiss_target["id"], custom_path=self.db_path)
        sugs3 = generate_proactive_suggestions(ref_utc=now_dt, custom_path=self.db_path)
        self.assertFalse(any(s["id"] == dismiss_target["id"] for s in sugs3))
        self.assertFalse(any(s["fingerprint"] == dismiss_target["fingerprint"] for s in sugs3))

        # Accept a remaining task_decomposition suggestion and create follow-up task
        decomp = next((s for s in sugs3 if s["suggestion_type"] == "task_decomposition"), None)
        if decomp:
            acc = accept_suggestion(decomp["id"], create_follow_up_task=True, custom_path=self.db_path)
            self.assertEqual(acc["status"], "accepted")
            self.assertIn("created_task", acc)

        # Completing underlying task expires remaining suggestions referencing it
        complete_task(ov_task["id"], confirmed=True, custom_path=self.db_path)
        after_complete = generate_proactive_suggestions(ref_utc=now_dt, custom_path=self.db_path)
        self.assertFalse(any(s["task_id"] == ov_task["id"] for s in after_complete))

        # Disable proactive suggestions toggle
        update_intelligence_preferences({"proactive_enabled": False}, custom_path=self.db_path)
        self.assertEqual(list_proactive_suggestions(custom_path=self.db_path), [])

    def test_07_focus_mode_lifecycle_and_never_auto_completes_task(self) -> None:
        t1 = create_task(title="Write architecture spec", verification_criteria="Spec reviewed", custom_path=self.db_path)
        t2 = create_task(title="Second task", custom_path=self.db_path)

        started = start_focus_session(t1["id"], planned_minutes=30, custom_path=self.db_path)
        self.assertEqual(started["status"], "active")
        self.assertIsNotNone(get_active_focus_session(self.db_path))

        # Cannot start a second concurrent active session
        with self.assertRaises(ProactiveValidationError):
            start_focus_session(t2["id"], custom_path=self.db_path)

        # Cannot resume an already active session
        with self.assertRaises(ProactiveValidationError):
            resume_focus_session(started["id"], custom_path=self.db_path)

        paused = pause_focus_session(started["id"], custom_path=self.db_path)
        self.assertEqual(paused["status"], "paused")

        # Cannot pause an already paused session
        with self.assertRaises(ProactiveValidationError):
            pause_focus_session(started["id"], custom_path=self.db_path)

        resumed = resume_focus_session(started["id"], custom_path=self.db_path)
        self.assertEqual(resumed["status"], "active")

        ended = end_focus_session(
            started["id"],
            outcome="completed",
            reflection_note="Drafted sections 1-3",
            follow_up_task_title="Review spec feedback",
            custom_path=self.db_path,
        )
        self.assertEqual(ended["status"], "completed")
        self.assertEqual(ended["reflection_note"], "Drafted sections 1-3")
        self.assertIn("follow_up_task", ended)
        self.assertIsNone(get_active_focus_session(self.db_path))

        # CRITICAL SAFETY: Target task must STILL NOT be auto-completed!
        refreshed_t1 = get_task(t1["id"], custom_path=self.db_path)
        self.assertNotEqual(refreshed_t1["status"], "completed")
        self.assertGreaterEqual(len(list_focus_sessions(custom_path=self.db_path)), 1)

    def test_08_daily_review_persistence_and_tomorrow_carry_forward(self) -> None:
        t_done = create_task(title="Finished EOD task", custom_path=self.db_path)
        complete_task(t_done["id"], confirmed=True, custom_path=self.db_path)
        t_pending = create_task(title="Pending carry task", custom_path=self.db_path)
        update_task(t_pending["id"], status="in_progress", custom_path=self.db_path)

        today_str = datetime.now(timezone.utc).date().isoformat()
        live = get_daily_review(review_date=today_str, timezone_name="UTC", custom_path=self.db_path)
        self.assertTrue(any(c["task_id"] == t_done["id"] for c in live["completed_today"]))
        self.assertTrue(any(u["task_id"] == t_pending["id"] for u in live["started_unfinished"]))

        saved = save_daily_review(
            review_date=today_str,
            reflection_notes="Solid progress on core deliverables.",
            confirmed_accomplishments=["Finished EOD task"],
            move_task_ids_to_tomorrow=[t_pending["id"]],
            new_tasks=[{"title": "Start tomorrow with integration checks", "priority": "high"}],
            timezone_name="UTC",
            custom_path=self.db_path,
        )
        self.assertIsNotNone(saved["saved_review"])
        self.assertEqual(saved["saved_review"]["reflection_notes"], "Solid progress on core deliverables.")
        self.assertIn(t_pending["id"], saved["actions_applied"]["moved_to_tomorrow_ids"])
        self.assertEqual(len(saved["actions_applied"]["created_tasks"]), 1)
        self.assertIsNotNone(get_task(t_pending["id"], custom_path=self.db_path)["scheduled_for"])

    def test_09_scheduler_opt_in_dedup_quiet_hours_missed_catchup_and_lifecycle(self) -> None:
        scheduler = ProactiveSchedulerManager(custom_path=self.db_path, tick_interval_seconds=0.1)
        try:
            # Disabled by default
            prefs = get_intelligence_preferences(self.db_path)
            self.assertFalse(prefs["scheduler_enabled"])
            status0 = scheduler.get_status()
            self.assertFalse(status0["daemon_running"])

            # Run tick while disabled -> skipped
            res0 = scheduler.run_tick(ref_utc=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc))
            self.assertEqual(res0["skipped"], "disabled")

            # Opt-in & configure morning briefing 08:00 UTC, quiet hours 22..7
            update_intelligence_preferences(
                {
                    "scheduler_enabled": True,
                    "timezone": "UTC",
                    "daily_briefing_hour": 8,
                    "daily_briefing_minute": 0,
                    "daily_review_hour": 18,
                    "quiet_hours_start": 22,
                    "quiet_hours_end": 7,
                },
                custom_path=self.db_path,
            )

            # Tick at 10:00 UTC -> triggers missed-window catch-up once
            t_morning = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
            r1 = scheduler.run_tick(ref_utc=t_morning)
            self.assertIn("morning_briefing:2026-12-01:UTC", r1["executed"])

            # Repeat tick in same slot -> duplicate prevented!
            r2 = scheduler.run_tick(ref_utc=datetime(2026, 12, 1, 10, 5, tzinfo=timezone.utc))
            self.assertNotIn("morning_briefing:2026-12-01:UTC", r2["executed"])

            notifs = list_notifications(unread_only=True, custom_path=self.db_path)
            self.assertEqual(len(notifs), 1)
            mark_notification_read(notifs[0]["id"], custom_path=self.db_path)
            self.assertEqual(len(list_notifications(unread_only=True, custom_path=self.db_path)), 0)
            self.assertEqual(mark_all_notifications_read(custom_path=self.db_path), 0)

            # Start real daemon thread briefly & verify clean shutdown
            started_ok = scheduler.start()
            self.assertTrue(started_ok)
            self.assertTrue(scheduler.get_status()["daemon_running"])
            time.sleep(0.15)
            scheduler.stop()
            self.assertFalse(scheduler.is_running())
        finally:
            scheduler.stop()

    def test_10_security_privacy_knowledge_xss_and_sqlite_pragmas(self) -> None:
        init_knowledge_schema(self.db_path)
        init_personal_intelligence_schema(self.db_path)

        # Sensitive memory cannot even be saved via create_personal_memory; simulate legacy row + unapproved/archived/superseded
        with self.assertRaises(ValueError):
            create_personal_memory(content="My api_key=AIzaSyDummySecretKey1234567890123456", category="user_preferences", custom_path=self.db_path)

        m_approved = create_personal_memory(content="Always keep focus summaries concise.", category="user_instructions", user_approval_status="approved", custom_path=self.db_path)
        m_pending = create_personal_memory(content="Pending secret preference", category="saved_facts", user_approval_status="pending_approval", custom_path=self.db_path)
        m_arch = create_personal_memory(content="Old archived workflow", category="saved_facts", user_approval_status="approved", custom_path=self.db_path)
        archive_personal_memory(m_arch["id"], custom_path=self.db_path)

        safe_mems = list_safe_personal_memories_for_proactive(custom_path=self.db_path)
        ids = {m["id"] for m in safe_mems}
        self.assertIn(m_approved["id"], ids)
        self.assertNotIn(m_pending["id"], ids)
        self.assertNotIn(m_arch["id"], ids)

        # Knowledge integration with unsafe javascript: URL must strip unsafe URL cleanly & never run live search
        proj = create_project("Security Audit", custom_path=self.db_path)
        create_task(title="Audit SQLite security rules", project_id=proj["id"], custom_path=self.db_path)
        create_knowledge_item(
            title="SQLite Security Checklist",
            content="Use parameterized queries and WAL mode <script>alert(1)</script>",
            knowledge_type="research_report",
            tags="sqlite,security",
            source_url="javascript:alert(1)",
            custom_path=self.db_path,
        )
        kb_sugs = get_knowledge_aware_suggestions(custom_path=self.db_path)
        self.assertEqual(len(kb_sugs), 1)
        self.assertIsNone(kb_sugs[0]["source_url"])

        # Verify SQLite WAL & foreign keys enabled
        with db(self.db_path) as conn:
            jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
            self.assertEqual(jm.lower(), "wal")
            self.assertEqual(fk, 1)


if __name__ == "__main__":
    unittest.main()
