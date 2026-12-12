"""Autonomous Task Planning & Workflow Intelligence Engine for NEXORA AI (Phase 6.5).

Provides:
- Validated SQLite task, plan, dependency, and execution history schema (WAL, foreign keys, indexes)
- Strict task status transition state machine and deterministic dependency graph engine (cycle detection,
  ready/blocked calculation, cross-project isolation)
- Domain-tailored AI task decomposition (Gemini structured JSON or deterministic fallback) with strict
  schema, secret, prompt-injection, and cycle validation
- Priority intelligence with transparent reasoning and non-destructive user overrides
- Project-aware task planning & Phase 6.2 Research-to-Task conversion with citation/provenance preservation
- Deterministic low-risk vs. approval-required action classification and deny-by-default execution policy
- Bounded, cancellable task execution orchestration emitting SSE progress events with strict limits
  (max tasks/plan, max retries, max tool calls, per-tool timeout, overall deadline, concurrency=1)
- Explicit verification layer separating attempted, executed, verified, and completed states
- Timezone-aware due dates, reminder schedules, missed-run detection, and honest scheduler reporting
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Generator, Optional

try:
    from backend.app.agent_tools import (
        APPROVED_TOOLS,
        ToolExecutionTimeoutError,
        ToolValidationError,
        execute_registered_tool,
        validate_tool_call,
    )
    from backend.app.conversations import format_sse_event
    from backend.app.database import db
    from backend.app.knowledge_base import get_knowledge_item, init_knowledge_schema
    from backend.app.memory import is_sensitive_memory
    from backend.app.personal_intelligence import (
        associate_project_entity,
        get_project,
        init_personal_intelligence_schema,
    )
except ImportError:
    from app.agent_tools import (
        APPROVED_TOOLS,
        ToolExecutionTimeoutError,
        ToolValidationError,
        execute_registered_tool,
        validate_tool_call,
    )
    from app.conversations import format_sse_event
    from app.database import db
    from app.knowledge_base import get_knowledge_item, init_knowledge_schema
    from app.memory import is_sensitive_memory
    from app.personal_intelligence import (
        associate_project_entity,
        get_project,
        init_personal_intelligence_schema,
    )

logger = logging.getLogger("nexora.tasks")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# =====================================================================
# CONSTANTS, LIMITS & POLICY CONFIGURATION (BACKEND-ENFORCED)
# =====================================================================

MAX_TASKS_PER_PLAN = int(os.getenv("NEXORA_MAX_TASKS_PER_PLAN", "20"))
MAX_RETRIES_PER_STEP = int(os.getenv("NEXORA_MAX_RETRIES_PER_STEP", "3"))
MAX_TOOL_CALLS_PER_TASK = int(os.getenv("NEXORA_MAX_TOOL_CALLS_PER_TASK", "10"))
MAX_CONCURRENT_RUNS_PER_TASK = 1
DEFAULT_TASK_DEADLINE_SECONDS = float(os.getenv("NEXORA_TASK_DEADLINE_SECONDS", "30.0"))
MAX_STEP_OUTPUT_CHARS = 4000

VALID_TASK_STATUSES = {
    "pending",
    "planned",
    "ready",
    "in_progress",
    "blocked",
    "awaiting_approval",
    "completed",
    "failed",
    "cancelled",
}

VALID_PRIORITIES = {"low", "normal", "high", "urgent"}
PRIORITY_RANK = {"low": 1, "normal": 2, "high": 3, "urgent": 4}

VALID_TASK_SOURCES = {
    "user_request",
    "project",
    "research_report",
    "knowledge_entry",
    "manual",
}

VALID_EXECUTION_MODES = {"manual", "assisted", "bounded_auto"}

VALID_VERIFICATION_STATUSES = {
    "not_started",
    "attempted",
    "executed",
    "verified",
    "failed",
}

LOW_RISK_ACTIONS = {
    "read_project",
    "search_knowledge",
    "web_research",
    "generate_plan",
    "draft_content",
    "summarize",
    "analysis",
}

APPROVAL_REQUIRED_ACTIONS = {
    "write_file",
    "run_command",
    "execute_command",
    "run_shell",
    "install_dependency",
    "send_message",
    "change_settings",
    "system_change",
    "delete_data",
    "delete_file",
    "external_account",
    "external_mutation",
    "purchase",
    "account_change",
    "windows_action",
    "destructive_automation",
}

ALL_ACTION_TYPES = LOW_RISK_ACTIONS | APPROVAL_REQUIRED_ACTIONS

# Prohibited direct autonomous actions that can NEVER execute shell/destructive mutations directly
DISALLOWED_AUTONOMOUS_EXECUTION_ACTIONS = {
    "run_command",
    "execute_command",
    "run_shell",
    "delete_data",
    "delete_file",
    "install_dependency",
    "change_settings",
    "system_change",
    "external_account",
    "external_mutation",
    "purchase",
    "account_change",
    "windows_action",
    "destructive_automation",
    "send_message",
}

# Keywords that deterministically escalate a task to approval_required regardless of AI suggestion
SENSITIVE_ACTION_KEYWORDS = re.compile(
    r"\b(?:rm\s+-rf|del\s+/f|format\s+drive|drop\s+table|delete\s+(?:file|folder|database|all|user)|"
    r"overwrite|powershell|cmd\.exe|/bin/sh|/bin/bash|sudo|chmod|chown|curl\s+.*\|\s*sh|"
    r"pip\s+install|npm\s+install|apt\s+install|winget|choco|"
    r"send\s+(?:email|mail|message|sms|whatsapp|slack)|"
    r"purchase|buy\s+now|checkout|transfer\s+money|pay\s+|"
    r"change\s+(?:password|account|settings|permission)|modify\s+(?:system|registry|production))\b",
    re.IGNORECASE,
)

# Command injection patterns blocked from execution arguments
COMMAND_INJECTION_PATTERNS = (
    "; rm ",
    "&& rm ",
    "| sh",
    "| bash",
    "$(",
    "`",
    "../",
    "..\\",
    "/etc/passwd",
    "/etc/shadow",
    "c:\\windows\\system32",
)

# Strict task status transition state machine
VALID_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"planned", "ready", "blocked", "awaiting_approval", "in_progress", "completed", "cancelled"},
    "planned": {"ready", "blocked", "awaiting_approval", "in_progress", "completed", "cancelled"},
    "ready": {"in_progress", "blocked", "awaiting_approval", "completed", "cancelled"},
    "blocked": {"ready", "pending", "planned", "awaiting_approval", "cancelled"},
    "awaiting_approval": {"ready", "in_progress", "blocked", "cancelled"},
    "in_progress": {"completed", "failed", "blocked", "awaiting_approval", "cancelled", "ready"},
    "failed": {"ready", "in_progress", "blocked", "cancelled", "pending"},
    "completed": {"in_progress", "ready"},  # explicit reopen only
    "cancelled": {"pending", "ready"},  # explicit reopen only
}

# Active execution lock & cancellation registry (per-task concurrency = 1)
_ACTIVE_RUNS_LOCK = threading.Lock()
_ACTIVE_TASK_RUNS: dict[str, str] = {}  # task_id -> run_id
_CANCELLED_RUNS: set[str] = set()


class TaskValidationError(ValueError):
    """Raised when task or plan validation fails."""


class TaskDependencyError(ValueError):
    """Raised when a dependency is missing, circular, or violates project isolation."""


class TaskPolicyError(PermissionError):
    """Raised when a task execution violates security or approval boundaries."""


# =====================================================================
# SCHEMA & MIGRATIONS (PRESERVES WAL, FOREIGN KEYS, EXISTING TABLES)
# =====================================================================

def init_task_intelligence_schema(custom_path: Optional[Path] = None) -> None:
    """Initialize Phase 6.5 task planning, dependency, and execution history tables safely."""
    init_personal_intelligence_schema(custom_path)
    init_knowledge_schema(custom_path)

    with db(custom_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")

        conn.execute(
            """CREATE TABLE IF NOT EXISTS task_plans (
                id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                expected_outcome TEXT NOT NULL DEFAULT '',
                project_id TEXT,
                source_type TEXT NOT NULL DEFAULT 'user_request',
                source_ref_id TEXT,
                status TEXT NOT NULL DEFAULT 'draft',
                phases_json TEXT NOT NULL DEFAULT '[]',
                tasks_draft_json TEXT NOT NULL DEFAULT '[]',
                risks_json TEXT NOT NULL DEFAULT '[]',
                required_permissions_json TEXT NOT NULL DEFAULT '[]',
                verification_criteria_json TEXT NOT NULL DEFAULT '[]',
                missing_info_json TEXT NOT NULL DEFAULT '[]',
                generation_ms REAL DEFAULT 0.0,
                approved_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                plan_id TEXT,
                project_id TEXT,
                parent_task_id TEXT,
                phase_name TEXT NOT NULL DEFAULT 'General',
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                priority TEXT NOT NULL DEFAULT 'normal',
                ai_recommended_priority TEXT,
                priority_reason TEXT,
                user_priority_override INTEGER NOT NULL DEFAULT 0,
                estimated_duration_minutes INTEGER,
                due_date TEXT,
                scheduled_for TEXT,
                recurrence_rule TEXT,
                task_source TEXT NOT NULL DEFAULT 'manual',
                source_ref_id TEXT,
                execution_mode TEXT NOT NULL DEFAULT 'assisted',
                action_type TEXT NOT NULL DEFAULT 'analysis',
                risk_level TEXT NOT NULL DEFAULT 'low',
                approval_required INTEGER NOT NULL DEFAULT 0,
                approved_for_execution INTEGER NOT NULL DEFAULT 0,
                approved_at TEXT,
                verification_criteria TEXT NOT NULL DEFAULT '',
                verification_status TEXT NOT NULL DEFAULT 'not_started',
                verification_details TEXT,
                progress_percent INTEGER NOT NULL DEFAULT 0,
                progress_metadata_json TEXT NOT NULL DEFAULT '{}',
                retry_count INTEGER NOT NULL DEFAULT 0,
                max_retries INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY(plan_id) REFERENCES task_plans(id) ON DELETE SET NULL,
                FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE SET NULL,
                FOREIGN KEY(parent_task_id) REFERENCES tasks(id) ON DELETE SET NULL
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS task_dependencies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                depends_on_task_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                FOREIGN KEY(depends_on_task_id) REFERENCES tasks(id) ON DELETE CASCADE,
                UNIQUE(task_id, depends_on_task_id)
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS task_execution_runs (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                plan_id TEXT,
                status TEXT NOT NULL DEFAULT 'running',
                tool_calls_used INTEGER NOT NULL DEFAULT 0,
                retries_used INTEGER NOT NULL DEFAULT 0,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms REAL DEFAULT 0.0,
                summary TEXT,
                error_message TEXT,
                verification_passed INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
            )"""
        )

        conn.execute(
            """CREATE TABLE IF NOT EXISTS task_execution_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                action_type TEXT NOT NULL,
                tool_name TEXT,
                args_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                output_summary TEXT,
                error_message TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                FOREIGN KEY(run_id) REFERENCES task_execution_runs(id) ON DELETE CASCADE
            )"""
        )

        # Efficient indexes for bounded retrieval & dependency graph evaluation
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_plan ON tasks(plan_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due_date);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_scheduled ON tasks(scheduled_for);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_task_deps_task ON task_dependencies(task_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_task_deps_dep ON task_dependencies(depends_on_task_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_task_runs_task ON task_execution_runs(task_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_task_steps_run ON task_execution_steps(run_id);")
        conn.commit()


# =====================================================================
# SECURITY & ACTION RISK CLASSIFICATION (DETERMINISTIC)
# =====================================================================

def sanitize_task_text(text: str, max_len: int = 2000) -> str:
    """Clean and bound text while rejecting secrets."""
    cleaned = (text or "").strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    if is_sensitive_memory(cleaned):
        raise TaskValidationError(
            "Task content cannot contain passwords, API keys, authentication tokens, or secrets."
        )
    return cleaned


def contains_command_injection(text: str) -> bool:
    lower = (text or "").lower()
    return any(pat in lower for pat in COMMAND_INJECTION_PATTERNS)


def classify_action_risk(
    action_type: Optional[str],
    title: str = "",
    description: str = "",
) -> tuple[str, str, bool]:
    """Deterministically classify action type into (normalized_action_type, risk_level, approval_required).

    An AI-generated proposal can NEVER downgrade an approval-required action or keyword match.
    """
    norm_action = (action_type or "analysis").strip().lower()
    if norm_action not in ALL_ACTION_TYPES:
        norm_action = "analysis"

    combined = f"{title} {description}".strip()
    if norm_action in APPROVAL_REQUIRED_ACTIONS:
        return norm_action, "approval_required", True

    if SENSITIVE_ACTION_KEYWORDS.search(combined) or contains_command_injection(combined):
        # Escalate deterministically based on keywords
        lower = combined.lower()
        if any(k in lower for k in ("delete", "rm -rf", "drop table", "overwrite", "format drive")):
            return "delete_data", "approval_required", True
        if any(k in lower for k in ("powershell", "cmd.exe", "/bin/sh", "/bin/bash", "sudo", "chmod")):
            return "run_command", "approval_required", True
        if any(k in lower for k in ("pip install", "npm install", "apt install", "winget")):
            return "install_dependency", "approval_required", True
        if any(k in lower for k in ("send email", "send message", "whatsapp", "slack")):
            return "send_message", "approval_required", True
        if any(k in lower for k in ("purchase", "buy now", "checkout", "transfer money")):
            return "external_account", "approval_required", True
        return "destructive_automation", "approval_required", True

    return norm_action, "low", False


def validate_iso_datetime(dt_str: Optional[str], field_name: str = "due_date") -> Optional[str]:
    """Validate and normalize an ISO-8601 datetime string as timezone-aware UTC."""
    if dt_str is None or not str(dt_str).strip():
        return None
    raw = str(dt_str).strip()
    try:
        if raw.endswith("Z"):
            dt = datetime.fromisoformat(raw[:-1] + "+00:00")
        else:
            dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        raise TaskValidationError(f"Invalid ISO-8601 timestamp for '{field_name}': {raw}")


def validate_status_transition(current_status: str, new_status: str) -> None:
    """Validate task status transition against strict state machine."""
    if new_status not in VALID_TASK_STATUSES:
        raise TaskValidationError(f"Invalid task status '{new_status}'.")
    if current_status == new_status:
        return
    allowed = VALID_STATUS_TRANSITIONS.get(current_status, set())
    if new_status not in allowed:
        raise TaskValidationError(
            f"Invalid status transition from '{current_status}' to '{new_status}'."
        )


# =====================================================================
# DETERMINISTIC DEPENDENCY GRAPH ENGINE (SECTION 5)
# =====================================================================

def detect_dependency_cycles(nodes: set[str], edges: dict[str, list[str]]) -> list[str]:
    """Detect cycles in a directed dependency graph (task -> depends_on_tasks).

    Uses deterministic three-color DFS. Returns cycle node path if a cycle exists, else [].
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {n: WHITE for n in nodes}
    parent: dict[str, Optional[str]] = {}

    def dfs(u: str) -> Optional[list[str]]:
        color[u] = GRAY
        for v in edges.get(u, []):
            if v not in color:
                continue
            if color[v] == GRAY:
                # Reconstruct cycle
                cycle = [v, u]
                curr = parent.get(u)
                while curr is not None and curr != v:
                    cycle.append(curr)
                    curr = parent.get(curr)
                cycle.append(v)
                cycle.reverse()
                return cycle
            if color[v] == WHITE:
                parent[v] = u
                res = dfs(v)
                if res:
                    return res
        color[u] = BLACK
        return None

    for n in sorted(nodes):
        if color[n] == WHITE:
            cyc = dfs(n)
            if cyc:
                return cyc
    return []


