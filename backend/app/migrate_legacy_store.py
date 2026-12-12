"""Phase 1B — Transactional, Idempotent Legacy JSON Store -> SQLite Importer for NEXORA AI.

Features:
- Maps all 17 collections from `.nexora-store.json` cleanly into the 23-table SQLite schema.
- Strictly atomic: all inserts/updates execute inside a single SQLite transaction (full rollback on failure).
- Strictly idempotent: tracks imported records in `legacy_migration_records` and preserves existing SQLite rows on PK/UNIQUE conflicts.
- Supports `dry_run=True` with zero database writes (returns preview counts, conflicts, malformed records, and warnings).
- Never modifies, renames, archives, or deletes the source JSON file.
- If the source JSON file does not exist, returns `status="NOT_APPLICABLE"` without reporting migration success.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import sys
from typing import Any, Optional
import uuid

try:
    from app.database import BUSY_TIMEOUT_MS, DB_PATH, init_db
    from app.knowledge_base import init_knowledge_schema
    from app.memory import is_sensitive_memory
    from app.personal_intelligence import VALID_MEMORY_CATEGORIES, init_personal_intelligence_schema
    from app.proactive_intelligence import (
        VALID_BROWSER_PERM_STATES,
        VALID_FOCUS_STATUSES,
        VALID_SUGGESTION_STATUSES,
        init_proactive_intelligence_schema,
    )
    from app.task_intelligence import VALID_PRIORITIES, VALID_TASK_STATUSES, init_task_intelligence_schema
except ImportError:
    from backend.app.database import BUSY_TIMEOUT_MS, DB_PATH, init_db
    from backend.app.knowledge_base import init_knowledge_schema
    from backend.app.memory import is_sensitive_memory
    from backend.app.personal_intelligence import VALID_MEMORY_CATEGORIES, init_personal_intelligence_schema
    from backend.app.proactive_intelligence import (
        VALID_BROWSER_PERM_STATES,
        VALID_FOCUS_STATUSES,
        VALID_SUGGESTION_STATUSES,
        init_proactive_intelligence_schema,
    )
    from backend.app.task_intelligence import VALID_PRIORITIES, VALID_TASK_STATUSES, init_task_intelligence_schema

logger = logging.getLogger("nexora.migration")

LEGACY_COLLECTIONS: tuple[str, ...] = (
    "memories",
    "conversations",
    "messages",
    "projects",
    "activeProjectId",
    "knowledgeItems",
    "personalMemories",
    "tasks",
    "taskPlans",
    "taskRuns",
    "dailyBriefings",
    "proactiveSuggestions",
    "focusSessions",
    "dailyReviews",
    "intelligencePreferences",
    "proactiveNotifications",
    "schedulerRuns",
)

CORE_APP_TABLES = {
    "conversations",
    "messages",
    "memories",
    "projects",
    "knowledge_items",
    "personal_memories",
    "project_associations",
    "intelligence_settings",
    "task_plans",
    "tasks",
    "task_dependencies",
    "task_execution_runs",
    "task_execution_steps",
    "daily_briefings",
    "proactive_suggestions",
    "focus_sessions",
    "daily_reviews",
    "intelligence_preferences",
    "proactive_notifications",
    "scheduler_runs",
}

FACTORY_DEFAULT_PREFS = {
    "proactive_enabled": 1,
    "timezone": "UTC",
    "daily_briefing_hour": 8,
    "daily_briefing_minute": 0,
    "daily_review_hour": 18,
    "daily_review_minute": 0,
    "deadline_reminder_hours": 24,
    "scheduler_enabled": 0,
    "refresh_interval_minutes": 60,
    "quiet_hours_start": 22,
    "quiet_hours_end": 7,
    "in_app_notifications_enabled": 1,
    "browser_notifications_enabled": 0,
    "browser_permission_state": "default",
    "use_llm_commentary": 0,
}

VALID_MESSAGE_ROLES = {"user", "assistant"}
VALID_PLAN_STATUSES = {"draft", "approved", "rejected"}
VALID_ARCHIVE_STATUSES = {"active", "archived"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_valid_timestamp(val: Any) -> bool:
    if not isinstance(val, str) or not val.strip():
        return False
    clean = val.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    try:
        datetime.fromisoformat(clean)
        return True
    except ValueError:
        return False


def _clean_optional_timestamp(val: Any) -> Optional[str]:
    if val is None or val == "":
        return None
    if _is_valid_timestamp(val):
        return str(val).strip()
    return None


@dataclass
class MigrationIssue:
    collection: str
    source_id: str
    kind: str  # "duplicate" | "conflict" | "malformed" | "failed" | "skipped" | "warning"
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "collection": self.collection,
            "source_id": self.source_id,
            "kind": self.kind,
            "reason": self.reason,
        }


@dataclass
class MigrationReport:
    status: str  # "NOT_APPLICABLE" | "DRY_RUN_OK" | "COMPLETED" | "COMPLETED_WITH_ISSUES" | "FAILED" | "ROLLED_BACK"
    run_id: str
    dry_run: bool
    source_json_path: str
    target_db_path: str
    source_sha256: Optional[str] = None
    db_modified: bool = False
    imported_counts: dict[str, int] = field(default_factory=dict)
    skipped_existing_counts: dict[str, int] = field(default_factory=dict)
    issues: list[MigrationIssue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def add_imported(self, collection: str, n: int = 1) -> None:
        self.imported_counts[collection] = self.imported_counts.get(collection, 0) + n

    def add_skipped(self, collection: str, source_id: str, kind: str, reason: str) -> None:
        self.skipped_existing_counts[collection] = self.skipped_existing_counts.get(collection, 0) + 1
        self.issues.append(MigrationIssue(collection=collection, source_id=source_id, kind=kind, reason=reason))

    def add_issue(self, collection: str, source_id: str, kind: str, reason: str) -> None:
        self.issues.append(MigrationIssue(collection=collection, source_id=source_id, kind=kind, reason=reason))

    def to_dict(self) -> dict[str, Any]:
        issue_counts: dict[str, int] = {}
        for item in self.issues:
            issue_counts[item.kind] = issue_counts.get(item.kind, 0) + 1
        return {
            "status": self.status,
            "run_id": self.run_id,
            "dry_run": self.dry_run,
            "source_json_path": self.source_json_path,
            "target_db_path": self.target_db_path,
            "source_sha256": self.source_sha256,
            "db_modified": self.db_modified,
            "total_imported": sum(self.imported_counts.values()),
            "total_skipped_or_conflicts": sum(self.skipped_existing_counts.values()),
            "imported_counts": self.imported_counts,
            "skipped_existing_counts": self.skipped_existing_counts,
            "issue_counts": issue_counts,
            "issues": [i.to_dict() for i in self.issues],
            "warnings": self.warnings,
            "error": self.error,
        }


def init_migration_tracking_schema(custom_path: Optional[Path] = None) -> None:
    """Create additive migration audit & idempotency tracking tables."""
    target = Path(custom_path).resolve() if custom_path else DB_PATH.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=BUSY_TIMEOUT_MS / 1000.0)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS legacy_migration_runs (
                run_id TEXT PRIMARY KEY,
                source_path TEXT NOT NULL,
                source_sha256 TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                summary_json TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS legacy_migration_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                collection_name TEXT NOT NULL,
                source_id TEXT NOT NULL,
                dest_table TEXT NOT NULL,
                dest_id TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                migrated_at TEXT NOT NULL,
                UNIQUE(collection_name, source_id)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_legacy_mig_dest ON legacy_migration_records(dest_table, dest_id);"
        )
        conn.commit()
    finally:
        conn.close()


def _ensure_all_target_schemas(target_db: Path) -> None:
    existing_tables: set[str] = set()
    if target_db.is_file():
        chk = sqlite3.connect(f"file:{target_db.resolve()}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_MS / 1000.0)
        try:
            existing_tables = {
                r[0]
                for r in chk.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            }
        finally:
            chk.close()
    if not CORE_APP_TABLES.issubset(existing_tables):
        init_db(target_db)
        init_knowledge_schema(target_db)
        init_personal_intelligence_schema(target_db)
        init_task_intelligence_schema(target_db)
        init_proactive_intelligence_schema(target_db)
    init_migration_tracking_schema(target_db)


def _open_readonly_state(target_db: Path) -> dict[str, Any]:
    """Inspect existing SQLite rows without mutating or creating files."""
    state: dict[str, Any] = {
        "exists": target_db.is_file(),
        "tables": set(),
        "mapped_records": set(),
        "memories_ids": set(),
        "conversation_ids": set(),
        "message_ids": set(),
        "project_ids": set(),
        "task_plan_ids": set(),
        "task_ids": set(),
        "task_deps": set(),
        "task_run_ids": set(),
        "briefing_ids": set(),
        "suggestion_ids": set(),
        "suggestion_fps": set(),
        "focus_ids": set(),
        "review_ids": set(),
        "review_dates": set(),
        "notification_ids": set(),
        "notification_slots": set(),
        "scheduler_ids": set(),
        "scheduler_slots": set(),
        "active_project_id": None,
        "prefs_row": None,
    }
    if not target_db.is_file():
        return state

    conn = sqlite3.connect(f"file:{target_db.resolve()}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
            ).fetchall()
        }
        state["tables"] = tables

        if "legacy_migration_records" in tables:
            state["mapped_records"] = {
                (r[0], r[1])
                for r in conn.execute("SELECT collection_name, source_id FROM legacy_migration_records;").fetchall()
            }
        if "memories" in tables:
            state["memories_ids"] = {int(r[0]) for r in conn.execute("SELECT id FROM memories;").fetchall()}
        if "conversations" in tables:
            state["conversation_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM conversations;").fetchall()}
        if "messages" in tables:
            state["message_ids"] = {int(r[0]) for r in conn.execute("SELECT id FROM messages;").fetchall()}
        if "projects" in tables:
            state["project_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM projects;").fetchall()}
        if "task_plans" in tables:
            state["task_plan_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM task_plans;").fetchall()}
        if "tasks" in tables:
            state["task_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM tasks;").fetchall()}
        if "task_dependencies" in tables:
            state["task_deps"] = {
                (str(r[0]), str(r[1]))
                for r in conn.execute("SELECT task_id, depends_on_task_id FROM task_dependencies;").fetchall()
            }
        if "task_execution_runs" in tables:
            state["task_run_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM task_execution_runs;").fetchall()}
        if "daily_briefings" in tables:
            state["briefing_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM daily_briefings;").fetchall()}
        if "proactive_suggestions" in tables:
            for r in conn.execute("SELECT id, fingerprint FROM proactive_suggestions;").fetchall():
                state["suggestion_ids"].add(str(r[0]))
                state["suggestion_fps"].add(str(r[1]))
        if "focus_sessions" in tables:
            state["focus_ids"] = {str(r[0]) for r in conn.execute("SELECT id FROM focus_sessions;").fetchall()}
        if "daily_reviews" in tables:
            for r in conn.execute("SELECT id, review_date FROM daily_reviews;").fetchall():
                state["review_ids"].add(str(r[0]))
                state["review_dates"].add(str(r[1]))
        if "proactive_notifications" in tables:
            for r in conn.execute("SELECT id, slot_key FROM proactive_notifications;").fetchall():
                state["notification_ids"].add(str(r[0]))
                if r[1]:
                    state["notification_slots"].add(str(r[1]))
        if "scheduler_runs" in tables:
            for r in conn.execute("SELECT id, slot_key FROM scheduler_runs;").fetchall():
                state["scheduler_ids"].add(str(r[0]))
                state["scheduler_slots"].add(str(r[1]))
        if "intelligence_settings" in tables:
            row = conn.execute("SELECT value FROM intelligence_settings WHERE key='active_project_id';").fetchone()
            if row:
                state["active_project_id"] = row[0]
        if "intelligence_preferences" in tables:
            row = conn.execute("SELECT * FROM intelligence_preferences WHERE id = 1;").fetchone()
            if row:
                state["prefs_row"] = dict(row)
    finally:
        conn.close()
    return state


def _is_factory_default_prefs(row: dict[str, Any]) -> bool:
    for k, default_val in FACTORY_DEFAULT_PREFS.items():
        if row.get(k) != default_val:
            return False
    return True


def _record_mapping(
    conn: Optional[sqlite3.Connection],
    collection: str,
    source_id: str,
    dest_table: str,
    dest_id: str,
    source_obj: Any,
    metadata: Optional[dict[str, Any]] = None,
    migrated_at: Optional[str] = None,
) -> None:
    if conn is None:
        return
    conn.execute(
        """INSERT INTO legacy_migration_records(
            collection_name, source_id, dest_table, dest_id, source_hash, metadata_json, migrated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            collection,
            source_id,
            dest_table,
            dest_id,
            _stable_hash(source_obj),
            json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
            migrated_at or _now_iso(),
        ),
    )


