"""Phase 42 database configuration, transaction, and backup concurrency regressions."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from backend.app.database import _resolve_busy_timeout_ms, db, get_db_connection, init_db
from backend.app.db_backup import (
    BackupValidationError,
    create_sqlite_backup,
    restore_sqlite_backup,
    verify_sqlite_integrity,
)


class Phase42DatabaseReliabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "nexora.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_busy_timeout_configuration_is_validated(self) -> None:
        self.assertEqual(_resolve_busy_timeout_ms("15000"), 15000)
        self.assertEqual(_resolve_busy_timeout_ms("1"), 1)
        self.assertEqual(_resolve_busy_timeout_ms("300000"), 300000)
        for invalid in ("", "abc", "0", "-1", "300001"):
            with self.subTest(value=invalid):
                with self.assertRaises(RuntimeError):
                    _resolve_busy_timeout_ms(invalid)

    def test_transaction_context_rolls_back_on_exception(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "force rollback"):
            with db(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO memories(content, created_at) VALUES (?, ?)",
                    ("must roll back", "2026-12-09T00:00:00Z"),
                )
                raise RuntimeError("force rollback")

        with get_db_connection(self.db_path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE content = ?",
                ("must roll back",),
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_concurrent_backups_use_distinct_verified_files(self) -> None:
        backup_dir = self.root / "backups"
        results: list[dict] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def worker() -> None:
            try:
                result = create_sqlite_backup(
                    source_db_path=self.db_path,
                    backup_dir=backup_dir,
                    apply_retention=False,
                )
                with lock:
                    results.append(result)
            except Exception as exc:
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 6)
        paths = [item["backup_path"] for item in results]
        self.assertEqual(len(paths), len(set(paths)))
        for path in paths:
            self.assertTrue(Path(path).is_file())
            self.assertTrue(verify_sqlite_integrity(Path(path))["integrity_ok"])

    def test_restore_rejects_same_source_and_target_before_modification(self) -> None:
        backup_dir = self.root / "backups"
        backup = create_sqlite_backup(
            source_db_path=self.db_path,
            backup_dir=backup_dir,
            apply_retention=False,
        )
        backup_path = Path(backup["backup_path"])

        with self.assertRaisesRegex(BackupValidationError, "must be different"):
            restore_sqlite_backup(
                backup_path,
                target_db_path=backup_path,
                backup_dir=backup_dir,
                allow_overwrite=True,
            )

        safety_backups = list(backup_dir.glob("pre-restore-safety-*.db"))
        self.assertEqual(safety_backups, [])
        self.assertTrue(verify_sqlite_integrity(backup_path)["integrity_ok"])


if __name__ == "__main__":
    unittest.main()
