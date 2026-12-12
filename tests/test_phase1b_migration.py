"""Phase 1B Isolated Database Migration & Rollback Test Suite (15 Required Scenarios).

Strictly isolated: uses tempfile.TemporaryDirectory() only — never reads or writes
production `backend/nexora.db` or any production JSON store.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from backend.app.database import init_db
from backend.app.knowledge_base import init_knowledge_schema
from backend.app.migrate_legacy_store import LEGACY_COLLECTIONS, migrate_legacy_store
from backend.app.personal_intelligence import init_personal_intelligence_schema
from backend.app.proactive_intelligence import init_proactive_intelligence_schema
from backend.app.security.auth import init_security_schema
from backend.app.task_intelligence import init_task_intelligence_schema

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "legacy_store_complete.json"


def _sha256_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _init_full_isolated_db(db_path: Path) -> None:
    init_db(db_path)
    init_security_schema(db_path)
    init_knowledge_schema(db_path)
    init_personal_intelligence_schema(db_path)
    init_task_intelligence_schema(db_path)
    init_proactive_intelligence_schema(db_path)


class Phase1BMigrationTests(unittest.TestCase):
    def test_01_08_09_14_15_complete_migration_fks_timestamps_and_integrity(self) -> None:
        """Tests #1 (Complete), #8 (FK relationships), #9 (Timestamps), #14 (integrity_check), #15 (foreign_key_check)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "isolated.db"
            json_path = tmp_dir / "store.json"
            shutil.copy2(FIXTURE_PATH, json_path)
            src_hash_before = _sha256_bytes(json_path)

            res = migrate_legacy_store(json_path, db_path)
            self.assertEqual(res["status"], "COMPLETED")
            self.assertTrue(res["db_modified"])
            self.assertEqual(res["total_imported"], 19)  # 17 collections + extra task + extra message

            # Original JSON never modified, archived, or renamed
            self.assertTrue(json_path.is_file())
            self.assertEqual(_sha256_bytes(json_path), src_hash_before)

            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            try:
                # 14 & 15. SQLite integrity_check and foreign_key_check
                integ = [r[0] for r in conn.execute("PRAGMA integrity_check;").fetchall()]
                self.assertEqual(integ, ["ok"])
                fk_err = conn.execute("PRAGMA foreign_key_check;").fetchall()
                self.assertEqual(fk_err, [])

                # 9. Timestamp & ID preservation checks
                conv = conn.execute("SELECT * FROM conversations WHERE id='conv-alpha-001'").fetchone()
                self.assertIsNotNone(conv)
                self.assertEqual(conv["created_at"], "2026-11-11T09:00:00.000Z")
                self.assertEqual(conv["updated_at"], "2026-11-11T09:12:00.000Z")

                msgs = conn.execute("SELECT * FROM messages ORDER BY id").fetchall()
                self.assertEqual([m["id"] for m in msgs], [101, 102])
                self.assertEqual(msgs[0]["created_at"], "2026-11-11T09:00:30.000Z")

                # 8. Foreign-key relationships across tasks, dependencies, runs, steps, knowledge associations, active project
                setting = conn.execute("SELECT value FROM intelligence_settings WHERE key='active_project_id'").fetchone()
                self.assertEqual(setting["value"], "proj-nexora-core")

                deps = conn.execute("SELECT task_id, depends_on_task_id FROM task_dependencies").fetchall()
                self.assertEqual([(d["task_id"], d["depends_on_task_id"]) for d in deps], [("task-child-002", "task-parent-001")])

                steps = conn.execute("SELECT * FROM task_execution_steps WHERE run_id='run-001'").fetchall()
                self.assertEqual(len(steps), 1)
                self.assertEqual(steps[0]["tool_name"], "get_project_context")

                kb_map = conn.execute(
                    "SELECT * FROM legacy_migration_records WHERE collection_name='knowledgeItems' AND source_id='kb_abc123def456'"
                ).fetchone()
                self.assertIsNotNone(kb_map)
                assoc = conn.execute(
                    "SELECT * FROM project_associations WHERE project_id='proj-nexora-core' AND entity_type='knowledge_item'"
                ).fetchone()
                self.assertIsNotNone(assoc)
                self.assertEqual(assoc["entity_id"], kb_map["dest_id"])

                prefs = conn.execute("SELECT * FROM intelligence_preferences WHERE id=1").fetchone()
                self.assertEqual(prefs["timezone"], "Asia/Kolkata")
                self.assertEqual(prefs["scheduler_enabled"], 1)
            finally:
                conn.close()

    def test_02_empty_collections(self) -> None:
        """Test #2: Empty collections complete cleanly with zero imported rows."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "empty.db"
            json_path = tmp_dir / "empty.json"
            payload = {k: ([] if k not in {"activeProjectId", "intelligencePreferences"} else None) for k in LEGACY_COLLECTIONS}
            json_path.write_text(json.dumps(payload), encoding="utf-8")

            res = migrate_legacy_store(json_path, db_path)
            self.assertEqual(res["status"], "COMPLETED")
            self.assertEqual(res["total_imported"], 0)
            self.assertEqual(res["issues"], [])

    def test_03_missing_optional_collections(self) -> None:
        """Test #3: Store JSON containing only a subset of collections succeeds."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "partial.db"
            json_path = tmp_dir / "partial.json"
            json_path.write_text(
                json.dumps({"memories": [{"id": 5, "content": "Subset memory", "created_at": "2026-11-12T00:00:00Z"}]}),
                encoding="utf-8",
            )
            res = migrate_legacy_store(json_path, db_path)
            self.assertEqual(res["status"], "COMPLETED")
            self.assertEqual(res["imported_counts"], {"memories": 1})

    def test_04_missing_json_file_returns_not_applicable(self) -> None:
        """Test #4: Missing legacy JSON returns NOT_APPLICABLE and does not create DB."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "unused.db"
            missing_json = tmp_dir / "does-not-exist.json"

            res = migrate_legacy_store(missing_json, db_path)
            self.assertEqual(res["status"], "NOT_APPLICABLE")
            self.assertFalse(res["db_modified"])
            self.assertFalse(db_path.exists())

    def test_05_malformed_json_fails_cleanly(self) -> None:
        """Test #5: Malformed JSON returns FAILED without creating or touching DB."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "db.db"
            bad_json = tmp_dir / "bad.json"
            bad_json.write_text("{not valid json!!!", encoding="utf-8")

            res = migrate_legacy_store(bad_json, db_path)
            self.assertEqual(res["status"], "FAILED")
            self.assertFalse(res["db_modified"])
            self.assertFalse(db_path.exists())

    def test_06_malformed_and_invalid_individual_records_reported(self) -> None:
        """Test #6: Malformed, secret-bearing, or dangling FK records are rejected explicitly while valid siblings succeed."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "mixed.db"
            json_path = tmp_dir / "mixed.json"
            json_path.write_text(
                json.dumps(
                    {
                        "conversations": [{"id": "c1", "title": "Good", "created_at": "2026-11-12T00:00:00Z", "updated_at": "2026-11-12T00:00:00Z"}],
                        "messages": [
                            "not-an-object",
                            {"id": 1, "conversation_id": "missing-conv", "role": "user", "content": "Orphan", "created_at": "2026-11-12T00:01:00Z"},
                            {"id": 2, "conversation_id": "c1", "role": "system", "content": "Bad role", "created_at": "2026-11-12T00:01:00Z"},
                            {"id": 3, "conversation_id": "c1", "role": "user", "content": "Valid msg", "created_at": "2026-11-12T00:02:00Z"},
                        ],
                        "memories": [
                            {"id": 1, "content": "api_key=sk-1234567890abcdefghijklmnop", "created_at": "2026-11-12T00:00:00Z"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res = migrate_legacy_store(json_path, db_path)
            self.assertEqual(res["status"], "COMPLETED_WITH_ISSUES")
            self.assertEqual(res["imported_counts"].get("conversations"), 1)
            self.assertEqual(res["imported_counts"].get("messages"), 1)
            self.assertEqual(res["imported_counts"].get("memories", 0), 0)
            self.assertEqual(len(res["issues"]), 4)

    def test_07_duplicate_identifiers_and_10_repeat_idempotency(self) -> None:
        """Tests #7 (Duplicate identifiers inside JSON) & #10 (Repeatable idempotent migration)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "idempotent.db"
            json_path = tmp_dir / "dup.json"
            data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
            # Add duplicate project inside JSON array
            data["projects"].append(dict(data["projects"][0]))
            json_path.write_text(json.dumps(data), encoding="utf-8")

            first = migrate_legacy_store(json_path, db_path)
            self.assertEqual(first["status"], "COMPLETED")
            self.assertEqual(first["skipped_existing_counts"].get("projects"), 1)
            self.assertEqual(first["total_imported"], 19)

            # Second run must insert 0 rows and skip all 19 previously imported items + duplicate
            second = migrate_legacy_store(json_path, db_path)
            self.assertEqual(second["total_imported"], 0)
            self.assertEqual(second["total_skipped_or_conflicts"], 20)

            conn = sqlite3.connect(str(db_path))
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0], 2)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 2)
            finally:
                conn.close()

    def test_11_transaction_rollback_after_simulated_failure(self) -> None:
        """Test #11: Simulated failure mid-migration rolls back ALL earlier collections atomically."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "rollback.db"
            json_path = tmp_dir / "store.json"
            shutil.copy2(FIXTURE_PATH, json_path)
            _init_full_isolated_db(db_path)

            # Pre-seed an existing memory that must survive rollback untouched
            c = sqlite3.connect(str(db_path))
            c.execute(
                "INSERT INTO memories(id, content, created_at) VALUES (1, 'Pre-existing memory', '2026-10-01T00:00:00Z')"
            )
            c.commit()
            c.close()

            res = migrate_legacy_store(
                json_path,
                db_path,
                inject_failure_after_collection="tasks",
            )
            self.assertEqual(res["status"], "ROLLED_BACK")
            self.assertFalse(res["db_modified"])
            self.assertEqual(res["total_imported"], 0)

            conn = sqlite3.connect(str(db_path))
            try:
                for tbl in ("projects", "conversations", "messages", "knowledge_items", "tasks", "task_plans", "legacy_migration_runs"):
                    self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0], 0, f"{tbl} leaked rows after rollback!")
                mems = conn.execute("SELECT id, content FROM memories").fetchall()
                self.assertEqual(mems, [(1, "Pre-existing memory")])
                self.assertEqual([r[0] for r in conn.execute("PRAGMA integrity_check;").fetchall()], ["ok"])
            finally:
                conn.close()

    def test_12_dry_run_makes_zero_database_modifications(self) -> None:
        """Test #12: Dry-run reports planned imports/issues with zero bytes changed in SQLite."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "dry.db"
            json_path = tmp_dir / "store.json"
            shutil.copy2(FIXTURE_PATH, json_path)
            _init_full_isolated_db(db_path)

            # Ensure WAL checkpoint so main DB file is deterministic before hashing
            c = sqlite3.connect(str(db_path))
            c.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            c.close()
            before_sha = _sha256_bytes(db_path)

            res = migrate_legacy_store(json_path, db_path, dry_run=True)
            self.assertEqual(res["status"], "DRY_RUN_OK")
            self.assertFalse(res["db_modified"])
            self.assertEqual(res["total_imported"], 19)

            after_sha = _sha256_bytes(db_path)
            self.assertEqual(before_sha, after_sha)

            # Dry-run on non-existent DB also does not create a DB file
            non_existent_db = tmp_dir / "never_created.db"
            res2 = migrate_legacy_store(json_path, non_existent_db, dry_run=True)
            self.assertEqual(res2["status"], "DRY_RUN_OK")
            self.assertFalse(non_existent_db.exists())

    def test_13_existing_sqlite_records_remain_unchanged(self) -> None:
        """Test #13: Pre-existing SQLite records and custom settings are never overwritten."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "existing.db"
            json_path = tmp_dir / "store.json"
            shutil.copy2(FIXTURE_PATH, json_path)
            _init_full_isolated_db(db_path)

            # Seed pre-existing SQLite records matching conflicting PKs + custom preferences + unrelated row
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(
                    "INSERT INTO projects(id, title, description, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    ("proj-nexora-core", "ORIGINAL SQLITE PROJECT", "Keep me unchanged", "active", "2026-10-01T00:00:00Z", "2026-10-01T00:00:00Z"),
                )
                conn.execute(
                    "INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    ("conv-existing-only", "Untouched Conversation", "2026-10-02T00:00:00Z", "2026-10-02T00:00:00Z"),
                )
                conn.execute(
                    "INSERT INTO intelligence_settings(key, value, updated_at) VALUES ('active_project_id', 'proj-nexora-core', '2026-10-01T00:00:00Z')"
                )
                conn.execute(
                    "UPDATE intelligence_preferences SET timezone='America/New_York', updated_at='2026-10-05T00:00:00Z' WHERE id=1"
                )
                conn.commit()
            finally:
                conn.close()

            res = migrate_legacy_store(json_path, db_path)
            self.assertEqual(res["status"], "COMPLETED")
            # Conflicting project, activeProjectId, and non-default preferences must be skipped
            self.assertEqual(res["skipped_existing_counts"].get("projects"), 1)
            self.assertEqual(res["skipped_existing_counts"].get("activeProjectId"), 1)
            self.assertEqual(res["skipped_existing_counts"].get("intelligencePreferences"), 1)

            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            try:
                proj = conn.execute("SELECT title, description FROM projects WHERE id='proj-nexora-core'").fetchone()
                self.assertEqual(proj["title"], "ORIGINAL SQLITE PROJECT")
                self.assertEqual(proj["description"], "Keep me unchanged")

                conv = conn.execute("SELECT title FROM conversations WHERE id='conv-existing-only'").fetchone()
                self.assertEqual(conv["title"], "Untouched Conversation")

                prefs = conn.execute("SELECT timezone FROM intelligence_preferences WHERE id=1").fetchone()
                self.assertEqual(prefs["timezone"], "America/New_York")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
