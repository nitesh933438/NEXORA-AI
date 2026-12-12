"""Phase 1A Runtime, Port Resolution, and Backup Integrity Tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from backend.app.database import init_db
from backend.app.db_backup import (
    BackupValidationError,
    create_sqlite_backup,
    restore_sqlite_backup,
    verify_sqlite_integrity,
)
from backend.app.security.config import (
    DEFAULT_NEXORA_HOST,
    DEFAULT_NEXORA_PORT,
    get_allowed_origins,
    resolve_nexora_host,
    resolve_nexora_port,
    validate_environment_config,
)
from backend.run_production import resolve_bind_address


class Phase1ARuntimeAndBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("NEXORA_HOST", "NEXORA_PORT", "NEXORA_ALLOW_REMOTE_BIND")
        }

    def tearDown(self) -> None:
        for k, val in self._orig_env.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val

    def test_port_resolution_defaults_and_overrides(self) -> None:
        os.environ.pop("NEXORA_PORT", None)
        os.environ.pop("NEXORA_HOST", None)
        self.assertEqual(resolve_nexora_host(), DEFAULT_NEXORA_HOST)
        self.assertEqual(resolve_nexora_port(), DEFAULT_NEXORA_PORT)

        os.environ["NEXORA_PORT"] = "8001"
        self.assertEqual(resolve_nexora_port(), 8001)
        origins = get_allowed_origins()
        self.assertIn("http://127.0.0.1:8001", origins)
        self.assertIn("http://localhost:8001", origins)
        self.assertIn("http://127.0.0.1:8000", origins)

        host, port = resolve_bind_address()
        self.assertEqual((host, port), ("127.0.0.1", 8001))

    def test_invalid_port_and_non_loopback_guards(self) -> None:
        os.environ["NEXORA_PORT"] = "not-a-port"
        with self.assertRaises(RuntimeError):
            resolve_nexora_port()
        summary = validate_environment_config()
        self.assertFalse(summary["valid"])
        self.assertTrue(summary["errors"])

        os.environ["NEXORA_PORT"] = "70000"
        with self.assertRaises(RuntimeError):
            resolve_nexora_port()

        os.environ["NEXORA_PORT"] = "8000"
        os.environ["NEXORA_HOST"] = "0.0.0.0"
        os.environ.pop("NEXORA_ALLOW_REMOTE_BIND", None)
        with self.assertRaises(RuntimeError):
            resolve_bind_address()

    def test_sqlite_backup_verify_and_safe_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "sample.db"
            backup_dir = tmp / "backups"
            init_db(db_path)

            res = create_sqlite_backup(source_db_path=db_path, backup_dir=backup_dir)
            self.assertEqual(res["status"], "ok")
            backup_file = Path(res["backup_path"])
            self.assertTrue(backup_file.is_file())
            self.assertTrue(res["verification"]["integrity_ok"])

            ver = verify_sqlite_integrity(backup_file, require_core_tables=True)
            self.assertTrue(ver["integrity_ok"])

            with self.assertRaises(BackupValidationError):
                restore_sqlite_backup(backup_file, target_db_path=db_path, backup_dir=backup_dir, allow_overwrite=False)

            restored = restore_sqlite_backup(
                backup_file,
                target_db_path=db_path,
                backup_dir=backup_dir,
                allow_overwrite=True,
            )
            self.assertEqual(restored["status"], "ok")
            self.assertIsNotNone(restored["pre_restore_backup_path"])
            self.assertTrue(Path(restored["pre_restore_backup_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