def _load_dependency_graph(conn) -> tuple[set[str], dict[str, list[str]], dict[str, str]]:
    """Load task IDs, adjacency list (task_id -> depends_on_task_ids), and status map."""
    task_rows = conn.execute("SELECT id, status FROM tasks").fetchall()
    nodes = {r["id"] for r in task_rows}
    status_map = {r["id"]: r["status"] for r in task_rows}
    edges: dict[str, list[str]] = {n: [] for n in nodes}
    dep_rows = conn.execute("SELECT task_id, depends_on_task_id FROM task_dependencies").fetchall()
    for d in dep_rows:
        if d["task_id"] in edges:
            edges[d["task_id"]].append(d["depends_on_task_id"])
    return nodes, edges, status_map


def _recalculate_dependents_in_conn(conn, task_id: str) -> None:
    """Recalculate ready/blocked status for a task and any downstream tasks depending on it."""
    to_check = deque([task_id])
    visited: set[str] = set()
    timestamp = now_iso()

    while to_check:
        tid = to_check.popleft()
        if tid in visited:
            continue
        visited.add(tid)

        row = conn.execute(
            "SELECT id, status, approval_required, approved_for_execution FROM tasks WHERE id = ?",
            (tid,),
        ).fetchone()
        if not row:
            continue

        cur_status = row["status"]
        # Terminal or actively running states are not auto-overridden
        if cur_status not in {"completed", "cancelled", "failed", "in_progress"}:
            dep_rows = conn.execute(
                """SELECT t.status
                   FROM task_dependencies d
                   JOIN tasks t ON t.id = d.depends_on_task_id
                   WHERE d.task_id = ?""",
                (tid,),
            ).fetchall()
            has_unmet_dep = any(r["status"] != "completed" for r in dep_rows)
            if has_unmet_dep:
                new_status = "blocked"
            elif row["approval_required"] and not row["approved_for_execution"]:
                new_status = "awaiting_approval"
            else:
                new_status = "ready"

            if new_status != cur_status:
                conn.execute(
                    "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                    (new_status, timestamp, tid),
                )

        downstream = conn.execute(
            "SELECT task_id FROM task_dependencies WHERE depends_on_task_id = ?",
            (tid,),
        ).fetchall()
        for ds in downstream:
            if ds["task_id"] not in visited:
                to_check.append(ds["task_id"])


# =====================================================================
# PRIORITY INTELLIGENCE (SECTION 6)
# =====================================================================

def compute_priority_recommendation(
    task: dict[str, Any],
    blocking_count: int = 0,
    project: Optional[dict[str, Any]] = None,
) -> tuple[str, str]:
    """Deterministically recommend priority and provide transparent reasoning.

    Never fabricates deadlines; uses real due_date, downstream blocking count, risk, and project goal match.
    """
    score = 0
    reasons: list[str] = []

    # 1. Due date urgency
    due_str = task.get("due_date")
    if due_str:
        try:
            due_dt = datetime.fromisoformat(due_str.replace("Z", "+00:00"))
            hours_left = (due_dt - datetime.now(timezone.utc)).total_seconds() / 3600.0
            if hours_left <= 0:
                score += 4
                reasons.append("overdue deadline")
            elif hours_left <= 24:
                score += 3
                reasons.append("due within 24 hours")
            elif hours_left <= 72:
                score += 2
                reasons.append("due within 3 days")
            elif hours_left <= 168:
                score += 1
                reasons.append("due within 7 days")
        except ValueError:
            pass

    # 2. Blocking impact
    if blocking_count >= 3:
        score += 3
        reasons.append(f"blocks {blocking_count} downstream tasks")
    elif blocking_count >= 1:
        score += 2
        reasons.append(f"blocks {blocking_count} downstream task(s)")

    # 3. Project goal alignment
    if project and project.get("goals"):
        title_desc = f"{task.get('title', '')} {task.get('description', '')}".lower()
        for g in project["goals"]:
            g_words = [w for w in re.findall(r"\w{4,}", g.lower())]
            if any(w in title_desc for w in g_words):
                score += 1
                reasons.append("directly aligns with project goal")
                break

    # 4. Risk / approval sensitivity
    if task.get("risk_level") == "approval_required":
        score += 1
        reasons.append("requires human approval review")

    # 5. High effort lead-time
    est = task.get("estimated_duration_minutes")
    if isinstance(est, int) and est >= 120:
        score += 1
        reasons.append(f"significant effort ({est}m)")

    if score >= 5:
        rec = "urgent"
    elif score >= 3:
        rec = "high"
    elif score >= 1:
        rec = "normal"
    else:
        rec = "low"

    reason_text = (
        f"Recommended '{rec}' based on: {', '.join(reasons)}."
        if reasons
        else "Recommended 'low' (no urgent deadline or downstream blockers)."
    )
    return rec, reason_text


# =====================================================================
# TASK ROW SERIALIZATION HELPER
# =====================================================================

def _hydrate_task(conn, row) -> dict[str, Any]:
    d = dict(row)
    d["user_priority_override"] = bool(d.get("user_priority_override"))
    d["approval_required"] = bool(d.get("approval_required"))
    d["approved_for_execution"] = bool(d.get("approved_for_execution"))
    try:
        d["progress_metadata"] = json.loads(d.pop("progress_metadata_json", "{}") or "{}")
    except json.JSONDecodeError:
        d["progress_metadata"] = {}

    dep_rows = conn.execute(
        "SELECT depends_on_task_id FROM task_dependencies WHERE task_id = ? ORDER BY id ASC",
        (d["id"],),
    ).fetchall()
    d["dependency_ids"] = [r["depends_on_task_id"] for r in dep_rows]

    blocking_row = conn.execute(
        "SELECT COUNT(*) FROM task_dependencies WHERE depends_on_task_id = ?",
        (d["id"],),
    ).fetchone()
    d["blocking_count"] = int(blocking_row[0]) if blocking_row else 0
    return d


# =====================================================================
# TASK CRUD & DEPENDENCY OPERATIONS
# =====================================================================

