"""Phase 29 — Proactive AI, Personal Assistant, Smart Reminders & Contextual Workflows.

Provides:
- Natural-language reminder parsing (English, Hindi, Hinglish) with explicit confirmation gate
  (NEVER silently creates reminders from ordinary conversation).
- Timezone-aware & DST-safe scheduling (ZoneInfo IANA timezones, spring-forward gap &
  fall-back fold handling, wall-clock preservation across DST transitions).
- One-time and recurring reminders (once, daily, weekdays, weekly, monthly, interval, cron).
- Reminder editing, deletion, snooze, completion, persistent history, and missed-reminder recovery.
- User-controlled Contextual Workflows ("Remind me tomorrow to review a document",
  "Notify me when an approved scheduled task finishes", "Repeat an approved workflow every weekday",
  "Alert me when a paired device disconnects") requiring explicit user confirmation before activation,
  with pause, resume, delete, and deduplicated execution tracking.
- Multi-channel notification routing (Web in-app/browser, Windows desktop, Android companion)
  with priority levels, quiet hours, rate limits, duplicate suppression, actionable buttons,
  safe cancellation, and honest delivery/failure tracking (distinguishing simulated adapter
  tests from real OS notification dispatch).
"""

from __future__ import annotations

import calendar
import json
import logging
import re
import sqlite3
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

try:
    from .database import DB_PATH, db
    from .proactive_intelligence import (
        ProactiveValidationError,
        _sanitize_text,
        get_intelligence_preferences,
        init_proactive_intelligence_schema,
        is_in_quiet_hours,
        now_iso,
        now_utc,
        parse_iso_utc,
        to_local_dt,
        validate_timezone,
    )
except ImportError:
    from backend.app.database import DB_PATH, db
    from backend.app.proactive_intelligence import (
        ProactiveValidationError,
        _sanitize_text,
        get_intelligence_preferences,
        init_proactive_intelligence_schema,
        is_in_quiet_hours,
        now_iso,
        now_utc,
        parse_iso_utc,
        to_local_dt,
        validate_timezone,
    )

logger = logging.getLogger(__name__)

VALID_RECURRENCE_TYPES = (
    "once",
    "daily",
    "weekdays",
    "weekly",
    "monthly",
    "interval",
    "cron",
)

VALID_REMINDER_PRIORITIES = ("low", "normal", "high", "urgent")
VALID_REMINDER_STATUSES = ("active", "snoozed", "completed", "cancelled", "expired")

VALID_WORKFLOW_TRIGGERS = (
    "reminder_schedule",
    "event_task_completed",
    "schedule_weekdays",
    "event_device_disconnected",
    "schedule_recurring",
)

VALID_WORKFLOW_ACTIONS = (
    "create_reminder_alert",
    "send_notification",
    "run_approved_workflow",
    "create_task",
)

VALID_WORKFLOW_STATUSES = (
    "pending_confirmation",
    "active",
    "paused",
    "cancelled",
    "completed",
)

VALID_NOTIFICATION_PRIORITIES = ("low", "normal", "high", "urgent")

# Optional pluggable delivery adapters for testing or live OS bridge hooks.
# Each adapter receives `(notification_dict, prefs_dict)` and returns:
# `{"delivered": bool, "status": str, "simulated": bool, "error": Optional[str]}`
_NOTIFICATION_CHANNEL_ADAPTERS: dict[str, Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]] = {}


def register_notification_channel_adapter(
    channel: str,
    adapter: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]],
) -> None:
    """Register a custom or simulated channel delivery adapter (e.g. desktop, android, browser)."""
    _NOTIFICATION_CHANNEL_ADAPTERS[channel] = adapter


def unregister_notification_channel_adapter(channel: str) -> None:
    """Remove a custom or simulated channel delivery adapter."""
    _NOTIFICATION_CHANNEL_ADAPTERS.pop(channel, None)


def clear_notification_channel_adapters() -> None:
    """Clear all custom channel adapters."""
    _NOTIFICATION_CHANNEL_ADAPTERS.clear()


