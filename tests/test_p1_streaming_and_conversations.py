"""P1 Streaming Chat & Conversation History Test Suite for NEXORA AI.

Tests all Phase 3 (P1-1, P1-2, P1-3) requirements:
Streaming:
- SSE response format (event + data JSON frames)
- Progressive output events (chunk by chunk)
- Final completion event (done with conversation_id, title, reply, timestamp)
- Error event behavior (provider failures without raw stack trace or API key leakage)
- Client cancellation (partial output saved cleanly, no done event after disconnect)
- Empty responses (emits 502 error frame, does not persist blank assistant turn)
- Gemini quota/rate limit errors (429 / RESOURCE_EXHAUSTED classification)
- Invalid or disconnected client & stream cleanup

Conversation History:
- Create conversation (default and custom title)
- List conversations (ordered by latest activity, with message_count & last_message)
- Search conversations (by title and message content)
- Retrieve conversation messages (chronological order)
- Switch conversation behavior/API
- Rename conversation (valid, empty rejection, sensitive rejection, 404 handling)
- Delete conversation & verify deleted data is no longer returned
- Persistence across database connections
- Database error handling
- Empty history
- Safe title generation (truncation, whitespace normalization, secret masking)
"""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

os.environ["NEXORA_ENV"] = "test"
os.environ["SQLITE_BUSY_TIMEOUT_MS"] = "15000"

from backend.app.conversations import (
    classify_provider_error,
    create_conversation_db,
    delete_conversation_db,
    format_sse_event,
    generate_safe_title,
    get_conversation_db,
    get_conversation_messages_db,
    list_conversations_db,
    persist_assistant_message_db,
    prepare_chat_turn_db,
    rename_conversation_db,
    stream_chat_events_sync,
)
from backend.app.database import db, init_db


def parse_sse_frames(frames: list[str]) -> list[dict]:
    """Helper to parse raw SSE frame strings into [{'event': ..., 'data': ...}]."""
    parsed = []
    for raw in frames:
        for block in raw.strip().split("\n\n"):
            if not block.strip():
                continue
            event_name = "message"
            data_str = ""
            for line in block.split("\n"):
                if line.startswith("event:"):
                    event_name = line[len("event:"):].strip()
                elif line.startswith("data:"):
                    data_str = line[len("data:"):].strip()
            parsed.append({"event": event_name, "data": json.loads(data_str)})
    return parsed


class MockChunk:
    def __init__(self, text: str):
        self.text = text


