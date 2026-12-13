import test, { describe } from "node:test";
import assert from "node:assert";
import {
  formatNotificationDeliveryStatus,
  formatReminderRecurrenceLabel,
  formatWorkflowTriggerLabel,
  isReminderOverdue,
} from "../frontend/src/utils/chatStream";

describe("Phase 29 Proactive Assistant & Smart Workflows Frontend Utilities", () => {
  test("formatReminderRecurrenceLabel formats all supported recurrence modes", () => {
    assert.strictEqual(formatReminderRecurrenceLabel("once"), "One-time");
    assert.strictEqual(formatReminderRecurrenceLabel("daily"), "Daily");
    assert.strictEqual(formatReminderRecurrenceLabel("weekdays"), "Every Weekday (Mon–Fri)");
    assert.strictEqual(formatReminderRecurrenceLabel("weekly"), "Weekly");
    assert.strictEqual(formatReminderRecurrenceLabel("monthly"), "Monthly");
    assert.strictEqual(formatReminderRecurrenceLabel("interval", { interval_minutes: 30 }), "Every 30m");
    assert.strictEqual(formatReminderRecurrenceLabel("interval", { interval_minutes: 120 }), "Every 2h");
    assert.strictEqual(formatReminderRecurrenceLabel("cron", { cron_expr: "0 9 * * 1-5" }), "Cron (0 9 * * 1-5)");
  });

  test("isReminderOverdue identifies overdue active/snoozed reminders accurately", () => {
    const nowMs = Date.parse("2026-05-10T12:00:00Z");
    assert.strictEqual(
      isReminderOverdue(
        { status: "active", next_fire_at_utc: "2026-05-10T11:30:00Z" },
        nowMs
      ),
      true
    );

    assert.strictEqual(
      isReminderOverdue(
        { status: "active", next_fire_at_utc: "2026-05-10T12:30:00Z" },
        nowMs
      ),
      false
    );

    assert.strictEqual(
      isReminderOverdue(
        { status: "completed", next_fire_at_utc: "2026-05-10T11:30:00Z" },
        nowMs
      ),
      false
    );
  });

  test("formatWorkflowTriggerLabel returns clear human-readable labels for contextual triggers", () => {
    assert.strictEqual(formatWorkflowTriggerLabel("reminder_schedule"), "Scheduled Time Trigger");
    assert.strictEqual(formatWorkflowTriggerLabel("event_task_completed"), "When Approved Task Completes");
    assert.strictEqual(formatWorkflowTriggerLabel("schedule_weekdays"), "Every Weekday Schedule");
    assert.strictEqual(formatWorkflowTriggerLabel("event_device_disconnected"), "On Paired Device Disconnect");
  });

  test("formatNotificationDeliveryStatus distinguishes delivered, suppressed, failed, and cancelled states", () => {
    assert.strictEqual(formatNotificationDeliveryStatus("delivered_in_app"), "Delivered");
    assert.strictEqual(formatNotificationDeliveryStatus("suppressed_quiet_hours"), "Deferred (Quiet Hours)");
    assert.strictEqual(formatNotificationDeliveryStatus("failed"), "Delivery Failed");
    assert.strictEqual(formatNotificationDeliveryStatus("cancelled"), "Cancelled");
  });
});
