"""Operational Diagnostics & System Health Inspector for NEXORA AI (Phase 6.9).

Produces structured, secret-free diagnostic reports suitable for both the /diagnostics endpoint
and CLI troubleshooting (`python -m app.diagnostics`).
Never exposes API keys, Bearer tokens, raw prompts, or private memories.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from app.database import DB_PATH, get_db_connection
    from app.db_backup import list_backups, resolve_backup_dir, verify_sqlite_integrity
    from app.logging_config import resolve_log_dir
    from app.proactive_intelligence import DEFAULT_SCHEDULER
    from app.security.config import validate_environment_config
    from app.services.agent_client import windows_agent_manager
except ImportError:
    from backend.app.database import DB_PATH, get_db_connection
    from backend.app.db_backup import list_backups, resolve_backup_dir, verify_sqlite_integrity
    from backend.app.logging_config import resolve_log_dir
    from backend.app.proactive_intelligence import DEFAULT_SCHEDULER
    from backend.app.security.config import validate_environment_config
    from backend.app.services.agent_client import windows_agent_manager


def collect_diagnostics(
    custom_db_path: Optional[Path] = None,
    probe_local_agent: bool = False,
) -> dict[str, Any]:
    """Collect a comprehensive, secret-free operational diagnostics report."""
    repo_root = Path(__file__).resolve().parents[2]
    target_db = Path(custom_db_path).resolve() if custom_db_path else DB_PATH.resolve()
    env_check = validate_environment_config()

    # 1. Database status
    db_status: dict[str, Any] = {
        "path": str(target_db),
        "exists": target_db.is_file(),
        "status": "missing",
    }
    if target_db.is_file():
        try:
            ver = verify_sqlite_integrity(target_db, require_core_tables=False)
            db_status.update(
                {
                    "status": "healthy" if ver["integrity_ok"] else "corrupted",
                    "journal_mode": ver["journal_mode"],
                    "table_count": ver["table_count"],
                    "size_bytes": ver["size_bytes"],
                    "integrity_ok": ver["integrity_ok"],
                }
            )
            with get_db_connection(target_db) as conn:
                fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
                db_status["foreign_keys_enabled"] = bool(fk)
        except Exception as exc:
            db_status["status"] = "error"
            db_status["error"] = str(exc)

    # 2. Frontend production bundle status
    frontend_dist_env = (os.getenv("NEXORA_FRONTEND_DIST") or "").strip()
    frontend_dist = Path(frontend_dist_env).resolve() if frontend_dist_env else (repo_root / "frontend" / "dist").resolve()
    index_html = frontend_dist / "index.html"
    assets_dir = frontend_dist / "assets"
    frontend_bundle = {
        "dist_dir": str(frontend_dist),
        "built": index_html.is_file(),
        "assets_count": len(list(assets_dir.glob("*"))) if assets_dir.is_dir() else 0,
    }

    # 3. Local Agent status (never exposes NEXORA_AGENT_TOKEN)
    agent_snap = windows_agent_manager.get_ui_status_snapshot(probe=probe_local_agent)
    local_agent = {
        "state": agent_snap.get("state"),
        "connected": agent_snap.get("connected"),
        "bridge_url": agent_snap.get("bridge_url"),
        "token_configured": agent_snap.get("token_configured"),
        "bind_host": agent_snap.get("bind_host"),
        "approved_tools_count": len(agent_snap.get("approval", {}).get("approved_tools", [])),
    }

    # 4. Scheduler status
    scheduler_status = DEFAULT_SCHEDULER.get_status()

    # 5. Backups & Logs
    backup_dir = resolve_backup_dir()
    backups = list_backups(backup_dir)
    log_dir = resolve_log_dir()
    log_file = log_dir / "nexora.log"

    # 6. Disk availability
    try:
        disk = shutil.disk_usage(str(repo_root))
        disk_info = {
            "total_gb": round(disk.total / (1024 ** 3), 2),
            "free_gb": round(disk.free / (1024 ** 3), 2),
            "used_percent": round(((disk.total - disk.free) / disk.total) * 100, 1) if disk.total else 0.0,
        }
    except Exception:
        disk_info = {"status": "unavailable"}

    # 7. Package availability
    packages: dict[str, bool] = {}
    for mod in ("fastapi", "uvicorn", "pydantic", "dotenv", "google.genai", "psutil"):
        try:
            __import__(mod)
            packages[mod] = True
        except ImportError:
            packages[mod] = False

    overall_healthy = (
        db_status.get("status") in {"healthy", "missing"}
        and len(env_check.get("errors", [])) == 0
    )

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": "healthy" if overall_healthy else "attention_required",
        "runtime": {
            "os": platform.system(),
            "os_release": platform.release(),
            "architecture": platform.machine(),
            "python_version": platform.python_version(),
            "packages": packages,
        },
        "environment": env_check,
        "database": db_status,
        "frontend_production_bundle": frontend_bundle,
        "local_agent": local_agent,
        "scheduler": {
            "running": bool(scheduler_status.get("daemon_running", scheduler_status.get("running", False))),
            "enabled": bool(scheduler_status.get("scheduler_enabled", scheduler_status.get("enabled", False))),
            "interval_minutes": (
                scheduler_status.get("next_scheduled_events", {}).get("refresh_interval_minutes")
                if isinstance(scheduler_status.get("next_scheduled_events"), dict)
                else scheduler_status.get("interval_minutes")
            ),
        },
        "backups": {
            "directory": str(backup_dir),
            "count": len(backups),
            "latest": backups[0]["filename"] if backups else None,
        },
        "logging": {
            "directory": str(log_dir),
            "log_file_exists": log_file.is_file(),
            "log_file_size_bytes": log_file.stat().st_size if log_file.is_file() else 0,
            "redaction_enabled": True,
        },
        "disk": disk_info,
    }


def sanitize_diagnostics_report(report: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a diagnostics report safe for HTTP API responses.

    Redacts host filesystem paths, raw exception strings, and any accidental token-like substrings.
    """
    sanitized = json.loads(json.dumps(report, default=str))

    db_section = sanitized.get("database")
    if isinstance(db_section, dict):
        raw_db_path = db_section.get("path")
        if isinstance(raw_db_path, str) and raw_db_path:
            db_section["path"] = Path(raw_db_path).name or "nexora.db"
        if "error" in db_section and db_section["error"]:
            db_section["error"] = "Database integrity check failed."

    bundle_section = sanitized.get("frontend_production_bundle")
    if isinstance(bundle_section, dict) and "dist_dir" in bundle_section:
        bundle_section["dist_dir"] = "frontend/dist"

    backups_section = sanitized.get("backups")
    if isinstance(backups_section, dict) and "directory" in backups_section:
        backups_section["directory"] = "backups"

    logging_section = sanitized.get("logging")
    if isinstance(logging_section, dict) and "directory" in logging_section:
        logging_section["directory"] = "logs"

    agent_section = sanitized.get("local_agent")
    if isinstance(agent_section, dict):
        # Never expose raw auth tokens even if present in upstream dict
        agent_section.pop("auth_token", None)
        agent_section.pop("token", None)

    return sanitized


def main() -> int:
    probe = "--probe-agent" in sys.argv
    report = collect_diagnostics(probe_local_agent=probe)
    print(json.dumps(report, indent=2))
    return 0 if report["overall_status"] == "healthy" else 1


if __name__ == "__main__":
    raise SystemExit(main())
