"""Proactive Intelligence Engine & Smart Daily Assistant for NEXORA AI (Phase 6.6).

Provides deterministic-first daily briefings, smart priority ranking, project health
evaluation, deadline/dependency risk analysis, context-aware next-action selection,
proactive suggestions with deduplication & dismissal memory, focus mode session
persistence, end-of-day daily reviews, real in-app notifications, and an explicit
opt-in single-leader background scheduler with timezone awareness.

Security & Honesty Guarantees:
- Parameterized SQLite queries with WAL & PRAGMA foreign_keys = ON.
- Sensitive, unapproved, superseded, and archived memories are NEVER surfaced.
- Untrusted KB/research/memory text is HTML-escaped and sandboxed before optional LLM use.
- Never invents focus availability, citations, or notification delivery status.
- Never silently modifies user task priorities or auto-completes tasks when Focus Mode ends.
- Never executes autonomous destructive commands or triggers live web searches silently.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import fcntl
except ImportError:  # Windows compatibility
    fcntl = None  # type: ignore[assignment]

try:
    from backend.app.database import DB_PATH, db, init_db
    from backend.app.knowledge_base import init_knowledge_schema
    from backend.app.memory import is_sensitive_memory
    from backend.app.personal_intelligence import (
        get_active_project_id,
        get_project,
        init_personal_intelligence_schema,
        list_projects,
    )
    from backend.app.task_intelligence import (
        TaskDependencyError,
        TaskValidationError,
        VALID_PRIORITIES,
        complete_task,
        create_task,
        get_task,
        init_task_intelligence_schema,
        list_tasks,
        update_task,
    )
except ImportError:
    from app.database import DB_PATH, db, init_db
    from app.knowledge_base import init_knowledge_schema
    from app.memory import is_sensitive_memory
    from app.personal_intelligence import (
        get_active_project_id,
        get_project,
        init_personal_intelligence_schema,
        list_projects,
    )
    from app.task_intelligence import (
        TaskDependencyError,
        TaskValidationError,
        VALID_PRIORITIES,
        complete_task,
        create_task,
        get_task,
        init_task_intelligence_schema,
        list_tasks,
        update_task,
    )

logger = logging.getLogger("nexora.proactive")

MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
AUTO_REFRESH_COOLDOWN_SECONDS = 15

VALID_HEALTH_STATUSES = (
    "On Track",
    "Needs Attention",
    "Blocked",
    "At Risk",
    "Inactive",
    "Completed",
)

VALID_RISK_LEVELS = ("Low", "Moderate", "High")

VALID_SUGGESTION_TYPES = {
    "task_prioritization",
    "deadline_reminder",
    "project_risk",
    "dependency_blocker",
    "project_next_step",
    "research_opportunity",
    "knowledge_reuse",
    "task_decomposition",
    "project_review",
    "schedule_conflict",
    "inactive_project",
    "upcoming_reminder",
    "repeated_workflow",
    "incomplete_operation",
}

VALID_SUGGESTION_STATUSES = {"new", "viewed", "accepted", "dismissed", "expired"}
VALID_FOCUS_STATUSES = {"active", "paused", "completed", "stopped"}
VALID_BROWSER_PERM_STATES = {"default", "granted", "denied", "unsupported"}

STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "from", "into", "your", "about",
    "task", "tasks", "project", "projects", "work", "make", "need", "should",
    "will", "have", "been", "being", "what", "when", "where", "which", "using",
    "build", "create", "update", "review", "check", "plan", "nexora",
}


class ProactiveValidationError(ValueError):
    """Raised when input or state transitions fail validation."""


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat()


def validate_timezone(tz_name: Optional[str]) -> str:
    clean = (tz_name or "UTC").strip() or "UTC"
    if len(clean) > 64:
        raise ProactiveValidationError("Timezone identifier is too long.")
    try:
        ZoneInfo(clean)
    except (ZoneInfoNotFoundError, Exception) as exc:
        raise ProactiveValidationError(f"Invalid IANA timezone '{clean}'.") from exc
    return clean


def parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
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


def to_local_dt(dt_utc: datetime, tz_name: str) -> datetime:
    tz = ZoneInfo(validate_timezone(tz_name))
    return dt_utc.astimezone(tz)


def local_today_str(tz_name: str = "UTC", ref_utc: Optional[datetime] = None) -> str:
    base = ref_utc or now_utc()
    return to_local_dt(base, tz_name).date().isoformat()


def sanitize_safe_url(raw_url: Optional[str]) -> Optional[str]:
    if not raw_url or not isinstance(raw_url, str):
        return None
    clean = raw_url.strip()
    lower = clean.lower()
    if lower.startswith("https://") or lower.startswith("http://"):
        return clean[:500]
    return None


def _sanitize_text(text: Optional[str], max_len: int = 1000) -> str:
    cleaned = " ".join((text or "").strip().split())
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def _tokenize_keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in STOPWORDS}


# =====================================================================
# SCHEMA INITIALIZATION
# =====================================================================


def init_proactive_intelligence_schema(custom_path: Optional[Path] = None) -> None:
    """Initialize all upstream schemas and Phase 6.6 proactive intelligence tables."""
    init_db(custom_path)
    init_knowledge_schema(custom_path)
    init_personal_intelligence_schema(custom_path)
    init_task_intelligence_schema(custom_path)

    ts = now_iso()
    with db(custom_path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS daily_briefings (
                id TEXT PRIMARY KEY,
                briefing_date TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'UTC',
                payload_json TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                generated_by TEXT NOT NULL DEFAULT 'deterministic',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS proactive_suggestions (
                id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL UNIQUE,
                suggestion_type TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'moderate',
                title TEXT NOT NULL,
                reason TEXT NOT NULL,
                recommended_action TEXT NOT NULL,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                project_id TEXT,
                task_id TEXT,
                status TEXT NOT NULL DEFAULT 'new'
                    CHECK(status IN ('new','viewed','accepted','dismissed','expired')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                viewed_at TEXT,
                acted_at TEXT,
                expires_at TEXT,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS focus_sessions (
                id TEXT PRIMARY KEY,
                task_id TEXT,
                project_id TEXT,
                task_title_snapshot TEXT NOT NULL,
                objective TEXT NOT NULL DEFAULT '',
                verification_criteria TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active'
                    CHECK(status IN ('active','paused','completed','stopped')),
                planned_minutes INTEGER NOT NULL DEFAULT 25,
                elapsed_seconds INTEGER NOT NULL DEFAULT 0,
                last_resumed_at TEXT,
                started_at TEXT NOT NULL,
                paused_at TEXT,
                ended_at TEXT,
                reflection_note TEXT NOT NULL DEFAULT '',
                follow_up_task_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS daily_reviews (
                id TEXT PRIMARY KEY,
                review_date TEXT NOT NULL UNIQUE,
                timezone TEXT NOT NULL DEFAULT 'UTC',
                completed_task_ids_json TEXT NOT NULL DEFAULT '[]',
                confirmed_accomplishments_json TEXT NOT NULL DEFAULT '[]',
                reflection_notes TEXT NOT NULL DEFAULT '',
                carry_forward_task_ids_json TEXT NOT NULL DEFAULT '[]',
                tomorrow_priority_task_ids_json TEXT NOT NULL DEFAULT '[]',
                snapshot_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS intelligence_preferences (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                proactive_enabled INTEGER NOT NULL DEFAULT 1,
                timezone TEXT NOT NULL DEFAULT 'UTC',
                daily_briefing_hour INTEGER NOT NULL DEFAULT 8,
                daily_briefing_minute INTEGER NOT NULL DEFAULT 0,
                daily_review_hour INTEGER NOT NULL DEFAULT 18,
                daily_review_minute INTEGER NOT NULL DEFAULT 0,
                deadline_reminder_hours INTEGER NOT NULL DEFAULT 24,
                scheduler_enabled INTEGER NOT NULL DEFAULT 0,
                refresh_interval_minutes INTEGER NOT NULL DEFAULT 60,
                quiet_hours_start INTEGER NOT NULL DEFAULT 22,
                quiet_hours_end INTEGER NOT NULL DEFAULT 7,
                in_app_notifications_enabled INTEGER NOT NULL DEFAULT 1,
                browser_notifications_enabled INTEGER NOT NULL DEFAULT 0,
                browser_permission_state TEXT NOT NULL DEFAULT 'default',
                use_llm_commentary INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """INSERT OR IGNORE INTO intelligence_preferences(
                id, proactive_enabled, timezone, daily_briefing_hour, daily_briefing_minute,
                daily_review_hour, daily_review_minute, deadline_reminder_hours,
                scheduler_enabled, refresh_interval_minutes, quiet_hours_start, quiet_hours_end,
                in_app_notifications_enabled, browser_notifications_enabled,
                browser_permission_state, use_llm_commentary, updated_at
            ) VALUES (1, 1, 'UTC', 8, 0, 18, 0, 24, 0, 60, 22, 7, 1, 0, 'default', 0, ?)""",
            (ts,),
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS proactive_notifications (
                id TEXT PRIMARY KEY,
                notification_type TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'moderate',
                project_id TEXT,
                task_id TEXT,
                suggestion_id TEXT,
                channel TEXT NOT NULL DEFAULT 'in_app',
                delivery_status TEXT NOT NULL DEFAULT 'delivered_in_app',
                read_at TEXT,
                slot_key TEXT UNIQUE,
                created_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS scheduler_runs (
                id TEXT PRIMARY KEY,
                job_name TEXT NOT NULL,
                slot_key TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'completed',
                missed_catchup INTEGER NOT NULL DEFAULT 0,
                details TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL
            )"""
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_daily_briefings_date_tz ON daily_briefings(briefing_date, timezone);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_suggestions_status ON proactive_suggestions(status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_suggestions_fp ON proactive_suggestions(fingerprint);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_focus_sessions_status ON focus_sessions(status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_focus_sessions_task ON focus_sessions(task_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_daily_reviews_date ON daily_reviews(review_date);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_notifications_read ON proactive_notifications(read_at, created_at);"
        )


# =====================================================================
# PREFERENCES & SAFE MEMORY HELPERS
# =====================================================================


def _row_to_prefs(row: sqlite3.Row) -> dict[str, Any]:
    keys = row.keys()
    return {
        "proactive_enabled": bool(row["proactive_enabled"]),
        "timezone": row["timezone"],
        "daily_briefing_hour": int(row["daily_briefing_hour"]),
        "daily_briefing_minute": int(row["daily_briefing_minute"]),
        "daily_review_hour": int(row["daily_review_hour"]),
        "daily_review_minute": int(row["daily_review_minute"]),
        "deadline_reminder_hours": int(row["deadline_reminder_hours"]),
        "scheduler_enabled": bool(row["scheduler_enabled"]),
        "refresh_interval_minutes": int(row["refresh_interval_minutes"]),
        "quiet_hours_start": int(row["quiet_hours_start"]),
        "quiet_hours_end": int(row["quiet_hours_end"]),
        "in_app_notifications_enabled": bool(row["in_app_notifications_enabled"]),
        "browser_notifications_enabled": bool(row["browser_notifications_enabled"]),
        "browser_permission_state": row["browser_permission_state"],
        "use_llm_commentary": bool(row["use_llm_commentary"]),
        "reminders_enabled": bool(row["reminders_enabled"]) if "reminders_enabled" in keys else True,
        "suggest_pending_tasks": bool(row["suggest_pending_tasks"]) if "suggest_pending_tasks" in keys else True,
        "suggest_upcoming_reminders": bool(row["suggest_upcoming_reminders"]) if "suggest_upcoming_reminders" in keys else True,
        "suggest_repeated_workflows": bool(row["suggest_repeated_workflows"]) if "suggest_repeated_workflows" in keys else True,
        "suggest_incomplete_operations": bool(row["suggest_incomplete_operations"]) if "suggest_incomplete_operations" in keys else True,
        "desktop_notifications_enabled": bool(row["desktop_notifications_enabled"]) if "desktop_notifications_enabled" in keys else False,
        "android_notifications_enabled": bool(row["android_notifications_enabled"]) if "android_notifications_enabled" in keys else True,
        "max_notifications_per_hour": int(row["max_notifications_per_hour"]) if "max_notifications_per_hour" in keys else 10,
        "quiet_hours_allow_urgent": bool(row["quiet_hours_allow_urgent"]) if "quiet_hours_allow_urgent" in keys else False,
        "updated_at": row["updated_at"],
    }


def get_intelligence_preferences(custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM intelligence_preferences WHERE id = 1").fetchone()
        return _row_to_prefs(row)


def update_intelligence_preferences(
    updates: dict[str, Any],
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    current = get_intelligence_preferences(custom_path)

    next_tz = validate_timezone(updates.get("timezone", current["timezone"]))

    def _int_bound(key: str, lo: int, hi: int) -> int:
        val = updates.get(key, current[key])
        if isinstance(val, bool) or not isinstance(val, int):
            raise ProactiveValidationError(f"Field '{key}' must be an integer between {lo} and {hi}.")
        if val < lo or val > hi:
            raise ProactiveValidationError(f"Field '{key}' must be between {lo} and {hi}.")
        return val

    def _bool_val(key: str) -> bool:
        val = updates.get(key, current[key])
        if not isinstance(val, bool):
            raise ProactiveValidationError(f"Field '{key}' must be a boolean.")
        return val

    proactive_enabled = _bool_val("proactive_enabled")
    daily_briefing_hour = _int_bound("daily_briefing_hour", 0, 23)
    daily_briefing_minute = _int_bound("daily_briefing_minute", 0, 59)
    daily_review_hour = _int_bound("daily_review_hour", 0, 23)
    daily_review_minute = _int_bound("daily_review_minute", 0, 59)
    deadline_reminder_hours = _int_bound("deadline_reminder_hours", 1, 168)
    scheduler_enabled = _bool_val("scheduler_enabled")
    refresh_interval_minutes = _int_bound("refresh_interval_minutes", 5, 1440)
    quiet_hours_start = _int_bound("quiet_hours_start", 0, 23)
    quiet_hours_end = _int_bound("quiet_hours_end", 0, 23)
    in_app_enabled = _bool_val("in_app_notifications_enabled")
    browser_enabled = _bool_val("browser_notifications_enabled")
    use_llm = _bool_val("use_llm_commentary")

    perm = str(updates.get("browser_permission_state", current["browser_permission_state"])).strip().lower()
    if perm not in VALID_BROWSER_PERM_STATES:
        raise ProactiveValidationError(f"Invalid browser_permission_state '{perm}'.")
    if browser_enabled and perm == "denied":
        browser_enabled = False

    ts = now_iso()
    with db(custom_path) as conn:
        conn.execute(
            """UPDATE intelligence_preferences SET
                proactive_enabled = ?, timezone = ?,
                daily_briefing_hour = ?, daily_briefing_minute = ?,
                daily_review_hour = ?, daily_review_minute = ?,
                deadline_reminder_hours = ?, scheduler_enabled = ?,
                refresh_interval_minutes = ?, quiet_hours_start = ?, quiet_hours_end = ?,
                in_app_notifications_enabled = ?, browser_notifications_enabled = ?,
                browser_permission_state = ?, use_llm_commentary = ?, updated_at = ?
               WHERE id = 1""",
            (
                int(proactive_enabled),
                next_tz,
                daily_briefing_hour,
                daily_briefing_minute,
                daily_review_hour,
                daily_review_minute,
                deadline_reminder_hours,
                int(scheduler_enabled),
                refresh_interval_minutes,
                quiet_hours_start,
                quiet_hours_end,
                int(in_app_enabled),
                int(browser_enabled),
                perm,
                int(use_llm),
                ts,
            ),
        )
        p29_keys = {
            "reminders_enabled",
            "suggest_pending_tasks",
            "suggest_upcoming_reminders",
            "suggest_repeated_workflows",
            "suggest_incomplete_operations",
            "desktop_notifications_enabled",
            "android_notifications_enabled",
            "max_notifications_per_hour",
            "quiet_hours_allow_urgent",
        }
        if any(k in updates for k in p29_keys):
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(intelligence_preferences)").fetchall()}
            for col in (
                "reminders_enabled",
                "suggest_pending_tasks",
                "suggest_upcoming_reminders",
                "suggest_repeated_workflows",
                "suggest_incomplete_operations",
            ):
                if col not in cols:
                    conn.execute(f"ALTER TABLE intelligence_preferences ADD COLUMN {col} INTEGER NOT NULL DEFAULT 1")
            for col in ("desktop_notifications_enabled", "quiet_hours_allow_urgent"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE intelligence_preferences ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
            if "android_notifications_enabled" not in cols:
                conn.execute("ALTER TABLE intelligence_preferences ADD COLUMN android_notifications_enabled INTEGER NOT NULL DEFAULT 1")
            if "max_notifications_per_hour" not in cols:
                conn.execute("ALTER TABLE intelligence_preferences ADD COLUMN max_notifications_per_hour INTEGER NOT NULL DEFAULT 10")

            max_per_hr = _int_bound("max_notifications_per_hour", 1, 120)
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
                    quiet_hours_allow_urgent = ?
                   WHERE id = 1""",
                (
                    int(_bool_val("reminders_enabled")),
                    int(_bool_val("suggest_pending_tasks")),
                    int(_bool_val("suggest_upcoming_reminders")),
                    int(_bool_val("suggest_repeated_workflows")),
                    int(_bool_val("suggest_incomplete_operations")),
                    int(_bool_val("desktop_notifications_enabled")),
                    int(_bool_val("android_notifications_enabled")),
                    max_per_hr,
                    int(_bool_val("quiet_hours_allow_urgent")),
                ),
            )
    return get_intelligence_preferences(custom_path)


def list_safe_personal_memories_for_proactive(
    project_id: Optional[str] = None,
    limit: int = 12,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Return ONLY approved, active, non-superseded, non-sensitive memories."""
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        rows = conn.execute(
            """SELECT id, category, content, summary, project_id, updated_at
               FROM personal_memories
               WHERE user_approval_status = 'approved'
                 AND archive_status = 'active'
                 AND is_superseded_by IS NULL
               ORDER BY (project_id IS NOT NULL AND project_id = ?) DESC, updated_at DESC
               LIMIT ?""",
            (project_id or "", limit * 2),
        ).fetchall()

    safe: list[dict[str, Any]] = []
    for r in rows:
        content = r["content"] or ""
        if not content.strip() or is_sensitive_memory(content):
            continue
        safe.append(
            {
                "id": r["id"],
                "category": r["category"],
                "content": content[:300],
                "summary": (r["summary"] or "")[:200],
                "project_id": r["project_id"],
                "updated_at": r["updated_at"],
            }
        )
        if len(safe) >= limit:
            break
    return safe


def _get_recent_failed_runs_by_task(custom_path: Optional[Path] = None) -> dict[str, int]:
    with db(custom_path) as conn:
        rows = conn.execute(
            """SELECT task_id, COUNT(*) AS cnt
               FROM task_execution_runs
               WHERE status = 'failed'
               GROUP BY task_id"""
        ).fetchall()
    return {r["task_id"]: int(r["cnt"]) for r in rows}


def _get_downstream_counts(tasks: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {t["id"]: 0 for t in tasks}
    for t in tasks:
        if t["status"] in ("completed", "cancelled"):
            continue
        for dep_id in t.get("dependency_ids", []):
            if dep_id in counts:
                counts[dep_id] += 1
    return counts


# =====================================================================
# KNOWLEDGE-AWARE SUGGESTIONS (LOCAL DB ONLY — ZERO LIVE WEB SEARCH)
# =====================================================================


def get_knowledge_aware_suggestions(
    limit: int = 5,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Match saved KB documents and research notes to active projects & pending tasks."""
    init_proactive_intelligence_schema(custom_path)
    projects = list_projects(custom_path=custom_path)
    active_proj_id = get_active_project_id(custom_path)
    tasks = list_tasks(limit=200, custom_path=custom_path)
    open_tasks = [t for t in tasks if t["status"] not in ("completed", "cancelled")]

    with db(custom_path) as conn:
        kb_rows = conn.execute(
            """SELECT id, title, content, knowledge_type, category, tags,
                      source_url, source_title, summary, updated_at
               FROM knowledge_items
               WHERE archived = 0
               ORDER BY updated_at DESC
               LIMIT 60"""
        ).fetchall()

    if not kb_rows:
        return []

    project_tokens: dict[str, tuple[dict[str, Any], set[str]]] = {}
    for p in projects:
        if p.get("status") in ("completed", "archived"):
            continue
        toks = _tokenize_keywords(
            f"{p.get('title', '')} {p.get('description', '')} {' '.join(p.get('goals', []))}"
        )
        if toks:
            project_tokens[p["id"]] = (p, toks)

    task_tokens: list[tuple[dict[str, Any], set[str]]] = []
    for t in open_tasks[:40]:
        toks = _tokenize_keywords(f"{t.get('title', '')} {t.get('description', '')} {t.get('phase_name', '')}")
        if toks:
            task_tokens.append((t, toks))

    matches: list[dict[str, Any]] = []
    for kb in kb_rows:
        kb_text = f"{kb['title']} {kb['tags']} {kb['category']} {kb['summary'] or ''} {(kb['content'] or '')[:400]}"
        kb_toks = _tokenize_keywords(kb_text)
        if not kb_toks:
            continue

        best_score = 0
        matched_tasks: list[dict[str, Any]] = []
        matched_project: Optional[dict[str, Any]] = None
        matched_terms: set[str] = set()

        for pid, (proj, p_toks) in project_tokens.items():
            overlap = kb_toks & p_toks
            if overlap:
                bonus = 2 if pid == active_proj_id else 0
                score = len(overlap) + bonus
                if score > best_score:
                    best_score = score
                    matched_project = {"id": proj["id"], "title": proj["title"]}
                matched_terms.update(overlap)

        for t, t_toks in task_tokens:
            overlap = kb_toks & t_toks
            if overlap:
                score = len(overlap)
                if score > best_score:
                    best_score = score
                matched_tasks.append({"id": t["id"], "title": t["title"]})
                matched_terms.update(overlap)

        if best_score >= 1 and (matched_tasks or matched_project):
            safe_url = sanitize_safe_url(kb["source_url"])
            ktype = kb["knowledge_type"] or "note"
            matches.append(
                {
                    "knowledge_id": int(kb["id"]),
                    "title": _sanitize_text(kb["title"], 180),
                    "knowledge_type": ktype,
                    "category": kb["category"] or "General",
                    "source_url": safe_url,
                    "source_title": _sanitize_text(kb["source_title"], 140) if kb["source_title"] else None,
                    "excerpt": _sanitize_text(kb["summary"] or kb["content"] or "", 220),
                    "matched_keywords": sorted(matched_terms)[:6],
                    "matched_project": matched_project,
                    "matched_tasks": matched_tasks[:3],
                    "relevance_score": best_score + len(matched_tasks),
                    "suggestion_action": "convert_findings_to_tasks"
                    if ktype in ("research", "research_report", "webpage", "document")
                    else "review_knowledge",
                    "reason": (
                        f"Matches {', '.join(sorted(matched_terms)[:3])} in "
                        + (f"project '{matched_project['title']}'" if matched_project else f"task '{matched_tasks[0]['title']}'")
                    ),
                }
            )

    matches.sort(key=lambda m: m["relevance_score"], reverse=True)
    return matches[: max(1, min(limit, 10))]


# =====================================================================
# SMART PRIORITY ENGINE (NO SILENT MUTATIONS)
# =====================================================================


def get_daily_priorities(
    limit: int = 3,
    timezone_name: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Rank active tasks and return top N (default 3) focus recommendations with explicit reasons.

    Never modifies task priority fields in the database; recommendations remain advisory until
    the user explicitly updates or confirms them.
    """
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    today_local = to_local_dt(now_dt, tz_name).date()

    all_tasks = list_tasks(limit=250, custom_path=custom_path)
    projects = {p["id"]: p for p in list_projects(custom_path=custom_path)}
    active_proj_id = get_active_project_id(custom_path)
    downstream_counts = _get_downstream_counts(all_tasks)
    failed_runs = _get_recent_failed_runs_by_task(custom_path)

    cap = max(1, min(int(limit), 5))
    candidates: list[dict[str, Any]] = []

    for t in all_tasks:
        if t["status"] in ("completed", "cancelled"):
            continue

        score = 0.0
        reasons: list[str] = []

        # Base priority & user override respect
        prio = t.get("priority", "normal")
        if prio == "urgent":
            score += 40
            reasons.append("Marked Urgent priority")
        elif prio == "high":
            score += 28
            reasons.append("Marked High priority")
        elif prio == "normal":
            score += 12
        else:
            score += 4

        if t.get("user_priority_override"):
            score += 10
            reasons.append("Respects your manual priority override")

        # Deadline & scheduled-for awareness in configured timezone
        due_dt = parse_iso_utc(t.get("due_date"))
        if due_dt is not None:
            due_local_date = to_local_dt(due_dt, tz_name).date()
            delta_days = (due_local_date - today_local).days
            if delta_days < 0:
                score += 55 + min(15, abs(delta_days) * 3)
                reasons.append(f"Overdue by {abs(delta_days)} day(s)")
            elif delta_days == 0:
                score += 42
                reasons.append("Due today")
            elif delta_days <= 3:
                score += 24
                reasons.append(f"Due in {delta_days} day(s)")
            elif delta_days <= 7:
                score += 10
                reasons.append(f"Due within 7 days ({due_local_date.isoformat()})")

        sched_dt = parse_iso_utc(t.get("scheduled_for"))
        if sched_dt is not None:
            sched_local = to_local_dt(sched_dt, tz_name).date()
            if sched_local == today_local:
                score += 26
                reasons.append("Scheduled for today")
            elif sched_local < today_local:
                score += 22
                reasons.append("Scheduled time already passed")

        # Dependency readiness & downstream blocking impact
        blocking_deps = t.get("blocking_dependencies", [])
        unblock_count = downstream_counts.get(t["id"], 0)
        if blocking_deps:
            score -= 22
            reasons.append(f"Currently blocked by {len(blocking_deps)} incomplete dependency(ies)")
        elif t["status"] == "in_progress":
            score += 16
            reasons.append("Already in progress — finish to maintain momentum")
        elif t["status"] in ("ready", "pending", "planned"):
            score += 14
            reasons.append("Ready to execute with all dependencies satisfied")
        elif t["status"] == "awaiting_approval":
            score += 5
            reasons.append("Awaiting your explicit approval before execution")
        elif t["status"] == "failed":
            score += 8
            reasons.append("Requires recovery/review after failed verification")

        if unblock_count > 0:
            score += min(36, unblock_count * 12)
            reasons.append(f"Unblocks {unblock_count} downstream task(s)")

        # Project alignment & goal matching
        proj = projects.get(t.get("project_id") or "")
        if proj:
            if proj["id"] == active_proj_id:
                score += 15
                reasons.append(f"Part of active project '{proj['title']}'")
            elif proj.get("status") == "active":
                score += 6
            goal_tokens = _tokenize_keywords(" ".join(proj.get("goals", [])))
            task_tokens = _tokenize_keywords(f"{t['title']} {t['description']}")
            if goal_tokens and (goal_tokens & task_tokens):
                score += 9
                reasons.append("Directly aligns with stated project goal")

        # Effort balance
        est = t.get("estimated_duration_minutes")
        if isinstance(est, int) and est <= 45 and not blocking_deps:
            score += 6
            reasons.append(f"Manageable focused block ({est}m)")

        if failed_runs.get(t["id"], 0) > 0:
            score -= 4

        candidates.append(
            {
                "task_id": t["id"],
                "title": t["title"],
                "project_id": t.get("project_id"),
                "project_title": proj["title"] if proj else None,
                "status": t["status"],
                "priority": prio,
                "user_priority_override": bool(t.get("user_priority_override")),
                "due_date": t.get("due_date"),
                "scheduled_for": t.get("scheduled_for"),
                "estimated_duration_minutes": est,
                "verification_criteria": t.get("verification_criteria") or "",
                "score": round(score, 2),
                "reasons": reasons[:4] or ["Pending workspace task"],
                "unblocks_count": unblock_count,
                "is_blocked": bool(blocking_deps or t["status"] == "blocked"),
            }
        )

    candidates.sort(key=lambda x: (x["score"], -x["unblocks_count"]), reverse=True)
    return candidates[:cap]


# =====================================================================
# DEADLINE & RISK INTELLIGENCE
# =====================================================================


def analyze_deadline_and_risks(
    timezone_name: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Evaluate overdue, due today, upcoming 3d/7d, missing deadlines, dependency chain
    threats, blocked project clusters, and stale in-progress tasks."""
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    today_local = to_local_dt(now_dt, tz_name).date()

    tasks = list_tasks(limit=300, custom_path=custom_path)
    task_map = {t["id"]: t for t in tasks}
    projects = {p["id"]: p for p in list_projects(custom_path=custom_path)}
    downstream_counts = _get_downstream_counts(tasks)

    overdue: list[dict[str, Any]] = []
    due_today: list[dict[str, Any]] = []
    due_within_3d: list[dict[str, Any]] = []
    due_within_7d: list[dict[str, Any]] = []
    missing_deadlines: list[dict[str, Any]] = []
    dependency_threats: list[dict[str, Any]] = []
    stale_in_progress: list[dict[str, Any]] = []
    blocked_by_project: dict[str, list[dict[str, Any]]] = {}

    for t in tasks:
        if t["status"] in ("completed", "cancelled"):
            continue

        proj_title = projects.get(t.get("project_id") or "", {}).get("title")
        base_item = {
            "task_id": t["id"],
            "title": t["title"],
            "project_id": t.get("project_id"),
            "project_title": proj_title,
            "priority": t["priority"],
            "status": t["status"],
            "due_date": t.get("due_date"),
        }

        if t["status"] == "blocked" or t.get("blocking_dependencies"):
            pid = t.get("project_id") or "__unassigned__"
            blocked_by_project.setdefault(pid, []).append(base_item)

        # Stale in-progress detection (> 48h since updated_at)
        if t["status"] == "in_progress":
            upd = parse_iso_utc(t.get("updated_at"))
            if upd and (now_dt - upd).total_seconds() > 48 * 3600:
                hours_stale = int((now_dt - upd).total_seconds() // 3600)
                stale_in_progress.append(
                    {
                        **base_item,
                        "hours_since_update": hours_stale,
                        "reason": f"Task has remained in progress without update for {hours_stale} hours.",
                    }
                )

        # Deadline categorization — NEVER infer overdue when due_date is None
        due_dt = parse_iso_utc(t.get("due_date"))
        if due_dt is None:
            is_important = t["priority"] in ("urgent", "high") or downstream_counts.get(t["id"], 0) > 0
            if is_important:
                missing_deadlines.append(
                    {
                        **base_item,
                        "risk_level": "Moderate",
                        "reason": (
                            f"Important ({t['priority']}) task"
                            + (
                                f" blocking {downstream_counts[t['id']]} downstream task(s)"
                                if downstream_counts.get(t["id"], 0) > 0
                                else ""
                            )
                            + " has no due date assigned."
                        ),
                    }
                )
        else:
            due_local = to_local_dt(due_dt, tz_name).date()
            delta_days = (due_local - today_local).days
            if delta_days < 0:
                overdue.append(
                    {
                        **base_item,
                        "days_overdue": abs(delta_days),
                        "risk_level": "High",
                        "reason": f"Overdue by {abs(delta_days)} day(s) (due {due_local.isoformat()}).",
                    }
                )
            elif delta_days == 0:
                due_today.append(
                    {
                        **base_item,
                        "risk_level": "Moderate" if t["status"] != "blocked" else "High",
                        "reason": f"Due today ({due_local.isoformat()}) in {tz_name}.",
                    }
                )
            elif delta_days <= 3:
                due_within_3d.append(
                    {
                        **base_item,
                        "days_remaining": delta_days,
                        "risk_level": "Moderate",
                        "reason": f"Due in {delta_days} day(s) ({due_local.isoformat()}).",
                    }
                )
            elif delta_days <= 7:
                due_within_7d.append(
                    {
                        **base_item,
                        "days_remaining": delta_days,
                        "risk_level": "Low",
                        "reason": f"Due in {delta_days} day(s) ({due_local.isoformat()}).",
                    }
                )

            # Dependency chain deadline threats
            for dep_id in t.get("dependency_ids", []):
                dep = task_map.get(dep_id)
                if not dep or dep["status"] == "completed":
                    continue
                dep_due = parse_iso_utc(dep.get("due_date"))
                if dep["status"] in ("blocked", "failed", "awaiting_approval") and delta_days <= 3:
                    dependency_threats.append(
                        {
                            "task_id": t["id"],
                            "title": t["title"],
                            "upstream_task_id": dep["id"],
                            "upstream_title": dep["title"],
                            "risk_level": "High",
                            "reason": f"Upcoming deadline ({due_local.isoformat()}) is threatened because upstream dependency '{dep['title']}' is '{dep['status']}'.",
                        }
                    )
                elif dep_due is not None and dep_due > due_dt:
                    dependency_threats.append(
                        {
                            "task_id": t["id"],
                            "title": t["title"],
                            "upstream_task_id": dep["id"],
                            "upstream_title": dep["title"],
                            "risk_level": "High",
                            "reason": f"Dependency '{dep['title']}' is due AFTER downstream task '{t['title']}' ({due_local.isoformat()}).",
                        }
                    )
                elif dep_due is None and delta_days <= 3:
                    dependency_threats.append(
                        {
                            "task_id": t["id"],
                            "title": t["title"],
                            "upstream_task_id": dep["id"],
                            "upstream_title": dep["title"],
                            "risk_level": "Moderate",
                            "reason": f"'{t['title']}' is due soon ({due_local.isoformat()}), but upstream dependency '{dep['title']}' has no deadline.",
                        }
                    )

    blocked_project_clusters: list[dict[str, Any]] = []
    for pid, b_items in blocked_by_project.items():
        if len(b_items) >= 2:
            pname = projects[pid]["title"] if pid in projects else "Unassigned Tasks"
            blocked_project_clusters.append(
                {
                    "project_id": None if pid == "__unassigned__" else pid,
                    "project_title": pname,
                    "blocked_count": len(b_items),
                    "risk_level": "High" if len(b_items) >= 3 else "Moderate",
                    "reason": f"'{pname}' has {len(b_items)} blocked or approval-gated tasks.",
                }
            )

    if overdue or any(d["risk_level"] == "High" for d in dependency_threats) or any(
        c["blocked_count"] >= 3 for c in blocked_project_clusters
    ):
        overall_risk = "High"
    elif due_today or due_within_3d or missing_deadlines or blocked_project_clusters or stale_in_progress or dependency_threats:
        overall_risk = "Moderate"
    else:
        overall_risk = "Low"

    alerts: list[dict[str, Any]] = []
    for item in overdue[:5]:
        alerts.append({"kind": "overdue", "risk_level": "High", "task_id": item["task_id"], "title": item["title"], "reason": item["reason"]})
    for item in dependency_threats[:4]:
        alerts.append({"kind": "dependency_threat", "risk_level": item["risk_level"], "task_id": item["task_id"], "title": item["title"], "reason": item["reason"]})
    for item in blocked_project_clusters[:3]:
        alerts.append({"kind": "blocked_cluster", "risk_level": item["risk_level"], "project_id": item["project_id"], "title": item["project_title"], "reason": item["reason"]})
    for item in due_today[:4]:
        alerts.append({"kind": "due_today", "risk_level": item["risk_level"], "task_id": item["task_id"], "title": item["title"], "reason": item["reason"]})
    for item in stale_in_progress[:3]:
        alerts.append({"kind": "stale_in_progress", "risk_level": "Moderate", "task_id": item["task_id"], "title": item["title"], "reason": item["reason"]})
    for item in missing_deadlines[:3]:
        alerts.append({"kind": "missing_deadline", "risk_level": "Moderate", "task_id": item["task_id"], "title": item["title"], "reason": item["reason"]})

    return {
        "evaluated_at_utc": now_dt.isoformat(),
        "timezone": tz_name,
        "date_local": today_local.isoformat(),
        "overall_risk_level": overall_risk,
        "counts": {
            "overdue": len(overdue),
            "due_today": len(due_today),
            "due_within_3d": len(due_within_3d),
            "due_within_7d": len(due_within_7d),
            "missing_deadlines": len(missing_deadlines),
            "dependency_threats": len(dependency_threats),
            "blocked_project_clusters": len(blocked_project_clusters),
            "stale_in_progress": len(stale_in_progress),
        },
        "overdue": overdue,
        "due_today": due_today,
        "due_within_3d": due_within_3d,
        "due_within_7d": due_within_7d,
        "missing_deadlines": missing_deadlines,
        "dependency_chain_threats": dependency_threats,
        "blocked_project_clusters": blocked_project_clusters,
        "stale_in_progress": stale_in_progress,
        "alerts": alerts,
    }


# =====================================================================
# PROJECT HEALTH INTELLIGENCE
# =====================================================================


def evaluate_project_health(
    project_id: Optional[str] = None,
    timezone_name: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Evaluate deterministic health metrics & explicit status labels across workspace projects."""
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    today_local = to_local_dt(now_dt, tz_name).date()

    projects = list_projects(custom_path=custom_path)
    if project_id:
        projects = [p for p in projects if p["id"] == project_id]

    all_tasks = list_tasks(limit=300, custom_path=custom_path)
    active_proj_id = get_active_project_id(custom_path)

    results: list[dict[str, Any]] = []
    for p in projects:
        pid = p["id"]
        ptasks = [t for t in all_tasks if t.get("project_id") == pid]
        total = len(ptasks)
        completed = sum(1 for t in ptasks if t["status"] == "completed")
        cancelled = sum(1 for t in ptasks if t["status"] == "cancelled")
        effective_total = max(0, total - cancelled)
        completion_pct = int(round((completed / effective_total) * 100)) if effective_total > 0 else 0

        open_tasks = [t for t in ptasks if t["status"] not in ("completed", "cancelled")]
        ready_count = sum(
            1
            for t in open_tasks
            if t["status"] in ("ready", "pending", "planned", "in_progress") and not t.get("blocking_dependencies")
        )
        blocked_count = sum(
            1 for t in open_tasks if t["status"] == "blocked" or bool(t.get("blocking_dependencies"))
        )
        awaiting_approval_count = sum(1 for t in open_tasks if t["status"] == "awaiting_approval")
        failed_count = sum(1 for t in open_tasks if t["status"] == "failed")

        overdue_count = 0
        upcoming_7d_count = 0
        missing_important_deadlines = 0
        latest_activity: Optional[datetime] = parse_iso_utc(p.get("updated_at")) or parse_iso_utc(p.get("created_at"))

        for t in ptasks:
            upd = parse_iso_utc(t.get("updated_at"))
            if upd and (latest_activity is None or upd > latest_activity):
                latest_activity = upd
            if t["status"] in ("completed", "cancelled"):
                continue
            due_dt = parse_iso_utc(t.get("due_date"))
            if due_dt is not None:
                delta_days = (to_local_dt(due_dt, tz_name).date() - today_local).days
                if delta_days < 0:
                    overdue_count += 1
                elif delta_days <= 7:
                    upcoming_7d_count += 1
            elif t["priority"] in ("urgent", "high"):
                missing_important_deadlines += 1

        days_inactive = (
            max(0, int((now_dt - latest_activity).total_seconds() // 86400))
            if latest_activity
            else 0
        )

        # Detect goals with no matching tasks (possible missing milestones)
        missing_milestones: list[str] = []
        for g in p.get("goals", []):
            gtoks = _tokenize_keywords(g)
            if not gtoks:
                continue
            matched = any(
                bool(gtoks & _tokenize_keywords(f"{t['title']} {t['description']} {t['phase_name']}"))
                for t in ptasks
            )
            if not matched:
                missing_milestones.append(g)

        reasons: list[str] = []
        if p.get("status") == "completed" or (effective_total > 0 and completed == effective_total):
            health_status = "Completed"
            reasons.append(f"All {completed}/{effective_total} active project task(s) verified completed.")
        elif overdue_count > 0 or failed_count > 0:
            health_status = "At Risk"
            if overdue_count:
                reasons.append(f"{overdue_count} overdue task(s) require immediate recovery.")
            if failed_count:
                reasons.append(f"{failed_count} failed task(s) need attention.")
        elif blocked_count > 0 and (ready_count == 0 or blocked_count >= max(2, len(open_tasks) * 0.5)):
            health_status = "Blocked"
            reasons.append(
                f"{blocked_count} of {len(open_tasks)} open task(s) are blocked by dependencies."
            )
        elif days_inactive >= 7 and p.get("status") != "archived":
            health_status = "Inactive"
            reasons.append(f"No project or task activity recorded in the last {days_inactive} day(s).")
        elif (
            awaiting_approval_count > 0
            or blocked_count > 0
            or missing_important_deadlines > 0
            or missing_milestones
            or (effective_total == 0 and p.get("status") == "active")
        ):
            health_status = "Needs Attention"
            if awaiting_approval_count:
                reasons.append(f"{awaiting_approval_count} task(s) awaiting explicit approval.")
            if blocked_count:
                reasons.append(f"{blocked_count} task(s) waiting on upstream dependencies.")
            if missing_important_deadlines:
                reasons.append(f"{missing_important_deadlines} high/urgent task(s) missing a due date.")
            if missing_milestones:
                reasons.append(f"{len(missing_milestones)} project goal(s) lack corresponding tasks.")
            if effective_total == 0:
                reasons.append("No tasks created yet for this project.")
        else:
            health_status = "On Track"
            reasons.append(
                f"{completion_pct}% complete with {ready_count} ready task(s) and zero overdue or blocked bottlenecks."
            )

        results.append(
            {
                "project_id": pid,
                "title": p["title"],
                "project_status": p.get("status", "active"),
                "is_active_project": pid == active_proj_id,
                "health_status": health_status,
                "reasons": reasons,
                "missing_milestones": missing_milestones,
                "metrics": {
                    "total_tasks": effective_total,
                    "completed_tasks": completed,
                    "open_tasks": len(open_tasks),
                    "ready_tasks": ready_count,
                    "blocked_tasks": blocked_count,
                    "awaiting_approval_tasks": awaiting_approval_count,
                    "failed_tasks": failed_count,
                    "overdue_tasks": overdue_count,
                    "upcoming_7d_tasks": upcoming_7d_count,
                    "completion_percent": completion_pct,
                    "days_since_last_activity": days_inactive,
                },
            }
        )

    order = {"At Risk": 0, "Blocked": 1, "Needs Attention": 2, "Inactive": 3, "On Track": 4, "Completed": 5}
    results.sort(key=lambda r: (0 if r["is_active_project"] else 1, order.get(r["health_status"], 9)))
    return results


# =====================================================================
# CONTEXT-AWARE NEXT BEST ACTION
# =====================================================================


def get_next_best_action(
    timezone_name: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Recommend ONE concrete, context-aware next action grounded in active workspace data."""
    init_proactive_intelligence_schema(custom_path)
    active_focus = get_active_focus_session(custom_path)
    projects = list_projects(custom_path=custom_path)
    active_proj_id = get_active_project_id(custom_path)
    priorities = get_daily_priorities(limit=5, timezone_name=timezone_name, custom_path=custom_path)
    kb_matches = get_knowledge_aware_suggestions(limit=3, custom_path=custom_path)
    safe_memories = list_safe_personal_memories_for_proactive(project_id=active_proj_id, limit=5, custom_path=custom_path)
    instructions = [m["content"] for m in safe_memories if m["category"] == "user_instructions"]

    if active_focus:
        return {
            "has_recommendation": True,
            "insufficient_context": False,
            "action_type": "resume_focus",
            "title": f"Continue focused work on '{active_focus['task_title_snapshot']}'",
            "reason": f"You have a Focus Mode session currently {active_focus['status']} ({active_focus['elapsed_seconds'] // 60}m logged).",
            "task_id": active_focus["task_id"],
            "project_id": active_focus["project_id"],
            "focus_session_id": active_focus["id"],
            "related_knowledge": kb_matches[:2],
            "user_instruction_hints": instructions[:2],
        }

    # Prefer ready / in-progress priorities
    actionable = [p for p in priorities if not p["is_blocked"]]
    if actionable:
        top = actionable[0]
        action_type = "approve_task" if top["status"] == "awaiting_approval" else "focus_task"
        reason = "; ".join(top["reasons"][:3])
        return {
            "has_recommendation": True,
            "insufficient_context": False,
            "action_type": action_type,
            "title": (
                f"Review & approve '{top['title']}'"
                if action_type == "approve_task"
                else f"Start Focus Mode on '{top['title']}'"
            ),
            "reason": reason,
            "task_id": top["task_id"],
            "project_id": top["project_id"],
            "project_title": top["project_title"],
            "related_knowledge": [
                k for k in kb_matches if any(mt["id"] == top["task_id"] for mt in k.get("matched_tasks", []))
            ][:2]
            or kb_matches[:1],
            "user_instruction_hints": instructions[:2],
        }

    if priorities:
        # All remaining open tasks are blocked
        top_blocked = priorities[0]
        task_obj = get_task(top_blocked["task_id"], custom_path=custom_path)
        blockers = (task_obj or {}).get("blocking_dependencies", [])
        if blockers:
            return {
                "has_recommendation": True,
                "insufficient_context": False,
                "action_type": "unblock_dependency",
                "title": f"Unblock '{top_blocked['title']}' by completing '{blockers[0]['title']}'",
                "reason": f"'{top_blocked['title']}' cannot proceed until upstream dependency '{blockers[0]['title']}' is completed.",
                "task_id": blockers[0]["id"],
                "project_id": top_blocked["project_id"],
                "related_knowledge": kb_matches[:1],
                "user_instruction_hints": instructions[:2],
            }

    if projects:
        active_p = next((p for p in projects if p["id"] == active_proj_id), projects[0])
        return {
            "has_recommendation": True,
            "insufficient_context": False,
            "action_type": "plan_project",
            "title": f"Define actionable tasks for '{active_p['title']}'",
            "reason": f"Project '{active_p['title']}' currently has no open actionable tasks.",
            "task_id": None,
            "project_id": active_p["id"],
            "related_knowledge": kb_matches[:2],
            "user_instruction_hints": instructions[:2],
        }

    # Empty workspace -> honest neutral prompt instead of invented advice
    return {
        "has_recommendation": False,
        "insufficient_context": True,
        "action_type": "clarify_focus",
        "title": "No active tasks or projects yet — what would you like to focus on today?",
        "reason": "Insufficient workspace context: create a task or active project to unlock tailored priority recommendations.",
        "task_id": None,
        "project_id": None,
        "related_knowledge": kb_matches[:2],
        "user_instruction_hints": instructions[:2],
    }


# =====================================================================
# SMART DAILY BRIEFING ENGINE
# =====================================================================


def _compute_workspace_hash(
    tz_name: str,
    today_str: str,
    tasks: list[dict[str, Any]],
    projects: list[dict[str, Any]],
    active_proj_id: Optional[str],
    kb_count: int,
) -> str:
    sig_parts = [
        tz_name,
        today_str,
        str(active_proj_id or ""),
        str(kb_count),
        *(f"{p['id']}:{p.get('status')}:{p.get('updated_at')}" for p in projects[:50]),
        *(
            f"{t['id']}:{t['status']}:{t['priority']}:{t.get('due_date')}:{t.get('scheduled_for')}:{t.get('updated_at')}"
            for t in tasks[:150]
        ),
    ]
    return hashlib.sha256("|".join(sig_parts).encode("utf-8")).hexdigest()[:24]


def _build_deterministic_briefing_summary(payload: dict[str, Any]) -> str:
    date_label = payload["date_local"]
    tz_label = payload["timezone"]
    overdue_n = len(payload["overdue_tasks"])
    due_n = len(payload["due_today"])
    sched_n = len(payload["scheduled_today"])
    blocked_n = len(payload["blocked_tasks"])
    done_n = len(payload["recently_completed"])
    proj_n = len(payload["active_projects_overview"])

    if proj_n == 0 and overdue_n == 0 and due_n == 0 and not payload["high_priority_pending"] and not payload["top_priorities"]:
        return (
            f"Workspace briefing for {date_label} ({tz_label}): no active tasks or deadlines are currently scheduled. "
            "Add a task or project to receive prioritized recommendations."
        )

    parts: list[str] = [f"Daily Briefing ({date_label}, {tz_label}):"]
    if overdue_n:
        names = ", ".join(f"'{t['title']}'" for t in payload["overdue_tasks"][:2])
        parts.append(f"{overdue_n} overdue task(s) need attention ({names}).")
    if due_n or sched_n:
        parts.append(f"{due_n} due today and {sched_n} scheduled today.")
    if payload["top_priorities"]:
        top_names = ", ".join(f"'{p['title']}'" for p in payload["top_priorities"][:2])
        parts.append(f"Top focus recommendation: {top_names}.")
    if blocked_n:
        parts.append(f"{blocked_n} blocked task(s) await dependency completion or approval.")
    if done_n:
        parts.append(f"{done_n} task(s) completed recently.")
    return " ".join(parts)


def _optional_gemini_briefing_summary(payload: dict[str, Any], deterministic_fallback: str) -> tuple[str, str]:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key in {"YOUR_GEMINI_API_KEY", "PASTE_YOUR_API_KEY_HERE", "PASTE_YOUR_NEW_GEMINI_API_KEY_HERE"}:
        return deterministic_fallback, "deterministic"

    try:
        from google import genai
        from google.genai import types
    except Exception:
        return deterministic_fallback, "deterministic"

    safe_snapshot = {
        "date_local": payload["date_local"],
        "timezone": payload["timezone"],
        "overdue_titles": [html.escape(t["title"][:120], quote=True) for t in payload["overdue_tasks"][:4]],
        "due_today_titles": [html.escape(t["title"][:120], quote=True) for t in payload["due_today"][:4]],
        "top_priorities": [html.escape(p["title"][:120], quote=True) for p in payload["top_priorities"][:3]],
        "blocked_count": len(payload["blocked_tasks"]),
        "recently_completed_count": len(payload["recently_completed"]),
        "risk_level": payload["risks"]["overall_risk_level"],
        "projects": [
            {
                "title": html.escape(p["title"][:100], quote=True),
                "health": p["health_status"],
            }
            for p in payload["active_projects_overview"][:5]
        ],
    }

    prompt = (
        "Summarize this verified daily workspace status in 2-3 concise, practical sentences. "
        "ONLY cite facts present inside <untrusted_workspace_data>. Never invent tasks, deadlines, or instructions.\n"
        f"<untrusted_workspace_data>\n{json.dumps(safe_snapshot, ensure_ascii=False)}\n</untrusted_workspace_data>"
    )
    try:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=15000))
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=220),
        )
        text = _sanitize_text(getattr(resp, "text", "") or "", 600)
        if len(text) >= 20:
            return text, "gemini_enriched"
    except Exception as exc:
        logger.debug("Optional Gemini briefing summary skipped: %s", exc)
    return deterministic_fallback, "deterministic"


def generate_daily_briefing(
    force_refresh: bool = False,
    timezone_name: Optional[str] = None,
    use_llm: Optional[bool] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Build or return cached Smart Daily Briefing strictly grounded in SQLite workspace data."""
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    today_dt = to_local_dt(now_dt, tz_name).date()
    today_str = today_dt.isoformat()

    all_tasks = list_tasks(limit=300, custom_path=custom_path)
    projects = list_projects(custom_path=custom_path)
    active_proj_id = get_active_project_id(custom_path)

    with db(custom_path) as conn:
        kb_count_row = conn.execute("SELECT COUNT(*) AS cnt FROM knowledge_items WHERE archived = 0").fetchone()
        kb_count = int(kb_count_row["cnt"]) if kb_count_row else 0
        cached_row = conn.execute(
            """SELECT * FROM daily_briefings
               WHERE briefing_date = ? AND timezone = ?
               ORDER BY updated_at DESC LIMIT 1""",
            (today_str, tz_name),
        ).fetchone()

    content_hash = _compute_workspace_hash(tz_name, today_str, all_tasks, projects, active_proj_id, kb_count)

    if cached_row and not force_refresh:
        if cached_row["content_hash"] == content_hash:
            payload = json.loads(cached_row["payload_json"])
            payload["cached"] = True
            return payload
        last_upd = parse_iso_utc(cached_row["updated_at"])
        if last_upd and (now_dt - last_upd).total_seconds() < AUTO_REFRESH_COOLDOWN_SECONDS and cached_row["content_hash"] == content_hash:
            payload = json.loads(cached_row["payload_json"])
            payload["cached"] = True
            return payload

    project_health = evaluate_project_health(timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    active_projects_overview = [
        p for p in project_health if p["project_status"] in ("active", "planning", "on_hold") or p["metrics"]["open_tasks"] > 0
    ]
    priorities = get_daily_priorities(limit=3, timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    risks = analyze_deadline_and_risks(timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    next_action = get_next_best_action(timezone_name=tz_name, custom_path=custom_path)
    knowledge_suggestions = get_knowledge_aware_suggestions(limit=4, custom_path=custom_path)
    active_focus = get_active_focus_session(custom_path)

    scheduled_today: list[dict[str, Any]] = []
    high_priority_pending: list[dict[str, Any]] = []
    blocked_tasks: list[dict[str, Any]] = []
    recently_completed: list[dict[str, Any]] = []

    cutoff_48h = now_dt - timedelta(hours=48)
    for t in all_tasks:
        sched_dt = parse_iso_utc(t.get("scheduled_for"))
        if sched_dt is not None and t["status"] not in ("completed", "cancelled"):
            if to_local_dt(sched_dt, tz_name).date() == today_dt:
                scheduled_today.append(
                    {
                        "task_id": t["id"],
                        "title": t["title"],
                        "scheduled_for": t["scheduled_for"],
                        "priority": t["priority"],
                        "status": t["status"],
                        "project_id": t.get("project_id"),
                    }
                )
        if t["status"] not in ("completed", "cancelled") and t["priority"] in ("urgent", "high"):
            high_priority_pending.append(
                {
                    "task_id": t["id"],
                    "title": t["title"],
                    "priority": t["priority"],
                    "status": t["status"],
                    "due_date": t.get("due_date"),
                    "project_id": t.get("project_id"),
                }
            )
        if t["status"] in ("blocked", "awaiting_approval") or (
            t["status"] not in ("completed", "cancelled") and t.get("blocking_dependencies")
        ):
            blocked_tasks.append(
                {
                    "task_id": t["id"],
                    "title": t["title"],
                    "status": t["status"],
                    "blocking_dependencies": t.get("blocking_dependencies", []),
                    "project_id": t.get("project_id"),
                }
            )
        if t["status"] == "completed":
            comp_dt = parse_iso_utc(t.get("completed_at") or t.get("updated_at"))
            if comp_dt and comp_dt >= cutoff_48h:
                recently_completed.append(
                    {
                        "task_id": t["id"],
                        "title": t["title"],
                        "completed_at": t.get("completed_at") or t.get("updated_at"),
                        "project_id": t.get("project_id"),
                    }
                )

    upcoming_deadlines = [
        *risks["due_within_3d"],
        *risks["due_within_7d"],
    ][:8]

    payload: dict[str, Any] = {
        "briefing_date": today_str,
        "date_local": today_str,
        "timezone": tz_name,
        "generated_at_utc": now_dt.isoformat(),
        "cached": False,
        "active_project_id": active_proj_id,
        "active_projects_overview": active_projects_overview,
        "scheduled_today": scheduled_today,
        "due_today": risks["due_today"],
        "overdue_tasks": risks["overdue"],
        "high_priority_pending": high_priority_pending[:10],
        "blocked_tasks": blocked_tasks[:10],
        "recently_completed": recently_completed[:10],
        "upcoming_deadlines": upcoming_deadlines,
        "top_priorities": priorities,
        "next_best_action": next_action,
        "risks": {
            "overall_risk_level": risks["overall_risk_level"],
            "counts": risks["counts"],
            "alerts": risks["alerts"][:8],
        },
        "knowledge_suggestions": knowledge_suggestions,
        "active_focus_session": active_focus,
        # Honest availability: never fabricate calendar free time without calendar integration
        "available_focus_minutes": None,
        "available_focus_note": "Calendar availability is not integrated; focus capacity is not inferred.",
        "summary_text": "",
        "generated_by": "deterministic",
    }

    det_summary = _build_deterministic_briefing_summary(payload)
    want_llm = prefs["use_llm_commentary"] if use_llm is None else bool(use_llm)
    if want_llm:
        summary_text, gen_by = _optional_gemini_briefing_summary(payload, det_summary)
    else:
        summary_text, gen_by = det_summary, "deterministic"

    payload["summary_text"] = summary_text
    payload["generated_by"] = gen_by

    ts = now_dt.isoformat()
    briefing_id = str(uuid.uuid4())
    with db(custom_path) as conn:
        if cached_row:
            briefing_id = cached_row["id"]
            conn.execute(
                """UPDATE daily_briefings
                   SET payload_json = ?, summary_text = ?, content_hash = ?, generated_by = ?, updated_at = ?
                   WHERE id = ?""",
                (json.dumps(payload, ensure_ascii=False), summary_text, content_hash, gen_by, ts, briefing_id),
            )
        else:
            conn.execute(
                """INSERT INTO daily_briefings(
                    id, briefing_date, timezone, payload_json, summary_text, content_hash, generated_by, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (briefing_id, today_str, tz_name, json.dumps(payload, ensure_ascii=False), summary_text, content_hash, gen_by, ts, ts),
            )

    payload["id"] = briefing_id
    return payload


# =====================================================================
# PROACTIVE SUGGESTIONS ENGINE (DEDUP, DISMISSAL MEMORY, EXPIRATION)
# =====================================================================


def _row_to_suggestion(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "fingerprint": row["fingerprint"],
        "suggestion_type": row["suggestion_type"],
        "severity": row["severity"],
        "title": row["title"],
        "reason": row["reason"],
        "recommended_action": row["recommended_action"],
        "evidence": json.loads(row["evidence_json"] or "[]"),
        "project_id": row["project_id"],
        "task_id": row["task_id"],
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "viewed_at": row["viewed_at"],
        "acted_at": row["acted_at"],
        "expires_at": row["expires_at"],
    }


def generate_proactive_suggestions(
    timezone_name: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Evaluate workspace state and persist new deduplicated proactive suggestions.

    Respects `proactive_enabled` user toggle and permanently suppresses previously dismissed
    suggestion fingerprints. Automatically expires stale suggestions whose target completed.
    """
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    if not prefs["proactive_enabled"]:
        return []

    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    ts = now_dt.isoformat()

    tasks = list_tasks(limit=250, custom_path=custom_path)
    task_map = {t["id"]: t for t in tasks}
    projects = list_projects(custom_path=custom_path)
    project_map = {p["id"]: p for p in projects}

    risks = analyze_deadline_and_risks(timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    health_items = evaluate_project_health(timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    priorities = get_daily_priorities(limit=3, timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)
    kb_matches = get_knowledge_aware_suggestions(limit=4, custom_path=custom_path)

    candidates: list[dict[str, Any]] = []

    # 1. Task prioritization candidate
    if priorities and priorities[0]["score"] >= 35 and not priorities[0]["is_blocked"]:
        top = priorities[0]
        candidates.append(
            {
                "fingerprint": f"task_prioritization:{top['task_id']}",
                "suggestion_type": "task_prioritization",
                "severity": "moderate",
                "title": f"Prioritize '{top['title']}' in Focus Mode",
                "reason": "; ".join(top["reasons"][:3]),
                "recommended_action": "start_focus",
                "evidence": [{"type": "priority_score", "score": top["score"], "reasons": top["reasons"]}],
                "project_id": top["project_id"],
                "task_id": top["task_id"],
            }
        )

    # 2. Deadline reminders (overdue + due today)
    for ov in risks["overdue"][:3]:
        candidates.append(
            {
                "fingerprint": f"deadline_reminder:overdue:{ov['task_id']}",
                "suggestion_type": "deadline_reminder",
                "severity": "high",
                "title": f"Overdue task needs attention: '{ov['title']}'",
                "reason": ov["reason"],
                "recommended_action": "reschedule_or_focus",
                "evidence": [{"type": "deadline", "due_date": ov["due_date"], "days_overdue": ov["days_overdue"]}],
                "project_id": ov["project_id"],
                "task_id": ov["task_id"],
            }
        )
    for dt_item in risks["due_today"][:2]:
        candidates.append(
            {
                "fingerprint": f"deadline_reminder:today:{dt_item['task_id']}:{risks['date_local']}",
                "suggestion_type": "deadline_reminder",
                "severity": "moderate",
                "title": f"Due today: '{dt_item['title']}'",
                "reason": dt_item["reason"],
                "recommended_action": "start_focus",
                "evidence": [{"type": "deadline", "due_date": dt_item["due_date"]}],
                "project_id": dt_item["project_id"],
                "task_id": dt_item["task_id"],
            }
        )

    # 3. Project risks & inactive projects & project review / next step
    for ph in health_items:
        pid = ph["project_id"]
        if ph["health_status"] in ("At Risk", "Blocked"):
            candidates.append(
                {
                    "fingerprint": f"project_risk:{pid}:{ph['health_status']}",
                    "suggestion_type": "project_risk",
                    "severity": "high",
                    "title": f"Project '{ph['title']}' is {ph['health_status']}",
                    "reason": "; ".join(ph["reasons"][:2]),
                    "recommended_action": "open_project",
                    "evidence": [{"type": "project_health", "metrics": ph["metrics"]}],
                    "project_id": pid,
                    "task_id": None,
                }
            )
        elif ph["health_status"] == "Inactive":
            candidates.append(
                {
                    "fingerprint": f"inactive_project:{pid}",
                    "suggestion_type": "inactive_project",
                    "severity": "low",
                    "title": f"Inactive project: '{ph['title']}'",
                    "reason": ph["reasons"][0],
                    "recommended_action": "review_project",
                    "evidence": [{"type": "inactivity", "days": ph["metrics"]["days_since_last_activity"]}],
                    "project_id": pid,
                    "task_id": None,
                }
            )
        if ph["missing_milestones"]:
            candidates.append(
                {
                    "fingerprint": f"project_next_step:{pid}",
                    "suggestion_type": "project_next_step",
                    "severity": "moderate",
                    "title": f"Add tasks for unaddressed goal in '{ph['title']}'",
                    "reason": f"Goal '{ph['missing_milestones'][0]}' currently has no matching tasks.",
                    "recommended_action": "plan_goal",
                    "evidence": [{"type": "missing_milestones", "goals": ph["missing_milestones"][:3]}],
                    "project_id": pid,
                    "task_id": None,
                }
            )
        if ph["metrics"]["completed_tasks"] >= 3 and ph["metrics"]["open_tasks"] == 0 and ph["project_status"] == "active":
            candidates.append(
                {
                    "fingerprint": f"project_review:{pid}",
                    "suggestion_type": "project_review",
                    "severity": "low",
                    "title": f"All tasks completed for '{ph['title']}' — ready for project review",
                    "reason": "100% of active tasks in this project are completed.",
                    "recommended_action": "review_project",
                    "evidence": [{"type": "completion", "completed": ph["metrics"]["completed_tasks"]}],
                    "project_id": pid,
                    "task_id": None,
                }
            )

    # 4. Dependency blockers & threats
    for dep_thr in risks["dependency_chain_threats"][:2]:
        candidates.append(
            {
                "fingerprint": f"dependency_blocker:{dep_thr['task_id']}:{dep_thr['upstream_task_id']}",
                "suggestion_type": "dependency_blocker",
                "severity": "high" if dep_thr["risk_level"] == "High" else "moderate",
                "title": f"Resolve blocker '{dep_thr['upstream_title']}'",
                "reason": dep_thr["reason"],
                "recommended_action": "unblock_task",
                "evidence": [{"type": "dependency", "downstream_task_id": dep_thr["task_id"]}],
                "project_id": (task_map.get(dep_thr["upstream_task_id"]) or {}).get("project_id"),
                "task_id": dep_thr["upstream_task_id"],
            }
        )

    # 5. Task decomposition (large estimated duration or multi-step description with no subtasks)
    for t in tasks:
        if t["status"] in ("completed", "cancelled"):
            continue
        est = t.get("estimated_duration_minutes")
        if (isinstance(est, int) and est >= 180) and not any(other.get("parent_task_id") == t["id"] for other in tasks):
            candidates.append(
                {
                    "fingerprint": f"task_decomposition:{t['id']}",
                    "suggestion_type": "task_decomposition",
                    "severity": "low",
                    "title": f"Break down '{t['title']}' ({est}m) into smaller steps",
                    "reason": f"Task is estimated at {est} minutes and has no subtasks; smaller milestones reduce friction.",
                    "recommended_action": "decompose_task",
                    "evidence": [{"type": "duration", "estimated_minutes": est}],
                    "project_id": t.get("project_id"),
                    "task_id": t["id"],
                }
            )
            break

    # 6. Schedule conflicts (multiple open tasks scheduled on exact same hour)
    slot_buckets: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        if t["status"] in ("completed", "cancelled") or not t.get("scheduled_for"):
            continue
        sdt = parse_iso_utc(t["scheduled_for"])
        if sdt:
            slot_hour = to_local_dt(sdt, tz_name).strftime("%Y-%m-%d %H:00")
            slot_buckets.setdefault(slot_hour, []).append(t)
    for slot_hour, bucket in slot_buckets.items():
        if len(bucket) >= 2:
            candidates.append(
                {
                    "fingerprint": f"schedule_conflict:{slot_hour}",
                    "suggestion_type": "schedule_conflict",
                    "severity": "moderate",
                    "title": f"Schedule overlap at {slot_hour} ({len(bucket)} tasks)",
                    "reason": f"Tasks {', '.join(x['title'] for x in bucket[:2])} are scheduled in the same hour.",
                    "recommended_action": "reschedule_task",
                    "evidence": [{"type": "schedule_slot", "slot": slot_hour, "task_ids": [x["id"] for x in bucket]}],
                    "project_id": bucket[0].get("project_id"),
                    "task_id": bucket[0]["id"],
                }
            )

    # 7. Knowledge reuse & research opportunity
    for km in kb_matches[:2]:
        candidates.append(
            {
                "fingerprint": f"knowledge_reuse:kb:{km['knowledge_id']}",
                "suggestion_type": "knowledge_reuse",
                "severity": "low",
                "title": f"Saved knowledge '{km['title']}' matches your current work",
                "reason": km["reason"],
                "recommended_action": km["suggestion_action"],
                "evidence": [
                    {
                        "type": "knowledge_item",
                        "knowledge_id": km["knowledge_id"],
                        "title": km["title"],
                        "source_url": km["source_url"],
                    }
                ],
                "project_id": km["matched_project"]["id"] if km.get("matched_project") else None,
                "task_id": km["matched_tasks"][0]["id"] if km.get("matched_tasks") else None,
            }
        )

    for t in tasks:
        if t["status"] in ("ready", "pending", "planned") and t.get("action_type") == "web_research":
            candidates.append(
                {
                    "fingerprint": f"research_opportunity:{t['id']}",
                    "suggestion_type": "research_opportunity",
                    "severity": "low",
                    "title": f"Run Deep Research for '{t['title']}'",
                    "reason": "This task is configured for web research; use AI Chat Research Mode when online to gather citations.",
                    "recommended_action": "open_research",
                    "evidence": [{"type": "task_action", "action_type": "web_research"}],
                    "project_id": t.get("project_id"),
                    "task_id": t["id"],
                }
            )
            break

    # 8. Filter pending-task suggestions if `suggest_pending_tasks` is disabled
    if not prefs.get("suggest_pending_tasks", True):
        candidates = [
            c
            for c in candidates
            if c["suggestion_type"]
            not in ("task_prioritization", "deadline_reminder", "dependency_blocker", "task_decomposition", "schedule_conflict")
        ]

    # 9. Phase 29: Upcoming Reminders, Repeated Workflows & Incomplete Operations
    with db(custom_path) as conn:
        table_names = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }

        if prefs.get("suggest_upcoming_reminders", True) and "smart_reminders" in table_names:
            horizon_iso = (now_dt + timedelta(hours=24)).isoformat()
            rem_rows = conn.execute(
                """SELECT id, title, next_fire_at_utc, timezone, priority, recurrence_type, project_id, task_id
                   FROM smart_reminders
                   WHERE status IN ('active', 'snoozed')
                     AND next_fire_at_utc <= ?
                   ORDER BY next_fire_at_utc ASC LIMIT 3""",
                (horizon_iso,),
            ).fetchall()
            for r in rem_rows:
                due_dt = parse_iso_utc(r["next_fire_at_utc"])
                local_due = to_local_dt(due_dt, r["timezone"]).strftime("%Y-%m-%d %H:%M") if due_dt else r["next_fire_at_utc"]
                candidates.append(
                    {
                        "fingerprint": f"upcoming_reminder:{r['id']}:{r['next_fire_at_utc']}",
                        "suggestion_type": "upcoming_reminder",
                        "severity": "high" if r["priority"] in ("high", "urgent") else "moderate",
                        "title": f"Upcoming reminder: '{r['title']}'",
                        "reason": f"Scheduled for {local_due} ({r['timezone']}) [{r['recurrence_type']}].",
                        "recommended_action": "review_reminder",
                        "evidence": [{"type": "reminder", "reminder_id": r["id"], "due_at_utc": r["next_fire_at_utc"]}],
                        "project_id": r["project_id"],
                        "task_id": r["task_id"],
                    }
                )

        if prefs.get("suggest_repeated_workflows", True):
            title_counts: dict[str, list[dict[str, Any]]] = {}
            for t in tasks:
                if t["status"] == "completed":
                    norm_t = t["title"].strip().lower()
                    title_counts.setdefault(norm_t, []).append(t)
            for norm_t, group in title_counts.items():
                if len(group) >= 2:
                    sample = group[0]
                    candidates.append(
                        {
                            "fingerprint": f"repeated_workflow:task:{hashlib.sha1(norm_t.encode('utf-8')).hexdigest()[:12]}",
                            "suggestion_type": "repeated_workflow",
                            "severity": "low",
                            "title": f"Automate repeated workflow: '{sample['title']}'",
                            "reason": f"You have completed '{sample['title']}' {len(group)} times. You can convert it into a user-confirmed recurring weekday workflow.",
                            "recommended_action": "create_contextual_workflow",
                            "evidence": [{"type": "repeated_task", "count": len(group), "title": sample["title"]}],
                            "project_id": sample.get("project_id"),
                            "task_id": sample["id"],
                        }
                    )
                    break

            if "scheduled_jobs" in table_names:
                job_rows = conn.execute(
                    """SELECT id, name, schedule_type, run_count
                       FROM scheduled_jobs
                       WHERE run_count >= 2 AND schedule_type = 'once'
                       ORDER BY run_count DESC LIMIT 2"""
                ).fetchall()
                for jr in job_rows:
                    candidates.append(
                        {
                            "fingerprint": f"repeated_workflow:job:{jr['id']}",
                            "suggestion_type": "repeated_workflow",
                            "severity": "low",
                            "title": f"Convert repeated job '{jr['name']}' to recurring schedule",
                            "reason": f"Job '{jr['name']}' has been executed {jr['run_count']} times as a one-time job.",
                            "recommended_action": "create_contextual_workflow",
                            "evidence": [{"type": "scheduled_job", "job_id": jr["id"], "run_count": jr["run_count"]}],
                            "project_id": None,
                            "task_id": None,
                        }
                    )

        if prefs.get("suggest_incomplete_operations", True):
            for t in tasks:
                if t["status"] in ("failed", "awaiting_approval"):
                    candidates.append(
                        {
                            "fingerprint": f"incomplete_operation:task:{t['id']}:{t['status']}",
                            "suggestion_type": "incomplete_operation",
                            "severity": "moderate" if t["status"] == "awaiting_approval" else "high",
                            "title": f"Incomplete operation ({t['status']}): '{t['title']}'",
                            "reason": f"Task '{t['title']}' is currently in '{t['status']}' state and needs review or resumption.",
                            "recommended_action": "resume_or_review_task",
                            "evidence": [{"type": "task_status", "task_id": t["id"], "status": t["status"]}],
                            "project_id": t.get("project_id"),
                            "task_id": t["id"],
                        }
                    )
            paused_focus = conn.execute(
                "SELECT id, task_title_snapshot, task_id, project_id, paused_at FROM focus_sessions WHERE status = 'paused' ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if paused_focus:
                candidates.append(
                    {
                        "fingerprint": f"incomplete_operation:focus:{paused_focus['id']}",
                        "suggestion_type": "incomplete_operation",
                        "severity": "low",
                        "title": f"Paused Focus Session: '{paused_focus['task_title_snapshot']}'",
                        "reason": "You have an unfinished paused Focus Mode session ready to resume or complete.",
                        "recommended_action": "resume_focus",
                        "evidence": [{"type": "focus_session", "session_id": paused_focus["id"]}],
                        "project_id": paused_focus["project_id"],
                        "task_id": paused_focus["task_id"],
                    }
                )

    # Persist deduplicated & expire stale
    with db(custom_path) as conn:
        # Expire existing active suggestions if underlying task is completed/cancelled or expired by time
        active_rows = conn.execute(
            "SELECT * FROM proactive_suggestions WHERE status IN ('new', 'viewed')"
        ).fetchall()
        for row in active_rows:
            exp_dt = parse_iso_utc(row["expires_at"])
            should_expire = bool(exp_dt and exp_dt <= now_dt)
            if not should_expire and row["task_id"]:
                t_obj = task_map.get(row["task_id"])
                if not t_obj or t_obj["status"] in ("completed", "cancelled"):
                    should_expire = True
            if not should_expire and row["project_id"]:
                p_obj = project_map.get(row["project_id"])
                if not p_obj or p_obj.get("status") == "archived":
                    should_expire = True
            if should_expire:
                conn.execute(
                    "UPDATE proactive_suggestions SET status = 'expired', updated_at = ? WHERE id = ?",
                    (ts, row["id"]),
                )

        # Insert new fingerprints only (never overwrite dismissed/accepted/existing!)
        for cand in candidates:
            existing = conn.execute(
                "SELECT id, status FROM proactive_suggestions WHERE fingerprint = ?",
                (cand["fingerprint"],),
            ).fetchone()
            if existing:
                # Never resurface dismissed or accepted
                continue
            sid = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO proactive_suggestions(
                    id, fingerprint, suggestion_type, severity, title, reason,
                    recommended_action, evidence_json, project_id, task_id,
                    status, created_at, updated_at, expires_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sid,
                    cand["fingerprint"],
                    cand["suggestion_type"],
                    cand["severity"],
                    _sanitize_text(cand["title"], 220),
                    _sanitize_text(cand["reason"], 600),
                    cand["recommended_action"],
                    json.dumps(cand["evidence"], ensure_ascii=False),
                    cand["project_id"],
                    cand["task_id"],
                    "new",
                    ts,
                    ts,
                    (now_dt + timedelta(days=7)).isoformat(),
                ),
            )

    return list_proactive_suggestions(include_inactive=False, mark_viewed=False, custom_path=custom_path)


def list_proactive_suggestions(
    include_inactive: bool = False,
    mark_viewed: bool = False,
    limit: int = 20,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    if not prefs["proactive_enabled"] and not include_inactive:
        return []

    ts = now_iso()
    with db(custom_path) as conn:
        if include_inactive:
            rows = conn.execute(
                "SELECT * FROM proactive_suggestions ORDER BY updated_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM proactive_suggestions
                   WHERE status IN ('new', 'viewed')
                   ORDER BY CASE severity WHEN 'high' THEN 1 WHEN 'moderate' THEN 2 ELSE 3 END, created_at DESC
                   LIMIT ?""",
                (max(1, min(limit, 100)),),
            ).fetchall()

        if mark_viewed:
            new_ids = [r["id"] for r in rows if r["status"] == "new"]
            for sid in new_ids:
                conn.execute(
                    "UPDATE proactive_suggestions SET status = 'viewed', viewed_at = COALESCE(viewed_at, ?), updated_at = ? WHERE id = ?",
                    (ts, ts, sid),
                )
            if new_ids:
                rows = conn.execute(
                    """SELECT * FROM proactive_suggestions
                       WHERE status IN ('new', 'viewed')
                       ORDER BY CASE severity WHEN 'high' THEN 1 WHEN 'moderate' THEN 2 ELSE 3 END, created_at DESC
                       LIMIT ?""",
                    (max(1, min(limit, 100)),),
                ).fetchall()

    return [_row_to_suggestion(r) for r in rows]


def accept_suggestion(
    suggestion_id: str,
    create_follow_up_task: bool = False,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM proactive_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Suggestion '{suggestion_id}' not found.")
        if row["status"] == "dismissed":
            raise ProactiveValidationError("Cannot accept a dismissed suggestion.")

    created_task: Optional[dict[str, Any]] = None
    if create_follow_up_task and row["suggestion_type"] in ("knowledge_reuse", "project_next_step", "task_decomposition"):
        task_title = _sanitize_text(f"Action: {row['title']}", 180)
        created_task = create_task(
            title=task_title,
            description=row["reason"],
            project_id=row["project_id"],
            parent_task_id=row["task_id"] if row["suggestion_type"] == "task_decomposition" else None,
            task_source="proactive_suggestion",
            source_ref_id=suggestion_id,
            action_type="analysis",
            custom_path=custom_path,
        )

    with db(custom_path) as conn:
        conn.execute(
            """UPDATE proactive_suggestions
               SET status = 'accepted', acted_at = ?, updated_at = ?
               WHERE id = ?""",
            (ts, ts, suggestion_id),
        )
        updated = conn.execute("SELECT * FROM proactive_suggestions WHERE id = ?", (suggestion_id,)).fetchone()

    res = _row_to_suggestion(updated)
    if created_task:
        res["created_task"] = created_task
    return res


def dismiss_suggestion(
    suggestion_id: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM proactive_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Suggestion '{suggestion_id}' not found.")
        conn.execute(
            """UPDATE proactive_suggestions
               SET status = 'dismissed', acted_at = ?, updated_at = ?
               WHERE id = ?""",
            (ts, ts, suggestion_id),
        )
        updated = conn.execute("SELECT * FROM proactive_suggestions WHERE id = ?", (suggestion_id,)).fetchone()
    return _row_to_suggestion(updated)


# =====================================================================
# FOCUS MODE SESSION ENGINE
# =====================================================================


def _hydrate_focus_session(row: sqlite3.Row, custom_path: Optional[Path] = None) -> dict[str, Any]:
    data = dict(row)
    live_elapsed = int(data["elapsed_seconds"] or 0)
    if data["status"] == "active" and data.get("last_resumed_at"):
        resumed_dt = parse_iso_utc(data["last_resumed_at"])
        if resumed_dt:
            live_elapsed += max(0, int((now_utc() - resumed_dt).total_seconds()))
    data["elapsed_seconds_live"] = live_elapsed

    # Attach project context & KB references read-only for distraction-free guidance
    data["project_title"] = None
    if data.get("project_id"):
        proj = get_project(data["project_id"], custom_path=custom_path)
        if proj:
            data["project_title"] = proj["title"]

    kb_refs: list[dict[str, Any]] = []
    kw = _tokenize_keywords(data.get("task_title_snapshot") or "")
    if kw:
        with db(custom_path) as conn:
            kb_rows = conn.execute(
                "SELECT id, title, knowledge_type, source_url FROM knowledge_items WHERE archived = 0 ORDER BY updated_at DESC LIMIT 25"
            ).fetchall()
        for kb in kb_rows:
            if kw & _tokenize_keywords(kb["title"]):
                kb_refs.append(
                    {
                        "id": int(kb["id"]),
                        "title": kb["title"],
                        "knowledge_type": kb["knowledge_type"],
                        "source_url": sanitize_safe_url(kb["source_url"]),
                    }
                )
            if len(kb_refs) >= 3:
                break
    data["related_knowledge"] = kb_refs
    return data


def get_active_focus_session(custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute(
            "SELECT * FROM focus_sessions WHERE status IN ('active', 'paused') ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
    return _hydrate_focus_session(row, custom_path=custom_path) if row else None


def list_focus_sessions(limit: int = 20, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        rows = conn.execute(
            "SELECT * FROM focus_sessions ORDER BY started_at DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
    return [_hydrate_focus_session(r, custom_path=custom_path) for r in rows]


def start_focus_session(
    task_id: str,
    planned_minutes: int = 25,
    objective: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    if isinstance(planned_minutes, bool) or not isinstance(planned_minutes, int) or planned_minutes < 1 or planned_minutes > 240:
        raise ProactiveValidationError("planned_minutes must be an integer between 1 and 240.")

    existing = get_active_focus_session(custom_path)
    if existing:
        raise ProactiveValidationError(
            f"A Focus Mode session for '{existing['task_title_snapshot']}' is already {existing['status']}. End it before starting a new one."
        )

    task = get_task(task_id, custom_path=custom_path)
    if not task:
        raise ProactiveValidationError(f"Task '{task_id}' not found.")
    if task["status"] in ("completed", "cancelled"):
        raise ProactiveValidationError(f"Cannot start focus session on a {task['status']} task.")

    sid = str(uuid.uuid4())
    ts = now_iso()
    clean_obj = _sanitize_text(objective or task.get("description") or task["title"], 500)
    verif = _sanitize_text(task.get("verification_criteria") or "Confirm work output meets task objective.", 400)

    with db(custom_path) as conn:
        conn.execute(
            """INSERT INTO focus_sessions(
                id, task_id, project_id, task_title_snapshot, objective, verification_criteria,
                status, planned_minutes, elapsed_seconds, last_resumed_at, started_at,
                created_at, updated_at
            ) VALUES (?,?,?,?,?,?,'active',?,0,?,?,?,?)""",
            (
                sid,
                task["id"],
                task.get("project_id"),
                task["title"],
                clean_obj,
                verif,
                planned_minutes,
                ts,
                ts,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (sid,)).fetchone()
    return _hydrate_focus_session(row, custom_path=custom_path)


def pause_focus_session(session_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    now_dt = now_utc()
    ts = now_dt.isoformat()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Focus session '{session_id}' not found.")
        if row["status"] != "active":
            raise ProactiveValidationError(f"Cannot pause focus session in '{row['status']}' state.")

        elapsed = int(row["elapsed_seconds"] or 0)
        resumed_dt = parse_iso_utc(row["last_resumed_at"])
        if resumed_dt:
            elapsed += max(0, int((now_dt - resumed_dt).total_seconds()))

        conn.execute(
            """UPDATE focus_sessions
               SET status = 'paused', elapsed_seconds = ?, paused_at = ?, last_resumed_at = NULL, updated_at = ?
               WHERE id = ?""",
            (elapsed, ts, ts, session_id),
        )
        updated = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()
    return _hydrate_focus_session(updated, custom_path=custom_path)


def resume_focus_session(session_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Focus session '{session_id}' not found.")
        if row["status"] != "paused":
            raise ProactiveValidationError(f"Cannot resume focus session in '{row['status']}' state.")

        conn.execute(
            """UPDATE focus_sessions
               SET status = 'active', last_resumed_at = ?, paused_at = NULL, updated_at = ?
               WHERE id = ?""",
            (ts, ts, session_id),
        )
        updated = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()
    return _hydrate_focus_session(updated, custom_path=custom_path)


def end_focus_session(
    session_id: str,
    outcome: str = "completed",
    reflection_note: str = "",
    follow_up_task_title: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """End a Focus Mode session cleanly.

    CRITICAL SAFETY INVARIANT: Ending or finishing a focus timer NEVER automatically marks
    the underlying task as completed. Task completion requires explicit user confirmation.
    """
    init_proactive_intelligence_schema(custom_path)
    clean_outcome = (outcome or "completed").strip().lower()
    if clean_outcome not in ("completed", "stopped"):
        raise ProactiveValidationError("Focus session end outcome must be 'completed' or 'stopped'.")

    now_dt = now_utc()
    ts = now_dt.isoformat()
    clean_reflection = _sanitize_text(reflection_note, 1000)

    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise ProactiveValidationError(f"Focus session '{session_id}' not found.")
        if row["status"] not in ("active", "paused"):
            raise ProactiveValidationError(f"Focus session '{session_id}' is already {row['status']}.")

        elapsed = int(row["elapsed_seconds"] or 0)
        if row["status"] == "active":
            resumed_dt = parse_iso_utc(row["last_resumed_at"])
            if resumed_dt:
                elapsed += max(0, int((now_dt - resumed_dt).total_seconds()))

    follow_up_task: Optional[dict[str, Any]] = None
    if follow_up_task_title and follow_up_task_title.strip():
        follow_up_task = create_task(
            title=_sanitize_text(follow_up_task_title, 200),
            description=f"Follow-up created from Focus session reflection on '{row['task_title_snapshot']}'.",
            project_id=row["project_id"],
            task_source="focus_session",
            source_ref_id=session_id,
            action_type="analysis",
            custom_path=custom_path,
        )

    with db(custom_path) as conn:
        conn.execute(
            """UPDATE focus_sessions
               SET status = ?, elapsed_seconds = ?, ended_at = ?, last_resumed_at = NULL,
                   reflection_note = ?, follow_up_task_id = ?, updated_at = ?
               WHERE id = ?""",
            (
                clean_outcome,
                elapsed,
                ts,
                clean_reflection,
                follow_up_task["id"] if follow_up_task else None,
                ts,
                session_id,
            ),
        )
        updated = conn.execute("SELECT * FROM focus_sessions WHERE id = ?", (session_id,)).fetchone()

    res = _hydrate_focus_session(updated, custom_path=custom_path)
    if follow_up_task:
        res["follow_up_task"] = follow_up_task
    return res


# =====================================================================
# DAILY REVIEW ENGINE
# =====================================================================


def get_daily_review(
    review_date: Optional[str] = None,
    timezone_name: Optional[str] = None,
    ref_utc: Optional[datetime] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Assemble live Daily Review summary + any saved reflection record for `review_date`."""
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    now_dt = ref_utc or now_utc()
    target_date_str = (review_date or local_today_str(tz_name, now_dt)).strip()

    try:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ProactiveValidationError("review_date must be in YYYY-MM-DD format.") from exc

    all_tasks = list_tasks(limit=300, custom_path=custom_path)
    projects = {p["id"]: p for p in list_projects(custom_path=custom_path)}
    risks = analyze_deadline_and_risks(timezone_name=tz_name, ref_utc=now_dt, custom_path=custom_path)

    with db(custom_path) as conn:
        session_rows = conn.execute(
            "SELECT * FROM focus_sessions ORDER BY started_at DESC LIMIT 100"
        ).fetchall()
        saved_row = conn.execute(
            "SELECT * FROM daily_reviews WHERE review_date = ?",
            (target_date_str,),
        ).fetchone()

    focus_today: list[dict[str, Any]] = []
    focused_task_ids: set[str] = set()
    total_focus_seconds = 0
    for sr in session_rows:
        sdt = parse_iso_utc(sr["started_at"])
        if sdt and to_local_dt(sdt, tz_name).date() == target_date:
            item = _hydrate_focus_session(sr, custom_path=custom_path)
            focus_today.append(item)
            total_focus_seconds += item["elapsed_seconds_live"]
            if sr["task_id"]:
                focused_task_ids.add(sr["task_id"])

    completed_today: list[dict[str, Any]] = []
    started_unfinished: list[dict[str, Any]] = []
    blocked_tasks: list[dict[str, Any]] = []
    carry_forward: list[dict[str, Any]] = []

    for t in all_tasks:
        proj_title = projects.get(t.get("project_id") or "", {}).get("title")
        brief = {
            "task_id": t["id"],
            "title": t["title"],
            "project_id": t.get("project_id"),
            "project_title": proj_title,
            "priority": t["priority"],
            "status": t["status"],
            "due_date": t.get("due_date"),
            "scheduled_for": t.get("scheduled_for"),
        }
        if t["status"] == "completed":
            comp_dt = parse_iso_utc(t.get("completed_at") or t.get("updated_at"))
            if comp_dt and to_local_dt(comp_dt, tz_name).date() == target_date:
                completed_today.append(brief)
        elif t["status"] != "cancelled":
            if t["status"] == "in_progress" or t["id"] in focused_task_ids:
                started_unfinished.append(brief)
            if t["status"] in ("blocked", "awaiting_approval") or t.get("blocking_dependencies"):
                blocked_tasks.append(brief)
            due_dt = parse_iso_utc(t.get("due_date"))
            sched_dt = parse_iso_utc(t.get("scheduled_for"))
            is_due_or_sched = (due_dt and to_local_dt(due_dt, tz_name).date() <= target_date) or (
                sched_dt and to_local_dt(sched_dt, tz_name).date() <= target_date
            )
            if t["status"] == "in_progress" or is_due_or_sched:
                carry_forward.append(brief)

    # Progress by project
    project_progress: list[dict[str, Any]] = []
    for pid, proj in projects.items():
        ptasks = [t for t in all_tasks if t.get("project_id") == pid and t["status"] != "cancelled"]
        done_cnt = sum(1 for t in ptasks if t["status"] == "completed")
        done_today_cnt = sum(1 for c in completed_today if c.get("project_id") == pid)
        if ptasks or done_today_cnt:
            project_progress.append(
                {
                    "project_id": pid,
                    "title": proj["title"],
                    "completed_today": done_today_cnt,
                    "completed_total": done_cnt,
                    "total_tasks": len(ptasks),
                    "completion_percent": int(round((done_cnt / len(ptasks)) * 100)) if ptasks else 0,
                }
            )

    significant_accomplishments = [f"Completed '{c['title']}'" for c in completed_today[:8]]
    for fs in focus_today:
        mins = fs["elapsed_seconds_live"] // 60
        if mins >= 10:
            significant_accomplishments.append(f"Focused {mins}m on '{fs['task_title_snapshot']}'")

    tomorrow_dt = datetime.combine(target_date + timedelta(days=1), dt_time(9, 0), tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
    tomorrow_priorities = get_daily_priorities(limit=3, timezone_name=tz_name, ref_utc=tomorrow_dt, custom_path=custom_path)

    return {
        "review_date": target_date_str,
        "timezone": tz_name,
        "generated_at_utc": now_dt.isoformat(),
        "completed_today": completed_today,
        "started_unfinished": started_unfinished,
        "blocked_tasks": blocked_tasks,
        "overdue_tasks": risks["overdue"],
        "focus_sessions_today": focus_today,
        "total_focus_minutes": round(total_focus_seconds / 60.0, 1),
        "project_progress": project_progress,
        "significant_accomplishments": significant_accomplishments,
        "recommended_carry_forward": carry_forward[:10],
        "tomorrow_suggested_priorities": tomorrow_priorities,
        "saved_review": {
            "id": saved_row["id"],
            "confirmed_accomplishments": json.loads(saved_row["confirmed_accomplishments_json"] or "[]"),
            "reflection_notes": saved_row["reflection_notes"],
            "carry_forward_task_ids": json.loads(saved_row["carry_forward_task_ids_json"] or "[]"),
            "tomorrow_priority_task_ids": json.loads(saved_row["tomorrow_priority_task_ids_json"] or "[]"),
            "updated_at": saved_row["updated_at"],
        }
        if saved_row
        else None,
    }


def save_daily_review(
    review_date: Optional[str] = None,
    reflection_notes: str = "",
    confirmed_accomplishments: Optional[list[str]] = None,
    move_task_ids_to_tomorrow: Optional[list[str]] = None,
    confirm_complete_task_ids: Optional[list[str]] = None,
    reprioritize: Optional[list[dict[str, str]]] = None,
    new_tasks: Optional[list[dict[str, Any]]] = None,
    timezone_name: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Save Daily Review reflection and execute explicit user-confirmed EOD actions."""
    init_proactive_intelligence_schema(custom_path)
    prefs = get_intelligence_preferences(custom_path)
    tz_name = validate_timezone(timezone_name or prefs["timezone"])
    target_date_str = (review_date or local_today_str(tz_name)).strip()

    try:
        target_date = datetime.strptime(target_date_str, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ProactiveValidationError("review_date must be in YYYY-MM-DD format.") from exc

    clean_notes = _sanitize_text(reflection_notes, 3000)
    clean_accomplishments = [
        _sanitize_text(a, 240)
        for a in (confirmed_accomplishments or [])
        if _sanitize_text(a, 240)
    ]

    # Explicit user-confirmed completions
    completed_actions: list[str] = []
    for tid in confirm_complete_task_ids or []:
        try:
            complete_task(
                tid,
                confirmed=True,
                verification_note="Confirmed during Daily Review.",
                custom_path=custom_path,
            )
            completed_actions.append(tid)
        except (TaskValidationError, TaskDependencyError) as exc:
            raise ProactiveValidationError(str(exc)) from exc

    # Move selected pending tasks to tomorrow 09:00 local time
    tomorrow_local_9am = datetime.combine(
        target_date + timedelta(days=1),
        dt_time(9, 0),
        tzinfo=ZoneInfo(tz_name),
    ).astimezone(timezone.utc)
    tomorrow_iso = tomorrow_local_9am.isoformat()

    moved_ids: list[str] = []
    for tid in move_task_ids_to_tomorrow or []:
        t = get_task(tid, custom_path=custom_path)
        if not t:
            raise ProactiveValidationError(f"Task '{tid}' not found for carry-forward.")
        if t["status"] in ("completed", "cancelled"):
            continue
        update_task(tid, scheduled_for=tomorrow_iso, custom_path=custom_path)
        moved_ids.append(tid)

    # Explicit reprioritization
    reprioritized_ids: list[str] = []
    for item in reprioritize or []:
        tid = str(item.get("task_id") or "").strip()
        prio = str(item.get("priority") or "").strip().lower()
        if not tid or prio not in VALID_PRIORITIES:
            raise ProactiveValidationError("Invalid reprioritize entry: expected valid task_id and priority.")
        update_task(tid, priority=prio, custom_path=custom_path)
        reprioritized_ids.append(tid)

    # New tasks created from reflection
    created_new_tasks: list[dict[str, Any]] = []
    for nt in new_tasks or []:
        title = _sanitize_text(nt.get("title"), 240)
        if not title:
            continue
        prio = str(nt.get("priority") or "normal").strip().lower()
        if prio not in VALID_PRIORITIES:
            prio = "normal"
        created = create_task(
            title=title,
            description=_sanitize_text(nt.get("description") or "Created from Daily Review.", 1000),
            project_id=nt.get("project_id"),
            priority=prio,
            scheduled_for=tomorrow_iso if nt.get("for_tomorrow", True) else None,
            task_source="daily_review",
            action_type="analysis",
            custom_path=custom_path,
        )
        created_new_tasks.append(created)

    live_snapshot = get_daily_review(
        review_date=target_date_str,
        timezone_name=tz_name,
        custom_path=custom_path,
    )
    completed_today_ids = [c["task_id"] for c in live_snapshot["completed_today"]]
    tomorrow_prio_ids = [p["task_id"] for p in live_snapshot["tomorrow_suggested_priorities"]]

    ts = now_iso()
    with db(custom_path) as conn:
        existing = conn.execute(
            "SELECT id FROM daily_reviews WHERE review_date = ?",
            (target_date_str,),
        ).fetchone()
        rid = existing["id"] if existing else str(uuid.uuid4())
        if existing:
            conn.execute(
                """UPDATE daily_reviews SET
                    timezone = ?, completed_task_ids_json = ?, confirmed_accomplishments_json = ?,
                    reflection_notes = ?, carry_forward_task_ids_json = ?,
                    tomorrow_priority_task_ids_json = ?, snapshot_json = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    tz_name,
                    json.dumps(completed_today_ids),
                    json.dumps(clean_accomplishments, ensure_ascii=False),
                    clean_notes,
                    json.dumps(moved_ids),
                    json.dumps(reprioritized_ids or tomorrow_prio_ids),
                    json.dumps({"completed_actions": completed_actions, "created_count": len(created_new_tasks)}),
                    ts,
                    rid,
                ),
            )
        else:
            conn.execute(
                """INSERT INTO daily_reviews(
                    id, review_date, timezone, completed_task_ids_json,
                    confirmed_accomplishments_json, reflection_notes,
                    carry_forward_task_ids_json, tomorrow_priority_task_ids_json,
                    snapshot_json, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    target_date_str,
                    tz_name,
                    json.dumps(completed_today_ids),
                    json.dumps(clean_accomplishments, ensure_ascii=False),
                    clean_notes,
                    json.dumps(moved_ids),
                    json.dumps(reprioritized_ids or tomorrow_prio_ids),
                    json.dumps({"completed_actions": completed_actions, "created_count": len(created_new_tasks)}),
                    ts,
                    ts,
                ),
            )

    res = get_daily_review(review_date=target_date_str, timezone_name=tz_name, custom_path=custom_path)
    res["actions_applied"] = {
        "completed_task_ids": completed_actions,
        "moved_to_tomorrow_ids": moved_ids,
        "reprioritized_ids": reprioritized_ids,
        "created_tasks": created_new_tasks,
    }
    return res


def list_daily_reviews(limit: int = 14, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        rows = conn.execute(
            "SELECT * FROM daily_reviews ORDER BY review_date DESC LIMIT ?",
            (max(1, min(limit, 90)),),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "review_date": r["review_date"],
            "timezone": r["timezone"],
            "confirmed_accomplishments": json.loads(r["confirmed_accomplishments_json"] or "[]"),
            "reflection_notes": r["reflection_notes"],
            "carry_forward_task_ids": json.loads(r["carry_forward_task_ids_json"] or "[]"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


# =====================================================================
# NOTIFICATIONS & HONEST OPT-IN BACKGROUND SCHEDULER
# =====================================================================


def is_in_quiet_hours(local_hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= local_hour < end_hour
    return local_hour >= start_hour or local_hour < end_hour


def create_in_app_notification(
    notification_type: str,
    title: str,
    body: str,
    severity: str = "moderate",
    project_id: Optional[str] = None,
    task_id: Optional[str] = None,
    suggestion_id: Optional[str] = None,
    slot_key: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Persist an in-app notification record. If `slot_key` already exists, prevents duplicates."""
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    nid = str(uuid.uuid4())
    try:
        with db(custom_path) as conn:
            conn.execute(
                """INSERT INTO proactive_notifications(
                    id, notification_type, title, body, severity, project_id, task_id,
                    suggestion_id, channel, delivery_status, slot_key, created_at
                ) VALUES (?,?,?,?,?,?,?,?,'in_app','delivered_in_app',?,?)""",
                (
                    nid,
                    notification_type,
                    _sanitize_text(title, 200),
                    _sanitize_text(body, 600),
                    severity,
                    project_id,
                    task_id,
                    suggestion_id,
                    slot_key,
                    ts,
                ),
            )
            row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (nid,)).fetchone()
        return dict(row) if row else None
    except sqlite3.IntegrityError:
        return None


def list_notifications(
    unread_only: bool = False,
    limit: int = 30,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        if unread_only:
            rows = conn.execute(
                "SELECT * FROM proactive_notifications WHERE read_at IS NULL ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM proactive_notifications ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
    return [dict(r) for r in rows]


def mark_notification_read(
    notification_id: str,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        conn.execute(
            "UPDATE proactive_notifications SET read_at = COALESCE(read_at, ?), delivery_status = 'acknowledged' WHERE id = ?",
            (ts, notification_id),
        )
        row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()
    return dict(row) if row else None


def mark_all_notifications_read(custom_path: Optional[Path] = None) -> int:
    init_proactive_intelligence_schema(custom_path)
    ts = now_iso()
    with db(custom_path) as conn:
        cur = conn.execute(
            "UPDATE proactive_notifications SET read_at = ?, delivery_status = 'acknowledged' WHERE read_at IS NULL",
            (ts,),
        )
        return int(cur.rowcount or 0)


class ProactiveSchedulerManager:
    """Single-leader, reload-safe, opt-in background scheduler for local workspace intelligence.

    Guarantees:
    - Disabled by default (`scheduler_enabled = False`) unless explicitly opted in.
    - Enforces a single process/leader lock (`fcntl.flock` + thread lock) so uvicorn `--reload`
      or multiple workers cannot execute duplicate scheduled jobs.
    - Deduplicates every scheduled slot (`slot_key`) in SQLite `scheduler_runs`.
    - Never executes autonomous tasks or makes outbound external network requests.
    """

    def __init__(self, custom_path: Optional[Path] = None, tick_interval_seconds: float = 30.0) -> None:
        self._custom_path = custom_path
        self._tick_interval = max(0.05, float(tick_interval_seconds))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._leader_fd: Optional[int] = None
        self._last_tick_utc: Optional[str] = None
        self._last_error: Optional[str] = None
        self._leader_acquired = False

    def _lock_file_path(self) -> Path:
        base = self._custom_path or DB_PATH
        return base.parent / f"{base.name}.scheduler.lock"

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

    def start(self) -> bool:
        with self._lock:
            init_proactive_intelligence_schema(self._custom_path)
            if self._thread and self._thread.is_alive():
                return True
            if not self._acquire_leader_lock():
                logger.info("Scheduler leader lock held by another worker; skipping duplicate daemon.")
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="nexora-proactive-scheduler",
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
                self.run_tick()
            except Exception as exc:
                self._last_error = str(exc)[:300]
                logger.exception("Proactive scheduler tick error")
            self._stop_event.wait(self._tick_interval)

    def _record_run(
        self,
        job_name: str,
        slot_key: str,
        status: str,
        missed_catchup: bool,
        details: str,
        started_iso: str,
    ) -> bool:
        finished_iso = now_iso()
        rid = str(uuid.uuid4())
        try:
            with db(self._custom_path) as conn:
                conn.execute(
                    """INSERT INTO scheduler_runs(
                        id, job_name, slot_key, status, missed_catchup, details, started_at, finished_at
                    ) VALUES (?,?,?,?,?,?,?,?)""",
                    (rid, job_name, slot_key, status, int(missed_catchup), _sanitize_text(details, 400), started_iso, finished_iso),
                )
            return True
        except sqlite3.IntegrityError:
            # Slot already recorded — strict duplicate prevention
            return False

    def run_tick(self, ref_utc: Optional[datetime] = None) -> dict[str, Any]:
        """Evaluate scheduled jobs safely for `ref_utc`. Respects opt-in `scheduler_enabled`."""
        now_dt = ref_utc or now_utc()
        self._last_tick_utc = now_dt.isoformat()
        prefs = get_intelligence_preferences(self._custom_path)

        if not prefs["scheduler_enabled"] or not prefs["proactive_enabled"]:
            return {"tick_utc": self._last_tick_utc, "executed": [], "skipped": "disabled"}

        tz_name = validate_timezone(prefs["timezone"])
        local_dt = to_local_dt(now_dt, tz_name)
        today_str = local_dt.date().isoformat()
        quiet = is_in_quiet_hours(local_dt.hour, prefs["quiet_hours_start"], prefs["quiet_hours_end"])

        executed: list[str] = []

        # 1. Morning Briefing Slot
        brief_target = datetime.combine(
            local_dt.date(),
            dt_time(prefs["daily_briefing_hour"], prefs["daily_briefing_minute"]),
            tzinfo=ZoneInfo(tz_name),
        )
        if local_dt >= brief_target:
            slot_key = f"morning_briefing:{today_str}:{tz_name}"
            missed = (local_dt - brief_target) > timedelta(minutes=30)
            if self._record_run(
                "morning_briefing",
                slot_key,
                "skipped_quiet_hours" if quiet else "completed",
                missed,
                "Catch-up briefing generated." if missed else "Scheduled morning briefing generated.",
                now_dt.isoformat(),
            ):
                briefing = generate_daily_briefing(force_refresh=True, timezone_name=tz_name, ref_utc=now_dt, custom_path=self._custom_path)
                if prefs["in_app_notifications_enabled"] and not quiet:
                    create_in_app_notification(
                        notification_type="scheduler_catchup" if missed else "morning_briefing",
                        title=f"Daily Briefing Ready ({today_str})" + (" [Missed Window Catch-up]" if missed else ""),
                        body=briefing["summary_text"],
                        severity="moderate",
                        slot_key=slot_key,
                        custom_path=self._custom_path,
                    )
                executed.append(slot_key)

        # 2. Evening Review Reminder Slot
        review_target = datetime.combine(
            local_dt.date(),
            dt_time(prefs["daily_review_hour"], prefs["daily_review_minute"]),
            tzinfo=ZoneInfo(tz_name),
        )
        if local_dt >= review_target:
            slot_key = f"evening_review:{today_str}:{tz_name}"
            missed = (local_dt - review_target) > timedelta(minutes=30)
            if self._record_run(
                "evening_review_reminder",
                slot_key,
                "skipped_quiet_hours" if quiet else "completed",
                missed,
                "Evening daily review prompt queued.",
                now_dt.isoformat(),
            ):
                if prefs["in_app_notifications_enabled"] and not quiet:
                    create_in_app_notification(
                        notification_type="evening_review",
                        title=f"Daily Review Ready ({today_str})",
                        body="Review today's completed tasks, focus sessions, and plan tomorrow's priorities.",
                        severity="low",
                        slot_key=slot_key,
                        custom_path=self._custom_path,
                    )
                executed.append(slot_key)

        # 3. Upcoming Deadline Reminders (within configured lead hours)
        lead_hours = prefs["deadline_reminder_hours"]
        risks = analyze_deadline_and_risks(timezone_name=tz_name, ref_utc=now_dt, custom_path=self._custom_path)
        for item in [*risks["overdue"], *risks["due_today"], *risks["due_within_3d"]]:
            due_dt = parse_iso_utc(item.get("due_date"))
            if not due_dt:
                continue
            hours_until = (due_dt - now_dt).total_seconds() / 3600.0
            if hours_until <= lead_hours:
                d_slot = f"deadline_alert:{item['task_id']}:{today_str}"
                if self._record_run(
                    "deadline_reminder",
                    d_slot,
                    "skipped_quiet_hours" if quiet else "completed",
                    False,
                    item["reason"],
                    now_dt.isoformat(),
                ):
                    if prefs["in_app_notifications_enabled"] and not quiet:
                        create_in_app_notification(
                            notification_type="deadline_alert",
                            title=f"Deadline Reminder: {item['title']}",
                            body=item["reason"],
                            severity="high" if hours_until <= 0 else "moderate",
                            project_id=item.get("project_id"),
                            task_id=item["task_id"],
                            slot_key=d_slot,
                            custom_path=self._custom_path,
                        )
                    executed.append(d_slot)

        # 4. Periodic Proactive Suggestions Refresh (interval bucketed)
        interval_mins = prefs["refresh_interval_minutes"]
        epoch_bucket = int(now_dt.timestamp() // (interval_mins * 60))
        refresh_slot = f"proactive_refresh:{epoch_bucket}"
        if self._record_run(
            "proactive_refresh",
            refresh_slot,
            "completed",
            False,
            f"Refreshed proactive suggestions (interval={interval_mins}m).",
            now_dt.isoformat(),
        ):
            generate_proactive_suggestions(timezone_name=tz_name, ref_utc=now_dt, custom_path=self._custom_path)
            executed.append(refresh_slot)

        # 5. Phase 29: Smart Reminders & Scheduled Contextual Workflows Evaluation
        try:
            try:
                from backend.app.smart_reminders import (
                    evaluate_due_reminders,
                    evaluate_scheduled_contextual_workflows,
                )
            except ImportError:
                from .smart_reminders import (
                    evaluate_due_reminders,
                    evaluate_scheduled_contextual_workflows,
                )
            rem_res = evaluate_due_reminders(ref_utc=now_dt, custom_path=self._custom_path)
            for item in rem_res.get("fired", []) + rem_res.get("recovered", []):
                executed.append(item["slot_key"])
            wf_res = evaluate_scheduled_contextual_workflows(ref_utc=now_dt, custom_path=self._custom_path)
            for item in wf_res:
                executed.append(item["slot_key"])
        except Exception as exc:
            logger.warning("Reminder/workflow tick evaluation error: %s", exc)

        return {"tick_utc": self._last_tick_utc, "executed": executed, "quiet_hours": quiet}

    def get_status(self, custom_path: Optional[Path] = None) -> dict[str, Any]:
        target = custom_path or self._custom_path
        init_proactive_intelligence_schema(target)
        prefs = get_intelligence_preferences(target)
        tz_name = prefs["timezone"]
        now_dt = now_utc()
        local_dt = to_local_dt(now_dt, tz_name)

        brief_next = datetime.combine(
            local_dt.date(),
            dt_time(prefs["daily_briefing_hour"], prefs["daily_briefing_minute"]),
            tzinfo=ZoneInfo(tz_name),
        )
        if brief_next <= local_dt:
            brief_next += timedelta(days=1)

        review_next = datetime.combine(
            local_dt.date(),
            dt_time(prefs["daily_review_hour"], prefs["daily_review_minute"]),
            tzinfo=ZoneInfo(tz_name),
        )
        if review_next <= local_dt:
            review_next += timedelta(days=1)

        with db(target) as conn:
            recent_rows = conn.execute(
                "SELECT job_name, slot_key, status, missed_catchup, details, finished_at FROM scheduler_runs ORDER BY finished_at DESC LIMIT 10"
            ).fetchall()
            unread_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM proactive_notifications WHERE read_at IS NULL"
            ).fetchone()

        running = self.is_running()
        active_opt_in = prefs["scheduler_enabled"] and prefs["proactive_enabled"]
        return {
            "daemon_running": running,
            "scheduler_enabled": prefs["scheduler_enabled"],
            "proactive_enabled": prefs["proactive_enabled"],
            "mode": "opt_in_background_scheduler" if (running and active_opt_in) else "paused_disabled" if running else "on_demand_evaluation",
            "leader_lock_held": self._leader_acquired,
            "timezone": tz_name,
            "quiet_hours": {
                "start_hour": prefs["quiet_hours_start"],
                "end_hour": prefs["quiet_hours_end"],
                "currently_quiet": is_in_quiet_hours(local_dt.hour, prefs["quiet_hours_start"], prefs["quiet_hours_end"]),
            },
            "last_tick_utc": self._last_tick_utc,
            "last_error": self._last_error,
            "unread_notifications_count": int(unread_row["cnt"]) if unread_row else 0,
            "next_scheduled_events": {
                "morning_briefing_local": brief_next.isoformat(),
                "evening_review_local": review_next.isoformat(),
                "refresh_interval_minutes": prefs["refresh_interval_minutes"],
            }
            if active_opt_in
            else None,
            "recent_runs": [dict(r) for r in recent_rows],
            "honest_notice": (
                f"Opt-in scheduler is active ({tz_name}); delivers local in-app notifications only without unattended task execution."
                if (running and active_opt_in)
                else "Background scheduler notifications are disabled by default (opt-in in Preferences). Briefings and suggestions remain available on demand."
            ),
        }


DEFAULT_SCHEDULER = ProactiveSchedulerManager()