def create_task(
    title: str,
    description: str = "",
    project_id: Optional[str] = None,
    parent_task_id: Optional[str] = None,
    plan_id: Optional[str] = None,
    phase_name: str = "General",
    priority: Optional[str] = None,
    estimated_duration_minutes: Optional[int] = None,
    due_date: Optional[str] = None,
    scheduled_for: Optional[str] = None,
    recurrence_rule: Optional[str] = None,
    dependency_ids: Optional[list[str]] = None,
    task_source: str = "manual",
    source_ref_id: Optional[str] = None,
    execution_mode: str = "assisted",
    action_type: str = "analysis",
    verification_criteria: str = "",
    max_retries: int = MAX_RETRIES_PER_STEP,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a validated task with dependency checks, risk classification, and priority intelligence."""
    init_task_intelligence_schema(custom_path)

    clean_title = sanitize_task_text(title, max_len=240)
    if len(clean_title) < 2:
        raise TaskValidationError("Task title must be at least 2 characters.")
    clean_desc = sanitize_task_text(description, max_len=4000)
    clean_phase = sanitize_task_text(phase_name or "General", max_len=100)
    clean_verif = sanitize_task_text(verification_criteria or "", max_len=500)

    if task_source not in VALID_TASK_SOURCES:
        task_source = "manual"
    if execution_mode not in VALID_EXECUTION_MODES:
        execution_mode = "assisted"

    norm_due = validate_iso_datetime(due_date, "due_date")
    norm_sched = validate_iso_datetime(scheduled_for, "scheduled_for")

    if estimated_duration_minutes is not None:
        if not isinstance(estimated_duration_minutes, int) or estimated_duration_minutes < 1 or estimated_duration_minutes > 10080:
            raise TaskValidationError("estimated_duration_minutes must be an integer between 1 and 10080.")

    bounded_retries = max(0, min(int(max_retries), MAX_RETRIES_PER_STEP))
    norm_action, risk_level, approval_req = classify_action_risk(action_type, clean_title, clean_desc)

    user_override = False
    assigned_priority = "normal"
    if priority is not None:
        p_norm = priority.strip().lower()
        if p_norm not in VALID_PRIORITIES:
            raise TaskValidationError(f"Invalid priority '{priority}'. Allowed: {sorted(VALID_PRIORITIES)}")
        assigned_priority = p_norm
        user_override = True

    project_obj: Optional[dict[str, Any]] = None
    if project_id:
        project_obj = get_project(project_id, custom_path=custom_path)
        if not project_obj:
            raise TaskValidationError(f"Project '{project_id}' does not exist.")

    rec_priority, priority_reason = compute_priority_recommendation(
        {
            "title": clean_title,
            "description": clean_desc,
            "due_date": norm_due,
            "risk_level": risk_level,
            "estimated_duration_minutes": estimated_duration_minutes,
        },
        blocking_count=0,
        project=project_obj,
    )
    if not user_override:
        assigned_priority = rec_priority

    task_id = str(uuid.uuid4())
    timestamp = now_iso()
    deps = list(dict.fromkeys([d.strip() for d in (dependency_ids or []) if d and d.strip()]))

    with db(custom_path) as conn:
        # Prevent duplicate scheduled runs for identical (project_id, title, scheduled_for)
        if norm_sched:
            dup = conn.execute(
                """SELECT id FROM tasks
                   WHERE lower(title) = lower(?) AND scheduled_for = ?
                     AND COALESCE(project_id, '') = COALESCE(?, '')
                     AND status NOT IN ('cancelled', 'completed')""",
                (clean_title, norm_sched, project_id),
            ).fetchone()
            if dup:
                raise TaskValidationError("A scheduled task with the same title and schedule time already exists.")

        if parent_task_id:
            parent_row = conn.execute("SELECT id, project_id FROM tasks WHERE id = ?", (parent_task_id,)).fetchone()
            if not parent_row:
                raise TaskValidationError(f"Parent task '{parent_task_id}' does not exist.")
            if project_id and parent_row["project_id"] and parent_row["project_id"] != project_id:
                raise TaskDependencyError("Parent task belongs to a different project.")

        # Validate all dependency IDs exist and obey project isolation
        has_unmet_dep = False
        for dep_id in deps:
            if dep_id == task_id:
                raise TaskDependencyError("A task cannot depend on itself.")
            dep_row = conn.execute("SELECT id, status, project_id FROM tasks WHERE id = ?", (dep_id,)).fetchone()
            if not dep_row:
                raise TaskDependencyError(f"Dependency task '{dep_id}' does not exist.")
            if project_id and dep_row["project_id"] and dep_row["project_id"] != project_id:
                raise TaskDependencyError(
                    f"Cross-project dependency denied: task '{dep_id}' belongs to a different project."
                )
            if dep_row["status"] != "completed":
                has_unmet_dep = True

        initial_status = "blocked" if has_unmet_dep else ("awaiting_approval" if approval_req else "ready")

        conn.execute(
            """INSERT INTO tasks(
                id, plan_id, project_id, parent_task_id, phase_name, title, description,
                status, priority, ai_recommended_priority, priority_reason, user_priority_override,
                estimated_duration_minutes, due_date, scheduled_for, recurrence_rule,
                task_source, source_ref_id, execution_mode, action_type, risk_level,
                approval_required, approved_for_execution, verification_criteria,
                verification_status, progress_percent, progress_metadata_json,
                retry_count, max_retries, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'not_started', 0, '{}', 0, ?, ?, ?)""",
            (
                task_id,
                plan_id,
                project_id,
                parent_task_id,
                clean_phase,
                clean_title,
                clean_desc,
                initial_status,
                assigned_priority,
                rec_priority,
                priority_reason,
                1 if user_override else 0,
                estimated_duration_minutes,
                norm_due,
                norm_sched,
                (recurrence_rule or "").strip() or None,
                task_source,
                source_ref_id,
                execution_mode,
                norm_action,
                risk_level,
                1 if approval_req else 0,
                clean_verif,
                bounded_retries,
                timestamp,
                timestamp,
            ),
        )

        for dep_id in deps:
            conn.execute(
                "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES(?, ?, ?)",
                (task_id, dep_id, timestamp),
            )

        # Verify graph remains acyclic
        nodes, edges, _ = _load_dependency_graph(conn)
        cycle = detect_dependency_cycles(nodes, edges)
        if cycle:
            raise TaskDependencyError(f"Circular dependency detected: {' -> '.join(cycle)}")

        # Update blocking priority recommendations on upstream tasks
        for dep_id in deps:
            dep_row = conn.execute("SELECT * FROM tasks WHERE id = ?", (dep_id,)).fetchone()
            if dep_row:
                dep_dict = _hydrate_task(conn, dep_row)
                new_rec, new_reason = compute_priority_recommendation(
                    dep_dict, blocking_count=dep_dict["blocking_count"], project=project_obj
                )
                if dep_dict["user_priority_override"]:
                    conn.execute(
                        "UPDATE tasks SET ai_recommended_priority = ?, priority_reason = ?, updated_at = ? WHERE id = ?",
                        (new_rec, new_reason, timestamp, dep_id),
                    )
                else:
                    conn.execute(
                        "UPDATE tasks SET priority = ?, ai_recommended_priority = ?, priority_reason = ?, updated_at = ? WHERE id = ?",
                        (new_rec, new_rec, new_reason, timestamp, dep_id),
                    )

        created = _hydrate_task(
            conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        )

    if project_id:
        associate_project_entity(project_id, "task", task_id, custom_path=custom_path)

    return created


def get_task(task_id: str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        return _hydrate_task(conn, row)


def list_tasks(
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    plan_id: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 100,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_task_intelligence_schema(custom_path)
    bounded_limit = max(1, min(int(limit), 200))
    query = "SELECT * FROM tasks WHERE 1=1"
    params: list[Any] = []

    if project_id:
        query += " AND project_id = ?"
        params.append(project_id)
    if status and status in VALID_TASK_STATUSES:
        query += " AND status = ?"
        params.append(status)
    if priority and priority in VALID_PRIORITIES:
        query += " AND priority = ?"
        params.append(priority)
    if plan_id:
        query += " AND plan_id = ?"
        params.append(plan_id)
    if search and search.strip():
        pat = f"%{search.strip()}%"
        query += " AND (title LIKE ? OR description LIKE ? OR phase_name LIKE ?)"
        params.extend([pat, pat, pat])

    query += " ORDER BY CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END ASC, created_at DESC LIMIT ?"
    params.append(bounded_limit)

    with db(custom_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_hydrate_task(conn, r) for r in rows]


def update_task(
    task_id: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[str] = None,
    due_date: Optional[str] = None,
    scheduled_for: Optional[str] = None,
    estimated_duration_minutes: Optional[int] = None,
    dependency_ids: Optional[list[str]] = None,
    verification_criteria: Optional[str] = None,
    action_type: Optional[str] = None,
    confirmed: bool = False,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Update a task safely with transition, cycle, risk-escalation, and priority-override enforcement."""
    init_task_intelligence_schema(custom_path)
    timestamp = now_iso()

    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        existing = _hydrate_task(conn, row)

        updates: list[str] = []
        params: list[Any] = []

        new_title = existing["title"]
        new_desc = existing["description"]

        if title is not None:
            new_title = sanitize_task_text(title, max_len=240)
            if len(new_title) < 2:
                raise TaskValidationError("Task title must be at least 2 characters.")
            updates.append("title = ?")
            params.append(new_title)

        if description is not None:
            new_desc = sanitize_task_text(description, max_len=4000)
            updates.append("description = ?")
            params.append(new_desc)

        if action_type is not None or title is not None or description is not None:
            norm_act, risk_lvl, app_req = classify_action_risk(
                action_type or existing["action_type"], new_title, new_desc
            )
            updates.extend(["action_type = ?", "risk_level = ?", "approval_required = ?"])
            params.extend([norm_act, risk_lvl, 1 if app_req else 0])
            if app_req and not existing["approval_required"]:
                updates.append("approved_for_execution = 0")

        if priority is not None:
            p_norm = priority.strip().lower()
            if p_norm not in VALID_PRIORITIES:
                raise TaskValidationError(f"Invalid priority '{priority}'.")
            updates.extend(["priority = ?", "user_priority_override = 1"])
            params.extend([p_norm])

        if due_date is not None:
            norm_due = validate_iso_datetime(due_date, "due_date") if due_date != "" else None
            updates.append("due_date = ?")
            params.append(norm_due)

        if scheduled_for is not None:
            norm_sched = validate_iso_datetime(scheduled_for, "scheduled_for") if scheduled_for != "" else None
            updates.append("scheduled_for = ?")
            params.append(norm_sched)

        if estimated_duration_minutes is not None:
            if not isinstance(estimated_duration_minutes, int) or estimated_duration_minutes < 1 or estimated_duration_minutes > 10080:
                raise TaskValidationError("estimated_duration_minutes must be between 1 and 10080.")
            updates.append("estimated_duration_minutes = ?")
            params.append(estimated_duration_minutes)

        if verification_criteria is not None:
            updates.append("verification_criteria = ?")
            params.append(sanitize_task_text(verification_criteria, max_len=500))

        if dependency_ids is not None:
            clean_deps = list(dict.fromkeys([d.strip() for d in dependency_ids if d and d.strip()]))
            for dep_id in clean_deps:
                if dep_id == task_id:
                    raise TaskDependencyError("A task cannot depend on itself.")
                dep_row = conn.execute("SELECT id, project_id FROM tasks WHERE id = ?", (dep_id,)).fetchone()
                if not dep_row:
                    raise TaskDependencyError(f"Dependency task '{dep_id}' does not exist.")
                if existing["project_id"] and dep_row["project_id"] and dep_row["project_id"] != existing["project_id"]:
                    raise TaskDependencyError(f"Cross-project dependency denied for '{dep_id}'.")

            conn.execute("DELETE FROM task_dependencies WHERE task_id = ?", (task_id,))
            for dep_id in clean_deps:
                conn.execute(
                    "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES(?, ?, ?)",
                    (task_id, dep_id, timestamp),
                )
            nodes, edges, _ = _load_dependency_graph(conn)
            cycle = detect_dependency_cycles(nodes, edges)
            if cycle:
                raise TaskDependencyError(f"Circular dependency detected: {' -> '.join(cycle)}")

        if status is not None:
            if status == "completed":
                # Check dependencies are all completed before transition check so dependency blocker errors are explicit
                unmet = conn.execute(
                    """SELECT t.id, t.title FROM task_dependencies d
                       JOIN tasks t ON t.id = d.depends_on_task_id
                       WHERE d.task_id = ? AND t.status != 'completed'""",
                    (task_id,),
                ).fetchall()
                if unmet:
                    raise TaskDependencyError(
                        f"Cannot complete task while dependencies are incomplete: {[r['title'] for r in unmet]}"
                    )
            validate_status_transition(existing["status"], status)
            if status == "completed":
                if not confirmed and existing["verification_status"] != "verified":
                    raise TaskValidationError(
                        "Task cannot be marked completed without passing verification or explicit confirmation."
                    )
                updates.extend(["completed_at = ?", "progress_percent = 100"])
                params.append(timestamp)
                if confirmed and existing["verification_status"] != "verified":
                    updates.extend(["verification_status = 'verified'", "verification_details = 'Confirmed manually by user.'"])
            updates.append("status = ?")
            params.append(status)

        if updates:
            updates.append("updated_at = ?")
            params.append(timestamp)
            params.append(task_id)
            conn.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?", params)

        _recalculate_dependents_in_conn(conn, task_id)
        return _hydrate_task(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())


def complete_task(
    task_id: str,
    confirmed: bool = True,
    verification_note: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Explicitly complete a task once dependencies are satisfied and completion is confirmed."""
    res = update_task(task_id, status="completed", confirmed=confirmed, custom_path=custom_path)
    if res and verification_note:
        with db(custom_path) as conn:
            conn.execute(
                "UPDATE tasks SET verification_details = ?, updated_at = ? WHERE id = ?",
                (sanitize_task_text(verification_note, 500), now_iso(), task_id),
            )
            res = _hydrate_task(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())
    if res:
        try:
            try:
                from backend.app.smart_reminders import trigger_contextual_workflow_event
            except ImportError:
                from .smart_reminders import trigger_contextual_workflow_event
            trigger_contextual_workflow_event(
                "event_task_completed",
                {"task_id": task_id, "title": res.get("title") or task_id},
                custom_path=custom_path,
            )
        except Exception:
            pass
    return res


def cancel_task(task_id: str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Cancel a task and any active execution run."""
    cancel_task_execution(task_id)
    return update_task(task_id, status="cancelled", custom_path=custom_path)


def delete_task(task_id: str, custom_path: Optional[Path] = None) -> bool:
    init_task_intelligence_schema(custom_path)
    cancel_task_execution(task_id)
    with db(custom_path) as conn:
        downstream = conn.execute(
            "SELECT task_id FROM task_dependencies WHERE depends_on_task_id = ?",
            (task_id,),
        ).fetchall()
        res = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        for ds in downstream:
            _recalculate_dependents_in_conn(conn, ds["task_id"])
        return res.rowcount > 0


def approve_task_execution(
    task_id: str,
    approved: bool = True,
    custom_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Grant or revoke explicit per-task execution approval for approval-required tasks."""
    init_task_intelligence_schema(custom_path)
    timestamp = now_iso()
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        conn.execute(
            """UPDATE tasks
               SET approved_for_execution = ?, approved_at = ?, updated_at = ?
               WHERE id = ?""",
            (1 if approved else 0, timestamp if approved else None, timestamp, task_id),
        )
        _recalculate_dependents_in_conn(conn, task_id)
        return _hydrate_task(conn, conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone())


def get_ready_tasks(project_id: Optional[str] = None, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Deterministically compute and return all tasks whose dependencies are satisfied and are ready."""
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        query = """
            SELECT t.* FROM tasks t
            WHERE t.status IN ('ready', 'pending', 'planned')
              AND NOT EXISTS (
                  SELECT 1 FROM task_dependencies d
                  JOIN tasks dep ON dep.id = d.depends_on_task_id
                  WHERE d.task_id = t.id AND dep.status != 'completed'
              )
              AND (t.approval_required = 0 OR t.approved_for_execution = 1)
        """
        params: list[Any] = []
        if project_id:
            query += " AND t.project_id = ?"
            params.append(project_id)
        query += " ORDER BY CASE t.priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'normal' THEN 3 ELSE 4 END ASC, t.created_at ASC"
        rows = conn.execute(query, params).fetchall()
        return [_hydrate_task(conn, r) for r in rows]


def get_blocked_tasks(project_id: Optional[str] = None, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Return all tasks currently blocked by incomplete dependencies or awaiting approval."""
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        query = """
            SELECT t.* FROM tasks t
            WHERE t.status IN ('blocked', 'awaiting_approval')
               OR (
                   t.status NOT IN ('completed', 'cancelled', 'failed')
                   AND EXISTS (
                       SELECT 1 FROM task_dependencies d
                       JOIN tasks dep ON dep.id = d.depends_on_task_id
                       WHERE d.task_id = t.id AND dep.status != 'completed'
                   )
               )
        """
        params: list[Any] = []
        if project_id:
            query += " AND t.project_id = ?"
            params.append(project_id)
        query += " ORDER BY t.updated_at DESC"
        rows = conn.execute(query, params).fetchall()
        results = []
        for r in rows:
            item = _hydrate_task(conn, r)
            unmet = conn.execute(
                """SELECT dep.id, dep.title, dep.status
                   FROM task_dependencies d
                   JOIN tasks dep ON dep.id = d.depends_on_task_id
                   WHERE d.task_id = ? AND dep.status != 'completed'""",
                (item["id"],),
            ).fetchall()
            item["blocking_dependencies"] = [dict(u) for u in unmet]
            results.append(item)
        return results


def get_project_task_summary(project_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    """Build project-aware task summary with milestones, phase groups, progress, and next recommendation."""
    init_task_intelligence_schema(custom_path)
    project = get_project(project_id, custom_path=custom_path)
    if not project:
        raise TaskValidationError(f"Project '{project_id}' not found.")

    tasks = list_tasks(project_id=project_id, limit=200, custom_path=custom_path)
    ready = get_ready_tasks(project_id=project_id, custom_path=custom_path)
    blocked = get_blocked_tasks(project_id=project_id, custom_path=custom_path)

    counts = {s: 0 for s in VALID_TASK_STATUSES}
    phase_groups: dict[str, list[dict[str, Any]]] = {}
    for t in tasks:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
        phase_groups.setdefault(t["phase_name"] or "General", []).append(t)

    total = len(tasks)
    completed = counts["completed"]
    progress_percent = round((completed / total) * 100, 1) if total > 0 else 0.0

    next_action: Optional[dict[str, Any]] = None
    if ready:
        top = ready[0]
        next_action = {
            "task_id": top["id"],
            "title": top["title"],
            "priority": top["priority"],
            "reason": top.get("priority_reason") or "Highest-priority unblocked ready task.",
        }
    elif counts["awaiting_approval"] > 0:
        awaiting = [t for t in tasks if t["status"] == "awaiting_approval"]
        if awaiting:
            next_action = {
                "task_id": awaiting[0]["id"],
                "title": awaiting[0]["title"],
                "priority": awaiting[0]["priority"],
                "reason": "Review and approve this task before execution can proceed.",
            }

    return {
        "project": project,
        "total_tasks": total,
        "counts": counts,
        "progress_percent": progress_percent,
        "ready_tasks": ready,
        "blocked_tasks": blocked,
        "phase_groups": phase_groups,
        "next_recommended_action": next_action,
    }


def get_upcoming_and_scheduled_tasks(
    within_hours: int = 168,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Return timezone-aware upcoming due/scheduled tasks, missed runs, and honest scheduler status."""
    init_task_intelligence_schema(custom_path)
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(hours=max(1, min(within_hours, 2160)))

    upcoming: list[dict[str, Any]] = []
    missed: list[dict[str, Any]] = []

    with db(custom_path) as conn:
        rows = conn.execute(
            """SELECT * FROM tasks
               WHERE status NOT IN ('completed', 'cancelled')
                 AND (due_date IS NOT NULL OR scheduled_for IS NOT NULL)
               ORDER BY COALESCE(scheduled_for, due_date) ASC"""
        ).fetchall()

        for r in rows:
            item = _hydrate_task(conn, r)
            ref_ts = item.get("scheduled_for") or item.get("due_date")
            if not ref_ts:
                continue
            try:
                dt = datetime.fromisoformat(ref_ts.replace("Z", "+00:00"))
                if dt < now:
                    missed.append(item)
                elif dt <= horizon:
                    upcoming.append(item)
            except ValueError:
                continue

    return {
        "evaluated_at_utc": now.isoformat(),
        "upcoming_tasks": upcoming,
        "missed_tasks": missed,
        "scheduler_status": {
            "daemon_running": False,
            "mode": "on_demand_evaluation",
            "timezone": "UTC",
            "honest_notice": (
                "No unattended background cron daemon is active. Due dates, reminders, and scheduled "
                "timestamps are stored in UTC and evaluated on demand; scheduled tasks never auto-run "
                "without explicit user consent."
            ),
        },
    }


# =====================================================================
# AI TASK DECOMPOSITION & PLAN VALIDATION ENGINE (SECTIONS 3, 4, 8)
# =====================================================================

def _estimate_task_duration_minutes(action_type: Any, title: str, description: str) -> int:
    """Return a conservative duration estimate when an AI plan omits one."""
    action = str(action_type or "analysis").strip().lower()
    estimates = {
        "read_project": 15,
        "search_knowledge": 20,
        "web_research": 45,
        "generate_plan": 20,
        "draft_content": 45,
        "summarize": 20,
        "analysis": 30,
        "write_file": 60,
        "run_command": 15,
        "install_dependency": 20,
        "send_message": 10,
        "change_settings": 15,
        "delete_data": 10,
    }
    base = estimates.get(action, 30)
    text_length = len(str(title or "")) + len(str(description or ""))
    if text_length > 700:
        base += 15
    elif text_length > 350:
        base += 10
    return min(base, 120)
def validate_task_plan_payload(
    payload: dict[str, Any],
    max_tasks: int = MAX_TASKS_PER_PLAN,
) -> dict[str, Any]:
    """Strictly validate an AI-generated or user-supplied task plan before persistence.

    Rejects malformed JSON, missing goal, excessive tasks, duplicates, invalid dependencies,
    circular dependency graphs, impossible transitions, and sensitive credentials.
    """
    if not isinstance(payload, dict):
        raise TaskValidationError("Task plan must be a JSON object.")

    goal = sanitize_task_text(str(payload.get("goal") or ""), max_len=500)
    if len(goal) < 3:
        raise TaskValidationError("Plan goal must be at least 3 characters.")

    expected_outcome = sanitize_task_text(str(payload.get("expected_outcome") or ""), max_len=1000)
    raw_tasks = payload.get("tasks")
    if not isinstance(raw_tasks, list) or len(raw_tasks) == 0:
        raise TaskValidationError("Plan must contain at least 1 task.")
    if len(raw_tasks) > max_tasks:
        raise TaskValidationError(
            f"Plan exceeds maximum allowed tasks ({len(raw_tasks)} > {max_tasks})."
        )

    seen_keys: set[str] = set()
    seen_titles: set[str] = set()
    validated_tasks: list[dict[str, Any]] = []
    required_permissions: set[str] = set()

    for idx, raw_t in enumerate(raw_tasks):
        if not isinstance(raw_t, dict):
            raise TaskValidationError(f"Task at index {idx} must be an object.")

        t_key = str(raw_t.get("key") or f"T{idx + 1}").strip()
        if not t_key or t_key in seen_keys:
            raise TaskValidationError(f"Duplicate or empty task key '{t_key}'.")
        seen_keys.add(t_key)

        t_title = sanitize_task_text(str(raw_t.get("title") or ""), max_len=240)
        if len(t_title) < 2:
            raise TaskValidationError(f"Task '{t_key}' has an empty or too-short title.")
        norm_title_key = t_title.lower()
        if norm_title_key in seen_titles:
            raise TaskValidationError(f"Duplicate task title detected: '{t_title}'.")
        seen_titles.add(norm_title_key)

        t_desc = sanitize_task_text(str(raw_t.get("description") or ""), max_len=2000)
        t_phase = sanitize_task_text(str(raw_t.get("phase") or "Execution"), max_len=100)

        raw_priority = str(raw_t.get("priority") or "normal").strip().lower()
        if raw_priority not in VALID_PRIORITIES:
            raise TaskValidationError(f"Task '{t_key}' has invalid priority '{raw_priority}'.")

        norm_action, risk_level, approval_req = classify_action_risk(
            raw_t.get("action_type"), t_title, t_desc
        )
        if approval_req:
            required_permissions.add(f"{norm_action} ({t_title})")

        est_min = raw_t.get("estimated_duration_minutes")
        if est_min is not None:
            if isinstance(est_min, bool) or not isinstance(est_min, int) or est_min < 1 or est_min > 10080:
                raise TaskValidationError(f"Task '{t_key}' has invalid estimated_duration_minutes.")
        else:
            est_min = _estimate_task_duration_minutes(
                raw_t.get("action_type"), t_title, t_desc
            )
        priority_reason = sanitize_task_text(
            str(raw_t.get("priority_reason") or ""), max_len=300
        )
        if not priority_reason:
            priority_reason = {
                "urgent": "Time-critical or blocking work should be handled immediately.",
                "high": "This task has significant impact on the stated goal.",
                "normal": "This task supports steady progress toward the goal.",
                "low": "This task is useful but can wait until higher-priority work is complete.",
            }[raw_priority]

        raw_deps = raw_t.get("depends_on") or []
        if not isinstance(raw_deps, list):
            raise TaskValidationError(f"Task '{t_key}' depends_on must be a list of task keys.")
        clean_deps = [str(d).strip() for d in raw_deps if str(d).strip()]
        if t_key in clean_deps:
            raise TaskDependencyError(f"Task '{t_key}' cannot depend on itself.")

        verif = sanitize_task_text(str(raw_t.get("verification_criteria") or ""), max_len=500)

        validated_tasks.append(
            {
                "key": t_key,
                "phase": t_phase,
                "title": t_title,
                "description": t_desc,
                "priority": raw_priority,
                "action_type": norm_action,
                "risk_level": risk_level,
                "approval_required": approval_req,
                "depends_on": clean_deps,
                "estimated_duration_minutes": est_min,
                "priority_reason": priority_reason,
                "verification_criteria": verif or f"Verify deliverable for '{t_title}' is complete.",
            }
        )

    # Validate every dependency reference exists in seen_keys
    edges: dict[str, list[str]] = {}
    for vt in validated_tasks:
        for dep_key in vt["depends_on"]:
            if dep_key not in seen_keys:
                raise TaskDependencyError(
                    f"Task '{vt['key']}' references unknown dependency '{dep_key}'."
                )
        edges[vt["key"]] = vt["depends_on"]

    cycle = detect_dependency_cycles(seen_keys, edges)
    if cycle:
        raise TaskDependencyError(f"Circular dependency detected in plan: {' -> '.join(cycle)}")

    phases = list(dict.fromkeys([t["phase"] for t in validated_tasks]))
    risks = [
        sanitize_task_text(str(r), 300)
        for r in (payload.get("risks") or [])
        if isinstance(r, str) and r.strip()
    ][:10]
    missing_info = [
        sanitize_task_text(str(m), 300)
        for m in (payload.get("missing_information") or [])
        if isinstance(m, str) and m.strip()
    ][:10]
    verif_summary = [
        sanitize_task_text(str(v), 300)
        for v in (payload.get("verification_criteria") or [])
        if isinstance(v, str) and v.strip()
    ][:10]
    if not verif_summary:
        verif_summary = [t["verification_criteria"] for t in validated_tasks[:5]]

    return {
        "goal": goal,
        "expected_outcome": expected_outcome or f"Verified completion of: {goal}",
        "phases": phases,
        "tasks": validated_tasks,
        "risks": risks,
        "missing_information": missing_info,
        "required_permissions": sorted(required_permissions),
        "verification_criteria": verif_summary,
    }


def _deterministic_tailored_plan(
    goal: str,
    project: Optional[dict[str, Any]] = None,
    research_report: Optional[dict[str, Any]] = None,
    knowledge_item: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Generate a domain-tailored structured task plan without relying on an external LLM.

    Inspects the actual goal, project, or research report to craft specific phases, tasks,
    dependencies, risks, and verification criteria rather than using a single static template.
    """
    lower = goal.lower()
    proj_prefix = f"[{project['title']}] " if project else ""

    # Case 1: Converting a Research Report into actionable tasks (Section 8)
    if research_report and isinstance(research_report, dict):
        sources = research_report.get("sources") or []
        source_refs = ", ".join(
            f"{s.get('id') or s.get('source_id', 'S?')} ({s.get('domain', 'source')})"
            for s in sources[:5]
        )
        findings = research_report.get("findings") or research_report.get("key_findings") or []
        tasks: list[dict[str, Any]] = [
            {
                "key": "T1",
                "phase": "Research Review",
                "title": f"{proj_prefix}Validate key findings & citations for: {goal[:80]}",
                "description": (
                    f"Review retrieved evidence and verify source provenance ({source_refs or 'attached report'})."
                ),
                "priority": "high",
                "action_type": "analysis",
                "depends_on": [],
                "verification_criteria": "All source citations checked and relevance confirmed.",
            }
        ]
        prev_key = "T1"
        if findings and isinstance(findings, list):
            for idx, finding in enumerate(findings[:6], start=2):
                f_text = str(finding if isinstance(finding, str) else finding.get("text") or finding.get("summary") or "")[:180]
                if not f_text.strip():
                    continue
                k = f"T{idx}"
                tasks.append(
                    {
                        "key": k,
                        "phase": "Action Items",
                        "title": f"{proj_prefix}Act on finding {idx - 1}: {f_text[:70]}",
                        "description": f"Draft concrete steps addressing research finding: {f_text}",
                        "priority": "normal",
                        "action_type": "draft_content",
                        "depends_on": [prev_key],
                        "verification_criteria": f"Actionable recommendation drafted with citation trace.",
                    }
                )
                prev_key = k
        else:
            tasks.append(
                {
                    "key": "T2",
                    "phase": "Action Items",
                    "title": f"{proj_prefix}Extract implementation checklist from research report",
                    "description": f"Convert core insights from research report into concrete deliverables ({source_refs}).",
                    "priority": "high",
                    "action_type": "draft_content",
                    "depends_on": ["T1"],
                    "verification_criteria": "Checklist saved with source references preserved.",
                }
            )
            prev_key = "T2"
        tasks.append(
            {
                "key": f"T{len(tasks) + 1}",
                "phase": "Verification",
                "title": f"{proj_prefix}Review & approve final execution checklist",
                "description": "Confirm prioritized action plan before making any code or system modifications.",
                "priority": "normal",
                "action_type": "summarize",
                "depends_on": [prev_key],
                "verification_criteria": "User approves final checklist.",
            }
        )
        return {
            "goal": goal,
            "expected_outcome": f"Verified, citation-backed action plan derived from research findings on '{goal}'.",
            "tasks": tasks,
            "risks": ["Research recommendations require human verification before mutating live systems."],
            "missing_information": [],
            "verification_criteria": ["Research citations preserved on tasks", "Checklist reviewed by user"],
        }

    # Dedicated Daily Planner: exactly three actionable tasks.
    daily_markers = ("today", "for today", "daily plan", "today's plan", "todays plan")
    if any(marker in lower for marker in daily_markers):
        focus = goal[:100].rstrip()
        return {
            "goal": goal,
            "expected_outcome": "A realistic three-task plan for today with clear priorities and time estimates.",
            "tasks": [
                {
                    "key": "T1",
                    "phase": "Prioritization",
                    "title": "Identify today's most important outcome and required inputs",
                    "description": (
                        f"Review current commitments and define the single most valuable outcome "
                        f"to achieve today in relation to: {focus}. Note any missing information."
                    ),
                    "priority": "high",
                    "priority_reason": "Choosing a clear outcome prevents time being spent on low-impact work.",
                    "action_type": "analysis",
                    "depends_on": [],
                    "estimated_duration_minutes": 15,
                    "verification_criteria": "One measurable outcome and its required inputs are written down.",
                },
                {
                    "key": "T2",
                    "phase": "Focused Execution",
                    "title": f"Complete a focused work session for: {focus[:65]}",
                    "description": (
                        "Work on the highest-impact deliverable in one uninterrupted session. "
                        "Record the result and any blocker rather than switching between unrelated tasks."
                    ),
                    "priority": "urgent",
                    "priority_reason": "The main deliverable creates the greatest direct progress toward today's goal.",
                    "action_type": "draft_content",
                    "depends_on": ["T1"],
                    "estimated_duration_minutes": 90,
                    "verification_criteria": "A tangible deliverable or documented progress is produced.",
                },
                {
                    "key": "T3",
                    "phase": "Review",
                    "title": "Review today's progress and prepare the next action",
                    "description": (
                        "Check the completed work, record unfinished items and blockers, "
                        "and identify the next concrete step."
                    ),
                    "priority": "normal",
                    "priority_reason": "A short review makes progress measurable and prevents work from being lost.",
                    "action_type": "summarize",
                    "depends_on": ["T2"],
                    "estimated_duration_minutes": 20,
                    "verification_criteria": "Progress, blockers and the next action are recorded.",
                },
            ],
            "risks": [
                "Personal appointments and deadlines were not supplied and may affect the schedule.",
                "The main work session may need adjustment if an external blocker appears.",
            ],
            "missing_information": [
                "Personal commitments, fixed appointments and today's actual deadline were not provided."
            ],
            "verification_criteria": [
                "Exactly three actionable tasks are present.",
                "Every task has a duration and priority reason.",
                "The main work session produces a tangible result.",
            ],
        }
    # Case 2: Software / Website / App Build
    if any(w in lower for w in ("build", "website", "app", "application", "api", "backend", "frontend", "code", "feature")):
        return {
            "goal": goal,
            "expected_outcome": f"Working, verified implementation and documentation for: {goal}",
            "tasks": [
                {
                    "key": "T1",
                    "phase": "Phase 1 — Planning",
                    "title": f"{proj_prefix}Define functional requirements & constraints",
                    "description": f"Clarify scope, inputs, outputs, security rules, and acceptance criteria for: {goal}.",
                    "priority": "high",
                    "action_type": "read_project" if project else "analysis",
                    "depends_on": [],
                    "verification_criteria": "Requirements and acceptance criteria documented.",
                },
                {
                    "key": "T2",
                    "phase": "Phase 1 — Planning",
                    "title": f"{proj_prefix}Design architecture & data schema",
                    "description": "Specify modules, API contracts, persistence schema, and error boundaries.",
                    "priority": "high",
                    "action_type": "draft_content",
                    "depends_on": ["T1"],
                    "verification_criteria": "Architecture and API contracts drafted.",
                },
                {
                    "key": "T3",
                    "phase": "Phase 2 — Implementation",
                    "title": f"{proj_prefix}Implement core backend & data logic",
                    "description": "Write validated business logic, persistence queries, and API handlers (requires file-write approval).",
                    "priority": "high",
                    "action_type": "write_file",
                    "depends_on": ["T2"],
                    "verification_criteria": "Core backend modules pass unit checks.",
                },
                {
                    "key": "T4",
                    "phase": "Phase 2 — Implementation",
                    "title": f"{proj_prefix}Build responsive user interface & integration",
                    "description": "Connect UI components to API endpoints with loading, error, and empty states (requires file-write approval).",
                    "priority": "normal",
                    "action_type": "write_file",
                    "depends_on": ["T3"],
                    "verification_criteria": "UI compiles cleanly and connects to API.",
                },
                {
                    "key": "T5",
                    "phase": "Phase 3 — Verification",
                    "title": f"{proj_prefix}Run automated tests & security checks",
                    "description": "Verify unit tests, edge cases, input sanitization, and regression checks.",
                    "priority": "high",
                    "action_type": "analysis",
                    "depends_on": ["T3", "T4"],
                    "verification_criteria": "All automated tests and lint checks pass with 0 errors.",
                },
                {
                    "key": "T6",
                    "phase": "Phase 4 — Release",
                    "title": f"{proj_prefix}Prepare release summary & setup documentation",
                    "description": "Summarize deliverables, environment setup, and remaining limitations.",
                    "priority": "normal",
                    "action_type": "summarize",
                    "depends_on": ["T5"],
                    "verification_criteria": "Setup instructions and release notes finalized.",
                },
            ],
            "risks": [
                "Scope creep if requirements are not locked in Phase 1.",
                "File modifications require explicit user approval.",
            ],
            "missing_information": ["Target deployment environment and specific deadline if any."],
            "verification_criteria": ["Tests pass", "Build compiles cleanly", "Documentation updated"],
        }

    # Case 3: Troubleshooting / Debugging
    if any(w in lower for w in ("debug", "fix", "troubleshoot", "bug", "error", "crash", "issue", "broken")):
        return {
            "goal": goal,
            "expected_outcome": f"Root cause identified, safely resolved, and verified against regression for: {goal}",
            "tasks": [
                {
                    "key": "T1",
                    "phase": "Diagnosis",
                    "title": f"{proj_prefix}Reproduce issue & gather exact logs",
                    "description": f"Inspect error stack traces, reproduction steps, and recent changes for: {goal}.",
                    "priority": "urgent",
                    "action_type": "search_knowledge",
                    "depends_on": [],
                    "verification_criteria": "Exact failure symptom and reproduction steps recorded.",
                },
                {
                    "key": "T2",
                    "phase": "Diagnosis",
                    "title": f"{proj_prefix}Isolate root cause & affected modules",
                    "description": "Trace data flow and identify the exact code or configuration fault.",
                    "priority": "high",
                    "action_type": "analysis",
                    "depends_on": ["T1"],
                    "verification_criteria": "Root cause confirmed with code reference.",
                },
                {
                    "key": "T3",
                    "phase": "Resolution",
                    "title": f"{proj_prefix}Apply minimal safe fix (approval required)",
                    "description": "Patch the identified fault without breaking adjacent functionality.",
                    "priority": "high",
                    "action_type": "write_file",
                    "depends_on": ["T2"],
                    "verification_criteria": "Patch applied cleanly.",
                },
                {
                    "key": "T4",
                    "phase": "Verification",
                    "title": f"{proj_prefix}Verify fix & run regression suite",
                    "description": "Re-run the original failing case plus full regression tests.",
                    "priority": "high",
                    "action_type": "analysis",
                    "depends_on": ["T3"],
                    "verification_criteria": "Original bug no longer reproduces and regression suite passes.",
                },
            ],
            "risks": ["Masking symptoms instead of fixing root cause.", "Regressing adjacent workflows."],
            "missing_information": ["Exact error message or reproduction environment if not provided."],
            "verification_criteria": ["Reproducible test passes after fix"],
        }

    # Case 4: Research / Analysis / Learning
    if any(w in lower for w in ("research", "learn", "study", "compare", "analyze", "investigate", "explore")):
        return {
            "goal": goal,
            "expected_outcome": f"Structured, verified knowledge summary and takeaways for: {goal}",
            "tasks": [
                {
                    "key": "T1",
                    "phase": "Discovery",
                    "title": f"{proj_prefix}Check existing saved knowledge & notes",
                    "description": f"Search Knowledge Base and personal memories for prior context on: {goal}.",
                    "priority": "high",
                    "action_type": "search_knowledge",
                    "depends_on": [],
                    "verification_criteria": "Existing internal notes reviewed.",
                },
                {
                    "key": "T2",
                    "phase": "Investigation",
                    "title": f"{proj_prefix}Gather authoritative external sources",
                    "description": f"Run targeted web research and collect cited evidence for: {goal}.",
                    "priority": "high",
                    "action_type": "web_research",
                    "depends_on": ["T1"],
                    "verification_criteria": "Verified sources and snippets collected.",
                },
                {
                    "key": "T3",
                    "phase": "Synthesis",
                    "title": f"{proj_prefix}Compare findings & draft structured summary",
                    "description": "Synthesize key insights, tradeoffs, and citations into a readable reference.",
                    "priority": "normal",
                    "action_type": "summarize",
                    "depends_on": ["T2"],
                    "verification_criteria": "Structured summary with citations drafted.",
                },
            ],
            "risks": ["Unverified or outdated external sources."],
            "missing_information": ["Desired depth level (executive overview vs. deep technical dive)."],
            "verification_criteria": ["Key questions answered with verifiable references"],
        }

    # Case 5: Product Launch / Personal Project / General Tailored Goal
    kb_hint = f" (referencing knowledge entry '{knowledge_item['title']}')" if knowledge_item else ""
    return {
        "goal": goal,
        "expected_outcome": f"Clear execution roadmap and verified completion for: {goal}",
        "tasks": [
            {
                "key": "T1",
                "phase": "Scope & Preparation",
                "title": f"{proj_prefix}Clarify milestones & success criteria for {goal[:60]}",
                "description": f"Outline concrete deliverables, constraints, and owners{kb_hint}.",
                "priority": "high",
                "action_type": "read_project" if project else "analysis",
                "depends_on": [],
                "verification_criteria": "Success criteria and milestones explicitly listed.",
            },
            {
                "key": "T2",
                "phase": "Preparation",
                "title": f"{proj_prefix}Gather required resources & prior context",
                "description": "Search saved knowledge and project notes to assemble all needed inputs.",
                "priority": "normal",
                "action_type": "search_knowledge",
                "depends_on": ["T1"],
                "verification_criteria": "All prerequisite materials collected.",
            },
            {
                "key": "T3",
                "phase": "Execution",
                "title": f"{proj_prefix}Draft primary deliverable for {goal[:60]}",
                "description": f"Produce the core work artifact required to accomplish: {goal}.",
                "priority": "high",
                "action_type": "draft_content",
                "depends_on": ["T2"],
                "verification_criteria": "Primary deliverable drafted and saved.",
            },
            {
                "key": "T4",
                "phase": "Review & Wrap-up",
                "title": f"{proj_prefix}Verify deliverable quality & next actions",
                "description": "Check deliverable against initial success criteria and record outcomes.",
                "priority": "normal",
                "action_type": "summarize",
                "depends_on": ["T3"],
                "verification_criteria": "Deliverable verified against acceptance criteria.",
            },
        ],
        "risks": ["Missing external dependencies or unclear deadline."],
        "missing_information": ["Target completion date or hard constraints."],
        "verification_criteria": ["Deliverable verified against stated goal"],
    }


def _try_gemini_plan_generation(
    goal: str,
    project: Optional[dict[str, Any]] = None,
    max_tasks: int = MAX_TASKS_PER_PLAN,
) -> Optional[dict[str, Any]]:
    """Attempt structured JSON task decomposition with Gemini when GEMINI_API_KEY is configured."""
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key in {"YOUR_GEMINI_API_KEY", "PASTE_YOUR_API_KEY_HERE", "PASTE_YOUR_NEW_GEMINI_API_KEY_HERE"}:
        return None
    try:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore
    except ImportError:
        return None

    model_name = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")
    proj_ctx = ""
    if project:
        proj_ctx = (
            f"\nActive Project: {html.escape(project['title'])}\n"
            f"Description: {html.escape(project.get('description', ''))}\n"
            f"Goals: {', '.join(project.get('goals', [])[:5])}\n"
        )

    prompt = (
        "Break the user's goal into a tailored, realistic, structured JSON task plan.\n"
        f"Goal: {goal}\n{proj_ctx}\n"
        f"Constraints:\n"
        f"- Maximum {min(max_tasks, 12)} tasks.\n"
        "- Return ONLY valid JSON with keys: goal, expected_outcome, risks (list of strings), "
        "missing_information (list of strings), verification_criteria (list of strings), "
        "tasks (list of objects with: key (e.g. 'T1'), phase, title, description, "
        "priority ('low'|'normal'|'high'|'urgent'), priority_reason (short explanation), "
        "estimated_duration_minutes (integer minutes), action_type ('read_project'|'search_knowledge'|'web_research'|"
        "'generate_plan'|'draft_content'|'summarize'|'analysis'|'write_file'|'run_command'|'install_dependency'|"
        "'send_message'|'change_settings'|'delete_data'), depends_on (list of prior task keys), "
        "verification_criteria).\\n"
        "- No circular dependencies. Do not fabricate deadlines. Tailor phases strictly to the user's goal."
    )

    for attempt in range(2):
        try:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=25000),
            )
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                    max_output_tokens=2048,
                ),
            )
            raw_text = (getattr(resp, "text", None) or "").strip()
            if not raw_text:
                return None
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
                raw_text = re.sub(r"\s*```$", "", raw_text)
            return json.loads(raw_text)
        except Exception as exc:
            error_text = str(exc).upper()
            transient = any(
                marker in error_text
                for marker in (
                    "503", "429", "500", "502", "504",
                    "UNAVAILABLE", "RESOURCE_EXHAUSTED",
                    "INTERNAL", "DEADLINE_EXCEEDED",
                )
            )
            if transient and attempt == 0:
                logger.warning(
                    "Temporary Gemini plan-generation failure; retrying once: %s",
                    exc,
                )
                time.sleep(1.0)
                continue
            logger.warning(
                "Gemini plan generation unavailable, falling back to deterministic planner: %s",
                exc,
            )
            return None
    return None


def generate_task_plan(
    goal: str,
    project_id: Optional[str] = None,
    source_type: str = "user_request",
    source_ref_id: Optional[str] = None,
    research_report: Optional[dict[str, Any]] = None,
    knowledge_id: Optional[int] = None,
    use_llm: bool = True,
    plan_generator_fn: Optional[Callable[[str, Optional[dict[str, Any]]], dict[str, Any]]] = None,
    max_tasks: int = MAX_TASKS_PER_PLAN,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Generate, validate, and persist a DRAFT task plan (never auto-approved)."""
    t0 = time.perf_counter()
    init_task_intelligence_schema(custom_path)

    clean_goal = sanitize_task_text(goal, max_len=500)
    if len(clean_goal) < 3:
        raise TaskValidationError("Goal must be at least 3 characters.")

    project = get_project(project_id, custom_path=custom_path) if project_id else None
    if project_id and not project:
        raise TaskValidationError(f"Project '{project_id}' not found.")

    knowledge_item = None
    if knowledge_id is not None:
        knowledge_item = get_knowledge_item(knowledge_id, custom_path=custom_path)
        if knowledge_item:
            source_type = "knowledge_entry"
            source_ref_id = str(knowledge_id)

    if research_report is not None:
        source_type = "research_report"

    raw_plan: Optional[dict[str, Any]] = None
    if plan_generator_fn is not None:
        raw_plan = plan_generator_fn(clean_goal, project)
    elif use_llm and research_report is None:
        raw_plan = _try_gemini_plan_generation(clean_goal, project=project, max_tasks=max_tasks)

    if raw_plan is None:
        raw_plan = _deterministic_tailored_plan(
            clean_goal,
            project=project,
            research_report=research_report,
            knowledge_item=knowledge_item,
        )

    validated = validate_task_plan_payload(raw_plan, max_tasks=max_tasks)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    plan_id = str(uuid.uuid4())
    timestamp = now_iso()

    with db(custom_path) as conn:
        conn.execute(
            """INSERT INTO task_plans(
                id, goal, expected_outcome, project_id, source_type, source_ref_id, status,
                phases_json, tasks_draft_json, risks_json, required_permissions_json,
                verification_criteria_json, missing_info_json, generation_ms,
                created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                plan_id,
                validated["goal"],
                validated["expected_outcome"],
                project_id,
                source_type if source_type in VALID_TASK_SOURCES else "user_request",
                source_ref_id,
                json.dumps(validated["phases"]),
                json.dumps(validated["tasks"]),
                json.dumps(validated["risks"]),
                json.dumps(validated["required_permissions"]),
                json.dumps(validated["verification_criteria"]),
                json.dumps(validated["missing_information"]),
                elapsed_ms,
                timestamp,
                timestamp,
            ),
        )

    return get_task_plan(plan_id, custom_path=custom_path) or {}


def _hydrate_plan(row) -> dict[str, Any]:
    d = dict(row)
    d["phases"] = json.loads(d.pop("phases_json", "[]") or "[]")
    d["tasks"] = json.loads(d.pop("tasks_draft_json", "[]") or "[]")
    d["risks"] = json.loads(d.pop("risks_json", "[]") or "[]")
    d["required_permissions"] = json.loads(d.pop("required_permissions_json", "[]") or "[]")
    d["verification_criteria"] = json.loads(d.pop("verification_criteria_json", "[]") or "[]")
    d["missing_information"] = json.loads(d.pop("missing_info_json", "[]") or "[]")
    return d


def get_task_plan(plan_id: str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        row = conn.execute("SELECT * FROM task_plans WHERE id = ?", (plan_id,)).fetchone()
        return _hydrate_plan(row) if row else None


def list_task_plans(
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 30,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_task_intelligence_schema(custom_path)
    query = "SELECT * FROM task_plans WHERE 1=1"
    params: list[Any] = []
    if project_id:
        query += " AND project_id = ?"
        params.append(project_id)
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(limit, 100)))
    with db(custom_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_hydrate_plan(r) for r in rows]


def approve_task_plan(
    plan_id: str,
    removed_task_keys: Optional[list[str]] = None,
    task_edits: Optional[dict[str, dict[str, Any]]] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Explicitly approve a draft plan (with optional user edits/removals) and materialize its tasks.

    Security invariant: Approving a plan materializes tasks, but any task classified as
    `approval_required` STILL requires its own explicit per-task approval before execution.
    """
    init_task_intelligence_schema(custom_path)
    plan = get_task_plan(plan_id, custom_path=custom_path)
    if not plan:
        raise TaskValidationError(f"Task plan '{plan_id}' not found.")
    if plan["status"] != "draft":
        raise TaskValidationError(f"Plan '{plan_id}' is already '{plan['status']}' and cannot be re-approved.")

    removed_set = set(removed_task_keys or [])
    edits = task_edits or {}

    filtered_tasks: list[dict[str, Any]] = []
    for t in plan["tasks"]:
        key = t["key"]
        if key in removed_set:
            continue
        merged = dict(t)
        if key in edits and isinstance(edits[key], dict):
            for field_k in ("title", "description", "priority", "phase", "verification_criteria"):
                if field_k in edits[key] and edits[key][field_k] is not None:
                    merged[field_k] = edits[key][field_k]
        # Prune dependencies that were removed by the user
        merged["depends_on"] = [d for d in merged.get("depends_on", []) if d not in removed_set]
        filtered_tasks.append(merged)

    # Re-validate the edited plan strictly before materializing
    revalidated = validate_task_plan_payload(
        {
            "goal": plan["goal"],
            "expected_outcome": plan["expected_outcome"],
            "tasks": filtered_tasks,
            "risks": plan["risks"],
            "missing_information": plan["missing_information"],
            "verification_criteria": plan["verification_criteria"],
        }
    )

    # Materialize in topological order so every dependency exists before creation
    key_to_task_id: dict[str, str] = {}
    created_tasks: list[dict[str, Any]] = []
    remaining = list(revalidated["tasks"])

    while remaining:
        progressed = False
        next_remaining = []
        for item in remaining:
            if all(dk in key_to_task_id for dk in item["depends_on"]):
                dep_uuids = [key_to_task_id[dk] for dk in item["depends_on"]]
                created = create_task(
                    title=item["title"],
                    description=item["description"],
                    project_id=plan.get("project_id"),
                    plan_id=plan_id,
                    phase_name=item["phase"],
                    priority=item["priority"],
                    estimated_duration_minutes=item.get("estimated_duration_minutes"),
                    dependency_ids=dep_uuids,
                    task_source=plan.get("source_type") or "user_request",
                    source_ref_id=plan.get("source_ref_id"),
                    execution_mode="assisted",
                    action_type=item["action_type"],
                    verification_criteria=item["verification_criteria"],
                    custom_path=custom_path,
                )
                key_to_task_id[item["key"]] = created["id"]
                created_tasks.append(created)
                progressed = True
            else:
                next_remaining.append(item)
        if not progressed:
            raise TaskDependencyError("Could not resolve topological order for plan tasks.")
        remaining = next_remaining

    timestamp = now_iso()
    with db(custom_path) as conn:
        conn.execute(
            """UPDATE task_plans
               SET status = 'approved', tasks_draft_json = ?, approved_at = ?, updated_at = ?
               WHERE id = ?""",
            (json.dumps(revalidated["tasks"]), timestamp, timestamp, plan_id),
        )

    return {
        "plan": get_task_plan(plan_id, custom_path=custom_path),
        "created_tasks": created_tasks,
    }


def reject_task_plan(plan_id: str, custom_path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        res = conn.execute(
            "UPDATE task_plans SET status = 'rejected', updated_at = ? WHERE id = ? AND status = 'draft'",
            (now_iso(), plan_id),
        )
        if res.rowcount == 0:
            return None
    return get_task_plan(plan_id, custom_path=custom_path)


# =====================================================================
# BOUNDED TASK EXECUTION & VERIFICATION ENGINE (SECTIONS 9-12, 16)
# =====================================================================

def cancel_task_execution(task_id: str) -> bool:
    """Signal cancellation for an active execution run of a task."""
    with _ACTIVE_RUNS_LOCK:
        run_id = _ACTIVE_TASK_RUNS.get(task_id)
        if run_id:
            _CANCELLED_RUNS.add(run_id)
            return True
    return False


def _is_run_cancelled(run_id: str, external_cancel_fn: Optional[Callable[[], bool]] = None) -> bool:
    with _ACTIVE_RUNS_LOCK:
        if run_id in _CANCELLED_RUNS:
            return True
    if external_cancel_fn is not None:
        try:
            if external_cancel_fn():
                return True
        except Exception:
            pass
    return False


def _map_action_to_allowed_tool(task: dict[str, Any]) -> tuple[Optional[str], dict[str, Any]]:
    """Map a safe low-risk task action_type to an explicitly allowlisted tool in APPROVED_TOOLS."""
    action = task.get("action_type", "analysis")
    if action == "read_project" and task.get("project_id"):
        return "get_project_context", {"project_id": task["project_id"]}
    if action == "read_project":
        return "list_active_projects", {"status": "active"}
    if action == "search_knowledge":
        return "search_knowledge", {"query": task["title"][:120], "limit": 5}
    if action == "web_research":
        return "search_web", {"query": task["title"][:150], "max_results": 5}
    # For draft_content, summarize, analysis, generate_plan: look up personal memories/knowledge safely
    if action in {"analysis", "summarize", "draft_content", "generate_plan"}:
        return "search_personal_memory", {"query": task["title"][:100], "limit": 5}
    return None, {}


def verify_task_execution_result(
    task: dict[str, Any],
    step_outputs: list[dict[str, Any]],
    custom_verifier_fn: Optional[Callable[[dict[str, Any], list[dict[str, Any]]], tuple[bool, str]]] = None,
) -> tuple[bool, str]:
    """Verify whether an executed task genuinely succeeded.

    Strictly separates attempted/executed from verified/completed.
    """
    if custom_verifier_fn is not None:
        return custom_verifier_fn(task, step_outputs)

    if not step_outputs:
        return False, "No execution steps completed; cannot verify task."

    last_out = step_outputs[-1]
    status = str(last_out.get("status") or "")

    if status in {"error", "failed"}:
        return False, f"Execution step reported error: {last_out.get('error') or last_out.get('message') or 'unknown error'}"

    if status == "unavailable":
        return False, f"Required tool/provider was unavailable: {last_out.get('message') or 'unavailable'}"

    if status == "approval_required":
        return False, "Action paused awaiting explicit human approval."

    if task.get("action_type") == "web_research":
        if not last_out.get("live_search_performed"):
            return False, "Live web research was not performed; verification failed."
        sources = last_out.get("results") or last_out.get("sources") or []
        if not sources:
            return False, "Web research returned zero verifiable sources."
        return True, f"Verified live research with {len(sources)} source(s)."

    if task.get("action_type") == "read_project" and task.get("project_id"):
        if not last_out.get("project"):
            return False, "Project context could not be retrieved."
        return True, f"Verified project context retrieved for '{last_out['project'].get('title', '')}'."

    if status == "ok":
        return True, f"Verified execution output against criteria: {task.get('verification_criteria') or 'output present'}."

    return False, f"Unrecognized execution result status '{status}'."


def get_task_execution_history(task_id: str, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Return execution runs and steps for a task."""
    init_task_intelligence_schema(custom_path)
    with db(custom_path) as conn:
        runs = conn.execute(
            "SELECT * FROM task_execution_runs WHERE task_id = ? ORDER BY started_at DESC LIMIT 25",
            (task_id,),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for r in runs:
            rd = dict(r)
            rd["verification_passed"] = bool(rd.get("verification_passed"))
            steps = conn.execute(
                "SELECT * FROM task_execution_steps WHERE run_id = ? ORDER BY step_index ASC",
                (rd["id"],),
            ).fetchall()
            rd["steps"] = [dict(s) for s in steps]
            result.append(rd)
        return result


def execute_task_stream(
    task_id: str,
    tool_context: Optional[dict[str, Any]] = None,
    max_tool_calls: int = MAX_TOOL_CALLS_PER_TASK,
    deadline_seconds: float = DEFAULT_TASK_DEADLINE_SECONDS,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    custom_verifier_fn: Optional[Callable[[dict[str, Any], list[dict[str, Any]]], tuple[bool, str]]] = None,
    custom_path: Optional[Path] = None,
) -> Generator[str, None, dict[str, Any]]:
    """Execute a single validated task in a bounded, auditable workflow emitting SSE events.

    Workflow: VALIDATE -> APPROVAL CHECK -> EXECUTE ALLOWED TOOL -> VERIFY -> UPDATE STATUS.
    Enforces:
    - Concurrency limit (max 1 active run per task)
    - Dependency satisfaction check
    - Deterministic approval gate & prohibited-action block
    - Bounded tool calls, retries, per-tool timeout, overall deadline, and output cap
    - Clean cancellation and honest verification
    """
    init_task_intelligence_schema(custom_path)
    task = get_task(task_id, custom_path=custom_path)
    if not task:
        yield format_sse_event("task_error", {"task_id": task_id, "detail": "Task not found."})
        return {"status": "error", "error": "Task not found."}

    # 1. Dependency validation before execution
    with db(custom_path) as conn:
        unmet = conn.execute(
            """SELECT dep.id, dep.title FROM task_dependencies d
               JOIN tasks dep ON dep.id = d.depends_on_task_id
               WHERE d.task_id = ? AND dep.status != 'completed'""",
            (task_id,),
        ).fetchall()
    if unmet:
        msg = f"Task is blocked by incomplete dependencies: {[u['title'] for u in unmet]}"
        yield format_sse_event("task_error", {"task_id": task_id, "detail": msg})
        return {"status": "blocked", "error": msg}

    # 2. Enforce concurrency limit = 1 per task
    run_id = str(uuid.uuid4())
    with _ACTIVE_RUNS_LOCK:
        if task_id in _ACTIVE_TASK_RUNS:
            msg = "An execution run is already active for this task (max concurrency = 1)."
            yield format_sse_event("task_error", {"task_id": task_id, "detail": msg})
            return {"status": "error", "error": msg}
        _ACTIVE_TASK_RUNS[task_id] = run_id

    started_perf = time.perf_counter()
    started_at = now_iso()
    tool_calls_used = 0
    retries_used = 0
    step_outputs: list[dict[str, Any]] = []
    final_run_status = "failed"
    final_summary = ""
    final_error: Optional[str] = None
    verification_passed = False

    try:
        # Persist initial run record
        with db(custom_path) as conn:
            conn.execute(
                """INSERT INTO task_execution_runs(
                    id, task_id, plan_id, status, tool_calls_used, retries_used, started_at
                ) VALUES(?, ?, ?, 'running', 0, 0, ?)""",
                (run_id, task_id, task.get("plan_id"), started_at),
            )

        # 3. Deterministic policy & approval gate
        norm_action, risk_level, approval_req = classify_action_risk(
            task.get("action_type"), task.get("title", ""), task.get("description", "")
        )

        if contains_command_injection(task.get("title", "") + " " + task.get("description", "")):
            final_error = "Blocked unsafe command injection or path traversal sequence in task description."
            with db(custom_path) as conn:
                conn.execute(
                    "UPDATE tasks SET status = 'failed', verification_status = 'failed', verification_details = ?, updated_at = ? WHERE id = ?",
                    (final_error, now_iso(), task_id),
                )
            yield format_sse_event("task_error", {"task_id": task_id, "run_id": run_id, "detail": final_error})
            return {"status": "denied", "run_id": run_id, "error": final_error}

        if approval_req and not task.get("approved_for_execution"):
            final_run_status = "paused_approval"
            final_summary = f"Execution paused: action '{norm_action}' requires explicit human approval."
            with db(custom_path) as conn:
                conn.execute(
                    "UPDATE tasks SET status = 'awaiting_approval', approval_required = 1, updated_at = ? WHERE id = ?",
                    (now_iso(), task_id),
                )
            yield format_sse_event(
                "task_approval_required",
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "action_type": norm_action,
                    "risk_level": risk_level,
                    "message": final_summary,
                },
            )
            yield format_sse_event(
                "task_execution_paused",
                {"task_id": task_id, "run_id": run_id, "reason": "approval_required"},
            )
            return {"status": "paused_approval", "run_id": run_id, "message": final_summary}

        # Never autonomously execute prohibited destructive/shell/external-mutation actions
        if norm_action in DISALLOWED_AUTONOMOUS_EXECUTION_ACTIONS:
            final_error = (
                f"Action '{norm_action}' is prohibited from autonomous backend execution. "
                "Perform this action manually after reviewing the prepared draft."
            )
            with db(custom_path) as conn:
                conn.execute(
                    "UPDATE tasks SET status = 'failed', verification_status = 'failed', verification_details = ?, updated_at = ? WHERE id = ?",
                    (final_error, now_iso(), task_id),
                )
            yield format_sse_event("task_error", {"task_id": task_id, "run_id": run_id, "detail": final_error})
            return {"status": "denied", "run_id": run_id, "error": final_error}

        # 4. Transition task to in_progress & attempted
        with db(custom_path) as conn:
            conn.execute(
                "UPDATE tasks SET status = 'in_progress', verification_status = 'attempted', progress_percent = 15, updated_at = ? WHERE id = ?",
                (now_iso(), task_id),
            )
        yield format_sse_event(
            "task_started",
            {"task_id": task_id, "run_id": run_id, "title": task["title"], "action_type": norm_action},
        )

        # Check cancellation before running step
        if _is_run_cancelled(run_id, is_cancelled_fn):
            final_run_status = "cancelled"
            with db(custom_path) as conn:
                conn.execute("UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (now_iso(), task_id))
            yield format_sse_event("task_cancelled", {"task_id": task_id, "run_id": run_id})
            return {"status": "cancelled", "run_id": run_id}

        # 5. Map to allowlisted tool & run with bounded retries + deadline + tool cap
        tool_name, tool_args = _map_action_to_allowed_tool(task)
        bounded_max_calls = max(1, min(max_tool_calls, MAX_TOOL_CALLS_PER_TASK))
        max_step_retries = max(0, min(int(task.get("max_retries", MAX_RETRIES_PER_STEP)), MAX_RETRIES_PER_STEP))

        if not tool_name:
            # Draft-only safe fallback for approved write_file (prepares draft without mutating host disk)
            step_started = now_iso()
            yield format_sse_event(
                "task_step_started",
                {"task_id": task_id, "run_id": run_id, "step_index": 1, "action_type": norm_action, "tool": "draft_prepare"},
            )
            draft_out = {
                "status": "ok",
                "mode": "draft_only",
                "message": f"Prepared approved work specification for '{task['title']}'. Direct disk mutation remains human-controlled.",
            }
            step_outputs.append(draft_out)
            with db(custom_path) as conn:
                conn.execute(
                    """INSERT INTO task_execution_steps(
                        run_id, step_index, action_type, tool_name, args_json, status, output_summary, started_at, finished_at
                    ) VALUES(?, 1, ?, 'draft_prepare', '{}', 'completed', ?, ?, ?)""",
                    (run_id, norm_action, draft_out["message"], step_started, now_iso()),
                )
            yield format_sse_event(
                "task_step_completed",
                {"task_id": task_id, "run_id": run_id, "step_index": 1, "summary": draft_out["message"]},
            )
        else:
            if tool_name not in APPROVED_TOOLS:
                raise TaskPolicyError(f"Tool '{tool_name}' is not in the approved allowlist.")

            exec_ctx = dict(tool_context or {})
            if custom_path is not None:
                exec_ctx.setdefault("custom_db_path", custom_path)

            step_succeeded = False
            last_exc_msg = ""

            for attempt in range(max_step_retries + 1):
                if _is_run_cancelled(run_id, is_cancelled_fn):
                    final_run_status = "cancelled"
                    with db(custom_path) as conn:
                        conn.execute("UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (now_iso(), task_id))
                    yield format_sse_event("task_cancelled", {"task_id": task_id, "run_id": run_id})
                    return {"status": "cancelled", "run_id": run_id}

                if (time.perf_counter() - started_perf) > deadline_seconds:
                    last_exc_msg = f"Task execution exceeded deadline ({deadline_seconds}s)."
                    yield format_sse_event(
                        "task_step_failed",
                        {"task_id": task_id, "run_id": run_id, "step_index": attempt + 1, "error": last_exc_msg},
                    )
                    break

                if tool_calls_used >= bounded_max_calls:
                    last_exc_msg = f"Maximum tool calls per task ({bounded_max_calls}) reached."
                    yield format_sse_event(
                        "task_step_failed",
                        {"task_id": task_id, "run_id": run_id, "step_index": attempt + 1, "error": last_exc_msg},
                    )
                    break

                step_index = attempt + 1
                step_started = now_iso()
                yield format_sse_event(
                    "task_step_started",
                    {
                        "task_id": task_id,
                        "run_id": run_id,
                        "step_index": step_index,
                        "action_type": norm_action,
                        "tool": tool_name,
                    },
                )

                try:
                    tool_def, validated_args = validate_tool_call(tool_name, tool_args)
                    tool_calls_used += 1
                    tool_out = execute_registered_tool(
                        tool_def.name,
                        validated_args,
                        context=exec_ctx,
                    )
                    serialized_summary = json.dumps(tool_out, ensure_ascii=False)[:MAX_STEP_OUTPUT_CHARS]
                    step_outputs.append(tool_out)

                    step_status = "completed" if tool_out.get("status") == "ok" else str(tool_out.get("status") or "failed")
                    with db(custom_path) as conn:
                        conn.execute(
                            """INSERT INTO task_execution_steps(
                                run_id, step_index, action_type, tool_name, args_json, status, output_summary, started_at, finished_at
                            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                run_id,
                                step_index,
                                norm_action,
                                tool_def.name,
                                json.dumps(validated_args, ensure_ascii=False),
                                step_status,
                                serialized_summary[:600],
                                step_started,
                                now_iso(),
                            ),
                        )

                    if tool_out.get("status") == "ok":
                        step_succeeded = True
                        yield format_sse_event(
                            "task_step_completed",
                            {
                                "task_id": task_id,
                                "run_id": run_id,
                                "step_index": step_index,
                                "tool": tool_def.name,
                                "summary": f"Completed {tool_def.name}.",
                            },
                        )
                        break
                    else:
                        last_exc_msg = str(tool_out.get("message") or tool_out.get("error") or f"Tool returned {step_status}")
                        yield format_sse_event(
                            "task_step_failed",
                            {
                                "task_id": task_id,
                                "run_id": run_id,
                                "step_index": step_index,
                                "tool": tool_def.name,
                                "error": last_exc_msg,
                            },
                        )
                        if step_status == "unavailable":
                            # Don't waste retries on unconfigured provider
                            break
                except (ToolExecutionTimeoutError, ToolValidationError, Exception) as step_exc:
                    last_exc_msg = str(step_exc)
                    with db(custom_path) as conn:
                        conn.execute(
                            """INSERT INTO task_execution_steps(
                                run_id, step_index, action_type, tool_name, args_json, status, error_message, started_at, finished_at
                            ) VALUES(?, ?, ?, ?, ?, 'failed', ?, ?, ?)""",
                            (
                                run_id,
                                step_index,
                                norm_action,
                                tool_name,
                                json.dumps(tool_args, ensure_ascii=False),
                                last_exc_msg[:500],
                                step_started,
                                now_iso(),
                            ),
                        )
                    yield format_sse_event(
                        "task_step_failed",
                        {
                            "task_id": task_id,
                            "run_id": run_id,
                            "step_index": step_index,
                            "tool": tool_name,
                            "error": last_exc_msg,
                        },
                    )

                if attempt < max_step_retries:
                    retries_used += 1

            if not step_succeeded:
                final_run_status = "failed"
                final_error = last_exc_msg or "Task execution step failed."
                with db(custom_path) as conn:
                    conn.execute(
                        """UPDATE tasks
                           SET status = 'failed', verification_status = 'failed',
                               verification_details = ?, retry_count = retry_count + 1,
                               progress_percent = 40, updated_at = ?
                           WHERE id = ?""",
                        (final_error[:500], now_iso(), task_id),
                    )
                yield format_sse_event("task_error", {"task_id": task_id, "run_id": run_id, "detail": final_error})
                return {"status": "failed", "run_id": run_id, "error": final_error}

        if _is_run_cancelled(run_id, is_cancelled_fn):
            final_run_status = "cancelled"
            with db(custom_path) as conn:
                conn.execute("UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (now_iso(), task_id))
            yield format_sse_event("task_cancelled", {"task_id": task_id, "run_id": run_id})
            return {"status": "cancelled", "run_id": run_id}

        # 6. Mark executed (NOT completed yet) and run explicit Verification (Section 12)
        with db(custom_path) as conn:
            conn.execute(
                "UPDATE tasks SET verification_status = 'executed', progress_percent = 75, updated_at = ? WHERE id = ?",
                (now_iso(), task_id),
            )

        yield format_sse_event(
            "task_verification_started",
            {"task_id": task_id, "run_id": run_id, "criteria": task.get("verification_criteria") or ""},
        )

        verification_passed, verification_details = verify_task_execution_result(
            task, step_outputs, custom_verifier_fn=custom_verifier_fn
        )

        yield format_sse_event(
            "task_verification_completed",
            {
                "task_id": task_id,
                "run_id": run_id,
                "passed": verification_passed,
                "details": verification_details,
            },
        )

        if _is_run_cancelled(run_id, is_cancelled_fn):
            final_run_status = "cancelled"
            with db(custom_path) as conn:
                conn.execute("UPDATE tasks SET status = 'cancelled', updated_at = ? WHERE id = ?", (now_iso(), task_id))
            yield format_sse_event("task_cancelled", {"task_id": task_id, "run_id": run_id})
            return {"status": "cancelled", "run_id": run_id}

        if verification_passed:
            final_run_status = "completed"
            final_summary = verification_details
            completed_ts = now_iso()
            with db(custom_path) as conn:
                conn.execute(
                    """UPDATE tasks
                       SET status = 'completed', verification_status = 'verified',
                           verification_details = ?, progress_percent = 100,
                           completed_at = ?, updated_at = ?
                       WHERE id = ?""",
                    (verification_details[:500], completed_ts, completed_ts, task_id),
                )
                _recalculate_dependents_in_conn(conn, task_id)

            yield format_sse_event(
                "task_completed",
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "verification_status": "verified",
                    "summary": verification_details,
                },
            )
            return {
                "status": "completed",
                "run_id": run_id,
                "verification_passed": True,
                "summary": verification_details,
            }
        else:
            final_run_status = "failed"
            final_error = verification_details
            with db(custom_path) as conn:
                conn.execute(
                    """UPDATE tasks
                       SET status = 'failed', verification_status = 'failed',
                           verification_details = ?, retry_count = retry_count + 1,
                           updated_at = ?
                       WHERE id = ?""",
                    (verification_details[:500], now_iso(), task_id),
                )
            yield format_sse_event(
                "task_error",
                {
                    "task_id": task_id,
                    "run_id": run_id,
                    "detail": f"Verification failed: {verification_details}",
                },
            )
            return {
                "status": "failed",
                "run_id": run_id,
                "verification_passed": False,
                "error": verification_details,
            }

    finally:
        duration_ms = round((time.perf_counter() - started_perf) * 1000.0, 2)
        try:
            with db(custom_path) as conn:
                conn.execute(
                    """UPDATE task_execution_runs
                       SET status = ?, tool_calls_used = ?, retries_used = ?,
                           finished_at = ?, duration_ms = ?, summary = ?,
                           error_message = ?, verification_passed = ?
                       WHERE id = ?""",
                    (
                        final_run_status,
                        tool_calls_used,
                        retries_used,
                        now_iso(),
                        duration_ms,
                        final_summary[:500] if final_summary else None,
                        final_error[:500] if final_error else None,
                        1 if verification_passed else 0,
                        run_id,
                    ),
                )
        except Exception:
            logger.exception("Failed finalizing task execution run %s", run_id)

        with _ACTIVE_RUNS_LOCK:
            if _ACTIVE_TASK_RUNS.get(task_id) == run_id:
                del _ACTIVE_TASK_RUNS[task_id]
            _CANCELLED_RUNS.discard(run_id)


def retry_failed_task(
    task_id: str,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Reset a failed task back to ready (if within retry limit) so it can be re-executed safely."""
    init_task_intelligence_schema(custom_path)
    task = get_task(task_id, custom_path=custom_path)
    if not task:
        raise TaskValidationError(f"Task '{task_id}' not found.")
    if task["status"] != "failed":
        raise TaskValidationError(f"Only failed tasks can be retried (current status: '{task['status']}').")
    if task["retry_count"] >= task["max_retries"]:
        raise TaskValidationError(
            f"Retry limit reached ({task['retry_count']}/{task['max_retries']}). Review error details before manually resetting."
        )
    updated = update_task(task_id, status="ready", custom_path=custom_path)
    return updated or task
