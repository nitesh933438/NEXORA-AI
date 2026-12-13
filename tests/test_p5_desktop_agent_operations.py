"""Phase 5 Security & Integration Tests: Secure Desktop Agent & Approved PC Operations.

Covers all 16 mandatory security scenarios using isolated temporary directories and SQLite databases:
1. HMAC authentication & replay protection on loopback bridge
2. Loopback-only binding (127.0.0.1 only; rejects 0.0.0.0 / LAN IPs)
3. Invalid application IDs rejected
4. Arbitrary executable path, PowerShell, cmd.exe, and shell chaining rejection + truthful PID verification
5. Path traversal rejection (raw, encoded, double-encoded, absolute, drive prefix) on backend and agent
6. Symlink escape rejection outside NEXORA_WORKSPACE_ROOT
7. Unauthorized file extensions, reserved OS device names (CON, NUL, COM1, /dev/null), and file deletion rejection
8. File size limit enforcement on read, create, and write
9. Approval expiry enforcement (TTL expiration)
10. Approval replay and parameter tampering rejection
11. Duplicate submission & concurrent execution locking
12. FastAPI endpoint permission denial (read_only -> 403 vs sensitive_device_ops -> 200) & SQLite audit logging
13. Emergency Stop cancels pending actions and locks execution (HTTP 423)
14. Agent disconnection revokes approvals, cancels pending actions, and blocks execution
15. Browser URL allowlisting (HTTPS only, host allowlist, no IPs/credentials/ports, redirect re-validation)
16. Browser action cancellation
"""

from __future__ import annotations

import concurrent.futures
import importlib.util
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Isolated test DB before importing app.main
_TEST_TMP_DIR = tempfile.mkdtemp(prefix="nexora_p5_test_")
os.environ.setdefault("NEXORA_DB_PATH", str(Path(_TEST_TMP_DIR) / "p5_test_nexora.db"))
os.environ.setdefault("NEXORA_LOG_DIR", str(Path(_TEST_TMP_DIR) / "logs"))
os.environ.setdefault("NEXORA_BACKUP_DIR", str(Path(_TEST_TMP_DIR) / "backups"))
os.environ.setdefault("NEXORA_WORKSPACE_ROOT", str(Path(_TEST_TMP_DIR) / "workspace"))

from app.database import init_db  # noqa: E402
try:
    from fastapi.testclient import TestClient  # noqa: E402
    from app.main import app  # noqa: E402
    HAS_FASTAPI = True
except (ImportError, NameError):
    TestClient = None
    app = None
    HAS_FASTAPI = False

from app.security.auth import (  # noqa: E402
    PermissionScope,
    issue_session_token,
    list_security_audit_events,
)
from app.security.path_guard import PathSecurityError, resolve_confined_path  # noqa: E402
from app.services.agent_client import (  # noqa: E402
    WindowsAgentBridgeManager,
    compute_action_params_hash,
    token_is_valid,
    validate_bridge_url,
    windows_agent_manager,
)


