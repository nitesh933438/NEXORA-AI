"""Phase 4.2 Automated Test Suite: Secure Windows Local Agent Bridge.

Verifies:
1. Loopback-only binding (127.0.0.1 allowed; 0.0.0.0 / LAN IPs rejected).
2. High-entropy token requirement (>= 16 chars) and constant-time validation.
3. Missing & invalid authentication tokens rejected with HTTP 401.
4. Replay protection (duplicate X-Nexora-Nonce and expired X-Nexora-Timestamp rejected).
5. Invalid JSON / unknown action / oversized payload (> 8192 bytes -> 413) rejection.
6. Host header & Origin / Sec-Fetch-Site cross-origin browser rejection (HTTP 403).
7. Rate limiting enforcement (HTTP 429).
8. Request timeout handling when bridge action stalls.
9. Heartbeat endpoint, live connection detection, and last_heartbeat_utc tracking.
10. Immediate disconnect control (revokes approvals, sets offline, blocks local tools).
11. Agent offline behavior (honest unavailable status, live_agent_queried=False).
12. Read-only Windows tools (get_windows_system_info, list_running_processes,
    list_installed_applications, get_agent_status) functioning end-to-end.
13. Sensitive output redaction (user directories, API keys, cmdline/environ omitted).
14. Process listing output limit enforcement and malicious name_filter blocking.
15. Human approval required/denied vs. granted gating (no self-approval / privilege escalation).
16. Arbitrary command execution & filesystem mutation rejected at both layers.
17. End-to-end Gemini SSE agent orchestration loop emitting approval_required and completed events.
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from backend.app.agent_tools import (
    AgentTurnStep,
    ToolValidationError,
    execute_registered_tool,
    run_agent_orchestration_sync,
    validate_tool_call,
)
from backend.app.database import init_db
from backend.app.services.agent_client import (
    WindowsAgentBridgeManager,
    token_is_valid,
    validate_bridge_url,
)

# Dynamically load desktop-agent/agent.py
_AGENT_PATH = Path(__file__).resolve().parents[1] / "desktop-agent" / "agent.py"
_SPEC = importlib.util.spec_from_file_location("nexora_desktop_agent_p42", _AGENT_PATH)
assert _SPEC and _SPEC.loader
desktop_agent = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(desktop_agent)


def _raw_http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 3.0,
) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url=url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as err:
        try:
            raw = err.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"error": f"HTTP Error {err.code}"}
        return err.code, parsed
    except Exception as exc:
        return 500, {"error": str(exc)}


def _parse_sse_frames(frames: list[str]) -> list[tuple[str, dict[str, Any]]]:
    parsed: list[tuple[str, dict[str, Any]]] = []
    for frame in frames:
        lines = [line.strip() for line in frame.strip().splitlines() if line.strip()]
        event_name = ""
        data_obj: dict[str, Any] = {}
        for line in lines:
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_obj = json.loads(line[len("data:") :].strip())
        parsed.append((event_name, data_obj))
    return parsed


class TestPhase42WindowsAgentBridgeSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self.token = secrets.token_urlsafe(32)
        self.bridge = desktop_agent.DesktopAgentBridgeServer(
            auth_token=self.token,
            host="127.0.0.1",
            port=0,
            max_requests_per_window=40,
            rate_window_seconds=60.0,
        )
        self.bridge.start(background=True)
        self.bridge_url = f"http://127.0.0.1:{self.bridge.server_port}"
        self.manager = WindowsAgentBridgeManager(
            bridge_url=self.bridge_url,
            auth_token=self.token,
            timeout_seconds=3.0,
        )
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_nexora_p42.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self.bridge.stop()
        self.temp_dir.cleanup()

    def _auth_headers(self, token: str | None = None) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token if token is not None else self.token}",
            "Content-Type": "application/json",
            "X-Nexora-Nonce": secrets.token_urlsafe(16),
            "X-Nexora-Timestamp": f"{time.time():.3f}",
        }

    # 1. Loopback-only binding enforcement
    def test_01_bridge_enforces_loopback_only_binding(self) -> None:
        self.assertEqual(desktop_agent.validate_loopback_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(desktop_agent.validate_loopback_host("localhost"), "127.0.0.1")

        for unsafe_host in ["0.0.0.0", "192.168.1.25", "10.0.0.5", "example.com", "", "*"]:
            with self.assertRaises(ValueError, msg=f"Unsafe host '{unsafe_host}' was not rejected"):
                desktop_agent.validate_loopback_host(unsafe_host)
            with self.assertRaises(ValueError):
                desktop_agent.DesktopAgentBridgeServer(auth_token=self.token, host=unsafe_host, port=0)

        # Client-side URL validation must also reject non-loopback or non-http URLs
        self.assertEqual(validate_bridge_url("http://127.0.0.1:8765"), "http://127.0.0.1:8765")
        for unsafe_url in [
            "http://0.0.0.0:8765",
            "http://192.168.1.50:8765",
            "https://evil.example.com:8765",
            "file:///etc/passwd",
        ]:
            with self.assertRaises(ValueError, msg=f"Unsafe URL '{unsafe_url}' was not rejected"):
                validate_bridge_url(unsafe_url)

    # 2. High-entropy token requirement
    def test_02_weak_or_short_token_rejected(self) -> None:
        for weak in ["", "short", "123456789012345", "   too-short   "]:
            with self.assertRaises(ValueError):
                desktop_agent.DesktopAgentBridgeServer(auth_token=weak, host="127.0.0.1", port=0)
            self.assertFalse(token_is_valid(weak, expected=weak))
        self.assertTrue(token_is_valid(self.token, expected=self.token))
        self.assertFalse(token_is_valid("wrong-token-" + "x" * 20, expected=self.token))

    # 3 & 4. Missing and invalid token rejected with 401
    def test_03_missing_and_invalid_token_rejected(self) -> None:
        status_missing, body_missing = _raw_http_request(f"{self.bridge_url}/heartbeat")
        self.assertEqual(status_missing, 401)
        self.assertIn("Missing", body_missing.get("error", ""))

        status_invalid, body_invalid = _raw_http_request(
            f"{self.bridge_url}/heartbeat",
            headers=self._auth_headers(token="invalid_token_value_1234567890"),
        )
        self.assertEqual(status_invalid, 401)
        self.assertIn("Invalid", body_invalid.get("error", ""))

    # 5. Replay protection (duplicate nonce & expired timestamp)
    def test_04_replay_protection_rejects_reused_nonce_and_stale_timestamp(self) -> None:
        headers = self._auth_headers()
        status_1, _ = _raw_http_request(f"{self.bridge_url}/heartbeat", headers=headers)
        self.assertEqual(status_1, 200)

        # Exact replay of same nonce must be rejected
        status_replay, body_replay = _raw_http_request(f"{self.bridge_url}/heartbeat", headers=headers)
        self.assertEqual(status_replay, 401)
        self.assertIn("replay", body_replay.get("error", "").lower())

        # Expired timestamp (> 60s old) must be rejected
        stale_headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Nexora-Nonce": secrets.token_urlsafe(16),
            "X-Nexora-Timestamp": f"{time.time() - 300:.3f}",
        }
        status_stale, body_stale = _raw_http_request(f"{self.bridge_url}/heartbeat", headers=stale_headers)
        self.assertEqual(status_stale, 401)
        self.assertIn("replay window", body_stale.get("error", "").lower())

    # 6. Invalid request & oversized payload rejection
    def test_05_invalid_json_unknown_action_and_oversized_payload_rejected(self) -> None:
        # Malformed JSON -> 400
        status_bad_json, _ = _raw_http_request(
            f"{self.bridge_url}/execute",
            method="POST",
            headers=self._auth_headers(),
            body=b"{not-valid-json",
        )
        self.assertEqual(status_bad_json, 400)

        # Unknown / dangerous action -> 400
        status_bad_action, body_bad_action = _raw_http_request(
            f"{self.bridge_url}/execute",
            method="POST",
            headers=self._auth_headers(),
            body=json.dumps({"action": "run_shell", "params": {"cmd": "whoami"}}).encode("utf-8"),
        )
        self.assertEqual(status_bad_action, 400)
        self.assertIn("allowlist", body_bad_action.get("error", "").lower())

        # Oversized payload (> 8192 bytes) -> 413
        oversized_payload = json.dumps(
            {"action": "system_info", "params": {"pad": "A" * (desktop_agent.MAX_BRIDGE_REQUEST_BYTES + 500)}}
        ).encode("utf-8")
        status_large, body_large = _raw_http_request(
            f"{self.bridge_url}/execute",
            method="POST",
            headers=self._auth_headers(),
            body=oversized_payload,
        )
        self.assertEqual(status_large, 413)
        err_msg_lower = str(body_large.get("error", "")).lower()
        self.assertTrue("exceeds" in err_msg_lower or "413" in err_msg_lower or "limit" in err_msg_lower)

    # 7. Origin, Sec-Fetch-Site, and Host header validation
    def test_06_origin_and_host_validation_rejects_browser_and_dns_rebinding(self) -> None:
        # Direct browser Origin header -> 403
        origin_headers = self._auth_headers()
        origin_headers["Origin"] = "https://evil.example.com"
        status_origin, body_origin = _raw_http_request(
            f"{self.bridge_url}/heartbeat", headers=origin_headers
        )
        self.assertEqual(status_origin, 403)
        self.assertIn("cross-origin", body_origin.get("error", "").lower())

        # Cross-site Sec-Fetch-Site -> 403
        sfs_headers = self._auth_headers()
        sfs_headers["Sec-Fetch-Site"] = "cross-site"
        status_sfs, _ = _raw_http_request(f"{self.bridge_url}/heartbeat", headers=sfs_headers)
        self.assertEqual(status_sfs, 403)

        # Non-loopback Host header (DNS rebinding attempt) -> 403
        host_headers = self._auth_headers()
        host_headers["Host"] = "rebind.attacker.example:8765"
        status_host, body_host = _raw_http_request(f"{self.bridge_url}/heartbeat", headers=host_headers)
        self.assertEqual(status_host, 403)
        self.assertIn("host", body_host.get("error", "").lower())

    # 8. Rate limiting enforcement
    def test_07_rate_limiting_returns_429_when_exceeded(self) -> None:
        rl_bridge = desktop_agent.DesktopAgentBridgeServer(
            auth_token=self.token,
            host="127.0.0.1",
            port=0,
            max_requests_per_window=3,
            rate_window_seconds=30.0,
        )
        rl_bridge.start(background=True)
        try:
            url = f"http://127.0.0.1:{rl_bridge.server_port}/heartbeat"
            for _ in range(3):
                status, _ = _raw_http_request(url, headers=self._auth_headers())
                self.assertEqual(status, 200)
            status_4th, body_4th = _raw_http_request(url, headers=self._auth_headers())
            self.assertEqual(status_4th, 429)
            self.assertIn("rate limit", body_4th.get("error", "").lower())
        finally:
            rl_bridge.stop()

    # 9. Timeout enforcement
    def test_08_timeout_enforcement_when_bridge_stalls(self) -> None:
        slow_bridge = desktop_agent.DesktopAgentBridgeServer(
            auth_token=self.token,
            host="127.0.0.1",
            port=0,
            action_delay_seconds=1.2,
        )
        slow_bridge.start(background=True)
        try:
            fast_timeout_mgr = WindowsAgentBridgeManager(
                bridge_url=f"http://127.0.0.1:{slow_bridge.server_port}",
                auth_token=self.token,
                timeout_seconds=0.2,
            )
            fast_timeout_mgr.grant_human_approval(["get_windows_system_info"])
            res = fast_timeout_mgr.execute_windows_tool("get_windows_system_info", {})
            self.assertEqual(res["status"], "unavailable")
            self.assertFalse(res["live_agent_queried"])
            self.assertEqual(res["agent_state"], "error")
        finally:
            slow_bridge.stop()

    # 10. Heartbeat and live connection status
    def test_09_heartbeat_and_status_snapshot_report_live_connection(self) -> None:
        snap = self.manager.get_ui_status_snapshot(probe=True)
        self.assertEqual(snap["state"], "connected")
        self.assertEqual(snap["ui_label"], "Agent Connected")
        self.assertTrue(snap["connected"])
        self.assertIsNotNone(snap["last_heartbeat_utc"])
        self.assertEqual(snap["bind_host"], "127.0.0.1")
        self.assertIsNotNone(snap["runtime_summary"])
        self.assertTrue(snap["runtime_summary"]["read_only_mode"])

    # 11. Immediate disconnect behavior revokes approvals and blocks tools
    def test_10_disconnect_revokes_approvals_and_blocks_all_local_tools(self) -> None:
        self.manager.grant_human_approval()
        self.assertTrue(self.manager.is_tool_approved("get_windows_system_info"))

        disc_snap = self.manager.disconnect_agent()
        self.assertEqual(disc_snap["state"], "offline")
        self.assertEqual(disc_snap["ui_label"], "Agent Offline")
        self.assertTrue(disc_snap["manually_disconnected"])
        self.assertEqual(disc_snap["approval"]["approved_tools"], [])

        # Tool call must be blocked immediately while disconnected
        res = self.manager.execute_windows_tool("get_windows_system_info", {})
        self.assertEqual(res["status"], "unavailable")
        self.assertEqual(res["agent_state"], "disconnected")
        self.assertFalse(res["live_agent_queried"])

        # Reconnecting restores connectivity, while approvals remain revoked until human re-approves
        conn_snap = self.manager.connect_agent()
        self.assertEqual(conn_snap["state"], "connected")
        self.assertFalse(self.manager.is_tool_approved("get_windows_system_info"))

    # 12. Agent offline behavior
    def test_11_agent_offline_returns_honest_unavailable_without_fabrication(self) -> None:
        self.bridge.stop()
        self.manager.grant_human_approval()

        snap = self.manager.get_ui_status_snapshot(probe=True)
        self.assertEqual(snap["state"], "offline")
        self.assertEqual(snap["ui_label"], "Agent Offline")
        self.assertFalse(snap["connected"])

        res = self.manager.execute_windows_tool("get_windows_system_info", {})
        self.assertEqual(res["status"], "unavailable")
        self.assertEqual(res["agent_state"], "offline")
        self.assertFalse(res["live_agent_queried"])
        self.assertIn("offline", res["message"].lower())

        status_res = self.manager.execute_windows_tool("get_agent_status", {})
        self.assertEqual(status_res["status"], "unavailable")
        self.assertFalse(status_res["connected"])

    # 13 & 14. Read-only tools functioning + process limit + sensitive output filtering
    def test_12_read_only_tools_work_when_approved_and_enforce_limits_and_redaction(self) -> None:
        self.manager.grant_human_approval()

        # get_agent_status
        st = execute_registered_tool(
            "get_agent_status", {}, context={"windows_agent_manager": self.manager}
        )
        self.assertEqual(st["status"], "ok")
        self.assertTrue(st["connected"])

        # get_windows_system_info
        sys_res = execute_registered_tool(
            "get_windows_system_info", {}, context={"windows_agent_manager": self.manager}
        )
        self.assertEqual(sys_res["status"], "ok")
        self.assertTrue(sys_res["live_agent_queried"])
        self.assertIn("os_family", sys_res["data"])
        self.assertIn("cpu_cores", sys_res["data"])
        self.assertTrue(sys_res["data"]["read_only_mode"])
        serialized_sys = json.dumps(sys_res)
        self.assertNotIn(self.token, serialized_sys)
        self.assertNotIn(str(Path.home()), serialized_sys)

        # list_running_processes with limit
        proc_res = execute_registered_tool(
            "list_running_processes",
            {"limit": 5},
            context={"windows_agent_manager": self.manager},
        )
        self.assertEqual(proc_res["status"], "ok")
        self.assertTrue(proc_res["live_agent_queried"])
        procs = proc_res["data"]["processes"]
        self.assertLessEqual(len(procs), 5)
        for p in procs:
            self.assertNotIn("cmdline", p)
            self.assertNotIn("environ", p)
            self.assertNotIn("username", p)
            self.assertNotIn("cwd", p)
            self.assertNotIn("exe_path", p)

        # list_installed_applications
        apps_res = execute_registered_tool(
            "list_installed_applications",
            {"limit": 10},
            context={"windows_agent_manager": self.manager},
        )
        self.assertEqual(apps_res["status"], "ok")
        self.assertTrue(apps_res["live_agent_queried"])
        self.assertIn("applications", apps_res["data"])
        self.assertLessEqual(len(apps_res["data"]["applications"]), 10)

    def test_13_sensitive_output_filtering_and_process_limit_validation(self) -> None:
        raw_leaky = (
            r"Path C:\Users\NiteshSecret\Documents and /home/alice/secrets "
            r"API_KEY=AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz1234567 password=hunter2 "
            r"Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"
        )
        redacted = desktop_agent.redact_sensitive_text(raw_leaky)
        self.assertNotIn("NiteshSecret", redacted)
        self.assertNotIn("/home/alice", redacted)
        self.assertNotIn("AIzaSy", redacted)
        self.assertNotIn("hunter2", redacted)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", redacted)

        # Out-of-bounds process limit (> 50) rejected at backend schema validator
        with self.assertRaises(ToolValidationError):
            validate_tool_call("list_running_processes", {"limit": 500})

        # Malicious name_filter characters rejected
        with self.assertRaises(ToolValidationError):
            validate_tool_call("list_running_processes", {"name_filter": "chrome $(whoami)"})
        with self.assertRaises(ValueError):
            desktop_agent.list_processes(name_filter="$(whoami)")

    # 15. Human approval required, denied, and granted; no self-approval
    def test_14_human_approval_gate_blocks_until_explicitly_granted(self) -> None:
        # Before human approval -> approval_required
        for tool in [
            "get_windows_system_info",
            "list_running_processes",
            "list_installed_applications",
        ]:
            res = execute_registered_tool(
                tool, {}, context={"windows_agent_manager": self.manager}
            )
            self.assertEqual(res["status"], "approval_required")
            self.assertTrue(res["approval_required"])
            self.assertFalse(res["live_agent_queried"])

        # Pending requests recorded for human visibility
        approval_state = self.manager.get_approval_status()
        self.assertEqual(len(approval_state["pending_requests"]), 3)

        # Grant approval for one tool only -> others remain blocked
        self.manager.grant_human_approval(["get_windows_system_info"])
        res_sys = execute_registered_tool(
            "get_windows_system_info", {}, context={"windows_agent_manager": self.manager}
        )
        self.assertEqual(res_sys["status"], "ok")

        res_proc = execute_registered_tool(
            "list_running_processes", {}, context={"windows_agent_manager": self.manager}
        )
        self.assertEqual(res_proc["status"], "approval_required")

        # Deny / revoke approval -> blocked again
        self.manager.deny_or_revoke_human_approval(["get_windows_system_info"])
        res_sys_after_deny = execute_registered_tool(
            "get_windows_system_info", {}, context={"windows_agent_manager": self.manager}
        )
        self.assertEqual(res_sys_after_deny["status"], "approval_required")

    # 16. No privilege escalation, arbitrary command execution, or filesystem mutation
    def test_15_no_privilege_escalation_command_execution_or_filesystem_mutation(self) -> None:
        forbidden_tools = [
            "grant_human_approval",
            "approve_windows_tools",
            "run_shell",
            "execute_powershell",
            "run_cmd",
            "kill_process",
            "delete_file",
            "write_file",
            "modify_registry",
        ]
        for tool_name in forbidden_tools:
            with self.assertRaises(ToolValidationError):
                validate_tool_call(tool_name, {})
            with self.assertRaises(ValueError):
                desktop_agent.run_action(tool_name, execute=True)

    # 17. End-to-end SSE Gemini agent orchestration loop with Windows read-only tools
    def test_16_sse_orchestration_emits_approval_required_then_succeeds_after_approval(self) -> None:
        # Turn 1: Unapproved -> model requests get_windows_system_info -> receives approval_required -> explains to user
        def model_step_unapproved(_turn: dict[str, Any], tool_history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if not tool_history:
                return AgentTurnStep(
                    function_calls=[{"name": "get_windows_system_info", "args": {}}],
                )
            # Verify tool output returned to Gemini indicates approval_required
            last_entry = tool_history[-1]
            self.assertEqual(last_entry["name"], "get_windows_system_info")
            tool_resp = last_entry["result"]
            self.assertEqual(tool_resp["status"], "approval_required")
            return AgentTurnStep(
                text_chunks=["Please approve Windows read-only access in NEXORA before I inspect your PC."]
            )

        frames_unapproved = list(
            run_agent_orchestration_sync(
                user_message="Check my Windows PC specs",
                model_step_fn=model_step_unapproved,
                conversation_id="conv-p42-unapproved",
                tool_context={
                    "custom_db_path": self.db_path,
                    "windows_agent_manager": self.manager,
                },
                custom_db_path=self.db_path,
            )
        )
        events_u = _parse_sse_frames(frames_unapproved)
        completed_u = [data for name, data in events_u if name == "tool_completed"]
        self.assertEqual(len(completed_u), 1)
        self.assertEqual(completed_u[0]["tool"], "get_windows_system_info")
        self.assertEqual(completed_u[0]["status"], "approval_required")
        self.assertTrue(completed_u[0]["approval_required"])

        # Turn 2: Human grants approval -> model requests get_windows_system_info -> live bridge queried -> final answer
        self.manager.grant_human_approval(["get_windows_system_info"])

        def model_step_approved(_turn: dict[str, Any], tool_history: list[dict[str, Any]], iteration: int) -> AgentTurnStep:
            if not tool_history:
                return AgentTurnStep(
                    function_calls=[{"name": "get_windows_system_info", "args": {}}],
                )
            last_entry = tool_history[-1]
            tool_resp = last_entry["result"]
            self.assertEqual(tool_resp["status"], "ok")
            self.assertTrue(tool_resp["live_agent_queried"])
            cores = tool_resp["data"]["cpu_cores"]
            return AgentTurnStep(text_chunks=[f"Your local machine has {cores} CPU cores."])

        frames_approved = list(
            run_agent_orchestration_sync(
                user_message="Check my Windows PC specs now",
                model_step_fn=model_step_approved,
                conversation_id="conv-p42-approved",
                tool_context={
                    "custom_db_path": self.db_path,
                    "windows_agent_manager": self.manager,
                },
                custom_db_path=self.db_path,
            )
        )
        events_a = _parse_sse_frames(frames_approved)
        completed_a = [data for name, data in events_a if name == "tool_completed"]
        self.assertEqual(len(completed_a), 1)
        self.assertEqual(completed_a[0]["status"], "completed")
        done_a = [data for name, data in events_a if name == "done"]
        self.assertEqual(len(done_a), 1)
        self.assertIn("CPU cores", done_a[0]["reply"])


if __name__ == "__main__":
    unittest.main()
