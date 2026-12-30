import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from backend.app.agent_tools import (
    APPROVED_TOOLS,
    AgentTurnStep,
    execute_registered_tool,
)
from backend.app.database import db, init_db
from backend.app.mobile_pairing import PairedDevicePrincipal
from backend.app.security.auth import PermissionScope
from backend.app.services.agent_client import WindowsAgentBridgeManager
from backend.app.unified_assistant import (
    HTTPException,
    decide_companion_unified_action,
    get_mobile_companion_action_status,
    get_mobile_companion_conversation_messages,
    init_unified_assistant_schema,
    list_mobile_companion_conversations,
    run_mobile_companion_converse_sync,
    stream_mobile_companion_converse,
)


def _parse_sse(frames: list[str]) -> list[tuple[str, dict[str, Any]]]:
    parsed: list[tuple[str, dict[str, Any]]] = []
    for frame in frames:
        ev = ""
        data: dict[str, Any] = {}
        for line in frame.strip().splitlines():
            clean = line.strip()
            if clean.startswith("event:"):
                ev = clean[len("event:") :].strip()
            elif clean.startswith("data:"):
                data = json.loads(clean[len("data:") :].strip())
        if ev:
            parsed.append((ev, data))
    return parsed


class TestPhase2UnifiedJarvisBrain(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_phase2_jarvis.db"
        self.workspace_dir = Path(self.temp_dir.name) / "nexora_workspace"
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        (self.workspace_dir / "notes.md").write_text("Project Alpha launch checklist", encoding="utf-8")

        self._prev_ws = os.environ.get("NEXORA_AGENT_WORKSPACE_DIR")
        os.environ["NEXORA_AGENT_WORKSPACE_DIR"] = str(self.workspace_dir)

        init_db(self.db_path)
        init_unified_assistant_schema(self.db_path)

        self.agent_mgr = WindowsAgentBridgeManager(workspace_root=self.workspace_dir)
        self.companion_full = PairedDevicePrincipal(
            device_id="dev_and_1",
            device_name="Pixel 9",
            platform="android",
            scopes=frozenset({PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS}),
            credential_version=1,
            expires_at=9999999999.0,
        )
        self.companion_readonly = PairedDevicePrincipal(
            device_id="dev_ro_1",
            device_name="Read-Only Phone",
            platform="android",
            scopes=frozenset({PermissionScope.READ_ONLY}),
            credential_version=1,
            expires_at=9999999999.0,
        )
        self.companion_other = PairedDevicePrincipal(
            device_id="dev_and_2",
            device_name="Second Phone",
            platform="android",
            scopes=frozenset({PermissionScope.READ_ONLY, PermissionScope.APP_OPERATIONS}),
            credential_version=1,
            expires_at=9999999999.0,
        )

    def tearDown(self) -> None:
        if self._prev_ws is None:
            os.environ.pop("NEXORA_AGENT_WORKSPACE_DIR", None)
        else:
            os.environ["NEXORA_AGENT_WORKSPACE_DIR"] = self._prev_ws
        self.temp_dir.cleanup()

    def test_01_hinglish_multiturn_task_creation_and_completion(self) -> None:
        def create_and_complete_step(turn: dict[str, Any], history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            msg = str(turn.get("user_message") or "")
            if "banao" in msg.lower():
                if iteration == 1:
                    return AgentTurnStep(
                        function_calls=[
                            {
                                "id": "tc_1",
                                "name": "create_task",
                                "args": {"title": "Backup audit PDF check", "priority": "high"},
                            }
                        ]
                    )
                task_id = history[-1]["result"]["artifacts"]["task_id"]
                return AgentTurnStep(
                    text_chunks=[f"Maine high-priority task create kar diya hai (ID: {task_id})."]
                )
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[
                        {
                            "id": "tc_2",
                            "name": "complete_task",
                            "args": {"title_query": "Backup audit PDF check", "verification_note": "Verified done"},
                        }
                    ]
                )
            return AgentTurnStep(text_chunks=["Task complete mark aur verify kar diya gaya hai."])

        res1 = run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="Naya high priority task banao Backup audit PDF check",
            request_id="req_p2_t1",
            input_mode="voice",
            preferred_language="hinglish",
            model_step_fn=create_and_complete_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        conv_id = res1["conversation_id"]
        self.assertIn("create kar diya", res1["reply"])
        self.assertEqual(len(res1["tool_executions"]), 1)
        self.assertTrue(res1["tool_executions"][0]["ok"])
        self.assertTrue(res1["tool_executions"][0]["verified"])

        # Ordinary chat + task turn must NOT silently insert rows into memories table
        with db(self.db_path) as conn:
            mem_rows = conn.execute("SELECT COUNT(*) AS c FROM memories").fetchone()["c"]
        self.assertEqual(mem_rows, 0)

        res2 = run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="Is task ko complete karo aur result batao",
            conversation_id=conv_id,
            request_id="req_p2_t2",
            input_mode="voice",
            model_step_fn=create_and_complete_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertEqual(res2["conversation_id"], conv_id)
        self.assertTrue(res2["tool_executions"][0]["verified"])

        msgs_payload = get_mobile_companion_conversation_messages(
            principal=self.companion_full,
            conversation_id=conv_id,
            custom_db_path=self.db_path,
        )
        self.assertEqual(len(msgs_payload["messages"]), 4)
        conv_list = list_mobile_companion_conversations(
            principal=self.companion_full,
            custom_db_path=self.db_path,
        )
        self.assertTrue(any(c["id"] == conv_id for c in conv_list["conversations"]))

    def test_02_hinglish_reminder_and_clarification_when_time_missing(self) -> None:
        # Case A: missing time -> needs_clarification
        def missing_time_step(turn: dict[str, Any], history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[{"id": "tc_rem_miss", "name": "create_reminder", "args": {"title": "Doctor call"}}]
                )
            return AgentTurnStep(text_chunks=["Yeh reminder kis samay aur din ke liye set karna hai?"])

        res_clarify = run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="Doctor call ka reminder lagao",
            request_id="req_rem_clarify",
            input_mode="voice",
            model_step_fn=missing_time_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertTrue(res_clarify["needs_clarification"])
        self.assertTrue(len(res_clarify["clarification_questions"]) >= 1)

        # Case B: complete Hinglish reminder + list_reminders verification
        def valid_reminder_step(turn: dict[str, Any], history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[
                        {
                            "id": "tc_rem_ok",
                            "name": "create_reminder",
                            "args": {
                                "title": "Morning meeting",
                                "time_text": "tomorrow 9am",
                                "natural_text": "Kal subah 9 baje Morning meeting",
                                "timezone": "Asia/Kolkata",
                            },
                        }
                    ]
                )
            if iteration == 2:
                return AgentTurnStep(
                    function_calls=[{"id": "tc_rem_list", "name": "list_reminders", "args": {"limit": 5}}]
                )
            return AgentTurnStep(text_chunks=["Kal subah 9:00 AM ka reminder set ho gaya hai."])

        res_ok = run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="Kal subah 9 baje mujhe reminder dena Morning meeting ka",
            request_id="req_rem_ok",
            input_mode="text",
            timezone_name="Asia/Kolkata",
            model_step_fn=valid_reminder_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertFalse(res_ok["needs_clarification"])
        self.assertEqual(len(res_ok["tool_executions"]), 2)
        self.assertTrue(res_ok["tool_executions"][0]["verified"])
        self.assertTrue(res_ok["tool_executions"][1]["verified"])

    def test_03_chrome_launch_queues_pc_only_approval_and_blocks_mobile_self_approval(self) -> None:
        def launch_chrome_step(turn: dict[str, Any], history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[
                        {"id": "tc_apps", "name": "list_allowlisted_apps", "args": {}},
                        {"id": "tc_chrome", "name": "request_launch_app", "args": {"app_id": "google chrome"}},
                    ]
                )
            return AgentTurnStep(
                text_chunks=["Google Chrome launch karne ka request queue ho gaya hai. Apne Windows PC par Approve karein."]
            )

        frames = list(
            stream_mobile_companion_converse(
                principal=self.companion_full,
                message="Chrome kholo",
                request_id="req_chrome_1",
                input_mode="voice",
                model_step_fn=launch_chrome_step,
                agent_mgr=self.agent_mgr,
                custom_db_path=self.db_path,
            )
        )
        events = _parse_sse(frames)
        ev_names = [e[0] for e in events]
        self.assertIn("approval_required", ev_names)
        self.assertEqual(ev_names[-1], "done")

        done_data = events[-1][1]
        self.assertEqual(len(done_data["pending_approvals"]), 1)
        card = done_data["pending_approvals"][0]
        self.assertEqual(card["approval_type"], "desktop_action")
        self.assertFalse(card["can_companion_approve"])
        self.assertTrue(card["requires_primary_pc_approval"])
        action_id = card["action_id"]

        # Paired mobile device CAN inspect its own queued desktop action
        status_rec = get_mobile_companion_action_status(
            principal=self.companion_full,
            action_id=action_id,
            agent_mgr=self.agent_mgr,
        )
        self.assertEqual(status_rec["lifecycle_state"], "awaiting_approval")

        # Cross-device inspection is FORBIDDEN
        with self.assertRaises(HTTPException) as ctx_other:
            get_mobile_companion_action_status(
                principal=self.companion_other,
                action_id=action_id,
                agent_mgr=self.agent_mgr,
            )
        self.assertEqual(ctx_other.exception.status_code, 403)

        # Paired mobile device CANNOT approve its own desktop_action (requires Primary PC sensitive_device_ops)
        with self.assertRaises(HTTPException) as ctx_approve:
            decide_companion_unified_action(
                principal=self.companion_full,
                decision="approve",
                approval_type="desktop_action",
                target_id=action_id,
                expected_params_hash=card["params_hash"],
                agent_mgr=self.agent_mgr,
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_approve.exception.status_code, 403)

        # Paired mobile device CAN cancel its own queued desktop_action
        cancel_res = decide_companion_unified_action(
            principal=self.companion_full,
            decision="cancel",
            approval_type="desktop_action",
            target_id=action_id,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertEqual(cancel_res["status"], "cancelled")

    def test_04_automation_plan_tool_and_companion_approval_execution(self) -> None:
        def plan_step(turn: dict[str, Any], history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if iteration == 1:
                return AgentTurnStep(
                    function_calls=[
                        {
                            "id": "tc_plan",
                            "name": "plan_and_schedule_automation",
                            "args": {"goal": "Create a task to review weekly backup audit and run pending tasks check"},
                        }
                    ]
                )
            return AgentTurnStep(text_chunks=["Automation plan taiyaar hai. Approve & Run par tap karein."])

        res = run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="System status check aur pending tasks list karne ka automation plan banao",
            request_id="req_plan_1",
            model_step_fn=plan_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertEqual(len(res["pending_approvals"]), 1)
        card = res["pending_approvals"][0]
        self.assertEqual(card["approval_type"], "automation_plan")
        self.assertTrue(card["can_companion_approve"])

        decision_out = decide_companion_unified_action(
            principal=self.companion_full,
            decision="approve",
            approval_type="automation_plan",
            target_id=card["target_id"],
            expected_params_hash=card["params_hash"],
            execute_plan=True,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        self.assertEqual(decision_out["status"], "approved")
        self.assertIsNotNone(decision_out["execution"])

    def test_05_workspace_read_rbac_replay_emergency_stop_and_readonly_retry(self) -> None:
        # 1. Confined workspace read succeeds cleanly
        list_res = execute_registered_tool(
            "list_workspace_files",
            {},
            context={
                "actor_scopes": {PermissionScope.READ_ONLY},
                "windows_agent_manager": self.agent_mgr,
            },
        )
        self.assertTrue(list_res["ok"])
        self.assertTrue(list_res["verified"])
        self.assertTrue(any(f["name"] == "notes.md" for f in list_res["files"]))

        read_res = execute_registered_tool(
            "read_workspace_file",
            {"relative_path": "notes.md"},
            context={
                "actor_scopes": {PermissionScope.READ_ONLY},
                "windows_agent_manager": self.agent_mgr,
            },
        )
        self.assertTrue(read_res["ok"])
        self.assertIn("Project Alpha", read_res["content"])

        # 2. Read-only paired device is denied app_operations tool
        denied_res = execute_registered_tool(
            "create_task",
            {"title": "Unauthorized task"},
            context={
                "actor_scopes": set(self.companion_readonly.scopes),
                "custom_db_path": self.db_path,
            },
        )
        self.assertFalse(denied_res["ok"])
        self.assertEqual(denied_res["error_code"], "insufficient_scope")

        # 3. 1x bounded retry ONLY for is_read_only=True transient ConnectionError
        attempts = {"ro": 0, "mut": 0}

        def flaky_ro(_args: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
            attempts["ro"] += 1
            if attempts["ro"] == 1:
                raise ConnectionError("transient glitch")
            return {"status": "ok", "message": "Recovered on retry"}

        def flaky_mut(_args: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
            attempts["mut"] += 1
            raise ConnectionError("do not retry mutating")

        retry_ok = execute_registered_tool(
            "get_datetime",
            {},
            context={"tool_handlers": {"get_datetime": flaky_ro}},
        )
        self.assertTrue(retry_ok["ok"])
        self.assertEqual(attempts["ro"], 2)

        with self.assertRaises(RuntimeError):
            execute_registered_tool(
                "create_task",
                {"title": "No duplicate retry"},
                context={"tool_handlers": {"create_task": flaky_mut}},
            )
        self.assertEqual(attempts["mut"], 1)

        # 4. Replay protection (409) & cross-device rejection (403)
        def ok_step(_turn: dict[str, Any], _hist: list[dict[str, Any]], _it: int) -> AgentTurnStep:
            return AgentTurnStep(text_chunks=["Namaste!"])

        run_mobile_companion_converse_sync(
            principal=self.companion_full,
            message="Hello",
            request_id="req_dup_check",
            model_step_fn=ok_step,
            agent_mgr=self.agent_mgr,
            custom_db_path=self.db_path,
        )
        with self.assertRaises(HTTPException) as ctx_dup:
            run_mobile_companion_converse_sync(
                principal=self.companion_full,
                message="Hello again",
                request_id="req_dup_check",
                model_step_fn=ok_step,
                agent_mgr=self.agent_mgr,
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_dup.exception.status_code, 409)

        with self.assertRaises(HTTPException) as ctx_cross:
            run_mobile_companion_converse_sync(
                principal=self.companion_full,
                message="Spoof",
                target_device_id="dev_and_2",
                model_step_fn=ok_step,
                agent_mgr=self.agent_mgr,
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_cross.exception.status_code, 403)

        # 5. Emergency Stop (423) blocks converse & approvals
        self.agent_mgr.emergency_stop(reason="Security lock test")
        with self.assertRaises(HTTPException) as ctx_es:
            run_mobile_companion_converse_sync(
                principal=self.companion_full,
                message="Status check",
                request_id="req_after_stop",
                model_step_fn=ok_step,
                agent_mgr=self.agent_mgr,
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_es.exception.status_code, 423)


if __name__ == "__main__":
    unittest.main()