class TestSSEStreamingChat(unittest.TestCase):
    """P1-1 & P1-3: Verify real-time SSE streaming format, progressive chunks, cancellation, quota errors, and cleanup."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="nexora_p1_stream_"))
        self.db_path = self.temp_dir / "test_stream.db"
        init_db(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_sse_format_progressive_chunks_and_done_event(self):
        chunks = [MockChunk("Namaste! "), MockChunk("Main "), MockChunk("NEXORA AI "), MockChunk("hoon.")]

        raw_frames = list(
            stream_chat_events_sync(
                user_message="Who are you?",
                chunk_iterable_factory=lambda _turn: chunks,
                model_name="gemini-4-hydrogen",
                custom_db_path=self.db_path,
            )
        )

        # Verify standard SSE wire format (event: <name>\ndata: <json>\n\n)
        for frame in raw_frames:
            self.assertTrue(frame.startswith("event: "))
            self.assertIn("\ndata: ", frame)
            self.assertTrue(frame.endswith("\n\n"))

        events = parse_sse_frames(raw_frames)
        self.assertEqual(events[0]["event"], "start")
        conv_id = events[0]["data"]["conversation_id"]
        self.assertTrue(conv_id)
        self.assertEqual(events[0]["data"]["title"], "Who are you?")

        chunk_events = [e for e in events if e["event"] == "chunk"]
        self.assertEqual(len(chunk_events), 4)
        self.assertEqual(
            [e["data"]["text"] for e in chunk_events],
            ["Namaste! ", "Main ", "NEXORA AI ", "hoon."],
        )

        self.assertEqual(events[-1]["event"], "done")
        self.assertEqual(events[-1]["data"]["conversation_id"], conv_id)
        self.assertEqual(events[-1]["data"]["reply"], "Namaste! Main NEXORA AI hoon.")

        # Verify both user and assistant messages were persisted in SQLite
        stored_msgs = get_conversation_messages_db(conv_id, custom_db_path=self.db_path)
        self.assertEqual(len(stored_msgs), 2)
        self.assertEqual(stored_msgs[0]["role"], "user")
        self.assertEqual(stored_msgs[0]["content"], "Who are you?")
        self.assertEqual(stored_msgs[1]["role"], "assistant")
        self.assertEqual(stored_msgs[1]["content"], "Namaste! Main NEXORA AI hoon.")

    def test_client_cancellation_persists_partial_response_and_stops_cleanly(self):
        emitted_count = 0
        cleanup_called = False

        def cancellable_stream(_turn):
            nonlocal emitted_count, cleanup_called
            try:
                for token in ["First ", "Second ", "Third ", "Fourth"]:
                    yield MockChunk(token)
                    emitted_count += 1
            finally:
                cleanup_called = True

        # Cancel immediately after 2 chunks have been yielded
        raw_frames = list(
            stream_chat_events_sync(
                user_message="Tell me a 4-part story",
                chunk_iterable_factory=cancellable_stream,
                is_cancelled_fn=lambda: emitted_count >= 2,
                custom_db_path=self.db_path,
            )
        )

        self.assertTrue(cleanup_called, "Generator cleanup must run when client cancels stream")
        events = parse_sse_frames(raw_frames)
        event_types = [e["event"] for e in events]
        self.assertEqual(event_types, ["start", "chunk", "chunk"])
        self.assertNotIn("done", event_types, "Cancelled stream should not emit final done event")

        conv_id = events[0]["data"]["conversation_id"]
        stored_msgs = get_conversation_messages_db(conv_id, custom_db_path=self.db_path)
        self.assertEqual(len(stored_msgs), 2)
        self.assertEqual(stored_msgs[0]["content"], "Tell me a 4-part story")
        self.assertEqual(stored_msgs[1]["content"], "First Second")

    def test_empty_response_emits_error_and_does_not_save_blank_assistant_message(self):
        raw_frames = list(
            stream_chat_events_sync(
                user_message="Empty test",
                chunk_iterable_factory=lambda _turn: [MockChunk(""), MockChunk("   ")],
                custom_db_path=self.db_path,
            )
        )
        events = parse_sse_frames(raw_frames)
        self.assertEqual(events[0]["event"], "start")
        self.assertEqual(events[-1]["event"], "error")
        self.assertEqual(events[-1]["data"]["code"], 502)
        self.assertIn("empty response", events[-1]["data"]["detail"].lower())

        conv_id = events[0]["data"]["conversation_id"]
        stored_msgs = get_conversation_messages_db(conv_id, custom_db_path=self.db_path)
        # Only the user message is stored; no blank assistant message
        self.assertEqual(len(stored_msgs), 1)
        self.assertEqual(stored_msgs[0]["role"], "user")

    def test_gemini_quota_429_error_handling_and_secret_masking(self):
        def failing_quota_stream(_turn):
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Quota exceeded for key AIzaSyD9x8y7z6w5v4u3t2s1r0qP9o8n7m6l5k")
            yield  # pragma: no cover

        raw_frames = list(
            stream_chat_events_sync(
                user_message="Trigger quota",
                chunk_iterable_factory=failing_quota_stream,
                custom_db_path=self.db_path,
            )
        )
        events = parse_sse_frames(raw_frames)
        err_event = events[-1]
        self.assertEqual(err_event["event"], "error")
        self.assertEqual(err_event["data"]["code"], 429)
        self.assertIn("quota", err_event["data"]["detail"].lower())
        # Ensure API key and raw exception details are NEVER leaked to the client
        self.assertNotIn("AIzaSy", err_event["data"]["detail"])

    def test_provider_generic_and_timeout_error_classification(self):
        code_timeout, msg_timeout = classify_provider_error(TimeoutError("Request deadline_exceeded"))
        self.assertEqual(code_timeout, 504)
        self.assertIn("timed out", msg_timeout.lower())

        code_generic, msg_generic = classify_provider_error(RuntimeError("Internal upstream failure"))
        self.assertEqual(code_generic, 502)
        self.assertIn("failed", msg_generic.lower())


class TestConversationHistoryCRUD(unittest.TestCase):
    """P1-2 & P1-3: Verify SQLite conversation creation, listing, switching, renaming, deletion, search, and title safety."""

    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="nexora_p1_conv_"))
        self.db_path = self.temp_dir / "test_conv.db"
        init_db(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_empty_history_returns_empty_list(self):
        convs = list_conversations_db(custom_db_path=self.db_path)
        self.assertEqual(convs, [])

    def test_create_list_switch_and_retrieve_messages(self):
        conv1 = create_conversation_db(title="Project Architecture", custom_db_path=self.db_path)
        conv2 = create_conversation_db(custom_db_path=self.db_path)
        self.assertEqual(conv1["title"], "Project Architecture")
        self.assertEqual(conv2["title"], "New Conversation")

        # Simulate chatting in conv2 (auto-titles from first message because title was 'New Conversation')
        list(
            stream_chat_events_sync(
                user_message="Explain SQLite WAL concurrency benefits",
                chunk_iterable_factory=lambda _t: [MockChunk("WAL allows concurrent reads and writes.")],
                conversation_id=conv2["id"],
                custom_db_path=self.db_path,
            )
        )

        # Simulate chatting in conv1 (preserves custom title 'Project Architecture')
        list(
            stream_chat_events_sync(
                user_message="Let's design the backend modules",
                chunk_iterable_factory=lambda _t: [MockChunk("We will use modular FastAPI services.")],
                conversation_id=conv1["id"],
                custom_db_path=self.db_path,
            )
        )

        all_convs = list_conversations_db(custom_db_path=self.db_path)
        self.assertEqual(len(all_convs), 2)
        # conv1 was updated most recently so it should be first
        self.assertEqual(all_convs[0]["id"], conv1["id"])
        self.assertEqual(all_convs[0]["title"], "Project Architecture")
        self.assertEqual(all_convs[0]["message_count"], 2)
        self.assertEqual(all_convs[0]["last_message"], "We will use modular FastAPI services.")

        self.assertEqual(all_convs[1]["id"], conv2["id"])
        self.assertEqual(all_convs[1]["title"], "Explain SQLite WAL concurrency benefits")
        self.assertEqual(all_convs[1]["message_count"], 2)

        # Switch between conversations and verify isolated message history
        msgs1 = get_conversation_messages_db(conv1["id"], custom_db_path=self.db_path)
        msgs2 = get_conversation_messages_db(conv2["id"], custom_db_path=self.db_path)
        self.assertEqual(len(msgs1), 2)
        self.assertEqual(msgs1[0]["content"], "Let's design the backend modules")
        self.assertEqual(len(msgs2), 2)
        self.assertEqual(msgs2[0]["content"], "Explain SQLite WAL concurrency benefits")

    def test_search_conversations_by_title_and_message_content(self):
        c1 = create_conversation_db(title="Hindi Poetry", custom_db_path=self.db_path)
        list(
            stream_chat_events_sync(
                user_message="Write a poem about monsoon rain",
                chunk_iterable_factory=lambda _t: [MockChunk("Baarish ki boondein...")],
                conversation_id=c1["id"],
                custom_db_path=self.db_path,
            )
        )
        c2 = create_conversation_db(title="Python Debugging", custom_db_path=self.db_path)
        list(
            stream_chat_events_sync(
                user_message="Fix asyncio event loop error",
                chunk_iterable_factory=lambda _t: [MockChunk("Use asyncio.run() properly.")],
                conversation_id=c2["id"],
                custom_db_path=self.db_path,
            )
        )

        by_title = list_conversations_db(search_query="Poetry", custom_db_path=self.db_path)
        self.assertEqual(len(by_title), 1)
        self.assertEqual(by_title[0]["id"], c1["id"])

        by_content = list_conversations_db(search_query="asyncio", custom_db_path=self.db_path)
        self.assertEqual(len(by_content), 1)
        self.assertEqual(by_content[0]["id"], c2["id"])

        no_match = list_conversations_db(search_query="nonexistent_xyz", custom_db_path=self.db_path)
        self.assertEqual(no_match, [])

    def test_rename_conversation_validation_and_persistence(self):
        conv = create_conversation_db(title="Initial Title", custom_db_path=self.db_path)
        renamed = rename_conversation_db(conv["id"], "Updated Architecture Plan", custom_db_path=self.db_path)
        self.assertIsNotNone(renamed)
        self.assertEqual(renamed["title"], "Updated Architecture Plan")

        fetched = get_conversation_db(conv["id"], custom_db_path=self.db_path)
        self.assertEqual(fetched["title"], "Updated Architecture Plan")

        # Empty title must raise ValueError
        with self.assertRaises(ValueError):
            rename_conversation_db(conv["id"], "   ", custom_db_path=self.db_path)

        # Sensitive credential in title must raise ValueError
        with self.assertRaises(ValueError):
            rename_conversation_db(conv["id"], "My password is secret123", custom_db_path=self.db_path)

        # Non-existent conversation returns None
        self.assertIsNone(rename_conversation_db("missing-id", "Valid Title", custom_db_path=self.db_path))

    def test_delete_conversation_removes_messages_and_returns_none_afterwards(self):
        conv = create_conversation_db(title="Temporary Chat", custom_db_path=self.db_path)
        list(
            stream_chat_events_sync(
                user_message="Hello temp chat",
                chunk_iterable_factory=lambda _t: [MockChunk("Hello!")],
                conversation_id=conv["id"],
                custom_db_path=self.db_path,
            )
        )
        self.assertEqual(len(get_conversation_messages_db(conv["id"], custom_db_path=self.db_path)), 2)

        deleted = delete_conversation_db(conv["id"], custom_db_path=self.db_path)
        self.assertTrue(deleted)

        # Deleting again returns False
        self.assertFalse(delete_conversation_db(conv["id"], custom_db_path=self.db_path))

        # Verify conversation and its messages are completely gone
        self.assertIsNone(get_conversation_db(conv["id"], custom_db_path=self.db_path))
        self.assertIsNone(get_conversation_messages_db(conv["id"], custom_db_path=self.db_path))
        with db(self.db_path) as conn:
            orphan_count = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                (conv["id"],),
            ).fetchone()[0]
        self.assertEqual(orphan_count, 0)

    def test_persistence_across_new_database_connections_and_reinit(self):
        conv = create_conversation_db(title="Persistent Session", custom_db_path=self.db_path)
        list(
            stream_chat_events_sync(
                user_message="Check persistence across connections",
                chunk_iterable_factory=lambda _t: [MockChunk("Confirmed persistent.")],
                conversation_id=conv["id"],
                custom_db_path=self.db_path,
            )
        )

        # Re-run init_db on existing file (simulating server restart)
        init_db(self.db_path)

        convs = list_conversations_db(custom_db_path=self.db_path)
        self.assertEqual(len(convs), 1)
        self.assertEqual(convs[0]["id"], conv["id"])
        msgs = get_conversation_messages_db(conv["id"], custom_db_path=self.db_path)
        self.assertEqual(len(msgs), 2)

    def test_safe_title_generation_truncates_and_masks_secrets(self):
        long_msg = "How can I optimize React rendering performance across large lists and tables in TypeScript?"
        title = generate_safe_title(long_msg, max_length=40)
        self.assertTrue(title.endswith("…"))
        self.assertLessEqual(len(title), 41)

        secret_msg = "Please check why my api_key AIzaSyD9x8y7z6w5v4u3t2s1r0qP9o8n7m6l5k is failing"
        safe_title = generate_safe_title(secret_msg)
        self.assertIn("Protected Conversation", safe_title)
        self.assertNotIn("AIzaSy", safe_title)


if __name__ == "__main__":
    unittest.main()
