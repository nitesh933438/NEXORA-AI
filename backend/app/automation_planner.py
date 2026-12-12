"""Phase 27 — NEXORA Intelligent Task Planner, Parameter-Bound Approval Engine & Bounded Execution Engine.

Security & Reliability Architecture:
- Structured plan decomposition only: AI/rule planner outputs validated typed PlanStep dicts against
  explicit allowlists (NEVER executable Python/PowerShell/shell code).
- Missing parameter detection & interactive clarification workflow (`needs_clarification`).
- Persistent SQLite cryptographic server-side consent engine (`automation_approvals`) binding
  approvals to canonical SHA-256 `params_hash`, bounded TTL, least-privilege actor scopes, single-use
  atomic `BEGIN IMMEDIATE` consumption (replay impossible), and full security audit logging.
- Never trusts a client-side approval boolean as authorization.
- Bounded execution engine enforcing acyclic DAG validation, per-step timeouts, bounded retries,
  hard iteration cap, idempotency keys, SQLite step progress logs, and cooperative mid-run cancellation.
"""

from __future__ import annotations

import concurrent.futures
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

try:
    from fastapi import HTTPException
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

try:
    from .ai_provider import get_ai_provider
    from .database import DB_PATH, get_db_connection
    from .db_backup import verify_sqlite_integrity
    from .proactive_intelligence import create_in_app_notification, generate_daily_briefing
    from .security.auth import PermissionScope, record_security_audit_event
    from .security.path_guard import BLOCKED_EXECUTABLE_EXTENSIONS, resolve_confined_path
    from .services.agent_client import (
        ALLOWED_WORKSPACE_TEXT_EXTENSIONS,
        DEFAULT_MAX_WORKSPACE_FILE_BYTES,
        windows_agent_manager,
    )
    from .task_intelligence import create_task, detect_dependency_cycles
except ImportError:
    from backend.app.ai_provider import get_ai_provider
    from backend.app.database import DB_PATH, get_db_connection
    from backend.app.db_backup import verify_sqlite_integrity
    from backend.app.proactive_intelligence import create_in_app_notification, generate_daily_briefing
    from backend.app.security.auth import PermissionScope, record_security_audit_event
    from backend.app.security.path_guard import BLOCKED_EXECUTABLE_EXTENSIONS, resolve_confined_path
    from backend.app.services.agent_client import (
        ALLOWED_WORKSPACE_TEXT_EXTENSIONS,
        DEFAULT_MAX_WORKSPACE_FILE_BYTES,
        windows_agent_manager,
    )
    from backend.app.task_intelligence import create_task, detect_dependency_cycles

logger = logging.getLogger("nexora.automation_planner")

# Hard execution & planning safety caps (loop/recursion prevention)
MAX_PLAN_STEPS = 8
MAX_STEP_RETRIES = 2
MAX_TOTAL_STEP_ATTEMPTS_PER_RUN = 16
MAX_STEP_TIMEOUT_SECONDS = 15.0
DEFAULT_STEP_TIMEOUT_SECONDS = 6.0
DEFAULT_APPROVAL_TTL_SECONDS = 300.0
MIN_APPROVAL_TTL_SECONDS = 0.05
MAX_APPROVAL_TTL_SECONDS = 1800.0

VALID_PLAN_STATUSES: frozenset[str] = frozenset(
    {
        "needs_clarification",
        "awaiting_approval",
        "approved",
        "ready",
        "running",
        "completed",
        "failed",
        "cancelled",
    }
)

VALID_APPROVAL_STATUSES: frozenset[str] = frozenset(
    {"pending", "approved", "rejected", "cancelled", "expired", "consumed"}
)

# Forbidden step/action names that must always be rejected
FORBIDDEN_PLAN_STEP_TYPES: frozenset[str] = frozenset(
    {
        "run_shell",
        "execute_shell",
        "execute_powershell",
        "powershell",
        "pwsh",
        "cmd",
        "cmd.exe",
        "bash",
        "sh",
        "delete_file",
        "rm_rf",
        "format_disk",
        "modify_registry",
        "kill_process",
        "eval_code",
        "exec_code",
    }
)

_UNSAFE_PARAM_RE = re.compile(
    r"(?:\b(?:powershell(?:\.exe)?|pwsh(?:\.exe)?|cmd\.exe|cmd\s+/c|/bin/(?:sh|bash|zsh)|"
    r"bash\s+-c|sh\s+-c|rm\s+-rf|rmdir\s+/s|del\s+/f|regedit|certutil|bitsadmin|mshta|"
    r"rundll32|wscript|cscript|invoke-expression|iex\s*\(|os\.system|subprocess\.)\b|"
    r"<\s*script\b|javascript:|&&|\|\||`[^`]+`|\$\([^)]+\)|[\x00])",
    re.IGNORECASE,
)

# Catalog of allowlisted structured automation steps
STEP_TYPE_CATALOG: dict[str, dict[str, Any]] = {
    "daily_briefing": {
        "platform": "backend",
        "label": "Generate Daily Briefing",
        "description": "Synthesize priorities, pending tasks, and project status.",
        "requires_approval": False,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": [],
    },
    "system_health_check": {
        "platform": "backend",
        "label": "System & Integrity Check",
        "description": "Verify database integrity, agent connectivity, and runtime status.",
        "requires_approval": False,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": [],
    },
    "task_followup": {
        "platform": "backend",
        "label": "Audit Open Tasks",
        "description": "Review open tasks, priorities, and pending deadlines.",
        "requires_approval": False,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": [],
    },
    "memory_digest": {
        "platform": "backend",
        "label": "Summarize Recent Memory",
        "description": "Compute structured counts and recent context summary.",
        "requires_approval": False,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": [],
    },
    "task_create": {
        "platform": "backend",
        "label": "Create Tracked Task",
        "description": "Create a persistent priority task in NEXORA Task Intelligence.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": ["title"],
    },
    "windows_system_info": {
        "platform": "windows",
        "label": "Inspect Windows System Info",
        "description": "Read sanitized OS version, CPU, and RAM metadata from Desktop Agent.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": [],
    },
    "windows_list_windows": {
        "platform": "windows",
        "label": "List Open Desktop Windows",
        "description": "Enumerate visible sanitized window titles via Windows Desktop Agent.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": [],
    },
    "windows_workspace_list": {
        "platform": "windows",
        "label": "List Confined Workspace Files",
        "description": "Inspect files inside the approved NEXORA workspace folder.",
        "requires_approval": False,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": [],
    },
    "windows_workspace_write": {
        "platform": "windows",
        "label": "Write Confined Workspace Note",
        "description": "Create or update a safe text/markdown file strictly inside NEXORA_WORKSPACE_ROOT.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": ["path", "content"],
    },
    "windows_launch_app": {
        "platform": "windows",
        "label": "Launch Allowlisted Windows App",
        "description": "Launch a statically allowlisted desktop app without shell or user CLI args.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": ["app_id"],
    },
    "windows_focus_window": {
        "platform": "windows",
        "label": "Focus Allowlisted App Window",
        "description": "Bring an allowlisted application window to the foreground on Windows.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": ["app_id"],
    },
    "windows_notify": {
        "platform": "windows",
        "label": "Send Windows Desktop Notification",
        "description": "Display a validated plaintext notification banner via Windows Desktop Agent.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.SENSITIVE_DEVICE_OPS],
        "required_params": ["title", "message"],
    },
    "android_notify": {
        "platform": "android",
        "label": "Send Companion Notification",
        "description": "Dispatch an in-app companion alert notification for paired Android clients.",
        "requires_approval": True,
        "required_scopes": [PermissionScope.APP_OPERATIONS],
        "required_params": ["title", "message"],
    },
}

ALLOWLISTED_APP_IDS: tuple[str, ...] = (
    "notepad",
    "calculator",
    "mspaint",
    "vscode",
    "python_version_check",
)

# Cooperative cancellation events & active run locks
_PLAN_RUNTIME_LOCK = threading.RLock()
_ACTIVE_PLAN_RUN_CANCEL_EVENTS: dict[str, threading.Event] = {}
_ACTIVE_PLAN_RUN_BY_PLAN_ID: dict[str, str] = {}

# Optional executor hook for isolated tests
_CUSTOM_STEP_DISPATCHER: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None


def set_custom_step_dispatcher(fn: Optional[Callable[[dict[str, Any]], dict[str, Any]]]) -> None:
    """Test hook for deterministic step timeout/failure/retry verification."""
    global _CUSTOM_STEP_DISPATCHER
    _CUSTOM_STEP_DISPATCHER = fn


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def compute_canonical_params_hash(subject_type: str, canonical_payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest binding an approval to exact subject & canonical payload."""
    envelope = {
        "subject_type": str(subject_type).strip(),
        "payload": canonical_payload,
    }
    encoded = json.dumps(envelope, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _hash_approval_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# =====================================================================
# SCHEMA INITIALIZATION
# =====================================================================


def init_automation_planner_schema(custom_path: Optional[Path] = None) -> None:
    """Initialize SQLite tables for structured plans, server-side approvals, and execution runs."""
    with get_db_connection(custom_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_approvals (
                approval_id TEXT PRIMARY KEY,
                subject_type TEXT NOT NULL,
                subject_id TEXT NOT NULL,
                action_summary TEXT NOT NULL,
                canonical_payload_json TEXT NOT NULL,
                params_hash TEXT NOT NULL,
                required_scopes_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','approved','rejected','cancelled','expired','consumed')),
                approval_token_hash TEXT,
                requested_by TEXT NOT NULL,
                decided_by TEXT,
                consumed_by TEXT,
                execution_count INTEGER NOT NULL DEFAULT 0,
                created_at_utc TEXT NOT NULL,
                expires_at_epoch REAL NOT NULL,
                expires_at_utc TEXT NOT NULL,
                decided_at_utc TEXT,
                consumed_at_utc TEXT,
                decision_reason TEXT
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_automation_approvals_subject
            ON automation_approvals(subject_type, subject_id, status);
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_plans (
                plan_id TEXT PRIMARY KEY,
                goal TEXT NOT NULL,
                summary TEXT NOT NULL,
                detected_language TEXT NOT NULL DEFAULT 'en',
                status TEXT NOT NULL DEFAULT 'ready',
                steps_json TEXT NOT NULL DEFAULT '[]',
                clarification_questions_json TEXT NOT NULL DEFAULT '[]',
                clarifications_json TEXT NOT NULL DEFAULT '{}',
                required_permissions_json TEXT NOT NULL DEFAULT '[]',
                requires_approval INTEGER NOT NULL DEFAULT 0,
                approval_id TEXT,
                params_hash TEXT,
                planner_source TEXT NOT NULL DEFAULT 'deterministic',
                created_by TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            );
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_plan_runs (
                plan_run_id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                approval_id TEXT,
                idempotency_key TEXT,
                triggered_by TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                total_steps INTEGER NOT NULL DEFAULT 0,
                completed_steps INTEGER NOT NULL DEFAULT 0,
                current_step_id TEXT,
                output_summary TEXT,
                error_message TEXT,
                started_at_utc TEXT NOT NULL,
                finished_at_utc TEXT,
                duration_ms INTEGER,
                UNIQUE(plan_id, idempotency_key)
            );
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_step_executions (
                step_exec_id TEXT PRIMARY KEY,
                plan_run_id TEXT NOT NULL,
                plan_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                step_order INTEGER NOT NULL,
                step_type TEXT NOT NULL,
                target_platform TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                output_summary TEXT,
                output_details_json TEXT,
                error_message TEXT,
                started_at_utc TEXT,
                finished_at_utc TEXT,
                duration_ms INTEGER
            );
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_automation_step_exec_run
            ON automation_step_executions(plan_run_id, step_order ASC);
            """
        )
        conn.commit()


