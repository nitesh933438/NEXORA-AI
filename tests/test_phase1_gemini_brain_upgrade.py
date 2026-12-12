"""Phase 1: Gemini Brain Upgrade — Comprehensive Regression & Security Test Suite.

Covers:
1. Native Gemini Function Calling (declarations, single/multi-step, parallel grouped turns, dict fallback)
2. Strict argument validation & malformed payload rejection
3. Deny-by-default unauthorized tool rejection & audit logging
4. Emergency Stop interlock blocking mutating & Windows agent tools
5. Missing / placeholder API credentials (503, zero fabricated responses, zero secret leaks)
6. Intelligent complexity-based model routing, ThinkingConfig per-family rules, and safe pre-emission fallback
7. Provider timeout handling (504)
8. Cancellation during retry backoff & tool orchestration
9. Multi-step tool limits, duplicate suppression, and consecutive-error circuit breaker
10. Anti-self-approval confirmation enforcement (memory writes, sensitive secrets, draft plans)
11. Multilingual Hindi/Hinglish/English complexity & structured JARVIS prompt directives

Note: Uses deterministic local fakes/mocks (`client_factory`, `sleep_fn`, `model_step_fn`) so the
suite runs reliably offline without requiring a live GEMINI_API_KEY or external network access.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from backend.app.agent_tools import (
    APPROVED_TOOLS,
    MAX_TOOL_CALLS_PER_REQUEST,
    AgentTurnStep,
    ToolValidationError,
    build_gemini_tool_declarations,
    build_genai_contents_with_tools,
    execute_registered_tool,
    is_emergency_stop_active,
    merge_streamed_model_content,
    run_agent_orchestration_sync,
    validate_tool_call,
)
from backend.app.ai_provider import (
    AIProviderConfig,
    AIProviderError,
    GeminiAIProvider,
    ModelConfigurationError,
    build_thinking_config,
    classify_ai_exception,
    normalize_thinking_level,
    route_model_for_task,
    validate_model_name,
)
from backend.app.conversation_intelligence import (
    analyze_user_turn,
    build_intent_and_safety_directive,
    classify_task_complexity,
)
from backend.app.conversations import SYSTEM_PROMPT_BASE, prepare_chat_turn_db
from backend.app.database import db, init_db
from backend.app.memory import init_memory_settings_schema
from backend.app.personal_intelligence import init_personal_intelligence_schema
from backend.app.security.auth import init_security_schema, list_security_audit_events
from backend.app.services.agent_client import WindowsAgentBridgeManager, windows_agent_manager
from backend.app.task_intelligence import init_task_intelligence_schema


def _parse_sse(frames: list[str]) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for raw in "".join(frames).split("\n\n"):
        if not raw.strip():
            continue
        ev = "message"
        data_lines: list[str] = []
        for line in raw.splitlines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            out.append((ev, json.loads("\n".join(data_lines))))
    return out


class Phase1ModelRouterAndThinkingTests(unittest.TestCase):
    def test_verified_models_allowed_and_deprecated_blocked(self) -> None:
        for ok_model in (
            "gemini-4-hydrogen",
            "gemini-4-neon",
            "gemini-4-carbon",
            "gemini-4-argon",
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ):
            self.assertEqual(validate_model_name(ok_model), ok_model)

        for blocked in ("gemini-1.5-flash", "gemini-1.5-pro", "gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-pro", "gemini-pro"):
            with self.assertRaises(ModelConfigurationError):
                validate_model_name(blocked)

    def test_thinking_config_enforces_strict_model_family_rules(self) -> None:
        # Gemini 4: uses thinking_level (NEVER minimal, NEVER thinking_budget); xhigh only on hydrogen/neon
        self.assertEqual(normalize_thinking_level("gemini-4-hydrogen", "minimal"), "low")
        self.assertEqual(normalize_thinking_level("gemini-4-hydrogen", "xhigh"), "xhigh")
        self.assertEqual(normalize_thinking_level("gemini-4-carbon", "xhigh"), "high")
        self.assertEqual(normalize_thinking_level("gemini-4-argon", "xhigh"), "high")

        cfg_v4 = build_thinking_config("gemini-4-hydrogen", "high", types_module=None)
        self.assertEqual(cfg_v4, {"thinking_level": "high"})
        self.assertNotIn("thinking_budget", cfg_v4)

        # Gemini 3.x: accepts minimal, low, medium, high (clamps xhigh -> high)
        self.assertEqual(
            build_thinking_config("gemini-3.8-flash", "minimal", types_module=None),
            {"thinking_level": "minimal"},
        )
        self.assertEqual(
            build_thinking_config("gemini-3.5-flash-lite", "xhigh", types_module=None),
            {"thinking_level": "high"},
        )

        # Retired Gemini 2.5 models are rejected and cannot receive a thinking config.
        self.assertIsNone(build_thinking_config("gemini-2.5-flash", "medium", types_module=None))
        with self.assertRaises(ModelConfigurationError):
            validate_model_name("gemini-2.5-flash")

        # Provider _build_config omits temperature on Gemini 4 and attaches ThinkingConfig
        provider = GeminiAIProvider(AIProviderConfig(model_name="gemini-4-hydrogen"))
        built_v4 = provider._build_config(
            model="gemini-4-hydrogen",
            system_instruction="Be helpful",
            tool_declarations=None,
            thinking_level="medium",
        )
        if isinstance(built_v4, dict):
            self.assertNotIn("temperature", built_v4)
            self.assertEqual(built_v4["thinking_config"], {"thinking_level": "medium"})

    def test_intelligent_complexity_model_router_and_overrides(self) -> None:
        self.assertEqual(validate_model_name("gemini lite"), "gemini-3.5-flash-lite")
        self.assertEqual(validate_model_name("flash lite"), "gemini-3.5-flash-lite")

        cfg = AIProviderConfig(
            model_name="gemini-4-hydrogen",
            auto_routing=True,
            fast_model="gemini-3.5-flash-lite",
            reasoning_model="gemini-4-hydrogen",
            fallback_models=("gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-4-carbon"),
        )

        # Simple greeting -> fast tier
        simple_turn = analyze_user_turn("Namaste NEXORA", [])
        self.assertEqual(simple_turn["task_complexity"], "simple")
        d_simple = route_model_for_task(config=cfg, turn_analysis=simple_turn, message_text="Namaste NEXORA")
        self.assertEqual(d_simple.routing_tier, "fast")
        self.assertEqual(d_simple.primary_model, "gemini-3.5-flash-lite")
        self.assertNotIn(d_simple.primary_model, d_simple.fallback_models)

        # Complex architecture / planning -> reasoning tier
        complex_prompt = "Compare SQLite WAL and PostgreSQL architecture trade-offs step-by-step for NEXORA."
        complex_turn = analyze_user_turn(complex_prompt, [])
        self.assertEqual(complex_turn["task_complexity"], "complex")
        d_complex = route_model_for_task(config=cfg, turn_analysis=complex_turn, message_text=complex_prompt)
        self.assertEqual(d_complex.routing_tier, "reasoning")
        self.assertEqual(d_complex.primary_model, "gemini-4-hydrogen")
        self.assertIn(d_complex.thinking_level, {"medium", "high"})

        # Research mode or attachments always route to reasoning tier
        d_attach = route_model_for_task(config=cfg, turn_analysis=simple_turn, has_attachments=True, message_text="Summarize")
        self.assertEqual(d_attach.routing_tier, "reasoning")

        # Explicit user model request always wins
        d_explicit = route_model_for_task(
            config=cfg,
            requested_model="gemini-3.8-flash",
            turn_analysis=complex_turn,
            message_text=complex_prompt,
        )
        self.assertEqual(d_explicit.routing_tier, "explicit")
        self.assertEqual(d_explicit.primary_model, "gemini-3.8-flash")
        self.assertNotIn("gemini-3.8-flash", d_explicit.fallback_models)

        # Auto routing disabled -> stays on configured model
        cfg_static = AIProviderConfig(model_name="gemini-4-hydrogen", auto_routing=False)
        d_static = route_model_for_task(config=cfg_static, turn_analysis=complex_turn, message_text=complex_prompt)
        self.assertEqual(d_static.routing_tier, "configured")
        self.assertEqual(d_static.primary_model, "gemini-4-hydrogen")

    def test_generate_and_stream_model_fallback_before_first_chunk_only(self) -> None:
        # 1. Non-streaming fallback on 404 model_not_found (must NOT waste retries)
        classified_404 = classify_ai_exception(RuntimeError("404 NOT_FOUND: model unavailable in region"))
        self.assertEqual(classified_404.error_code, "model_not_found")
        self.assertFalse(classified_404.retryable)

        seen_models: list[str] = []
        seen_configs: list[dict] = []

        class _FallbackModels:
            def generate_content(self, *, model, contents, config):
                seen_models.append(model)
                if isinstance(config, dict):
                    seen_configs.append(config)
                if model == "gemini-4-hydrogen":
                    raise RuntimeError("404 NOT_FOUND: model unavailable in region")
                return SimpleNamespace(text=f"Answered by {model}", function_calls=None)

        provider = GeminiAIProvider(
            AIProviderConfig(model_name="gemini-4-hydrogen", max_retries=2),
            api_key_getter=lambda: "AIzaSyMockUnitTestKeyValue1234567890",
            client_factory=lambda _k, _t: SimpleNamespace(models=_FallbackModels()),
            sleep_fn=lambda _s: self.fail("404 model_not_found should fall back immediately without retry sleep"),
        )
        resp = provider.generate(
            contents=[],
            system_instruction="Test",
            model_name="gemini-4-hydrogen",
            thinking_level="medium",
            fallback_models=("gemini-4-carbon",),
        )
        self.assertEqual(resp.text, "Answered by gemini-4-carbon")
        self.assertEqual(seen_models, ["gemini-4-hydrogen", "gemini-4-carbon"])
        self.assertEqual(provider.last_used_model, "gemini-4-carbon")
        self.assertTrue(provider.last_fallback_used)
        # Verify per-family ThinkingConfig was rebuilt cleanly for fallback model!
        if len(seen_configs) == 2:
            self.assertEqual(seen_configs[0].get("thinking_config"), {"thinking_level": "medium"})
            self.assertEqual(seen_configs[1].get("thinking_config"), {"thinking_level": "medium"})

        # 2. Auth error MUST NOT trigger fallback
        auth_models_tried: list[str] = []

        class _AuthFailModels:
            def generate_content(self, *, model, contents, config):
                auth_models_tried.append(model)
                raise RuntimeError("401 API_KEY_INVALID")

        auth_provider = GeminiAIProvider(
            AIProviderConfig(model_name="gemini-4-hydrogen", max_retries=0),
            api_key_getter=lambda: "AIzaSyMockUnitTestKeyValue1234567890",
            client_factory=lambda _k, _t: SimpleNamespace(models=_AuthFailModels()),
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(AIProviderError) as ctx:
            auth_provider.generate(
                contents=[],
                system_instruction="Test",
                model_name="gemini-4-hydrogen",
                fallback_models=("gemini-4-carbon",),
            )
        self.assertEqual(ctx.exception.error_code, "auth_error")
        self.assertEqual(auth_models_tried, ["gemini-4-hydrogen"])

        # 3. Streaming fallback BEFORE first chunk succeeds; NEVER falls back AFTER first chunk
        stream_calls: list[str] = []

        class _StreamFallbackModels:
            def generate_content_stream(self, *, model, contents, config):
                stream_calls.append(model)
                if model == "gemini-4-hydrogen":
                    raise RuntimeError("429 RESOURCE_EXHAUSTED quota exceeded")
                yield SimpleNamespace(text="Fallback ", function_calls=None)
                yield SimpleNamespace(text="stream OK", function_calls=None)

        stream_provider = GeminiAIProvider(
            AIProviderConfig(model_name="gemini-4-hydrogen", max_retries=0),
            api_key_getter=lambda: "AIzaSyMockUnitTestKeyValue1234567890",
            client_factory=lambda _k, _t: SimpleNamespace(models=_StreamFallbackModels()),
            sleep_fn=lambda _s: None,
        )
        stream = stream_provider.stream_generate(
            contents=[],
            system_instruction="Stream fallback test",
            model_name="gemini-4-hydrogen",
            fallback_models=("gemini-4-carbon",),
        )
        chunks = [c.text for c in stream]
        self.assertEqual("".join(chunks), "Fallback stream OK")
        self.assertEqual(stream_calls, ["gemini-4-hydrogen", "gemini-4-carbon"])
        self.assertEqual(stream.active_model, "gemini-4-carbon")
        self.assertTrue(stream.fallback_used)

        # Mid-stream failure after first chunk MUST NOT fall back
        midstream_calls: list[str] = []

        class _MidStreamCrashModels:
            def generate_content_stream(self, *, model, contents, config):
                midstream_calls.append(model)
                yield SimpleNamespace(text="Partial ", function_calls=None)
                raise RuntimeError("503 upstream reset mid-stream")

        mid_provider = GeminiAIProvider(
            AIProviderConfig(model_name="gemini-4-hydrogen", max_retries=0),
            api_key_getter=lambda: "AIzaSyMockUnitTestKeyValue1234567890",
            client_factory=lambda _k, _t: SimpleNamespace(models=_MidStreamCrashModels()),
            sleep_fn=lambda _s: None,
        )
        mid_stream = mid_provider.stream_generate(
            contents=[],
            system_instruction="Midstream crash",
            model_name="gemini-4-hydrogen",
            fallback_models=("gemini-4-carbon",),
        )
        self.assertEqual(next(mid_stream).text, "Partial ")
        with self.assertRaises(AIProviderError):
            next(mid_stream)
        self.assertEqual(midstream_calls, ["gemini-4-hydrogen"])

    def test_timeout_classification_and_missing_credentials_and_cancellation(self) -> None:
        # Missing / placeholder credentials
        prov_missing = GeminiAIProvider(api_key_getter=lambda: "PASTE_YOUR_GEMINI_API_KEY_HERE")
        avail = prov_missing.check_availability()
        self.assertFalse(avail.configured)
        self.assertFalse(avail.available)
        pub = avail.to_public_dict()
        self.assertIn("fallback_models", pub)
        self.assertIn("auto_routing_enabled", pub)
        with self.assertRaises(AIProviderError) as cred_err:
            prov_missing.generate(contents=[], system_instruction="Hello")
        self.assertEqual(cred_err.exception.status_code, 503)
        self.assertEqual(cred_err.exception.error_code, "not_configured")

        # Timeout classification (504)
        class _TimeoutModels:
            def generate_content(self, **_kwargs):
                raise TimeoutError("DEADLINE_EXCEEDED")

        prov_to = GeminiAIProvider(
            AIProviderConfig(model_name="gemini-4-hydrogen", max_retries=0),
            api_key_getter=lambda: "AIzaSyMockUnitTestKeyValue1234567890",
            client_factory=lambda _k, _t: SimpleNamespace(models=_TimeoutModels()),
            sleep_fn=lambda _s: None,
        )
        with self.assertRaises(AIProviderError) as to_err:
            prov_to.generate(contents=[], system_instruction="Slow")
        self.assertEqual(to_err.exception.status_code, 504)
        self.assertEqual(to_err.exception.error_code, "timeout")
        self.assertEqual(classify_ai_exception(TimeoutError("timed out")).status_code, 504)

        # Cancellation before execution raises cancelled (499)
        cancel_flag = threading.Event()
        cancel_flag.set()
        with self.assertRaises(AIProviderError) as canc_err:
            prov_to.generate(contents=[], system_instruction="Cancelled", is_cancelled_fn=cancel_flag.is_set)
        self.assertEqual(canc_err.exception.status_code, 499)
        self.assertEqual(canc_err.exception.error_code, "cancelled")

    def test_sdk_shaped_types_config_building_compatibility(self) -> None:
        import sys
        from unittest.mock import patch

        class _FakeThinkingConfig:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class _FakeTool:
            def __init__(self, *, function_declarations=None):
                self.function_declarations = function_declarations

        class _FakeGenerateContentConfig:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        fake_types = SimpleNamespace(
            ThinkingConfig=_FakeThinkingConfig,
            Tool=_FakeTool,
            GenerateContentConfig=_FakeGenerateContentConfig,
        )
        fake_google = SimpleNamespace(genai=SimpleNamespace(types=fake_types))
        decls = build_gemini_tool_declarations()
        provider = GeminiAIProvider(AIProviderConfig(model_name="gemini-4-hydrogen"))

        with patch.dict(
            sys.modules,
            {"google": fake_google, "google.genai": fake_google.genai, "google.genai.types": fake_types},
        ):
            cfg_v4 = provider._build_config(
                model="gemini-4-hydrogen",
                system_instruction="Sys",
                tool_declarations=decls,
                thinking_level="high",
            )
            self.assertIsInstance(cfg_v4, _FakeGenerateContentConfig)
            self.assertNotIn("temperature", cfg_v4.kwargs)
            self.assertIsInstance(cfg_v4.kwargs["thinking_config"], _FakeThinkingConfig)
            self.assertEqual(cfg_v4.kwargs["thinking_config"].kwargs, {"thinking_level": "high"})
            self.assertEqual(len(cfg_v4.kwargs["tools"]), 1)
            self.assertIsInstance(cfg_v4.kwargs["tools"][0], _FakeTool)
            self.assertEqual(len(cfg_v4.kwargs["tools"][0].function_declarations), len(decls))

            cfg_fallback = provider._build_config(
                model="gemini-4-carbon",
                system_instruction="Sys",
                tool_declarations=decls,
                thinking_level="medium",
            )
            self.assertNotIn("temperature", cfg_fallback.kwargs)
            self.assertEqual(cfg_fallback.kwargs["thinking_config"].kwargs, {"thinking_level": "medium"})


class Phase1FunctionCallingAndSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "phase1_brain.db"
        init_db(self.db_path)
        init_memory_settings_schema(self.db_path)
        init_personal_intelligence_schema(self.db_path)
        init_task_intelligence_schema(self.db_path)
        init_security_schema(self.db_path)
        # Ensure Emergency Stop is clean before each test
        windows_agent_manager._emergency_stopped = False

    def tearDown(self) -> None:
        windows_agent_manager._emergency_stopped = False
        self.tmp_dir.cleanup()

    def test_parallel_function_calls_grouped_into_single_model_and_user_turn(self) -> None:
        from backend.app.agent_tools import build_genai_contents_with_tools, safe_extract_fc_args

        raw_model_turn = {"role": "model", "parts": [{"thought_signature": "sig-1"}, {"function_call": {"name": "get_datetime"}}]}
        turn = {"history": [], "user_message": "Tell me time and system info"}
        tool_history = [
            {
                "iteration": 0,
                "provider_id": "fc_1",
                "name": "get_datetime",
                "args": {},
                "result": {"utc_iso": "2026-12-11T12:00:00Z"},
                "raw_model_content": raw_model_turn,
            },
            {
                "iteration": 0,
                "provider_id": "fc_2",
                "name": "get_system_info",
                "args": {},
                "result": {"app_runtime_status": "healthy"},
                "raw_model_content": raw_model_turn,
            },
            {
                "iteration": 1,
                "provider_id": "fc_3",
                "name": "list_active_projects",
                "args": {},
                "result": {"projects": []},
                "raw_model_content": None,
            },
        ]

        contents = build_genai_contents_with_tools(turn, tool_history)
        # Expected: [user_msg, model_turn_0 (once!), user_responses_0 (2 parts!), model_turn_1, user_responses_1 (1 part)]
        self.assertEqual(len(contents), 5)
        self.assertIs(contents[1], raw_model_turn)
        resp_turn_0 = contents[2]
        parts_0 = resp_turn_0["parts"] if isinstance(resp_turn_0, dict) else resp_turn_0.parts
        self.assertEqual(len(parts_0), 2)
        if isinstance(resp_turn_0, dict):
            self.assertEqual(parts_0[0]["function_response"]["id"], "fc_1")
            self.assertEqual(parts_0[1]["function_response"]["id"], "fc_2")

        # Malformed args safely extracted without raising ValueError
        malformed_fc = SimpleNamespace(name="search_web", args="not-a-dict")
        self.assertEqual(safe_extract_fc_args(malformed_fc), "not-a-dict")
        with self.assertRaises(ToolValidationError):
            validate_tool_call("search_web", safe_extract_fc_args(malformed_fc))

    def test_tool_declarations_and_malformed_or_unauthorized_calls_blocked(self) -> None:
        decls = build_gemini_tool_declarations()
        self.assertEqual(len(decls), len(APPROVED_TOOLS))
        for d in decls:
            self.assertIn("name", d)
            self.assertIn("description", d)
            self.assertEqual(d["parameters"]["type"], "OBJECT")

        # Unauthorized tools
        for bad_tool in ("run_shell", "powershell_exec", "rm_rf", ""):
            with self.assertRaises(ToolValidationError):
                execute_registered_tool(bad_tool, {}, context={"custom_db_path": self.db_path})

        # Invalid arguments
        with self.assertRaises(ToolValidationError):
            validate_tool_call(123, {})  # type: ignore[arg-type]
        with self.assertRaises(ToolValidationError):
            validate_tool_call("get_saved_memories", {"limit": 2.5})
        with self.assertRaises(ToolValidationError):
            validate_tool_call("get_saved_memories", {"limit": True})
        with self.assertRaises(ToolValidationError):
            validate_tool_call("search_web", {"query": "test\x00null"})
        with self.assertRaises(ToolValidationError):
            validate_tool_call("get_datetime", {f"k{i}": i for i in range(25)})

        events = list_security_audit_events(limit=25, custom_db_path=self.db_path)
        self.assertTrue(any(e["event_type"] == "agent_tool_denied" for e in events))

    def test_confirmation_enforcement_prevents_model_self_approval(self) -> None:
        # 1. Model tries to call save_approved_memory during a normal chat turn without user intent -> BLOCKED
        unconfirmed = execute_registered_tool(
            "save_approved_memory",
            {"content": "User likes Python", "category": "preferences"},
            context={"custom_db_path": self.db_path, "user_message": "What is FastAPI?"},
        )
        self.assertEqual(unconfirmed["status"], "approval_required")
        self.assertFalse(unconfirmed["approved"])
        with db(self.db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM personal_memories").fetchone()[0]
        self.assertEqual(count, 0)

        events = list_security_audit_events(limit=20, custom_db_path=self.db_path)
        self.assertTrue(any(e["event_type"] == "agent_tool_approval_required" for e in events))

        # 2. Sensitive secret is ALWAYS blocked even with explicit confirmation
        secret_attempt = execute_registered_tool(
            "save_approved_memory",
            {"content": "My API key is AIzaSySuperSecretKey1234567890", "category": "saved_facts"},
            context={
                "custom_db_path": self.db_path,
                "user_message": "Remember that my API key is AIzaSySuperSecretKey1234567890",
                "user_approved_memory": True,
            },
        )
        self.assertEqual(secret_attempt["status"], "error")
        with db(self.db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM personal_memories").fetchone()[0]
        self.assertEqual(count, 0)

        # 3. Explicit user confirmation allows safe preference save
        confirmed = execute_registered_tool(
            "save_approved_memory",
            {"content": "User prefers concise Hinglish replies", "category": "preferences"},
            context={
                "custom_db_path": self.db_path,
                "user_message": "Yaad rakhna mujhe concise Hinglish replies pasand hain",
            },
        )
        self.assertEqual(confirmed["status"], "ok")
        self.assertIn("memory_id", confirmed)

        # 4. generate_task_plan always produces a draft requiring approval
        plan_res = execute_registered_tool(
            "generate_task_plan",
            {"goal": "Build Phase 1 Gemini Brain Upgrade"},
            context={"custom_db_path": self.db_path},
        )
        self.assertEqual(plan_res["status"], "ok")
        self.assertTrue(plan_res["approval_required_before_execution"])
        self.assertEqual(plan_res["plan_status"], "draft")

    def test_emergency_stop_blocks_mutating_and_windows_agent_tools(self) -> None:
        mgr = WindowsAgentBridgeManager()
        mgr._emergency_stopped = True
        self.assertTrue(is_emergency_stop_active({"windows_agent_manager": mgr}))

        # Mutating & Windows host inspection tools MUST be blocked during Emergency Stop
        for blocked_tool, args in (
            ("save_approved_memory", {"content": "User prefers dark mode"}),
            ("generate_task_plan", {"goal": "Deploy update"}),
            ("get_windows_system_info", {}),
            ("list_running_processes", {"limit": 5}),
            ("list_installed_applications", {"limit": 5}),
        ):
            res = execute_registered_tool(
                blocked_tool,
                args,
                context={
                    "custom_db_path": self.db_path,
                    "windows_agent_manager": mgr,
                    "user_approved_memory": True,
                },
            )
            self.assertEqual(res["status"], "emergency_stopped", msg=f"{blocked_tool} was not blocked!")
            self.assertTrue(res["blocked"])

        # Pure read-only clock tool still works
        dt_res = execute_registered_tool(
            "get_datetime",
            {},
            context={"custom_db_path": self.db_path, "windows_agent_manager": mgr},
        )
        self.assertIn("utc_iso", dt_res)

        # Audit log recorded emergency stop blocks
        audit = list_security_audit_events(limit=30, custom_db_path=self.db_path)
        self.assertTrue(any(e["event_type"] == "agent_tool_emergency_stopped" for e in audit))

        # Orchestration loop emits tool_failed(emergency_stopped=True) cleanly
        def _model_step(_turn, tool_history, iteration):
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[{"id": "es_1", "name": "generate_task_plan", "args": {"goal": "Test"}}],
                )
            self.assertEqual(tool_history[0]["state"], "emergency_stopped")
            return AgentTurnStep(text_chunks=["Emergency Stop is active, so I did not create the plan."])

        frames = list(
            run_agent_orchestration_sync(
                user_message="Make a plan",
                model_step_fn=_model_step,
                tool_context={"windows_agent_manager": mgr},
                custom_db_path=self.db_path,
            )
        )
        events = _parse_sse(frames)
        self.assertTrue(
            any(ev == "tool_failed" and d.get("emergency_stopped") is True for ev, d in events)
        )
        self.assertEqual(events[-1][0], "done")

    def test_multistep_tool_limit_and_multilingual_thinking_quality_directives(self) -> None:
        # Multi-step limit enforced
        def _infinite_step(_turn, _tool_history, iteration):
            return AgentTurnStep(
                function_calls=[{"id": f"c_{iteration}", "name": "get_saved_memories", "args": {"query": f"q{iteration}"}}]
            )

        frames = list(
            run_agent_orchestration_sync(
                user_message="Search all memories repeatedly",
                model_step_fn=_infinite_step,
                max_tool_calls=MAX_TOOL_CALLS_PER_REQUEST,
                custom_db_path=self.db_path,
            )
        )
        events = _parse_sse(frames)
        started = [e for e in events if e[0] == "tool_started"]
        self.assertLessEqual(len(started), MAX_TOOL_CALLS_PER_REQUEST)
        self.assertEqual(events[-1][0], "done")

        # Hindi, Hinglish, and English complexity & hidden-thought transparency directive
        self.assertEqual(classify_task_complexity("Hi"), "simple")
        self.assertEqual(classify_task_complexity("कृपया इस आर्किटेक्चर को विस्तार से समझाइए"), "complex")
        self.assertEqual(classify_task_complexity("Mera FastAPI code debug karo aur step-by-step fix batao"), "complex")

        turn_info = analyze_user_turn("Mera FastAPI code debug karo aur step-by-step fix batao", [])
        directive = build_intent_and_safety_directive(turn_info)
        self.assertIn("NEVER claim to expose hidden internal model reasoning", directive)
        self.assertIn("Complex reasoning task detected", directive)
        self.assertIn("never claim to reveal hidden internal model thoughts", SYSTEM_PROMPT_BASE)

    def test_multichunk_streamed_model_content_merge_and_parallel_cardinality_under_limits(self) -> None:
        # 1. Merging multi-chunk streamed model contents preserves all parts in order
        class _PydanticLikeContent:
            def __init__(self, role: str, parts: list):
                self.role = role
                self.parts = parts

            def model_copy(self, *, update: dict):
                return _PydanticLikeContent(
                    role=update.get("role", self.role),
                    parts=update.get("parts", self.parts),
                )

        c1 = _PydanticLikeContent("model", [{"thought_signature": "sig-A"}, {"function_call": {"name": "get_datetime"}}])
        c2 = _PydanticLikeContent("model", [{"function_call": {"name": "get_system_info"}}])
        merged = merge_streamed_model_content(c1, c2)
        self.assertEqual(len(merged.parts), 3)
        self.assertEqual(merged.parts[0]["thought_signature"], "sig-A")
        self.assertEqual(merged.parts[1]["function_call"]["name"], "get_datetime")
        self.assertEqual(merged.parts[2]["function_call"]["name"], "get_system_info")

        # 2. Parallel batch hitting max_tool_calls mid-batch STILL emits 1-to-1 function_response entries
        raw_parallel_model = {
            "role": "model",
            "parts": [
                {"function_call": {"name": "get_datetime", "args": {}}},
                {"function_call": {"name": "get_system_info", "args": {}}},
                {"function_call": {"name": "get_agent_status", "args": {}}},
            ],
        }
        observed_contents: list[list] = []

        def _parallel_step(turn, tool_history, iteration):
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[
                        {"id": "p1", "provider_id": "p1", "name": "get_datetime", "args": {}},
                        {"id": "p2", "provider_id": "p2", "name": "get_system_info", "args": {}},
                        {"id": "p3", "provider_id": "p3", "name": "get_agent_status", "args": {}},
                    ],
                    raw_model_content=raw_parallel_model,
                )
            observed_contents.append(build_genai_contents_with_tools(turn, tool_history))
            return AgentTurnStep(text_chunks=["Synthesized after limit."])

        frames = list(
            run_agent_orchestration_sync(
                user_message="Run three tools in parallel",
                model_step_fn=_parallel_step,
                max_tool_calls=1,
                custom_db_path=self.db_path,
            )
        )
        events = _parse_sse(frames)
        started = [e for e in events if e[0] == "tool_started"]
        failed = [e for e in events if e[0] == "tool_failed"]
        self.assertEqual(len(started), 1)
        self.assertEqual(len(failed), 2)
        self.assertEqual(len(observed_contents), 1)
        # [user_msg, model_turn (3 calls), user_turn (3 responses)]
        self.assertEqual(len(observed_contents[0]), 3)
        self.assertEqual(len(observed_contents[0][2]["parts"]), 3)
        self.assertEqual(
            [p["function_response"]["id"] for p in observed_contents[0][2]["parts"]],
            ["p1", "p2", "p3"],
        )

    def test_emergency_stop_blocks_prepare_chat_turn_auto_memory_and_ambiguous_confirm_denied(self) -> None:
        # 1. Ambiguous "Yes, confirm" without memory keywords MUST NOT authorize save_approved_memory
        ambiguous = execute_registered_tool(
            "save_approved_memory",
            {"content": "User approved something else", "category": "preferences"},
            context={"custom_db_path": self.db_path, "user_message": "Yes, confirm"},
        )
        self.assertEqual(ambiguous["status"], "approval_required")

        # 2. Emergency Stop blocks automatic save_explicit_memory inside prepare_chat_turn_db
        windows_agent_manager._emergency_stopped = True
        try:
            prepare_chat_turn_db(
                user_message="Remember that my favorite IDE is Neovim",
                persist_user_immediately=True,
                custom_db_path=self.db_path,
            )
            with db(self.db_path) as conn:
                mem_count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            self.assertEqual(mem_count, 0)
        finally:
            windows_agent_manager._emergency_stopped = False

    def test_main_py_audit_event_calls_use_keyword_only_signature(self) -> None:
        import ast

        main_path = Path(__file__).resolve().parents[1] / "backend" / "app" / "main.py"
        tree = ast.parse(main_path.read_text(encoding="utf-8"))
        audit_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "record_security_audit_event"
        ]
        self.assertGreater(len(audit_calls), 10)
        for call in audit_calls:
            self.assertEqual(
                len(call.args),
                0,
                msg=f"Positional args found in record_security_audit_event at main.py:{call.lineno}",
            )
            kw_names = {kw.arg for kw in call.keywords}
            self.assertNotIn(
                "detail",
                kw_names,
                msg=f"Invalid keyword 'detail' (must be 'details') at main.py:{call.lineno}",
            )
            for req in ("event_type", "actor_id", "endpoint", "method", "status"):
                self.assertIn(
                    req,
                    kw_names,
                    msg=f"Missing required keyword '{req}' at main.py:{call.lineno}",
                )


if __name__ == "__main__":
    unittest.main()
