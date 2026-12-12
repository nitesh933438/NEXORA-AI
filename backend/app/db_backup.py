"""SQLite-safe Backup, Integrity Verification, Retention & Restore Workflow for NEXORA AI (Phase 6.9).

Guarantees:
- Uses SQLite's native online Backup API (sqlite3.Connection.backup) for WAL-consistent snapshots.
- Never includes .env files, API keys, or secrets in backup bundles.
- Verifies PRAGMA integrity_check and core schema tables before reporting backup success.
- Prevents accidental overwrite during restore and ALWAYS takes a pre-restore safety backup first.
- Stores backups outside temporary build directories (defaults to <project_root>/backups).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from app.database import BUSY_TIMEOUT_MS, DB_PATH, get_db_connection
except ImportError:
    from backend.app.database import BUSY_TIMEOUT_MS, DB_PATH, get_db_connection

logger = logging.getLogger("nexora.backup")

DEFAULT_RETENTION_COUNT = 10
CORE_REQUIRED_TABLES = {"conversations", "messages", "memories"}


class BackupValidationError(ValueError):
    """Raised when a backup or restore operation fails validation or integrity checks."""


def resolve_backup_dir(custom_backup_dir: Optional[Path | str] = None) -> Path:
    """Resolve persistent backup directory outside temporary build directories."""
    if custom_backup_dir:
        return Path(custom_backup_dir).expanduser().resolve()
    env_dir = (os.getenv("NEXORA_BACKUP_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    repo_root = Path(__file__).resolve().parents[2]
    return (repo_root / "backups").resolve()


def resolve_retention_count(retention_override: Optional[int] = None) -> int:
    if retention_override is not None:
        return max(1, min(int(retention_override), 365))
    try:
        val = int(os.getenv("NEXORA_BACKUP_RETENTION_COUNT", str(DEFAULT_RETENTION_COUNT)))
    except ValueError:
        val = DEFAULT_RETENTION_COUNT
    return max(1, min(val, 365))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sqlite_integrity(db_path: Path, require_core_tables: bool = True) -> dict[str, Any]:
    """Run SQLite PRAGMA integrity_check and inspect schema tables and row counts."""
    target = Path(db_path).resolve()
    if not target.is_file():
        raise BackupValidationError(f"Database file does not exist: {target}")
    if target.stat().st_size == 0:
        raise BackupValidationError(f"Database file is empty (0 bytes): {target}")

    conn = sqlite3.connect(str(target), timeout=BUSY_TIMEOUT_MS / 1000.0)
    try:
        conn.row_factory = sqlite3.Row
        integrity_rows = [r[0] for r in conn.execute("PRAGMA integrity_check;").fetchall()]
        integrity_ok = len(integrity_rows) == 1 and str(integrity_rows[0]).lower() == "ok"

        quick_rows = [r[0] for r in conn.execute("PRAGMA quick_check;").fetchall()]
        quick_ok = len(quick_rows) == 1 and str(quick_rows[0]).lower() == "ok"

        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0])

        table_rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        ).fetchall()
        tables = [str(r[0]) for r in table_rows]

        missing_core = sorted(CORE_REQUIRED_TABLES - set(tables))
        if require_core_tables and missing_core:
            raise BackupValidationError(
                f"SQLite file is missing required NEXORA core tables: {', '.join(missing_core)}"
            )

        row_counts: dict[str, int] = {}
        for tbl in tables:
            # Table names come strictly from sqlite_master; quote identifier safely
            safe_ident = '"' + tbl.replace('"', '""') + '"'
            row_counts[tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {safe_ident};").fetchone()[0])

        if not integrity_ok or not quick_ok:
            raise BackupValidationError(f"SQLite integrity check failed: {integrity_rows}")

        return {
            "path": str(target),
            "integrity_ok": integrity_ok,
            "quick_check_ok": quick_ok,
            "journal_mode": journal_mode,
            "table_count": len(tables),
            "tables": tables,
            "row_counts": row_counts,
            "size_bytes": target.stat().st_size,
            "sha256": _sha256_file(target),
        }
    finally:
        conn.close()


def prune_old_backups(
    backup_dir: Path,
    retention_count: Optional[int] = None,
    prefix: str = "nexora-backup-",
) -> list[str]:
    """Prune oldest timestamped backups exceeding retention_count (never removes newest backup)."""
    keep = resolve_retention_count(retention_override=retention_count)
    if not backup_dir.is_dir():
        return []

    candidates = sorted(
        backup_dir.glob(f"{prefix}*.db"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    removed: list[str] = []
    for old_file in candidates[keep:]:
        try:
            old_file.unlink(missing_ok=True)
            meta_file = old_file.with_suffix(".meta.json")
            meta_file.unlink(missing_ok=True)
            removed.append(old_file.name)
        except OSError as exc:
            logger.warning("Failed to prune old backup %s: %s", old_file.name, exc)
    return removed


def create_sqlite_backup(
    source_db_path: Optional[Path | str] = None,
    backup_dir: Optional[Path | str] = None,
    prefix: str = "nexora-backup",
    retention_count: Optional[int] = None,
    apply_retention: bool = True,
) -> dict[str, Any]:
    """Create a WAL-consistent, integrity-verified timestamped SQLite backup."""
    src_path = Path(source_db_path).resolve() if source_db_path else DB_PATH.resolve()
    if not src_path.is_file():
        raise BackupValidationError(f"Source database does not exist: {src_path}")

    dest_dir = resolve_backup_dir(backup_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")[:-3]
    # A random suffix prevents concurrent backup requests in the same millisecond
    # from sharing a temporary or final path.
    backup_filename = f"{prefix}-{timestamp}-{uuid.uuid4().hex[:12]}.db"
    dest_path = dest_dir / backup_filename
    temp_dest_path = dest_dir / f".{backup_filename}.tmp"

    src_conn = get_db_connection(src_path)
    try:
        # Flush WAL frames cleanly if possible without blocking active writers
        try:
            src_conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
        except sqlite3.OperationalError:
            pass

        dst_conn = sqlite3.connect(str(temp_dest_path), timeout=BUSY_TIMEOUT_MS / 1000.0)
        try:
            # Online SQLite Backup API guarantees transactional & WAL consistency
            src_conn.backup(dst_conn, pages=256, sleep=0.01)
            dst_conn.commit()
        finally:
            dst_conn.close()
    except Exception:
        temp_dest_path.unlink(missing_ok=True)
        raise
    finally:
        src_conn.close()

    # Validate backup integrity BEFORE promoting temp file to final backup path
    try:
        verification = verify_sqlite_integrity(temp_dest_path, require_core_tables=True)
    except Exception:
        temp_dest_path.unlink(missing_ok=True)
        raise

    temp_dest_path.replace(dest_path)
    verification["path"] = str(dest_path)

    metadata = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "backup_file": dest_path.name,
        "backup_path": str(dest_path),
        "source_db_name": src_path.name,
        "size_bytes": verification["size_bytes"],
        "sha256": verification["sha256"],
        "integrity_ok": verification["integrity_ok"],
        "table_count": verification["table_count"],
        "row_counts": verification["row_counts"],
        "contains_secrets": False,
    }
    meta_path = dest_path.with_suffix(".meta.json")
    meta_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    pruned: list[str] = []
    if apply_retention:
        pruned = prune_old_backups(dest_dir, retention_count=retention_count, prefix=f"{prefix}-")

    logger.info(
        "Created verified SQLite backup: file=%s size_bytes=%d tables=%d",
        dest_path.name,
        verification["size_bytes"],
        verification["table_count"],
    )
    return {
        "status": "ok",
        "backup_path": str(dest_path),
        "metadata_path": str(meta_path),
        "verification": verification,
        "pruned_backups": pruned,
    }


def list_backups(backup_dir: Optional[Path | str] = None) -> list[dict[str, Any]]:
    """List available timestamped SQLite backups ordered newest first."""
    dest_dir = resolve_backup_dir(backup_dir)
    if not dest_dir.is_dir():
        return []

    results: list[dict[str, Any]] = []
    for db_file in sorted(dest_dir.glob("*.db"), key=lambda p: (p.stat().st_mtime, p.name), reverse=True):
        meta_file = db_file.with_suffix(".meta.json")
        meta: dict[str, Any] = {}
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        results.append(
            {
                "filename": db_file.name,
                "path": str(db_file),
                "size_bytes": db_file.stat().st_size,
                "created_at_utc": meta.get("created_at_utc"),
                "sha256": meta.get("sha256"),
                "table_count": meta.get("table_count"),
                "integrity_ok": meta.get("integrity_ok"),
            }
        )
    return results


def restore_sqlite_backup(
    backup_file: Path | str,
    target_db_path: Optional[Path | str] = None,
    backup_dir: Optional[Path | str] = None,
    allow_overwrite: bool = False,
) -> dict[str, Any]:
    """Safely restore a verified SQLite backup into target_db_path.

    Safety rules:
    1. Source backup MUST exist and pass PRAGMA integrity_check first.
    2. If target_db_path already exists and allow_overwrite=False, refuses to overwrite.
    3. If target_db_path already exists and allow_overwrite=True, ALWAYS creates a timestamped
       pre-restore safety backup before modifying the target database.
    4. Uses SQLite online backup API to restore cleanly and re-enables WAL mode.
    5. Verifies restored target database integrity before returning success.
    """
    src_backup = Path(backup_file).expanduser().resolve()
    if not src_backup.is_file():
        raise BackupValidationError(f"Backup file not found: {src_backup}")

    # 1. Verify source backup integrity before touching anything
    source_verification = verify_sqlite_integrity(src_backup, require_core_tables=True)

    target_path = Path(target_db_path).resolve() if target_db_path else DB_PATH.resolve()
    if src_backup == target_path:
        raise BackupValidationError("Restore source and target must be different database files.")
    target_path.parent.mkdir(parents=True, exist_ok=True)

    pre_restore_backup: Optional[dict[str, Any]] = None
    if target_path.exists():
        if not allow_overwrite:
            raise BackupValidationError(
                f"Target database already exists at '{target_path}'. "
                "Pass --force (allow_overwrite=True) to confirm restore. "
                "A pre-restore safety backup will be created automatically before overwriting."
            )
        # 3. Always create pre-restore safety snapshot before overwriting existing DB
        pre_restore_backup = create_sqlite_backup(
            source_db_path=target_path,
            backup_dir=backup_dir,
            prefix="pre-restore-safety",
            apply_retention=False,
        )

    # 4. Perform SQLite-safe restore into target database
    src_conn = sqlite3.connect(str(src_backup), timeout=BUSY_TIMEOUT_MS / 1000.0)
    try:
        dst_conn = sqlite3.connect(str(target_path), timeout=BUSY_TIMEOUT_MS / 1000.0)
        try:
            dst_conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS};")
            src_conn.backup(dst_conn, pages=256, sleep=0.01)
            dst_conn.execute("PRAGMA journal_mode = WAL;")
            dst_conn.execute("PRAGMA foreign_keys = ON;")
            dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            dst_conn.commit()
        finally:
            dst_conn.close()
    finally:
        src_conn.close()

    # 5. Verify restored database integrity
    restored_verification = verify_sqlite_integrity(target_path, require_core_tables=True)

    logger.info(
        "Restored SQLite database cleanly from %s into %s (tables=%d)",
        src_backup.name,
        target_path.name,
        restored_verification["table_count"],
    )
    return {
        "status": "ok",
        "restored_from": str(src_backup),
        "target_db": str(target_path),
        "pre_restore_backup_path": pre_restore_backup["backup_path"] if pre_restore_backup else None,
        "source_verification": source_verification,
        "restored_verification": restored_verification,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="NEXORA AI SQLite Backup & Restore Utility")
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="Create a verified WAL-safe SQLite backup.")
    p_backup.add_argument("--db", default=None, help="Path to source SQLite DB (defaults to NEXORA_DB_PATH).")
    p_backup.add_argument("--backup-dir", default=None, help="Directory to store backups.")
    p_backup.add_argument("--retention", type=int, default=None, help="Number of backups to keep.")

    p_restore = sub.add_parser("restore", help="Restore a verified SQLite backup with pre-restore safety snapshot.")
    p_restore.add_argument("backup_file", help="Path to the .db backup file to restore.")
    p_restore.add_argument("--db", default=None, help="Target SQLite DB path (defaults to NEXORA_DB_PATH).")
    p_restore.add_argument("--backup-dir", default=None, help="Directory for pre-restore safety backup.")
    p_restore.add_argument("--force", action="store_true", help="Explicitly confirm overwriting an existing database.")

    p_verify = sub.add_parser("verify", help="Run PRAGMA integrity_check on a database or backup file.")
    p_verify.add_argument("db_file", help="Path to the .db file to verify.")

    p_list = sub.add_parser("list", help="List available backups.")
    p_list.add_argument("--backup-dir", default=None, help="Backup directory to inspect.")

    args = parser.parse_args(argv)
    try:
        if args.command == "backup":
            res = create_sqlite_backup(
                source_db_path=args.db,
                backup_dir=args.backup_dir,
                retention_count=args.retention,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "restore":
            res = restore_sqlite_backup(
                backup_file=args.backup_file,
                target_db_path=args.db,
                backup_dir=args.backup_dir,
                allow_overwrite=args.force,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "verify":
            res = verify_sqlite_integrity(Path(args.db_file), require_core_tables=True)
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "list":
            res = list_backups(backup_dir=args.backup_dir)
            print(json.dumps({"backups": res, "count": len(res)}, indent=2))
            return 0
    except BackupValidationError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