def migrate_legacy_store(
    json_path: Path | str,
    target_db_path: Optional[Path | str] = None,
    *,
    dry_run: bool = False,
    overwrite_factory_default_prefs: bool = True,
    inject_failure_after_collection: Optional[str] = None,
) -> dict[str, Any]:
    """Migrate a legacy `.nexora-store.json` file into SQLite atomically and idempotently.

    Never mutates, renames, archives, or deletes `json_path`.
    Returns `status="NOT_APPLICABLE"` if `json_path` does not exist.
    """
    src_path = Path(json_path).expanduser().resolve()
    dst_path = Path(target_db_path).expanduser().resolve() if target_db_path else DB_PATH.resolve()
    run_id = f"mig_{uuid.uuid4().hex[:12]}"

    report = MigrationReport(
        status="NOT_APPLICABLE",
        run_id=run_id,
        dry_run=dry_run,
        source_json_path=str(src_path),
        target_db_path=str(dst_path),
    )

    if not src_path.is_file():
        report.warnings.append("Legacy JSON store does not exist; migration is not applicable.")
        return report.to_dict()

    report.source_sha256 = _file_sha256(src_path)

    # Parse and validate top-level JSON structure before touching database
    try:
        raw_text = src_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except Exception as exc:
        report.status = "FAILED"
        report.error = f"Malformed JSON in legacy store: {exc}"
        report.add_issue("root", "file", "malformed", report.error)
        return report.to_dict()

    if not isinstance(data, dict):
        report.status = "FAILED"
        report.error = "Legacy store root JSON must be an object."
        report.add_issue("root", "file", "malformed", report.error)
        return report.to_dict()

    for key in data:
        if key not in LEGACY_COLLECTIONS and key not in {"nextMemoryId", "nextMessageId"}:
            report.warnings.append(f"Unrecognized top-level legacy key '{key}' ignored safely.")

    # On real run, initialize schemas OUTSIDE transaction (SQLite DDL cannot reliably rollback across implicit commits)
    conn: Optional[sqlite3.Connection] = None
    if not dry_run:
        _ensure_all_target_schemas(dst_path)

    state = _open_readonly_state(dst_path)

    started_at = _now_iso()
    try:
        if not dry_run:
            conn = sqlite3.connect(str(dst_path), timeout=BUSY_TIMEOUT_MS / 1000.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS};")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("BEGIN IMMEDIATE;")

        def _maybe_fail(stage: str) -> None:
            if inject_failure_after_collection and inject_failure_after_collection == stage:
                raise RuntimeError(f"Simulated failure injected after collection '{stage}'.")

        mapped_records: set[tuple[str, str]] = set(state["mapped_records"])

        def _get_list(name: str) -> list[Any]:
            val = data.get(name)
            if val is None:
                return []
            if not isinstance(val, list):
                report.add_issue(name, name, "malformed", f"Expected list for '{name}', got {type(val).__name__}.")
                return []
            return val

        # -----------------------------------------------------------------
        # 1. PROJECTS
        # -----------------------------------------------------------------
        known_projects: set[str] = set(state["project_ids"])
        seen_proj_ids: set[str] = set()
        for idx, item in enumerate(_get_list("projects")):
            if not isinstance(item, dict):
                report.add_issue("projects", f"index:{idx}", "malformed", "Project record is not an object.")
                continue
            pid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if not pid or not title or not _is_valid_timestamp(created_at) or not _is_valid_timestamp(updated_at):
                report.add_issue("projects", pid or f"index:{idx}", "malformed", "Missing valid id, title, or timestamps.")
                continue
            if pid in seen_proj_ids:
                report.add_skipped("projects", pid, "duplicate", "Duplicate project id within source JSON.")
                continue
            seen_proj_ids.add(pid)
            if ("projects", pid) in mapped_records or pid in known_projects:
                report.add_skipped("projects", pid, "conflict", "Project id already exists in SQLite.")
                continue
            goals = item.get("goals") if isinstance(item.get("goals"), list) else []
            status = str(item.get("status") or "active").strip() or "active"
            desc = str(item.get("description") or "")
            if conn is not None:
                conn.execute(
                    """INSERT INTO projects(
                        id, title, description, status, goals, important_decisions,
                        architecture_notes, completed_milestones, pending_tasks, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, '[]', '', '[]', '[]', ?, ?)""",
                    (pid, title, desc, status, json.dumps(goals, ensure_ascii=False), created_at, updated_at),
                )
                _record_mapping(conn, "projects", pid, "projects", pid, item, migrated_at=started_at)
            known_projects.add(pid)
            mapped_records.add(("projects", pid))
            report.add_imported("projects")
        _maybe_fail("projects")

        # -----------------------------------------------------------------
        # 2. ACTIVE PROJECT ID
        # -----------------------------------------------------------------
        active_pid = data.get("activeProjectId")
        if active_pid is not None:
            if not isinstance(active_pid, str) or not active_pid.strip():
                report.add_issue("activeProjectId", str(active_pid), "malformed", "activeProjectId must be string or null.")
            else:
                clean_active = active_pid.strip()
                if clean_active not in known_projects:
                    report.add_issue(
                        "activeProjectId",
                        clean_active,
                        "failed",
                        f"Referenced project '{clean_active}' does not exist in projects.",
                    )
                elif ("activeProjectId", "active_project_id") in mapped_records or state["active_project_id"] is not None:
                    report.add_skipped(
                        "activeProjectId",
                        clean_active,
                        "conflict",
                        "active_project_id already configured in SQLite; preserved existing value.",
                    )
                else:
                    if conn is not None:
                        conn.execute(
                            "INSERT INTO intelligence_settings(key, value, updated_at) VALUES ('active_project_id', ?, ?)",
                            (clean_active, _now_iso()),
                        )
                        _record_mapping(
                            conn,
                            "activeProjectId",
                            "active_project_id",
                            "intelligence_settings",
                            "active_project_id",
                            {"activeProjectId": clean_active},
                            migrated_at=started_at,
                        )
                    mapped_records.add(("activeProjectId", "active_project_id"))
                    report.add_imported("activeProjectId")
        _maybe_fail("activeProjectId")

        # -----------------------------------------------------------------
        # 3. CONVERSATIONS
        # -----------------------------------------------------------------
        known_conversations: set[str] = set(state["conversation_ids"])
        seen_conv_ids: set[str] = set()
        for idx, item in enumerate(_get_list("conversations")):
            if not isinstance(item, dict):
                report.add_issue("conversations", f"index:{idx}", "malformed", "Conversation record is not an object.")
                continue
            cid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if not cid or not title or not _is_valid_timestamp(created_at) or not _is_valid_timestamp(updated_at):
                report.add_issue("conversations", cid or f"index:{idx}", "malformed", "Missing valid id, title, or timestamps.")
                continue
            if cid in seen_conv_ids:
                report.add_skipped("conversations", cid, "duplicate", "Duplicate conversation id within source JSON.")
                continue
            seen_conv_ids.add(cid)
            if ("conversations", cid) in mapped_records or cid in known_conversations:
                report.add_skipped("conversations", cid, "conflict", "Conversation id already exists in SQLite.")
                continue
            if conn is not None:
                conn.execute(
                    "INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (cid, title, created_at, updated_at),
                )
                _record_mapping(conn, "conversations", cid, "conversations", cid, item, migrated_at=started_at)
            known_conversations.add(cid)
            mapped_records.add(("conversations", cid))
            report.add_imported("conversations")
        _maybe_fail("conversations")

        # -----------------------------------------------------------------
        # 4. MESSAGES
        # -----------------------------------------------------------------
        known_message_ids: set[int] = set(state["message_ids"])
        next_alloc_msg_id = (max(known_message_ids) + 1) if known_message_ids else 1
        seen_msg_keys: set[str] = set()
        for idx, item in enumerate(_get_list("messages")):
            if not isinstance(item, dict):
                report.add_issue("messages", f"index:{idx}", "malformed", "Message record is not an object.")
                continue
            raw_id = item.get("id")
            src_id = str(raw_id) if raw_id is not None else f"index:{idx}"
            conv_id = str(item.get("conversation_id") or "").strip()
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "")
            created_at = str(item.get("created_at") or "").strip()
            if not conv_id or role not in VALID_MESSAGE_ROLES or not content.strip() or not _is_valid_timestamp(created_at):
                report.add_issue("messages", src_id, "malformed", "Invalid conversation_id, role, content, or created_at.")
                continue
            if conv_id not in known_conversations:
                report.add_issue("messages", src_id, "failed", f"Dangling foreign key: conversation '{conv_id}' not found.")
                continue
            if src_id in seen_msg_keys:
                report.add_skipped("messages", src_id, "duplicate", "Duplicate message id within source JSON.")
                continue
            seen_msg_keys.add(src_id)
            if ("messages", src_id) in mapped_records:
                report.add_skipped("messages", src_id, "conflict", "Message already migrated in legacy_migration_records.")
                continue

            desired_id: Optional[int] = None
            if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
                if raw_id not in known_message_ids:
                    desired_id = raw_id
                else:
                    report.warnings.append(
                        f"messages[{src_id}] collided with existing SQLite message id; allocated new autoincrement id."
                    )

            if conn is not None:
                if desired_id is not None:
                    conn.execute(
                        "INSERT INTO messages(id, conversation_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                        (desired_id, conv_id, role, content, created_at),
                    )
                    dest_msg_id = desired_id
                else:
                    cur = conn.execute(
                        "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                        (conv_id, role, content, created_at),
                    )
                    dest_msg_id = int(cur.lastrowid)
                _record_mapping(
                    conn,
                    "messages",
                    src_id,
                    "messages",
                    str(dest_msg_id),
                    item,
                    metadata={"source_id_preserved": desired_id is not None},
                    migrated_at=started_at,
                )
            else:
                if desired_id is not None:
                    dest_msg_id = desired_id
                else:
                    dest_msg_id = next_alloc_msg_id
                    next_alloc_msg_id += 1
            known_message_ids.add(dest_msg_id)
            mapped_records.add(("messages", src_id))
            report.add_imported("messages")
        _maybe_fail("messages")

        # -----------------------------------------------------------------
        # 5. MEMORIES
        # -----------------------------------------------------------------
        known_mem_ids: set[int] = set(state["memories_ids"])
        next_alloc_mem_id = (max(known_mem_ids) + 1) if known_mem_ids else 1
        seen_mem_keys: set[str] = set()
        for idx, item in enumerate(_get_list("memories")):
            if not isinstance(item, dict):
                report.add_issue("memories", f"index:{idx}", "malformed", "Memory record is not an object.")
                continue
            raw_id = item.get("id")
            src_id = str(raw_id) if raw_id is not None else f"index:{idx}"
            content = str(item.get("content") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            if not content or not _is_valid_timestamp(created_at):
                report.add_issue("memories", src_id, "malformed", "Memory missing valid content or created_at.")
                continue
            if is_sensitive_memory(content):
                report.add_issue("memories", src_id, "failed", "Rejected sensitive secret content in memory record.")
                continue
            if src_id in seen_mem_keys:
                report.add_skipped("memories", src_id, "duplicate", "Duplicate memory id within source JSON.")
                continue
            seen_mem_keys.add(src_id)
            if ("memories", src_id) in mapped_records:
                report.add_skipped("memories", src_id, "conflict", "Memory already migrated in legacy_migration_records.")
                continue

            desired_id = None
            if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
                if raw_id not in known_mem_ids:
                    desired_id = raw_id
                else:
                    report.warnings.append(
                        f"memories[{src_id}] collided with existing SQLite memory id; allocated new id."
                    )

            if conn is not None:
                if desired_id is not None:
                    conn.execute(
                        "INSERT INTO memories(id, content, created_at) VALUES (?, ?, ?)",
                        (desired_id, content, created_at),
                    )
                    dest_mem_id = desired_id
                else:
                    cur = conn.execute(
                        "INSERT INTO memories(content, created_at) VALUES (?, ?)",
                        (content, created_at),
                    )
                    dest_mem_id = int(cur.lastrowid)
                _record_mapping(
                    conn,
                    "memories",
                    src_id,
                    "memories",
                    str(dest_mem_id),
                    item,
                    metadata={"source_id_preserved": desired_id is not None},
                    migrated_at=started_at,
                )
            else:
                if desired_id is not None:
                    dest_mem_id = desired_id
                else:
                    dest_mem_id = next_alloc_mem_id
                    next_alloc_mem_id += 1
            known_mem_ids.add(dest_mem_id)
            mapped_records.add(("memories", src_id))
            report.add_imported("memories")
        _maybe_fail("memories")

        # -----------------------------------------------------------------
        # 6. KNOWLEDGE ITEMS (`kb_*` -> INTEGER PK + `project_associations`)
        # -----------------------------------------------------------------
        seen_kb_ids: set[str] = set()
        for idx, item in enumerate(_get_list("knowledgeItems")):
            if not isinstance(item, dict):
                report.add_issue("knowledgeItems", f"index:{idx}", "malformed", "Knowledge record is not an object.")
                continue
            src_id = str(item.get("id") or "").strip() or f"index:{idx}"
            title = str(item.get("title") or "").strip()
            content = str(item.get("content") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if not title or not content or not _is_valid_timestamp(created_at) or not _is_valid_timestamp(updated_at):
                report.add_issue("knowledgeItems", src_id, "malformed", "Missing valid title, content, or timestamps.")
                continue
            if is_sensitive_memory(title) or is_sensitive_memory(content):
                report.add_issue("knowledgeItems", src_id, "failed", "Rejected sensitive secret content in knowledge item.")
                continue
            if src_id in seen_kb_ids:
                report.add_skipped("knowledgeItems", src_id, "duplicate", "Duplicate knowledgeItem id within source JSON.")
                continue
            seen_kb_ids.add(src_id)
            if ("knowledgeItems", src_id) in mapped_records:
                report.add_skipped("knowledgeItems", src_id, "conflict", "Knowledge item already migrated.")
                continue

            raw_tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            clean_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
            if any("," in t for t in clean_tags):
                report.warnings.append(
                    f"knowledgeItems[{src_id}] contains comma in tag; raw array preserved in legacy_migration_records.metadata_json."
                )
            tags_csv = ",".join(clean_tags)
            knowledge_type = str(item.get("source_type") or "note").strip().lower() or "note"
            category = str(item.get("topic") or "General").strip() or "General"
            project_ref = str(item.get("project") or "default").strip() or "default"
            summary = item.get("summary")
            source_url = item.get("source_url")
            source_title = item.get("source_title")

            if conn is not None:
                cur = conn.execute(
                    """INSERT INTO knowledge_items(
                        title, content, knowledge_type, category, tags, source_url, source_title,
                        conversation_id, summary, archived, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, 0, ?, ?)""",
                    (
                        title,
                        content,
                        knowledge_type,
                        category,
                        tags_csv,
                        source_url,
                        source_title,
                        summary,
                        created_at,
                        updated_at,
                    ),
                )
                dest_kb_id = str(cur.lastrowid)
                if project_ref in known_projects:
                    conn.execute(
                        """INSERT OR IGNORE INTO project_associations(project_id, entity_type, entity_id, created_at)
                           VALUES (?, 'knowledge_item', ?, ?)""",
                        (project_ref, dest_kb_id, created_at),
                    )
                _record_mapping(
                    conn,
                    "knowledgeItems",
                    src_id,
                    "knowledge_items",
                    dest_kb_id,
                    item,
                    metadata={"legacy_id": src_id, "tags": clean_tags, "project": project_ref},
                    migrated_at=started_at,
                )
            mapped_records.add(("knowledgeItems", src_id))
            report.add_imported("knowledgeItems")
        _maybe_fail("knowledgeItems")

        # -----------------------------------------------------------------
        # 7. PERSONAL MEMORIES (`pm_*` -> INTEGER PK)
        # -----------------------------------------------------------------
        seen_pm_ids: set[str] = set()
        for idx, item in enumerate(_get_list("personalMemories")):
            if not isinstance(item, dict):
                report.add_issue("personalMemories", f"index:{idx}", "malformed", "Personal memory record is not an object.")
                continue
            src_id = str(item.get("id") or "").strip() or f"index:{idx}"
            content = str(item.get("content") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if not content or not _is_valid_timestamp(created_at) or not _is_valid_timestamp(updated_at):
                report.add_issue("personalMemories", src_id, "malformed", "Missing valid content or timestamps.")
                continue
            if is_sensitive_memory(content):
                report.add_issue("personalMemories", src_id, "failed", "Rejected sensitive secret content in personal memory.")
                continue
            if src_id in seen_pm_ids:
                report.add_skipped("personalMemories", src_id, "duplicate", "Duplicate personalMemory id within source JSON.")
                continue
            seen_pm_ids.add(src_id)
            if ("personalMemories", src_id) in mapped_records:
                report.add_skipped("personalMemories", src_id, "conflict", "Personal memory already migrated.")
                continue

            project_id = str(item.get("project_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue(
                    "personalMemories",
                    src_id,
                    "failed",
                    f"Dangling foreign key: project '{project_id}' not found.",
                )
                continue

            category = str(item.get("category") or "saved_facts").strip() or "saved_facts"
            if category not in VALID_MEMORY_CATEGORIES:
                category = "saved_facts"
            archive_status = str(item.get("status") or "active").strip().lower()
            if archive_status not in VALID_ARCHIVE_STATUSES:
                archive_status = "active"
            raw_conf = item.get("confidence", 1.0)
            confidence = float(raw_conf) if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool) else 1.0
            confidence = max(0.0, min(1.0, confidence))

            if conn is not None:
                cur = conn.execute(
                    """INSERT INTO personal_memories(
                        category, content, summary, source_conversation_id, confidence,
                        user_approval_status, archive_status, project_id, created_at, updated_at
                    ) VALUES (?, ?, ?, NULL, ?, 'approved', ?, ?, ?, ?)""",
                    (
                        category,
                        content,
                        content[:100],
                        confidence,
                        archive_status,
                        project_id,
                        created_at,
                        updated_at,
                    ),
                )
                dest_pm_id = str(cur.lastrowid)
                _record_mapping(
                    conn,
                    "personalMemories",
                    src_id,
                    "personal_memories",
                    dest_pm_id,
                    item,
                    metadata={
                        "legacy_id": src_id,
                        "scope": item.get("scope", "global"),
                        "source_type": item.get("source_type", "explicit_user"),
                    },
                    migrated_at=started_at,
                )
            mapped_records.add(("personalMemories", src_id))
            report.add_imported("personalMemories")
        _maybe_fail("personalMemories")

        # -----------------------------------------------------------------
        # 8. TASK PLANS
        # -----------------------------------------------------------------
        known_plans: set[str] = set(state["task_plan_ids"])
        seen_plan_ids: set[str] = set()
        for idx, item in enumerate(_get_list("taskPlans")):
            if not isinstance(item, dict):
                report.add_issue("taskPlans", f"index:{idx}", "malformed", "Task plan record is not an object.")
                continue
            plan_id = str(item.get("id") or "").strip()
            goal = str(item.get("goal") or "").strip()
            status = str(item.get("status") or "draft").strip().lower()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if (
                not plan_id
                or not goal
                or status not in VALID_PLAN_STATUSES
                or not _is_valid_timestamp(created_at)
                or not _is_valid_timestamp(updated_at)
            ):
                report.add_issue("taskPlans", plan_id or f"index:{idx}", "malformed", "Invalid plan id, goal, status, or timestamps.")
                continue
            if plan_id in seen_plan_ids:
                report.add_skipped("taskPlans", plan_id, "duplicate", "Duplicate taskPlan id within source JSON.")
                continue
            seen_plan_ids.add(plan_id)
            if ("taskPlans", plan_id) in mapped_records or plan_id in known_plans:
                report.add_skipped("taskPlans", plan_id, "conflict", "Task plan id already exists in SQLite.")
                continue

            project_id = str(item.get("project_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue("taskPlans", plan_id, "failed", f"Dangling project_id '{project_id}'.")
                continue

            if conn is not None:
                conn.execute(
                    """INSERT INTO task_plans(
                        id, goal, expected_outcome, project_id, source_type, source_ref_id, status,
                        phases_json, tasks_draft_json, risks_json, required_permissions_json,
                        verification_criteria_json, missing_info_json, generation_ms, approved_at,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?)""",
                    (
                        plan_id,
                        goal,
                        str(item.get("expected_outcome") or ""),
                        project_id,
                        str(item.get("source_type") or "user_request"),
                        item.get("source_ref_id"),
                        status,
                        json.dumps(item.get("phases") if isinstance(item.get("phases"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("tasks") if isinstance(item.get("tasks"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("risks") if isinstance(item.get("risks"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("required_permissions") if isinstance(item.get("required_permissions"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("verification_criteria") if isinstance(item.get("verification_criteria"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("missing_information") if isinstance(item.get("missing_information"), list) else [], ensure_ascii=False),
                        _clean_optional_timestamp(item.get("approved_at")),
                        created_at,
                        updated_at,
                    ),
                )
                _record_mapping(conn, "taskPlans", plan_id, "task_plans", plan_id, item, migrated_at=started_at)
            known_plans.add(plan_id)
            mapped_records.add(("taskPlans", plan_id))
            report.add_imported("taskPlans")
        _maybe_fail("taskPlans")

        # -----------------------------------------------------------------
        # 9. TASKS + TASK DEPENDENCIES
        # -----------------------------------------------------------------
        known_tasks: set[str] = set(state["task_ids"])
        seen_task_ids: set[str] = set()
        valid_task_items: list[dict[str, Any]] = []

        for idx, item in enumerate(_get_list("tasks")):
            if not isinstance(item, dict):
                report.add_issue("tasks", f"index:{idx}", "malformed", "Task record is not an object.")
                continue
            tid = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            status = str(item.get("status") or "pending").strip().lower()
            priority = str(item.get("priority") or "normal").strip().lower()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if (
                not tid
                or not title
                or status not in VALID_TASK_STATUSES
                or priority not in VALID_PRIORITIES
                or not _is_valid_timestamp(created_at)
                or not _is_valid_timestamp(updated_at)
            ):
                report.add_issue("tasks", tid or f"index:{idx}", "malformed", "Invalid task id, title, status, priority, or timestamps.")
                continue
            if tid in seen_task_ids:
                report.add_skipped("tasks", tid, "duplicate", "Duplicate task id within source JSON.")
                continue
            seen_task_ids.add(tid)
            if ("tasks", tid) in mapped_records or tid in known_tasks:
                report.add_skipped("tasks", tid, "conflict", "Task id already exists in SQLite.")
                continue
            project_id = str(item.get("project_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue("tasks", tid, "failed", f"Dangling project_id '{project_id}'.")
                continue
            plan_id = str(item.get("plan_id") or "").strip() or None
            if plan_id and plan_id not in known_plans:
                report.add_issue("tasks", tid, "failed", f"Dangling plan_id '{plan_id}'.")
                continue
            valid_task_items.append(item)

        # Topological pass for parent_task_id ordering
        pending_tasks = list(valid_task_items)
        ordered_tasks: list[dict[str, Any]] = []
        available_for_parent = set(known_tasks)
        while pending_tasks:
            progressed = False
            next_pending: list[dict[str, Any]] = []
            for item in pending_tasks:
                parent_id = str(item.get("parent_task_id") or "").strip() or None
                if not parent_id or parent_id in available_for_parent:
                    ordered_tasks.append(item)
                    available_for_parent.add(str(item["id"]).strip())
                    progressed = True
                else:
                    next_pending.append(item)
            if not progressed:
                for orphan in next_pending:
                    report.add_issue(
                        "tasks",
                        str(orphan["id"]),
                        "failed",
                        f"Dangling or cyclic parent_task_id '{orphan.get('parent_task_id')}'.",
                    )
                break
            pending_tasks = next_pending

        for item in ordered_tasks:
            tid = str(item["id"]).strip()
            project_id = str(item.get("project_id") or "").strip() or None
            plan_id = str(item.get("plan_id") or "").strip() or None
            parent_id = str(item.get("parent_task_id") or "").strip() or None
            created_at = str(item["created_at"]).strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if conn is not None:
                conn.execute(
                    """INSERT INTO tasks(
                        id, plan_id, project_id, parent_task_id, phase_name, title, description,
                        status, priority, ai_recommended_priority, priority_reason, user_priority_override,
                        estimated_duration_minutes, due_date, scheduled_for, recurrence_rule,
                        task_source, source_ref_id, execution_mode, action_type, risk_level,
                        approval_required, approved_for_execution, approved_at, verification_criteria,
                        verification_status, verification_details, progress_percent, progress_metadata_json,
                        retry_count, max_retries, created_at, updated_at, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?)""",
                    (
                        tid,
                        plan_id,
                        project_id,
                        parent_id,
                        str(item.get("phase_name") or "General"),
                        str(item["title"]).strip(),
                        str(item.get("description") or ""),
                        str(item.get("status") or "pending").strip().lower(),
                        str(item.get("priority") or "normal").strip().lower(),
                        item.get("ai_recommended_priority"),
                        item.get("priority_reason"),
                        1 if item.get("user_priority_override") else 0,
                        item.get("estimated_duration_minutes"),
                        _clean_optional_timestamp(item.get("due_date")),
                        _clean_optional_timestamp(item.get("scheduled_for")),
                        item.get("recurrence_rule"),
                        str(item.get("task_source") or "manual"),
                        item.get("source_ref_id"),
                        str(item.get("execution_mode") or "assisted"),
                        str(item.get("action_type") or "analysis"),
                        str(item.get("risk_level") or "low"),
                        1 if item.get("approval_required") else 0,
                        1 if item.get("approved_for_execution") else 0,
                        _clean_optional_timestamp(item.get("approved_at")),
                        str(item.get("verification_criteria") or ""),
                        str(item.get("verification_status") or "not_started"),
                        item.get("verification_details"),
                        int(item.get("progress_percent") or 0),
                        int(item.get("retry_count") or 0),
                        int(item.get("max_retries") or 3),
                        created_at,
                        updated_at,
                        _clean_optional_timestamp(item.get("completed_at")),
                    ),
                )
                _record_mapping(conn, "tasks", tid, "tasks", tid, item, migrated_at=started_at)
            known_tasks.add(tid)
            mapped_records.add(("tasks", tid))
            report.add_imported("tasks")

        # Insert normalized dependency edges after all tasks are created
        known_deps: set[tuple[str, str]] = set(state["task_deps"])
        for item in ordered_tasks:
            tid = str(item["id"]).strip()
            deps = item.get("dependency_ids")
            if not isinstance(deps, list):
                continue
            created_at = str(item["created_at"]).strip()
            for raw_dep in deps:
                dep_id = str(raw_dep or "").strip()
                if not dep_id or dep_id == tid:
                    report.add_issue("task_dependencies", f"{tid}->{dep_id}", "malformed", "Empty or self dependency.")
                    continue
                if dep_id not in known_tasks:
                    report.add_issue("task_dependencies", f"{tid}->{dep_id}", "failed", f"Missing dependency task '{dep_id}'.")
                    continue
                pair = (tid, dep_id)
                if pair in known_deps:
                    continue
                if conn is not None:
                    conn.execute(
                        "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES (?, ?, ?)",
                        (tid, dep_id, created_at),
                    )
                known_deps.add(pair)
        _maybe_fail("tasks")

        # -----------------------------------------------------------------
        # 10. TASK RUNS -> task_execution_runs + task_execution_steps
        # -----------------------------------------------------------------
        known_runs: set[str] = set(state["task_run_ids"])
        seen_run_ids: set[str] = set()
        for idx, item in enumerate(_get_list("taskRuns")):
            if not isinstance(item, dict):
                report.add_issue("taskRuns", f"index:{idx}", "malformed", "Task run record is not an object.")
                continue
            rid = str(item.get("id") or "").strip()
            task_id = str(item.get("task_id") or "").strip()
            started = str(item.get("started_at") or "").strip()
            if not rid or not task_id or not _is_valid_timestamp(started):
                report.add_issue("taskRuns", rid or f"index:{idx}", "malformed", "Missing valid id, task_id, or started_at.")
                continue
            if task_id not in known_tasks:
                report.add_issue("taskRuns", rid, "failed", f"Dangling task_id '{task_id}'.")
                continue
            if rid in seen_run_ids:
                report.add_skipped("taskRuns", rid, "duplicate", "Duplicate taskRun id within source JSON.")
                continue
            seen_run_ids.add(rid)
            if ("taskRuns", rid) in mapped_records or rid in known_runs:
                report.add_skipped("taskRuns", rid, "conflict", "Task run id already exists in SQLite.")
                continue

            steps = item.get("steps") if isinstance(item.get("steps"), list) else []
            if conn is not None:
                conn.execute(
                    """INSERT INTO task_execution_runs(
                        id, task_id, plan_id, status, tool_calls_used, retries_used,
                        started_at, finished_at, duration_ms, summary, error_message, verification_passed
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rid,
                        task_id,
                        str(item.get("plan_id") or "").strip() or None,
                        str(item.get("status") or "running"),
                        int(item.get("tool_calls_used") or 0),
                        int(item.get("retries_used") or 0),
                        started,
                        _clean_optional_timestamp(item.get("finished_at")),
                        float(item.get("duration_ms") or 0.0) if item.get("duration_ms") is not None else 0.0,
                        item.get("summary"),
                        item.get("error_message"),
                        1 if item.get("verification_passed") else 0,
                    ),
                )
                for s_idx, step in enumerate(steps, start=1):
                    if not isinstance(step, dict):
                        report.add_issue("taskRuns", f"{rid}:step:{s_idx}", "malformed", "Step entry is not an object.")
                        continue
                    s_start = str(step.get("started_at") or started).strip()
                    if not _is_valid_timestamp(s_start):
                        s_start = started
                    conn.execute(
                        """INSERT INTO task_execution_steps(
                            run_id, step_index, action_type, tool_name, args_json, status,
                            output_summary, error_message, started_at, finished_at
                        ) VALUES (?, ?, ?, ?, '{}', ?, ?, ?, ?, ?)""",
                        (
                            rid,
                            int(step.get("step_index") or s_idx),
                            str(step.get("action_type") or "analysis"),
                            step.get("tool_name"),
                            str(step.get("status") or "completed"),
                            step.get("output_summary"),
                            step.get("error_message"),
                            s_start,
                            _clean_optional_timestamp(step.get("finished_at")),
                        ),
                    )
                _record_mapping(conn, "taskRuns", rid, "task_execution_runs", rid, item, migrated_at=started_at)
            known_runs.add(rid)
            mapped_records.add(("taskRuns", rid))
            report.add_imported("taskRuns")
        _maybe_fail("taskRuns")

        # -----------------------------------------------------------------
        # 11. DAILY BRIEFINGS
        # -----------------------------------------------------------------
        known_briefings: set[str] = set(state["briefing_ids"])
        seen_briefing_ids: set[str] = set()
        for idx, item in enumerate(_get_list("dailyBriefings")):
            if not isinstance(item, dict):
                report.add_issue("dailyBriefings", f"index:{idx}", "malformed", "Daily briefing record is not an object.")
                continue
            bid = str(item.get("id") or "").strip()
            bdate = str(item.get("briefing_date") or "").strip()
            updated_at = str(item.get("updated_at") or "").strip()
            payload = item.get("payload")
            if not bid or not bdate or not isinstance(payload, dict) or not _is_valid_timestamp(updated_at):
                report.add_issue("dailyBriefings", bid or f"index:{idx}", "malformed", "Invalid briefing id, date, payload, or updated_at.")
                continue
            if bid in seen_briefing_ids:
                report.add_skipped("dailyBriefings", bid, "duplicate", "Duplicate dailyBriefing id within source JSON.")
                continue
            seen_briefing_ids.add(bid)
            if ("dailyBriefings", bid) in mapped_records or bid in known_briefings:
                report.add_skipped("dailyBriefings", bid, "conflict", "Daily briefing id already exists in SQLite.")
                continue
            created_at = _clean_optional_timestamp(payload.get("generated_at_utc")) or updated_at
            summary_text = str(payload.get("summary_text") or "")
            generated_by = str(payload.get("generated_by") or "deterministic")
            if conn is not None:
                conn.execute(
                    """INSERT INTO daily_briefings(
                        id, briefing_date, timezone, payload_json, summary_text, content_hash,
                        generated_by, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        bid,
                        bdate,
                        str(item.get("timezone") or "UTC"),
                        json.dumps(payload, ensure_ascii=False),
                        summary_text,
                        str(item.get("content_hash") or ""),
                        generated_by,
                        created_at,
                        updated_at,
                    ),
                )
                _record_mapping(conn, "dailyBriefings", bid, "daily_briefings", bid, item, migrated_at=started_at)
            known_briefings.add(bid)
            mapped_records.add(("dailyBriefings", bid))
            report.add_imported("dailyBriefings")
        _maybe_fail("dailyBriefings")

        # -----------------------------------------------------------------
        # 12. PROACTIVE SUGGESTIONS
        # -----------------------------------------------------------------
        known_sugg_ids: set[str] = set(state["suggestion_ids"])
        known_sugg_fps: set[str] = set(state["suggestion_fps"])
        seen_sugg_ids: set[str] = set()
        for idx, item in enumerate(_get_list("proactiveSuggestions")):
            if not isinstance(item, dict):
                report.add_issue("proactiveSuggestions", f"index:{idx}", "malformed", "Suggestion record is not an object.")
                continue
            sid = str(item.get("id") or "").strip()
            fp = str(item.get("fingerprint") or "").strip()
            status = str(item.get("status") or "new").strip().lower()
            title = str(item.get("title") or "").strip()
            reason = str(item.get("reason") or "").strip()
            action = str(item.get("recommended_action") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if (
                not sid
                or not fp
                or not title
                or not reason
                or not action
                or status not in VALID_SUGGESTION_STATUSES
                or not _is_valid_timestamp(created_at)
                or not _is_valid_timestamp(updated_at)
            ):
                report.add_issue("proactiveSuggestions", sid or f"index:{idx}", "malformed", "Missing required fields or invalid status/timestamps.")
                continue
            if sid in seen_sugg_ids:
                report.add_skipped("proactiveSuggestions", sid, "duplicate", "Duplicate suggestion id within source JSON.")
                continue
            seen_sugg_ids.add(sid)
            if ("proactiveSuggestions", sid) in mapped_records or sid in known_sugg_ids or fp in known_sugg_fps:
                report.add_skipped("proactiveSuggestions", sid, "conflict", "Suggestion id or fingerprint already exists in SQLite.")
                continue
            project_id = str(item.get("project_id") or "").strip() or None
            task_id = str(item.get("task_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue("proactiveSuggestions", sid, "failed", f"Dangling project_id '{project_id}'.")
                continue
            if task_id and task_id not in known_tasks:
                report.add_issue("proactiveSuggestions", sid, "failed", f"Dangling task_id '{task_id}'.")
                continue
            if conn is not None:
                conn.execute(
                    """INSERT INTO proactive_suggestions(
                        id, fingerprint, suggestion_type, severity, title, reason, recommended_action,
                        evidence_json, project_id, task_id, status, created_at, updated_at, viewed_at,
                        acted_at, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        sid,
                        fp,
                        str(item.get("suggestion_type") or "task_prioritization"),
                        str(item.get("severity") or "moderate"),
                        title,
                        reason,
                        action,
                        json.dumps(item.get("evidence") if isinstance(item.get("evidence"), list) else [], ensure_ascii=False),
                        project_id,
                        task_id,
                        status,
                        created_at,
                        updated_at,
                        _clean_optional_timestamp(item.get("viewed_at")),
                        _clean_optional_timestamp(item.get("acted_at")),
                        _clean_optional_timestamp(item.get("expires_at")),
                    ),
                )
                _record_mapping(conn, "proactiveSuggestions", sid, "proactive_suggestions", sid, item, migrated_at=started_at)
            known_sugg_ids.add(sid)
            known_sugg_fps.add(fp)
            mapped_records.add(("proactiveSuggestions", sid))
            report.add_imported("proactiveSuggestions")
        _maybe_fail("proactiveSuggestions")

        # -----------------------------------------------------------------
        # 13. FOCUS SESSIONS
        # -----------------------------------------------------------------
        known_focus_ids: set[str] = set(state["focus_ids"])
        seen_focus_ids: set[str] = set()
        for idx, item in enumerate(_get_list("focusSessions")):
            if not isinstance(item, dict):
                report.add_issue("focusSessions", f"index:{idx}", "malformed", "Focus session record is not an object.")
                continue
            fid = str(item.get("id") or "").strip()
            snap = str(item.get("task_title_snapshot") or "").strip()
            status = str(item.get("status") or "active").strip().lower()
            started_at = str(item.get("started_at") or "").strip()
            created_at = str(item.get("created_at") or started_at).strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if (
                not fid
                or not snap
                or status not in VALID_FOCUS_STATUSES
                or not _is_valid_timestamp(started_at)
                or not _is_valid_timestamp(created_at)
                or not _is_valid_timestamp(updated_at)
            ):
                report.add_issue("focusSessions", fid or f"index:{idx}", "malformed", "Missing valid id, snapshot, status, or timestamps.")
                continue
            if fid in seen_focus_ids:
                report.add_skipped("focusSessions", fid, "duplicate", "Duplicate focusSession id within source JSON.")
                continue
            seen_focus_ids.add(fid)
            if ("focusSessions", fid) in mapped_records or fid in known_focus_ids:
                report.add_skipped("focusSessions", fid, "conflict", "Focus session id already exists in SQLite.")
                continue
            task_id = str(item.get("task_id") or "").strip() or None
            project_id = str(item.get("project_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue("focusSessions", fid, "failed", f"Dangling project_id '{project_id}'.")
                continue
            if task_id and task_id not in known_tasks:
                report.add_issue("focusSessions", fid, "failed", f"Dangling task_id '{task_id}'.")
                continue
            if conn is not None:
                conn.execute(
                    """INSERT INTO focus_sessions(
                        id, task_id, project_id, task_title_snapshot, objective, verification_criteria,
                        status, planned_minutes, elapsed_seconds, last_resumed_at, started_at, paused_at,
                        ended_at, reflection_note, follow_up_task_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        fid,
                        task_id,
                        project_id,
                        snap,
                        str(item.get("objective") or ""),
                        str(item.get("verification_criteria") or ""),
                        status,
                        int(item.get("planned_minutes") or 25),
                        int(item.get("elapsed_seconds") or 0),
                        _clean_optional_timestamp(item.get("last_resumed_at")),
                        started_at,
                        _clean_optional_timestamp(item.get("paused_at")),
                        _clean_optional_timestamp(item.get("ended_at")),
                        str(item.get("reflection_note") or ""),
                        str(item.get("follow_up_task_id") or "").strip() or None,
                        created_at,
                        updated_at,
                    ),
                )
                _record_mapping(conn, "focusSessions", fid, "focus_sessions", fid, item, migrated_at=started_at)
            known_focus_ids.add(fid)
            mapped_records.add(("focusSessions", fid))
            report.add_imported("focusSessions")
        _maybe_fail("focusSessions")

        # -----------------------------------------------------------------
        # 14. DAILY REVIEWS
        # -----------------------------------------------------------------
        known_review_ids: set[str] = set(state["review_ids"])
        known_review_dates: set[str] = set(state["review_dates"])
        seen_review_ids: set[str] = set()
        for idx, item in enumerate(_get_list("dailyReviews")):
            if not isinstance(item, dict):
                report.add_issue("dailyReviews", f"index:{idx}", "malformed", "Daily review record is not an object.")
                continue
            rid = str(item.get("id") or "").strip()
            rdate = str(item.get("review_date") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            updated_at = str(item.get("updated_at") or created_at).strip()
            if not rid or not rdate or not _is_valid_timestamp(created_at) or not _is_valid_timestamp(updated_at):
                report.add_issue("dailyReviews", rid or f"index:{idx}", "malformed", "Invalid review id, review_date, or timestamps.")
                continue
            if rid in seen_review_ids:
                report.add_skipped("dailyReviews", rid, "duplicate", "Duplicate dailyReview id within source JSON.")
                continue
            seen_review_ids.add(rid)
            if ("dailyReviews", rid) in mapped_records or rid in known_review_ids or rdate in known_review_dates:
                report.add_skipped("dailyReviews", rid, "conflict", "Daily review id or review_date already exists in SQLite.")
                continue
            if conn is not None:
                conn.execute(
                    """INSERT INTO daily_reviews(
                        id, review_date, timezone, completed_task_ids_json, confirmed_accomplishments_json,
                        reflection_notes, carry_forward_task_ids_json, tomorrow_priority_task_ids_json,
                        snapshot_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rid,
                        rdate,
                        str(item.get("timezone") or "UTC"),
                        json.dumps(item.get("completed_task_ids") if isinstance(item.get("completed_task_ids"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("confirmed_accomplishments") if isinstance(item.get("confirmed_accomplishments"), list) else [], ensure_ascii=False),
                        str(item.get("reflection_notes") or ""),
                        json.dumps(item.get("carry_forward_task_ids") if isinstance(item.get("carry_forward_task_ids"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("tomorrow_priority_task_ids") if isinstance(item.get("tomorrow_priority_task_ids"), list) else [], ensure_ascii=False),
                        json.dumps(item.get("snapshot") if isinstance(item.get("snapshot"), dict) else {}, ensure_ascii=False),
                        created_at,
                        updated_at,
                    ),
                )
                _record_mapping(conn, "dailyReviews", rid, "daily_reviews", rid, item, migrated_at=started_at)
            known_review_ids.add(rid)
            known_review_dates.add(rdate)
            mapped_records.add(("dailyReviews", rid))
            report.add_imported("dailyReviews")
        _maybe_fail("dailyReviews")

        # -----------------------------------------------------------------
        # 15. INTELLIGENCE PREFERENCES (singleton id=1)
        # -----------------------------------------------------------------
        prefs_raw = data.get("intelligencePreferences")
        if prefs_raw is not None:
            if not isinstance(prefs_raw, dict):
                report.add_issue("intelligencePreferences", "1", "malformed", "intelligencePreferences must be an object.")
            else:
                perm_state = str(prefs_raw.get("browser_permission_state") or "default")
                if perm_state not in VALID_BROWSER_PERM_STATES:
                    perm_state = "default"
                updated_at = str(prefs_raw.get("updated_at") or "").strip()
                if not _is_valid_timestamp(updated_at):
                    report.add_issue("intelligencePreferences", "1", "malformed", "Invalid updated_at timestamp on preferences.")
                elif ("intelligencePreferences", "1") in mapped_records:
                    report.add_skipped("intelligencePreferences", "1", "conflict", "Preferences already migrated.")
                else:
                    existing_prefs = state["prefs_row"]
                    can_write_prefs = (
                        existing_prefs is None
                        or (overwrite_factory_default_prefs and _is_factory_default_prefs(existing_prefs))
                    )
                    if not can_write_prefs:
                        report.add_skipped(
                            "intelligencePreferences",
                            "1",
                            "conflict",
                            "Non-default intelligence_preferences row already exists in SQLite; preserved existing settings.",
                        )
                    else:
                        if conn is not None:
                            conn.execute(
                                """INSERT INTO intelligence_preferences(
                                    id, proactive_enabled, timezone, daily_briefing_hour, daily_briefing_minute,
                                    daily_review_hour, daily_review_minute, deadline_reminder_hours,
                                    scheduler_enabled, refresh_interval_minutes, quiet_hours_start, quiet_hours_end,
                                    in_app_notifications_enabled, browser_notifications_enabled,
                                    browser_permission_state, use_llm_commentary, updated_at
                                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(id) DO UPDATE SET
                                    proactive_enabled=excluded.proactive_enabled,
                                    timezone=excluded.timezone,
                                    daily_briefing_hour=excluded.daily_briefing_hour,
                                    daily_briefing_minute=excluded.daily_briefing_minute,
                                    daily_review_hour=excluded.daily_review_hour,
                                    daily_review_minute=excluded.daily_review_minute,
                                    deadline_reminder_hours=excluded.deadline_reminder_hours,
                                    scheduler_enabled=excluded.scheduler_enabled,
                                    refresh_interval_minutes=excluded.refresh_interval_minutes,
                                    quiet_hours_start=excluded.quiet_hours_start,
                                    quiet_hours_end=excluded.quiet_hours_end,
                                    in_app_notifications_enabled=excluded.in_app_notifications_enabled,
                                    browser_notifications_enabled=excluded.browser_notifications_enabled,
                                    browser_permission_state=excluded.browser_permission_state,
                                    use_llm_commentary=excluded.use_llm_commentary,
                                    updated_at=excluded.updated_at""",
                                (
                                    1 if prefs_raw.get("proactive_enabled", True) else 0,
                                    str(prefs_raw.get("timezone") or "UTC"),
                                    int(prefs_raw.get("daily_briefing_hour", 8)),
                                    int(prefs_raw.get("daily_briefing_minute", 0)),
                                    int(prefs_raw.get("daily_review_hour", 18)),
                                    int(prefs_raw.get("daily_review_minute", 0)),
                                    int(prefs_raw.get("deadline_reminder_hours", 24)),
                                    1 if prefs_raw.get("scheduler_enabled", False) else 0,
                                    int(prefs_raw.get("refresh_interval_minutes", 60)),
                                    int(prefs_raw.get("quiet_hours_start", 22)),
                                    int(prefs_raw.get("quiet_hours_end", 7)),
                                    1 if prefs_raw.get("in_app_notifications_enabled", True) else 0,
                                    1 if prefs_raw.get("browser_notifications_enabled", False) else 0,
                                    perm_state,
                                    1 if prefs_raw.get("use_llm_commentary", False) else 0,
                                    updated_at,
                                ),
                            )
                            _record_mapping(
                                conn,
                                "intelligencePreferences",
                                "1",
                                "intelligence_preferences",
                                "1",
                                prefs_raw,
                                migrated_at=started_at,
                            )
                        mapped_records.add(("intelligencePreferences", "1"))
                        report.add_imported("intelligencePreferences")
        _maybe_fail("intelligencePreferences")

        # -----------------------------------------------------------------
        # 16. PROACTIVE NOTIFICATIONS
        # -----------------------------------------------------------------
        known_notif_ids: set[str] = set(state["notification_ids"])
        known_notif_slots: set[str] = set(state["notification_slots"])
        seen_notif_ids: set[str] = set()
        for idx, item in enumerate(_get_list("proactiveNotifications")):
            if not isinstance(item, dict):
                report.add_issue("proactiveNotifications", f"index:{idx}", "malformed", "Notification record is not an object.")
                continue
            nid = str(item.get("id") or "").strip()
            ntype = str(item.get("notification_type") or "").strip()
            title = str(item.get("title") or "").strip()
            body = str(item.get("body") or "").strip()
            created_at = str(item.get("created_at") or "").strip()
            slot_key = str(item.get("slot_key") or "").strip() or None
            if not nid or not ntype or not title or not body or not _is_valid_timestamp(created_at):
                report.add_issue("proactiveNotifications", nid or f"index:{idx}", "malformed", "Missing valid id, type, title, body, or created_at.")
                continue
            if nid in seen_notif_ids:
                report.add_skipped("proactiveNotifications", nid, "duplicate", "Duplicate notification id within source JSON.")
                continue
            seen_notif_ids.add(nid)
            if (
                ("proactiveNotifications", nid) in mapped_records
                or nid in known_notif_ids
                or (slot_key and slot_key in known_notif_slots)
            ):
                report.add_skipped("proactiveNotifications", nid, "conflict", "Notification id or slot_key already exists in SQLite.")
                continue
            project_id = str(item.get("project_id") or "").strip() or None
            task_id = str(item.get("task_id") or "").strip() or None
            if project_id and project_id not in known_projects:
                report.add_issue("proactiveNotifications", nid, "failed", f"Dangling project_id '{project_id}'.")
                continue
            if task_id and task_id not in known_tasks:
                report.add_issue("proactiveNotifications", nid, "failed", f"Dangling task_id '{task_id}'.")
                continue
            if conn is not None:
                conn.execute(
                    """INSERT INTO proactive_notifications(
                        id, notification_type, title, body, severity, project_id, task_id,
                        suggestion_id, channel, delivery_status, read_at, slot_key, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        nid,
                        ntype,
                        title,
                        body,
                        str(item.get("severity") or "moderate"),
                        project_id,
                        task_id,
                        str(item.get("suggestion_id") or "").strip() or None,
                        str(item.get("channel") or "in_app"),
                        str(item.get("delivery_status") or "delivered_in_app"),
                        _clean_optional_timestamp(item.get("read_at")),
                        slot_key,
                        created_at,
                    ),
                )
                _record_mapping(conn, "proactiveNotifications", nid, "proactive_notifications", nid, item, migrated_at=started_at)
            known_notif_ids.add(nid)
            if slot_key:
                known_notif_slots.add(slot_key)
            mapped_records.add(("proactiveNotifications", nid))
            report.add_imported("proactiveNotifications")
        _maybe_fail("proactiveNotifications")

        # -----------------------------------------------------------------
        # 17. SCHEDULER RUNS
        # -----------------------------------------------------------------
        known_sched_ids: set[str] = set(state["scheduler_ids"])
        known_sched_slots: set[str] = set(state["scheduler_slots"])
        seen_sched_ids: set[str] = set()
        for idx, item in enumerate(_get_list("schedulerRuns")):
            if not isinstance(item, dict):
                report.add_issue("schedulerRuns", f"index:{idx}", "malformed", "Scheduler run record is not an object.")
                continue
            srid = str(item.get("id") or "").strip()
            job_name = str(item.get("job_name") or "").strip()
            slot_key = str(item.get("slot_key") or "").strip()
            started = str(item.get("started_at") or "").strip()
            finished = str(item.get("finished_at") or started).strip()
            if (
                not srid
                or not job_name
                or not slot_key
                or not _is_valid_timestamp(started)
                or not _is_valid_timestamp(finished)
            ):
                report.add_issue("schedulerRuns", srid or f"index:{idx}", "malformed", "Missing valid id, job_name, slot_key, or timestamps.")
                continue
            if srid in seen_sched_ids:
                report.add_skipped("schedulerRuns", srid, "duplicate", "Duplicate schedulerRun id within source JSON.")
                continue
            seen_sched_ids.add(srid)
            if ("schedulerRuns", srid) in mapped_records or srid in known_sched_ids or slot_key in known_sched_slots:
                report.add_skipped("schedulerRuns", srid, "conflict", "Scheduler run id or slot_key already exists in SQLite.")
                continue
            if conn is not None:
                conn.execute(
                    """INSERT INTO scheduler_runs(
                        id, job_name, slot_key, status, missed_catchup, details, started_at, finished_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        srid,
                        job_name,
                        slot_key,
                        str(item.get("status") or "completed"),
                        int(item.get("missed_catchup") or 0),
                        str(item.get("details") or ""),
                        started,
                        finished,
                    ),
                )
                _record_mapping(conn, "schedulerRuns", srid, "scheduler_runs", srid, item, migrated_at=started_at)
            known_sched_ids.add(srid)
            known_sched_slots.add(slot_key)
            mapped_records.add(("schedulerRuns", srid))
            report.add_imported("schedulerRuns")
        _maybe_fail("schedulerRuns")

        # Determine final status and persist audit summary row if writing
        has_failures = any(i.kind in {"malformed", "failed"} for i in report.issues)
        if dry_run:
            report.status = "DRY_RUN_OK"
            report.db_modified = False
            return report.to_dict()

        report.status = "COMPLETED_WITH_ISSUES" if has_failures else "COMPLETED"
        report.db_modified = True
        assert conn is not None

        # Verify SQLite foreign keys inside transaction before committing
        fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_violations:
            raise RuntimeError(f"Foreign key violations detected prior to commit: {len(fk_violations)}")

        conn.execute(
            """INSERT INTO legacy_migration_runs(
                run_id, source_path, source_sha256, started_at, finished_at, status, summary_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                str(src_path),
                report.source_sha256 or "",
                started_at,
                _now_iso(),
                report.status,
                json.dumps(report.to_dict(), ensure_ascii=False),
            ),
        )
        conn.commit()
        return report.to_dict()

    except Exception as exc:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        rolled_back_preview = dict(report.imported_counts)
        report.imported_counts = {}
        report.status = "ROLLED_BACK"
        report.db_modified = False
        report.error = str(exc)
        if rolled_back_preview:
            report.warnings.append(
                f"Rolled back tentative inserts before commit: {json.dumps(rolled_back_preview, sort_keys=True)}"
            )
        report.add_issue("transaction", run_id, "failed", f"Transaction rolled back: {exc}")
        return report.to_dict()
    finally:
        if conn is not None:
            conn.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="NEXORA AI Legacy JSON (.nexora-store.json) -> SQLite Importer (Transactional & Idempotent)"
    )
    parser.add_argument("--json", required=True, help="Path to source legacy JSON store (never modified).")
    parser.add_argument("--db", default=None, help="Path to target SQLite database (defaults to NEXORA_DB_PATH).")
    parser.add_argument("--dry-run", action="store_true", help="Validate and preview migration without writing to SQLite.")
    args = parser.parse_args(argv)

    result = migrate_legacy_store(
        json_path=Path(args.json),
        target_db_path=Path(args.db) if args.db else None,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2))
    if result["status"] in {"FAILED", "ROLLED_BACK"}:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
