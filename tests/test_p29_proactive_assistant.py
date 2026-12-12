"""
NEXORA AI — PHASE 29: PROACTIVE AI, PERSONAL ASSISTANT & SMART WORKFLOWS
Comprehensive Backend & System Verification Suite.

Note on Notification Delivery Testing:
- Tests in this suite that exercise `dispatch_proactive_notification` and
  `register_notification_channel_adapter` verify backend scheduling, database state,
  quiet-hours suppression, permission enforcement, duplicate suppression, and
  SIMULATED channel adapter callbacks (`is_simulated_delivery=True`).
- They do NOT claim to trigger live Windows Action Center, Web Notification API, or
  Android NotificationManager OS popups from headless Python tests.
"""

from datetime import date, datetime, timezone
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

# Configure isolated test database before importing backend modules
_TEST_DIR = tempfile.mkdtemp(prefix="nexora_p29_test_")
_TEST_DB = Path(_TEST_DIR) / "nexora_p29_test.db"
os.environ["NEXORA_DATA_DIR"] = _TEST_DIR
os.environ["NEXORA_DB_PATH"] = str(_TEST_DB)

from app.database import get_db_connection, init_db
from app.proactive_intelligence import (
    ProactiveValidationError,
    generate_proactive_suggestions,
    init_proactive_intelligence_schema,
)
from app.smart_reminders import (
    cancel_notification,
    cancel_reminder,
    clear_notification_channel_adapters,
    complete_reminder,
    compute_next_recurrence_utc,
    confirm_contextual_workflow,
    create_contextual_workflow,
    create_reminder,
    delete_contextual_workflow,
    delete_reminder,
    dispatch_proactive_notification,
    evaluate_due_reminders,
    evaluate_scheduled_contextual_workflows,
    get_extended_intelligence_preferences,
    get_proactive_privacy_explanation,
    get_reminder,
    handle_notification_action,
    has_explicit_reminder_intent,
    init_smart_reminders_schema,
    list_contextual_workflow_runs,
    list_contextual_workflows,
    list_reminder_history,
    list_reminders,
    parse_contextual_workflow_request,
    parse_natural_language_reminder,
    pause_contextual_workflow,
    recover_missed_reminders,
    register_notification_channel_adapter,
    resolve_local_wall_time_to_utc,
    resume_contextual_workflow,
    snooze_reminder,
    trigger_contextual_workflow_event,
    update_extended_intelligence_preferences,
    update_reminder,
)
from app.task_intelligence import (
    complete_task,
    create_task,
    init_task_intelligence_schema,
)
from app.mobile_pairing import (
    PairedDevicePrincipal,
    PermissionScope,
    confirm_companion_contextual_workflow,
    create_companion_contextual_workflow,
    create_companion_reminder,
    init_mobile_companion_schema,
    list_companion_reminders,
    parse_companion_reminder,
    revoke_paired_device,
    snooze_companion_reminder,
)


