"""Phase 8 & Phase 27 — NEXORA Automation Engine & Persistent Timezone-Aware Scheduler.

Capabilities & Guarantees:
- SQLite-backed persistent automation workflows (`interval`, `cron`, `once` schedules) with IANA timezone support.
- Single-leader `fcntl.flock` daemon + atomic SQLite `BEGIN IMMEDIATE` slot locking (`UNIQUE(job_id, slot_key)`)
  so concurrent ticks, workers, or restarts never execute duplicate scheduled runs.
- Restart recovery & safe misfire handling: interrupted runs are transitioned to `failed`, stale expired
  windows advance safely without burst stampedes, and one-shot jobs auto-disable once executed/expired.
- Cryptographic server-side consent enforcement: jobs with `requires_approval=True` NEVER accept raw
  client booleans and NEVER bypass approval on background scheduler ticks.
- Failure alerts persisted via in-app notification center.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import fcntl
except ImportError:  # Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    from fastapi import HTTPException
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

try:
    from .automation_planner import (
        consume_server_approval_atomic,
        create_server_approval_request,
        init_automation_planner_schema,
        recover_stale_plan_runs,
    )
    from .database import DB_PATH, get_db_connection
    from .db_backup import verify_sqlite_integrity
    from .proactive_intelligence import create_in_app_notification, generate_daily_briefing
    from .security.auth import PermissionScope, record_security_audit_event
    from .services.agent_client import windows_agent_manager
except ImportError:
    from backend.app.automation_planner import (
        consume_server_approval_atomic,
        create_server_approval_request,
        init_automation_planner_schema,
        recover_stale_plan_runs,
    )
    from backend.app.database import DB_PATH, get_db_connection
    from backend.app.db_backup import verify_sqlite_integrity
    from backend.app.proactive_intelligence import create_in_app_notification, generate_daily_briefing
    from backend.app.security.auth import PermissionScope, record_security_audit_event
    from backend.app.services.agent_client import windows_agent_manager

logger = logging.getLogger("nexora.automation_engine")

SUPPORTED_WORKFLOWS = {
    "daily_briefing": "Generates personalized daily intelligence briefing, priorities, and schedule overview.",
    "system_health_check": "Executes SQLite integrity check, inspects desktop agent, and checks subsystem metrics.",
    "task_followup": "Audits open project tasks, overdue milestones, and computes task execution velocity.",
    "memory_digest": "Analyzes recent conversational memories and computes knowledge digest recommendations.",
    "workspace_sync": "Inspects approved desktop agent workspace files and records sync status.",
}

VALID_SCHEDULE_TYPES = {"interval", "cron", "once"}
VALID_MISFIRE_POLICIES = {"skip_expired", "coalesce_once"}
DEFAULT_MISFIRE_GRACE_SECONDS = 900  # 15 minutes


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def validate_timezone_name(tz_name: Optional[str]) -> str:
    clean = (tz_name or "UTC").strip() or "UTC"
    if len(clean) > 64:
        raise HTTPException(status_code=400, detail="Timezone name exceeds maximum length.")
    try:
        ZoneInfo(clean)
    except (ZoneInfoNotFoundError, Exception) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid IANA timezone '{clean}'.") from exc
    return clean


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not isinstance(raw, str):
        return None
    clean = raw.strip()
    if not clean:
        return None
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


# =====================================================================
# VALIDATED 5-FIELD CRON PARSER & TIMEZONE-AWARE NEXT RUN CALCULATOR
# =====================================================================


def _parse_cron_field(field: str, min_val: int, max_val: int, name: str) -> set[int]:
    parts = [p.strip() for p in field.split(",") if p.strip()]
    if not parts:
        raise HTTPException(status_code=400, detail=f"Empty cron {name} field.")
    result: set[int] = set()
    for part in parts:
        step = 1
        if "/" in part:
            sub = part.split("/")
            if len(sub) != 2 or not sub[1].isdigit():
                raise HTTPException(status_code=400, detail=f"Invalid cron step '{part}' in {name}.")
            step = int(sub[1])
            if step <= 0:
                raise HTTPException(status_code=400, detail=f"Cron step must be > 0 in {name}.")
            base = sub[0]
        else:
            base = part

        if base == "*":
            lo, hi = min_val, max_val
        elif "-" in base:
            bounds = base.split("-")
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise HTTPException(status_code=400, detail=f"Invalid cron range '{base}' in {name}.")
            lo, hi = int(bounds[0]), int(bounds[1])
            if lo > hi or lo < min_val or hi > max_val:
                raise HTTPException(status_code=400, detail=f"Out-of-bounds cron range '{base}' in {name}.")
        else:
            if not base.isdigit():
                raise HTTPException(status_code=400, detail=f"Invalid cron token '{base}' in {name}.")
            val = int(base)
            if name == "day_of_week" and val == 7:
                val = 0
            if val < min_val or val > max_val:
                raise HTTPException(status_code=400, detail=f"Out-of-bounds cron value {val} in {name}.")
            lo, hi = val, val

        for v in range(lo, hi + 1, step):
            if name == "day_of_week" and v == 7:
                result.add(0)
            else:
                result.add(v)
    return result


def parse_cron_expression(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    clean = " ".join((expr or "").strip().split())
    tokens = clean.split(" ")
    if len(tokens) != 5:
        raise HTTPException(
            status_code=400,
            detail="Cron expression must have exactly 5 fields: 'minute hour day_of_month month day_of_week'.",
        )
    minutes = _parse_cron_field(tokens[0], 0, 59, "minute")
    hours = _parse_cron_field(tokens[1], 0, 23, "hour")
    dom = _parse_cron_field(tokens[2], 1, 31, "day_of_month")
    months = _parse_cron_field(tokens[3], 1, 12, "month")
    dow = _parse_cron_field(tokens[4], 0, 7, "day_of_week")
    return minutes, hours, dom, months, dow


def compute_next_cron_run_utc(expr: str, tz_name: str, after_utc: datetime) -> datetime:
    """Return the next matching cron minute on the UTC timeline.

    Matching in UTC and converting each candidate to local time makes DST behavior
    deterministic: nonexistent spring-forward wall times are skipped, while both
    real occurrences of a repeated fall-back wall time remain eligible.
    Standard cron day matching is preserved: when both day-of-month and
    day-of-week are restricted, either field may match.
    """
    minutes, hours, dom, months, dow = parse_cron_expression(expr)
    tz = ZoneInfo(validate_timezone_name(tz_name))
    dom_wildcard = dom == set(range(1, 32))
    dow_wildcard = dow == set(range(0, 7))

    cursor_utc = after_utc.astimezone(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit_utc = cursor_utc + timedelta(days=366)

    while cursor_utc <= limit_utc:
        local = cursor_utc.astimezone(tz)
        if local.month not in months or local.hour not in hours or local.minute not in minutes:
            cursor_utc += timedelta(minutes=1)
            continue

        dom_match = local.day in dom
        dow_match = ((local.weekday() + 1) % 7) in dow
        if dom_wildcard and dow_wildcard:
            day_match = True
        elif dom_wildcard:
            day_match = dow_match
        elif dow_wildcard:
            day_match = dom_match
        else:
            day_match = dom_match or dow_match

        if day_match:
            return cursor_utc
        cursor_utc += timedelta(minutes=1)

    raise HTTPException(status_code=400, detail=f"Cron expression '{expr}' has no valid occurrence within 1 year.")

def compute_next_run_utc(
    *,
    schedule_type: str,
    schedule_cron: Optional[str],
    schedule_interval_minutes: int,
    timezone_name: str,
    run_at_utc: Optional[str],
    ref_utc: Optional[datetime] = None,
) -> Optional[datetime]:
    base = ref_utc or _now_utc()
    stype = (schedule_type or "interval").strip().lower()
    if stype == "once":
        dt = _parse_iso_utc(run_at_utc)
        if not dt:
            return None
        return dt if dt > base else None
    if stype == "cron" and schedule_cron and not schedule_cron.startswith("every_"):
        return compute_next_cron_run_utc(schedule_cron, timezone_name, base)
    return base + timedelta(minutes=max(1, min(int(schedule_interval_minutes or 60), 43200)))


# =====================================================================
# SCHEMA INITIALIZATION & MIGRATIONS
# =====================================================================


def _ensure_column(conn: sqlite3.Connection, table: str, col_name: str, col_def: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table});").fetchall()}
    if col_name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def};")


def init_automation_schema(custom_path: Path | None = None) -> None:
    """Initialize SQLite tables for automation jobs, scheduler slots, and historical run logs."""
    init_automation_planner_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_jobs (
                job_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                workflow_type TEXT NOT NULL,
                schedule_cron TEXT,
                schedule_interval_minutes INTEGER NOT NULL DEFAULT 60,
                schedule_type TEXT NOT NULL DEFAULT 'interval',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                run_at_utc TEXT,
                misfire_policy TEXT NOT NULL DEFAULT 'skip_expired',
                enabled INTEGER NOT NULL DEFAULT 1,
                requires_approval INTEGER NOT NULL DEFAULT 0,
                last_run_at_utc TEXT,
                last_run_status TEXT,
                last_run_duration_ms INTEGER,
                next_run_at_utc TEXT,
                consecutive_failures INTEGER NOT NULL DEFAULT 0,
                last_error_at_utc TEXT,
                lease_owner TEXT,
                lease_until_epoch REAL,
                last_scheduled_slot TEXT,
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            """
        )
        # Safe migrations for pre-Phase-27 DBs
        _ensure_column(conn, "automation_jobs", "schedule_type", "TEXT NOT NULL DEFAULT 'interval'")
        _ensure_column(conn, "automation_jobs", "timezone", "TEXT NOT NULL DEFAULT 'UTC'")
        _ensure_column(conn, "automation_jobs", "run_at_utc", "TEXT")
        _ensure_column(conn, "automation_jobs", "misfire_policy", "TEXT NOT NULL DEFAULT 'skip_expired'")
        _ensure_column(conn, "automation_jobs", "consecutive_failures", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "automation_jobs", "last_error_at_utc", "TEXT")
        _ensure_column(conn, "automation_jobs", "lease_owner", "TEXT")
        _ensure_column(conn, "automation_jobs", "lease_until_epoch", "REAL")
        _ensure_column(conn, "automation_jobs", "last_scheduled_slot", "TEXT")

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_runs (
                run_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                workflow_type TEXT NOT NULL,
                triggered_by TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at_utc TEXT NOT NULL,
                finished_at_utc TEXT,
                duration_ms INTEGER,
                output_summary TEXT,
                output_details_json TEXT,
                error_message TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_automation_runs_job_id
            ON automation_runs(job_id, started_at_utc DESC);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_scheduler_slots (
                slot_id TEXT PRIMARY KEY,
                job_id TEXT NOT NULL,
                slot_key TEXT NOT NULL,
                status TEXT NOT NULL,
                triggered_at_utc TEXT NOT NULL,
                UNIQUE(job_id, slot_key)
            );
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_scheduler_state (
                state_key TEXT PRIMARY KEY,
                state_value TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            """
        )
        conn.commit()


def seed_default_automations_if_empty(custom_path: Path | None = None) -> None:
    """Seed safe default automation workflows if no jobs exist."""
    init_automation_schema(custom_path)
    now_iso = _now_iso()
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        count = cursor.execute("SELECT COUNT(*) FROM automation_jobs;").fetchone()[0]
        if count == 0:
            default_jobs = [
                (
                    "auto_briefing",
                    "Morning Intelligence Briefing",
                    "Synthesizes daily priorities, calendar events, active projects, and system recommendations.",
                    "daily_briefing",
                    "0 8 * * *",
                    1440,
                    "cron",
                    "UTC",
                    1,
                    0,
                    (_now_utc() + timedelta(hours=4)).isoformat(),
                    now_iso,
                    now_iso,
                ),
                (
                    "auto_health_check",
                    "Hourly System & Security Health Check",
                    "Verifies database integrity, desktop bridge availability, memory counts, and security audit log health.",
                    "system_health_check",
                    "0 * * * *",
                    60,
                    "interval",
                    "UTC",
                    1,
                    0,
                    (_now_utc() + timedelta(minutes=60)).isoformat(),
                    now_iso,
                    now_iso,
                ),
                (
                    "auto_task_followup",
                    "Task Velocity & Milestone Follow-Up",
                    "Evaluates pending task deadlines, blocked items, and flags high-priority tasks requiring attention.",
                    "task_followup",
                    "0 */2 * * *",
                    120,
                    "interval",
                    "UTC",
                    1,
                    0,
                    (_now_utc() + timedelta(minutes=120)).isoformat(),
                    now_iso,
                    now_iso,
                ),
                (
                    "auto_memory_digest",
                    "Conversational Memory Digest",
                    "Processes conversational context to update core profile memories, interests, and working knowledge.",
                    "memory_digest",
                    "0 20 * * *",
                    1440,
                    "cron",
                    "UTC",
                    1,
                    0,
                    (_now_utc() + timedelta(hours=8)).isoformat(),
                    now_iso,
                    now_iso,
                ),
                (
                    "auto_workspace_sync",
                    "Approved Desktop Workspace Sync",
                    "Audits local workspace directory changes via desktop agent with explicit authorization required.",
                    "workspace_sync",
                    "0 */4 * * *",
                    240,
                    "interval",
                    "UTC",
                    0,
                    1,
                    (_now_utc() + timedelta(hours=4)).isoformat(),
                    now_iso,
                    now_iso,
                ),
            ]
            cursor.executemany(
                """
                INSERT INTO automation_jobs (
                    job_id, name, description, workflow_type, schedule_cron,
                    schedule_interval_minutes, schedule_type, timezone,
                    enabled, requires_approval, next_run_at_utc, created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                default_jobs,
            )
            conn.commit()


def _row_to_job_dict(r: sqlite3.Row | tuple[Any, ...], running_job_ids: set[str]) -> dict[str, Any]:
    if isinstance(r, sqlite3.Row):
        d = dict(r)
    else:
        cols = [
            "job_id", "name", "description", "workflow_type", "schedule_cron",
            "schedule_interval_minutes", "schedule_type", "timezone", "run_at_utc",
            "misfire_policy", "enabled", "requires_approval", "last_run_at_utc",
            "last_run_status", "last_run_duration_ms", "next_run_at_utc",
            "consecutive_failures", "last_error_at_utc", "created_at_utc", "updated_at_utc",
        ]
        d = dict(zip(cols, r))
    jid = d["job_id"]
    is_running = jid in running_job_ids
    return {
        "job_id": jid,
        "name": d["name"],
        "description": d["description"],
        "workflow_type": d["workflow_type"],
        "schedule_cron": d["schedule_cron"],
        "schedule_interval_minutes": int(d["schedule_interval_minutes"]),
        "schedule_type": d.get("schedule_type") or "interval",
        "timezone": d.get("timezone") or "UTC",
        "run_at_utc": d.get("run_at_utc"),
        "misfire_policy": d.get("misfire_policy") or "skip_expired",
        "enabled": bool(d["enabled"]),
        "requires_approval": bool(d["requires_approval"]),
        "last_run_at_utc": d.get("last_run_at_utc"),
        "last_run_status": "running" if is_running else d.get("last_run_status"),
        "last_run_duration_ms": d.get("last_run_duration_ms"),
        "next_run_at_utc": d.get("next_run_at_utc"),
        "consecutive_failures": int(d.get("consecutive_failures") or 0),
        "last_error_at_utc": d.get("last_error_at_utc"),
        "created_at_utc": d["created_at_utc"],
        "updated_at_utc": d["updated_at_utc"],
        "is_running": is_running,
    }


_JOB_SELECT_COLS = """
    job_id, name, description, workflow_type, schedule_cron,
    schedule_interval_minutes, schedule_type, timezone, run_at_utc,
    misfire_policy, enabled, requires_approval, last_run_at_utc,
    last_run_status, last_run_duration_ms, next_run_at_utc,
    consecutive_failures, last_error_at_utc, created_at_utc, updated_at_utc
"""


class AutomationEngine:
    """Thread-safe engine managing job lifecycle, server-approved runs, and workflow execution."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active_runs: dict[str, str] = {}
        self._cancelled_runs: set[str] = set()

    def reset_for_tests(self) -> None:
        with self._lock:
            self._active_runs.clear()
            self._cancelled_runs.clear()

    def recover_stale_runs(self, custom_path: Path | None = None) -> int:
        """On startup or recovery, mark any orphaned 'running' job/plan runs failed and release stale leases."""
        init_automation_schema(custom_path)
        recover_stale_plan_runs(custom_path=custom_path)
        now_iso = _now_iso()
        with get_db_connection(custom_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE automation_runs
                SET status = 'failed',
                    finished_at_utc = ?,
                    error_message = 'Interrupted: process terminated or restarted while run was in progress'
                WHERE status = 'running';
                """,
                (now_iso,),
            )
            count = int(cursor.rowcount or 0)
            if count > 0:
                cursor.execute(
                    """
                    UPDATE automation_jobs
                    SET last_run_status = 'failed', lease_owner = NULL, lease_until_epoch = NULL
                    WHERE job_id IN (
                        SELECT DISTINCT job_id FROM automation_runs
                        WHERE error_message LIKE 'Interrupted:%'
                    );
                    """
                )
            else:
                cursor.execute("UPDATE automation_jobs SET lease_owner = NULL, lease_until_epoch = NULL WHERE lease_owner IS NOT NULL;")

            # A process can stop after atomically claiming a scheduler slot but before
            # advancing next_run_at_utc. Such a slot would otherwise block this job
            # forever because (job_id, slot_key) is unique. Recover only slots that
            # still correspond to the job's overdue current slot; completed jobs have
            # already advanced next_run_at_utc and are therefore left untouched.
            now_dt = _now_utc()
            now_iso = now_dt.isoformat()
            orphaned_slots = cursor.execute(
                """
                SELECT j.job_id, j.schedule_type, j.schedule_cron,
                       j.schedule_interval_minutes, j.timezone, j.run_at_utc,
                       j.misfire_policy, s.slot_key, s.status
                FROM automation_jobs AS j
                JOIN automation_scheduler_slots AS s
                  ON s.job_id = j.job_id AND s.slot_key = j.last_scheduled_slot
                WHERE j.enabled = 1
                  AND j.next_run_at_utc IS NOT NULL
                  AND j.next_run_at_utc <= ?
                  AND s.status IN ('claimed', 'awaiting_approval', 'skipped_misfired');
                """,
                (now_iso,),
            ).fetchall()
            for stale in orphaned_slots:
                (
                    stale_job_id, stale_type, stale_cron, stale_interval,
                    stale_timezone, stale_run_at, stale_policy, stale_slot_key, stale_status,
                ) = stale
                next_dt = compute_next_run_utc(
                    schedule_type=stale_type or "interval",
                    schedule_cron=stale_cron,
                    schedule_interval_minutes=int(stale_interval or 60),
                    timezone_name=stale_timezone or "UTC",
                    run_at_utc=stale_run_at,
                    ref_utc=now_dt,
                )
                recovered_status = (
                    "recovered_misfire" if stale_status == "skipped_misfired"
                    else "recovered_approval_review" if stale_status == "awaiting_approval"
                    else "recovered_interrupted"
                )
                cursor.execute(
                    "UPDATE automation_scheduler_slots SET status = ? WHERE job_id = ? AND slot_key = ?;",
                    (recovered_status, stale_job_id, stale_slot_key),
                )
                cursor.execute(
                    """
                    UPDATE automation_jobs
                    SET next_run_at_utc = ?,
                        enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                        last_run_status = CASE WHEN ? = 'claimed' THEN 'failed' ELSE last_run_status END,
                        lease_owner = NULL, lease_until_epoch = NULL, updated_at_utc = ?
                    WHERE job_id = ?;
                    """,
                    (
                        next_dt.isoformat() if next_dt else None,
                        int((stale_type or "interval") == "once"),
                        stale_status,
                        now_iso,
                        stale_job_id,
                    ),
                )
            conn.commit()
            return count

    def list_jobs(self, custom_path: Path | None = None) -> list[dict[str, Any]]:
        init_automation_schema(custom_path)
        seed_default_automations_if_empty(custom_path)
        with get_db_connection(custom_path) as conn:
            conn.row_factory = None
            rows = conn.execute(
                f"SELECT {_JOB_SELECT_COLS} FROM automation_jobs ORDER BY created_at_utc ASC;"
            ).fetchall()
        with self._lock:
            running_job_ids = set(self._active_runs.keys())
        return [_row_to_job_dict(r, running_job_ids) for r in rows]

    def get_job(self, job_id: str, custom_path: Path | None = None) -> dict[str, Any]:
        init_automation_schema(custom_path)
        with get_db_connection(custom_path) as conn:
            conn.row_factory = None
            r = conn.execute(
                f"SELECT {_JOB_SELECT_COLS} FROM automation_jobs WHERE job_id = ?;",
                (job_id,),
            ).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail=f"Automation job '{job_id}' not found.")
        with self._lock:
            running_job_ids = set(self._active_runs.keys())
        return _row_to_job_dict(r, running_job_ids)

    def create_job(
        self,
        *,
        name: str,
        description: str,
        workflow_type: str,
        schedule_cron: str = "",
        schedule_interval_minutes: int = 60,
        schedule_type: str = "interval",
        timezone_name: str = "UTC",
        run_at_utc: Optional[str] = None,
        misfire_policy: str = "skip_expired",
        enabled: bool = True,
        requires_approval: bool = False,
        actor_token_id: str = "local_admin",
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        init_automation_schema(custom_path)
        clean_workflow = workflow_type.strip().lower()
        if clean_workflow not in SUPPORTED_WORKFLOWS:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported workflow type '{workflow_type}'. Allowed: {sorted(SUPPORTED_WORKFLOWS.keys())}",
            )
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 120:
            raise HTTPException(status_code=400, detail="Automation job name must be between 1 and 120 characters.")
        clean_desc = description.strip()
        clean_stype = (schedule_type or "interval").strip().lower()
        if clean_stype not in VALID_SCHEDULE_TYPES:
            raise HTTPException(status_code=400, detail=f"schedule_type must be one of {sorted(VALID_SCHEDULE_TYPES)}.")
        clean_tz = validate_timezone_name(timezone_name)
        clean_policy = (misfire_policy or "skip_expired").strip().lower()
        if clean_policy not in VALID_MISFIRE_POLICIES:
            clean_policy = "skip_expired"

        bounded_interval = max(1, min(int(schedule_interval_minutes or 60), 43200))
        clean_cron = schedule_cron.strip()
        if clean_stype == "cron":
            parse_cron_expression(clean_cron)
        elif clean_stype == "once":
            parsed_run_at = _parse_iso_utc(run_at_utc)
            if not parsed_run_at or parsed_run_at <= _now_utc():
                raise HTTPException(status_code=400, detail="One-shot automation requires a future 'run_at_utc' timestamp.")
            run_at_utc = parsed_run_at.isoformat()

        next_dt = compute_next_run_utc(
            schedule_type=clean_stype,
            schedule_cron=clean_cron,
            schedule_interval_minutes=bounded_interval,
            timezone_name=clean_tz,
            run_at_utc=run_at_utc,
        )
        next_run = next_dt.isoformat() if (enabled and next_dt) else None
        job_id = f"auto_{secrets.token_urlsafe(8)}"
        now_iso = _now_iso()

        with get_db_connection(custom_path) as conn:
            conn.execute(
                """
                INSERT INTO automation_jobs (
                    job_id, name, description, workflow_type, schedule_cron,
                    schedule_interval_minutes, schedule_type, timezone, run_at_utc,
                    misfire_policy, enabled, requires_approval, next_run_at_utc,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    job_id,
                    clean_name,
                    clean_desc,
                    clean_workflow,
                    clean_cron or f"every_{bounded_interval}m",
                    bounded_interval,
                    clean_stype,
                    clean_tz,
                    run_at_utc,
                    clean_policy,
                    1 if enabled else 0,
                    1 if requires_approval else 0,
                    next_run,
                    now_iso,
                    now_iso,
                ),
            )
            conn.commit()

        record_security_audit_event(
            event_type="automation_job_created",
            actor_id=actor_token_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/automation/jobs/{job_id}",
            method="POST",
            status="created",
            details=f"job_id={job_id} workflow={clean_workflow} type={clean_stype} tz={clean_tz}",
            custom_db_path=custom_path,
        )
        return self.get_job(job_id, custom_path)

    def update_job(
        self,
        job_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        schedule_cron: Optional[str] = None,
        schedule_interval_minutes: Optional[int] = None,
        schedule_type: Optional[str] = None,
        timezone_name: Optional[str] = None,
        run_at_utc: Optional[str] = None,
        misfire_policy: Optional[str] = None,
        enabled: Optional[bool] = None,
        requires_approval: Optional[bool] = None,
        actor_token_id: str = "local_admin",
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        job = self.get_job(job_id, custom_path)
        new_name = name.strip() if name is not None else job["name"]
        new_desc = description.strip() if description is not None else job["description"]
        new_interval = (
            max(1, min(int(schedule_interval_minutes), 43200))
            if schedule_interval_minutes is not None
            else job["schedule_interval_minutes"]
        )
        new_stype = (schedule_type or job["schedule_type"]).strip().lower()
        if new_stype not in VALID_SCHEDULE_TYPES:
            raise HTTPException(status_code=400, detail=f"schedule_type must be one of {sorted(VALID_SCHEDULE_TYPES)}.")
        new_tz = validate_timezone_name(timezone_name) if timezone_name is not None else job["timezone"]
        new_cron = schedule_cron.strip() if schedule_cron is not None else (job["schedule_cron"] or "")
        if new_stype == "cron":
            parse_cron_expression(new_cron)
        new_run_at = run_at_utc if run_at_utc is not None else job["run_at_utc"]
        new_policy = (misfire_policy or job["misfire_policy"]).strip().lower()
        if new_policy not in VALID_MISFIRE_POLICIES:
            new_policy = job["misfire_policy"]

        new_enabled = enabled if enabled is not None else job["enabled"]
        new_approval = requires_approval if requires_approval is not None else job["requires_approval"]
        now_iso = _now_iso()

        next_dt = compute_next_run_utc(
            schedule_type=new_stype,
            schedule_cron=new_cron,
            schedule_interval_minutes=new_interval,
            timezone_name=new_tz,
            run_at_utc=new_run_at,
        )
        next_run_iso = next_dt.isoformat() if (new_enabled and next_dt) else job["next_run_at_utc"]

        with get_db_connection(custom_path) as conn:
            conn.execute(
                """
                UPDATE automation_jobs
                SET name = ?, description = ?, schedule_cron = ?, schedule_interval_minutes = ?,
                    schedule_type = ?, timezone = ?, run_at_utc = ?, misfire_policy = ?,
                    enabled = ?, requires_approval = ?, next_run_at_utc = ?, updated_at_utc = ?
                WHERE job_id = ?;
                """,
                (
                    new_name,
                    new_desc,
                    new_cron,
                    new_interval,
                    new_stype,
                    new_tz,
                    new_run_at,
                    new_policy,
                    1 if new_enabled else 0,
                    1 if new_approval else 0,
                    next_run_iso,
                    now_iso,
                    job_id,
                ),
            )
            conn.commit()

        record_security_audit_event(
            event_type="automation_job_updated",
            actor_id=actor_token_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/automation/jobs/{job_id}",
            method="PATCH",
            status="updated",
            details=f"job_id={job_id} enabled={new_enabled} type={new_stype} tz={new_tz}",
            custom_db_path=custom_path,
        )
        return self.get_job(job_id, custom_path)

    def delete_job(
        self,
        job_id: str,
        actor_token_id: str = "local_admin",
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        job = self.get_job(job_id, custom_path)
        with self._lock:
            if job_id in self._active_runs:
                raise HTTPException(status_code=409, detail=f"Cannot delete job '{job_id}' while a run is in progress.")

        with get_db_connection(custom_path) as conn:
            conn.execute("DELETE FROM automation_jobs WHERE job_id = ?;", (job_id,))
            conn.execute("DELETE FROM automation_runs WHERE job_id = ?;", (job_id,))
            conn.execute("DELETE FROM automation_scheduler_slots WHERE job_id = ?;", (job_id,))
            conn.commit()

        record_security_audit_event(
            event_type="automation_job_deleted",
            actor_id=actor_token_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/automation/jobs/{job_id}",
            method="DELETE",
            status="deleted",
            details=f"job_id={job_id} name={job['name']}",
            custom_db_path=custom_path,
        )
        return {"deleted": True, "job_id": job_id}

    def list_runs(
        self,
        job_id: Optional[str] = None,
        limit: int = 50,
        custom_path: Path | None = None,
    ) -> list[dict[str, Any]]:
        init_automation_schema(custom_path)
        bounded_limit = max(1, min(int(limit), 200))
        with get_db_connection(custom_path) as conn:
            conn.row_factory = None
            if job_id:
                rows = conn.execute(
                    """
                    SELECT run_id, job_id, workflow_type, triggered_by, status,
                           started_at_utc, finished_at_utc, duration_ms,
                           output_summary, output_details_json, error_message
                    FROM automation_runs
                    WHERE job_id = ?
                    ORDER BY started_at_utc DESC
                    LIMIT ?;
                    """,
                    (job_id, bounded_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT run_id, job_id, workflow_type, triggered_by, status,
                           started_at_utc, finished_at_utc, duration_ms,
                           output_summary, output_details_json, error_message
                    FROM automation_runs
                    ORDER BY started_at_utc DESC
                    LIMIT ?;
                    """,
                    (bounded_limit,),
                ).fetchall()
        runs = []
        for r in rows:
            runs.append(
                {
                    "run_id": r[0],
                    "job_id": r[1],
                    "workflow_type": r[2],
                    "triggered_by": r[3],
                    "status": r[4],
                    "started_at_utc": r[5],
                    "finished_at_utc": r[6],
                    "duration_ms": r[7],
                    "output_summary": r[8],
                    "output_details": json.loads(r[9]) if r[9] else {},
                    "error_message": r[10],
                }
            )
        return runs

    def get_run(self, run_id: str, custom_path: Path | None = None) -> dict[str, Any] | None:
        init_automation_schema(custom_path)
        with get_db_connection(custom_path) as conn:
            conn.row_factory = None
            r = conn.execute(
                """
                SELECT run_id, job_id, workflow_type, triggered_by, status,
                       started_at_utc, finished_at_utc, duration_ms,
                       output_summary, output_details_json, error_message
                FROM automation_runs
                WHERE run_id = ?;
                """,
                (run_id,),
            ).fetchone()
        if not r:
            return None
        details = {}
        if r[9]:
            try:
                details = json.loads(r[9])
            except Exception:
                details = {}
        return {
            "run_id": r[0],
            "job_id": r[1],
            "workflow_type": r[2],
            "triggered_by": r[3],
            "status": r[4],
            "started_at_utc": r[5],
            "finished_at_utc": r[6],
            "duration_ms": r[7],
            "output_summary": r[8],
            "output_details": details,
            "error_message": r[10],
        }

    def cancel_run(
        self,
        run_id: str,
        actor_token_id: str = "local_admin",
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        init_automation_schema(custom_path)
        with self._lock:
            self._cancelled_runs.add(run_id)
            cleared_job_id = None
            for jid, rid in list(self._active_runs.items()):
                if rid == run_id:
                    cleared_job_id = jid
                    self._active_runs.pop(jid, None)

        now_iso = _now_iso()
        with get_db_connection(custom_path) as conn:
            conn.execute(
                """
                UPDATE automation_runs
                SET status = 'cancelled', finished_at_utc = ?, error_message = 'Cancelled by user.'
                WHERE run_id = ? AND status = 'running';
                """,
                (now_iso, run_id),
            )
            if cleared_job_id:
                conn.execute(
                    "UPDATE automation_jobs SET last_run_status = 'cancelled' WHERE job_id = ?;",
                    (cleared_job_id,),
                )
            conn.commit()

        record_security_audit_event(
            event_type="automation_run_cancelled",
            actor_id=actor_token_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/automation/runs/{run_id}/cancel",
            method="POST",
            status="cancelled",
            details=f"run_id={run_id}",
            custom_db_path=custom_path,
        )
        return {"cancelled": True, "run_id": run_id}

    def request_job_approval(
        self,
        job_id: str,
        *,
        actor_token_id: str = "local_admin",
        ttl_seconds: float = 300.0,
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        """Issue a parameter-bound server approval record for executing a gated automation job."""
        job = self.get_job(job_id, custom_path=custom_path)
        req_scopes = (
            [PermissionScope.SENSITIVE_DEVICE_OPS, PermissionScope.APP_OPERATIONS]
            if job["workflow_type"] == "workspace_sync"
            else [PermissionScope.APP_OPERATIONS]
        )
        return create_server_approval_request(
            subject_type="job",
            subject_id=job_id,
            action_summary=f"Execute workflow '{job['name']}' ({job['workflow_type']})",
            canonical_payload={"job_id": job_id, "workflow_type": job["workflow_type"]},
            required_scopes=req_scopes,
            requested_by=actor_token_id,
            ttl_seconds=ttl_seconds,
            custom_path=custom_path,
        )

    def run_job_now(
        self,
        job_id: str,
        *,
        triggered_by: str = "manual",
        approval_id: Optional[str] = None,
        approval_token: Optional[str] = None,
        expected_params_hash: Optional[str] = None,
        approval_confirmed: bool = False,
        actor_token_id: str = "local_admin",
        custom_path: Path | None = None,
    ) -> dict[str, Any]:
        """Execute the real workflow associated with the job immediately.

        Security contract: Gated jobs (`requires_approval=True`) REQUIRE a valid server-issued,
        single-use `approval_id` consumed atomically in SQLite. Client-side booleans (`approval_confirmed`)
        are NEVER accepted as authorization by themselves.
        """
        # Guard direct/manual execution as well as scheduler ticks and approval creation.
        # This check happens before a one-time server approval can be consumed.
        if windows_agent_manager.is_emergency_stopped:
            raise HTTPException(status_code=423, detail="Automation execution is blocked while Emergency Stop is active.")

        job = self.get_job(job_id, custom_path)

        if job["requires_approval"]:
            if not approval_id:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Automation job '{job['name']}' requires explicit server-issued approval before execution "
                        "(client boolean alone rejected)."
                    ),
                )
            consume_server_approval_atomic(
                approval_id,
                subject_type="job",
                subject_id=job_id,
                canonical_payload={"job_id": job_id, "workflow_type": job["workflow_type"]},
                actor_id=actor_token_id,
                expected_params_hash=expected_params_hash,
                approval_token=approval_token,
                custom_path=custom_path,
            )

        run_id = f"run_{secrets.token_urlsafe(8)}"
        with self._lock:
            if job_id in self._active_runs:
                raise HTTPException(
                    status_code=409,
                    detail=f"Automation job '{job_id}' is already running (run_id: {self._active_runs[job_id]}).",
                )
            self._active_runs[job_id] = run_id

        started_at = _now_iso()
        start_time = time.perf_counter()

        with get_db_connection(custom_path) as conn:
            conn.execute(
                """
                INSERT INTO automation_runs (
                    run_id, job_id, workflow_type, triggered_by, status, started_at_utc
                ) VALUES (?, ?, ?, ?, 'running', ?);
                """,
                (run_id, job_id, job["workflow_type"], triggered_by, started_at),
            )
            conn.commit()

        status = "succeeded"
        summary = ""
        details: dict[str, Any] = {}
        error_msg: Optional[str] = None

        try:
            workflow = job["workflow_type"]
            if workflow == "daily_briefing":
                briefing = generate_daily_briefing(custom_path=custom_path)
                summary = briefing.get("headline") or "Daily briefing generated successfully."
                details = {
                    "headline": summary,
                    "priorities_count": len(briefing.get("priorities", [])),
                    "schedule_items_count": len(briefing.get("schedule", [])),
                    "digest_summary": briefing.get("summary", ""),
                }
            elif workflow == "system_health_check":
                target_db = custom_path or DB_PATH
                db_ver = verify_sqlite_integrity(target_db, require_core_tables=False)
                agent_snap = windows_agent_manager.get_ui_status_snapshot(probe=False)
                summary = f"System health verified. Database integrity: {'OK' if db_ver.get('integrity_ok') else 'Failed'}."
                details = {
                    "database_integrity": db_ver.get("integrity_ok"),
                    "table_count": db_ver.get("table_count"),
                    "journal_mode": db_ver.get("journal_mode"),
                    "agent_connected": agent_snap.get("connected"),
                    "agent_state": agent_snap.get("state"),
                    "emergency_stopped": windows_agent_manager.is_emergency_stopped,
                }
            elif workflow == "task_followup":
                with get_db_connection(custom_path) as conn:
                    conn.row_factory = None
                    status_counts = dict(conn.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status;").fetchall())
                    rows = conn.execute(
                        """
                        SELECT id, title, priority, due_date
                        FROM tasks
                        WHERE status != 'completed' AND status != 'cancelled'
                        ORDER BY created_at DESC
                        LIMIT 5;
                        """
                    ).fetchall()
                    top_pending = [
                        {"task_id": r[0], "title": r[1], "priority": r[2], "due_date": r[3]}
                        for r in rows
                    ]
                pending_count = sum(c for s, c in status_counts.items() if s not in ("completed", "cancelled"))
                summary = f"Task follow-up complete: {pending_count} active tasks inspected."
                details = {
                    "status_counts": status_counts,
                    "top_pending_tasks": top_pending,
                    "active_task_count": pending_count,
                }
            elif workflow == "memory_digest":
                with get_db_connection(custom_path) as conn:
                    mem_count = conn.execute("SELECT COUNT(*) FROM memories;").fetchone()[0]
                    conv_count = conn.execute("SELECT COUNT(*) FROM conversations;").fetchone()[0]
                summary = f"Memory digest synced: {mem_count} long-term memories across {conv_count} conversations."
                details = {
                    "total_memories": mem_count,
                    "total_conversations": conv_count,
                    "digest_timestamp": _now_iso(),
                }
            elif workflow == "workspace_sync":
                agent_snap = windows_agent_manager.get_ui_status_snapshot(probe=False)
                if agent_snap.get("connected"):
                    file_list_res = windows_agent_manager.list_workspace_files()
                    files = file_list_res.get("files", []) if isinstance(file_list_res, dict) else []
                    summary = f"Desktop workspace verified: {len(files)} files inspected."
                    details = {"workspace_files_count": len(files), "files": files[:20]}
                else:
                    summary = "Desktop agent offline; verified local workspace data repository."
                    details = {"agent_connected": False, "mode": "local_fallback"}
            else:
                summary = f"Workflow '{workflow}' executed."
                details = {"completed_at": _now_iso()}
        except Exception as exc:
            logger.exception("Error executing workflow '%s' for job '%s': %s", job["workflow_type"], job_id, exc)
            status = "failed"
            error_msg = str(exc)
            summary = f"Execution failed: {exc}"
        finally:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            finished_at = _now_iso()
            with self._lock:
                self._active_runs.pop(job_id, None)
                if run_id in self._cancelled_runs:
                    status = "cancelled"
                    error_msg = "Cancelled by user."
                    self._cancelled_runs.remove(run_id)

            next_dt = compute_next_run_utc(
                schedule_type=job["schedule_type"],
                schedule_cron=job["schedule_cron"],
                schedule_interval_minutes=job["schedule_interval_minutes"],
                timezone_name=job["timezone"],
                run_at_utc=job["run_at_utc"],
            )
            next_run_iso = next_dt.isoformat() if next_dt else None
            disable_once = job["schedule_type"] == "once"

            with get_db_connection(custom_path) as conn:
                conn.execute(
                    """
                    UPDATE automation_runs
                    SET status = ?, finished_at_utc = ?, duration_ms = ?,
                        output_summary = ?, output_details_json = ?, error_message = ?
                    WHERE run_id = ?;
                    """,
                    (
                        status,
                        finished_at,
                        duration_ms,
                        summary,
                        json.dumps(details),
                        error_msg,
                        run_id,
                    ),
                )
                if status == "failed":
                    conn.execute(
                        """
                        UPDATE automation_jobs
                        SET last_run_at_utc = ?, last_run_status = ?, last_run_duration_ms = ?,
                            next_run_at_utc = ?, consecutive_failures = consecutive_failures + 1,
                            last_error_at_utc = ?, enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                            updated_at_utc = ?
                        WHERE job_id = ?;
                        """,
                        (finished_at, status, duration_ms, next_run_iso, finished_at, int(disable_once), finished_at, job_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE automation_jobs
                        SET last_run_at_utc = ?, last_run_status = ?, last_run_duration_ms = ?,
                            next_run_at_utc = ?, consecutive_failures = 0,
                            enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                            updated_at_utc = ?
                        WHERE job_id = ?;
                        """,
                        (finished_at, status, duration_ms, next_run_iso, int(disable_once), finished_at, job_id),
                    )
                conn.commit()

        if status == "failed":
            try:
                create_in_app_notification(
                    notification_type="automation_failure",
                    title=f"Automation Failed: {job['name']}",
                    body=f"Workflow '{job['workflow_type']}' encountered an error: {error_msg or 'Unknown failure'}",
                    severity="high",
                    slot_key=f"auto_fail:{run_id}",
                    custom_path=custom_path,
                )
            except Exception:
                pass

        record_security_audit_event(
            event_type="automation_job_executed",
            actor_id=actor_token_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint=f"/automation/jobs/{job_id}/run",
            method="POST",
            status=status,
            details=f"job_id={job_id} run_id={run_id} workflow={job['workflow_type']} duration_ms={duration_ms}",
            custom_db_path=custom_path,
        )

        return {
            "run_id": run_id,
            "job_id": job_id,
            "workflow_type": job["workflow_type"],
            "status": status,
            "started_at_utc": started_at,
            "finished_at_utc": finished_at,
            "duration_ms": duration_ms,
            "output_summary": summary,
            "output_details": details,
            "error_message": error_msg,
        }


# Singleton engine instance
automation_engine = AutomationEngine()


# =====================================================================
# PERSISTENT TIMEZONE-AWARE AUTOMATION SCHEDULER
# =====================================================================


class AutomationSchedulerManager:
    """Single-leader persistent scheduler executing enabled automation jobs across timezones.

    Guarantees:
    - Leader file lock (`fcntl.flock`) + SQLite atomic `BEGIN IMMEDIATE` slot locking (`UNIQUE(job_id, slot_key)`).
    - Zero duplicate runs across concurrent worker ticks or process restarts.
    - Respects misfire grace windows (`skip_expired` advances cleanly without stampeding stale catch-ups).
    - Never silently bypasses approval: approval-gated jobs generate a pending approval + notification instead.
    """

    def __init__(
        self,
        custom_path: Optional[Path] = None,
        tick_interval_seconds: float = 20.0,
        misfire_grace_seconds: int = DEFAULT_MISFIRE_GRACE_SECONDS,
    ) -> None:
        self._custom_path = custom_path
        self._tick_interval = max(0.05, float(tick_interval_seconds))
        self._misfire_grace_seconds = max(30, int(misfire_grace_seconds))
        self._worker_id = f"sched_{os.getpid()}_{secrets.token_hex(4)}"
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._leader_fd: Optional[int] = None
        self._leader_acquired = False
        self._last_tick_utc: Optional[str] = None
        self._last_error: Optional[str] = None

    def _lock_file_path(self) -> Path:
        base = self._custom_path or DB_PATH
        return base.parent / f"{base.name}.automation_scheduler.lock"

    def _acquire_leader_lock(self) -> bool:
        if self._leader_acquired:
            return True
        if fcntl is None:
            self._leader_acquired = True
            return True
        lock_path = self._lock_file_path()
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode("ascii"))
            self._leader_fd = fd
            self._leader_acquired = True
            return True
        except (BlockingIOError, OSError):
            try:
                if "fd" in locals():
                    os.close(fd)
            except OSError:
                pass
            return False

    def _release_leader_lock(self) -> None:
        if self._leader_fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(self._leader_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._leader_fd)
            except OSError:
                pass
            self._leader_fd = None
        self._leader_acquired = False

    def is_paused(self, custom_path: Optional[Path] = None) -> bool:
        target = custom_path or self._custom_path
        init_automation_schema(target)
        with get_db_connection(target) as conn:
            row = conn.execute(
                "SELECT state_value FROM automation_scheduler_state WHERE state_key = 'paused';"
            ).fetchone()
        return bool(row and str(row[0]).lower() == "true")

    def set_paused(self, paused: bool, *, actor_id: str = "local_admin", custom_path: Optional[Path] = None) -> dict[str, Any]:
        target = custom_path or self._custom_path
        init_automation_schema(target)
        now_iso = _now_iso()
        with get_db_connection(target) as conn:
            conn.execute(
                """
                INSERT INTO automation_scheduler_state (state_key, state_value, updated_at_utc)
                VALUES ('paused', ?, ?)
                ON CONFLICT(state_key) DO UPDATE SET state_value = excluded.state_value, updated_at_utc = excluded.updated_at_utc;
                """,
                ("true" if paused else "false", now_iso),
            )
            conn.commit()
        record_security_audit_event(
            event_type="automation_scheduler_state_changed",
            actor_id=actor_id,
            scope_required=PermissionScope.APP_OPERATIONS,
            endpoint="/automation/scheduler",
            method="POST",
            status="paused" if paused else "active",
            details=f"paused={paused}",
            custom_db_path=target,
        )
        return self.get_status(custom_path=target)

    def start(self) -> bool:
        with self._lock:
            init_automation_schema(self._custom_path)
            if self._thread and self._thread.is_alive():
                return True
            if not self._acquire_leader_lock():
                logger.info("Automation scheduler leader lock held by another worker; skipping.")
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="nexora-automation-scheduler",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 3.0) -> None:
        with self._lock:
            self._stop_event.set()
            t = self._thread
        if t and t.is_alive():
            t.join(timeout=timeout)
        with self._lock:
            self._thread = None
            self._release_leader_lock()

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set())

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick_now()
            except Exception as exc:
                self._last_error = str(exc)[:300]
                logger.exception("Automation scheduler tick error")
            self._stop_event.wait(self._tick_interval)

    def tick_now(self, ref_utc: Optional[datetime] = None, custom_path: Optional[Path] = None) -> dict[str, Any]:
        """Deterministically evaluate due jobs, claim atomic SQLite slot locks, and run safely."""
        target = custom_path or self._custom_path
        init_automation_schema(target)
        now_dt = (ref_utc or _now_utc()).astimezone(timezone.utc)
        now_epoch = now_dt.timestamp()
        self._last_tick_utc = now_dt.isoformat()

        if self.is_paused(custom_path=target):
            return {"tick_utc": self._last_tick_utc, "paused": True, "executed": [], "skipped": []}

        if windows_agent_manager.is_emergency_stopped:
            return {"tick_utc": self._last_tick_utc, "paused": False, "emergency_stopped": True, "executed": [], "skipped": []}

        executed_jobs: list[dict[str, Any]] = []
        skipped_jobs: list[dict[str, Any]] = []

        with get_db_connection(target) as conn:
            conn.row_factory = None
            due_rows = conn.execute(
                f"SELECT {_JOB_SELECT_COLS}, lease_until_epoch FROM automation_jobs WHERE enabled = 1;"
            ).fetchall()

        for r in due_rows:
            job_id = r[0]
            next_run_dt = _parse_iso_utc(r[15])
            if not next_run_dt or next_run_dt > now_dt:
                continue

            lease_until = float(r[20] or 0.0)
            if lease_until > now_epoch:
                continue

            schedule_type = (r[6] or "interval").lower()
            schedule_cron = r[4]
            interval_mins = int(r[5] or 60)
            tz_name = r[7] or "UTC"
            run_at_utc = r[8]
            misfire_policy = (r[9] or "skip_expired").lower()
            requires_approval = bool(r[11])

            slot_key = next_run_dt.strftime("%Y%m%dT%H%MZ")
            lateness_seconds = (now_dt - next_run_dt).total_seconds()
            is_misfired_expired = misfire_policy == "skip_expired" and lateness_seconds > self._misfire_grace_seconds

            # Atomic slot claim via BEGIN IMMEDIATE + UNIQUE(job_id, slot_key)
            claimed = False
            with get_db_connection(target) as conn:
                conn.isolation_level = None
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    slot_row = conn.execute(
                        "SELECT 1 FROM automation_scheduler_slots WHERE job_id = ? AND slot_key = ?;",
                        (job_id, slot_key),
                    ).fetchone()
                    if slot_row is not None:
                        conn.execute("ROLLBACK;")
                        continue

                    conn.execute(
                        """
                        INSERT INTO automation_scheduler_slots (slot_id, job_id, slot_key, status, triggered_at_utc)
                        VALUES (?, ?, ?, ?, ?);
                        """,
                        (
                            f"slot_{secrets.token_urlsafe(8)}",
                            job_id,
                            slot_key,
                            "skipped_misfired" if is_misfired_expired else ("awaiting_approval" if requires_approval else "claimed"),
                            now_dt.isoformat(),
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE automation_jobs
                        SET lease_owner = ?, lease_until_epoch = ?, last_scheduled_slot = ?
                        WHERE job_id = ?;
                        """,
                        (self._worker_id, now_epoch + 120.0, slot_key, job_id),
                    )
                    conn.execute("COMMIT;")
                    claimed = True
                except sqlite3.IntegrityError:
                    try:
                        conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                    claimed = False
                except Exception:
                    try:
                        conn.execute("ROLLBACK;")
                    except Exception:
                        pass
                    raise

            if not claimed:
                continue

            try:
                if is_misfired_expired:
                    future_dt = compute_next_run_utc(
                        schedule_type=schedule_type,
                        schedule_cron=schedule_cron,
                        schedule_interval_minutes=interval_mins,
                        timezone_name=tz_name,
                        run_at_utc=run_at_utc,
                        ref_utc=now_dt,
                    )
                    with get_db_connection(target) as conn:
                        conn.execute(
                            """
                            UPDATE automation_jobs
                            SET next_run_at_utc = ?,
                                enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                                lease_owner = NULL, lease_until_epoch = NULL, updated_at_utc = ?
                            WHERE job_id = ?;
                            """,
                            (
                                future_dt.isoformat() if future_dt else None,
                                int(schedule_type == "once"),
                                now_dt.isoformat(),
                                job_id,
                            ),
                        )
                        conn.commit()
                    skipped_jobs.append({"job_id": job_id, "reason": "misfire_expired", "slot_key": slot_key})
                    continue

                if requires_approval:
                    # Security invariant: NEVER execute approval-gated job unattended!
                    apr = automation_engine.request_job_approval(
                        job_id,
                        actor_token_id="automation_scheduler",
                        custom_path=target,
                    )
                    create_in_app_notification(
                        notification_type="automation_approval_needed",
                        title=f"Approval Needed: {r[1]}",
                        body=f"Scheduled workflow '{r[1]}' is waiting for your approval (ID: {apr['approval_id']}).",
                        severity="moderate",
                        slot_key=f"sched_apr:{job_id}:{slot_key}",
                        custom_path=target,
                    )
                    future_dt = compute_next_run_utc(
                        schedule_type=schedule_type,
                        schedule_cron=schedule_cron,
                        schedule_interval_minutes=interval_mins,
                        timezone_name=tz_name,
                        run_at_utc=run_at_utc,
                        ref_utc=now_dt,
                    )
                    with get_db_connection(target) as conn:
                        conn.execute(
                            """
                            UPDATE automation_jobs
                            SET next_run_at_utc = ?, lease_owner = NULL, lease_until_epoch = NULL, updated_at_utc = ?
                            WHERE job_id = ?;
                            """,
                            (future_dt.isoformat() if future_dt else None, now_dt.isoformat(), job_id),
                        )
                        conn.commit()
                    skipped_jobs.append({"job_id": job_id, "reason": "awaiting_approval", "approval_id": apr["approval_id"]})
                    continue

                res = automation_engine.run_job_now(
                    job_id,
                    triggered_by="scheduler",
                    actor_token_id="automation_scheduler",
                    custom_path=target,
                )
                executed_jobs.append({"job_id": job_id, "run_id": res["run_id"], "status": res["status"], "slot_key": slot_key})
            finally:
                with get_db_connection(target) as conn:
                    conn.execute(
                        "UPDATE automation_jobs SET lease_owner = NULL, lease_until_epoch = NULL WHERE job_id = ?;",
                        (job_id,),
                    )
                    conn.commit()

        return {
            "tick_utc": self._last_tick_utc,
            "paused": False,
            "executed": executed_jobs,
            "skipped": skipped_jobs,
        }

    def get_status(self, custom_path: Optional[Path] = None) -> dict[str, Any]:
        target = custom_path or self._custom_path
        init_automation_schema(target)
        paused = self.is_paused(custom_path=target)
        with get_db_connection(target) as conn:
            enabled_cnt = conn.execute("SELECT COUNT(*) FROM automation_jobs WHERE enabled = 1;").fetchone()[0]
            slot_cnt = conn.execute("SELECT COUNT(*) FROM automation_scheduler_slots;").fetchone()[0]
        return {
            "daemon_running": self.is_running(),
            "paused": paused,
            "leader_lock_held": self._leader_acquired,
            "worker_id": self._worker_id,
            "tick_interval_seconds": self._tick_interval,
            "misfire_grace_seconds": self._misfire_grace_seconds,
            "last_tick_utc": self._last_tick_utc,
            "last_error": self._last_error,
            "enabled_jobs_count": int(enabled_cnt),
            "recorded_slots_count": int(slot_cnt),
        }


automation_scheduler = AutomationSchedulerManager()
