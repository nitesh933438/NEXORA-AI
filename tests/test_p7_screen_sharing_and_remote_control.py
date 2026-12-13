"""
Phase 7 Security & Integration Test Suite:
Secure Screen Sharing (WebRTC Signaling) & Consent-Based Remote PC Control

Uses strictly isolated temporary SQLite database, workspace, and log paths.
Never touches production databases, logs, secrets, or backups.
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import sqlite3
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

# Isolate environment BEFORE importing NEXORA backend modules
_TMP_DIR = tempfile.TemporaryDirectory(prefix="nexora_p7_tests_")
_TMP_ROOT = Path(_TMP_DIR.name)
_TEST_DB_PATH = _TMP_ROOT / "test_p7_nexora.db"
_TEST_WORKSPACE = _TMP_ROOT / "workspace"
_TEST_WORKSPACE.mkdir(parents=True, exist_ok=True)
_TEST_LOGS = _TMP_ROOT / "logs"
_TEST_LOGS.mkdir(parents=True, exist_ok=True)

os.environ["NEXORA_DB_PATH"] = str(_TEST_DB_PATH)
os.environ["NEXORA_WORKSPACE_ROOT"] = str(_TEST_WORKSPACE)
os.environ["NEXORA_LOG_DIR"] = str(_TEST_LOGS)
os.environ["NEXORA_SECRET"] = "p7-test-signing-secret-0123456789abcdef"
os.environ["NEXORA_PAIRING_SECRET"] = "p7-test-pairing-secret-0123456789abcdef"
os.environ.pop("NEXORA_AGENT_TOKEN", None)
os.environ.pop("NEXORA_STUN_URLS", None)
os.environ.pop("NEXORA_TURN_URL", None)
os.environ.pop("NEXORA_TURN_SHARED_SECRET", None)

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from fastapi.testclient import TestClient  # noqa: E402
    import app.main as main_mod  # noqa: E402
    HAS_FASTAPI = True
except (ImportError, NameError):
    TestClient = None
    main_mod = None
    HAS_FASTAPI = False

from app.database import get_db_connection, init_db  # noqa: E402
from app.mobile_pairing import init_mobile_companion_schema  # noqa: E402
from app.remote_control import (  # noqa: E402
    build_ice_server_config,
    init_remote_control_schema,
    remote_session_manager,
)
from app.security.auth import PermissionScope, init_security_schema, issue_session_token  # noqa: E402
from app.services.agent_client import windows_agent_manager  # noqa: E402


def _load_agent_module():
    agent_path = REPO_ROOT / "desktop-agent" / "agent.py"
    spec = importlib.util.spec_from_file_location("nexora_p7_agent_mod", agent_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


VALID_SDP_OFFER = (
    "v=0\r\n"
    "o=- 4611731400430051336 2 IN IP4 127.0.0.1\r\n"
    "s=-\r\n"
    "t=0 0\r\n"
    "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
    "c=IN IP4 0.0.0.0\r\n"
    "a=setup:actpass\r\n"
    "a=mid:0\r\n"
    "a=sendonly\r\n"
    "a=rtpmap:96 VP8/90000\r\n"
)

VALID_SDP_ANSWER = (
    "v=0\r\n"
    "o=- 7211731400430051999 2 IN IP4 127.0.0.1\r\n"
    "s=-\r\n"
    "t=0 0\r\n"
    "m=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
    "c=IN IP4 0.0.0.0\r\n"
    "a=setup:active\r\n"
    "a=mid:0\r\n"
    "a=recvonly\r\n"
    "a=rtpmap:96 VP8/90000\r\n"
)

VALID_ICE = "candidate:842163049 1 udp 1677729535 192.168.1.42 54321 typ host generation 0"


@unittest.skipIf(not HAS_FASTAPI, "FastAPI / TestClient not installed in local environment")
class Phase7ScreenSharingAndRemoteControlTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        init_db()
        init_security_schema()
        init_mobile_companion_schema()
        init_remote_control_schema()
        cls.client = TestClient(main_mod.app)
        cls.agent_mod = _load_agent_module()

    def setUp(self) -> None:
        os.environ["NEXORA_DB_PATH"] = str(_TEST_DB_PATH)
        init_db()
        init_security_schema()
        init_mobile_companion_schema()
        init_remote_control_schema()
        remote_session_manager.reset_for_tests()
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
            windows_agent_manager._manually_disconnected = False
        os.environ.pop("NEXORA_AGENT_TOKEN", None)
        os.environ.pop("NEXORA_STUN_URLS", None)
        os.environ.pop("NEXORA_TURN_URL", None)
        os.environ.pop("NEXORA_TURN_SHARED_SECRET", None)

        self.pc_session = issue_session_token(
            scopes=[
                PermissionScope.READ_ONLY,
                PermissionScope.APP_OPERATIONS,
                PermissionScope.SENSITIVE_DEVICE_OPS,
            ],
            client_label="p7-pc-owner",
        )
        self.pc_headers = {"Authorization": f"Bearer {self.pc_session['token']}"}

        self.readonly_session = issue_session_token(
            scopes=[PermissionScope.READ_ONLY],
            client_label="p7-readonly",
        )
        self.readonly_headers = {"Authorization": f"Bearer {self.readonly_session['token']}"}

        self.admin_session = issue_session_token(
            scopes=[PermissionScope.ADMIN_CONFIG_OPS],
            client_label="p7-admin",
        )
        self.admin_headers = {"Authorization": f"Bearer {self.admin_session['token']}"}

    def _pair_mobile_device(
        self,
        device_name: str = "Pixel 9 Test",
        platform: str = "android",
        scopes: list[str] | None = None,
    ) -> dict:
        approved_scopes = scopes or ["read_only", "app_operations"]
        ch = self.client.post(
            "/mobile/pairing/challenges",
            headers=self.pc_headers,
            json={"ttl_seconds": 120, "requested_scopes": approved_scopes},
        )
        self.assertEqual(ch.status_code, 201, ch.text)
        ch_data = ch.json()

        claim = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch_data["challenge_id"],
                "pairing_token": ch_data["pairing_token"],
                "device_name": device_name,
                "platform": platform,
                "server_origin": ch_data["server_origin"],
            },
        )
        self.assertEqual(claim.status_code, 200, claim.text)
        claim_data = claim.json()

        dec = self.client.post(
            f"/mobile/pairing/challenges/{ch_data['challenge_id']}/decision",
            headers=self.pc_headers,
            json={"decision": "approve", "approved_scopes": approved_scopes},
        )
        self.assertEqual(dec.status_code, 200, dec.text)

        redeem = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch_data["challenge_id"],
                "pairing_token": ch_data["pairing_token"],
                "claim_secret": claim_data["claim_secret"],
                "server_origin": ch_data["server_origin"],
            },
        )
        self.assertEqual(redeem.status_code, 200, redeem.text)
        return redeem.json()

    def _mobile_headers(self, dev: dict) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {dev['device_credential']}",
            "X-Nexora-Device-Token": dev["device_credential"],
        }

    # 1. Unauthorized session creation
    def test_01_unauthorized_session_creation_rejected(self) -> None:
        dev = self._pair_mobile_device("Phone Auth Test")
        # Unauthenticated -> 401
        r_no_auth = self.client.post("/remote/sessions", json={"device_id": dev["device_id"]})
        self.assertEqual(r_no_auth.status_code, 401)
        # Read-only session -> 403
        r_ro = self.client.post(
            "/remote/sessions",
            headers=self.readonly_headers,
            json={"device_id": dev["device_id"]},
        )
        self.assertEqual(r_ro.status_code, 403)
        # Paired mobile credential cannot start PC screen sharing -> 401/403
        r_mob = self.client.post(
            "/remote/sessions",
            headers=self._mobile_headers(dev),
            json={"device_id": dev["device_id"]},
        )
        self.assertIn(r_mob.status_code, (401, 403))

    # 2. Device & session ownership validation
    def test_02_device_ownership_and_revoked_device_rejected(self) -> None:
        r_unknown = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": "dev_does_not_exist_1234"},
        )
        self.assertEqual(r_unknown.status_code, 404)

        dev = self._pair_mobile_device("Revoked Phone")
        rev = self.client.post(
            f"/mobile/devices/{dev['device_id']}/revoke",
            headers=self.pc_headers,
            json={"reason": "Revoked before share"},
        )
        self.assertEqual(rev.status_code, 200)

        r_revoked = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        )
        self.assertEqual(r_revoked.status_code, 403)

    # 3. Session expiry
    def test_03_session_expiry_blocks_signaling_and_wipes_signals(self) -> None:
        dev = self._pair_mobile_device("Expiry Phone")
        created = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"], "ttl_seconds": 1.0},
        )
        self.assertEqual(created.status_code, 201, created.text)
        sid = created.json()["session_id"]

        # Submit offer before expiry
        off = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": VALID_SDP_OFFER, "message_id": "msg_exp_offer_1"},
        )
        self.assertEqual(off.status_code, 200)

        time.sleep(1.15)

        # Join after expiry -> 410
        join_r = self.client.post(
            f"/remote/companion/sessions/{sid}/join",
            headers=self._mobile_headers(dev),
            json={},
        )
        self.assertEqual(join_r.status_code, 410)

        # Signals wiped on expiry
        sig_r = self.client.get(f"/remote/sessions/{sid}/signals", headers=self.pc_headers)
        self.assertEqual(sig_r.status_code, 200)
        self.assertEqual(sig_r.json()["session"]["status"], "expired")
        self.assertIsNone(sig_r.json()["answer_sdp"])

    # 4. Invalid SDP messages
    def test_04_invalid_sdp_and_secret_leakage_rejected(self) -> None:
        dev = self._pair_mobile_device("SDP Validation Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()["session_id"]

        # Wrong SDP type (answer submitted to offer endpoint)
        r_wrong_type = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "answer", "sdp": VALID_SDP_OFFER, "message_id": "msg_bad_type_1"},
        )
        self.assertEqual(r_wrong_type.status_code, 400)

        # Malformed SDP missing v=0 / m=
        r_malformed = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": "not-a-valid-sdp-payload-at-all", "message_id": "msg_bad_sdp_2"},
        )
        self.assertEqual(r_malformed.status_code, 400)

        # Secret leakage inside SDP rejected
        leaky_sdp = VALID_SDP_OFFER + f"a=x-leak:{os.environ['NEXORA_SECRET']}\r\n"
        r_leak = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": leaky_sdp, "message_id": "msg_leak_sdp_3"},
        )
        self.assertEqual(r_leak.status_code, 400)

    # 5. Invalid ICE candidates
    def test_05_invalid_ice_candidates_rejected(self) -> None:
        dev = self._pair_mobile_device("ICE Validation Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()["session_id"]

        # Missing candidate: prefix
        r_bad = self.client.post(
            f"/remote/sessions/{sid}/ice",
            headers=self.pc_headers,
            json={"candidate": "evil_payload_without_prefix", "message_id": "msg_bad_ice_1"},
        )
        self.assertEqual(r_bad.status_code, 400)

        # Control character injection
        r_ctrl = self.client.post(
            f"/remote/sessions/{sid}/ice",
            headers=self.pc_headers,
            json={"candidate": VALID_ICE + "\r\ninjected", "message_id": "msg_bad_ice_2"},
        )
        self.assertEqual(r_ctrl.status_code, 400)

        # Secret leakage inside ICE candidate
        r_leak = self.client.post(
            f"/remote/sessions/{sid}/ice",
            headers=self.pc_headers,
            json={
                "candidate": f"candidate:1 1 udp 100 127.0.0.1 9999 typ host {os.environ['NEXORA_SECRET']}",
                "message_id": "msg_bad_ice_3",
            },
        )
        self.assertEqual(r_leak.status_code, 400)

    # 6. Signaling replay & one-time join enforcement
    def test_06_signaling_replay_and_double_join_rejected(self) -> None:
        dev = self._pair_mobile_device("Replay Test Phone")
        created = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()
        sid = created["session_id"]
        auth_tok = created["session_auth_token"]

        # Offer accepted once, duplicate message_id rejected 409
        r1 = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": VALID_SDP_OFFER, "message_id": "msg_replay_offer"},
        )
        self.assertEqual(r1.status_code, 200)
        r2 = self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": VALID_SDP_OFFER, "message_id": "msg_replay_offer"},
        )
        self.assertEqual(r2.status_code, 409)

        # Duplicate ICE message_id rejected 409
        i1 = self.client.post(
            f"/remote/sessions/{sid}/ice",
            headers=self.pc_headers,
            json={"candidate": VALID_ICE, "sdp_mid": "0", "sdp_mline_index": 0, "message_id": "msg_replay_ice"},
        )
        self.assertEqual(i1.status_code, 200)
        i2 = self.client.post(
            f"/remote/sessions/{sid}/ice",
            headers=self.pc_headers,
            json={"candidate": VALID_ICE, "sdp_mid": "0", "sdp_mline_index": 0, "message_id": "msg_replay_ice"},
        )
        self.assertEqual(i2.status_code, 409)

        # Wrong one-time session_auth_token rejected 401
        j_bad = self.client.post(
            f"/remote/companion/sessions/{sid}/join",
            headers=self._mobile_headers(dev),
            json={"session_auth_token": "wrong_token_value"},
        )
        self.assertEqual(j_bad.status_code, 401)

        # Valid join succeeds once
        j_ok = self.client.post(
            f"/remote/companion/sessions/{sid}/join",
            headers=self._mobile_headers(dev),
            json={"session_auth_token": auth_tok},
        )
        self.assertEqual(j_ok.status_code, 200)

        # Second join rejected 409 (one-time authorization consumed)
        j_replay = self.client.post(
            f"/remote/companion/sessions/{sid}/join",
            headers=self._mobile_headers(dev),
            json={"session_auth_token": auth_tok},
        )
        self.assertEqual(j_replay.status_code, 409)

    # 7. Cross-device session isolation
    def test_07_cross_device_session_access_blocked(self) -> None:
        dev_a = self._pair_mobile_device("Owner Phone A")
        dev_b = self._pair_mobile_device("Other Phone B")

        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev_a["device_id"]},
        ).json()["session_id"]

        # Device B cannot see Device A's session in list
        list_b = self.client.get("/remote/companion/sessions", headers=self._mobile_headers(dev_b))
        self.assertEqual(list_b.status_code, 200)
        self.assertEqual(list_b.json()["sessions"], [])

        # Device B blocked 403 on join, signals, answer, ice, request-control, input, disconnect
        for method, path, payload in [
            ("POST", f"/remote/companion/sessions/{sid}/join", {}),
            ("GET", f"/remote/companion/sessions/{sid}/signals", None),
            (
                "POST",
                f"/remote/companion/sessions/{sid}/answer",
                {"type": "answer", "sdp": VALID_SDP_ANSWER, "message_id": "cross_ans_1"},
            ),
            (
                "POST",
                f"/remote/companion/sessions/{sid}/ice",
                {"candidate": VALID_ICE, "message_id": "cross_ice_1"},
            ),
            ("POST", f"/remote/companion/sessions/{sid}/request-control", {"note": "hijack"}),
            (
                "POST",
                f"/remote/companion/sessions/{sid}/input",
                {"kind": "mouse", "event_id": "cross_inp_1", "input_event": {"action": "click", "x_norm": 0.5, "y_norm": 0.5}},
            ),
            ("POST", f"/remote/companion/sessions/{sid}/disconnect", {}),
        ]:
            if method == "GET":
                resp = self.client.get(path, headers=self._mobile_headers(dev_b))
            else:
                resp = self.client.post(path, headers=self._mobile_headers(dev_b), json=payload)
            self.assertEqual(resp.status_code, 403, f"{method} {path} returned {resp.status_code}: {resp.text}")

    # 8, 9, 10, 11. View-only default, input disabled by default, missing consent, and revocation
    def test_08_to_11_view_only_default_consent_flow_and_revocation(self) -> None:
        recorded_events: list[dict] = []
        remote_session_manager.custom_input_executor_fn = lambda ev: (
            recorded_events.append(ev) or {"status": "executed_test_hook", "event": ev}
        )

        dev = self._pair_mobile_device("Consent Phone")
        created = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()
        sid = created["session_id"]

        # 8. View-only default
        self.assertTrue(created["view_only"])
        self.assertEqual(created["mode"], "view_only")
        self.assertFalse(created["remote_control_enabled"])
        self.assertFalse(created["allow_mouse"])
        self.assertFalse(created["allow_keyboard"])

        # Mobile joins and requests control
        self.assertEqual(
            self.client.post(
                f"/remote/companion/sessions/{sid}/join",
                headers=self._mobile_headers(dev),
                json={},
            ).status_code,
            200,
        )
        req_ctrl = self.client.post(
            f"/remote/companion/sessions/{sid}/request-control",
            headers=self._mobile_headers(dev),
            json={"note": "Need to click OK"},
        )
        self.assertEqual(req_ctrl.status_code, 200)
        self.assertTrue(req_ctrl.json()["remote_control_requested"])
        # Requesting control does NOT enable control!
        self.assertFalse(req_ctrl.json()["remote_control_enabled"])

        # 9. Remote input disabled by default -> 403
        blocked_inp = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "mouse",
                "event_id": "inp_before_consent_1",
                "input_event": {"action": "click", "button": "left", "x_norm": 0.5, "y_norm": 0.5},
            },
        )
        self.assertEqual(blocked_inp.status_code, 403)
        self.assertEqual(len(recorded_events), 0)

        # 10. Missing local consent flags rejected -> 400
        for bad_consent in [
            {"warning_acknowledged": False, "explicit_confirm": True},
            {"warning_acknowledged": True, "explicit_confirm": False},
            {"warning_acknowledged": False, "explicit_confirm": False},
        ]:
            r_no_consent = self.client.post(
                f"/remote/sessions/{sid}/remote-control/enable",
                headers=self.pc_headers,
                json=bad_consent,
            )
            self.assertEqual(r_no_consent.status_code, 400)

        # Mobile cannot call PC enable endpoint -> 401/403
        r_mob_enable = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self._mobile_headers(dev),
            json={"warning_acknowledged": True, "explicit_confirm": True},
        )
        self.assertIn(r_mob_enable.status_code, (401, 403))

        # Explicit local PC consent enables control
        enabled = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "allow_mouse": True,
                "allow_keyboard": True,
                "capability_ttl_seconds": 120,
            },
        )
        self.assertEqual(enabled.status_code, 200, enabled.text)
        cap_id = enabled.json()["capability_id"]
        self.assertTrue(enabled.json()["remote_control_enabled"])

        # Authorized mouse & keyboard input now succeeds
        ok_mouse = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "mouse",
                "event_id": "inp_ok_mouse_1",
                "capability_id": cap_id,
                "input_event": {"action": "click", "button": "left", "x_norm": 0.25, "y_norm": 0.75},
            },
        )
        self.assertEqual(ok_mouse.status_code, 200, ok_mouse.text)
        self.assertEqual(len(recorded_events), 1)
        self.assertEqual(recorded_events[0]["x"], 480)
        self.assertEqual(recorded_events[0]["y"], 809)

        # Replayed event_id rejected 409
        replay_inp = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "mouse",
                "event_id": "inp_ok_mouse_1",
                "capability_id": cap_id,
                "input_event": {"action": "click", "button": "left", "x_norm": 0.25, "y_norm": 0.75},
            },
        )
        self.assertEqual(replay_inp.status_code, 409)

        # 11. Local revocation immediately blocks further input
        revoked = self.client.post(
            f"/remote/sessions/{sid}/remote-control/revoke",
            headers=self.pc_headers,
            json={"reason": "Owner revoked remote control"},
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertFalse(revoked.json()["remote_control_enabled"])
        self.assertTrue(revoked.json()["view_only"])

        after_revoke = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "mouse",
                "event_id": "inp_after_revoke_1",
                "capability_id": cap_id,
                "input_event": {"action": "click", "button": "left", "x_norm": 0.5, "y_norm": 0.5},
            },
        )
        self.assertEqual(after_revoke.status_code, 403)

    # 12 & 13. Invalid mouse coordinates & forbidden keyboard events
    def test_12_and_13_invalid_mouse_and_keyboard_inputs_rejected(self) -> None:
        remote_session_manager.custom_input_executor_fn = lambda ev: {"status": "executed_test_hook", "event": ev}
        dev = self._pair_mobile_device("Input Guard Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"], "screen_width": 1920, "screen_height": 1080},
        ).json()["session_id"]
        self.client.post(f"/remote/companion/sessions/{sid}/join", headers=self._mobile_headers(dev), json={})
        cap_id = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={"warning_acknowledged": True, "explicit_confirm": True, "allow_mouse": True, "allow_keyboard": True},
        ).json()["capability_id"]

        # 12. Invalid mouse events -> 400
        bad_mouse_events = [
            {"action": "move", "x": -10, "y": 50},
            {"action": "move", "x": 9999, "y": 50},
            {"action": "move", "x_norm": 1.5, "y_norm": 0.5},
            {"action": "move", "x_norm": -0.1, "y_norm": 0.5},
            {"action": "click", "button": "xbutton_invalid", "x_norm": 0.5, "y_norm": 0.5},
            {"action": "scroll", "delta_y": 99999, "x_norm": 0.5, "y_norm": 0.5},
            {"action": "drag_file", "x_norm": 0.5, "y_norm": 0.5},
        ]
        for idx, ev in enumerate(bad_mouse_events):
            r = self.client.post(
                f"/remote/companion/sessions/{sid}/input",
                headers=self._mobile_headers(dev),
                json={"kind": "mouse", "event_id": f"bad_m_{idx}", "capability_id": cap_id, "input_event": ev},
            )
            self.assertEqual(r.status_code, 400, f"Mouse event {ev} should fail 400, got {r.status_code}: {r.text}")

        # 13. Invalid / dangerous keyboard events -> 400
        bad_kb_events = [
            {"action": "key_press", "key": "Enter", "modifiers": ["ctrl"]},
            {"action": "key_press", "key": "F4", "modifiers": ["alt"]},
            {"action": "key_press", "key": "Meta"},
            {"action": "key_press", "key": "Control"},
            {"action": "key_press", "key": "Delete"},
            {"action": "type_text", "text": "powershell -enc abc"},
            {"action": "type_text", "text": "cmd.exe /c dir"},
            {"action": "type_text", "text": "rm -rf /"},
            {"action": "type_text", "text": "a" * 40},  # > 32 chars
            {"action": "type_text", "text": "hello\nworld"},  # newline control char
            {"action": "type_text", "text": "nxr_dev_secret_leak"},
        ]
        for idx, ev in enumerate(bad_kb_events):
            r = self.client.post(
                f"/remote/companion/sessions/{sid}/input",
                headers=self._mobile_headers(dev),
                json={"kind": "keyboard", "event_id": f"bad_k_{idx}", "capability_id": cap_id, "input_event": ev},
            )
            self.assertEqual(r.status_code, 400, f"KB event {ev} should fail 400, got {r.status_code}: {r.text}")

        # Safe allowlisted key & short text succeed
        ok_key = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "keyboard",
                "event_id": "good_k_1",
                "capability_id": cap_id,
                "input_event": {"action": "key_press", "key": "Enter"},
            },
        )
        self.assertEqual(ok_key.status_code, 200, ok_key.text)
        ok_txt = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "keyboard",
                "event_id": "good_k_2",
                "capability_id": cap_id,
                "input_event": {"action": "type_text", "text": "Hello NEXORA"},
            },
        )
        self.assertEqual(ok_txt.status_code, 200, ok_txt.text)

    # 14. Expired session capabilities
    def test_14_expired_capability_blocks_remote_input(self) -> None:
        remote_session_manager.custom_input_executor_fn = lambda ev: {"status": "executed_test_hook"}
        dev = self._pair_mobile_device("Cap Expiry Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"], "ttl_seconds": 60.0},
        ).json()["session_id"]
        self.client.post(f"/remote/companion/sessions/{sid}/join", headers=self._mobile_headers(dev), json={})

        cap_id = self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={
                "warning_acknowledged": True,
                "explicit_confirm": True,
                "allow_mouse": True,
                "allow_keyboard": False,
                "capability_ttl_seconds": 1.0,
            },
        ).json()["capability_id"]

        time.sleep(1.15)
        r = self.client.post(
            f"/remote/companion/sessions/{sid}/input",
            headers=self._mobile_headers(dev),
            json={
                "kind": "mouse",
                "event_id": "inp_after_cap_expiry",
                "capability_id": cap_id,
                "input_event": {"action": "click", "button": "left", "x_norm": 0.5, "y_norm": 0.5},
            },
        )
        self.assertEqual(r.status_code, 403)

    # 15. Device disconnection & device revocation terminate active sessions
    def test_15_device_disconnect_and_revocation_terminate_sessions(self) -> None:
        dev = self._pair_mobile_device("Revoke Live Session Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()["session_id"]
        self.client.post(f"/remote/companion/sessions/{sid}/join", headers=self._mobile_headers(dev), json={})
        self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={"warning_acknowledged": True, "explicit_confirm": True},
        )

        # Revoking the paired device immediately terminates the active remote session
        rev = self.client.post(
            f"/mobile/devices/{dev['device_id']}/revoke",
            headers=self.pc_headers,
            json={"reason": "Phone lost"},
        )
        self.assertEqual(rev.status_code, 200)

        sess_after = self.client.get(f"/remote/sessions/{sid}", headers=self.pc_headers).json()
        self.assertEqual(sess_after["status"], "ended")
        self.assertFalse(sess_after["remote_control_enabled"])
        self.assertFalse(sess_after["has_offer"])

    # 16. Emergency Stop kills sessions, locks new sessions until PC owner resets, writes audit log
    def test_16_emergency_stop_and_pc_owner_explicit_reset(self) -> None:
        dev = self._pair_mobile_device("Emergency Stop Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()["session_id"]
        self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": VALID_SDP_OFFER, "message_id": "es_off_1"},
        )
        self.client.post(f"/remote/companion/sessions/{sid}/join", headers=self._mobile_headers(dev), json={})
        self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={"warning_acknowledged": True, "explicit_confirm": True},
        )

        # Engage Emergency Stop from PC
        es = self.client.post(
            "/remote/emergency-stop",
            headers=self.pc_headers,
            json={"reason": "Immediate kill switch test"},
        )
        self.assertEqual(es.status_code, 200)
        self.assertTrue(es.json()["emergency_stopped"])
        self.assertEqual(es.json()["terminated_sessions"], 1)

        # Active session is emergency_stopped and SDP cleared
        sess_after = self.client.get(f"/remote/sessions/{sid}", headers=self.pc_headers).json()
        self.assertEqual(sess_after["status"], "emergency_stopped")
        self.assertFalse(sess_after["remote_control_enabled"])
        self.assertFalse(sess_after["has_offer"])

        # New session creation blocked 423 while locked
        blocked_create = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        )
        self.assertEqual(blocked_create.status_code, 423)

        # Mobile cannot reset Emergency Stop
        mob_reset = self.client.post(
            "/remote/emergency-stop/reset",
            headers=self._mobile_headers(dev),
        )
        self.assertIn(mob_reset.status_code, (401, 403))

        # PC owner explicitly resets Emergency Stop
        pc_reset = self.client.post("/remote/emergency-stop/reset", headers=self.pc_headers)
        self.assertEqual(pc_reset.status_code, 200)
        self.assertFalse(pc_reset.json()["emergency_stopped"])

        # New view-only session now succeeds
        resumed = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        )
        self.assertEqual(resumed.status_code, 201)
        self.assertTrue(resumed.json()["view_only"])

        # Verify audit log recorded emergency stop without exposing secrets
        audit = self.client.get("/security/audit-log?limit=50", headers=self.admin_headers).json()
        event_types = {e["event_type"] for e in audit.get("events", [])}
        self.assertIn("remote_control_emergency_stop", event_types)
        self.assertIn("remote_control_emergency_stop_reset", event_types)
        raw_audit = json.dumps(audit)
        self.assertNotIn(os.environ["NEXORA_SECRET"], raw_audit)
        self.assertNotIn(dev["device_credential"], raw_audit)

    # 17. Ephemeral TURN credentials & zero SDP/ICE/secrets in SQLite
    def test_17_ice_config_ephemeral_turn_and_zero_sdp_persistence(self) -> None:
        # Default: local host-only (no STUN/TURN)
        default_ice = build_ice_server_config()
        self.assertEqual(default_ice["iceServers"], [])
        self.assertFalse(default_ice["uses_turn"])
        self.assertFalse(default_ice["uses_public_stun"])
        self.assertIn("Local host-only", default_ice["privacy_notice"])

        # Configured TURN mints ephemeral HMAC-SHA1 credential, never exposes shared secret
        os.environ["NEXORA_TURN_URL"] = "turns:turn.example.invalid:5349"
        os.environ["NEXORA_TURN_SHARED_SECRET"] = "super-secret-turn-hmac-key-never-expose"
        try:
            turn_ice = build_ice_server_config(ttl_seconds=300)
            self.assertEqual(len(turn_ice["iceServers"]), 1)
            self.assertTrue(turn_ice["uses_turn"])
            entry = turn_ice["iceServers"][0]
            self.assertEqual(entry["urls"], ["turns:turn.example.invalid:5349"])
            self.assertIn(":", entry["username"])
            self.assertNotEqual(entry["credential"], "super-secret-turn-hmac-key-never-expose")
            self.assertNotIn("super-secret-turn-hmac-key-never-expose", json.dumps(turn_ice))
        finally:
            os.environ.pop("NEXORA_TURN_URL", None)
            os.environ.pop("NEXORA_TURN_SHARED_SECRET", None)

        # Verify SQLite remote_sessions stores ZERO SDP/ICE/secrets
        dev = self._pair_mobile_device("DB Hygiene Phone")
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": dev["device_id"]},
        ).json()["session_id"]
        self.client.post(
            f"/remote/sessions/{sid}/offer",
            headers=self.pc_headers,
            json={"type": "offer", "sdp": VALID_SDP_OFFER, "message_id": "db_off_1"},
        )
        with get_db_connection() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM remote_sessions WHERE session_id = ?", (sid,)).fetchall()]
            self.assertEqual(len(rows), 1)
            dumped = json.dumps(rows)
            self.assertNotIn("UDP/TLS/RTP/SAVPF", dumped)
            self.assertNotIn("candidate:", dumped)
            self.assertNotIn(dev["device_credential"], dumped)

    # 18. Desktop agent loopback auth, capability enforcement & Phase 5 isolation
    def test_18_desktop_agent_loopback_remote_input_capability_bridge(self) -> None:
        token = secrets.token_urlsafe(24)
        executed_on_agent: list[dict] = []
        bridge = self.agent_mod.DesktopAgentBridgeServer(
            auth_token=token,
            host="127.0.0.1",
            port=0,
            workspace_root=_TEST_WORKSPACE,
        )
        bridge.custom_input_executor_fn = lambda ev: (
            executed_on_agent.append(ev) or {"status": "executed_agent_hook", "kind": ev["kind"]}
        )
        bridge.start(background=True)
        try:
            port = bridge.server_port
            base_url = f"http://127.0.0.1:{port}"

            def _call(method: str, path: str, body: dict | None = None, auth_tok: str | None = token, origin: str | None = None):
                headers = {
                    "Content-Type": "application/json",
                    "X-Nexora-Nonce": secrets.token_urlsafe(12),
                    "X-Nexora-Timestamp": f"{time.time():.3f}",
                }
                if auth_tok is not None:
                    headers["Authorization"] = f"Bearer {auth_tok}"
                if origin is not None:
                    headers["Origin"] = origin
                req = urllib.request.Request(
                    f"{base_url}{path}",
                    data=json.dumps(body).encode("utf-8") if body is not None else None,
                    headers=headers,
                    method=method,
                )
                try:
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode("utf-8"))

            # Phase 5 ALLOWED_ACTIONS untouched
            self.assertNotIn("remote_input", self.agent_mod.ALLOWED_ACTIONS)

            # Unauthenticated / bad token rejected 401
            st_no_tok, _ = _call("GET", "/remote-input/status", auth_tok=None)
            self.assertEqual(st_no_tok, 401)
            st_bad_tok, _ = _call("GET", "/remote-input/status", auth_tok="wrong_agent_token_123456")
            self.assertEqual(st_bad_tok, 401)

            # Cross-origin rejected 403
            st_origin, _ = _call("GET", "/remote-input/status", origin="https://evil.example.com")
            self.assertEqual(st_origin, 403)

            # Grant capability
            cap_secret = secrets.token_urlsafe(24)
            st_grant, _ = _call(
                "POST",
                "/remote-input/grant",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_agent_1",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": cap_secret,
                    "allow_mouse": True,
                    "allow_keyboard": True,
                    "expires_at_epoch": time.time() + 60.0,
                    "screen_width": 1920,
                    "screen_height": 1080,
                },
            )
            self.assertEqual(st_grant, 200)

            # Valid execute succeeds
            st_exec, body_exec = _call(
                "POST",
                "/remote-input/execute",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_agent_1",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": cap_secret,
                    "event_id": "agent_ev_1",
                    "input_event": {"kind": "mouse", "action": "click", "button": "left", "x": 100, "y": 200},
                },
            )
            self.assertEqual(st_exec, 200, body_exec)
            self.assertEqual(len(executed_on_agent), 1)

            # Wrong secret -> 403
            st_wrong_sec, _ = _call(
                "POST",
                "/remote-input/execute",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_agent_1",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": "wrong_secret_value_000000",
                    "event_id": "agent_ev_2",
                    "input_event": {"kind": "mouse", "action": "click", "button": "left", "x": 100, "y": 200},
                },
            )
            self.assertEqual(st_wrong_sec, 403)

            # Wrong device_id -> 403
            st_wrong_dev, _ = _call(
                "POST",
                "/remote-input/execute",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_other_999",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": cap_secret,
                    "event_id": "agent_ev_3",
                    "input_event": {"kind": "mouse", "action": "click", "button": "left", "x": 100, "y": 200},
                },
            )
            self.assertEqual(st_wrong_dev, 403)

            # Replay event_id -> 403
            st_rep, _ = _call(
                "POST",
                "/remote-input/execute",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_agent_1",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": cap_secret,
                    "event_id": "agent_ev_1",
                    "input_event": {"kind": "mouse", "action": "click", "button": "left", "x": 100, "y": 200},
                },
            )
            self.assertEqual(st_rep, 403)

            # Emergency stop revokes capabilities and blocks execution 423
            st_es, body_es = _call("POST", "/emergency-stop", {"reason": "Agent test kill"})
            self.assertEqual(st_es, 200)
            self.assertEqual(body_es["revoked_remote_capabilities"], 1)

            st_after_es, _ = _call(
                "POST",
                "/remote-input/execute",
                {
                    "session_id": "rsess_agent_1",
                    "device_id": "dev_agent_1",
                    "capability_id": "rcap_agent_1",
                    "capability_secret": cap_secret,
                    "event_id": "agent_ev_4",
                    "input_event": {"kind": "mouse", "action": "click", "button": "left", "x": 100, "y": 200},
                },
            )
            self.assertEqual(st_after_es, 423)

            # Honest non-Windows reporting when no test hook is installed
            if os.name != "nt":
                non_win = self.agent_mod.execute_os_remote_input(
                    {"kind": "mouse", "action": "click", "button": "left", "x": 10, "y": 10}
                )
                self.assertEqual(non_win["status"], "unsupported_on_platform")
                self.assertFalse(non_win["executed"])
        finally:
            bridge.stop()

    # 19 & 20. Phase 5 approval boundary & Phase 6 scope boundary preserved
    def test_19_and_20_phase5_and_phase6_security_boundaries_preserved(self) -> None:
        # 20. Read-only paired device can view screen share, CANNOT request/send remote input or Emergency Stop
        ro_dev = self._pair_mobile_device("ReadOnly Phone", scopes=["read_only"])
        sid = self.client.post(
            "/remote/sessions",
            headers=self.pc_headers,
            json={"device_id": ro_dev["device_id"]},
        ).json()["session_id"]

        self.assertEqual(
            self.client.post(
                f"/remote/companion/sessions/{sid}/join",
                headers=self._mobile_headers(ro_dev),
                json={},
            ).status_code,
            200,
        )
        # Request control denied 403 for read_only device
        self.assertEqual(
            self.client.post(
                f"/remote/companion/sessions/{sid}/request-control",
                headers=self._mobile_headers(ro_dev),
                json={"note": "try control"},
            ).status_code,
            403,
        )
        # Even if PC enabled capability, read_only mobile still blocked 403 on input
        self.client.post(
            f"/remote/sessions/{sid}/remote-control/enable",
            headers=self.pc_headers,
            json={"warning_acknowledged": True, "explicit_confirm": True},
        )
        self.assertEqual(
            self.client.post(
                f"/remote/companion/sessions/{sid}/input",
                headers=self._mobile_headers(ro_dev),
                json={
                    "kind": "mouse",
                    "event_id": "ro_inp_1",
                    "input_event": {"action": "click", "button": "left", "x_norm": 0.5, "y_norm": 0.5},
                },
            ).status_code,
            403,
        )
        # Read-only mobile cannot trigger Emergency Stop
        self.assertEqual(
            self.client.post(
                "/remote/companion/emergency-stop",
                headers=self._mobile_headers(ro_dev),
                json={"reason": "unauthorized"},
            ).status_code,
            403,
        )

        # 19. Paired mobile cannot bypass Phase 5 desktop action approvals
        app_dev = self._pair_mobile_device("AppOps Phone", scopes=["read_only", "app_operations"])
        r_direct_p5 = self.client.post(
            "/agent/actions/request",
            headers=self._mobile_headers(app_dev),
            json={"action_type": "launch_allowlisted_app", "params": {"app_id": "calculator"}},
        )
        self.assertIn(r_direct_p5.status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
