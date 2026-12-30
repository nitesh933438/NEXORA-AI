"""Core conversation history, safe title generation, and SSE streaming service for NEXORA AI.

Implements Phase 3 (P1-1 and P1-2) requirements using pure Python standard library + SQLite
so it works seamlessly with FastAPI and can be unit-tested without external third-party packages.
"""

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncGenerator, Callable, Generator, Iterable, Optional

try:
    from app.database import db
    from app.ai_provider import classify_ai_exception
    from app.conversation_intelligence import (
        analyze_user_turn,
        build_intent_and_safety_directive,
        build_language_directive,
        manage_conversation_context,
        resolve_conversation_language,
    )
    from app.memory import (
        build_safe_memory_context,
        is_memory_enabled,
        is_sensitive_memory,
        save_explicit_memory,
    )
except ImportError:
    from backend.app.database import db
    from backend.app.ai_provider import classify_ai_exception
    from backend.app.conversation_intelligence import (
        analyze_user_turn,
        build_intent_and_safety_directive,
        build_language_directive,
        manage_conversation_context,
        resolve_conversation_language,
    )
    from backend.app.memory import (
        build_safe_memory_context,
        is_memory_enabled,
        is_sensitive_memory,
        save_explicit_memory,
    )

logger = logging.getLogger("nexora.conversations")