def recover_stale_plan_runs(custom_path: Optional[Path] = None) -> int:
    """On startup, mark any interrupted plan runs as failed."""
    init_automation_planner_schema(custom_path)
    now_iso = _now_iso()
    with get_db_connection(custom_path) as conn:
        cur = conn.execute(
            """
            UPDATE automation_plan_runs
            SET status = 'failed',
                finished_at_utc = ?,
                error_message = 'Interrupted: server restarted while plan run was in progress.'
            WHERE status = 'running';
            """,
            (now_iso,),
        )
        conn.execute(
            """
            UPDATE automation_step_executions
            SET status = 'failed',
                finished_at_utc = ?,
                error_message = 'Interrupted by server restart.'
            WHERE status = 'running';
            """,
            (now_iso,),
        )
        conn.commit()
        return int(cur.rowcount or 0)


# =====================================================================
# PARAMETER & DAG VALIDATION
# =====================================================================


def _assert_safe_string(value: Any, *, field_name: str, max_len: int = 500, allow_empty: bool = False) -> str:
    if value is None:
        if allow_empty:
            return ""
        raise HTTPException(status_code=400, detail=f"Parameter '{field_name}' is required.")
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"Parameter '{field_name}' must be a string.")
    clean = value.strip()
    if not clean and not allow_empty:
        raise HTTPException(status_code=400, detail=f"Parameter '{field_name}' cannot be empty.")
    if len(clean) > max_len:
        raise HTTPException(status_code=400, detail=f"Parameter '{field_name}' exceeds max length ({max_len}).")
    if _UNSAFE_PARAM_RE.search(clean):
        raise HTTPException(
            status_code=403,
            detail=f"Blocked unsafe shell/script metacharacters or forbidden command in '{field_name}'.",
        )
    return clean


def validate_and_canonicalize_step(
    raw_step: dict[str, Any],
    *,
    index: int = 0,
    workspace_root_override: Optional[Path] = None,
) -> dict[str, Any]:
    """Validate a single structured PlanStep against STEP_TYPE_CATALOG without any shell execution."""
    if not isinstance(raw_step, dict):
        raise HTTPException(status_code=400, detail=f"Step {index + 1} must be an object.")

    step_type = str(raw_step.get("step_type") or "").strip().lower()
    if not step_type:
        raise HTTPException(status_code=400, detail=f"Step {index + 1} is missing step_type.")
    if step_type in FORBIDDEN_PLAN_STEP_TYPES or "powershell" in step_type or "shell" in step_type:
        raise HTTPException(
            status_code=403,
            detail=f"Step type '{step_type}' is strictly forbidden by NEXORA security policy.",
        )
    if step_type not in STEP_TYPE_CATALOG:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported step_type '{step_type}'. Allowed: {sorted(STEP_TYPE_CATALOG.keys())}",
        )

    spec = STEP_TYPE_CATALOG[step_type]
    raw_step_id = str(raw_step.get("step_id") or f"step_{index + 1}").strip()
    if not re.match(r"^[A-Za-z0-9_-]{2,48}$", raw_step_id):
        raise HTTPException(status_code=400, detail=f"Invalid step_id '{raw_step_id}'.")

    title = _assert_safe_string(
        raw_step.get("title") or spec["label"],
        field_name="title",
        max_len=140,
    )
    raw_params = raw_step.get("params") if isinstance(raw_step.get("params"), dict) else {}
    canonical_params: dict[str, Any] = {}

    if step_type in {"daily_briefing", "system_health_check", "task_followup", "memory_digest", "windows_system_info"}:
        canonical_params = {}
    elif step_type == "windows_list_windows":
        limit = max(1, min(int(raw_params.get("limit") or 20), 50))
        canonical_params = {"limit": limit}
    elif step_type == "windows_workspace_list":
        subdir = _assert_safe_string(
            raw_params.get("subdirectory") or "",
            field_name="subdirectory",
            max_len=120,
            allow_empty=True,
        )
        canonical_params = {"subdirectory": subdir}
    elif step_type == "task_create":
        t_title = _assert_safe_string(raw_params.get("title"), field_name="title", max_len=180)
        t_prio = str(raw_params.get("priority") or "medium").strip().lower()
        if t_prio not in {"low", "medium", "high", "urgent"}:
            t_prio = "medium"
        t_due = _assert_safe_string(raw_params.get("due_date") or "", field_name="due_date", max_len=40, allow_empty=True)
        canonical_params = {"title": t_title, "priority": t_prio}
        if t_due:
            canonical_params["due_date"] = t_due
    elif step_type == "windows_workspace_write":
        rel_path = _assert_safe_string(
            raw_params.get("path") or raw_params.get("relative_path"),
            field_name="path",
            max_len=180,
        )
        content = raw_params.get("content")
        if content is None or not isinstance(content, str) or not content.strip():
            raise HTTPException(status_code=400, detail="Workspace write step requires non-empty text 'content'.")
        if "\x00" in content:
            raise HTTPException(status_code=403, detail="Null bytes forbidden in workspace file content.")
        if len(content.encode("utf-8")) > DEFAULT_MAX_WORKSPACE_FILE_BYTES:
            raise HTTPException(status_code=413, detail="Workspace file content exceeds size limit.")
        ws_root = workspace_root_override or windows_agent_manager.get_workspace_root()
        try:
            resolved = resolve_confined_path(
                ws_root,
                rel_path,
                allow_symlinks=False,
                allowed_extensions=ALLOWED_WORKSPACE_TEXT_EXTENSIONS,
                blocked_extensions=BLOCKED_EXECUTABLE_EXTENSIONS,
                must_exist=False,
                allow_directories=False,
            )
        except Exception as exc:
            raise HTTPException(status_code=403, detail=f"Path security violation: {exc}") from exc
        canonical_params = {
            "path": resolved.relative_to(ws_root).as_posix(),
            "content": content,
        }
    elif step_type in {"windows_launch_app", "windows_focus_window"}:
        if raw_params.get("raw_command") or raw_params.get("command") or raw_params.get("executable") or raw_params.get("args"):
            raise HTTPException(status_code=403, detail="Arbitrary commands and custom CLI arguments are forbidden.")
        app_id = _assert_safe_string(raw_params.get("app_id"), field_name="app_id", max_len=48).lower()
        if app_id not in ALLOWLISTED_APP_IDS:
            raise HTTPException(
                status_code=403,
                detail=f"Application '{app_id}' is not in allowlisted apps: {list(ALLOWLISTED_APP_IDS)}.",
            )
        canonical_params = {"app_id": app_id}
    elif step_type in {"windows_notify", "android_notify"}:
        n_title = _assert_safe_string(raw_params.get("title") or "NEXORA Notification", field_name="title", max_len=100)
        n_msg = _assert_safe_string(raw_params.get("message"), field_name="message", max_len=300)
        canonical_params = {"title": n_title, "message": n_msg}

    depends_on_raw = raw_step.get("depends_on") or []
    if not isinstance(depends_on_raw, list):
        raise HTTPException(status_code=400, detail="Step 'depends_on' must be a list of step IDs.")
    depends_on = [str(d).strip() for d in depends_on_raw if str(d).strip()]

    max_retries = max(0, min(int(raw_step.get("max_retries", 1)), MAX_STEP_RETRIES))
    timeout_seconds = max(1.0, min(float(raw_step.get("timeout_seconds", DEFAULT_STEP_TIMEOUT_SECONDS)), MAX_STEP_TIMEOUT_SECONDS))

    return {
        "step_id": raw_step_id,
        "title": title,
        "step_type": step_type,
        "target_platform": spec["platform"],
        "params": canonical_params,
        "depends_on": depends_on,
        "requires_approval": bool(spec["requires_approval"]),
        "required_scopes": list(spec["required_scopes"]),
        "max_retries": max_retries,
        "timeout_seconds": timeout_seconds,
    }