# =====================================================================
# SCHEMA & SAFE MIGRATION
# =====================================================================


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {r["name"] for r in rows}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_smart_reminders_schema(custom_path: Optional[Path] = None) -> None:
    """Initialize Phase 29 Smart Reminders, Contextual Workflows, and extended Preferences/Notification columns."""
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        # 1. Extend intelligence_preferences safely
        _ensure_column(conn, "intelligence_preferences", "reminders_enabled", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "suggest_pending_tasks", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "suggest_upcoming_reminders", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "suggest_repeated_workflows", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "suggest_incomplete_operations", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "desktop_notifications_enabled", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "intelligence_preferences", "android_notifications_enabled", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "intelligence_preferences", "max_notifications_per_hour", "INTEGER NOT NULL DEFAULT 10")
        _ensure_column(conn, "intelligence_preferences", "quiet_hours_allow_urgent", "INTEGER NOT NULL DEFAULT 0")

        # 2. Extend proactive_notifications safely
        _ensure_column(conn, "proactive_notifications", "priority", "TEXT NOT NULL DEFAULT 'normal'")
        _ensure_column(conn, "proactive_notifications", "actions_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "proactive_notifications", "target_type", "TEXT")
        _ensure_column(conn, "proactive_notifications", "target_id", "TEXT")
        _ensure_column(conn, "proactive_notifications", "cancelled_at", "TEXT")
        _ensure_column(conn, "proactive_notifications", "delivery_attempts", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "proactive_notifications", "last_error", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "proactive_notifications", "channels_json", "TEXT NOT NULL DEFAULT '[\"in_app\"]'")
        _ensure_column(conn, "proactive_notifications", "is_simulated_delivery", "INTEGER NOT NULL DEFAULT 0")

        # 3. Smart Reminders table
        conn.execute(
            """CREATE TABLE IF NOT EXISTS smart_reminders (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                due_at_utc TEXT NOT NULL,
                local_time_spec TEXT NOT NULL DEFAULT '09:00',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                recurrence_type TEXT NOT NULL DEFAULT 'once'
                    CHECK(recurrence_type IN ('once','daily','weekdays','weekly','monthly','interval','cron')),
                recurrence_config_json TEXT NOT NULL DEFAULT '{}',
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK(priority IN ('low','normal','high','urgent')),
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active','snoozed','completed','cancelled','expired')),
                snoozed_until_utc TEXT,
                snooze_count INTEGER NOT NULL DEFAULT 0,
                last_fired_at_utc TEXT,
                last_fired_slot_key TEXT,
                next_fire_at_utc TEXT NOT NULL,
                source_channel TEXT NOT NULL DEFAULT 'web',
                created_by_device_id TEXT,
                project_id TEXT,
                task_id TEXT,
                confirmed_by_user INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT
            )"""
        )

        # 4. Reminder History table
        conn.execute(
            """CREATE TABLE IF NOT EXISTS reminder_history (
                id TEXT PRIMARY KEY,
                reminder_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                scheduled_for_utc TEXT,
                occurred_at_utc TEXT NOT NULL,
                slot_key TEXT UNIQUE,
                notification_id TEXT,
                details TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(reminder_id) REFERENCES smart_reminders(id) ON DELETE CASCADE
            )"""
        )

        # 5. Contextual Workflows table
        conn.execute(
            """CREATE TABLE IF NOT EXISTS contextual_workflows (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                natural_language_prompt TEXT NOT NULL DEFAULT '',
                trigger_type TEXT NOT NULL
                    CHECK(trigger_type IN (
                        'reminder_schedule',
                        'event_task_completed',
                        'schedule_weekdays',
                        'event_device_disconnected',
                        'schedule_recurring'
                    )),
                trigger_config_json TEXT NOT NULL DEFAULT '{}',
                action_type TEXT NOT NULL
                    CHECK(action_type IN (
                        'create_reminder_alert',
                        'send_notification',
                        'run_approved_workflow',
                        'create_task'
                    )),
                action_config_json TEXT NOT NULL DEFAULT '{}',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                status TEXT NOT NULL DEFAULT 'pending_confirmation'
                    CHECK(status IN ('pending_confirmation','active','paused','cancelled','completed')),
                confirmed_by_user INTEGER NOT NULL DEFAULT 0,
                confirmed_at TEXT,
                next_run_at_utc TEXT,
                last_run_at_utc TEXT,
                last_run_status TEXT,
                run_count INTEGER NOT NULL DEFAULT 0,
                failure_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_by_device_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )

        # 6. Contextual Workflow Runs table
        conn.execute(
            """CREATE TABLE IF NOT EXISTS contextual_workflow_runs (
                id TEXT PRIMARY KEY,
                workflow_id TEXT NOT NULL,
                slot_key TEXT NOT NULL UNIQUE,
                trigger_event TEXT NOT NULL,
                status TEXT NOT NULL,
                retry_count INTEGER NOT NULL DEFAULT 0,
                notification_id TEXT,
                output_summary TEXT NOT NULL DEFAULT '',
                error_detail TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                FOREIGN KEY(workflow_id) REFERENCES contextual_workflows(id) ON DELETE CASCADE
            )"""
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_smart_reminders_status_next ON smart_reminders(status, next_fire_at_utc);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reminder_history_rid ON reminder_history(reminder_id, occurred_at_utc DESC);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contextual_workflows_status ON contextual_workflows(status, trigger_type);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_contextual_workflow_runs_wf ON contextual_workflow_runs(workflow_id, started_at DESC);"
        )


# =====================================================================
# TIMEZONE & DST-SAFE SCHEDULING ENGINE
# =====================================================================


def resolve_local_wall_time_to_utc(
    local_date: date,
    hour: int,
    minute: int,
    tz_name: str,
    prefer_fold: int = 0,
    ref_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Convert a local wall-clock `(local_date, hour, minute)` in `tz_name` to UTC safely across DST transitions.

    Handles:
    1. Spring-forward gap (non-existent wall time, e.g. 2026-03-08 02:30 in America/New_York):
       Detects that round-tripping through UTC alters the wall time, shifts forward past the gap
       (so 02:30 shifts forward to 03:30 EDT = 07:30 UTC rather than falling backward), and marks
       `dst_transition = 'spring_forward_gap'`.
    2. Fall-back overlap (ambiguous wall time occurring twice, e.g. 2026-11-01 01:30 in America/New_York):
       Detects that `fold=0` and `fold=1` produce distinct UTC instants. Uses `prefer_fold`
       unless `fold=0` is already in the past relative to `ref_utc` and `fold=1` is still in the future,
       and marks `dst_transition = 'fall_back_overlap'`.
    3. Normal unambiguous local time: marks `dst_transition = 'none'`.
    """
    clean_tz = validate_timezone(tz_name)
    tz = ZoneInfo(clean_tz)
    naive = datetime.combine(local_date, dt_time(hour, minute, 0))

    dt_f0 = naive.replace(tzinfo=tz, fold=0)
    dt_f1 = naive.replace(tzinfo=tz, fold=1)

    utc_f0 = dt_f0.astimezone(timezone.utc)
    utc_f1 = dt_f1.astimezone(timezone.utc)

    roundtrip_f0 = utc_f0.astimezone(tz).replace(tzinfo=None)
    roundtrip_f1 = utc_f1.astimezone(tz).replace(tzinfo=None)

    if roundtrip_f0 != naive and roundtrip_f1 != naive:
        # Spring-forward gap: wall time does not exist on this date in this timezone.
        # In Python zoneinfo, fold=0 on a nonexistent time uses the pre-transition offset,
        # which corresponds to shifting forward into the post-transition wall clock (e.g. 02:30 -> 03:30 EDT).
        chosen_utc = max(utc_f0, utc_f1)
        resolved_local = chosen_utc.astimezone(tz)
        return {
            "utc_dt": chosen_utc,
            "utc_iso": chosen_utc.isoformat(),
            "local_dt": resolved_local,
            "local_iso": resolved_local.isoformat(),
            "timezone": clean_tz,
            "dst_adjusted": True,
            "dst_transition": "spring_forward_gap",
            "requested_wall_time": f"{local_date.isoformat()}T{hour:02d}:{minute:02d}",
            "resolved_wall_time": resolved_local.strftime("%Y-%m-%dT%H:%M"),
        }

    if utc_f0 != utc_f1 and roundtrip_f0 == naive and roundtrip_f1 == naive:
        # Fall-back overlap: wall time occurs twice (fold=0 is first/DST, fold=1 is second/standard).
        chosen_fold = prefer_fold
        if ref_utc is not None and chosen_fold == 0 and utc_f0 <= ref_utc < utc_f1:
            chosen_fold = 1
        chosen_utc = utc_f1 if chosen_fold == 1 else utc_f0
        resolved_local = chosen_utc.astimezone(tz)
        return {
            "utc_dt": chosen_utc,
            "utc_iso": chosen_utc.isoformat(),
            "local_dt": resolved_local,
            "local_iso": resolved_local.isoformat(),
            "timezone": clean_tz,
            "dst_adjusted": False,
            "dst_transition": "fall_back_overlap",
            "fold": chosen_fold,
            "requested_wall_time": f"{local_date.isoformat()}T{hour:02d}:{minute:02d}",
            "resolved_wall_time": resolved_local.strftime("%Y-%m-%dT%H:%M"),
        }

    chosen_utc = utc_f0
    resolved_local = chosen_utc.astimezone(tz)
    return {
        "utc_dt": chosen_utc,
        "utc_iso": chosen_utc.isoformat(),
        "local_dt": resolved_local,
        "local_iso": resolved_local.isoformat(),
        "timezone": clean_tz,
        "dst_adjusted": False,
        "dst_transition": "none",
        "requested_wall_time": f"{local_date.isoformat()}T{hour:02d}:{minute:02d}",
        "resolved_wall_time": resolved_local.strftime("%Y-%m-%dT%H:%M"),
    }


def _parse_hhmm(local_time_spec: str, fallback_hour: int = 9, fallback_minute: int = 0) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", local_time_spec or "")
    if not m:
        return fallback_hour, fallback_minute
    h = max(0, min(23, int(m.group(1))))
    mn = max(0, min(59, int(m.group(2))))
    return h, mn


def _match_cron_field(field_expr: str, value: int, min_val: int, max_val: int) -> bool:
    field_expr = field_expr.strip()
    if field_expr == "*":
        return True
    for part in field_expr.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = max(1, int(step_str))
            part = base
        if part == "*":
            lo, hi = min_val, max_val
        elif "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
        else:
            v = int(part)
            if v == 7 and max_val == 6:
                v = 0
            if value == v:
                return True
            continue
        if lo <= value <= hi and ((value - lo) % step == 0):
            return True
    return False


def _next_cron_utc(cron_expr: str, tz_name: str, after_utc: datetime) -> datetime:
    """Evaluate 5-field cron expression (`minute hour day_of_month month day_of_week`) in `tz_name`."""
    parts = (cron_expr or "").strip().split()
    if len(parts) != 5:
        raise ProactiveValidationError("Cron expression must have 5 fields: 'min hour dom month dow'.")
    min_f, hour_f, dom_f, mon_f, dow_f = parts
    tz = ZoneInfo(validate_timezone(tz_name))
    candidate_local = (after_utc.astimezone(tz) + timedelta(minutes=1)).replace(second=0, microsecond=0)

    # Search up to 366 days ahead in minute/hour increments
    for _ in range(366 * 24 * 60):
        # In cron, 0=Sunday, 1=Monday..6=Saturday; Python weekday() is 0=Monday..6=Sunday
        cron_dow = (candidate_local.weekday() + 1) % 7
        if (
            _match_cron_field(mon_f, candidate_local.month, 1, 12)
            and _match_cron_field(dom_f, candidate_local.day, 1, 31)
            and _match_cron_field(dow_f, cron_dow, 0, 6)
            and _match_cron_field(hour_f, candidate_local.hour, 0, 23)
            and _match_cron_field(min_f, candidate_local.minute, 0, 59)
        ):
            resolved = resolve_local_wall_time_to_utc(
                candidate_local.date(),
                candidate_local.hour,
                candidate_local.minute,
                tz_name,
            )
            if resolved["utc_dt"] > after_utc:
                return resolved["utc_dt"]
        candidate_local += timedelta(minutes=1)
    raise ProactiveValidationError(f"Could not find next occurrence for cron '{cron_expr}' within 1 year.")


def compute_next_recurrence_utc(
    current_due_utc: datetime,
    recurrence_type: str,
    timezone_name: str,
    local_time_spec: str = "09:00",
    recurrence_config: Optional[dict[str, Any]] = None,
    after_utc: Optional[datetime] = None,
) -> Optional[datetime]:
    """Compute the next UTC occurrence after `max(current_due_utc, after_utc)` preserving local wall time across DST."""
    rec_type = (recurrence_type or "once").strip().lower()
    if rec_type not in VALID_RECURRENCE_TYPES:
        raise ProactiveValidationError(f"Invalid recurrence_type '{recurrence_type}'.")
    if rec_type == "once":
        return None

    cfg = recurrence_config or {}
    clean_tz = validate_timezone(timezone_name)
    tz = ZoneInfo(clean_tz)
    base_utc = max(current_due_utc, after_utc) if after_utc else current_due_utc
    local_base = current_due_utc.astimezone(tz)
    hour, minute = _parse_hhmm(local_time_spec, local_base.hour, local_base.minute)

    if rec_type == "interval":
        interval_minutes = int(cfg.get("interval_minutes") or 60)
        if interval_minutes < 1 or interval_minutes > 525600:
            raise ProactiveValidationError("interval_minutes must be between 1 and 525600.")
        delta = timedelta(minutes=interval_minutes)
        nxt = current_due_utc + delta
        while nxt <= base_utc:
            nxt += delta
        return nxt

    if rec_type == "cron":
        cron_expr = str(cfg.get("cron_expr") or "0 9 * * *")
        return _next_cron_utc(cron_expr, clean_tz, base_utc)

    if rec_type == "daily":
        candidate_date = local_base.date() + timedelta(days=1)
        while True:
            resolved = resolve_local_wall_time_to_utc(candidate_date, hour, minute, clean_tz)
            if resolved["utc_dt"] > base_utc:
                return resolved["utc_dt"]
            candidate_date += timedelta(days=1)

    if rec_type == "weekdays":
        allowed_weekdays = cfg.get("weekdays") or [0, 1, 2, 3, 4]
        allowed_set = {int(d) for d in allowed_weekdays if 0 <= int(d) <= 6} or {0, 1, 2, 3, 4}
        candidate_date = local_base.date() + timedelta(days=1)
        for _ in range(400):
            if candidate_date.weekday() in allowed_set:
                resolved = resolve_local_wall_time_to_utc(candidate_date, hour, minute, clean_tz)
                if resolved["utc_dt"] > base_utc:
                    return resolved["utc_dt"]
            candidate_date += timedelta(days=1)

    if rec_type == "weekly":
        target_weekday = int(cfg.get("weekday", local_base.weekday()))
        target_weekday = max(0, min(6, target_weekday))
        candidate_date = local_base.date() + timedelta(days=1)
        for _ in range(400):
            if candidate_date.weekday() == target_weekday:
                resolved = resolve_local_wall_time_to_utc(candidate_date, hour, minute, clean_tz)
                if resolved["utc_dt"] > base_utc:
                    return resolved["utc_dt"]
            candidate_date += timedelta(days=1)

    if rec_type == "monthly":
        target_day = int(cfg.get("day_of_month", local_base.day))
        target_day = max(1, min(31, target_day))
        year, month = local_base.year, local_base.month
        for _ in range(36):
            month += 1
            if month > 12:
                month = 1
                year += 1
            last_day = calendar.monthrange(year, month)[1]
            day = min(target_day, last_day)
            resolved = resolve_local_wall_time_to_utc(date(year, month, day), hour, minute, clean_tz)
            if resolved["utc_dt"] > base_utc:
                return resolved["utc_dt"]

    return None


# =====================================================================
# NATURAL-LANGUAGE REMINDER PARSER (ENGLISH, HINDI & HINGLISH)
# =====================================================================

_EXPLICIT_REMINDER_PATTERNS = [
    re.compile(r"\b(?:remind\s+me|set\s+(?:a\s+)?reminder|create\s+(?:a\s+)?reminder|schedule\s+(?:a\s+)?reminder|reminder\s+(?:to|for|at|on|in)|alert\s+me\s+(?:to|at|in)|ping\s+me\s+(?:to|at|in))\b", re.IGNORECASE),
    re.compile(r"\b(?:yaad\s+dila(?:na|o|iye|dena)|reminder\s+(?:laga(?:o|na|do)|set\s+kar(?:o|na|do)|bana(?:o|do))|mujhe\s+.*?\byaad\s+dila)\b", re.IGNORECASE),
    re.compile(r"(?:याद\s+दिला(?:ना|ओ|इए|देना)|रिमाइंडर\s+(?:लगा(?:ओ|ना|दो)|सेट\s+कर(?:ओ|ना|दो)))"),
]

_WEEKDAY_MAP = {
    "monday": 0,
    "mon": 0,
    "somwar": 0,
    "सोमवार": 0,
    "tuesday": 1,
    "tue": 1,
    "mangalwar": 1,
    "मंगलवार": 1,
    "wednesday": 2,
    "wed": 2,
    "budhwar": 2,
    "बुधवार": 2,
    "thursday": 3,
    "thu": 3,
    "guruwar": 3,
    "गुरुवार": 3,
    "friday": 4,
    "fri": 4,
    "shukrawar": 4,
    "शुक्रवार": 4,
    "saturday": 5,
    "sat": 5,
    "shaniwar": 5,
    "शनिवार": 5,
    "sunday": 6,
    "sun": 6,
    "raviwar": 6,
    "रविवार": 6,
}


def has_explicit_reminder_intent(text: str) -> bool:
    """Return True ONLY if `text` contains an explicit user command to set or schedule a reminder.

    Ordinary conversational statements (e.g., 'I have a meeting tomorrow at 10am',
    'Tell me about reminders', 'I need to review a document tomorrow') return False
    so ordinary conversation NEVER silently creates reminders.
    """
    clean = (text or "").strip()
    if not clean:
        return False
    # Exclude informational questions about reminders
    if re.match(r"^\s*(?:what|how|why|who|explain|tell\s+me\s+about|list|show)\s+(?:are|is|do)?\s*reminders?\b", clean, re.IGNORECASE):
        return False
    return any(p.search(clean) for p in _EXPLICIT_REMINDER_PATTERNS)


def parse_natural_language_reminder(
    text: str,
    timezone_name: str = "UTC",
    ref_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Parse a natural-language reminder request (English, Hindi, Hinglish) into a structured draft preview.

    Always returns `requires_confirmation: True` and `explicit_intent: bool` so callers
    can preview and require explicit user confirmation before persisting.
    """
    raw = _sanitize_text(text, 600)
    if not raw:
        raise ProactiveValidationError("Reminder prompt cannot be empty.")

    clean_tz = validate_timezone(timezone_name)
    base_utc = ref_utc or now_utc()
    local_now = to_local_dt(base_utc, clean_tz)
    explicit_intent = has_explicit_reminder_intent(raw)

    lower = raw.lower()

    # 1. Detect priority
    priority = "normal"
    if re.search(r"\b(?:urgent|critical|asap|emergency|turant|zaroori)\b", lower):
        priority = "urgent"
    elif re.search(r"\b(?:important|high\s+priority)\b", lower):
        priority = "high"
    elif re.search(r"\b(?:low\s+priority|whenever|minor)\b", lower):
        priority = "low"

    # 2. Detect recurrence
    recurrence_type = "once"
    recurrence_config: dict[str, Any] = {}

    interval_match = re.search(
        r"\bevery\s+(\d+)\s*(minute|min|minutes|mins|hour|hr|hours|hrs)\b",
        lower,
    )
    if interval_match:
        qty = max(1, int(interval_match.group(1)))
        unit = interval_match.group(2)
        mins = qty * 60 if unit.startswith("h") else qty
        recurrence_type = "interval"
        recurrence_config = {"interval_minutes": mins}
    elif re.search(r"\b(?:every\s+weekday|on\s+weekdays|every\s+workday|monday\s+to\s+friday|mon-fri)\b", lower):
        recurrence_type = "weekdays"
        recurrence_config = {"weekdays": [0, 1, 2, 3, 4]}
    elif re.search(r"\b(?:every\s+day|daily|har\s+roz|rozana|डेली|हर\s+रोज़|हर\s+दिन)\b", lower):
        recurrence_type = "daily"
    elif re.search(r"\b(?:every\s+month|monthly|har\s+mahine)\b", lower):
        recurrence_type = "monthly"
    else:
        for day_name, day_idx in _WEEKDAY_MAP.items():
            if re.search(rf"\b(?:every|har)\s+{re.escape(day_name)}\b", lower):
                recurrence_type = "weekly"
                recurrence_config = {"weekday": day_idx}
                break
        if recurrence_type == "once" and re.search(r"\b(?:every\s+week|weekly|har\s+hafte)\b", lower):
            recurrence_type = "weekly"
            recurrence_config = {"weekday": local_now.weekday()}

    # 3. Detect relative offset ("in 30 minutes", "in 2 hours", "30 minute baad")
    rel_match = re.search(
        r"(?:\bin\s+(\d+)\s*(minute|min|minutes|mins|hour|hr|hours|hrs|day|days)\b|\b(\d+)\s*(minute|min|minutes|ghante|hour|hours)\s*(?:baad|mein|बाद|में)\b)",
        lower,
    )

    target_date: date = local_now.date()
    hour = 9
    minute = 0
    has_explicit_time = False
    has_explicit_date = False

    if rel_match:
        qty = int(rel_match.group(1) or rel_match.group(3))
        unit = (rel_match.group(2) or rel_match.group(4)).lower()
        if unit.startswith("d"):
            delta = timedelta(days=qty)
        elif unit.startswith("h") or unit.startswith("g"):
            delta = timedelta(hours=qty)
        else:
            delta = timedelta(minutes=qty)
        rel_local = (base_utc + delta).astimezone(ZoneInfo(clean_tz))
        target_date = rel_local.date()
        hour = rel_local.hour
        minute = rel_local.minute
        has_explicit_time = True
        has_explicit_date = True
    else:
        # Check named date ("day after tomorrow" / "parson", "tomorrow" / "kal", "today" / "aaj", specific YYYY-MM-DD, or weekday)
        iso_date_match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", lower)
        if iso_date_match:
            try:
                target_date = datetime.strptime(iso_date_match.group(1), "%Y-%m-%d").date()
                has_explicit_date = True
            except ValueError:
                pass
        elif re.search(r"\b(?:day\s+after\s+tomorrow|parson|परसों)\b", lower):
            target_date = local_now.date() + timedelta(days=2)
            has_explicit_date = True
        elif re.search(r"\b(?:tomorrow|tmrw|kal|कल)\b", lower):
            target_date = local_now.date() + timedelta(days=1)
            has_explicit_date = True
        elif re.search(r"\b(?:today|tonight|aaj|आज)\b", lower):
            target_date = local_now.date()
            has_explicit_date = True
        else:
            for day_name, day_idx in _WEEKDAY_MAP.items():
                if re.search(rf"\b(?:on\s+|next\s+|this\s+)?{re.escape(day_name)}\b", lower):
                    days_ahead = (day_idx - local_now.weekday()) % 7
                    if days_ahead == 0:
                        days_ahead = 7
                    target_date = local_now.date() + timedelta(days=days_ahead)
                    has_explicit_date = True
                    break

        # Check time of day ("at 10:30 am", "at 14:00", "10 baje", "subah 9 baje", "shaam 6 baje")
        time_12_24 = re.search(
            r"(?:\bat\s+|\b)(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)\b|\bat\s+(\d{1,2}):(\d{2})\b|\b(\d{1,2}):(\d{2})\b",
            lower,
        )
        hindi_time = re.search(
            r"(?:\b(subah|shaam|sham|raat|dopahar|सुबह|शाम|रात|दोपहर)\s+)?(\d{1,2})(?::(\d{2}))?\s*(?:baje|बजे)\b",
            lower,
        )
        if time_12_24:
            if time_12_24.group(1) is not None:
                h = int(time_12_24.group(1))
                mn = int(time_12_24.group(2) or 0)
                meridiem = time_12_24.group(3).replace(".", "").lower()
                if meridiem == "pm" and h < 12:
                    h += 12
                elif meridiem == "am" and h == 12:
                    h = 0
                hour, minute = max(0, min(23, h)), max(0, min(59, mn))
                has_explicit_time = True
            else:
                h = int(time_12_24.group(4) or time_12_24.group(6))
                mn = int(time_12_24.group(5) or time_12_24.group(7))
                hour, minute = max(0, min(23, h)), max(0, min(59, mn))
                has_explicit_time = True
        elif hindi_time:
            period = (hindi_time.group(1) or "").lower()
            h = int(hindi_time.group(2))
            mn = int(hindi_time.group(3) or 0)
            if period in ("shaam", "sham", "raat", "शाम", "रात", "dopahar", "दोपहर") and h < 12:
                h += 12
            elif period in ("subah", "सुबह") and h == 12:
                h = 0
            hour, minute = max(0, min(23, h)), max(0, min(59, mn))
            has_explicit_time = True
        elif re.search(r"\b(?:evening|tonight|shaam|शाम)\b", lower):
            hour, minute = 18, 0
        elif re.search(r"\b(?:afternoon|dopahar|दोपहर)\b", lower):
            hour, minute = 14, 0
        elif re.search(r"\b(?:night|raat|रात)\b", lower):
            hour, minute = 20, 0
        elif re.search(r"\b(?:morning|subah|सुबह)\b", lower):
            hour, minute = 9, 0

        # If neither date nor time was specified, default to 1 hour from now (or tomorrow 09:00)
        if not has_explicit_date and not has_explicit_time:
            nxt_local = local_now + timedelta(hours=1)
            target_date = nxt_local.date()
            hour = nxt_local.hour
            minute = nxt_local.minute
        elif not has_explicit_date and has_explicit_time:
            tentative = resolve_local_wall_time_to_utc(target_date, hour, minute, clean_tz, ref_utc=base_utc)
            if tentative["utc_dt"] <= base_utc:
                target_date = local_now.date() + timedelta(days=1)

    if recurrence_type == "weekdays" and target_date.weekday() > 4:
        while target_date.weekday() > 4:
            target_date += timedelta(days=1)

    resolved = resolve_local_wall_time_to_utc(target_date, hour, minute, clean_tz, ref_utc=base_utc)

    # 4. Extract clean reminder title
    title = raw
    # Strip leading trigger phrases
    title = re.sub(
        r"^\s*(?:please\s+|hey\s+nexora\s+|nexora\s+)?(?:remind\s+me|set\s+(?:a\s+)?reminder|create\s+(?:a\s+)?reminder|schedule\s+(?:a\s+)?reminder|alert\s+me|ping\s+me|mujhe\s+yaad\s+dila(?:na|o|dena)?)\s*",
        "",
        title,
        flags=re.IGNORECASE,
    )
    # Strip leading temporal clauses before "to <action>"
    to_action_match = re.search(r"\bto\s+(.+)$", title, flags=re.IGNORECASE)
    hindi_action_match = re.search(
        r"(.+?)\s+(?:ka\s+reminder|ke\s+liye\s+reminder|yaad\s+dila(?:na|o|dena)|रिमाइंडर\s+लगा(?:ओ|ना)|याद\s+दिला(?:ना|ओ))",
        title,
        flags=re.IGNORECASE,
    )
    if to_action_match:
        candidate_title = to_action_match.group(1)
        # Remove trailing temporal phrases like "tomorrow at 9am" or "every weekday"
        candidate_title = re.sub(
            r"\s+\b(?:tomorrow|today|tonight|day\s+after\s+tomorrow|every\s+weekday|every\s+day|daily|weekly|monthly|in\s+\d+\s*(?:mins?|minutes?|hours?|hrs?|days?)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b.*$",
            "",
            candidate_title,
            flags=re.IGNORECASE,
        ).strip(" .,!?-")
        if candidate_title:
            title = candidate_title
    elif hindi_action_match:
        candidate_title = hindi_action_match.group(1)
        candidate_title = re.sub(
            r"^\s*(?:mujhe\s+|कल\s+|आज\s+|kal\s+|aaj\s+|subah\s+|shaam\s+|\d{1,2}(?::\d{2})?\s*baje\s+)+",
            "",
            candidate_title,
            flags=re.IGNORECASE,
        ).strip(" .,!?-")
        if candidate_title:
            title = candidate_title

    title = _sanitize_text(title or raw, 200)
    if title and title[0].islower():
        title = title[0].upper() + title[1:]

    return {
        "title": title,
        "original_text": raw,
        "explicit_intent": explicit_intent,
        "requires_confirmation": True,
        "due_at_utc": resolved["utc_iso"],
        "due_at_local": resolved["local_iso"],
        "local_time_spec": f"{hour:02d}:{minute:02d}",
        "timezone": clean_tz,
        "recurrence_type": recurrence_type,
        "recurrence_config": recurrence_config,
        "priority": priority,
        "dst_adjusted": resolved["dst_adjusted"],
        "dst_transition": resolved["dst_transition"],
    }


# =====================================================================
# SMART REMINDERS CRUD, SNOOZE, COMPLETE, HISTORY & RECOVERY
# =====================================================================


def _row_to_reminder(row: sqlite3.Row) -> dict[str, Any]:
    tz_name = row["timezone"] or "UTC"
    next_utc = parse_iso_utc(row["next_fire_at_utc"] or row["due_at_utc"])
    due_utc = parse_iso_utc(row["due_at_utc"])
    return {
        "id": row["id"],
        "title": row["title"],
        "notes": row["notes"] or "",
        "due_at_utc": row["due_at_utc"],
        "due_at_local": to_local_dt(due_utc, tz_name).isoformat() if due_utc else row["due_at_utc"],
        "next_fire_at_utc": row["next_fire_at_utc"],
        "next_fire_at_local": to_local_dt(next_utc, tz_name).isoformat() if next_utc else row["next_fire_at_utc"],
        "local_time_spec": row["local_time_spec"],
        "timezone": tz_name,
        "recurrence_type": row["recurrence_type"],
        "recurrence_config": json.loads(row["recurrence_config_json"] or "{}"),
        "priority": row["priority"],
        "status": row["status"],
        "snoozed_until_utc": row["snoozed_until_utc"],
        "snooze_count": int(row["snooze_count"] or 0),
        "last_fired_at_utc": row["last_fired_at_utc"],
        "last_fired_slot_key": row["last_fired_slot_key"],
        "source_channel": row["source_channel"],
        "created_by_device_id": row["created_by_device_id"],
        "project_id": row["project_id"],
        "task_id": row["task_id"],
        "confirmed_by_user": bool(row["confirmed_by_user"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
    }


def _record_reminder_history(
    conn: sqlite3.Connection,
    reminder_id: str,
    event_type: str,
    occurred_at_utc: str,
    scheduled_for_utc: Optional[str] = None,
    slot_key: Optional[str] = None,
    notification_id: Optional[str] = None,
    details: str = "",
) -> bool:
    hid = str(uuid.uuid4())
    try:
        conn.execute(
            """INSERT INTO reminder_history(
                id, reminder_id, event_type, scheduled_for_utc, occurred_at_utc,
                slot_key, notification_id, details
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (
                hid,
                reminder_id,
                event_type,
                scheduled_for_utc,
                occurred_at_utc,
                slot_key,
                notification_id,
                _sanitize_text(details, 500),
            ),
        )
        return True
    except sqlite3.IntegrityError:
        return False


def create_reminder(
    title: str,
    due_at_utc: Optional[str] = None,
    local_date_str: Optional[str] = None,
    local_time_spec: Optional[str] = None,
    timezone_name: str = "UTC",
    recurrence_type: str = "once",
    recurrence_config: Optional[dict[str, Any]] = None,
    priority: str = "normal",
    notes: str = "",
    project_id: Optional[str] = None,
    task_id: Optional[str] = None,
    source_channel: str = "web",
    created_by_device_id: Optional[str] = None,
    confirmed: bool = False,
    from_ordinary_conversation: bool = False,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a validated, timezone-aware smart reminder.

    CRITICAL SAFETY INVARIANT:
    - Never silently creates reminders from ordinary conversation (`from_ordinary_conversation=True` is rejected).
    - Requires explicit user confirmation (`confirmed=True`).
    """
    init_smart_reminders_schema(custom_path)
    if from_ordinary_conversation:
        raise ProactiveValidationError(
            "Safety policy: Nexora AI never silently creates reminders from ordinary conversation. Explicit user confirmation is required."
        )
    if not confirmed:
        raise ProactiveValidationError(
            "Explicit user confirmation (`confirmed=True`) is required before creating a reminder."
        )

    clean_title = _sanitize_text(title, 240)
    if not clean_title:
        raise ProactiveValidationError("Reminder title cannot be empty.")

    clean_tz = validate_timezone(timezone_name)
    rec_type = (recurrence_type or "once").strip().lower()
    if rec_type not in VALID_RECURRENCE_TYPES:
        raise ProactiveValidationError(f"Invalid recurrence_type '{recurrence_type}'.")

    prio = (priority or "normal").strip().lower()
    if prio not in VALID_REMINDER_PRIORITIES:
        raise ProactiveValidationError(f"Invalid reminder priority '{priority}'.")

    dst_info: Optional[dict[str, Any]] = None
    if local_date_str and local_time_spec:
        try:
            ld = datetime.strptime(local_date_str.strip(), "%Y-%m-%d").date()
        except ValueError as exc:
            raise ProactiveValidationError("local_date_str must be YYYY-MM-DD.") from exc
        h, mn = _parse_hhmm(local_time_spec)
        dst_info = resolve_local_wall_time_to_utc(ld, h, mn, clean_tz)
        resolved_due_utc = dst_info["utc_dt"]
        clean_time_spec = f"{h:02d}:{mn:02d}"
    elif due_at_utc:
        parsed_dt = parse_iso_utc(due_at_utc)
        if not parsed_dt:
            raise ProactiveValidationError(f"Invalid due_at_utc ISO timestamp '{due_at_utc}'.")
        resolved_due_utc = parsed_dt
        local_dt = to_local_dt(resolved_due_utc, clean_tz)
        clean_time_spec = local_time_spec or local_dt.strftime("%H:%M")
    else:
        raise ProactiveValidationError("Either due_at_utc or (local_date_str + local_time_spec) must be provided.")

    rid = str(uuid.uuid4())
    ts = now_iso()
    due_iso = resolved_due_utc.isoformat()
    cfg_json = json.dumps(recurrence_config or {}, ensure_ascii=False)

    with db(custom_path) as conn:
        conn.execute(
            """INSERT INTO smart_reminders(
                id, title, notes, due_at_utc, local_time_spec, timezone,
                recurrence_type, recurrence_config_json, priority, status,
                next_fire_at_utc, source_channel, created_by_device_id,
                project_id, task_id, confirmed_by_user, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,'active',?,?,?,?,?,1,?,?)""",
            (
                rid,
                clean_title,
                _sanitize_text(notes, 1000),
                due_iso,
                clean_time_spec,
                clean_tz,
                rec_type,
                cfg_json,
                prio,
                due_iso,
                _sanitize_text(source_channel or "web", 40),
                created_by_device_id,
                project_id,
                task_id,
                ts,
                ts,
            ),
        )
        _record_reminder_history(
            conn,
            reminder_id=rid,
            event_type="created",
            occurred_at_utc=ts,
            scheduled_for_utc=due_iso,
            details=f"Created ({rec_type}, tz={clean_tz}, priority={prio}).",
        )
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (rid,)).fetchone()

    result = _row_to_reminder(row)
    if dst_info:
        result["dst_adjusted"] = dst_info["dst_adjusted"]
        result["dst_transition"] = dst_info["dst_transition"]
    return result


def get_reminder(reminder_id: str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    init_smart_reminders_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
    return _row_to_reminder(row) if row else None


def list_reminders(
    status: Optional[str] = None,
    include_completed: bool = True,
    limit: int = 100,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_smart_reminders_schema(custom_path)
    bound = max(1, min(limit, 300))
    with db(custom_path) as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM smart_reminders WHERE status = ? ORDER BY next_fire_at_utc ASC LIMIT ?",
                (status.strip().lower(), bound),
            ).fetchall()
        elif include_completed:
            rows = conn.execute(
                "SELECT * FROM smart_reminders ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'snoozed' THEN 1 ELSE 2 END, next_fire_at_utc ASC LIMIT ?",
                (bound,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM smart_reminders WHERE status IN ('active', 'snoozed') ORDER BY next_fire_at_utc ASC LIMIT ?",
                (bound,),
            ).fetchall()
    return [_row_to_reminder(r) for r in rows]


def update_reminder(
    reminder_id: str,
    updates: dict[str, Any],
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_smart_reminders_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Reminder '{reminder_id}' not found.")

        title = _sanitize_text(updates.get("title", row["title"]), 240)
        if not title:
            raise ProactiveValidationError("Reminder title cannot be empty.")
        notes = _sanitize_text(updates.get("notes", row["notes"]), 1000)
        tz_name = validate_timezone(updates.get("timezone", row["timezone"]))
        rec_type = str(updates.get("recurrence_type", row["recurrence_type"])).strip().lower()
        if rec_type not in VALID_RECURRENCE_TYPES:
            raise ProactiveValidationError(f"Invalid recurrence_type '{rec_type}'.")
        prio = str(updates.get("priority", row["priority"])).strip().lower()
        if prio not in VALID_REMINDER_PRIORITIES:
            raise ProactiveValidationError(f"Invalid priority '{prio}'.")
        status = str(updates.get("status", row["status"])).strip().lower()
        if status not in VALID_REMINDER_STATUSES:
            raise ProactiveValidationError(f"Invalid status '{status}'.")

        due_iso = row["due_at_utc"]
        next_fire_iso = row["next_fire_at_utc"]
        local_time_spec = str(updates.get("local_time_spec", row["local_time_spec"]))

        if "local_date_str" in updates and "local_time_spec" in updates:
            ld = datetime.strptime(str(updates["local_date_str"]).strip(), "%Y-%m-%d").date()
            h, mn = _parse_hhmm(str(updates["local_time_spec"]))
            resolved = resolve_local_wall_time_to_utc(ld, h, mn, tz_name)
            due_iso = resolved["utc_iso"]
            next_fire_iso = due_iso
            local_time_spec = f"{h:02d}:{mn:02d}"
        elif "due_at_utc" in updates and updates["due_at_utc"]:
            p_dt = parse_iso_utc(str(updates["due_at_utc"]))
            if not p_dt:
                raise ProactiveValidationError("Invalid due_at_utc.")
            due_iso = p_dt.isoformat()
            next_fire_iso = due_iso
            local_time_spec = to_local_dt(p_dt, tz_name).strftime("%H:%M")

        rec_cfg = updates.get("recurrence_config")
        cfg_json = (
            json.dumps(rec_cfg, ensure_ascii=False)
            if isinstance(rec_cfg, dict)
            else row["recurrence_config_json"]
        )

        ts = now_iso()
        conn.execute(
            """UPDATE smart_reminders SET
                title = ?, notes = ?, due_at_utc = ?, next_fire_at_utc = ?,
                local_time_spec = ?, timezone = ?, recurrence_type = ?,
                recurrence_config_json = ?, priority = ?, status = ?, updated_at = ?
               WHERE id = ?""",
            (
                title,
                notes,
                due_iso,
                next_fire_iso,
                local_time_spec,
                tz_name,
                rec_type,
                cfg_json,
                prio,
                status,
                ts,
                reminder_id,
            ),
        )
        _record_reminder_history(
            conn,
            reminder_id=reminder_id,
            event_type="updated",
            occurred_at_utc=ts,
            scheduled_for_utc=next_fire_iso,
            details=f"Updated reminder (status={status}, due={next_fire_iso}).",
        )
        updated = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
    return _row_to_reminder(updated)


def snooze_reminder(
    reminder_id: str,
    snooze_minutes: int = 15,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Snooze an active or due reminder by `snooze_minutes`."""
    init_smart_reminders_schema(custom_path)
    if isinstance(snooze_minutes, bool) or not isinstance(snooze_minutes, int) or snooze_minutes < 1 or snooze_minutes > 10080:
        raise ProactiveValidationError("snooze_minutes must be an integer between 1 and 10080.")
    now_dt = ref_utc or now_utc()
    snooze_target = (now_dt + timedelta(minutes=snooze_minutes)).isoformat()
    ts = now_dt.isoformat()

    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Reminder '{reminder_id}' not found.")
        if row["status"] in ("completed", "cancelled"):
            raise ProactiveValidationError(f"Cannot snooze a {row['status']} reminder.")

        conn.execute(
            """UPDATE smart_reminders SET
                status = 'snoozed',
                snoozed_until_utc = ?,
                next_fire_at_utc = ?,
                snooze_count = COALESCE(snooze_count, 0) + 1,
                updated_at = ?
               WHERE id = ?""",
            (snooze_target, snooze_target, ts, reminder_id),
        )
        _record_reminder_history(
            conn,
            reminder_id=reminder_id,
            event_type="snoozed",
            occurred_at_utc=ts,
            scheduled_for_utc=snooze_target,
            details=f"Snoozed for {snooze_minutes} minutes until {snooze_target}.",
        )
        updated = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
    return _row_to_reminder(updated)


def complete_reminder(
    reminder_id: str,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Complete a reminder. If recurring, logs completion and advances to the next scheduled occurrence."""
    init_smart_reminders_schema(custom_path)
    now_dt = ref_utc or now_utc()
    ts = now_dt.isoformat()

    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Reminder '{reminder_id}' not found.")

        rec_type = row["recurrence_type"]
        if rec_type != "once":
            cur_due = parse_iso_utc(row["due_at_utc"]) or now_dt
            cfg = json.loads(row["recurrence_config_json"] or "{}")
            nxt_dt = compute_next_recurrence_utc(
                current_due_utc=cur_due,
                recurrence_type=rec_type,
                timezone_name=row["timezone"],
                local_time_spec=row["local_time_spec"],
                recurrence_config=cfg,
                after_utc=now_dt,
            )
            if nxt_dt:
                nxt_iso = nxt_dt.isoformat()
                conn.execute(
                    """UPDATE smart_reminders SET
                        status = 'active',
                        due_at_utc = ?,
                        next_fire_at_utc = ?,
                        snoozed_until_utc = NULL,
                        completed_at = ?,
                        updated_at = ?
                       WHERE id = ?""",
                    (nxt_iso, nxt_iso, ts, ts, reminder_id),
                )
                _record_reminder_history(
                    conn,
                    reminder_id=reminder_id,
                    event_type="completed",
                    occurred_at_utc=ts,
                    scheduled_for_utc=nxt_iso,
                    details=f"Recurring occurrence completed; advanced to {nxt_iso}.",
                )
                updated = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
                return _row_to_reminder(updated)

        conn.execute(
            """UPDATE smart_reminders SET
                status = 'completed',
                snoozed_until_utc = NULL,
                completed_at = ?,
                updated_at = ?
               WHERE id = ?""",
            (ts, ts, reminder_id),
        )
        _record_reminder_history(
            conn,
            reminder_id=reminder_id,
            event_type="completed",
            occurred_at_utc=ts,
            scheduled_for_utc=row["next_fire_at_utc"],
            details="One-time reminder marked completed.",
        )
        updated = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
    return _row_to_reminder(updated)


def cancel_reminder(
    reminder_id: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Cancel a reminder safely and cancel any unread associated notifications."""
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Reminder '{reminder_id}' not found.")
        conn.execute(
            """UPDATE smart_reminders SET
                status = 'cancelled',
                snoozed_until_utc = NULL,
                updated_at = ?
               WHERE id = ?""",
            (ts, reminder_id),
        )
        conn.execute(
            """UPDATE proactive_notifications SET
                delivery_status = 'cancelled',
                cancelled_at = ?
               WHERE target_type = 'reminder' AND target_id = ? AND read_at IS NULL""",
            (ts, reminder_id),
        )
        _record_reminder_history(
            conn,
            reminder_id=reminder_id,
            event_type="cancelled",
            occurred_at_utc=ts,
            scheduled_for_utc=row["next_fire_at_utc"],
            details="Reminder cancelled by user; pending notifications cancelled.",
        )
        updated = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
    return _row_to_reminder(updated)


def delete_reminder(reminder_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM smart_reminders WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Reminder '{reminder_id}' not found.")
        conn.execute(
            """UPDATE proactive_notifications SET
                delivery_status = 'cancelled',
                cancelled_at = ?
               WHERE target_type = 'reminder' AND target_id = ? AND read_at IS NULL""",
            (ts, reminder_id),
        )
        conn.execute("DELETE FROM reminder_history WHERE reminder_id = ?", (reminder_id,))
        conn.execute("DELETE FROM smart_reminders WHERE id = ?", (reminder_id,))
    return {"deleted": True, "id": reminder_id}


def list_reminder_history(
    reminder_id: Optional[str] = None,
    limit: int = 50,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_smart_reminders_schema(custom_path)
    bound = max(1, min(limit, 200))
    with db(custom_path) as conn:
        if reminder_id:
            rows = conn.execute(
                "SELECT * FROM reminder_history WHERE reminder_id = ? ORDER BY occurred_at_utc DESC LIMIT ?",
                (reminder_id, bound),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM reminder_history ORDER BY occurred_at_utc DESC LIMIT ?",
                (bound,),
            ).fetchall()
    return [dict(r) for r in rows]


# =====================================================================
# MULTI-CHANNEL NOTIFICATION DISPATCH, PERMISSIONS, QUIET HOURS & CANCELLATION
# =====================================================================


def dispatch_proactive_notification(
    notification_type: str,
    title: str,
    body: str,
    priority: str = "normal",
    severity: str = "moderate",
    slot_key: Optional[str] = None,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    project_id: Optional[str] = None,
    task_id: Optional[str] = None,
    suggestion_id: Optional[str] = None,
    actions: Optional[list[dict[str, Any]]] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Dispatch a notification across enabled channels with duplicate suppression, quiet-hours
    enforcement, permission checks, rate-limiting, and honest failure tracking.
    """
    init_smart_reminders_schema(custom_path)
    now_dt = ref_utc or now_utc()
    ts = now_dt.isoformat()
    prefs = get_extended_intelligence_preferences(custom_path)

    prio = (priority or "normal").strip().lower()
    if prio not in VALID_NOTIFICATION_PRIORITIES:
        prio = "normal"

    # 1. Duplicate suppression via slot_key
    if slot_key:
        with db(custom_path) as conn:
            existing = conn.execute(
                "SELECT * FROM proactive_notifications WHERE slot_key = ?",
                (slot_key,),
            ).fetchone()
            if existing:
                res = _hydrate_notification_row(existing)
                res["duplicate_suppressed"] = True
                return res

    # 2. Check global opt-out (urgent user-confirmed reminders still evaluate if reminders_enabled)
    is_reminder = notification_type in ("smart_reminder", "missed_reminder_recovery")
    if not prefs["proactive_enabled"] and not (is_reminder and prefs["reminders_enabled"]):
        return {
            "id": None,
            "suppressed": True,
            "reason": "user_opt_out",
            "delivery_status": "suppressed_opt_out",
        }

    # 3. Check quiet hours
    tz_name = validate_timezone(prefs["timezone"])
    local_dt = to_local_dt(now_dt, tz_name)
    quiet = is_in_quiet_hours(local_dt.hour, prefs["quiet_hours_start"], prefs["quiet_hours_end"])
    urgent_override = prio == "urgent" and prefs["quiet_hours_allow_urgent"]

    # 4. Check hourly rate cap (`max_notifications_per_hour`)
    one_hour_ago = (now_dt - timedelta(hours=1)).isoformat()
    with db(custom_path) as conn:
        cnt_row = conn.execute(
            """SELECT COUNT(*) AS cnt FROM proactive_notifications
               WHERE created_at >= ? AND delivery_status NOT IN ('suppressed_quiet_hours', 'cancelled')""",
            (one_hour_ago,),
        ).fetchone()
        recent_count = int(cnt_row["cnt"] or 0) if cnt_row else 0

    rate_limited = recent_count >= int(prefs["max_notifications_per_hour"]) and prio != "urgent"

    # 5. Determine active channels and permissions
    channels_attempted: list[str] = []
    channel_results: dict[str, Any] = {}
    any_simulated = False
    delivery_errors: list[str] = []

    if quiet and not urgent_override:
        delivery_status = "suppressed_quiet_hours"
    elif rate_limited:
        delivery_status = "suppressed_rate_limit"
    else:
        # In-app channel
        if prefs["in_app_notifications_enabled"]:
            channels_attempted.append("in_app")
            channel_results["in_app"] = {"delivered": True, "status": "delivered_in_app", "simulated": False}

        # Web browser OS notification channel
        if prefs["browser_notifications_enabled"] or prefs["browser_permission_state"] == "denied":
            channels_attempted.append("web_browser")
            if prefs["browser_permission_state"] != "granted":
                channel_results["web_browser"] = {
                    "delivered": False,
                    "status": "permission_denied",
                    "error": f"Browser notification permission is '{prefs['browser_permission_state']}'.",
                }
                delivery_errors.append(f"web_browser: permission '{prefs['browser_permission_state']}'")
            elif "web_browser" in _NOTIFICATION_CHANNEL_ADAPTERS:
                adapter_res = _invoke_channel_adapter("web_browser", title, body, prio, prefs)
                channel_results["web_browser"] = adapter_res
                any_simulated = any_simulated or bool(adapter_res.get("simulated"))
                if not adapter_res.get("delivered"):
                    delivery_errors.append(f"web_browser: {adapter_res.get('error') or 'adapter failure'}")
            else:
                channel_results["web_browser"] = {
                    "delivered": True,
                    "status": "queued_for_browser_poll",
                    "simulated": False,
                }

        # Windows Desktop notification channel
        if prefs["desktop_notifications_enabled"]:
            channels_attempted.append("windows_desktop")
            if "windows_desktop" in _NOTIFICATION_CHANNEL_ADAPTERS:
                adapter_res = _invoke_channel_adapter("windows_desktop", title, body, prio, prefs)
                channel_results["windows_desktop"] = adapter_res
                any_simulated = any_simulated or bool(adapter_res.get("simulated"))
                if not adapter_res.get("delivered"):
                    delivery_errors.append(f"windows_desktop: {adapter_res.get('error') or 'adapter failure'}")
            else:
                channel_results["windows_desktop"] = {
                    "delivered": True,
                    "status": "queued_for_desktop_ipc",
                    "simulated": False,
                }

        # Android Companion notification channel
        if prefs["android_notifications_enabled"]:
            channels_attempted.append("android_companion")
            if "android_companion" in _NOTIFICATION_CHANNEL_ADAPTERS:
                adapter_res = _invoke_channel_adapter("android_companion", title, body, prio, prefs)
                channel_results["android_companion"] = adapter_res
                any_simulated = any_simulated or bool(adapter_res.get("simulated"))
                if not adapter_res.get("delivered"):
                    delivery_errors.append(f"android_companion: {adapter_res.get('error') or 'adapter failure'}")
            else:
                channel_results["android_companion"] = {
                    "delivered": True,
                    "status": "queued_for_android_sync",
                    "simulated": False,
                }

        if not channels_attempted:
            delivery_status = "suppressed_all_channels_disabled"
        elif any(r.get("delivered") for r in channel_results.values()):
            delivery_status = "delivered_partial_error" if delivery_errors else "delivered_in_app"
        else:
            delivery_status = "failed"

    default_actions = actions
    if default_actions is None and target_type == "reminder" and target_id:
        default_actions = [
            {"action": "snooze", "label": "Snooze 15m", "params": {"snooze_minutes": 15}},
            {"action": "complete", "label": "Mark Complete", "params": {}},
            {"action": "dismiss", "label": "Dismiss", "params": {}},
        ]
    elif default_actions is None:
        default_actions = [
            {"action": "dismiss", "label": "Dismiss", "params": {}},
        ]

    nid = str(uuid.uuid4())
    primary_channel = channels_attempted[0] if channels_attempted else "in_app"
    last_error_str = "; ".join(delivery_errors)[:400]

    try:
        with db(custom_path) as conn:
            conn.execute(
                """INSERT INTO proactive_notifications(
                    id, notification_type, title, body, severity, priority,
                    project_id, task_id, suggestion_id, channel, delivery_status,
                    slot_key, actions_json, target_type, target_id,
                    delivery_attempts, last_error, channels_json, is_simulated_delivery, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    nid,
                    notification_type,
                    _sanitize_text(title, 200),
                    _sanitize_text(body, 600),
                    severity,
                    prio,
                    project_id,
                    task_id,
                    suggestion_id,
                    primary_channel,
                    delivery_status,
                    slot_key,
                    json.dumps(default_actions, ensure_ascii=False),
                    target_type,
                    target_id,
                    1,
                    last_error_str,
                    json.dumps(channels_attempted),
                    int(any_simulated),
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (nid,)).fetchone()
        res = _hydrate_notification_row(row)
        res["channel_results"] = channel_results
        res["duplicate_suppressed"] = False
        if (
            delivery_status.startswith("delivered")
            and "android_companion" in channels_attempted
            and "android_companion" not in _NOTIFICATION_CHANNEL_ADAPTERS
        ):
            try:
                try:
                    from .cloud_connectivity import companion_push_hub
                except ImportError:
                    from backend.app.cloud_connectivity import companion_push_hub
                companion_push_hub.broadcast_event(
                    event_type="reminder.due" if is_reminder else f"notification.{notification_type}",
                    payload={
                        "notification_id": nid,
                        "notification_type": notification_type,
                        "title": res["title"],
                        "body": res["body"],
                        "priority": prio,
                        "target_type": target_type,
                        "target_id": target_id,
                    },
                    send_fcm_fallback=bool(is_reminder or prio in ("high", "urgent")),
                    fcm_title=res["title"],
                    fcm_body=res["body"],
                    custom_db_path=custom_path,
                )
            except Exception as push_exc:
                logger.debug("Non-fatal: companion push hub dispatch skipped: %s", push_exc)
        return res
    except sqlite3.IntegrityError:
        with db(custom_path) as conn:
            existing = conn.execute(
                "SELECT * FROM proactive_notifications WHERE slot_key = ?",
                (slot_key,),
            ).fetchone()
        res = _hydrate_notification_row(existing) if existing else {"id": None}
        res["duplicate_suppressed"] = True
        return res


def _invoke_channel_adapter(
    channel: str,
    title: str,
    body: str,
    priority: str,
    prefs: dict[str, Any],
) -> dict[str, Any]:
    adapter = _NOTIFICATION_CHANNEL_ADAPTERS.get(channel)
    if not adapter:
        return {"delivered": False, "status": "no_adapter", "simulated": False}
    try:
        res = adapter({"channel": channel, "title": title, "body": body, "priority": priority}, prefs)
        return {
            "delivered": bool(res.get("delivered", False)),
            "status": str(res.get("status") or ("delivered" if res.get("delivered") else "failed")),
            "simulated": bool(res.get("simulated", True)),
            "error": res.get("error"),
        }
    except Exception as exc:
        return {
            "delivered": False,
            "status": "failed",
            "simulated": True,
            "error": str(exc)[:250],
        }


def _hydrate_notification_row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["actions"] = json.loads(data.get("actions_json") or "[]")
    except Exception:
        data["actions"] = []
    try:
        data["channels"] = json.loads(data.get("channels_json") or '["in_app"]')
    except Exception:
        data["channels"] = ["in_app"]
    data["is_simulated_delivery"] = bool(data.get("is_simulated_delivery", 0))
    return data


def cancel_notification(
    notification_id: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Cancel an active notification safely so clients/OS bridges remove or suppress it."""
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Notification '{notification_id}' not found.")
        conn.execute(
            """UPDATE proactive_notifications
               SET delivery_status = 'cancelled', cancelled_at = ?, read_at = COALESCE(read_at, ?)
               WHERE id = ?""",
            (ts, ts, notification_id),
        )
        updated = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()
    return _hydrate_notification_row(updated)


def handle_notification_action(
    notification_id: str,
    action: str,
    params: Optional[dict[str, Any]] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Execute an actionable notification command (`snooze`, `complete`, `dismiss`, `cancel`)."""
    init_smart_reminders_schema(custom_path)
    clean_action = (action or "").strip().lower()
    if clean_action not in ("snooze", "complete", "dismiss", "cancel"):
        raise ProactiveValidationError(f"Unsupported notification action '{action}'.")

    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Notification '{notification_id}' not found.")

    if clean_action == "cancel":
        notif = cancel_notification(notification_id, custom_path=custom_path)
        return {"notification": notif, "action_executed": "cancel"}

    target_type = row["target_type"]
    target_id = row["target_id"]
    target_result: Optional[dict[str, Any]] = None

    if target_type == "reminder" and target_id:
        if clean_action == "snooze":
            mins = int((params or {}).get("snooze_minutes") or 15)
            target_result = snooze_reminder(target_id, snooze_minutes=mins, ref_utc=ref_utc, custom_path=custom_path)
        elif clean_action == "complete":
            target_result = complete_reminder(target_id, ref_utc=ref_utc, custom_path=custom_path)

    ts = (ref_utc or now_utc()).isoformat()
    with db(custom_path) as conn:
        conn.execute(
            """UPDATE proactive_notifications
               SET read_at = COALESCE(read_at, ?), delivery_status = 'acknowledged'
               WHERE id = ?""",
            (ts, notification_id),
        )
        updated = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()

    return {
        "notification": _hydrate_notification_row(updated),
        "action_executed": clean_action,
        "target_result": target_result,
    }


# =====================================================================
# DUE REMINDER EVALUATION & MISSED-REMINDER RESTART RECOVERY
# =====================================================================


def evaluate_due_reminders(
    ref_utc: Optional[datetime] = None,
    is_recovery_pass: bool = False,
    missed_threshold_minutes: int = 10,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Evaluate all due or snoozed reminders up to `ref_utc`.

    - Deduplicates every firing via `slot_key = f"reminder:{id}:{scheduled_for_utc}"` so repeated ticks
      or restarts never fire duplicate notifications.
    - Detects missed reminders (overdue by > `missed_threshold_minutes` or during `is_recovery_pass=True`)
      and records `missed_recovered` in `reminder_history`.
    - Advances recurring reminders to their next occurrence or keeps one-time reminders active until
      explicitly snoozed or completed by the user.
    """
    init_smart_reminders_schema(custom_path)
    now_dt = ref_utc or now_utc()
    now_iso_str = now_dt.isoformat()
    prefs = get_extended_intelligence_preferences(custom_path)

    if not prefs["reminders_enabled"]:
        return {"evaluated_at_utc": now_iso_str, "fired": [], "recovered": [], "skipped": "reminders_disabled"}

    with db(custom_path) as conn:
        due_rows = conn.execute(
            """SELECT * FROM smart_reminders
               WHERE status IN ('active', 'snoozed')
                 AND next_fire_at_utc <= ?
               ORDER BY next_fire_at_utc ASC LIMIT 100""",
            (now_iso_str,),
        ).fetchall()

    fired: list[dict[str, Any]] = []
    recovered: list[dict[str, Any]] = []

    for row in due_rows:
        rid = row["id"]
        sched_iso = row["next_fire_at_utc"]
        sched_dt = parse_iso_utc(sched_iso) or now_dt
        overdue_minutes = (now_dt - sched_dt).total_seconds() / 60.0
        is_missed = is_recovery_pass or (overdue_minutes >= missed_threshold_minutes)

        slot_key = f"reminder:{rid}:{sched_iso}"
        if row["last_fired_slot_key"] == slot_key:
            continue

        notif_title = (
            f"Missed Reminder: {row['title']}"
            if is_missed
            else f"Reminder: {row['title']}"
        )
        local_due_str = to_local_dt(sched_dt, row["timezone"]).strftime("%Y-%m-%d %H:%M")
        notif_body = (
            f"Scheduled for {local_due_str} ({row['timezone']}). "
            + (f"{row['notes']} " if row["notes"] else "")
            + ("Recovered after scheduler downtime." if is_missed else "")
        ).strip()

        notif = dispatch_proactive_notification(
            notification_type="missed_reminder_recovery" if is_missed else "smart_reminder",
            title=notif_title,
            body=notif_body,
            priority=row["priority"],
            severity="high" if row["priority"] in ("high", "urgent") else "moderate",
            slot_key=slot_key,
            target_type="reminder",
            target_id=rid,
            project_id=row["project_id"],
            task_id=row["task_id"],
            ref_utc=now_dt,
            custom_path=custom_path,
        )

        # Advance recurring reminder's next_fire_at_utc so future occurrences fire on schedule
        rec_type = row["recurrence_type"]
        next_fire_iso = sched_iso
        if rec_type != "once":
            cfg = json.loads(row["recurrence_config_json"] or "{}")
            nxt_dt = compute_next_recurrence_utc(
                current_due_utc=sched_dt,
                recurrence_type=rec_type,
                timezone_name=row["timezone"],
                local_time_spec=row["local_time_spec"],
                recurrence_config=cfg,
                after_utc=now_dt,
            )
            if nxt_dt:
                next_fire_iso = nxt_dt.isoformat()

        with db(custom_path) as conn:
            conn.execute(
                """UPDATE smart_reminders SET
                    status = 'active',
                    snoozed_until_utc = NULL,
                    last_fired_at_utc = ?,
                    last_fired_slot_key = ?,
                    due_at_utc = ?,
                    next_fire_at_utc = ?,
                    updated_at = ?
                   WHERE id = ?""",
                (now_iso_str, slot_key, next_fire_iso, next_fire_iso, now_iso_str, rid),
            )
            event_type = "missed_recovered" if is_missed else "fired"
            if notif.get("delivery_status") == "failed":
                event_type = "failed_delivery"
            _record_reminder_history(
                conn,
                reminder_id=rid,
                event_type=event_type,
                occurred_at_utc=now_iso_str,
                scheduled_for_utc=sched_iso,
                slot_key=slot_key,
                notification_id=notif.get("id"),
                details=(
                    f"Missed reminder recovered ({int(overdue_minutes)}m overdue)."
                    if is_missed
                    else f"Reminder fired on schedule ({notif.get('delivery_status')})."
                ),
            )

        entry = {
            "reminder_id": rid,
            "title": row["title"],
            "scheduled_for_utc": sched_iso,
            "slot_key": slot_key,
            "notification_id": notif.get("id"),
            "delivery_status": notif.get("delivery_status"),
            "missed_recovery": is_missed,
        }
        if is_missed:
            recovered.append(entry)
        else:
            fired.append(entry)

    return {
        "evaluated_at_utc": now_iso_str,
        "fired": fired,
        "recovered": recovered,
    }


def recover_missed_reminders(
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Explicitly recover missed reminders after scheduler restart or offline period."""
    return evaluate_due_reminders(ref_utc=ref_utc, is_recovery_pass=True, missed_threshold_minutes=0, custom_path=custom_path)


# =====================================================================
# CONTEXTUAL WORKFLOWS (NL PARSING, CONFIRMATION GATE, LIFECYCLE & EXECUTION)
# =====================================================================


def parse_contextual_workflow_request(
    text: str,
    timezone_name: str = "UTC",
    ref_utc: Optional[datetime] = None,
) -> dict[str, Any]:
    """Parse a natural-language contextual workflow request into a structured draft preview.

    Supports all Phase 29 practical workflow patterns:
    1. 'Remind me tomorrow to review a document.' -> `trigger_type = 'reminder_schedule'`
    2. 'Notify me when an approved scheduled task finishes.' -> `trigger_type = 'event_task_completed'`
    3. 'Repeat an approved workflow every weekday.' -> `trigger_type = 'schedule_weekdays'`
    4. 'Alert me when a paired device disconnects.' -> `trigger_type = 'event_device_disconnected'`

    Always sets `status = 'pending_confirmation'` and `requires_confirmation = True`.
    """
    raw = _sanitize_text(text, 600)
    if not raw:
        raise ProactiveValidationError("Contextual workflow prompt cannot be empty.")

    clean_tz = validate_timezone(timezone_name)
    base_utc = ref_utc or now_utc()
    lower = raw.lower()

    # Pattern 1: Paired device disconnect alert
    if re.search(
        r"\b(?:paired\s+device|android|companion|phone|mobile|device)s?\b.*\b(?:disconnect(?:s|ed|ing)?|offline|unpair(?:s|ed|ing)?|drop(?:s|ped)?|lost)\b",
        lower,
    ) or re.search(
        r"\b(?:disconnect(?:s|ed|ing)?|offline)\b.*\b(?:paired\s+device|companion|device)s?\b",
        lower,
    ):
        return {
            "name": "Alert on Paired Device Disconnect",
            "description": "Sends an actionable notification whenever an authenticated paired companion device disconnects or is revoked.",
            "natural_language_prompt": raw,
            "trigger_type": "event_device_disconnected",
            "trigger_config": {"event": "device_disconnected"},
            "action_type": "send_notification",
            "action_config": {
                "title": "Paired Device Disconnected",
                "body": "A paired mobile companion device disconnected from your Nexora workspace.",
                "priority": "high",
            },
            "timezone": clean_tz,
            "next_run_at_utc": None,
            "requires_confirmation": True,
            "status": "pending_confirmation",
        }

    # Pattern 2: Approved scheduled task or job completion alert
    if re.search(
        r"\b(?:notify|alert|tell|message|ping)\b.*\b(?:when|after|once)\b.*\b(?:task|job|workflow|operation)s?\b.*\b(?:finish(?:es|ed|ing)?|complete(?:s|d|ing)?|done|succeed(?:s|ed)?)\b",
        lower,
    ) or re.search(
        r"\b(?:scheduled\s+task|approved\s+.*?\btask)s?\s+(?:finish(?:es|ed)?|complete(?:s|d)?)\b",
        lower,
    ):
        return {
            "name": "Notify When Approved Task Finishes",
            "description": "Monitors approved scheduled tasks/workflows and sends a completion notification when execution finishes.",
            "natural_language_prompt": raw,
            "trigger_type": "event_task_completed",
            "trigger_config": {"event": "approved_task_completed", "require_approved": True},
            "action_type": "send_notification",
            "action_config": {
                "title": "Approved Scheduled Task Finished",
                "body": "Your approved task or scheduled job has completed execution.",
                "priority": "normal",
            },
            "timezone": clean_tz,
            "next_run_at_utc": None,
            "requires_confirmation": True,
            "status": "pending_confirmation",
        }

    # Pattern 3: Repeat an approved workflow every weekday / recurring schedule
    if re.search(r"\b(?:repeat|run|schedule|execute)\b.*\b(?:workflow|automation|routine|job)\b.*\b(?:every\s+weekday|weekdays|monday\s+to\s+friday|daily|every\s+day)\b", lower) or re.search(
        r"\bevery\s+weekday\b.*\b(?:workflow|routine|task)\b", lower
    ):
        rem_preview = parse_natural_language_reminder(raw, timezone_name=clean_tz, ref_utc=base_utc)
        is_weekday = "weekday" in lower or rem_preview["recurrence_type"] == "weekdays"
        return {
            "name": "Weekday Recurring Approved Workflow" if is_weekday else "Recurring Approved Workflow",
            "description": f"Repeats the user-approved workflow on {'weekdays (Mon-Fri)' if is_weekday else 'a daily schedule'} at {rem_preview['local_time_spec']} ({clean_tz}).",
            "natural_language_prompt": raw,
            "trigger_type": "schedule_weekdays" if is_weekday else "schedule_recurring",
            "trigger_config": {
                "local_time_spec": rem_preview["local_time_spec"],
                "weekdays": [0, 1, 2, 3, 4] if is_weekday else [0, 1, 2, 3, 4, 5, 6],
                "recurrence_type": "weekdays" if is_weekday else "daily",
            },
            "action_type": "run_approved_workflow",
            "action_config": {
                "workflow_label": rem_preview["title"],
                "require_prior_approval": True,
            },
            "timezone": clean_tz,
            "next_run_at_utc": rem_preview["due_at_utc"],
            "requires_confirmation": True,
            "status": "pending_confirmation",
        }

    # Pattern 4: Scheduled document review or reminder workflow ("Remind me tomorrow to review a document.")
    rem_preview = parse_natural_language_reminder(raw, timezone_name=clean_tz, ref_utc=base_utc)
    return {
        "name": f"Scheduled Reminder Workflow: {rem_preview['title']}",
        "description": f"Triggers a reminder alert for '{rem_preview['title']}' at {rem_preview['due_at_local']} ({clean_tz}).",
        "natural_language_prompt": raw,
        "trigger_type": "reminder_schedule",
        "trigger_config": {
            "due_at_utc": rem_preview["due_at_utc"],
            "local_time_spec": rem_preview["local_time_spec"],
            "recurrence_type": rem_preview["recurrence_type"],
            "recurrence_config": rem_preview["recurrence_config"],
        },
        "action_type": "create_reminder_alert",
        "action_config": {
            "title": rem_preview["title"],
            "priority": rem_preview["priority"],
        },
        "timezone": clean_tz,
        "next_run_at_utc": rem_preview["due_at_utc"],
        "requires_confirmation": True,
        "status": "pending_confirmation",
    }


def _row_to_contextual_workflow(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "natural_language_prompt": row["natural_language_prompt"],
        "trigger_type": row["trigger_type"],
        "trigger_config": json.loads(row["trigger_config_json"] or "{}"),
        "action_type": row["action_type"],
        "action_config": json.loads(row["action_config_json"] or "{}"),
        "timezone": row["timezone"],
        "status": row["status"],
        "confirmed_by_user": bool(row["confirmed_by_user"]),
        "confirmed_at": row["confirmed_at"],
        "next_run_at_utc": row["next_run_at_utc"],
        "last_run_at_utc": row["last_run_at_utc"],
        "last_run_status": row["last_run_status"],
        "run_count": int(row["run_count"] or 0),
        "failure_count": int(row["failure_count"] or 0),
        "last_error": row["last_error"] or "",
        "created_by_device_id": row["created_by_device_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_contextual_workflow(
    name: Optional[str] = None,
    natural_language_prompt: Optional[str] = None,
    trigger_type: Optional[str] = None,
    trigger_config: Optional[dict[str, Any]] = None,
    action_type: Optional[str] = None,
    action_config: Optional[dict[str, Any]] = None,
    description: str = "",
    timezone_name: str = "UTC",
    confirmed: bool = False,
    created_by_device_id: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a contextual workflow.

    CRITICAL SAFETY INVARIANT:
    If `confirmed=False` (the default when drafting from natural language), the workflow is stored
    in `status='pending_confirmation'` and will NEVER execute until `confirm_contextual_workflow`
    is explicitly called by the user.
    """
    init_smart_reminders_schema(custom_path)
    clean_tz = validate_timezone(timezone_name)

    if natural_language_prompt and not trigger_type:
        parsed = parse_contextual_workflow_request(
            natural_language_prompt,
            timezone_name=clean_tz,
            ref_utc=ref_utc,
        )
        wf_name = _sanitize_text(name or parsed["name"], 200)
        wf_desc = _sanitize_text(description or parsed["description"], 600)
        t_type = parsed["trigger_type"]
        t_cfg = trigger_config or parsed["trigger_config"]
        a_type = action_type or parsed["action_type"]
        a_cfg = action_config or parsed["action_config"]
        next_run_utc = parsed["next_run_at_utc"]
    else:
        wf_name = _sanitize_text(name, 200)
        if not wf_name:
            raise ProactiveValidationError("Workflow name is required.")
        wf_desc = _sanitize_text(description, 600)
        t_type = (trigger_type or "").strip().lower()
        if t_type not in VALID_WORKFLOW_TRIGGERS:
            raise ProactiveValidationError(f"Invalid trigger_type '{trigger_type}'.")
        a_type = (action_type or "").strip().lower()
        if a_type not in VALID_WORKFLOW_ACTIONS:
            raise ProactiveValidationError(f"Invalid action_type '{action_type}'.")
        t_cfg = trigger_config or {}
        a_cfg = action_config or {}
        next_run_utc = t_cfg.get("due_at_utc") or t_cfg.get("next_run_at_utc")

    wid = str(uuid.uuid4())
    ts = (ref_utc or now_utc()).isoformat()
    initial_status = "active" if confirmed else "pending_confirmation"
    confirmed_at = ts if confirmed else None

    with db(custom_path) as conn:
        conn.execute(
            """INSERT INTO contextual_workflows(
                id, name, description, natural_language_prompt,
                trigger_type, trigger_config_json, action_type, action_config_json,
                timezone, status, confirmed_by_user, confirmed_at, next_run_at_utc,
                created_by_device_id, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                wid,
                wf_name,
                wf_desc,
                _sanitize_text(natural_language_prompt or "", 600),
                t_type,
                json.dumps(t_cfg, ensure_ascii=False),
                a_type,
                json.dumps(a_cfg, ensure_ascii=False),
                clean_tz,
                initial_status,
                int(bool(confirmed)),
                confirmed_at,
                next_run_utc,
                created_by_device_id,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (wid,)).fetchone()
    return _row_to_contextual_workflow(row)


def confirm_contextual_workflow(
    workflow_id: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Explicitly confirm and activate a pending contextual workflow."""
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Contextual workflow '{workflow_id}' not found.")
        if row["status"] == "cancelled":
            raise ProactiveValidationError("Cannot confirm a cancelled workflow.")

        conn.execute(
            """UPDATE contextual_workflows SET
                status = 'active',
                confirmed_by_user = 1,
                confirmed_at = COALESCE(confirmed_at, ?),
                updated_at = ?
               WHERE id = ?""",
            (ts, ts, workflow_id),
        )
        updated = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
    return _row_to_contextual_workflow(updated)


def pause_contextual_workflow(workflow_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Contextual workflow '{workflow_id}' not found.")
        conn.execute(
            "UPDATE contextual_workflows SET status = 'paused', updated_at = ? WHERE id = ?",
            (ts, workflow_id),
        )
        updated = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
    return _row_to_contextual_workflow(updated)


def resume_contextual_workflow(workflow_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Contextual workflow '{workflow_id}' not found.")
        if not row["confirmed_by_user"]:
            raise ProactiveValidationError(
                "Cannot resume an unconfirmed workflow. Confirm the workflow first."
            )
        conn.execute(
            "UPDATE contextual_workflows SET status = 'active', updated_at = ? WHERE id = ?",
            (ts, workflow_id),
        )
        updated = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
    return _row_to_contextual_workflow(updated)


def delete_contextual_workflow(workflow_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_smart_reminders_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM contextual_workflows WHERE id = ?", (workflow_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Contextual workflow '{workflow_id}' not found.")
        conn.execute(
            """UPDATE proactive_notifications SET
                delivery_status = 'cancelled', cancelled_at = ?
               WHERE target_type = 'contextual_workflow' AND target_id = ? AND read_at IS NULL""",
            (ts, workflow_id),
        )
        conn.execute("DELETE FROM contextual_workflow_runs WHERE workflow_id = ?", (workflow_id,))
        conn.execute("DELETE FROM contextual_workflows WHERE id = ?", (workflow_id,))
    return {"deleted": True, "id": workflow_id}


def list_contextual_workflows(
    status: Optional[str] = None,
    limit: int = 100,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_smart_reminders_schema(custom_path)
    bound = max(1, min(limit, 200))
    with db(custom_path) as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM contextual_workflows WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                (status.strip().lower(), bound),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM contextual_workflows ORDER BY updated_at DESC LIMIT ?",
                (bound,),
            ).fetchall()
    return [_row_to_contextual_workflow(r) for r in rows]


def list_contextual_workflow_runs(
    workflow_id: Optional[str] = None,
    limit: int = 50,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_smart_reminders_schema(custom_path)
    bound = max(1, min(limit, 200))
    with db(custom_path) as conn:
        if workflow_id:
            rows = conn.execute(
                "SELECT * FROM contextual_workflow_runs WHERE workflow_id = ? ORDER BY started_at DESC LIMIT ?",
                (workflow_id, bound),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM contextual_workflow_runs ORDER BY started_at DESC LIMIT ?",
                (bound,),
            ).fetchall()
    return [dict(r) for r in rows]


def trigger_contextual_workflow_event(
    trigger_type: str,
    event_payload: Optional[dict[str, Any]] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Evaluate active, user-confirmed contextual workflows matching `trigger_type`
    (e.g., `'event_task_completed'` or `'event_device_disconnected'`).

    Unconfirmed (`pending_confirmation`) or `paused` workflows are strictly ignored.
    """
    init_smart_reminders_schema(custom_path)
    now_dt = ref_utc or now_utc()
    ts = now_dt.isoformat()
    payload = event_payload or {}
    event_id = str(payload.get("event_id") or payload.get("task_id") or payload.get("device_id") or ts)

    with db(custom_path) as conn:
        rows = conn.execute(
            """SELECT * FROM contextual_workflows
               WHERE trigger_type = ?
                 AND status = 'active'
                 AND confirmed_by_user = 1""",
            (trigger_type,),
        ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        wid = row["id"]
        slot_key = f"wf_event:{wid}:{trigger_type}:{event_id}"
        run_id = str(uuid.uuid4())
        try:
            with db(custom_path) as conn:
                conn.execute(
                    """INSERT INTO contextual_workflow_runs(
                        id, workflow_id, slot_key, trigger_event, status, started_at
                    ) VALUES (?,?,?,?,'running',?)""",
                    (run_id, wid, slot_key, trigger_type, ts),
                )
        except sqlite3.IntegrityError:
            # Already executed for this slot_key
            continue

        action_cfg = json.loads(row["action_config_json"] or "{}")
        notif_title = action_cfg.get("title") or row["name"]
        if trigger_type == "event_task_completed" and payload.get("title"):
            notif_title = f"Completed: {payload['title']}"
            notif_body = f"Approved task '{payload['title']}' finished execution."
        elif trigger_type == "event_device_disconnected":
            dev_name = payload.get("device_name") or payload.get("device_id") or "Companion device"
            notif_title = f"Paired Device Disconnected: {dev_name}"
            notif_body = f"Paired device '{dev_name}' disconnected ({payload.get('reason') or 'connection closed'})."
        else:
            notif_body = action_cfg.get("body") or row["description"] or f"Contextual workflow '{row['name']}' triggered."

        notif = dispatch_proactive_notification(
            notification_type=f"workflow_{trigger_type}",
            title=notif_title,
            body=notif_body,
            priority=action_cfg.get("priority") or "normal",
            severity="high" if trigger_type == "event_device_disconnected" else "moderate",
            slot_key=slot_key,
            target_type="contextual_workflow",
            target_id=wid,
            ref_utc=now_dt,
            custom_path=custom_path,
        )

        run_status = "failed" if notif.get("delivery_status") == "failed" else "completed"
        err_detail = notif.get("last_error") or ""
        fin_ts = now_iso()

        with db(custom_path) as conn:
            conn.execute(
                """UPDATE contextual_workflow_runs SET
                    status = ?, notification_id = ?, output_summary = ?, error_detail = ?, finished_at = ?
                   WHERE id = ?""",
                (run_status, notif.get("id"), notif_body, err_detail, fin_ts, run_id),
            )
            conn.execute(
                """UPDATE contextual_workflows SET
                    last_run_at_utc = ?,
                    last_run_status = ?,
                    run_count = COALESCE(run_count, 0) + 1,
                    failure_count = COALESCE(failure_count, 0) + ?,
                    last_error = ?,
                    updated_at = ?
                   WHERE id = ?""",
                (fin_ts, run_status, 1 if run_status == "failed" else 0, err_detail, fin_ts, wid),
            )

        results.append(
            {
                "workflow_id": wid,
                "run_id": run_id,
                "slot_key": slot_key,
                "status": run_status,
                "notification_id": notif.get("id"),
            }
        )
    return results


def evaluate_scheduled_contextual_workflows(
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Evaluate active, user-confirmed time-scheduled contextual workflows (`reminder_schedule`, `schedule_weekdays`, `schedule_recurring`)."""
    init_smart_reminders_schema(custom_path)
    now_dt = ref_utc or now_utc()
    now_iso_str = now_dt.isoformat()

    with db(custom_path) as conn:
        rows = conn.execute(
            """SELECT * FROM contextual_workflows
               WHERE status = 'active'
                 AND confirmed_by_user = 1
                 AND trigger_type IN ('reminder_schedule', 'schedule_weekdays', 'schedule_recurring')
                 AND next_run_at_utc IS NOT NULL
                 AND next_run_at_utc <= ?""",
            (now_iso_str,),
        ).fetchall()

    executed: list[dict[str, Any]] = []
    for row in rows:
        wid = row["id"]
        sched_iso = row["next_run_at_utc"]
        slot_key = f"wf_sched:{wid}:{sched_iso}"
        run_id = str(uuid.uuid4())
        try:
            with db(custom_path) as conn:
                conn.execute(
                    """INSERT INTO contextual_workflow_runs(
                        id, workflow_id, slot_key, trigger_event, status, started_at
                    ) VALUES (?,?,?,?,'running',?)""",
                    (run_id, wid, slot_key, row["trigger_type"], now_iso_str),
                )
        except sqlite3.IntegrityError:
            continue

        t_cfg = json.loads(row["trigger_config_json"] or "{}")
        a_cfg = json.loads(row["action_config_json"] or "{}")

        notif = dispatch_proactive_notification(
            notification_type="contextual_workflow_schedule",
            title=a_cfg.get("title") or row["name"],
            body=row["description"] or f"Scheduled workflow '{row['name']}' triggered.",
            priority=a_cfg.get("priority") or "normal",
            severity="moderate",
            slot_key=slot_key,
            target_type="contextual_workflow",
            target_id=wid,
            ref_utc=now_dt,
            custom_path=custom_path,
        )

        rec_type = t_cfg.get("recurrence_type") or (
            "weekdays" if row["trigger_type"] == "schedule_weekdays" else "daily" if row["trigger_type"] == "schedule_recurring" else "once"
        )
        sched_dt = parse_iso_utc(sched_iso) or now_dt
        nxt_dt = compute_next_recurrence_utc(
            current_due_utc=sched_dt,
            recurrence_type=rec_type,
            timezone_name=row["timezone"],
            local_time_spec=t_cfg.get("local_time_spec") or "09:00",
            recurrence_config=t_cfg,
            after_utc=now_dt,
        )
        nxt_iso = nxt_dt.isoformat() if nxt_dt else None
        next_wf_status = "active" if nxt_iso else "completed"
        run_status = "failed" if notif.get("delivery_status") == "failed" else "completed"
        err_detail = notif.get("last_error") or ""

        with db(custom_path) as conn:
            conn.execute(
                """UPDATE contextual_workflow_runs SET
                    status = ?, notification_id = ?, output_summary = ?, error_detail = ?, finished_at = ?
                   WHERE id = ?""",
                (run_status, notif.get("id"), f"Executed {row['name']}", err_detail, now_iso_str, run_id),
            )
            conn.execute(
                """UPDATE contextual_workflows SET
                    status = ?,
                    next_run_at_utc = ?,
                    last_run_at_utc = ?,
                    last_run_status = ?,
                    run_count = COALESCE(run_count, 0) + 1,
                    failure_count = COALESCE(failure_count, 0) + ?,
                    last_error = ?,
                    updated_at = ?
                   WHERE id = ?""",
                (
                    next_wf_status,
                    nxt_iso,
                    now_iso_str,
                    run_status,
                    1 if run_status == "failed" else 0,
                    err_detail,
                    now_iso_str,
                    wid,
                ),
            )
        executed.append({"workflow_id": wid, "run_id": run_id, "slot_key": slot_key, "status": run_status})
    return executed


# =====================================================================
# EXTENDED PREFERENCES & PRIVACY TRANSPARENCY EXPLANATION
# =====================================================================


def get_extended_intelligence_preferences(custom_path: Optional[Path] = None) -> dict[str, Any]:
    """Return all proactive & notification preferences including Phase 29 per-feature controls."""
    init_smart_reminders_schema(custom_path)
    base = get_intelligence_preferences(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM intelligence_preferences WHERE id = 1").fetchone()
    if not row:
        return base
    keys = row.keys()
    base.update(
        {
            "reminders_enabled": bool(row["reminders_enabled"]) if "reminders_enabled" in keys else True,
            "suggest_pending_tasks": bool(row["suggest_pending_tasks"]) if "suggest_pending_tasks" in keys else True,
            "suggest_upcoming_reminders": bool(row["suggest_upcoming_reminders"]) if "suggest_upcoming_reminders" in keys else True,
            "suggest_repeated_workflows": bool(row["suggest_repeated_workflows"]) if "suggest_repeated_workflows" in keys else True,
            "suggest_incomplete_operations": bool(row["suggest_incomplete_operations"]) if "suggest_incomplete_operations" in keys else True,
            "desktop_notifications_enabled": bool(row["desktop_notifications_enabled"]) if "desktop_notifications_enabled" in keys else False,
            "android_notifications_enabled": bool(row["android_notifications_enabled"]) if "android_notifications_enabled" in keys else True,
            "max_notifications_per_hour": int(row["max_notifications_per_hour"]) if "max_notifications_per_hour" in keys else 10,
            "quiet_hours_allow_urgent": bool(row["quiet_hours_allow_urgent"]) if "quiet_hours_allow_urgent" in keys else False,
        }
    )
    return base


def update_extended_intelligence_preferences(
    updates: dict[str, Any],
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Update both core and Phase 29 extended intelligence preferences with validation."""
    init_smart_reminders_schema(custom_path)
    from .proactive_intelligence import update_intelligence_preferences

    update_intelligence_preferences(updates, custom_path=custom_path)
    current = get_extended_intelligence_preferences(custom_path)

    def _b(k: str) -> int:
        val = updates.get(k, current[k])
        if not isinstance(val, bool):
            raise ProactiveValidationError(f"Field '{k}' must be a boolean.")
        return int(val)

    max_per_hr = updates.get("max_notifications_per_hour", current["max_notifications_per_hour"])
    if isinstance(max_per_hr, bool) or not isinstance(max_per_hr, int) or max_per_hr < 1 or max_per_hr > 120:
        raise ProactiveValidationError("Field 'max_notifications_per_hour' must be an integer between 1 and 120.")

    with db(custom_path) as conn:
        conn.execute(
            """UPDATE intelligence_preferences SET
                reminders_enabled = ?,
                suggest_pending_tasks = ?,
                suggest_upcoming_reminders = ?,
                suggest_repeated_workflows = ?,
                suggest_incomplete_operations = ?,
                desktop_notifications_enabled = ?,
                android_notifications_enabled = ?,
                max_notifications_per_hour = ?,
                quiet_hours_allow_urgent = ?,
                updated_at = ?
               WHERE id = 1""",
            (
                _b("reminders_enabled"),
                _b("suggest_pending_tasks"),
                _b("suggest_upcoming_reminders"),
                _b("suggest_repeated_workflows"),
                _b("suggest_incomplete_operations"),
                _b("desktop_notifications_enabled"),
                _b("android_notifications_enabled"),
                max_per_hr,
                _b("quiet_hours_allow_urgent"),
                now_iso(),
            ),
        )
    return get_extended_intelligence_preferences(custom_path)


def get_proactive_privacy_explanation(custom_path: Optional[Path] = None) -> dict[str, Any]:
    """Return a transparent explanation of what local data is used by Proactive AI and what is strictly never monitored."""
    prefs = get_extended_intelligence_preferences(custom_path)
    return {
        "proactive_enabled": prefs["proactive_enabled"],
        "local_data_sources_used": [
            {
                "source": "Workspace Tasks & Projects (SQLite `tasks`, `projects`)",
                "purpose": "Identify pending deadlines, overdue items, and blocked dependencies.",
                "controlled_by": "suggest_pending_tasks",
                "enabled": prefs["suggest_pending_tasks"],
            },
            {
                "source": "User-Confirmed Smart Reminders (SQLite `smart_reminders`)",
                "purpose": "Deliver scheduled alerts, recover missed reminders after downtime, and surface upcoming reminders.",
                "controlled_by": "reminders_enabled & suggest_upcoming_reminders",
                "enabled": prefs["reminders_enabled"] and prefs["suggest_upcoming_reminders"],
            },
            {
                "source": "Approved Automation & Scheduled Job History (SQLite `scheduled_jobs`, `task_runs`)",
                "purpose": "Suggest recurring schedules for frequently repeated user-approved workflows and detect incomplete/interrupted operations.",
                "controlled_by": "suggest_repeated_workflows & suggest_incomplete_operations",
                "enabled": prefs["suggest_repeated_workflows"] or prefs["suggest_incomplete_operations"],
            },
            {
                "source": "Approved Non-Sensitive Personal Memories (SQLite `personal_memories`)",
                "purpose": "Include explicitly approved workspace context in Daily Briefings while filtering out sensitive/credential strings.",
                "controlled_by": "proactive_enabled",
                "enabled": prefs["proactive_enabled"],
            },
        ],
        "strictly_never_monitored": [
            "Microphone or background audio (never recorded or listened to silently)",
            "Camera or webcam feed",
            "Live screen capture or background window scraping",
            "Personal files or folders outside explicit user uploads",
            "External calendars, emails, or real-world events not stored in local workspace tables",
        ],
        "confirmation_guarantees": [
            "Ordinary conversation never silently creates reminders.",
            "Natural-language reminders and contextual workflows require explicit user confirmation before activation.",
            "Every workflow can be paused, resumed, or deleted at any time.",
            "Quiet hours and per-hour notification rate caps are enforced locally.",
        ],
    }
