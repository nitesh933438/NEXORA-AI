"""PostgreSQL + pgvector Production Migration & SQLite-to-Postgres Tooling for NEXORA AI (Phase 8).

Supports:
- Inspecting active database backend configuration (`DATABASE_URL` vs SQLite `NEXORA_DB_PATH`).
- Dry-run validation of SQLite source database tables, row counts, and migration SQL scripts.
- Idempotent migration execution into PostgreSQL (`psycopg` v3) using parameterized queries
  against an explicit allowlist of table names (no live server required during unit tests).
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional

try:
    from .database import DB_PATH, get_db_connection
except ImportError:
    from backend.app.database import DB_PATH, get_db_connection

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

# Explicit table migration order respecting foreign keys
MIGRATION_TABLES: tuple[str, ...] = (
    "conversations",
    "messages",
    "projects",
    "memories",
    "personal_memories",
    "paired_devices",
    "cloud_agent_tunnels",
    "companion_push_tokens",
    "companion_event_outbox",
    "cross_device_sync_state",
    "cross_device_offline_queue",
    "smart_reminders",
    "security_audit_events",
)


def is_postgres_dsn(dsn: Optional[str]) -> bool:
    clean = (dsn or "").strip().lower()
    return clean.startswith("postgresql://") or clean.startswith("postgres://")


def detect_database_backend(dsn_override: Optional[str] = None) -> dict[str, Any]:
    dsn = (dsn_override if dsn_override is not None else os.getenv("DATABASE_URL") or "").strip()
    try:
        import psycopg  # type: ignore  # noqa: F401
        psycopg_available = True
    except ImportError:
        psycopg_available = False

    if is_postgres_dsn(dsn):
        return {
            "backend": "postgresql",
            "configured_via": "DATABASE_URL",
            "psycopg_available": psycopg_available,
            "sqlite_fallback_path": str(DB_PATH),
        }
    return {
        "backend": "sqlite",
        "configured_via": "NEXORA_DB_PATH" if os.getenv("NEXORA_DB_PATH") else "default_sqlite_wal",
        "psycopg_available": psycopg_available,
        "sqlite_path": str(DB_PATH),
    }


def get_migration_files() -> list[Path]:
    if not MIGRATIONS_DIR.is_dir():
        return []
    return sorted(p for p in MIGRATIONS_DIR.glob("*.sql") if p.is_file())


def inspect_sqlite_source(sqlite_path: Optional[Path] = None) -> dict[str, Any]:
    target = Path(sqlite_path or DB_PATH)
    if not target.exists():
        return {"exists": False, "path": str(target), "tables": {}}

    counts: dict[str, int] = {}
    with sqlite3.connect(str(target)) as conn:
        existing_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in MIGRATION_TABLES:
            if table in existing_tables:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                counts[table] = int(cnt)
    return {
        "exists": True,
        "path": str(target),
        "tables": counts,
        "total_rows": sum(counts.values()),
    }


def build_migration_plan(
    *,
    source_sqlite_path: Optional[Path] = None,
    target_dsn: Optional[str] = None,
) -> dict[str, Any]:
    migrations = [p.name for p in get_migration_files()]
    source_info = inspect_sqlite_source(source_sqlite_path)
    backend_info = detect_database_backend(target_dsn)
    effective_dsn = (target_dsn if target_dsn is not None else os.getenv("DATABASE_URL") or "").strip()
    dsn_valid = is_postgres_dsn(effective_dsn)

    return {
        "dry_run": True,
        "target_backend": "postgresql" if dsn_valid else "unconfigured",
        "dsn_valid": dsn_valid,
        "psycopg_available": backend_info["psycopg_available"],
        "migration_scripts": migrations,
        "source_sqlite": source_info,
        "table_order": list(MIGRATION_TABLES),
        "ready_to_apply": bool(dsn_valid and backend_info["psycopg_available"] and migrations),
    }


def apply_postgres_migration(
    *,
    source_sqlite_path: Optional[Path] = None,
    target_dsn: Optional[str] = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Validate and optionally execute DDL + idempotent SQLite->PostgreSQL row copy."""
    plan = build_migration_plan(
        source_sqlite_path=source_sqlite_path,
        target_dsn=target_dsn,
    )
    if dry_run:
        return plan

    effective_dsn = (target_dsn if target_dsn is not None else os.getenv("DATABASE_URL") or "").strip()
    if not is_postgres_dsn(effective_dsn):
        raise ValueError("A valid postgresql:// or postgres:// DATABASE_URL is required when --apply is specified.")

    try:
        import psycopg  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "psycopg is not installed. Run `pip install -r backend/requirements.txt` on the deployment host."
        ) from exc

    migration_files = get_migration_files()
    if not migration_files:
        raise FileNotFoundError(f"No SQL migration scripts found in {MIGRATIONS_DIR}.")

    migrated_counts: dict[str, int] = {}
    with psycopg.connect(effective_dsn) as pg_conn:
        with pg_conn.cursor() as cur:
            for sql_file in migration_files:
                cur.execute(sql_file.read_text(encoding="utf-8"))
        pg_conn.commit()

        src = Path(source_sqlite_path or DB_PATH)
        if src.exists():
            with sqlite3.connect(str(src)) as sq_conn:
                sq_conn.row_factory = sqlite3.Row
                existing_tables = {
                    r[0]
                    for r in sq_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                for table in MIGRATION_TABLES:
                    if table not in existing_tables:
                        continue
                    rows = sq_conn.execute(f"SELECT * FROM {table}").fetchall()
                    if not rows:
                        migrated_counts[table] = 0
                        continue
                    cols = [c for c in rows[0].keys()]
                    with pg_conn.cursor() as pcur:
                        pcur.execute(
                            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                            (table,),
                        )
                        pg_cols = {r[0] for r in pcur.fetchall()}
                        shared_cols = [c for c in cols if c in pg_cols]
                        if not shared_cols:
                            continue
                        col_list = ", ".join(shared_cols)
                        placeholders = ", ".join(["%s"] * len(shared_cols))
                        stmt = (
                            f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
                            "ON CONFLICT DO NOTHING"
                        )
                        batch = [tuple(row[c] for c in shared_cols) for row in rows]
                        pcur.executemany(stmt, batch)
                        migrated_counts[table] = len(batch)
                pg_conn.commit()

    return {
        "dry_run": False,
        "status": "migrated",
        "migration_scripts": [p.name for p in migration_files],
        "migrated_counts": migrated_counts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NEXORA AI PostgreSQL Migration Utility")
    parser.add_argument("--source-sqlite", default=str(DB_PATH), help="Path to SQLite WAL database")
    parser.add_argument("--target-dsn", default=os.getenv("DATABASE_URL", ""), help="PostgreSQL DSN")
    parser.add_argument("--apply", action="store_true", help="Apply schema and copy rows (default is dry-run)")
    args = parser.parse_args()
    result = apply_postgres_migration(
        source_sqlite_path=Path(args.source_sqlite),
        target_dsn=args.target_dsn,
        dry_run=not args.apply,
    )
    print(json.dumps(result, indent=2))