SYSTEM_PROMPT_BASE = (
    "You are NEXORA AI, a sharp, calm, context-aware JARVIS-style personal AI operating assistant. "
    "Communicate naturally in Hindi, Hinglish, and English matching the user's language and tone without stiff translation. "
    "Be direct, accurate, structured, and helpful: lead with the answer, organize multi-step guidance cleanly, "
    "never claim to reveal hidden internal model thoughts, "
    "and ask concise clarifying questions whenever a tool returns needs_clarification or critical parameters (like reminder time/title) are missing. "
    "When executing actions or checking system/task/reminder/file/PC state, rely ONLY on real tool observations: "
    "never pretend an action succeeded unless the tool returned ok=true and verified=true. "
    "When a tool returns status='approval_required', explain clearly what action is queued and ask the user to confirm via the approval prompt "
    "(or on the primary PC when requested from a paired phone), and NEVER self-approve sensitive actions or save memories silently without explicit confirmation."
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def generate_safe_title(text: str, max_length: int = 50) -> str:
    """Generate a clean conversation title from the first message, sanitizing secrets."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return "New Conversation"
    if is_sensitive_memory(clean):
        return f"Protected Conversation ({datetime.now(timezone.utc).strftime('%b %d, %H:%M')})"
    if len(clean) > max_length:
        clean = clean[:max_length].rstrip() + "…"
    return clean


def list_conversations_db(
    search_query: Optional[str] = None,
    limit: int = 100,
    custom_db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """List conversations ordered by latest activity, optionally filtered by title or message content."""
    clean_query = (search_query or "").strip()
    with db(custom_db_path) as conn:
        if clean_query:
            pattern = f"%{clean_query}%"
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.title,
                    c.created_at,
                    c.updated_at,
                    (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                    (SELECT content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
                FROM conversations c
                WHERE c.title LIKE ? COLLATE NOCASE
                   OR EXISTS (
                       SELECT 1 FROM messages m
                       WHERE m.conversation_id = c.id
                         AND m.content LIKE ? COLLATE NOCASE
                   )
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (pattern, pattern, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.title,
                    c.created_at,
                    c.updated_at,
                    (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                    (SELECT content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
                FROM conversations c
                ORDER BY c.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
    return [dict(row) for row in rows]


def create_conversation_db(
    title: Optional[str] = None,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Create a new empty conversation in SQLite."""
    conversation_id = str(uuid.uuid4())
    raw_title = (title or "").strip()
    if raw_title and is_sensitive_memory(raw_title):
        raise ValueError("Title cannot contain sensitive credentials or secrets.")
    safe_title = generate_safe_title(raw_title) if raw_title else "New Conversation"
    timestamp = now_iso()
    with db(custom_db_path) as conn:
        conn.execute(
            "INSERT INTO conversations(id, title, created_at, updated_at) VALUES(?,?,?,?)",
            (conversation_id, safe_title, timestamp, timestamp),
        )
    return {
        "id": conversation_id,
        "title": safe_title,
        "created_at": timestamp,
        "updated_at": timestamp,
        "message_count": 0,
        "last_message": None,
    }


def get_conversation_db(
    conversation_id: str,
    custom_db_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Retrieve single conversation metadata by ID."""
    with db(custom_db_path) as conn:
        row = conn.execute(
            """
            SELECT
                c.id,
                c.title,
                c.created_at,
                c.updated_at,
                (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                (SELECT content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM conversations c
            WHERE c.id = ?
            """,
            (conversation_id,),
        ).fetchone()
    return dict(row) if row else None


def get_conversation_messages_db(
    conversation_id: str,
    custom_db_path: Optional[Path] = None,
) -> Optional[list[dict[str, Any]]]:
    """Retrieve all messages for a conversation in chronological order. Returns None if conversation does not exist."""
    with db(custom_db_path) as conn:
        exists = conn.execute(
            "SELECT id FROM conversations WHERE id=?",
            (conversation_id,),
        ).fetchone()
        if not exists:
            return None
        rows = conn.execute(
            "SELECT id, role, content, created_at FROM messages WHERE conversation_id=? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def rename_conversation_db(
    conversation_id: str,
    new_title: str,
    custom_db_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Rename a conversation title safely. Raises ValueError on empty or sensitive titles."""
    clean_title = " ".join((new_title or "").strip().split())
    if not clean_title:
        raise ValueError("Title cannot be empty.")
    if is_sensitive_memory(clean_title):
        raise ValueError("Title cannot contain sensitive credentials or secrets.")
    if len(clean_title) > 120:
        clean_title = clean_title[:120].rstrip()

    timestamp = now_iso()
    with db(custom_db_path) as conn:
        res = conn.execute(
            "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
            (clean_title, timestamp, conversation_id),
        )
        if res.rowcount == 0:
            return None
        row = conn.execute(
            """
            SELECT
                c.id,
                c.title,
                c.created_at,
                c.updated_at,
                (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                (SELECT content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM conversations c
            WHERE c.id = ?
            """,
            (conversation_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_conversation_db(
    conversation_id: str,
    custom_db_path: Optional[Path] = None,
) -> bool:
    """Delete a conversation and all its messages. Returns True if deleted, False if not found."""
    with db(custom_db_path) as conn:
        try:
            conn.execute("DELETE FROM conversation_attachments WHERE conversation_id=?", (conversation_id,))
        except Exception:
            pass
        conn.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))
        res = conn.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
        return res.rowcount > 0


def prepare_chat_turn_db(
    user_message: str,
    conversation_id: Optional[str] = None,
    persist_user_immediately: bool = True,
    preferred_language: Optional[str] = None,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Prepare a chat turn: validate message, respect user memory settings, ensure conversation exists,
    auto-title if first message, manage context window with topic compaction, detect language/intent,
    and assemble hardened system instructions.
    """
    clean_msg = (user_message or "").strip()
    if not clean_msg:
        raise ValueError("Message cannot be empty.")

    memory_enabled = is_memory_enabled(custom_db_path=custom_db_path)

    emergency_stopped = False
    try:
        try:
            from backend.app.services.agent_client import windows_agent_manager
        except ImportError:
            from app.services.agent_client import windows_agent_manager
        if windows_agent_manager.is_emergency_stopped:
            emergency_stopped = True
    except Exception:
        pass
    if not emergency_stopped:
        try:
            try:
                from backend.app.remote_control import remote_control_manager
            except ImportError:
                from app.remote_control import remote_control_manager
            if remote_control_manager.is_emergency_stopped:
                emergency_stopped = True
        except Exception:
            pass

    conv_id = (conversation_id or "").strip() or str(uuid.uuid4())

    if memory_enabled and not emergency_stopped:
        try:
            saved_explicit = save_explicit_memory(clean_msg, custom_db_path=custom_db_path)
            if saved_explicit:
                try:
                    try:
                        from .personal_intelligence import create_personal_memory
                    except ImportError:
                        from personal_intelligence import create_personal_memory
                    create_personal_memory(
                        content=saved_explicit,
                        category="saved_facts",
                        source_conversation_id=conv_id,
                        source_type="explicit_user",
                        user_approval_status="approved",
                        dedupe=True,
                        sync_legacy_table=False,
                        custom_path=custom_db_path,
                    )
                except Exception:
                    logger.debug("Non-fatal: failed to mirror explicit memory into personal_memories")
        except Exception:
            logger.exception("Explicit memory save failed")

    timestamp = now_iso()
    generated_title = generate_safe_title(clean_msg)

    with db(custom_db_path) as conn:
        conv = conn.execute(
            "SELECT id, title FROM conversations WHERE id=?",
            (conv_id,),
        ).fetchone()
        msg_count_row = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
            (conv_id,),
        ).fetchone()
        prior_msg_count = msg_count_row[0] if msg_count_row else 0

        if not conv:
            conn.execute(
                "INSERT INTO conversations(id, title, created_at, updated_at) VALUES(?,?,?,?)",
                (conv_id, generated_title, timestamp, timestamp),
            )
            current_title = generated_title
        else:
            current_title = conv["title"]
            # If the conversation was pre-created as "New Conversation" with 0 messages, update title from 1st message
            if prior_msg_count == 0 and current_title == "New Conversation":
                current_title = generated_title
                conn.execute(
                    "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                    (current_title, timestamp, conv_id),
                )
            else:
                conn.execute(
                    "UPDATE conversations SET updated_at=? WHERE id=?",
                    (timestamp, conv_id),
                )

        # Fetch up to 40 prior messages BEFORE inserting current user message so context manager
        # can keep recent turns verbatim and compact older turns into an untrusted recap.
        history_rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 40",
            (conv_id,),
        ).fetchall()
        memory_rows = (
            conn.execute("SELECT content FROM memories ORDER BY id DESC LIMIT 20").fetchall()
            if memory_enabled
            else []
        )

        if persist_user_immediately:
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                (conv_id, "user", clean_msg, timestamp),
            )

    raw_history = [dict(r) for r in reversed(history_rows)]
    context_bundle = manage_conversation_context(raw_history)
    history = context_bundle["recent_history"]
    recap_block = context_bundle["recap_block"]

    language_profile = resolve_conversation_language(
        clean_msg,
        raw_history,
        preferred_language=preferred_language,
    )
    turn_analysis = analyze_user_turn(clean_msg, raw_history, language_profile=language_profile)

    adaptive_context = ""
    adaptive_memory_contents: set[str] = set()
    if memory_enabled:
        try:
            try:
                from .personal_intelligence import assemble_adaptive_context
            except ImportError:
                from personal_intelligence import assemble_adaptive_context
            adaptive_res = assemble_adaptive_context(
                user_message=clean_msg,
                conversation_id=conv_id,
                custom_path=custom_db_path,
            )
            if isinstance(adaptive_res, dict):
                adaptive_context = str(adaptive_res.get("context_prompt_block") or "")
                for used_mem in adaptive_res.get("memories_used") or []:
                    if isinstance(used_mem, dict) and used_mem.get("content"):
                        adaptive_memory_contents.add(str(used_mem["content"]).strip().lower())
            elif isinstance(adaptive_res, str):
                adaptive_context = adaptive_res
        except Exception:
            adaptive_context = ""

    raw_legacy_memories = [r["content"] for r in memory_rows if r["content"]] if memory_enabled else []
    inactive_personal_contents: set[str] = set()
    if memory_enabled and raw_legacy_memories:
        try:
            with db(custom_db_path) as conn:
                has_pm = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_memories'"
                ).fetchone()
                if has_pm:
                    inactive_rows = conn.execute(
                        """SELECT content FROM personal_memories
                           WHERE archive_status != 'active'
                              OR user_approval_status != 'approved'
                              OR is_superseded_by IS NOT NULL"""
                    ).fetchall()
                    for ir in inactive_rows:
                        if ir["content"]:
                            inactive_personal_contents.add(str(ir["content"]).strip().lower())
        except Exception:
            pass

    # Deduplicate legacy rows already covered by personal_memories semantic retrieval,
    # exclude archived/superseded memories, and apply relevance gating to avoid irrelevant context bloat.
    filtered_legacy_memories: list[str] = []
    if memory_enabled and raw_legacy_memories:
        try:
            try:
                from .semantic_memory import lexical_relevance_score
            except ImportError:
                from semantic_memory import lexical_relevance_score
        except Exception:
            lexical_relevance_score = None  # type: ignore

        for mem_text in raw_legacy_memories:
            norm = mem_text.strip().lower()
            if norm in adaptive_memory_contents or norm in inactive_personal_contents:
                continue
            if len(raw_legacy_memories) > 5 and lexical_relevance_score is not None:
                if lexical_relevance_score(clean_msg, mem_text) < 0.12:
                    continue
            filtered_legacy_memories.append(mem_text)
            if len(filtered_legacy_memories) >= 8:
                break

    memory_context = build_safe_memory_context(filtered_legacy_memories) if memory_enabled else ""

    system_parts = [
        SYSTEM_PROMPT_BASE,
        build_language_directive(language_profile),
        build_intent_and_safety_directive(turn_analysis),
    ]
    if recap_block:
        system_parts.append(recap_block.strip())
    if memory_context:
        system_parts.append(memory_context.strip())
    if adaptive_context:
        system_parts.append(adaptive_context.strip())
    elif not memory_enabled:
        system_parts.append(
            "[MEMORY POLICY]\nPersistent user memory is currently DISABLED by the user. "
            "Do not claim to store or recall long-term personal memories across separate conversations."
        )

    system_instruction = "\n\n".join(part for part in system_parts if part)

    return {
        "conversation_id": conv_id,
        "title": current_title,
        "user_message": clean_msg,
        "timestamp": timestamp,
        "history": history,
        "system_instruction": system_instruction,
        "detected_language": language_profile["language"],
        "tts_locale": language_profile["tts_locale"],
        "language_profile": language_profile,
        "turn_analysis": turn_analysis,
        "memory_enabled": memory_enabled,
        "compacted_history_count": context_bundle["compacted_count"],
    }


def persist_assistant_message_db(
    conversation_id: str,
    assistant_reply: str,
    user_message_if_not_persisted: Optional[str] = None,
    custom_db_path: Optional[Path] = None,
) -> str:
    """Persist the assistant's reply (and optionally the user message if not yet persisted) into SQLite."""
    clean_reply = (assistant_reply or "").strip()
    if not clean_reply:
        raise ValueError("Assistant reply cannot be empty.")

    timestamp = now_iso()
    with db(custom_db_path) as conn:
        if user_message_if_not_persisted is not None:
            conn.execute(
                "INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                (conversation_id, "user", user_message_if_not_persisted, timestamp),
            )
        conn.execute(
            "INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
            (conversation_id, "assistant", clean_reply, timestamp),
        )
        conn.execute(
            "UPDATE conversations SET updated_at=? WHERE id=?",
            (timestamp, conversation_id),
        )
    return timestamp


def format_sse_event(event: str, data: dict[str, Any]) -> str:
    """Format a Server-Sent Event frame with event name and JSON data line."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def classify_provider_error(exc: Exception) -> tuple[int, str]:
    """Classify provider exceptions into safe HTTP status codes and user-friendly messages without exposing keys or stack traces."""
    classified = classify_ai_exception(exc)
    return classified.status_code, classified.safe_detail


def stream_chat_events_sync(
    user_message: str,
    chunk_iterable_factory: Callable[[dict[str, Any]], Iterable[Any]],
    conversation_id: Optional[str] = None,
    model_name: str = "gemini-4-hydrogen",
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    custom_db_path: Optional[Path] = None,
) -> Generator[str, None, None]:
    """Synchronous SSE generator for streaming chat responses, handling cancellation, empty responses,
    quota errors, and partial response persistence.
    """
    turn = prepare_chat_turn_db(
        user_message=user_message,
        conversation_id=conversation_id,
        persist_user_immediately=True,
        custom_db_path=custom_db_path,
    )
    conv_id = turn["conversation_id"]
    title = turn["title"]

    yield format_sse_event(
        "start",
        {
            "conversation_id": conv_id,
            "title": title,
            "model": model_name,
            "detected_language": turn.get("detected_language", "english"),
            "tts_locale": turn.get("tts_locale", "en-US"),
            "intent": (turn.get("turn_analysis") or {}).get("intent", "conversation"),
            "memory_enabled": bool(turn.get("memory_enabled", True)),
        },
    )

    full_text: list[str] = []
    cancelled = False
    error_occurred = False

    try:
        stream_iter = chunk_iterable_factory(turn)
        try:
            for chunk in stream_iter:
                if is_cancelled_fn and is_cancelled_fn():
                    cancelled = True
                    break
                chunk_text = getattr(chunk, "text", chunk) if not isinstance(chunk, str) else chunk
                chunk_str = str(chunk_text or "")
                if chunk_str:
                    full_text.append(chunk_str)
                    yield format_sse_event("chunk", {"text": chunk_str})
                    if is_cancelled_fn and is_cancelled_fn():
                        cancelled = True
                        break
        finally:
            if hasattr(stream_iter, "close"):
                stream_iter.close()
    except Exception as exc:
        error_occurred = True
        code, safe_msg = classify_provider_error(exc)
        # Never write raw provider exceptions: SDK messages can contain API keys.
        logger.error("Chat streaming provider error (code=%s): %s", code, safe_msg)
        yield format_sse_event("error", {"detail": safe_msg, "code": code})

    accumulated = "".join(full_text).strip()

    if not accumulated:
        if not error_occurred and not cancelled:
            yield format_sse_event(
                "error",
                {"detail": "AI returned an empty response.", "code": 502},
            )
        return

    if error_occurred:
        return

    try:
        resp_timestamp = persist_assistant_message_db(
            conversation_id=conv_id,
            assistant_reply=accumulated,
            custom_db_path=custom_db_path,
        )
    except Exception:
        logger.exception("Failed to persist assistant message")
        if not cancelled and not error_occurred:
            yield format_sse_event(
                "error",
                {"detail": "Failed to save assistant response to database.", "code": 500},
            )
        return

    if not cancelled and not error_occurred:
        yield format_sse_event(
            "done",
            {
                "conversation_id": conv_id,
                "title": title,
                "reply": accumulated,
                "timestamp": resp_timestamp,
                "detected_language": turn.get("detected_language", "english"),
                "tts_locale": turn.get("tts_locale", "en-US"),
            },
        )
