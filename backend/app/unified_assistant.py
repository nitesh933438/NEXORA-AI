"""Phase 2 — Unified JARVIS Conversational AI Orchestration Layer for NEXORA AI.

Shared backend conversation service connecting Android Companion, Web UI, and Windows Desktop
to ONE Gemini AI brain with:
- Hindi, Hinglish, English, and mixed-language understanding & matching TTS locale selection
- Access to ALL read-only, reversible, and parameter-bound approval tools in APPROVED_TOOLS
- Strict RBAC scope enforcement, replay/idempotency protection, and Emergency Stop locking
- Structured SSE streaming (`start`, `agent_status`, `tool_*`, `approval_required`, `chunk`, `done`, `error`)
- Real tool verification state (`tool_executions`, `pending_approvals`, `needs_clarification`)
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Generator, Optional

try:
    from fastapi import HTTPException
except ImportError:
    class HTTPException(Exception):  # type: ignore[no-redef]
        def __init__(self, status_code: int, detail: str = ""):
            super().__init__(detail)
            self.status_code = status_code
            self.detail = detail

try:
    from backend.app.agent_tools import (
        MAX_TOOL_CALLS_PER_REQUEST,
        AgentTurnStep,
        build_genai_contents_with_tools,
        build_gemini_tool_declarations,
        merge_streamed_model_content,
        run_agent_orchestration_sync,
        safe_extract_fc_args,
    )
    from backend.app.ai_provider import (
        GeminiAIProvider,
        ModelConfigurationError,
        get_ai_provider,
    )
    from backend.app.conversations import (
        format_sse_event,
        get_conversation_db,
        get_conversation_messages_db,
        list_conversations_db,
    )
    from backend.app.database import get_db_connection
    from backend.app.mobile_pairing import (
        PairedDevicePrincipal,
        cancel_mobile_voice_command,
        confirm_mobile_voice_command,
        decide_companion_approval,
        execute_companion_plan,
        init_mobile_companion_schema,
    )
    from backend.app.security.auth import PermissionScope, record_security_audit_event
    from backend.app.services.agent_client import WindowsAgentBridgeManager, windows_agent_manager
except ImportError:
    from app.agent_tools import (
        MAX_TOOL_CALLS_PER_REQUEST,
        AgentTurnStep,
        build_genai_contents_with_tools,
        build_gemini_tool_declarations,
        merge_streamed_model_content,
        run_agent_orchestration_sync,
        safe_extract_fc_args,
    )
    from app.ai_provider import (
        GeminiAIProvider,
        ModelConfigurationError,
        get_ai_provider,
    )
    from app.conversations import (
        format_sse_event,
        get_conversation_db,
        get_conversation_messages_db,
        list_conversations_db,
    )
    from app.database import get_db_connection
    from app.mobile_pairing import (
        PairedDevicePrincipal,
        cancel_mobile_voice_command,
        confirm_mobile_voice_command,
        decide_companion_approval,
        execute_companion_plan,
        init_mobile_companion_schema,
    )
    from app.security.auth import PermissionScope, record_security_audit_event
    from app.services.agent_client import WindowsAgentBridgeManager, windows_agent_manager

logger = logging.getLogger("nexora.unified_assistant")

_CONVERSE_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_unified_assistant_schema(custom_db_path: Optional[Path] = None) -> None:
    """Create additive idempotency table for unified companion conversations."""
    init_mobile_companion_schema(custom_db_path)
    with get_db_connection(custom_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mobile_companion_converse_requests (
                device_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                conversation_id TEXT,
                input_mode TEXT NOT NULL DEFAULT 'text',
                created_at TEXT NOT NULL,
                PRIMARY KEY (device_id, request_id)
            );
            """
        )
        conn.commit()