def _load_module(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, file_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {file_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


desktop_agent = _load_module("nexora_desktop_agent_p5", REPO_ROOT / "desktop-agent" / "agent.py")
browser_agent = _load_module("nexora_browser_agent_p5", REPO_ROOT / "browser-agent" / "browser_agent.py")


class _DummyPopenProcess:
    def __init__(self, pid: Optional[int] = 42424) -> None:
        self.pid = pid


@unittest.skipIf(not HAS_FASTAPI, "FastAPI / TestClient not installed in local environment")
class TestPhase5DesktopAgentOperations(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="nexora_p5_case_")
        self.workspace_root = Path(self.tmp_dir.name) / "workspace"
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.outside_dir = Path(self.tmp_dir.name) / "outside_secrets"
        self.outside_dir.mkdir(parents=True, exist_ok=True)
        (self.outside_dir / "secret.txt").write_text("TOP_SECRET_OUTSIDE_DATA", encoding="utf-8")

        self.token = f"nexora_p5_token_{secrets.token_urlsafe(24)}"
        self.bridge = desktop_agent.DesktopAgentBridgeServer(
            auth_token=self.token,
            host="127.0.0.1",
            port=0,
            max_requests_per_window=100,
            workspace_root=self.workspace_root,
        )
        self.bridge.start(background=True)
        self.bridge_url = f"http://127.0.0.1:{self.bridge.server_port}"

        self.manager = WindowsAgentBridgeManager(
            bridge_url=self.bridge_url,
            auth_token=self.token,
            timeout_seconds=3.0,
            workspace_root=self.workspace_root,
        )
        self.manager.connect_agent()

    def tearDown(self) -> None:
        self.bridge.stop()
        self.tmp_dir.cleanup()

    # -----------------------------------------------------------------
    # 1. HMAC authentication & replay protection
    # -----------------------------------------------------------------
    def test_01_hmac_authentication_and_nonce_replay_protection(self) -> None:
        self.assertTrue(token_is_valid(self.token, expected=self.token))
        self.assertFalse(token_is_valid("wrong_token_1234567890", expected=self.token))
        self.assertFalse(token_is_valid("short", expected="short"))

        # Missing token -> HTTP 401
        req_no_auth = urllib.request.Request(f"{self.bridge_url}/heartbeat", method="GET")
        with self.assertRaises(urllib.error.HTTPError) as ctx1:
            urllib.request.urlopen(req_no_auth, timeout=2.0)
        self.assertEqual(ctx1.exception.code, 401)

        # Invalid token -> HTTP 401
        req_bad_auth = urllib.request.Request(
            f"{self.bridge_url}/heartbeat",
            headers={"Authorization": "Bearer invalid_token_value_1234567890"},
            method="GET",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req_bad_auth, timeout=2.0)
        self.assertEqual(ctx2.exception.code, 401)

        # Valid token + nonce succeeds once, replaying same nonce fails with HTTP 401
        nonce = secrets.token_urlsafe(16)
        ts = f"{time.time():.3f}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Nexora-Nonce": nonce,
            "X-Nexora-Timestamp": ts,
        }
        req_ok = urllib.request.Request(f"{self.bridge_url}/heartbeat", headers=headers, method="GET")
        with urllib.request.urlopen(req_ok, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        req_replay = urllib.request.Request(f"{self.bridge_url}/heartbeat", headers=headers, method="GET")
        with self.assertRaises(urllib.error.HTTPError) as ctx3:
            urllib.request.urlopen(req_replay, timeout=2.0)
        self.assertEqual(ctx3.exception.code, 401)

    # -----------------------------------------------------------------
    # 2. Loopback-only binding
    # -----------------------------------------------------------------
    def test_02_loopback_only_binding_enforced(self) -> None:
        self.assertEqual(desktop_agent.validate_loopback_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(desktop_agent.validate_loopback_host("localhost"), "127.0.0.1")

        for non_loopback in ["0.0.0.0", "192.168.1.10", "10.0.0.5", "172.16.0.1", "example.com", "*"]:
            with self.assertRaises(ValueError):
                desktop_agent.validate_loopback_host(non_loopback)
            with self.assertRaises(ValueError):
                desktop_agent.DesktopAgentBridgeServer(auth_token=self.token, host=non_loopback, port=0)
            with self.assertRaises(ValueError):
                validate_bridge_url(f"http://{non_loopback}:8765")

    # -----------------------------------------------------------------
    # 3. Invalid application IDs rejected
    # -----------------------------------------------------------------
    def test_03_invalid_application_ids_rejected(self) -> None:
        invalid_app_ids = [
            "",
            "   ",
            "unknown_app",
            "steam",
            "discord",
            "regedit",
            "notepad.exe",
            "calc.exe",
            "../notepad",
            "C:\\Windows\\System32\\notepad.exe",
            "/usr/bin/python3",
        ]
        for bad_id in invalid_app_ids:
            with self.assertRaises(ValueError):
                desktop_agent.validate_app_launch_request(bad_id)
            with self.assertRaises(ValueError):
                self.manager.request_desktop_action("launch_allowlisted_app", {"app_id": bad_id})

    # -----------------------------------------------------------------
    # 4. Arbitrary executable path, PowerShell, cmd.exe & shell chaining rejection
    # -----------------------------------------------------------------
    def test_04_arbitrary_path_powershell_cmd_and_shell_chaining_rejected(self) -> None:
        shell_attempts = [
            "powershell",
            "powershell.exe",
            "pwsh",
            "cmd",
            "cmd.exe",
            "bash",
            "sh",
            "wscript",
            "cscript",
            "mshta",
            "rundll32",
            "notepad && calc",
            "notepad; calc",
            "notepad | whoami",
            "notepad $(whoami)",
            "notepad `id`",
        ]
        for attempt in shell_attempts:
            with self.assertRaises(ValueError):
                desktop_agent.validate_app_launch_request(attempt)
            with self.assertRaises(ValueError):
                self.manager.request_desktop_action("launch_allowlisted_app", {"app_id": attempt})

        # Passing raw_command or extra_args alongside a valid app_id must also be rejected
        with self.assertRaises(ValueError):
            desktop_agent.validate_app_launch_request("notepad", raw_command="cmd.exe /c calc")
        with self.assertRaises(ValueError):
            desktop_agent.validate_app_launch_request("notepad", extra_args=["C:\\Windows\\win.ini"])
        with self.assertRaises(ValueError):
            self.manager.request_desktop_action(
                "launch_allowlisted_app",
                {"app_id": "notepad", "raw_command": "powershell -enc AAA"},
            )

        # Verify OS process creation check: only marks succeeded when pid > 0 is confirmed
        captured_calls: list[tuple[list[str], dict[str, Any]]] = []

        def fake_popen_ok(cmd_vec, **kwargs):
            captured_calls.append((list(cmd_vec), dict(kwargs)))
            return _DummyPopenProcess(pid=31337)

        self.manager.custom_popen_fn = fake_popen_ok
        req = self.manager.request_desktop_action(
            "launch_allowlisted_app", {"app_id": "python_version_check"}
        )
        self.assertEqual(req["lifecycle_state"], "awaiting_approval")
        appr = self.manager.approve_desktop_action(req["action_id"])
        self.assertEqual(appr["lifecycle_state"], "approved")
        res = self.manager.execute_approved_action(
            req["action_id"], approval_token=appr["approval_token"]
        )
        self.assertEqual(res["lifecycle_state"], "succeeded")
        self.assertTrue(res["result"]["launched"])
        self.assertTrue(res["result"]["verified_process"])
        self.assertEqual(res["result"]["pid"], 31337)
        self.assertEqual(len(captured_calls), 1)
        self.assertFalse(captured_calls[0][1].get("shell", True))

        # When OS process creation returns no valid PID, action MUST fail and never claim launched=True
        self.manager.custom_popen_fn = lambda cmd_vec, **kw: _DummyPopenProcess(pid=None)
        req2 = self.manager.request_desktop_action(
            "launch_allowlisted_app", {"app_id": "python_version_check"}
        )
        appr2 = self.manager.approve_desktop_action(req2["action_id"])
        res2 = self.manager.execute_approved_action(
            req2["action_id"], approval_token=appr2["approval_token"]
        )
        self.assertEqual(res2["lifecycle_state"], "failed")
        self.assertFalse(res2["result"]["launched"])

    # -----------------------------------------------------------------
    # 5. Path traversal rejection on both backend and agent
    # -----------------------------------------------------------------
    def test_05_path_traversal_rejected_on_backend_and_agent(self) -> None:
        traversal_paths = [
            "../secret.txt",
            "../../etc/passwd",
            "notes/../../outside.txt",
            "..\\..\\Windows\\System32\\drivers\\etc\\hosts",
            "%2e%2e/secret.txt",
            "%2e%2e%2f%2e%2e%2fsecret.txt",
            "%252e%252e%252fsecret.txt",
            "/etc/passwd",
            "\\Windows\\win.ini",
            "C:\\Windows\\System32\\cmd.exe",
            "//server/share/file.txt",
        ]
        for bad_path in traversal_paths:
            with self.assertRaises(PathSecurityError):
                resolve_confined_path(self.workspace_root, bad_path)
            with self.assertRaises(PermissionError):
                desktop_agent.validate_safe_agent_file_path(self.workspace_root, bad_path)
            with self.assertRaises((PathSecurityError, PermissionError, ValueError)):
                self.manager.request_desktop_action(
                    "workspace_write_file", {"path": bad_path, "content": "test"}
                )
            with self.assertRaises((PathSecurityError, PermissionError, ValueError)):
                self.manager.read_workspace_file(bad_path)

    # -----------------------------------------------------------------
    # 6. Symlink escape rejection outside NEXORA_WORKSPACE_ROOT
    # -----------------------------------------------------------------
    def test_06_symlink_escape_outside_workspace_rejected(self) -> None:
        symlink_file = self.workspace_root / "escaped_link.txt"
        symlink_dir = self.workspace_root / "linked_outside_dir"
        outside_target = self.outside_dir / "secret.txt"

        os.symlink(outside_target, symlink_file)
        os.symlink(self.outside_dir, symlink_dir)

        # Direct symlink file rejected on read and write
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.read_workspace_file("escaped_link.txt")
        with self.assertRaises((PathSecurityError, PermissionError)):
            desktop_agent.workspace_read_file("escaped_link.txt", workspace_root=self.workspace_root)
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.request_desktop_action(
                "workspace_write_file",
                {"path": "escaped_link.txt", "content": "overwrite outside"},
            )

        # File inside symlinked directory rejected on read, create, and write
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.read_workspace_file("linked_outside_dir/secret.txt")
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.request_desktop_action(
                "workspace_create_file",
                {"path": "linked_outside_dir/new_escape.txt", "content": "escape"},
            )

        # Listing workspace files must omit symlinked files and directories
        listing = self.manager.list_workspace_files()
        listed_paths = [f["path"] for f in listing["files"]]
        self.assertNotIn("escaped_link.txt", listed_paths)
        self.assertFalse(any("linked_outside_dir" in p for p in listed_paths))

    # -----------------------------------------------------------------
    # 7. Unauthorized file extensions, device names & deletion rejection
    # -----------------------------------------------------------------
    def test_07_unauthorized_extensions_device_names_and_deletion_rejected(self) -> None:
        bad_extensions = [
            "payload.exe",
            "script.ps1",
            "autorun.bat",
            "run.cmd",
            "shell.sh",
            "library.dll",
            "module.py",
            "bundle.js",
            "reg.reg",
            "no_extension",
        ]
        for bad_ext_file in bad_extensions:
            with self.assertRaises((PathSecurityError, PermissionError)):
                self.manager.request_desktop_action(
                    "workspace_create_file",
                    {"path": bad_ext_file, "content": "blocked"},
                )
            with self.assertRaises(PermissionError):
                desktop_agent.workspace_create_file(
                    bad_ext_file, "blocked", workspace_root=self.workspace_root
                )

        device_paths = [
            "CON",
            "CON.txt",
            "NUL.txt",
            "AUX.md",
            "PRN.txt",
            "COM1.txt",
            "LPT1.log",
            "notes/NUL.txt",
            "/dev/null",
            "\\\\.\\PhysicalDrive0",
        ]
        for dev_path in device_paths:
            with self.assertRaises((PathSecurityError, PermissionError)):
                resolve_confined_path(self.workspace_root, dev_path)
            with self.assertRaises(PermissionError):
                desktop_agent.validate_safe_agent_file_path(self.workspace_root, dev_path)
            with self.assertRaises((PathSecurityError, PermissionError)):
                self.manager.request_desktop_action(
                    "workspace_create_file", {"path": dev_path, "content": "blocked"}
                )

        # File deletion is strictly prohibited in Phase 5
        for del_action in ["delete_file", "workspace_delete_file", "delete_workspace_file"]:
            with self.assertRaises(ValueError):
                desktop_agent.run_action(del_action, execute=True)
            with self.assertRaises(ValueError):
                self.manager.request_desktop_action(del_action, {"path": "notes.txt"})

    # -----------------------------------------------------------------
    # 8. File size limits enforced & confined create/read/write workflow
    # -----------------------------------------------------------------
    def test_08_file_size_limits_and_confined_crud_workflow(self) -> None:
        # Oversized write rejected (> 64 KB default cap or custom cap)
        oversized_text = "X" * (desktop_agent.DEFAULT_MAX_WORKSPACE_FILE_BYTES + 100)
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.request_desktop_action(
                "workspace_create_file",
                {"path": "large.txt", "content": oversized_text},
            )
        with self.assertRaises(PermissionError):
            desktop_agent.workspace_create_file(
                "large.txt", oversized_text, workspace_root=self.workspace_root
            )

        # Oversized existing file on disk rejected when read
        big_on_disk = self.workspace_root / "big_existing.txt"
        big_on_disk.write_text(oversized_text, encoding="utf-8")
        with self.assertRaises((PathSecurityError, PermissionError)):
            self.manager.read_workspace_file("big_existing.txt")

        # Valid confined create -> list -> read -> write update workflow
        req_create = self.manager.request_desktop_action(
            "workspace_create_file",
            {"path": "docs/architecture.md", "content": "# Initial Architecture\nPhase 5 ready."},
        )
        appr_create = self.manager.approve_desktop_action(req_create["action_id"])
        exec_create = self.manager.execute_approved_action(
            req_create["action_id"], approval_token=appr_create["approval_token"]
        )
        self.assertEqual(exec_create["lifecycle_state"], "succeeded")
        self.assertEqual(
            exec_create["state_history"],
            ["requested", "validated", "awaiting_approval", "approved", "executing", "succeeded"],
        )

        # Creating the exact same file again with workspace_create_file must fail
        with self.assertRaises(ValueError):
            self.manager.request_desktop_action(
                "workspace_create_file",
                {"path": "docs/architecture.md", "content": "Duplicate create"},
            )

        # Read back verified file
        read_res = self.manager.read_workspace_file("docs/architecture.md")
        self.assertEqual(read_res["content"], "# Initial Architecture\nPhase 5 ready.")

        # Update file via approved workspace_write_file
        req_write = self.manager.request_desktop_action(
            "workspace_write_file",
            {"path": "docs/architecture.md", "content": "# Updated Architecture\nAtomic replace verified."},
        )
        appr_write = self.manager.approve_desktop_action(req_write["action_id"])
        exec_write = self.manager.execute_approved_action(
            req_write["action_id"], approval_token=appr_write["approval_token"]
        )
        self.assertEqual(exec_write["lifecycle_state"], "succeeded")
        read_updated = self.manager.read_workspace_file("docs/architecture.md")
        self.assertEqual(read_updated["content"], "# Updated Architecture\nAtomic replace verified.")

    # -----------------------------------------------------------------
    # 9. Approval expiry enforcement
    # -----------------------------------------------------------------
    def test_09_approval_expiry_enforced(self) -> None:
        # 1) Expire before approval
        req1 = self.manager.request_desktop_action(
            "workspace_create_file",
            {"path": "expiring1.txt", "content": "short ttl"},
            ttl_seconds=0.06,
        )
        time.sleep(0.10)
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(req1["action_id"])
        self.assertEqual(self.manager.get_desktop_action(req1["action_id"])["lifecycle_state"], "failed")

        # 2) Approve within TTL, then expire before execution
        req2 = self.manager.request_desktop_action(
            "workspace_create_file",
            {"path": "expiring2.txt", "content": "short ttl 2"},
            ttl_seconds=0.08,
        )
        appr2 = self.manager.approve_desktop_action(req2["action_id"])
        time.sleep(0.12)
        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                req2["action_id"], approval_token=appr2["approval_token"]
            )
        self.assertEqual(self.manager.get_desktop_action(req2["action_id"])["lifecycle_state"], "failed")
        self.assertFalse((self.workspace_root / "expiring2.txt").exists())

    # -----------------------------------------------------------------
    # 10. Approval replay & parameter tampering rejection
    # -----------------------------------------------------------------
    def test_10_approval_replay_and_parameter_tampering_rejected(self) -> None:
        req = self.manager.request_desktop_action(
            "workspace_write_file",
            {"path": "integrity.txt", "content": "Approved content only"},
        )
        act_id = req["action_id"]

        # Tampering with expected_params_hash or params at approval time -> rejected
        tampered_hash = compute_action_params_hash(
            "workspace_write_file", {"path": "integrity.txt", "content": "TAMPERED"}
        )
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(act_id, expected_params_hash=tampered_hash)
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(
                act_id, params_verify={"path": "integrity.txt", "content": "TAMPERED"}
            )

        # Valid approval
        appr = self.manager.approve_desktop_action(act_id, expected_params_hash=req["params_hash"])

        # Re-approving an already approved action -> rejected
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(act_id)

        # Tampering with parameters or approval_token at execution time -> rejected
        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                act_id,
                approval_token=appr["approval_token"],
                params_verify={"path": "integrity.txt", "content": "TAMPERED_AT_EXEC"},
            )
        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                act_id,
                approval_token="appr_forged_token_1234567890",
            )

        # Valid execution succeeds once
        exec_res = self.manager.execute_approved_action(
            act_id,
            approval_token=appr["approval_token"],
            expected_params_hash=req["params_hash"],
        )
        self.assertEqual(exec_res["lifecycle_state"], "succeeded")

        # Replaying execution with the same action_id or old approval_token -> rejected
        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                act_id, approval_token=appr["approval_token"]
            )
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(act_id)

    # -----------------------------------------------------------------
    # 11. Duplicate submissions & concurrent execution locking
    # -----------------------------------------------------------------
    def test_11_concurrent_duplicate_execution_runs_at_most_once(self) -> None:
        req = self.manager.request_desktop_action(
            "workspace_create_file",
            {"path": "once_only.txt", "content": "atomic single execution"},
        )
        appr = self.manager.approve_desktop_action(req["action_id"])
        token = appr["approval_token"]

        def attempt_exec():
            return self.manager.execute_approved_action(req["action_id"], approval_token=token)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(attempt_exec) for _ in range(4)]
            successes = 0
            rejections = 0
            for fut in concurrent.futures.as_completed(futures):
                try:
                    res = fut.result()
                    if res["lifecycle_state"] == "succeeded":
                        successes += 1
                except PermissionError:
                    rejections += 1

        self.assertEqual(successes, 1)
        self.assertEqual(rejections, 3)
        final_rec = self.manager.get_desktop_action(req["action_id"])
        self.assertEqual(final_rec["execution_count"], 1)

    # -----------------------------------------------------------------
    # 12. Permission denial & SQLite audit trail on FastAPI routes
    # -----------------------------------------------------------------
    def test_12_fastapi_permission_scopes_and_audit_trail(self) -> None:
        init_db()
        prev_url = windows_agent_manager.bridge_url
        windows_agent_manager.set_bridge_endpoint(self.bridge_url, auth_token=self.token)
        windows_agent_manager.set_workspace_root(self.workspace_root)
        windows_agent_manager.connect_agent()
        try:
            client = TestClient(app)

            # Create a read-only session (no sensitive_device_ops scope)
            ro_session = issue_session_token(
                client_label="test_ro_client",
                scopes=[PermissionScope.READ_ONLY],
            )
            ro_headers = {
                "Authorization": f"Bearer {ro_session['token']}",
                "X-CSRF-Token": ro_session["csrf_token"],
            }

            # Read-only session can view allowlisted apps, but is denied (403) on workspace and action mutations
            r_apps = client.get("/agent/apps", headers=ro_headers)
            self.assertEqual(r_apps.status_code, 200)

            r_ws_denied = client.get("/agent/workspace/files", headers=ro_headers)
            self.assertEqual(r_ws_denied.status_code, 403)

            r_req_denied = client.post(
                "/agent/actions/request",
                headers=ro_headers,
                json={
                    "action_type": "workspace_create_file",
                    "params": {"path": "denied.txt", "content": "should not be created"},
                },
            )
            self.assertEqual(r_req_denied.status_code, 403)

            # Session with SENSITIVE_DEVICE_OPS succeeds through the full request -> approve -> execute flow
            dev_session = issue_session_token(
                client_label="test_device_ops_client",
                scopes=[PermissionScope.READ_ONLY, PermissionScope.SENSITIVE_DEVICE_OPS],
            )
            dev_headers = {
                "Authorization": f"Bearer {dev_session['token']}",
                "X-CSRF-Token": dev_session["csrf_token"],
            }

            r_req_ok = client.post(
                "/agent/actions/request",
                headers=dev_headers,
                json={
                    "action_type": "workspace_create_file",
                    "params": {"path": "api_created.txt", "content": "Verified via FastAPI endpoint"},
                },
            )
            self.assertEqual(r_req_ok.status_code, 200)
            act_data = r_req_ok.json()
            self.assertEqual(act_data["lifecycle_state"], "awaiting_approval")

            r_appr_ok = client.post(
                f"/agent/actions/{act_data['action_id']}/approve",
                headers=dev_headers,
                json={
                    "expected_params_hash": act_data["params_hash"],
                    "execute": True,
                },
            )
            self.assertEqual(r_appr_ok.status_code, 200)
            exec_data = r_appr_ok.json()
            self.assertEqual(exec_data["lifecycle_state"], "succeeded")

            r_read_ok = client.get(
                "/agent/workspace/file?path=api_created.txt",
                headers=dev_headers,
            )
            self.assertEqual(r_read_ok.status_code, 200)
            self.assertEqual(r_read_ok.json()["content"], "Verified via FastAPI endpoint")

            audit_events = list_security_audit_events(limit=25)
            event_types = {e["event_type"] for e in audit_events}
            self.assertIn("agent_action_requested", event_types)
            self.assertIn("agent_action_approved", event_types)
            self.assertIn("agent_action_executed", event_types)
            self.assertIn("agent_workspace_read_file", event_types)
        finally:
            windows_agent_manager.set_bridge_endpoint(prev_url, auth_token="")
            windows_agent_manager.set_workspace_root(None)

    # -----------------------------------------------------------------
    # 13. Emergency Stop cancels pending actions and blocks new ones
    # -----------------------------------------------------------------
    def test_13_emergency_stop_cancels_pending_actions_and_blocks_new_requests(self) -> None:
        req1 = self.manager.request_desktop_action(
            "workspace_create_file", {"path": "pending1.txt", "content": "1"}
        )
        req2 = self.manager.request_desktop_action(
            "workspace_create_file", {"path": "pending2.txt", "content": "2"}
        )
        appr2 = self.manager.approve_desktop_action(req2["action_id"])

        stop_snap = self.manager.emergency_stop(reason="Test emergency halt")
        self.assertTrue(stop_snap["emergency_stopped"])
        self.assertEqual(stop_snap["cancelled_actions_count"], 2)

        # Both pending and approved actions must now be cancelled
        self.assertEqual(
            self.manager.get_desktop_action(req1["action_id"])["lifecycle_state"], "cancelled"
        )
        self.assertEqual(
            self.manager.get_desktop_action(req2["action_id"])["lifecycle_state"], "cancelled"
        )

        # Attempting to execute the previously approved action or request a new action must fail
        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                req2["action_id"], approval_token=appr2["approval_token"]
            )
        with self.assertRaises(PermissionError):
            self.manager.request_desktop_action(
                "workspace_create_file", {"path": "pending3.txt", "content": "3"}
            )

    # -----------------------------------------------------------------
    # 14. Agent disconnection revokes approvals and cancels pending actions
    # -----------------------------------------------------------------
    def test_14_agent_disconnection_cancels_pending_actions_and_blocks_execution(self) -> None:
        req = self.manager.request_desktop_action(
            "workspace_create_file", {"path": "disc_test.txt", "content": "disconnect"}
        )
        appr = self.manager.approve_desktop_action(req["action_id"])

        disc_snap = self.manager.disconnect_agent()
        self.assertEqual(disc_snap["state"], "offline")
        self.assertEqual(disc_snap["cancelled_actions_count"], 1)
        self.assertEqual(
            self.manager.get_desktop_action(req["action_id"])["lifecycle_state"], "cancelled"
        )

        with self.assertRaises(PermissionError):
            self.manager.execute_approved_action(
                req["action_id"], approval_token=appr["approval_token"]
            )
        with self.assertRaises(PermissionError):
            self.manager.request_desktop_action(
                "workspace_create_file", {"path": "disc_test2.txt", "content": "blocked"}
            )

    # -----------------------------------------------------------------
    # 15. Browser URL allowlisting & redirect re-validation
    # -----------------------------------------------------------------
    def test_15_browser_url_allowlisting_and_redirect_validation(self) -> None:
        # Approved HTTPS URLs pass
        self.assertEqual(browser_agent.validate_url("https://example.com/docs"), "https://example.com/docs")
        self.assertEqual(browser_agent.validate_url("https://docs.python.org/3/"), "https://docs.python.org/3/")

        forbidden_urls = [
            "http://example.com",  # non-HTTPS
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,<h1>x</h1>",
            "https://user:pass@example.com/",  # embedded credentials
            "https://example.com:8443/",  # non-443 port
            "https://evil-unapproved.org/",  # unapproved domain
            "https://127.0.0.1/",  # loopback IP
            "https://localhost/",  # localhost
            "https://192.168.1.1/",  # private IP
            "https://169.254.169.254/latest/meta-data/",  # cloud metadata IP
        ]
        for bad_url in forbidden_urls:
            with self.assertRaises(ValueError):
                browser_agent.validate_url(bad_url)
            with self.assertRaises(ValueError):
                self.manager.request_desktop_action("browser_open_url", {"url": bad_url})

        # Redirect to an unapproved host during fetch must be blocked
        def malicious_redirect_fetcher(url: str) -> tuple[str, int, str]:
            return ("https://unapproved-attacker.example.org/phish", 200, "<html><title>Bad</title></html>")

        with self.assertRaises(ValueError):
            browser_agent.open_approved_url(
                "https://example.com",
                fetcher_fn=malicious_redirect_fetcher,
            )

        # Safe text extraction strips <script> and <style>
        def safe_html_fetcher(url: str) -> tuple[str, int, str]:
            html_doc = (
                "<html><head><title>Example Domain</title>"
                "<style>body{display:none}</style></head>"
                "<body><h1>Example Heading</h1>"
                "<script>window.stealSecrets()</script>"
                "<p>Safe readable paragraph text.</p></body></html>"
            )
            return ("https://example.com", 200, html_doc)

        self.manager.custom_browser_fetcher_fn = safe_html_fetcher
        req_ext = self.manager.request_desktop_action(
            "browser_extract_text",
            {"url": "https://example.com", "max_chars": 500},
        )
        appr_ext = self.manager.approve_desktop_action(req_ext["action_id"])
        exec_ext = self.manager.execute_approved_action(
            req_ext["action_id"], approval_token=appr_ext["approval_token"]
        )
        self.assertEqual(exec_ext["lifecycle_state"], "succeeded")
        self.assertEqual(exec_ext["result"]["title"], "Example Domain")
        self.assertIn("Example Heading", exec_ext["result"]["extracted_text"])
        self.assertIn("Safe readable paragraph text.", exec_ext["result"]["extracted_text"])
        self.assertNotIn("stealSecrets", exec_ext["result"]["extracted_text"])

    # -----------------------------------------------------------------
    # 16. Browser action cancellation
    # -----------------------------------------------------------------
    def test_16_browser_action_cancellation(self) -> None:
        # 1) Cancel while awaiting_approval or approved
        req1 = self.manager.request_desktop_action(
            "browser_open_url", {"url": "https://example.com"}
        )
        cancelled1 = self.manager.cancel_desktop_action(req1["action_id"], reason="User cancelled browser action")
        self.assertEqual(cancelled1["lifecycle_state"], "cancelled")
        with self.assertRaises(PermissionError):
            self.manager.approve_desktop_action(req1["action_id"])

        # 2) Cooperative cancellation during in-flight browser fetch via cancel_event
        cancel_ev = threading.Event()
        cancel_ev.set()
        with self.assertRaises(RuntimeError):
            browser_agent.extract_approved_page_text(
                "https://example.com",
                cancel_event=cancel_ev,
            )


if __name__ == "__main__":
    unittest.main()