def validate_plan_steps_dag(
    raw_steps: list[dict[str, Any]],
    *,
    workspace_root_override: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Validate step list bounds, schemas, dependency references, and cycle-free DAG topology."""
    if not isinstance(raw_steps, list) or len(raw_steps) == 0:
        raise HTTPException(status_code=400, detail="Automation plan must contain at least one structured step.")
    if len(raw_steps) > MAX_PLAN_STEPS:
        raise HTTPException(
            status_code=400,
            detail=f"Automation plan exceeds maximum allowed steps ({MAX_PLAN_STEPS}).",
        )

    validated = [
        validate_and_canonicalize_step(s, index=idx, workspace_root_override=workspace_root_override)
        for idx, s in enumerate(raw_steps)
    ]

    step_ids = [s["step_id"] for s in validated]
    if len(set(step_ids)) != len(step_ids):
        raise HTTPException(status_code=400, detail="Duplicate step_id values are not allowed in an automation plan.")

    step_id_set = set(step_ids)
    adj_edges: dict[str, list[str]] = {sid: [] for sid in step_ids}
    for s in validated:
        sid = s["step_id"]
        for dep in s["depends_on"]:
            if dep == sid:
                raise HTTPException(status_code=400, detail=f"Step '{sid}' cannot depend on itself.")
            if dep not in step_id_set:
                raise HTTPException(status_code=400, detail=f"Step '{sid}' references unknown dependency '{dep}'.")
            adj_edges[sid].append(dep)

    cycle_path = detect_dependency_cycles(step_id_set, adj_edges)
    if cycle_path:
        raise HTTPException(
            status_code=400,
            detail=f"Automation plan dependency cycle detected: {cycle_path}.",
        )

    return validated


# =====================================================================
# SERVER-SIDE CRYPTOGRAPHIC APPROVAL & CONSENT ENGINE
# =====================================================================


def _serialize_approval_row(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    if isinstance(row, sqlite3.Row):
        r = dict(row)
    else:
        cols = [
            "approval_id", "subject_type", "subject_id", "action_summary",
            "canonical_payload_json", "params_hash", "required_scopes_json",
            "status", "approval_token_hash", "requested_by", "decided_by",
            "consumed_by", "execution_count", "created_at_utc", "expires_at_epoch",
            "expires_at_utc", "decided_at_utc", "consumed_at_utc", "decision_reason",
        ]
        r = dict(zip(cols, row))

    now_epoch = time.time()
    status = r["status"]
    expired = status in {"pending", "approved"} and now_epoch > float(r["expires_at_epoch"])
    return {
        "approval_id": r["approval_id"],
        "subject_type": r["subject_type"],
        "subject_id": r["subject_id"],
        "action_summary": r["action_summary"],
        "canonical_payload": json.loads(r["canonical_payload_json"] or "{}"),
        "params_hash": r["params_hash"],
        "required_scopes": json.loads(r["required_scopes_json"] or "[]"),
        "status": "expired" if expired else status,
        "expired": expired,
        "requested_by": r["requested_by"],
        "decided_by": r["decided_by"],
        "consumed_by": r["consumed_by"],
        "execution_count": int(r["execution_count"] or 0),
        "created_at_utc": r["created_at_utc"],
        "expires_at_utc": r["expires_at_utc"],
        "decided_at_utc": r["decided_at_utc"],
        "consumed_at_utc": r["consumed_at_utc"],
        "decision_reason": r["decision_reason"],
    }


def create_server_approval_request(
    *,
    subject_type: str,
    subject_id: str,
    action_summary: str,
    canonical_payload: dict[str, Any],
    required_scopes: list[str],
    requested_by: str = "local_user",
    ttl_seconds: float = DEFAULT_APPROVAL_TTL_SECONDS,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a parameter-bound server-side approval record persisted in SQLite."""
    init_automation_planner_schema(custom_path)
    if windows_agent_manager.is_emergency_stopped:
        raise HTTPException(
            status_code=423,
            detail="System locked by Emergency Stop. Reconnect agent explicitly before requesting approvals.",
        )

    clean_type = subject_type.strip().lower()
    clean_id = subject_id.strip()
    if clean_type not in {"plan", "job", "action"} or not clean_id:
        raise HTTPException(status_code=400, detail="Invalid approval subject.")

    effective_ttl = max(MIN_APPROVAL_TTL_SECONDS, min(float(ttl_seconds), MAX_APPROVAL_TTL_SECONDS))
    now_dt = _now_utc()
    now_epoch = time.time()
    expires_epoch = now_epoch + effective_ttl
    expires_dt = now_dt + timedelta(seconds=effective_ttl)
    approval_id = f"apr_{secrets.token_urlsafe(12)}"
    params_hash = compute_canonical_params_hash(clean_type, canonical_payload)
    scopes_clean = sorted({str(s).strip() for s in required_scopes if str(s).strip()}) or [PermissionScope.APP_OPERATIONS]

    with get_db_connection(custom_path) as conn:
        conn.execute(
            """
            INSERT INTO automation_approvals (
                approval_id, subject_type, subject_id, action_summary,
                canonical_payload_json, params_hash, required_scopes_json,
                status, requested_by, execution_count, created_at_utc,
                expires_at_epoch, expires_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, 0, ?, ?, ?);
            """,
            (
                approval_id,
                clean_type,
                clean_id,
                action_summary.strip()[:260],
                json.dumps(canonical_payload, sort_keys=True, ensure_ascii=False),
                params_hash,
                json.dumps(scopes_clean),
                requested_by,
                now_dt.isoformat(),
                expires_epoch,
                expires_dt.isoformat(),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM automation_approvals WHERE approval_id = ?;",
            (approval_id,),
        ).fetchone()

    record_security_audit_event(
        event_type="automation_approval_requested",
        actor_id=requested_by,
        scope_required=",".join(scopes_clean),
        endpoint="/automation/approvals/request",
        method="POST",
        status="pending",
        details=f"approval_id={approval_id} subject={clean_type}:{clean_id} hash={params_hash[:16]}",
        custom_db_path=custom_path,
    )
    return _serialize_approval_row(row)


def list_server_approvals(
    *,
    status: Optional[str] = None,
    limit: int = 30,
    custom_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    init_automation_planner_schema(custom_path)
    bounded = max(1, min(int(limit or 30), 100))
    with get_db_connection(custom_path) as conn:
        if status and status.strip() in VALID_APPROVAL_STATUSES:
            rows = conn.execute(
                "SELECT * FROM automation_approvals WHERE status = ? ORDER BY created_at_utc DESC LIMIT ?;",
                (status.strip(), bounded),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM automation_approvals ORDER BY created_at_utc DESC LIMIT ?;",
                (bounded,),
            ).fetchall()
    return [_serialize_approval_row(r) for r in rows]


def get_server_approval(approval_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_automation_planner_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        row = conn.execute(
            "SELECT * FROM automation_approvals WHERE approval_id = ?;",
            (approval_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Approval request '{approval_id}' not found.")
    return _serialize_approval_row(row)


def approve_server_approval(
    approval_id: str,
    *,
    actor_id: str,
    actor_scopes: set[str] | frozenset[str],
    expected_params_hash: Optional[str] = None,
    params_verify: Optional[dict[str, Any]] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Explicitly approve a pending server-side consent record with strict binding and scope enforcement."""
    init_automation_planner_schema(custom_path)
    if windows_agent_manager.is_emergency_stopped:
        raise HTTPException(status_code=423, detail="Cannot approve actions while Emergency Stop is active.")

    now_iso = _now_iso()
    now_epoch = time.time()
    raw_token = f"aprtok_{secrets.token_urlsafe(24)}"
    token_hash = _hash_approval_token(raw_token)

    with get_db_connection(custom_path) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (approval_id,),
            ).fetchone()
            if not row:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail=f"Approval '{approval_id}' not found.")

            rec = dict(row)
            required_scopes = set(json.loads(rec["required_scopes_json"] or "[]"))
            if not required_scopes.issubset(set(actor_scopes)):
                conn.execute("ROLLBACK;")
                missing = sorted(required_scopes - set(actor_scopes))
                record_security_audit_event(
                    event_type="automation_approval_denied",
                    actor_id=actor_id,
                    scope_required=",".join(missing),
                    endpoint=f"/automation/approvals/{approval_id}/approve",
                    method="POST",
                    status="denied",
                    details=f"missing_scopes={missing}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(
                    status_code=403,
                    detail=f"Actor lacks required authorization scopes to approve: {missing}",
                )

            if now_epoch > float(rec["expires_at_epoch"]):
                conn.execute(
                    "UPDATE automation_approvals SET status = 'expired', decision_reason = 'TTL expired' WHERE approval_id = ?;",
                    (approval_id,),
                )
                conn.execute("COMMIT;")
                record_security_audit_event(
                    event_type="automation_approval_expired",
                    actor_id=actor_id,
                    scope_required=",".join(sorted(required_scopes)),
                    endpoint=f"/automation/approvals/{approval_id}/approve",
                    method="POST",
                    status="expired",
                    details=f"approval_id={approval_id}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(status_code=410, detail="Approval request has expired.")

            if rec["status"] != "pending":
                conn.execute("ROLLBACK;")
                record_security_audit_event(
                    event_type="automation_approval_replay_blocked",
                    actor_id=actor_id,
                    scope_required=",".join(sorted(required_scopes)),
                    endpoint=f"/automation/approvals/{approval_id}/approve",
                    method="POST",
                    status="rejected",
                    details=f"current_status={rec['status']}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval '{approval_id}' is in state '{rec['status']}' and cannot be re-approved.",
                )

            stored_hash = rec["params_hash"]
            if expected_params_hash is not None:
                if not hmac.compare_digest(str(expected_params_hash).strip(), stored_hash):
                    conn.execute("ROLLBACK;")
                    record_security_audit_event(
                        event_type="automation_approval_tamper_rejected",
                        actor_id=actor_id,
                        scope_required=",".join(sorted(required_scopes)),
                        endpoint=f"/automation/approvals/{approval_id}/approve",
                        method="POST",
                        status="rejected",
                        details="expected_params_hash mismatch",
                        custom_db_path=custom_path,
                    )
                    raise HTTPException(
                        status_code=403,
                        detail="Approval parameter hash mismatch (tampering rejected).",
                    )

            if params_verify is not None:
                verify_hash = compute_canonical_params_hash(rec["subject_type"], params_verify)
                if not hmac.compare_digest(verify_hash, stored_hash):
                    conn.execute("ROLLBACK;")
                    record_security_audit_event(
                        event_type="automation_approval_tamper_rejected",
                        actor_id=actor_id,
                        scope_required=",".join(sorted(required_scopes)),
                        endpoint=f"/automation/approvals/{approval_id}/approve",
                        method="POST",
                        status="rejected",
                        details="params_verify hash mismatch",
                        custom_db_path=custom_path,
                    )
                    raise HTTPException(
                        status_code=403,
                        detail="Verified parameters do not match originally proposed action parameters.",
                    )

            conn.execute(
                """
                UPDATE automation_approvals
                SET status = 'approved',
                    approval_token_hash = ?,
                    decided_by = ?,
                    decided_at_utc = ?,
                    decision_reason = 'Explicitly approved by authorized user.'
                WHERE approval_id = ? AND status = 'pending';
                """,
                (token_hash, actor_id, now_iso, approval_id),
            )
            if rec["subject_type"] == "plan":
                conn.execute(
                    """
                    UPDATE automation_plans
                    SET status = 'approved', updated_at_utc = ?
                    WHERE plan_id = ? AND status IN ('awaiting_approval', 'ready');
                    """,
                    (now_iso, rec["subject_id"]),
                )
            conn.execute("COMMIT;")
            updated = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (approval_id,),
            ).fetchone()
        except HTTPException:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise

    record_security_audit_event(
        event_type="automation_approval_granted",
        actor_id=actor_id,
        scope_required=",".join(sorted(required_scopes)),
        endpoint=f"/automation/approvals/{approval_id}/approve",
        method="POST",
        status="approved",
        details=f"subject={rec['subject_type']}:{rec['subject_id']}",
        custom_db_path=custom_path,
    )
    out = _serialize_approval_row(updated)
    out["approval_token"] = raw_token
    return out


def decide_reject_or_cancel_approval(
    approval_id: str,
    *,
    target_status: str,
    actor_id: str,
    reason: str = "",
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    init_automation_planner_schema(custom_path)
    if target_status not in {"rejected", "cancelled"}:
        raise HTTPException(status_code=400, detail="target_status must be 'rejected' or 'cancelled'.")
    now_iso = _now_iso()
    with get_db_connection(custom_path) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (approval_id,),
            ).fetchone()
            if not row:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail=f"Approval '{approval_id}' not found.")
            rec = dict(row)
            if rec["status"] in {"consumed", "expired", "rejected", "cancelled"}:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=409,
                    detail=f"Approval '{approval_id}' is already in terminal state '{rec['status']}'.",
                )
            conn.execute(
                """
                UPDATE automation_approvals
                SET status = ?, decided_by = ?, decided_at_utc = ?, approval_token_hash = NULL, decision_reason = ?
                WHERE approval_id = ?;
                """,
                (target_status, actor_id, now_iso, reason or f"{target_status} by {actor_id}", approval_id),
            )
            if rec["subject_type"] == "plan":
                conn.execute(
                    "UPDATE automation_plans SET status = 'cancelled', updated_at_utc = ? WHERE plan_id = ?;",
                    (now_iso, rec["subject_id"]),
                )
            conn.execute("COMMIT;")
            updated = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (approval_id,),
            ).fetchone()
        except HTTPException:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise

    record_security_audit_event(
        event_type=f"automation_approval_{target_status}",
        actor_id=actor_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/automation/approvals/{approval_id}/{target_status}",
        method="POST",
        status=target_status,
        details=f"subject={rec['subject_type']}:{rec['subject_id']}",
        custom_db_path=custom_path,
    )
    return _serialize_approval_row(updated)


def consume_server_approval_atomic(
    approval_id: str,
    *,
    subject_type: str,
    subject_id: str,
    canonical_payload: dict[str, Any],
    actor_id: str,
    expected_params_hash: Optional[str] = None,
    approval_token: Optional[str] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Atomically verify & consume a single-use approved consent record in SQLite.
    Prevents approval replay, expiry bypass, cross-subject misuse, and parameter tampering.
    """
    init_automation_planner_schema(custom_path)
    if not approval_id or not str(approval_id).strip():
        raise HTTPException(status_code=403, detail="Server-issued approval_id is required for this gated operation.")

    clean_id = str(approval_id).strip()
    now_iso = _now_iso()
    now_epoch = time.time()
    computed_hash = compute_canonical_params_hash(subject_type, canonical_payload)

    with get_db_connection(custom_path) as conn:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (clean_id,),
            ).fetchone()
            if not row:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=404, detail=f"Approval '{clean_id}' not found.")

            rec = dict(row)
            if rec["subject_type"] != subject_type or rec["subject_id"] != subject_id:
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=403,
                    detail="Approval record is bound to a different action or workflow.",
                )

            if now_epoch > float(rec["expires_at_epoch"]):
                conn.execute(
                    "UPDATE automation_approvals SET status = 'expired', approval_token_hash = NULL WHERE approval_id = ?;",
                    (clean_id,),
                )
                conn.execute("COMMIT;")
                record_security_audit_event(
                    event_type="automation_approval_expired_execution",
                    actor_id=actor_id,
                    scope_required=PermissionScope.APP_OPERATIONS,
                    endpoint="consume_approval",
                    method="POST",
                    status="expired",
                    details=f"approval_id={clean_id}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(status_code=410, detail="Approval has expired and can no longer be executed.")

            if rec["status"] == "consumed" or int(rec["execution_count"] or 0) > 0:
                conn.execute("ROLLBACK;")
                record_security_audit_event(
                    event_type="automation_approval_replay_rejected",
                    actor_id=actor_id,
                    scope_required=PermissionScope.APP_OPERATIONS,
                    endpoint="consume_approval",
                    method="POST",
                    status="rejected",
                    details=f"approval_id={clean_id}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(
                    status_code=409,
                    detail="Approval has already been consumed (replay execution rejected).",
                )

            if rec["status"] != "approved":
                conn.execute("ROLLBACK;")
                raise HTTPException(
                    status_code=403,
                    detail=f"Approval '{clean_id}' is in state '{rec['status']}' and is not authorized for execution.",
                )

            if approval_token is not None and rec.get("approval_token_hash"):
                cand_tok_hash = _hash_approval_token(str(approval_token).strip())
                if not hmac.compare_digest(cand_tok_hash, rec["approval_token_hash"]):
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=403, detail="Invalid single-use approval token.")

            if not hmac.compare_digest(computed_hash, rec["params_hash"]):
                conn.execute("ROLLBACK;")
                record_security_audit_event(
                    event_type="automation_execution_tamper_rejected",
                    actor_id=actor_id,
                    scope_required=PermissionScope.APP_OPERATIONS,
                    endpoint="consume_approval",
                    method="POST",
                    status="rejected",
                    details=f"approval_id={clean_id}",
                    custom_db_path=custom_path,
                )
                raise HTTPException(
                    status_code=403,
                    detail="Execution parameters do not match approved parameter hash (tampering rejected).",
                )

            if expected_params_hash is not None:
                if not hmac.compare_digest(str(expected_params_hash).strip(), rec["params_hash"]):
                    conn.execute("ROLLBACK;")
                    raise HTTPException(status_code=403, detail="Provided expected_params_hash mismatch.")

            cur = conn.execute(
                """
                UPDATE automation_approvals
                SET status = 'consumed',
                    execution_count = execution_count + 1,
                    approval_token_hash = NULL,
                    consumed_by = ?,
                    consumed_at_utc = ?
                WHERE approval_id = ? AND status = 'approved' AND execution_count = 0;
                """,
                (actor_id, now_iso, clean_id),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK;")
                raise HTTPException(status_code=409, detail="Concurrent approval consumption detected.")
            conn.execute("COMMIT;")
            consumed_row = conn.execute(
                "SELECT * FROM automation_approvals WHERE approval_id = ?;",
                (clean_id,),
            ).fetchone()
        except HTTPException:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise

    record_security_audit_event(
        event_type="automation_approval_consumed",
        actor_id=actor_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint="consume_approval",
        method="POST",
        status="consumed",
        details=f"approval_id={clean_id} subject={subject_type}:{subject_id}",
        custom_db_path=custom_path,
    )
    return _serialize_approval_row(consumed_row)


# =====================================================================
# MULTILINGUAL NATURAL-LANGUAGE TASK PLANNER & CLARIFICATION ENGINE
# =====================================================================


def _detect_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish_markers = ("karo", "banao", "kholo", "dikhao", "likho", "bhejo", "chalu", "band", "mujhe", "aur", "mera")
    lower = text.lower()
    if any(re.search(rf"\b{m}\b", lower) for m in hinglish_markers):
        return "hinglish"
    return "en"


def _extract_app_id_from_text(lower: str) -> Optional[str]:
    aliases = {
        "notepad": "notepad",
        "calculator": "calculator",
        "calc": "calculator",
        "paint": "mspaint",
        "mspaint": "mspaint",
        "vscode": "vscode",
        "vs code": "vscode",
        "code editor": "vscode",
        "python": "python_version_check",
    }
    for key, val in aliases.items():
        if re.search(rf"\b{re.escape(key)}\b", lower):
            return val
    return None


def _interpret_goal_deterministic(
    goal: str,
    clarifications: Optional[dict[str, Any]] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Deterministic multilingual NL task interpreter producing validated structured steps
    or explicit clarification prompts when critical parameters are missing.
    """
    clean_goal = _assert_safe_string(goal, field_name="goal", max_len=600)
    lower = clean_goal.lower()
    clar = clarifications or {}
    lang = _detect_language(clean_goal)

    # Immediately reject forbidden OS/shell requests
    if re.search(r"\b(?:powershell|pwsh|cmd\.exe|terminal|bash|shell|registry|regedit|format|delete\s+all|rm\s+-rf)\b", lower):
        raise HTTPException(
            status_code=403,
            detail="Shell execution, PowerShell, registry edits, and destructive file deletion are strictly forbidden.",
        )

    steps: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []

    # 1. Briefing / Health / Task / Memory intents
    if any(k in lower for k in ("briefing", "daily summary", "aaj ka plan", "morning brief")):
        steps.append({"step_id": "step_briefing", "title": "Generate Daily Briefing", "step_type": "daily_briefing", "params": {}, "depends_on": []})
    if any(k in lower for k in ("health", "integrity", "system check", "diagnostics", "jaanch")):
        steps.append({"step_id": "step_health", "title": "System & Integrity Check", "step_type": "system_health_check", "params": {}, "depends_on": []})
    if any(k in lower for k in ("followup", "follow-up", "open tasks", "pending tasks", "task audit", "kaam dekho")):
        steps.append({"step_id": "step_tasks", "title": "Audit Open Tasks", "step_type": "task_followup", "params": {}, "depends_on": []})
    if any(k in lower for k in ("memory digest", "summarize memory", "memory summary")):
        steps.append({"step_id": "step_memory", "title": "Summarize Recent Memory", "step_type": "memory_digest", "params": {}, "depends_on": []})

    # 2. Windows System info / Open windows / Workspace list
    if any(k in lower for k in ("windows info", "windows system", "pc specs", "cpu", "ram")):
        steps.append({"step_id": "step_win_info", "title": "Inspect Windows System Info", "step_type": "windows_system_info", "params": {}, "depends_on": []})
    if any(k in lower for k in ("open windows", "running windows", "window list", "khuli windows")):
        steps.append({"step_id": "step_win_list", "title": "List Open Desktop Windows", "step_type": "windows_list_windows", "params": {"limit": 20}, "depends_on": []})
    if any(k in lower for k in ("list workspace", "workspace files", "files dekho", "workspace sync")):
        steps.append({"step_id": "step_ws_list", "title": "List Confined Workspace Files", "step_type": "windows_workspace_list", "params": {"subdirectory": ""}, "depends_on": []})

    # 3. Workspace write / note creation
    if any(k in lower for k in ("create note", "write note", "save note", "workspace file", "write file", "create file", "note likho", "file banao")):
        path_match = re.search(r"([A-Za-z0-9_./-]+\.(?:md|txt|json|csv|log|yml|yaml))", clean_goal)
        note_path = str(clar.get("path") or (path_match.group(1) if path_match else "")).strip()
        content_match = re.search(r"(?:with content|saying|content|likho)[:\s]+['\"]?([^'\"]+)['\"]?", clean_goal, re.IGNORECASE)
        note_content = str(clar.get("content") or (content_match.group(1) if content_match else "")).strip()

        if not note_path:
            questions.append(
                {
                    "field": "path",
                    "question": "Which workspace filename should NEXORA create (e.g. notes/daily_plan.md)?",
                    "placeholder": "notes/summary.md",
                }
            )
        if not note_content:
            questions.append(
                {
                    "field": "content",
                    "question": "What text content should be written into the workspace file?",
                    "placeholder": "Summary notes...",
                }
            )
        if note_path and note_content:
            steps.append(
                {
                    "step_id": "step_ws_write",
                    "title": f"Write Workspace File ({note_path})",
                    "step_type": "windows_workspace_write",
                    "params": {"path": note_path, "content": note_content},
                    "depends_on": [s["step_id"] for s in steps[-1:]],
                }
            )

    # 4. Allowlisted App Launch / Focus
    if any(k in lower for k in ("launch ", "open ", "start ", "kholo", "focus ", "switch to ")):
        detected_app = str(clar.get("app_id") or _extract_app_id_from_text(lower) or "").strip().lower()
        is_focus = any(k in lower for k in ("focus ", "switch to "))
        if not detected_app and "open windows" not in lower and "open tasks" not in lower:
            questions.append(
                {
                    "field": "app_id",
                    "question": f"Which allowlisted application should NEXORA {'focus' if is_focus else 'launch'}?",
                    "options": list(ALLOWLISTED_APP_IDS),
                }
            )
        elif detected_app:
            steps.append(
                {
                    "step_id": "step_app_op",
                    "title": f"{'Focus' if is_focus else 'Launch'} {detected_app}",
                    "step_type": "windows_focus_window" if is_focus else "windows_launch_app",
                    "params": {"app_id": detected_app},
                    "depends_on": [],
                }
            )

    # 5. Task creation
    if re.search(r"\b(?:create|add|new|make)\s+(?:a\s+|an\s+|new\s+)?task\b|\btask\s+banao\b|\breminder\s+banao\b", lower):
        t_match = re.search(r"(?:task|reminder)(?:\s+to|\s+for|\s*:)?\s+['\"]?([^'\"]{3,120})['\"]?", clean_goal, re.IGNORECASE)
        task_title = str(clar.get("task_title") or (t_match.group(1) if t_match else "")).strip()
        if not task_title or task_title.lower() in {"task", "new task", "banao"}:
            questions.append(
                {
                    "field": "task_title",
                    "question": "What title should be used for the new task?",
                    "placeholder": "Review Q4 security audit",
                }
            )
        else:
            steps.append(
                {
                    "step_id": "step_task_create",
                    "title": f"Create Task: {task_title[:48]}",
                    "step_type": "task_create",
                    "params": {"title": task_title, "priority": str(clar.get("priority") or "medium")},
                    "depends_on": [],
                }
            )

    # 6. Notification (Windows / Android companion)
    if any(k in lower for k in ("notify", "notification", "alert", "sandesh", "bhejo")):
        msg_match = re.search(r"(?:saying|message|with|ki)[:\s]+['\"]?([^'\"]+)['\"]?", clean_goal, re.IGNORECASE)
        n_msg = str(clar.get("message") or (msg_match.group(1) if msg_match else "")).strip()
        n_title = str(clar.get("title") or "NEXORA Assistant Alert").strip()
        is_android = any(k in lower for k in ("phone", "android", "mobile", "companion"))
        if not n_msg:
            questions.append(
                {
                    "field": "message",
                    "question": "What notification message should NEXORA deliver?",
                    "placeholder": "Task check completed.",
                }
            )
        else:
            steps.append(
                {
                    "step_id": "step_notify",
                    "title": "Send Companion Notification" if is_android else "Send Windows Desktop Notification",
                    "step_type": "android_notify" if is_android else "windows_notify",
                    "params": {"title": n_title, "message": n_msg},
                    "depends_on": [s["step_id"] for s in steps] if steps else [],
                }
            )

    # If still completely ambiguous and no questions identified yet, ask clarification instead of guessing blindly
    if not steps and not questions:
        questions.append(
            {
                "field": "goal_detail",
                "question": "Please clarify which action you want to automate (e.g., daily briefing, system health check, create workspace note, launch allowlisted app, or send notification).",
                "options": [
                    "Run system health check and daily briefing",
                    "Create a confined workspace note",
                    "Audit open tasks and memory digest",
                ],
            }
        )

    return steps[:MAX_PLAN_STEPS], questions, lang


def _maybe_enhance_plan_with_ai(
    goal: str,
    clarifications: Optional[dict[str, Any]],
) -> tuple[Optional[list[dict[str, Any]]], Optional[list[dict[str, Any]]], str]:
    """Optional structured LLM decomposition when deterministic planner flags ambiguity and provider is ready.
    Strictly parses JSON and validates every step through validate_plan_steps_dag — NEVER executes code.
    """
    provider = get_ai_provider()
    if not provider or not provider.is_available():
        return None, None, "deterministic"

    system_prompt = (
        "You are NEXORA's structured automation planner. Convert the user's goal into a safe JSON plan.\n"
        f"Allowed step_type values ONLY: {sorted(STEP_TYPE_CATALOG.keys())}.\n"
        "NEVER invent shell, powershell, bash, or file-delete steps.\n"
        "Respond strictly as compact JSON: {\"steps\": [{\"step_id\": \"s1\", \"title\": \"...\", "
        "\"step_type\": \"...\", \"params\": {}, \"depends_on\": []}], \"clarification_questions\": []}"
    )
    user_payload = json.dumps({"goal": goal, "clarifications": clarifications or {}}, ensure_ascii=False)
    try:
        raw = provider.generate_text(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            temperature=0.1,
            max_output_tokens=600,
        )
        text = str(raw.get("text") or "").strip() if isinstance(raw, dict) else str(raw or "").strip()
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None, None, "deterministic"
        parsed = json.loads(match.group(0))
        if not isinstance(parsed, dict):
            return None, None, "deterministic"
        ai_questions = parsed.get("clarification_questions")
        ai_steps = parsed.get("steps")
        if isinstance(ai_questions, list) and ai_questions and not ai_steps:
            safe_qs = [
                {
                    "field": _assert_safe_string(q.get("field") or "detail", field_name="field", max_len=48),
                    "question": _assert_safe_string(q.get("question") or "Clarify detail", field_name="question", max_len=240),
                }
                for q in ai_questions[:4]
                if isinstance(q, dict)
            ]
            if safe_qs:
                return [], safe_qs, "ai_assisted"
        if isinstance(ai_steps, list) and ai_steps:
            validated = validate_plan_steps_dag(ai_steps)
            return validated, [], "ai_assisted"
    except Exception:
        return None, None, "deterministic"
    return None, None, "deterministic"


def _serialize_plan_row(row: sqlite3.Row | tuple[Any, ...], custom_path: Optional[Path] = None) -> dict[str, Any]:
    if isinstance(row, sqlite3.Row):
        r = dict(row)
    else:
        cols = [
            "plan_id", "goal", "summary", "detected_language", "status",
            "steps_json", "clarification_questions_json", "clarifications_json",
            "required_permissions_json", "requires_approval", "approval_id",
            "params_hash", "planner_source", "created_by", "created_at_utc", "updated_at_utc",
        ]
        r = dict(zip(cols, row))

    approval_obj = None
    if r.get("approval_id"):
        try:
            approval_obj = get_server_approval(r["approval_id"], custom_path=custom_path)
        except Exception:
            approval_obj = None

    return {
        "plan_id": r["plan_id"],
        "goal": r["goal"],
        "summary": r["summary"],
        "detected_language": r["detected_language"],
        "status": r["status"],
        "steps": json.loads(r["steps_json"] or "[]"),
        "clarification_questions": json.loads(r["clarification_questions_json"] or "[]"),
        "clarifications": json.loads(r["clarifications_json"] or "{}"),
        "required_permissions": json.loads(r["required_permissions_json"] or "[]"),
        "requires_approval": bool(r["requires_approval"]),
        "approval_id": r["approval_id"],
        "approval": approval_obj,
        "params_hash": r["params_hash"],
        "planner_source": r["planner_source"],
        "created_by": r["created_by"],
        "created_at_utc": r["created_at_utc"],
        "updated_at_utc": r["updated_at_utc"],
    }


def create_automation_plan(
    *,
    goal: str,
    explicit_steps: Optional[list[dict[str, Any]]] = None,
    clarifications: Optional[dict[str, Any]] = None,
    actor_id: str = "local_user",
    approval_ttl_seconds: float = DEFAULT_APPROVAL_TTL_SECONDS,
    workspace_root_override: Optional[Path] = None,
    use_ai_fallback: bool = True,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Interpret NL goal (or validate explicit structured steps), detect missing params,
    compute dependency DAG, and auto-create a parameter-bound server approval if required.
    """
    init_automation_planner_schema(custom_path)
    clean_goal = _assert_safe_string(goal, field_name="goal", max_len=600)
    lang = _detect_language(clean_goal)
    planner_source = "explicit_structured" if explicit_steps else "deterministic"

    if explicit_steps is not None:
        validated_steps = validate_plan_steps_dag(
            explicit_steps,
            workspace_root_override=workspace_root_override,
        )
        questions: list[dict[str, Any]] = []
    else:
        raw_steps, questions, lang = _interpret_goal_deterministic(clean_goal, clarifications)
        validated_steps = (
            validate_plan_steps_dag(raw_steps, workspace_root_override=workspace_root_override)
            if raw_steps and not questions
            else []
        )
        if not validated_steps and not questions and use_ai_fallback:
            ai_steps, ai_qs, src = _maybe_enhance_plan_with_ai(clean_goal, clarifications)
            if ai_steps or ai_qs:
                validated_steps = ai_steps or []
                questions = ai_qs or []
                planner_source = src

    plan_id = f"plan_{secrets.token_urlsafe(10)}"
    now_iso = _now_iso()

    required_perms = sorted(
        {scope for step in validated_steps for scope in step.get("required_scopes", [])}
    )
    requires_approval = any(bool(step.get("requires_approval")) for step in validated_steps)

    if questions:
        status = "needs_clarification"
        summary = f"Clarification required ({len(questions)} detail(s) needed) before building plan."
        params_hash = None
    elif requires_approval:
        status = "awaiting_approval"
        summary = f"Planned {len(validated_steps)} step(s); explicit human approval required."
        canonical_payload = {
            "goal": clean_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        params_hash = compute_canonical_params_hash("plan", canonical_payload)
    else:
        status = "ready"
        summary = f"Planned {len(validated_steps)} read-only/low-risk step(s) ready to execute."
        canonical_payload = {
            "goal": clean_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        params_hash = compute_canonical_params_hash("plan", canonical_payload)

    with get_db_connection(custom_path) as conn:
        conn.execute(
            """
            INSERT INTO automation_plans (
                plan_id, goal, summary, detected_language, status,
                steps_json, clarification_questions_json, clarifications_json,
                required_permissions_json, requires_approval, approval_id,
                params_hash, planner_source, created_by, created_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?);
            """,
            (
                plan_id,
                clean_goal,
                summary,
                lang,
                status,
                json.dumps(validated_steps, ensure_ascii=False),
                json.dumps(questions, ensure_ascii=False),
                json.dumps(clarifications or {}, ensure_ascii=False),
                json.dumps(required_perms),
                1 if requires_approval else 0,
                params_hash,
                planner_source,
                actor_id,
                now_iso,
                now_iso,
            ),
        )
        conn.commit()

    if requires_approval and not questions:
        canonical_payload = {
            "goal": clean_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        apr = create_server_approval_request(
            subject_type="plan",
            subject_id=plan_id,
            action_summary=f"Execute {len(validated_steps)}-step plan: {clean_goal[:140]}",
            canonical_payload=canonical_payload,
            required_scopes=required_perms or [PermissionScope.APP_OPERATIONS],
            requested_by=actor_id,
            ttl_seconds=approval_ttl_seconds,
            custom_path=custom_path,
        )
        with get_db_connection(custom_path) as conn:
            conn.execute(
                "UPDATE automation_plans SET approval_id = ?, updated_at_utc = ? WHERE plan_id = ?;",
                (apr["approval_id"], _now_iso(), plan_id),
            )
            conn.commit()

    record_security_audit_event(
        event_type="automation_plan_created",
        actor_id=actor_id,
        scope_required=",".join(required_perms) if required_perms else PermissionScope.APP_OPERATIONS,
        endpoint="/automation/plans",
        method="POST",
        status=status,
        details=f"plan_id={plan_id} steps={len(validated_steps)} requires_approval={requires_approval}",
        custom_db_path=custom_path,
    )
    return get_automation_plan(plan_id, custom_path=custom_path)


def clarify_automation_plan(
    plan_id: str,
    *,
    clarifications: dict[str, Any],
    actor_id: str = "local_user",
    approval_ttl_seconds: float = DEFAULT_APPROVAL_TTL_SECONDS,
    workspace_root_override: Optional[Path] = None,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Supply missing clarification answers for a 'needs_clarification' plan and re-plan cleanly."""
    existing = get_automation_plan(plan_id, custom_path=custom_path)
    if existing["status"] != "needs_clarification":
        raise HTTPException(
            status_code=409,
            detail=f"Plan '{plan_id}' is in state '{existing['status']}' and does not await clarification.",
        )

    merged_clar = dict(existing.get("clarifications") or {})
    for k, v in (clarifications or {}).items():
        clean_k = _assert_safe_string(str(k), field_name="clarification_key", max_len=48)
        if isinstance(v, str):
            merged_clar[clean_k] = _assert_safe_string(v, field_name=clean_k, max_len=1000)
        else:
            merged_clar[clean_k] = v

    effective_goal = str(merged_clar.get("goal_detail") or existing["goal"])
    raw_steps, questions, _ = _interpret_goal_deterministic(effective_goal, merged_clar)
    validated_steps = (
        validate_plan_steps_dag(raw_steps, workspace_root_override=workspace_root_override)
        if raw_steps and not questions
        else []
    )
    now_iso = _now_iso()
    required_perms = sorted({scope for step in validated_steps for scope in step.get("required_scopes", [])})
    requires_approval = any(bool(step.get("requires_approval")) for step in validated_steps)

    if questions:
        status = "needs_clarification"
        summary = f"Additional clarification needed ({len(questions)} field(s))."
        params_hash = None
    elif requires_approval:
        status = "awaiting_approval"
        summary = f"Clarified plan ready with {len(validated_steps)} step(s); approval required."
        canonical_payload = {
            "goal": effective_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        params_hash = compute_canonical_params_hash("plan", canonical_payload)
    else:
        status = "ready"
        summary = f"Clarified plan ready with {len(validated_steps)} step(s)."
        canonical_payload = {
            "goal": effective_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        params_hash = compute_canonical_params_hash("plan", canonical_payload)

    with get_db_connection(custom_path) as conn:
        conn.execute(
            """
            UPDATE automation_plans
            SET goal = ?, summary = ?, status = ?, steps_json = ?,
                clarification_questions_json = ?, clarifications_json = ?,
                required_permissions_json = ?, requires_approval = ?,
                params_hash = ?, updated_at_utc = ?
            WHERE plan_id = ?;
            """,
            (
                effective_goal,
                summary,
                status,
                json.dumps(validated_steps, ensure_ascii=False),
                json.dumps(questions, ensure_ascii=False),
                json.dumps(merged_clar, ensure_ascii=False),
                json.dumps(required_perms),
                1 if requires_approval else 0,
                params_hash,
                now_iso,
                plan_id,
            ),
        )
        conn.commit()

    if requires_approval and not questions:
        canonical_payload = {
            "goal": effective_goal,
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in validated_steps],
        }
        apr = create_server_approval_request(
            subject_type="plan",
            subject_id=plan_id,
            action_summary=f"Execute {len(validated_steps)}-step plan: {effective_goal[:140]}",
            canonical_payload=canonical_payload,
            required_scopes=required_perms or [PermissionScope.APP_OPERATIONS],
            requested_by=actor_id,
            ttl_seconds=approval_ttl_seconds,
            custom_path=custom_path,
        )
        with get_db_connection(custom_path) as conn:
            conn.execute(
                "UPDATE automation_plans SET approval_id = ?, updated_at_utc = ? WHERE plan_id = ?;",
                (apr["approval_id"], _now_iso(), plan_id),
            )
            conn.commit()

    return get_automation_plan(plan_id, custom_path=custom_path)


def get_automation_plan(plan_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_automation_planner_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        row = conn.execute(
            "SELECT * FROM automation_plans WHERE plan_id = ?;",
            (plan_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Automation plan '{plan_id}' not found.")
    return _serialize_plan_row(row, custom_path=custom_path)


def list_automation_plans(limit: int = 30, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    init_automation_planner_schema(custom_path)
    bounded = max(1, min(int(limit or 30), 100))
    with get_db_connection(custom_path) as conn:
        rows = conn.execute(
            "SELECT * FROM automation_plans ORDER BY created_at_utc DESC LIMIT ?;",
            (bounded,),
        ).fetchall()
    return [_serialize_plan_row(r, custom_path=custom_path) for r in rows]


# =====================================================================
# BOUNDED MULTI-STEP PLAN EXECUTION ENGINE
# =====================================================================


def _execute_single_step_impl(
    step: dict[str, Any],
    *,
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Execute one already-validated, already-authorized PlanStep cleanly."""
    if _CUSTOM_STEP_DISPATCHER is not None:
        return _CUSTOM_STEP_DISPATCHER(step)

    stype = step["step_type"]
    params = step.get("params") or {}

    if stype == "daily_briefing":
        b = generate_daily_briefing(custom_path=custom_path)
        return {"summary": b.get("headline") or "Daily briefing generated.", "details": {"priorities": len(b.get("priorities", []))}}

    if stype == "system_health_check":
        ver = verify_sqlite_integrity(custom_path or DB_PATH, require_core_tables=False)
        snap = windows_agent_manager.get_ui_status_snapshot(probe=False)
        return {
            "summary": f"Integrity {'OK' if ver.get('integrity_ok') else 'FAILED'}; Agent {snap.get('state')}.",
            "details": {"integrity_ok": ver.get("integrity_ok"), "agent_connected": snap.get("connected")},
        }

    if stype == "task_followup":
        with get_db_connection(custom_path) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM tasks WHERE status NOT IN ('completed','cancelled');").fetchone()[0]
        return {"summary": f"Evaluated {cnt} open task(s).", "details": {"open_tasks": int(cnt)}}

    if stype == "memory_digest":
        with get_db_connection(custom_path) as conn:
            m_cnt = conn.execute("SELECT COUNT(*) FROM memories;").fetchone()[0]
        return {"summary": f"Indexed {m_cnt} memory record(s).", "details": {"total_memories": int(m_cnt)}}

    if stype == "task_create":
        t = create_task(
            title=params["title"],
            priority=params.get("priority", "medium"),
            due_date=params.get("due_date"),
            custom_path=custom_path,
        )
        return {"summary": f"Task created: {t.get('title')}", "details": {"task_id": t.get("id")}}

    if stype == "windows_workspace_list":
        res = windows_agent_manager.list_workspace_files(subdirectory=params.get("subdirectory", ""))
        files = res.get("files", []) if isinstance(res, dict) else []
        return {"summary": f"Listed {len(files)} confined workspace file(s).", "details": {"count": len(files), "files": files[:15]}}

    if stype == "windows_system_info":
        res = windows_agent_manager.execute_windows_tool(
            "get_windows_system_info",
            {},
            context={"approved_windows_tools": {"get_windows_system_info"}},
        )
        if res.get("status") != "ok":
            raise RuntimeError(res.get("message") or "Windows system info unavailable.")
        return {"summary": "Windows system info collected.", "details": res.get("data", {})}

    if stype == "windows_list_windows":
        res = windows_agent_manager.list_open_windows(limit=int(params.get("limit") or 20))
        return {"summary": f"Enumerated {res.get('count', 0)} desktop window(s).", "details": res}

    if stype in {"windows_workspace_write", "windows_launch_app", "windows_focus_window", "windows_notify"}:
        action_map = {
            "windows_workspace_write": "workspace_write_file",
            "windows_launch_app": "launch_allowlisted_app",
            "windows_focus_window": "focus_allowlisted_app_window",
            "windows_notify": "send_desktop_notification",
        }
        mapped_action = action_map[stype]
        res = windows_agent_manager.execute_direct_approved_step(mapped_action, params)
        return {"summary": res.get("message") or f"Executed {mapped_action}.", "details": res}

    if stype == "android_notify":
        note = create_in_app_notification(
            notification_type="companion_automation",
            title=params["title"],
            body=params["message"],
            severity="moderate",
            slot_key=f"plan_notify:{secrets.token_urlsafe(8)}",
            custom_path=custom_path,
        )
        return {"summary": f"Companion alert queued: {params['title']}", "details": {"notification_id": note.get("id") if note else None}}

    raise ValueError(f"Unsupported step type: {stype}")


def _topological_step_order(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {s["step_id"]: s for s in steps}
    in_degree = {s["step_id"]: len(s.get("depends_on", [])) for s in steps}
    children: dict[str, list[str]] = {s["step_id"]: [] for s in steps}
    for s in steps:
        for dep in s.get("depends_on", []):
            children[dep].append(s["step_id"])

    queue = [s["step_id"] for s in steps if in_degree[s["step_id"]] == 0]
    ordered: list[dict[str, Any]] = []
    while queue:
        sid = queue.pop(0)
        ordered.append(by_id[sid])
        for ch in children[sid]:
            in_degree[ch] -= 1
            if in_degree[ch] == 0:
                queue.append(ch)
    if len(ordered) != len(steps):
        raise HTTPException(status_code=400, detail="Plan contains unresolvable cyclic dependencies.")
    return ordered


def execute_automation_plan(
    plan_id: str,
    *,
    actor_id: str = "local_user",
    approval_id: Optional[str] = None,
    approval_token: Optional[str] = None,
    expected_params_hash: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    triggered_by: str = "manual",
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Execute a validated automation plan with server-side approval consumption, idempotency,
    per-step timeouts, bounded retries, and mid-run cancellation checks.
    """
    init_automation_planner_schema(custom_path)
    if windows_agent_manager.is_emergency_stopped:
        raise HTTPException(status_code=423, detail="Execution blocked: Emergency Stop is active.")

    plan = get_automation_plan(plan_id, custom_path=custom_path)
    if plan["status"] == "needs_clarification":
        raise HTTPException(status_code=400, detail="Plan still requires clarification before execution.")
    if plan["status"] == "cancelled":
        raise HTTPException(status_code=409, detail="Cancelled plan cannot be executed.")

    clean_idem = (idempotency_key or "").strip() or None
    if clean_idem:
        with get_db_connection(custom_path) as conn:
            existing_run = conn.execute(
                "SELECT plan_run_id FROM automation_plan_runs WHERE plan_id = ? AND idempotency_key = ?;",
                (plan_id, clean_idem),
            ).fetchone()
            if existing_run:
                return get_plan_run(existing_run[0], custom_path=custom_path)

    steps = validate_plan_steps_dag(plan["steps"])
    ordered_steps = _topological_step_order(steps)

    consumed_approval_id: Optional[str] = None
    if plan["requires_approval"]:
        target_apr_id = approval_id or plan.get("approval_id")
        if not target_apr_id:
            raise HTTPException(
                status_code=403,
                detail="Server-issued approval_id is required to execute this plan.",
            )
        canonical_payload = {
            "goal": plan["goal"],
            "steps": [{"step_id": s["step_id"], "step_type": s["step_type"], "params": s["params"], "depends_on": s["depends_on"]} for s in steps],
        }
        consumed = consume_server_approval_atomic(
            target_apr_id,
            subject_type="plan",
            subject_id=plan_id,
            canonical_payload=canonical_payload,
            actor_id=actor_id,
            expected_params_hash=expected_params_hash,
            approval_token=approval_token,
            custom_path=custom_path,
        )
        consumed_approval_id = consumed["approval_id"]

    plan_run_id = f"prun_{secrets.token_urlsafe(10)}"
    cancel_event = threading.Event()

    with _PLAN_RUNTIME_LOCK:
        if plan_id in _ACTIVE_PLAN_RUN_BY_PLAN_ID:
            raise HTTPException(status_code=409, detail=f"Plan '{plan_id}' already has an active run.")
        _ACTIVE_PLAN_RUN_BY_PLAN_ID[plan_id] = plan_run_id
        _ACTIVE_PLAN_RUN_CANCEL_EVENTS[plan_run_id] = cancel_event

    started_iso = _now_iso()
    start_perf = time.perf_counter()

    with get_db_connection(custom_path) as conn:
        conn.execute(
            """
            INSERT INTO automation_plan_runs (
                plan_run_id, plan_id, approval_id, idempotency_key,
                triggered_by, status, total_steps, completed_steps, started_at_utc
            ) VALUES (?, ?, ?, ?, ?, 'running', ?, 0, ?);
            """,
            (plan_run_id, plan_id, consumed_approval_id, clean_idem, triggered_by, len(ordered_steps), started_iso),
        )
        for idx, s in enumerate(ordered_steps):
            conn.execute(
                """
                INSERT INTO automation_step_executions (
                    step_exec_id, plan_run_id, plan_id, step_id, step_order,
                    step_type, target_platform, status, attempts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0);
                """,
                (f"stex_{secrets.token_urlsafe(8)}", plan_run_id, plan_id, s["step_id"], idx, s["step_type"], s["target_platform"]),
            )
        conn.execute(
            "UPDATE automation_plans SET status = 'running', updated_at_utc = ? WHERE plan_id = ?;",
            (started_iso, plan_id),
        )
        conn.commit()

    run_status = "completed"
    completed_count = 0
    error_message: Optional[str] = None
    total_attempts_used = 0
    failed_steps: set[str] = set()

    try:
        for idx, step in enumerate(ordered_steps):
            sid = step["step_id"]
            if cancel_event.is_set() or windows_agent_manager.is_emergency_stopped:
                run_status = "cancelled"
                error_message = "Plan execution cancelled mid-run."
                with get_db_connection(custom_path) as conn:
                    conn.execute(
                        "UPDATE automation_step_executions SET status = 'cancelled', error_message = ? WHERE plan_run_id = ? AND status = 'pending';",
                        (error_message, plan_run_id),
                    )
                    conn.commit()
                break

            # If an upstream dependency failed, mark this step skipped cleanly
            if any(dep in failed_steps for dep in step.get("depends_on", [])):
                failed_steps.add(sid)
                with get_db_connection(custom_path) as conn:
                    conn.execute(
                        "UPDATE automation_step_executions SET status = 'skipped', error_message = 'Upstream dependency failed.' WHERE plan_run_id = ? AND step_id = ?;",
                        (plan_run_id, sid),
                    )
                    conn.commit()
                run_status = "failed"
                error_message = f"Dependency failure skipped step '{sid}'."
                continue

            step_started_iso = _now_iso()
            step_perf = time.perf_counter()
            with get_db_connection(custom_path) as conn:
                conn.execute(
                    "UPDATE automation_plan_runs SET current_step_id = ? WHERE plan_run_id = ?;",
                    (sid, plan_run_id),
                )
                conn.execute(
                    "UPDATE automation_step_executions SET status = 'running', started_at_utc = ? WHERE plan_run_id = ? AND step_id = ?;",
                    (step_started_iso, plan_run_id, sid),
                )
                conn.commit()

            max_attempts = 1 + int(step.get("max_retries", 1))
            step_ok = False
            step_out: dict[str, Any] = {}
            step_err: Optional[str] = None
            attempts_for_step = 0

            for attempt in range(1, max_attempts + 1):
                if cancel_event.is_set() or windows_agent_manager.is_emergency_stopped:
                    run_status = "cancelled"
                    step_err = "Cancelled mid-step."
                    break
                total_attempts_used += 1
                if total_attempts_used > MAX_TOTAL_STEP_ATTEMPTS_PER_RUN:
                    step_err = f"Execution iteration ceiling ({MAX_TOTAL_STEP_ATTEMPTS_PER_RUN}) exceeded."
                    break

                attempts_for_step = attempt
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
                fut = executor.submit(_execute_single_step_impl, step, custom_path=custom_path)
                try:
                    step_out = fut.result(timeout=float(step.get("timeout_seconds", DEFAULT_STEP_TIMEOUT_SECONDS)))
                    step_ok = True
                    step_err = None
                    break
                except concurrent.futures.TimeoutError:
                    fut.cancel()
                    step_err = f"Step '{sid}' timed out after {step.get('timeout_seconds')}s."
                except (PermissionError, HTTPException) as auth_exc:
                    step_err = str(auth_exc)
                    break  # Never retry permission or validation denials
                except Exception as exc:
                    step_err = str(exc) or type(exc).__name__
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)

            step_duration = int((time.perf_counter() - step_perf) * 1000)
            step_finished_iso = _now_iso()

            if cancel_event.is_set() or windows_agent_manager.is_emergency_stopped:
                run_status = "cancelled"
                error_message = "Plan execution cancelled by user or Emergency Stop."
                with get_db_connection(custom_path) as conn:
                    conn.execute(
                        """
                        UPDATE automation_step_executions
                        SET status = 'cancelled', attempts = ?, error_message = ?, finished_at_utc = ?, duration_ms = ?
                        WHERE plan_run_id = ? AND step_id = ?;
                        """,
                        (attempts_for_step, error_message, step_finished_iso, step_duration, plan_run_id, sid),
                    )
                    conn.execute(
                        "UPDATE automation_step_executions SET status = 'cancelled', error_message = ? WHERE plan_run_id = ? AND status = 'pending';",
                        (error_message, plan_run_id),
                    )
                    conn.commit()
                break

            if step_ok:
                completed_count += 1
                with get_db_connection(custom_path) as conn:
                    conn.execute(
                        """
                        UPDATE automation_step_executions
                        SET status = 'succeeded', attempts = ?, output_summary = ?,
                            output_details_json = ?, finished_at_utc = ?, duration_ms = ?
                        WHERE plan_run_id = ? AND step_id = ?;
                        """,
                        (
                            attempts_for_step,
                            str(step_out.get("summary") or "Completed")[:300],
                            json.dumps(step_out.get("details") or {}, ensure_ascii=False),
                            step_finished_iso,
                            step_duration,
                            plan_run_id,
                            sid,
                        ),
                    )
                    conn.execute(
                        "UPDATE automation_plan_runs SET completed_steps = ? WHERE plan_run_id = ?;",
                        (completed_count, plan_run_id),
                    )
                    conn.commit()
            else:
                failed_steps.add(sid)
                run_status = "failed"
                error_message = step_err or f"Step '{sid}' failed."
                with get_db_connection(custom_path) as conn:
                    conn.execute(
                        """
                        UPDATE automation_step_executions
                        SET status = 'failed', attempts = ?, error_message = ?,
                            finished_at_utc = ?, duration_ms = ?
                        WHERE plan_run_id = ? AND step_id = ?;
                        """,
                        (attempts_for_step, step_err[:400], step_finished_iso, step_duration, plan_run_id, sid),
                    )
                    conn.commit()
    finally:
        total_duration = int((time.perf_counter() - start_perf) * 1000)
        finished_iso = _now_iso()
        with _PLAN_RUNTIME_LOCK:
            _ACTIVE_PLAN_RUN_BY_PLAN_ID.pop(plan_id, None)
            _ACTIVE_PLAN_RUN_CANCEL_EVENTS.pop(plan_run_id, None)

        if run_status == "completed":
            out_summary = f"Completed all {completed_count}/{len(ordered_steps)} step(s) cleanly."
        elif run_status == "cancelled":
            out_summary = f"Cancelled after completing {completed_count}/{len(ordered_steps)} step(s)."
        else:
            out_summary = f"Failed ({completed_count}/{len(ordered_steps)} completed): {error_message or 'Unknown error'}"

        with get_db_connection(custom_path) as conn:
            conn.execute(
                """
                UPDATE automation_plan_runs
                SET status = ?, current_step_id = NULL, completed_steps = ?,
                    output_summary = ?, error_message = ?, finished_at_utc = ?, duration_ms = ?
                WHERE plan_run_id = ?;
                """,
                (run_status, completed_count, out_summary, error_message, finished_iso, total_duration, plan_run_id),
            )
            conn.execute(
                "UPDATE automation_plans SET status = ?, updated_at_utc = ? WHERE plan_id = ?;",
                (run_status, finished_iso, plan_id),
            )
            conn.commit()

    record_security_audit_event(
        event_type="automation_plan_executed",
        actor_id=actor_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/automation/plans/{plan_id}/execute",
        method="POST",
        status=run_status,
        details=f"plan_run_id={plan_run_id} completed={completed_count}/{len(ordered_steps)} duration_ms={total_duration}",
        custom_db_path=custom_path,
    )
    return get_plan_run(plan_run_id, custom_path=custom_path)


def cancel_plan_run(
    plan_id: str,
    *,
    actor_id: str = "local_user",
    custom_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Cooperatively cancel an in-flight plan run and revoke any still-pending approval."""
    init_automation_planner_schema(custom_path)
    now_iso = _now_iso()
    active_run_id: Optional[str] = None
    with _PLAN_RUNTIME_LOCK:
        active_run_id = _ACTIVE_PLAN_RUN_BY_PLAN_ID.get(plan_id)
        if active_run_id and active_run_id in _ACTIVE_PLAN_RUN_CANCEL_EVENTS:
            _ACTIVE_PLAN_RUN_CANCEL_EVENTS[active_run_id].set()

    with get_db_connection(custom_path) as conn:
        if active_run_id:
            conn.execute(
                "UPDATE automation_plan_runs SET status = 'cancelled', error_message = 'Cancelled by user.', finished_at_utc = ? WHERE plan_run_id = ? AND status = 'running';",
                (now_iso, active_run_id),
            )
        conn.execute(
            "UPDATE automation_plans SET status = 'cancelled', updated_at_utc = ? WHERE plan_id = ?;",
            (now_iso, plan_id),
        )
        conn.execute(
            "UPDATE automation_approvals SET status = 'cancelled', approval_token_hash = NULL, decision_reason = 'Plan cancelled' WHERE subject_type = 'plan' AND subject_id = ? AND status IN ('pending','approved');",
            (plan_id,),
        )
        conn.commit()

    record_security_audit_event(
        event_type="automation_plan_cancelled",
        actor_id=actor_id,
        scope_required=PermissionScope.APP_OPERATIONS,
        endpoint=f"/automation/plans/{plan_id}/cancel",
        method="POST",
        status="cancelled",
        details=f"plan_id={plan_id} active_run_id={active_run_id or 'none'}",
        custom_db_path=custom_path,
    )
    return get_automation_plan(plan_id, custom_path=custom_path)


def get_plan_run(plan_run_id: str, custom_path: Optional[Path] = None) -> dict[str, Any]:
    init_automation_planner_schema(custom_path)
    with get_db_connection(custom_path) as conn:
        row = conn.execute(
            "SELECT * FROM automation_plan_runs WHERE plan_run_id = ?;",
            (plan_run_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Plan run '{plan_run_id}' not found.")
        cols = [
            "plan_run_id", "plan_id", "approval_id", "idempotency_key",
            "triggered_by", "status", "total_steps", "completed_steps",
            "current_step_id", "output_summary", "error_message",
            "started_at_utc", "finished_at_utc", "duration_ms",
        ]
        run_dict = dict(zip(cols, row)) if not isinstance(row, sqlite3.Row) else dict(row)
        step_rows = conn.execute(
            "SELECT * FROM automation_step_executions WHERE plan_run_id = ? ORDER BY step_order ASC;",
            (plan_run_id,),
        ).fetchall()

    step_cols = [
        "step_exec_id", "plan_run_id", "plan_id", "step_id", "step_order",
        "step_type", "target_platform", "status", "attempts", "output_summary",
        "output_details_json", "error_message", "started_at_utc", "finished_at_utc", "duration_ms",
    ]
    steps_out = []
    for sr in step_rows:
        sd = dict(zip(step_cols, sr)) if not isinstance(sr, sqlite3.Row) else dict(sr)
        steps_out.append(
            {
                "step_id": sd["step_id"],
                "step_order": sd["step_order"],
                "step_type": sd["step_type"],
                "target_platform": sd["target_platform"],
                "status": sd["status"],
                "attempts": sd["attempts"],
                "output_summary": sd["output_summary"],
                "output_details": json.loads(sd["output_details_json"] or "{}"),
                "error_message": sd["error_message"],
                "started_at_utc": sd["started_at_utc"],
                "finished_at_utc": sd["finished_at_utc"],
                "duration_ms": sd["duration_ms"],
            }
        )
    run_dict["steps"] = steps_out
    return run_dict


def list_plan_runs(plan_id: Optional[str] = None, limit: int = 25, custom_path: Optional[Path] = None) -> list[dict[str, Any]]:
    init_automation_planner_schema(custom_path)
    bounded = max(1, min(int(limit or 25), 100))
    with get_db_connection(custom_path) as conn:
        if plan_id:
            rows = conn.execute(
                "SELECT plan_run_id FROM automation_plan_runs WHERE plan_id = ? ORDER BY started_at_utc DESC LIMIT ?;",
                (plan_id, bounded),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT plan_run_id FROM automation_plan_runs ORDER BY started_at_utc DESC LIMIT ?;",
                (bounded,),
            ).fetchall()
    return [get_plan_run(r[0], custom_path=custom_path) for r in rows]