class TestPhase29ProactiveAssistant(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        init_task_intelligence_schema(_TEST_DB)
        init_proactive_intelligence_schema(_TEST_DB)
        init_smart_reminders_schema(_TEST_DB)
        init_mobile_companion_schema(_TEST_DB)

    def setUp(self):
        clear_notification_channel_adapters()
        update_extended_intelligence_preferences(
            {
                "proactive_enabled": True,
                "reminders_enabled": True,
                "timezone": "UTC",
                "quiet_hours_start": 0,
                "quiet_hours_end": 0,
                "quiet_hours_allow_urgent": True,
                "in_app_notifications_enabled": True,
                "browser_notifications_enabled": False,
                "browser_permission_state": "default",
                "desktop_notifications_enabled": True,
                "android_notifications_enabled": True,
                "suggest_pending_tasks": True,
                "suggest_upcoming_reminders": True,
                "suggest_repeated_workflows": True,
                "suggest_incomplete_operations": True,
                "max_notifications_per_hour": 50,
            },
            custom_path=_TEST_DB,
        )

    def tearDown(self):
        clear_notification_channel_adapters()

    # ------------------------------------------------------------------
    # 1. Reminder Scheduling, NL Parsing & Anti-Silent-Creation Guard
    # ------------------------------------------------------------------
    def test_01_reminder_scheduling_and_anti_silent_creation(self):
        # Ordinary conversation must NEVER be flagged as explicit reminder intent
        self.assertFalse(has_explicit_reminder_intent("I need to review a document tomorrow morning."))
        self.assertFalse(has_explicit_reminder_intent("Kal subah meeting hai office mein."))

        ordinary_parse = parse_natural_language_reminder(
            "I will review the architecture document tomorrow.",
            timezone_name="Asia/Kolkata",
            ref_utc=datetime(2026, 5, 10, 8, 0, tzinfo=timezone.utc),
        )
        self.assertFalse(ordinary_parse["explicit_intent"])
        self.assertTrue(ordinary_parse["requires_confirmation"])

        # Explicit English, Hinglish, and Hindi reminder requests
        en_draft = parse_natural_language_reminder(
            "Remind me tomorrow at 9:30am to review the quarterly audit report",
            timezone_name="Asia/Kolkata",
            ref_utc=datetime(2026, 5, 10, 8, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(en_draft["explicit_intent"])
        self.assertTrue(en_draft["requires_confirmation"])
        self.assertIn("review the quarterly audit report", en_draft["title"].lower())
        self.assertEqual(en_draft["recurrence_type"], "once")

        hi_draft = parse_natural_language_reminder(
            "Mujhe kal subah 10 baje yaad dilana client ko invoice bhejna hai",
            timezone_name="Asia/Kolkata",
            ref_utc=datetime(2026, 5, 10, 8, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(hi_draft["explicit_intent"])
        self.assertTrue(hi_draft["requires_confirmation"])

        # Attempting to create a reminder without confirmation or from ordinary conversation MUST raise ProactiveValidationError
        with self.assertRaises(ProactiveValidationError):
            create_reminder(
                title="Unconfirmed silent reminder",
                due_at_utc="2026-05-11T09:30:00Z",
                confirmed=False,
                custom_path=_TEST_DB,
            )

        with self.assertRaises(ProactiveValidationError):
            create_reminder(
                title="Ordinary conversation extraction",
                due_at_utc="2026-05-11T09:30:00Z",
                confirmed=True,
                from_ordinary_conversation=True,
                custom_path=_TEST_DB,
            )

        # Confirmed creation succeeds and writes history
        created = create_reminder(
            title=en_draft["title"],
            due_at_utc=en_draft["due_at_utc"],
            timezone_name="Asia/Kolkata",
            recurrence_type="once",
            priority="high",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        self.assertEqual(created["status"], "active")
        self.assertEqual(created["timezone"], "Asia/Kolkata")
        self.assertEqual(created["priority"], "high")

        # Edit, snooze, complete, delete, and verify history
        updated = update_reminder(
            created["id"],
            {"title": "Review Q2 audit report (updated)", "priority": "urgent"},
            custom_path=_TEST_DB,
        )
        self.assertEqual(updated["title"], "Review Q2 audit report (updated)")
        self.assertEqual(updated["priority"], "urgent")

        snoozed = snooze_reminder(created["id"], snooze_minutes=20, custom_path=_TEST_DB)
        self.assertEqual(snoozed["status"], "snoozed")
        self.assertIsNotNone(snoozed["snoozed_until_utc"])
        self.assertEqual(snoozed["snooze_count"], 1)

        completed = complete_reminder(created["id"], custom_path=_TEST_DB)
        self.assertEqual(completed["status"], "completed")
        self.assertIsNotNone(completed["completed_at"])

        history = list_reminder_history(reminder_id=created["id"], custom_path=_TEST_DB)
        events = [h["event_type"] for h in history]
        self.assertIn("created", events)
        self.assertIn("updated", events)
        self.assertIn("snoozed", events)
        self.assertIn("completed", events)

        deleted = delete_reminder(created["id"], custom_path=_TEST_DB)
        self.assertTrue(deleted["deleted"])
        self.assertIsNone(get_reminder(created["id"], custom_path=_TEST_DB))

    # ------------------------------------------------------------------
    # 2. Timezone Conversions
    # ------------------------------------------------------------------
    def test_02_timezone_conversions(self):
        # Asia/Kolkata (UTC+05:30): 2026-06-15 15:00 IST -> 2026-06-15T09:30:00+00:00
        ist_res = resolve_local_wall_time_to_utc(date(2026, 6, 15), 15, 0, "Asia/Kolkata")
        self.assertEqual(ist_res["utc_dt"], datetime(2026, 6, 15, 9, 30, tzinfo=timezone.utc))
        self.assertFalse(ist_res["dst_adjusted"])

        # America/New_York (EDT, UTC-04:00 in summer): 2026-06-15 09:00 EDT -> 2026-06-15T13:00:00+00:00
        ny_summer = resolve_local_wall_time_to_utc(date(2026, 6, 15), 9, 0, "America/New_York")
        self.assertEqual(ny_summer["utc_dt"], datetime(2026, 6, 15, 13, 0, tzinfo=timezone.utc))

        # America/New_York (EST, UTC-05:00 in winter): 2026-01-15 09:00 EST -> 2026-01-15T14:00:00+00:00
        ny_winter = resolve_local_wall_time_to_utc(date(2026, 1, 15), 9, 0, "America/New_York")
        self.assertEqual(ny_winter["utc_dt"], datetime(2026, 1, 15, 14, 0, tzinfo=timezone.utc))

        # Europe/London (BST, UTC+01:00 in summer): 2026-07-01 10:00 BST -> 2026-07-01T09:00:00+00:00
        lon_summer = resolve_local_wall_time_to_utc(date(2026, 7, 1), 10, 0, "Europe/London")
        self.assertEqual(lon_summer["utc_dt"], datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc))

    # ------------------------------------------------------------------
    # 3. Daylight-Saving Transitions (Spring-Forward Gap & Fall-Back Fold)
    # ------------------------------------------------------------------
    def test_03_daylight_saving_transitions(self):
        # US Spring-Forward 2026: Sunday, March 8, 2026 at 02:00 local clocks jump to 03:00 EDT.
        # 02:30 local time does NOT exist; solver must detect spring_forward_gap and shift forward safely to 07:30 UTC.
        gap = resolve_local_wall_time_to_utc(date(2026, 3, 8), 2, 30, "America/New_York")
        self.assertTrue(gap["dst_adjusted"])
        self.assertEqual(gap["dst_transition"], "spring_forward_gap")
        self.assertEqual(gap["utc_dt"], datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc))

        # US Fall-Back 2026: Sunday, November 1, 2026 at 01:30 local occurs twice (EDT fold=0 and EST fold=1).
        fold0 = resolve_local_wall_time_to_utc(date(2026, 11, 1), 1, 30, "America/New_York", prefer_fold=0)
        fold1 = resolve_local_wall_time_to_utc(date(2026, 11, 1), 1, 30, "America/New_York", prefer_fold=1)
        self.assertEqual(fold0["dst_transition"], "fall_back_overlap")
        self.assertEqual(fold1["dst_transition"], "fall_back_overlap")
        self.assertEqual(fold0["utc_dt"], datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc))  # EDT (UTC-4)
        self.assertEqual(fold1["utc_dt"], datetime(2026, 11, 1, 6, 30, tzinfo=timezone.utc))  # EST (UTC-5)

        # Daily recurring reminder at 09:00 America/New_York across March 7 -> March 8 DST transition:
        # 2026-03-07 09:00 EST is 14:00Z; next day 2026-03-08 09:00 EDT must be 13:00Z (preserving wall clock 09:00).
        next_across_dst = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 3, 7, 14, 0, tzinfo=timezone.utc),
            recurrence_type="daily",
            timezone_name="America/New_York",
            local_time_spec="09:00",
        )
        self.assertEqual(next_across_dst, datetime(2026, 3, 8, 13, 0, tzinfo=timezone.utc))

    # ------------------------------------------------------------------
    # 4. Recurring Schedules (daily, weekdays, weekly, monthly, interval, cron)
    # ------------------------------------------------------------------
    def test_04_recurring_schedules(self):
        # Weekdays: Friday 2026-05-08T09:00:00Z -> Monday 2026-05-11T09:00:00Z
        next_weekday = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 5, 8, 9, 0, tzinfo=timezone.utc),
            recurrence_type="weekdays",
            timezone_name="UTC",
            local_time_spec="09:00",
        )
        self.assertEqual(next_weekday, datetime(2026, 5, 11, 9, 0, tzinfo=timezone.utc))

        # Weekly: 2026-05-08T09:00:00Z -> 2026-05-15T09:00:00Z
        next_weekly = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 5, 8, 9, 0, tzinfo=timezone.utc),
            recurrence_type="weekly",
            timezone_name="UTC",
            local_time_spec="09:00",
        )
        self.assertEqual(next_weekly, datetime(2026, 5, 15, 9, 0, tzinfo=timezone.utc))

        # Monthly end-of-month clamping: Jan 31 -> Feb 28 (2026 is non-leap year)
        next_monthly = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 1, 31, 10, 0, tzinfo=timezone.utc),
            recurrence_type="monthly",
            timezone_name="UTC",
            local_time_spec="10:00",
        )
        self.assertEqual(next_monthly, datetime(2026, 2, 28, 10, 0, tzinfo=timezone.utc))

        # Interval: every 45 minutes
        next_interval = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 5, 8, 9, 0, tzinfo=timezone.utc),
            recurrence_type="interval",
            timezone_name="UTC",
            recurrence_config={"interval_minutes": 45},
        )
        self.assertEqual(next_interval, datetime(2026, 5, 8, 9, 45, tzinfo=timezone.utc))

        # Cron: "30 14 * * 1-5" from Friday 15:00 UTC -> next Monday 14:30 UTC
        next_cron = compute_next_recurrence_utc(
            current_due_utc=datetime(2026, 5, 8, 15, 0, tzinfo=timezone.utc),
            recurrence_type="cron",
            timezone_name="UTC",
            recurrence_config={"cron_expr": "30 14 * * 1-5"},
        )
        self.assertEqual(next_cron, datetime(2026, 5, 11, 14, 30, tzinfo=timezone.utc))

        # Recurring reminder auto-advances when completed
        rec = create_reminder(
            title="Daily standup sync",
            due_at_utc="2026-05-10T09:00:00+00:00",
            timezone_name="UTC",
            recurrence_type="daily",
            local_time_spec="09:00",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        completed_rec = complete_reminder(
            rec["id"],
            ref_utc=datetime(2026, 5, 10, 9, 5, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        self.assertEqual(completed_rec["status"], "active")
        self.assertEqual(completed_rec["due_at_utc"], "2026-05-11T09:00:00+00:00")

    # ------------------------------------------------------------------
    # 5. Duplicate Suppression
    # ------------------------------------------------------------------
    def test_05_duplicate_suppression(self):
        slot = "p29:dedup:slot:001"
        first = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Scheduled backup verification",
            body="Check backup logs.",
            slot_key=slot,
            ref_utc=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        self.assertFalse(first["duplicate_suppressed"])
        self.assertIn("delivered", first["delivery_status"])

        second = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Scheduled backup verification",
            body="Check backup logs.",
            slot_key=slot,
            ref_utc=datetime(2026, 5, 10, 12, 1, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        self.assertTrue(second["duplicate_suppressed"])
        self.assertEqual(first["id"], second["id"])

        # Due reminder evaluation fires once and suppresses duplicate ticks for the same due slot
        due_rem = create_reminder(
            title="Submit security checklist",
            due_at_utc="2026-05-10T11:58:00+00:00",
            timezone_name="UTC",
            recurrence_type="once",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        eval1 = evaluate_due_reminders(
            ref_utc=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        fired_ids_1 = [r["reminder_id"] for r in eval1["fired"]]
        self.assertIn(due_rem["id"], fired_ids_1)

        eval2 = evaluate_due_reminders(
            ref_utc=datetime(2026, 5, 10, 12, 1, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        fired_ids_2 = [r["reminder_id"] for r in eval2["fired"] + eval2["recovered"]]
        self.assertNotIn(due_rem["id"], fired_ids_2)

    # ------------------------------------------------------------------
    # 6. Restart & Missed-Reminder Recovery
    # ------------------------------------------------------------------
    def test_06_restart_missed_reminder_recovery(self):
        missed = create_reminder(
            title="Call tax advisor after system offline",
            due_at_utc="2026-05-10T07:00:00+00:00",
            timezone_name="UTC",
            recurrence_type="once",
            priority="high",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        recovery = recover_missed_reminders(
            ref_utc=datetime(2026, 5, 10, 10, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        recovered_ids = [item["reminder_id"] for item in recovery["recovered"]]
        self.assertIn(missed["id"], recovered_ids)

        hist = list_reminder_history(reminder_id=missed["id"], custom_path=_TEST_DB)
        self.assertTrue(any(h["event_type"] == "missed_recovered" for h in hist))

        # Running recovery again immediately does not re-trigger the already recovered slot
        recovery_again = recover_missed_reminders(
            ref_utc=datetime(2026, 5, 10, 10, 5, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        recovered_ids_again = [item["reminder_id"] for item in recovery_again["recovered"]]
        self.assertNotIn(missed["id"], recovered_ids_again)

    # ------------------------------------------------------------------
    # 7. Notification Permissions Enforcement
    # ------------------------------------------------------------------
    def test_07_notification_permission_enforcement(self):
        update_extended_intelligence_preferences(
            {
                "in_app_notifications_enabled": True,
                "browser_notifications_enabled": True,
                "browser_permission_state": "denied",
                "desktop_notifications_enabled": False,
                "android_notifications_enabled": False,
            },
            custom_path=_TEST_DB,
        )
        res = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Permission test notification",
            body="Browser permission is denied.",
            slot_key="p29:perm:test:01",
            ref_utc=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        channels = res["channel_results"]
        self.assertEqual(channels["web_browser"]["status"], "permission_denied")
        self.assertFalse(channels["web_browser"]["delivered"])
        self.assertEqual(channels["in_app"]["status"], "delivered_in_app")
        self.assertEqual(res["delivery_status"], "delivered_partial_error")

    # ------------------------------------------------------------------
    # 8. Quiet Hours & Urgent Priority Override
    # ------------------------------------------------------------------
    def test_08_quiet_hours_and_urgent_override(self):
        update_extended_intelligence_preferences(
            {
                "quiet_hours_start": 22,
                "quiet_hours_end": 7,
                "quiet_hours_allow_urgent": True,
                "timezone": "UTC",
            },
            custom_path=_TEST_DB,
        )
        # 23:15 UTC is inside 22:00-07:00 quiet hours
        quiet_time = datetime(2026, 5, 10, 23, 15, tzinfo=timezone.utc)

        normal_res = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Normal priority during quiet hours",
            body="Should be suppressed during quiet hours.",
            priority="normal",
            slot_key="p29:quiet:normal:01",
            ref_utc=quiet_time,
            custom_path=_TEST_DB,
        )
        self.assertEqual(normal_res["delivery_status"], "suppressed_quiet_hours")

        urgent_res = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Urgent security alert during quiet hours",
            body="Urgent override enabled.",
            priority="urgent",
            slot_key="p29:quiet:urgent:01",
            ref_utc=quiet_time,
            custom_path=_TEST_DB,
        )
        self.assertIn("delivered", urgent_res["delivery_status"])

        # When quiet_hours_allow_urgent=False, even urgent notifications are suppressed
        update_extended_intelligence_preferences(
            {"quiet_hours_allow_urgent": False},
            custom_path=_TEST_DB,
        )
        urgent_blocked = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Urgent alert when urgent override is disabled",
            body="Should also be suppressed.",
            priority="urgent",
            slot_key="p29:quiet:urgent:02",
            ref_utc=quiet_time,
            custom_path=_TEST_DB,
        )
        self.assertEqual(urgent_blocked["delivery_status"], "suppressed_quiet_hours")

    # ------------------------------------------------------------------
    # 9. User Opt-Out & Transparent Privacy Explanation
    # ------------------------------------------------------------------
    def test_09_user_opt_out_and_privacy_transparency(self):
        create_reminder(
            title="Prepare board deck",
            due_at_utc="2026-05-10T12:15:00+00:00",
            timezone_name="UTC",
            recurrence_type="once",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        now_ref = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)

        # Disable upcoming reminder suggestions specifically
        update_extended_intelligence_preferences(
            {
                "proactive_enabled": True,
                "suggest_upcoming_reminders": False,
            },
            custom_path=_TEST_DB,
        )
        gen_partial = generate_proactive_suggestions(ref_utc=now_ref, custom_path=_TEST_DB)
        types_generated = [s["suggestion_type"] for s in gen_partial]
        self.assertNotIn("upcoming_reminder", types_generated)

        # Global opt-out disables all proactive notifications and suggestions
        update_extended_intelligence_preferences(
            {"proactive_enabled": False, "reminders_enabled": False},
            custom_path=_TEST_DB,
        )
        gen_disabled = generate_proactive_suggestions(ref_utc=now_ref, custom_path=_TEST_DB)
        self.assertEqual(gen_disabled, [])

        notif_disabled = dispatch_proactive_notification(
            notification_type="proactive_suggestion",
            title="Should be blocked by global opt-out",
            body="Proactive is disabled.",
            slot_key="p29:optout:01",
            ref_utc=now_ref,
            custom_path=_TEST_DB,
        )
        self.assertTrue(notif_disabled["suppressed"])
        self.assertEqual(notif_disabled["delivery_status"], "suppressed_opt_out")

        privacy = get_proactive_privacy_explanation(custom_path=_TEST_DB)
        self.assertFalse(privacy["proactive_enabled"])
        self.assertGreaterEqual(len(privacy["local_data_sources_used"]), 4)
        self.assertGreaterEqual(len(privacy["strictly_never_monitored"]), 4)
        self.assertGreaterEqual(len(privacy["confirmation_guarantees"]), 4)

    # ------------------------------------------------------------------
    # 10. Contextual Workflows & Explicit Approval Gates
    # ------------------------------------------------------------------
    def test_10_contextual_workflows_approval_and_execution(self):
        # Verify all 4 required natural-language contextual workflow examples
        p1 = parse_contextual_workflow_request("Remind me tomorrow to review a document.")
        self.assertEqual(p1["trigger_type"], "reminder_schedule")
        self.assertTrue(p1["requires_confirmation"])

        p2 = parse_contextual_workflow_request("Notify me when an approved scheduled task finishes.")
        self.assertEqual(p2["trigger_type"], "event_task_completed")
        self.assertTrue(p2["requires_confirmation"])

        p3 = parse_contextual_workflow_request("Repeat an approved workflow every weekday.")
        self.assertEqual(p3["trigger_type"], "schedule_weekdays")
        self.assertTrue(p3["requires_confirmation"])

        p4 = parse_contextual_workflow_request("Alert me when a paired device disconnects.")
        self.assertEqual(p4["trigger_type"], "event_device_disconnected")
        self.assertTrue(p4["requires_confirmation"])

        # Create workflow in pending_confirmation state
        wf_task = create_contextual_workflow(
            natural_language_prompt="Notify me when an approved scheduled task finishes.",
            confirmed=False,
            custom_path=_TEST_DB,
        )
        self.assertEqual(wf_task["status"], "pending_confirmation")
        self.assertFalse(wf_task["confirmed_by_user"])

        # Unconfirmed workflow MUST NOT trigger when event fires
        unconfirmed_fire = trigger_contextual_workflow_event(
            trigger_type="event_task_completed",
            event_payload={"task_id": "t-1", "title": "Nightly indexing"},
            custom_path=_TEST_DB,
        )
        self.assertEqual(len(unconfirmed_fire), 0)

        # Confirm workflow explicitly
        confirmed_wf = confirm_contextual_workflow(wf_task["id"], custom_path=_TEST_DB)
        self.assertEqual(confirmed_wf["status"], "active")
        self.assertTrue(confirmed_wf["confirmed_by_user"])

        # Completing a task in task_intelligence triggers the confirmed workflow
        t = create_task(title="Approved database compaction", custom_path=_TEST_DB)
        complete_task(t["id"], custom_path=_TEST_DB)
        runs = list_contextual_workflow_runs(workflow_id=wf_task["id"], custom_path=_TEST_DB)
        self.assertGreaterEqual(len(runs), 1)
        self.assertIn("Approved database compaction", runs[0]["output_summary"])

        # Pause and resume workflow
        paused = pause_contextual_workflow(wf_task["id"], custom_path=_TEST_DB)
        self.assertEqual(paused["status"], "paused")
        t2 = create_task(title="Task while paused", custom_path=_TEST_DB)
        complete_task(t2["id"], custom_path=_TEST_DB)
        runs_after_pause = list_contextual_workflow_runs(workflow_id=wf_task["id"], custom_path=_TEST_DB)
        self.assertEqual(len(runs_after_pause), len(runs))

        resumed = resume_contextual_workflow(wf_task["id"], custom_path=_TEST_DB)
        self.assertEqual(resumed["status"], "active")

        # Paired device disconnection workflow
        wf_dev = create_contextual_workflow(
            natural_language_prompt="Alert me when a paired device disconnects.",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        self.assertEqual(wf_dev["status"], "active")

        # Insert a paired device and revoke it to verify event_device_disconnected trigger
        test_dev_id = "dev_p29_pixel9pro"
        with get_db_connection(_TEST_DB) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO paired_devices(
                    device_id, device_name, platform, created_at, credential_hash,
                    credential_version, credential_expires_at, permission_scopes, status
                ) VALUES (?,?,?,?,?,1,?,?,'active')""",
                (
                    test_dev_id,
                    "Pixel 9 Pro Companion",
                    "android",
                    "2026-05-10T08:00:00Z",
                    "hash_stub",
                    time.time() + 86400,
                    json.dumps([PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS]),
                ),
            )
            conn.commit()

        revoke_paired_device(test_dev_id, actor_id="primary_owner", custom_db_path=_TEST_DB)
        dev_runs = list_contextual_workflow_runs(workflow_id=wf_dev["id"], custom_path=_TEST_DB)
        self.assertGreaterEqual(len(dev_runs), 1)
        self.assertIn("Pixel 9 Pro Companion", dev_runs[0]["output_summary"])

        # Weekday scheduled contextual workflow evaluation on a Tuesday (weekday)
        wf_weekday = create_contextual_workflow(
            natural_language_prompt="Repeat an approved workflow every weekday.",
            confirmed=True,
            ref_utc=datetime(2026, 5, 11, 8, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        tuesday_10am = datetime(2026, 5, 12, 10, 5, tzinfo=timezone.utc)
        sched_res = evaluate_scheduled_contextual_workflows(ref_utc=tuesday_10am, custom_path=_TEST_DB)
        self.assertTrue(any(item["workflow_id"] == wf_weekday["id"] for item in sched_res))

        # Delete workflow
        del_res = delete_contextual_workflow(wf_weekday["id"], custom_path=_TEST_DB)
        self.assertTrue(del_res["deleted"])

    # ------------------------------------------------------------------
    # 11. Cancellation & Actionable Notification Handling
    # ------------------------------------------------------------------
    def test_11_cancellation_and_actionable_notifications(self):
        rem = create_reminder(
            title="Actionable reminder test",
            due_at_utc="2026-05-10T11:55:00+00:00",
            timezone_name="UTC",
            recurrence_type="once",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        eval_res = evaluate_due_reminders(
            ref_utc=datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        trig = next(
            item
            for item in (eval_res["fired"] + eval_res["recovered"])
            if item["reminder_id"] == rem["id"]
        )
        notif_id = trig["notification_id"]

        # Snooze via notification action
        snooze_act = handle_notification_action(
            notif_id,
            action="snooze",
            params={"snooze_minutes": 15},
            custom_path=_TEST_DB,
        )
        self.assertEqual(snooze_act["action_executed"], "snooze")
        self.assertEqual(snooze_act["target_result"]["status"], "snoozed")

        # Complete via notification action
        complete_act = handle_notification_action(
            notif_id,
            action="complete",
            custom_path=_TEST_DB,
        )
        self.assertEqual(complete_act["action_executed"], "complete")
        self.assertEqual(complete_act["target_result"]["status"], "completed")

        # Cancel notification directly
        notif2 = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Cancellable notification",
            body="Will be cancelled.",
            slot_key="p29:cancel:01",
            ref_utc=datetime(2026, 5, 10, 12, 5, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        cancelled_notif = cancel_notification(notif2["id"], custom_path=_TEST_DB)
        self.assertEqual(cancelled_notif["delivery_status"], "cancelled")
        self.assertIsNotNone(cancelled_notif["cancelled_at"])

        # Cancel a scheduled reminder
        rem2 = create_reminder(
            title="Reminder to cancel",
            due_at_utc="2026-05-12T10:00:00+00:00",
            timezone_name="UTC",
            confirmed=True,
            custom_path=_TEST_DB,
        )
        cancelled_rem = cancel_reminder(rem2["id"], custom_path=_TEST_DB)
        self.assertEqual(cancelled_rem["status"], "cancelled")

    # ------------------------------------------------------------------
    # 12. Failed Notification Delivery (Simulated Adapter vs Real OS)
    # ------------------------------------------------------------------
    def test_12_failed_notification_delivery_simulated_adapter(self):
        update_extended_intelligence_preferences(
            {
                "in_app_notifications_enabled": False,
                "browser_notifications_enabled": False,
                "desktop_notifications_enabled": True,
                "android_notifications_enabled": False,
            },
            custom_path=_TEST_DB,
        )

        def _failing_simulated_windows_adapter(payload, prefs):
            raise RuntimeError("Simulated Windows IPC notification bridge unavailable")

        register_notification_channel_adapter("windows_desktop", _failing_simulated_windows_adapter)

        failed_res = dispatch_proactive_notification(
            notification_type="smart_reminder",
            title="Simulated failure test",
            body="Testing adapter failure recording.",
            slot_key="p29:fail:sim:01",
            ref_utc=datetime(2026, 5, 10, 12, 10, tzinfo=timezone.utc),
            custom_path=_TEST_DB,
        )
        self.assertTrue(failed_res["is_simulated_delivery"])
        self.assertEqual(failed_res["delivery_status"], "failed")
        self.assertIn("Simulated Windows IPC notification bridge unavailable", failed_res["last_error"])
        self.assertEqual(failed_res["channel_results"]["windows_desktop"]["status"], "failed")
        self.assertTrue(failed_res["channel_results"]["windows_desktop"]["simulated"])

    # ------------------------------------------------------------------
    # 13. Android Companion Smart Reminders & Workflow Endpoints
    # ------------------------------------------------------------------
    def test_13_android_companion_proactive_endpoints(self):
        principal = PairedDevicePrincipal(
            device_id="dev_p29_galaxy_s25",
            device_name="Samsung Galaxy S25",
            platform="android",
            scopes=(PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS),
            credential_version=1,
            expires_at=time.time() + 3600,
        )

        draft = parse_companion_reminder(
            principal=principal,
            text="Remind me tomorrow at 8:00am to check server logs",
            timezone_name="Asia/Kolkata",
        )
        self.assertTrue(draft["requires_confirmation"])

        created = create_companion_reminder(
            principal=principal,
            title=draft["title"],
            due_at_utc=draft["due_at_utc"],
            timezone_name="Asia/Kolkata",
            recurrence_type="once",
            confirmed=True,
            custom_db_path=_TEST_DB,
        )
        self.assertEqual(created["status"], "active")

        listed = list_companion_reminders(principal=principal, custom_db_path=_TEST_DB)
        self.assertTrue(any(r["id"] == created["id"] for r in listed))

        snoozed = snooze_companion_reminder(
            principal=principal,
            reminder_id=created["id"],
            snooze_minutes=10,
            custom_db_path=_TEST_DB,
        )
        self.assertEqual(snoozed["status"], "snoozed")

        wf_created = create_companion_contextual_workflow(
            principal=principal,
            natural_language_prompt="Notify me when an approved scheduled task finishes.",
            confirmed=False,
            custom_db_path=_TEST_DB,
        )
        self.assertEqual(wf_created["status"], "pending_confirmation")

        wf_confirmed = confirm_companion_contextual_workflow(
            principal=principal,
            workflow_id=wf_created["id"],
            custom_db_path=_TEST_DB,
        )
        self.assertEqual(wf_confirmed["status"], "active")


if __name__ == "__main__":
    unittest.main()
