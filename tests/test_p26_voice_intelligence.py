"""Phase 26: Backend Multilingual Mobile Voice Intent & Security Safety Tests."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest

_HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None
if not _HAS_FASTAPI:
    # Offline sandbox test fallback so parse_mobile_voice_intent logic can still be unit-tested cleanly.
    fastapi_stub = types.ModuleType("fastapi")

    class _HTTPException(Exception):
        def __init__(self, status_code: int, detail: str = "") -> None:
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

    fastapi_stub.HTTPException = _HTTPException  # type: ignore[attr-defined]
    fastapi_stub.Request = object  # type: ignore[attr-defined]
    sys.modules["fastapi"] = fastapi_stub

    # Stub optional transitive pydantic/dotenv/qrcode deps if absent in sandbox
    if importlib.util.find_spec("pydantic") is None:
        pydantic_stub = types.ModuleType("pydantic")

        class _BaseModel:
            def __init__(self, **kwargs):
                for k, v in kwargs.items():
                    setattr(self, k, v)

        def _field(*args, **kwargs):
            return kwargs.get("default")

        pydantic_stub.BaseModel = _BaseModel  # type: ignore[attr-defined]
        pydantic_stub.Field = _field  # type: ignore[attr-defined]
        sys.modules["pydantic"] = pydantic_stub

try:
    from app.mobile_pairing import HTTPException, parse_mobile_voice_intent  # type: ignore[import-untyped]
except ImportError:
    from backend.app.mobile_pairing import HTTPException, parse_mobile_voice_intent  # type: ignore[import-untyped]


class TestPhase26VoiceIntelligence(unittest.TestCase):
    def test_hindi_hinglish_and_english_read_only_voice_intents(self) -> None:
        hi_briefing = parse_mobile_voice_intent("आज की ब्रीफिंग बताओ")
        self.assertEqual(hi_briefing.intent_type, "GET_DAILY_BRIEFING")
        self.assertFalse(hi_briefing.requires_confirmation)

        hinglish_tasks = parse_mobile_voice_intent("mere tasks dikhao")
        self.assertEqual(hinglish_tasks.intent_type, "QUERY_TASKS")
        self.assertFalse(hinglish_tasks.requires_confirmation)

        hi_status = parse_mobile_voice_intent("सिस्टम स्टेटस चेक करो")
        self.assertEqual(hi_status.intent_type, "CHECK_SYSTEM_STATUS")

        hinglish_nav = parse_mobile_voice_intent("tasks kholo")
        self.assertEqual(hinglish_nav.intent_type, "NAVIGATE")
        self.assertEqual(hinglish_nav.params["target_page"], "Tasks & Workflows")

    def test_hindi_and_hinglish_mutating_intents_require_confirmation(self) -> None:
        hinglish_task = parse_mobile_voice_intent("naya task banao Review security checklist")
        self.assertEqual(hinglish_task.intent_type, "CREATE_TASK")
        self.assertTrue(hinglish_task.requires_confirmation)
        self.assertEqual(hinglish_task.params["title"], "Review security checklist")

        hi_task = parse_mobile_voice_intent("नया टास्क बनाओ क्लाउड बैकअप जांच")
        self.assertEqual(hi_task.intent_type, "CREATE_TASK")
        self.assertTrue(hi_task.requires_confirmation)

        hinglish_mem = parse_mobile_voice_intent("yaad rakhna ki subah 9 baje deep work block hai")
        self.assertEqual(hinglish_mem.intent_type, "SAVE_MEMORY")
        self.assertTrue(hinglish_mem.requires_confirmation)

    def test_unsafe_shell_or_secret_commands_always_blocked(self) -> None:
        with self.assertRaises(HTTPException) as ctx1:
            parse_mobile_voice_intent("naya task banao $(rm -rf /)")
        self.assertEqual(ctx1.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx2:
            parse_mobile_voice_intent("yaad rakhna ki my api_key sk-1234567890abcdefghij")
        self.assertEqual(ctx2.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
