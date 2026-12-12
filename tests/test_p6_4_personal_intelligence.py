"""Unit tests for Phase 6.4 Personal Intelligence, Context Awareness & Adaptive AI Memory."""

import tempfile
import unittest
from pathlib import Path

from backend.app.personal_intelligence import (
    init_personal_intelligence_schema,
    create_project,
    get_project,
    list_projects,
    update_project,
    delete_project,
    set_active_project_id,
    get_active_project_id,
    create_personal_memory,
    list_personal_memories,
    update_personal_memory,
    delete_personal_memory,
    archive_personal_memory,
    resolve_memory_conflict,
    detect_memory_suggestions,
    assemble_adaptive_context,
)


class TestPhase64PersonalIntelligence(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_nexora_p64.db"
        init_personal_intelligence_schema(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_01_project_crud_and_active_switching(self) -> None:
        proj = create_project(
            title="NEXORA Expansion",
            description="Building Phase 6.4 personal intelligence",
            status="active",
            goals=["Implement memory layers", "Ensure 100% test pass"],
            custom_path=self.db_path,
        )
        self.assertTrue(proj["id"])
        self.assertEqual(proj["title"], "NEXORA Expansion")
        self.assertEqual(proj["goals"], ["Implement memory layers", "Ensure 100% test pass"])

        # Test active project switching
        self.assertIsNone(get_active_project_id(self.db_path))
        set_active_project_id(proj["id"], self.db_path)
        self.assertEqual(get_active_project_id(self.db_path), proj["id"])

        # Update project
        updated = update_project(proj["id"], status="paused", custom_path=self.db_path)
        self.assertEqual(updated["status"], "paused")

        # List projects
        paused_list = list_projects(status="paused", custom_path=self.db_path)
        self.assertEqual(len(paused_list), 1)

        # Delete project clears active ID
        delete_project(proj["id"], self.db_path)
        self.assertIsNone(get_active_project_id(self.db_path))

    def test_02_personal_memory_crud_and_approval(self) -> None:
        mem = create_personal_memory(
            content="User prefers Python for backend and TypeScript for frontend.",
            category="user_preferences",
            user_approval_status="approved",
            custom_path=self.db_path,
        )
        self.assertTrue(mem["id"])
        self.assertEqual(mem["user_approval_status"], "approved")

        mems = list_personal_memories(category="user_preferences", custom_path=self.db_path)
        self.assertEqual(len(mems), 1)

        # Archive and restore
        archived = archive_personal_memory(mem["id"], custom_path=self.db_path)
        self.assertEqual(archived["archive_status"], "archived")
        self.assertEqual(len(list_personal_memories(archive_status="active", custom_path=self.db_path)), 0)

        restored = update_personal_memory(mem["id"], archive_status="active", custom_path=self.db_path)
        self.assertEqual(restored["archive_status"], "active")

    def test_03_sensitive_data_rejection(self) -> None:
        with self.assertRaises(ValueError):
            create_personal_memory(
                content="My API key is AIzaSyFakeKey1234567890abcdefghijklmnopqrstuvwx",
                custom_path=self.db_path,
            )

    def test_04_memory_conflict_resolution(self) -> None:
        old_mem = create_personal_memory(
            content="Preferred coding language is Java.",
            category="user_preferences",
            custom_path=self.db_path,
        )
        new_mem = resolve_memory_conflict(
            old_memory_id=old_mem["id"],
            new_correction_content="Preferred coding language is Python and TypeScript.",
            custom_path=self.db_path,
        )
        self.assertTrue(new_mem["id"])
        self.assertEqual(new_mem["content"], "Preferred coding language is Python and TypeScript.")

        old_ref = list_personal_memories(approval_status="approved", custom_path=self.db_path)
        # Old memory should be superseded
        old_item = [m for m in old_ref if m["id"] == old_mem["id"]][0]
        self.assertEqual(old_item["is_superseded_by"], new_mem["id"])

    def test_05_inferred_memory_suggestions(self) -> None:
        suggestions = detect_memory_suggestions(
            user_message="I prefer dark mode in all applications.",
            custom_path=self.db_path,
        )
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions[0]["user_approval_status"], "pending_approval")

    def test_06_adaptive_context_assembly(self) -> None:
        proj = create_project(title="NEXORA V2", description="AI Assistant Workspace", custom_path=self.db_path)
        set_active_project_id(proj["id"], self.db_path)
        create_personal_memory(content="User likes concise technical answers.", category="user_preferences", custom_path=self.db_path)

        context = assemble_adaptive_context(
            user_message="How do I set up the database?",
            custom_path=self.db_path,
        )
        self.assertEqual(context["active_project_id"], proj["id"])
        self.assertIn("NEXORA V2", context["context_prompt_block"])
        self.assertIn("concise technical answers", context["context_prompt_block"])
