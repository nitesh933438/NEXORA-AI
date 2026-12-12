import { describe, expect, test } from "bun:test";
import {
  formatNotificationDeliveryStatus,
  formatReminderRecurrenceLabel,
  formatWorkflowTriggerLabel,
  isReminderOverdue,
} from "../frontend/src/utils/chatStream";

describe("Phase 29 Proactive Assistant & Smart Workflows Frontend Utilities", () => {
  test("formatReminderRecurrenceLabel formats all supported recurrence modes", () => {
    expect(formatReminderRecurrenceLabel("once")).toBe("One-time");
    expect(formatReminderRecurrenceLabel("daily")).toBe("Daily");
    expect(formatReminderRecurrenceLabel("weekdays")).toBe("Every Weekday (Mon–Fri)");
    expect(formatReminderRecurrenceLabel("weekly")).toBe("Weekly");
    expect(formatReminderRecurrenceLabel("monthly")).toBe("Monthly");
    expect(formatReminderRecurrenceLabel("interval", { interval_minutes: 30 })).toBe("Every 30m");
    expect(formatReminderRecurrenceLabel("interval", { interval_minutes: 120 })).toBe("Every 2h");
    expect(formatReminderRecurrenceLabel("cron", { cron_expr: "0 9 * * 1-5" })).toBe("Cron (0 9 * * 1-5)");
  });

  test("isReminderOverdue identifies overdue active/snoozed reminders accurately", () => {
    const nowMs = Date.parse("2026-05-10T12:00:00Z");
    expect(
      isReminderOverdue(
        { status: "active", next_fire_at_utc: "2026-05-10T11:30:00Z" },
        nowMs
      )
    ).toBe(true);

    expect(
      isReminderOverdue(
        { status: "active", next_fire_at_utc: "2026-05-10T12:30:00Z" },
        nowMs
      )
    ).toBe(false);

    expect(
      isReminderOverdue(
        { status: "completed", next_fire_at_utc: "2026-05-10T11:30:00Z" },
        nowMs
      )
    ).toBe(false);
  });

  test("formatWorkflowTriggerLabel returns clear human-readable labels for contextual triggers", () => {
    expect(formatWorkflowTriggerLabel("reminder_schedule")).toBe("Scheduled Time Trigger");
    expect(formatWorkflowTriggerLabel("event_task_completed")).toBe("When Approved Task Completes");
    expect(formatWorkflowTriggerLabel("schedule_weekdays")).toBe("Every Weekday Schedule");
    expect(formatWorkflowTriggerLabel("event_device_disconnected")).toBe("On Paired Device Disconnect");
  });

  test("formatNotificationDeliveryStatus distinguishes delivered, suppressed, failed, and cancelled states", () => {
    expect(formatNotificationDeliveryStatus("delivered_in_app")).toBe("Delivered");
    expect(formatNotificationDeliveryStatus("suppressed_quiet_hours")).toBe("Deferred (Quiet Hours)");
    expect(formatNotificationDeliveryStatus("failed")).toBe("Delivery Failed");
    expect(formatNotificationDeliveryStatus("cancelled")).toBe("Cancelled");
  });
});