def _reserve_companion_request_id(
    device_id: str,
    request_id: str,
    conversation_id: Optional[str],
    input_mode: str,
    custom_db_path: Optional[Path] = None,
) -> str:
    clean_req = (request_id or "").strip() or f"conv_{secrets.token_urlsafe(10)}"
    if len(clean_req) > 96:
        raise HTTPException(status_code=400, detail="request_id exceeds 96 characters.")

    init_unified_assistant_schema(custom_db_path)
    now_utc = _now_iso()
    with _CONVERSE_LOCK:
        with get_db_connection(custom_db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT request_id FROM mobile_companion_converse_requests WHERE device_id = ? AND request_id = ?",
                (device_id, clean_req),
            ).fetchone()
            if existing is not None:
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Duplicate request_id: conversation turn was already processed for this device.",
                )
            conn.execute(
                """
                INSERT INTO mobile_companion_converse_requests (
                    device_id, request_id, conversation_id, input_mode, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (device_id, clean_req, conversation_id, input_mode, now_utc),
            )
            conn.commit()
    return clean_req


def _parse_sse_frame(frame: str) -> tuple[str, dict[str, Any]]:
    event_name = ""
    data_obj: dict[str, Any] = {}
    for line in (frame or "").strip().splitlines():
        clean = line.strip()
        if clean.startswith("event:"):
            event_name = clean[len("event:") :].strip()
        elif clean.startswith("data:"):
            try:
                data_obj = json.loads(clean[len("data:") :].strip())
            except Exception:
                data_obj = {}
    return event_name, data_obj


def build_provider_model_step_fn(
    *,
    provider: Any,
    routing: Any,
    channel_instruction: str = "",
    tool_declarations: Optional[list[dict[str, Any]]] = None,
    attachment_records: Optional[list[dict[str, Any]]] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    streaming: bool = True,
    types_module: Any = None,
) -> Callable[[dict[str, Any], list[dict[str, Any]], int], AgentTurnStep]:
    """Create a model_step_fn adapter backed by GeminiAIProvider without duplicating SDK plumbing."""
    decls = tool_declarations if tool_declarations is not None else build_gemini_tool_declarations()
    effective_client = provider.create_client()

    if types_module is None:
        try:
            from google.genai import types as sdk_types  # type: ignore
            types_module = sdk_types
        except ImportError:
            types_module = None

    def _model_step(turn: dict[str, Any], tool_history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
        sys_inst = str(turn.get("system_instruction") or "")
        if channel_instruction:
            sys_inst = f"{sys_inst}\n\n{channel_instruction}".strip()

        contents = build_genai_contents_with_tools(
            turn,
            tool_history,
            attachment_records=attachment_records,
            types_module=types_module,
        )

        # Prefer streaming when available so tokens start flowing fast to Android/Web
        if streaming and hasattr(provider, "stream_generate"):
            stream_iter = provider.stream_generate(
                contents=contents,
                system_instruction=sys_inst,
                tool_declarations=decls,
                model_name=routing.primary_model,
                client=effective_client,
                is_cancelled_fn=is_cancelled_fn,
                thinking_level=getattr(routing, "thinking_level", None),
                fallback_models=getattr(routing, "fallback_models", ()),
                max_output_tokens=getattr(routing, "max_output_tokens", None),
            )
            buffered_chunks: list[str] = []
            function_calls: list[dict[str, Any]] = []
            raw_model_content: Any = None
            stream_exhausted = False

            def _buffered_plus_rest():
                for c in buffered_chunks:
                    yield c
                if not stream_exhausted:
                    for nxt in stream_iter:
                        txt = getattr(nxt, "text", None)
                        if txt:
                            yield str(txt)

            try:
                for chunk in stream_iter:
                    if is_cancelled_fn and is_cancelled_fn():
                        break
                    cands = getattr(chunk, "candidates", None)
                    if cands and getattr(cands[0], "content", None):
                        raw_model_content = merge_streamed_model_content(
                            raw_model_content,
                            cands[0].content,
                            types_module=types_module,
                        )
                    fcs = getattr(chunk, "function_calls", None)
                    if fcs:
                        for fc in fcs:
                            fc_id = getattr(fc, "id", None)
                            function_calls.append(
                                {
                                    "id": str(fc_id) if fc_id else None,
                                    "provider_id": str(fc_id) if fc_id else None,
                                    "name": str(getattr(fc, "name", "") or "").strip(),
                                    "args": safe_extract_fc_args(fc),
                                }
                            )
                        continue
                    txt = getattr(chunk, "text", None)
                    if txt:
                        buffered_chunks.append(str(txt))
                        if not function_calls:
                            return AgentTurnStep(
                                function_calls=[],
                                text_chunks=_buffered_plus_rest(),
                                raw_model_content=raw_model_content,
                            )
                stream_exhausted = True
            except Exception:
                if hasattr(stream_iter, "close"):
                    stream_iter.close()
                raise

            if function_calls and hasattr(stream_iter, "close"):
                stream_iter.close()
            return AgentTurnStep(
                function_calls=function_calls,
                text_chunks=buffered_chunks,
                raw_model_content=raw_model_content,
            )

        # Fallback to synchronous generate()
        if isinstance(provider, GeminiAIProvider):
            resp = provider.generate(
                contents=contents,
                system_instruction=sys_inst,
                tool_declarations=decls,
                model_name=routing.primary_model,
                client=effective_client,
                is_cancelled_fn=is_cancelled_fn,
                thinking_level=getattr(routing, "thinking_level", None),
                fallback_models=getattr(routing, "fallback_models", ()),
                max_output_tokens=getattr(routing, "max_output_tokens", None),
            )
        else:
            resp = provider.generate(
                contents=contents,
                system_instruction=sys_inst,
                tool_declarations=decls,
                model_name=routing.primary_model,
                client=effective_client,
            )

        fcs = getattr(resp, "function_calls", None) or []
        parsed_fcs: list[dict[str, Any]] = []
        for fc in fcs:
            fc_id = getattr(fc, "id", None)
            parsed_fcs.append(
                {
                    "id": str(fc_id) if fc_id else None,
                    "provider_id": str(fc_id) if fc_id else None,
                    "name": str(getattr(fc, "name", "") or "").strip(),
                    "args": safe_extract_fc_args(fc),
                }
            )
        raw_content = None
        cands = getattr(resp, "candidates", None)
        if cands and getattr(cands[0], "content", None):
            raw_content = cands[0].content
        text_out = str(getattr(resp, "text", None) or "")
        return AgentTurnStep(
            function_calls=parsed_fcs,
            text_chunks=[text_out] if (text_out and not parsed_fcs) else [],
            raw_model_content=raw_content,
        )

    return _model_step


def _extract_pending_approval_card(
    *,
    tool_name: str,
    summary: str,
    artifacts: dict[str, Any],
    device_scopes: set[str],
) -> Optional[dict[str, Any]]:
    approval_type = str(artifacts.get("approval_type") or "").strip()
    if not approval_type:
        if artifacts.get("action_id"):
            approval_type = "desktop_action"
        elif artifacts.get("approval_id") or artifacts.get("plan_id"):
            approval_type = "automation_plan"
        else:
            return None

    target_id = str(
        artifacts.get("action_id")
        or artifacts.get("approval_id")
        or artifacts.get("plan_id")
        or ""
    ).strip()
    if not target_id:
        return None

    req_scopes = set(artifacts.get("required_permissions") or [])
    if approval_type == "desktop_action":
        can_companion = PermissionScope.SENSITIVE_DEVICE_OPS in device_scopes
    else:
        can_companion = bool(artifacts.get("can_companion_approve", req_scopes.issubset(device_scopes)))

    return {
        "approval_type": approval_type,
        "target_id": target_id,
        "action_id": artifacts.get("action_id"),
        "approval_id": artifacts.get("approval_id"),
        "plan_id": artifacts.get("plan_id"),
        "action_type": artifacts.get("action_type") or tool_name,
        "params_hash": artifacts.get("params_hash"),
        "expires_at_utc": artifacts.get("expires_at_utc"),
        "summary": str(artifacts.get("summary") or summary or tool_name),
        "can_companion_approve": can_companion,
        "requires_primary_pc_approval": not can_companion,
    }


def _build_mobile_channel_directive(principal: PairedDevicePrincipal, input_mode: str, timezone_name: str) -> str:
    return (
        "[COMPANION CHANNEL CONTEXT]\n"
        f"Authenticated paired companion device: '{principal.device_name}' ({principal.platform}, device_id={principal.device_id}).\n"
        f"Input mode: {input_mode}. Device scopes: {sorted(principal.scopes)}. User timezone: {timezone_name}.\n"
        "For Windows OS operations (launching apps, focusing windows, workspace file writes, browser URLs, notifications), "
        "queue them with the request_* tools so parameter-bound approvals appear immediately in the companion UI & primary PC.\n"
        "If input_mode='voice', keep spoken replies concise, natural, and crisp for TTS playback while preserving factual accuracy."
    )


def _check_provider_ready(provider: Any) -> None:
    availability = provider.check_availability()
    raw_gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if (
        not raw_gemini_key
        or raw_gemini_key == "PASTE_YOUR_GEMINI_API_KEY_HERE"
        or not availability.available
    ):
        detail = (
            "AI service is not configured. Add GEMINI_API_KEY to backend/.env."
            if (not availability.configured or not raw_gemini_key or raw_gemini_key == "PASTE_YOUR_GEMINI_API_KEY_HERE")
            else (availability.reason or "AI provider is currently unavailable.")
        )
        raise HTTPException(status_code=503, detail=detail)


def stream_mobile_companion_converse(
    *,
    principal: PairedDevicePrincipal,
    message: str,
    conversation_id: Optional[str] = None,
    request_id: Optional[str] = None,
    input_mode: str = "text",
    preferred_language: Optional[str] = None,
    timezone_name: str = "UTC",
    target_device_id: Optional[str] = None,
    model_name: Optional[str] = None,
    research_mode: bool = False,
    provider: Any = None,
    model_step_fn: Optional[Callable[[dict[str, Any], list[dict[str, Any]], int], AgentTurnStep]] = None,
    is_cancelled_fn: Optional[Callable[[], bool]] = None,
    agent_mgr: Optional[WindowsAgentBridgeManager] = None,
    custom_db_path: Optional[Path] = None,
) -> Generator[str, None, None]:
    """Unified SSE generator for paired mobile companion text & voice conversations."""
    if target_device_id and target_device_id.strip() != principal.device_id:
        raise HTTPException(status_code=403, detail="Cross-device conversation access is forbidden.")
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Device lacks read_only permission scope.")

    mgr = agent_mgr or windows_agent_manager
    if mgr.is_emergency_stopped:
        raise HTTPException(
            status_code=423,
            detail="System locked by Emergency Stop. Clear Emergency Stop from the primary PC before conversing.",
        )

    clean_msg = (message or "").strip()
    if not clean_msg:
        raise HTTPException(status_code=400, detail="Message or recognized voice transcript cannot be empty.")

    clean_mode = "voice" if (input_mode or "").strip().lower() == "voice" else "text"
    clean_tz = (timezone_name or "UTC").strip()[:60] or "UTC"
    clean_req_id = _reserve_companion_request_id(
        device_id=principal.device_id,
        request_id=request_id or "",
        conversation_id=conversation_id,
        input_mode=clean_mode,
        custom_db_path=custom_db_path,
    )

    active_model = model_name or "gemini-4-hydrogen"
    provider_name = "gemini"
    routing_tier = "standard"

    if model_step_fn is None:
        resolved_provider = provider or get_ai_provider()
        try:
            resolved_provider.resolve_model(model_name)
        except ModelConfigurationError as cfg_exc:
            raise HTTPException(status_code=400, detail=str(cfg_exc))
        _check_provider_ready(resolved_provider)
        routing = resolved_provider.route_model(
            requested_model=model_name,
            turn_analysis={},
            research_mode=research_mode,
            has_attachments=False,
            message_text=clean_msg,
        )
        active_model = routing.primary_model
        provider_name = getattr(resolved_provider, "name", "gemini")
        routing_tier = routing.routing_tier
        effective_step_fn = build_provider_model_step_fn(
            provider=resolved_provider,
            routing=routing,
            channel_instruction=_build_mobile_channel_directive(principal, clean_mode, clean_tz),
            is_cancelled_fn=is_cancelled_fn,
            streaming=True,
        )
    else:
        effective_step_fn = model_step_fn

    record_security_audit_event(
        event_type="mobile_companion_converse",
        actor_id=principal.device_id,
        scope_required=PermissionScope.READ_ONLY,
        endpoint="/mobile/companion/converse",
        method="POST",
        status="started",
        details=f"mode={clean_mode} request_id={clean_req_id} conv={conversation_id or 'new'}",
        custom_db_path=custom_db_path,
    )

    tool_executions: list[dict[str, Any]] = []
    pending_approvals: list[dict[str, Any]] = []
    clarification_questions: list[dict[str, Any]] = []
    needs_clarification = False
    device_scopes = set(principal.scopes)

    tool_ctx: dict[str, Any] = {
        "actor_scopes": device_scopes,
        "device_id": principal.device_id,
        "actor_id": f"mobile:{principal.device_id}",
        "source_channel": "mobile_companion",
        "timezone": clean_tz,
        "windows_agent_manager": mgr,
    }
    if custom_db_path is not None:
        tool_ctx["custom_db_path"] = custom_db_path

    stream_gen = run_agent_orchestration_sync(
        user_message=clean_msg,
        model_step_fn=effective_step_fn,
        conversation_id=conversation_id,
        model_name=active_model,
        max_tool_calls=MAX_TOOL_CALLS_PER_REQUEST,
        is_cancelled_fn=is_cancelled_fn,
        tool_context=tool_ctx,
        custom_db_path=custom_db_path,
    )

    for frame in stream_gen:
        ev_name, ev_data = _parse_sse_frame(frame)
        if ev_name == "start":
            ev_data["device_id"] = principal.device_id
            ev_data["input_mode"] = clean_mode
            ev_data["request_id"] = clean_req_id
            ev_data["provider"] = provider_name
            ev_data["routing_tier"] = routing_tier
            yield format_sse_event("start", ev_data)
            continue

        if ev_name == "tool_completed":
            tool_executions.append(
                {
                    "call_id": ev_data.get("call_id"),
                    "tool": ev_data.get("tool"),
                    "label": ev_data.get("label"),
                    "status": ev_data.get("status"),
                    "ok": bool(ev_data.get("ok", False)),
                    "verified": bool(ev_data.get("verified", False)),
                    "approval_required": bool(ev_data.get("approval_required", False)),
                    "duration_ms": ev_data.get("duration_ms"),
                    "summary": ev_data.get("summary"),
                    "artifacts": ev_data.get("artifacts") or {},
                }
            )
            artifacts = ev_data.get("artifacts") if isinstance(ev_data.get("artifacts"), dict) else {}
            if ev_data.get("status") == "needs_clarification" or artifacts.get("needs_clarification"):
                needs_clarification = True
                qs = artifacts.get("clarification_questions")
                if isinstance(qs, list):
                    clarification_questions.extend([q for q in qs if isinstance(q, dict)])
            card = (
                _extract_pending_approval_card(
                    tool_name=str(ev_data.get("tool") or ""),
                    summary=str(ev_data.get("summary") or ""),
                    artifacts=artifacts,
                    device_scopes=device_scopes,
                )
                if ev_data.get("approval_required")
                else None
            )
            if card:
                pending_approvals.append(card)
            yield frame
            continue

        if ev_name == "tool_failed":
            tool_executions.append(
                {
                    "call_id": ev_data.get("call_id"),
                    "tool": ev_data.get("tool"),
                    "label": ev_data.get("label"),
                    "status": "failed",
                    "ok": False,
                    "verified": False,
                    "approval_required": False,
                    "summary": ev_data.get("error"),
                    "artifacts": {},
                }
            )
            yield frame
            continue

        if ev_name == "done":
            ev_data["device_id"] = principal.device_id
            ev_data["input_mode"] = clean_mode
            ev_data["request_id"] = clean_req_id
            ev_data["model"] = active_model
            ev_data["provider"] = provider_name
            ev_data["tool_executions"] = tool_executions
            ev_data["pending_approvals"] = pending_approvals
            ev_data["needs_clarification"] = needs_clarification
            ev_data["clarification_questions"] = clarification_questions
            ev_data["emergency_stopped"] = mgr.is_emergency_stopped
            yield format_sse_event("done", ev_data)
            continue

        yield frame


def run_mobile_companion_converse_sync(
    *,
    principal: PairedDevicePrincipal,
    message: str,
    conversation_id: Optional[str] = None,
    request_id: Optional[str] = None,
    input_mode: str = "text",
    preferred_language: Optional[str] = None,
    timezone_name: str = "UTC",
    target_device_id: Optional[str] = None,
    model_name: Optional[str] = None,
    research_mode: bool = False,
    provider: Any = None,
    model_step_fn: Optional[Callable[[dict[str, Any], list[dict[str, Any]], int], AgentTurnStep]] = None,
    agent_mgr: Optional[WindowsAgentBridgeManager] = None,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Run unified conversational orchestration synchronously and return structured JSON."""
    done_payload: Optional[dict[str, Any]] = None
    error_payload: Optional[dict[str, Any]] = None

    for frame in stream_mobile_companion_converse(
        principal=principal,
        message=message,
        conversation_id=conversation_id,
        request_id=request_id,
        input_mode=input_mode,
        preferred_language=preferred_language,
        timezone_name=timezone_name,
        target_device_id=target_device_id,
        model_name=model_name,
        research_mode=research_mode,
        provider=provider,
        model_step_fn=model_step_fn,
        agent_mgr=agent_mgr,
        custom_db_path=custom_db_path,
    ):
        ev_name, ev_data = _parse_sse_frame(frame)
        if ev_name == "done":
            done_payload = ev_data
        elif ev_name == "error":
            error_payload = ev_data

    if error_payload is not None and done_payload is None:
        raise HTTPException(
            status_code=int(error_payload.get("code") or 502),
            detail=str(error_payload.get("detail") or "AI assistant conversation failed."),
        )
    if done_payload is None:
        raise HTTPException(status_code=502, detail="AI returned an empty response.")
    return done_payload


def list_mobile_companion_conversations(
    *,
    principal: PairedDevicePrincipal,
    limit: int = 30,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required.")
    items = list_conversations_db(limit=max(1, min(limit, 50)), custom_db_path=custom_db_path)
    return {"device_id": principal.device_id, "conversations": items}


def get_mobile_companion_conversation_messages(
    *,
    principal: PairedDevicePrincipal,
    conversation_id: str,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required.")
    conv = get_conversation_db(conversation_id, custom_db_path=custom_db_path)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    msgs = get_conversation_messages_db(conversation_id, custom_db_path=custom_db_path)
    return {"device_id": principal.device_id, "conversation": conv, "messages": msgs}


def get_mobile_companion_action_status(
    *,
    principal: PairedDevicePrincipal,
    action_id: str,
    agent_mgr: Optional[WindowsAgentBridgeManager] = None,
) -> dict[str, Any]:
    """Allow a paired phone to inspect live status of a desktop action IT requested."""
    if not principal.has_scope(PermissionScope.READ_ONLY):
        raise HTTPException(status_code=403, detail="Scope 'read_only' required.")
    mgr = agent_mgr or windows_agent_manager
    try:
        rec = mgr.get_desktop_action(action_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    expected_requester = f"mobile:{principal.device_id}"
    if rec.get("requested_by") != expected_requester:
        raise HTTPException(status_code=403, detail="Cross-device desktop action access is forbidden.")
    return rec


def decide_companion_unified_action(
    *,
    principal: PairedDevicePrincipal,
    decision: str,
    approval_type: str,
    target_id: str,
    expected_params_hash: Optional[str] = None,
    reason: str = "",
    execute_plan: bool = True,
    agent_mgr: Optional[WindowsAgentBridgeManager] = None,
    custom_db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Handle in-chat interactive approval card decisions from Android companion cleanly & securely."""
    if not principal.has_scope(PermissionScope.APP_OPERATIONS):
        raise HTTPException(status_code=403, detail="Scope 'app_operations' required.")

    mgr = agent_mgr or windows_agent_manager
    if mgr.is_emergency_stopped:
        raise HTTPException(status_code=423, detail="Emergency Stop is active. Approval decisions are locked.")

    clean_dec = (decision or "").strip().lower()
    if clean_dec not in {"approve", "reject", "cancel"}:
        raise HTTPException(status_code=400, detail="decision must be approve, reject, or cancel.")

    clean_type = (approval_type or "").strip().lower()
    clean_id = (target_id or "").strip()
    if not clean_id:
        raise HTTPException(status_code=400, detail="target_id is required.")

    if clean_type == "desktop_action":
        try:
            rec = mgr.get_desktop_action(clean_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        if rec.get("requested_by") != f"mobile:{principal.device_id}":
            raise HTTPException(status_code=403, detail="Cannot act on a desktop action requested by another device.")
        if clean_dec == "approve":
            raise HTTPException(
                status_code=403,
                detail="Desktop OS actions require Primary PC approval (sensitive_device_ops). Please approve on your Windows PC.",
            )
        cancelled = mgr.cancel_desktop_action(
            action_id=clean_id,
            actor_id=f"mobile:{principal.device_id}",
            reason=reason or "Cancelled by user on mobile companion.",
        )
        return {"approval_type": "desktop_action", "status": cancelled["lifecycle_state"], "record": cancelled}

    if clean_type == "automation_plan":
        res = decide_companion_approval(
            principal=principal,
            approval_id=clean_id,
            decision=clean_dec,
            expected_params_hash=expected_params_hash,
            reason=reason,
            custom_db_path=custom_db_path,
        )
        executed = None
        if clean_dec == "approve" and execute_plan and res.get("subject_type") == "plan" and res.get("subject_id"):
            executed = execute_companion_plan(
                principal=principal,
                plan_id=str(res["subject_id"]),
                approval_id=clean_id,
                expected_params_hash=expected_params_hash or res.get("params_hash"),
                custom_db_path=custom_db_path,
            )
        return {"approval_type": "automation_plan", "status": res.get("status", clean_dec), "approval": res, "execution": executed}

    if clean_type == "voice_command":
        if clean_dec == "approve":
            res = confirm_mobile_voice_command(
                principal=principal,
                command_id=clean_id,
                expected_params_hash=expected_params_hash,
                custom_db_path=custom_db_path,
            )
        else:
            res = cancel_mobile_voice_command(
                principal=principal,
                command_id=clean_id,
                custom_db_path=custom_db_path,
            )
        return {"approval_type": "voice_command", "status": res.get("status"), "command": res}

    raise HTTPException(status_code=400, detail=f"Unsupported approval_type '{approval_type}'.")
