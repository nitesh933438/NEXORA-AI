"""Phase 6 Security & Integration Tests: Secure Mobile Pairing & Companion System.

Covers all 19 mandatory security & lifecycle requirements using isolated /tmp storage:
1. Pairing challenge generation & TTL expiry (120s default + short-TTL expiration)
2. QR payload contains NO secrets, API keys, agent tokens, cookies, or permanent credentials
3. Single-use QR / challenge replay rejection
4. Concurrent double redemption prevention (atomic locking -> only 1 succeeds)
5. Pairing attempt limits (5 invalid attempts lock challenge -> 423) & rate limits (429)
6. Server origin/host binding enforcement (mismatched server_origin / Host -> 403)
7. Two-step primary device approval requirement (cannot redeem pre-approval; reject blocks; pre-claim decision rejected)
8. Unpaired / unauthenticated mobile request rejection (401)
9. Least-privilege mobile scope ceiling (admin_config_ops / file_modification_ops / sensitive_device_ops rejected -> 403)
10. Device credential hashing (pbkdf2_sha256) & zero plaintext credential storage in SQLite
11. Device rename, immediate revocation, and credential rotation (old credential rejected immediately)
12. Cross-device isolation (Device A cannot query/confirm/cancel Device B resources or commands)
13. Remote voice command authentication & scope enforcement (read_only vs app_operations)
14. Remote voice command explicit confirmation enforcement for mutating actions (create task, save memory)
15. Voice command duplicate/replay prevention via unique request_id (409)
16. Paired mobile devices cannot access unrestricted desktop/admin routes & desktop launches require Phase 5 primary approval
17. Emergency Stop blocks mobile voice commands and pending confirmations immediately (423)
18. Safe additive SQLite schema migration preserving pre-existing rows/tables
19. Redacted audit trail entries for pairing lifecycle, device operations, voice commands, and denials
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import secrets
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_TEST_TMP_DIR = tempfile.mkdtemp(prefix="nexora_p6_test_")
os.environ.setdefault("NEXORA_DB_PATH", str(Path(_TEST_TMP_DIR) / "p6_test_nexora.db"))
os.environ.setdefault("NEXORA_LOG_DIR", str(Path(_TEST_TMP_DIR) / "logs"))
os.environ.setdefault("NEXORA_BACKUP_DIR", str(Path(_TEST_TMP_DIR) / "backups"))
os.environ.setdefault("NEXORA_WORKSPACE_ROOT", str(Path(_TEST_TMP_DIR) / "workspace"))

from app.database import get_db_connection, init_db  # noqa: E402
try:
    from fastapi.testclient import TestClient  # noqa: E402
    from app.main import app  # noqa: E402
    HAS_FASTAPI = True
except (ImportError, NameError):
    TestClient = None
    app = None
    HAS_FASTAPI = False
from app.mobile_pairing import (  # noqa: E402
    DEFAULT_PAIRING_TTL_SECONDS,
    init_mobile_companion_schema,
    reset_mobile_rate_limiters,
)
from app.security.auth import (  # noqa: E402
    PermissionScope,
    init_security_schema,
    issue_session_token,
    list_security_audit_events,
)
from app.services.agent_client import windows_agent_manager  # noqa: E402


@unittest.skipIf(not HAS_FASTAPI, "FastAPI / TestClient not installed in local environment")
class TestPhase6MobilePairingAndCompanion(unittest.TestCase):

    def setUp(self) -> None:
        os.environ["GEMINI_API_KEY"] = "AIzaSyDummyTestKeyNotInQRPayload123456"
        os.environ["NEXORA_AGENT_TOKEN"] = "agent-secret-token-never-in-qr-987654321"
        init_db()
        init_security_schema()
        init_mobile_companion_schema()
        reset_mobile_rate_limiters()
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False
            windows_agent_manager._manually_disconnected = False
        self.client = TestClient(app)
        self.primary_session = issue_session_token(
            scopes=PermissionScope.DEFAULT_FRONTEND_SCOPES,
            client_label="p6-primary-web-test",
        )
        self.read_only_session = issue_session_token(
            scopes=[PermissionScope.READ_ONLY],
            client_label="p6-readonly-test",
        )
        self.primary_headers = {
            "Authorization": f"Bearer {self.primary_session['token']}",
            "X-Nexora-CSRF": self.primary_session["csrf_token"],
        }

    def tearDown(self) -> None:
        reset_mobile_rate_limiters()
        with windows_agent_manager._lock:
            windows_agent_manager._emergency_stopped = False

    def _pair_mobile_device(
        self,
        *,
        device_name: str = "Pixel 9 Test",
        platform: str = "android",
        approved_scopes: list[str] | None = None,
    ) -> dict:
        ch_resp = self.client.post(
            "/mobile/pairing/challenges",
            headers=self.primary_headers,
            json={"ttl_seconds": 120},
        )
        self.assertEqual(ch_resp.status_code, 201, ch_resp.text)
        ch = ch_resp.json()

        claim_resp = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": device_name,
                "platform": platform,
                "server_origin": ch["server_origin"],
            },
        )
        self.assertEqual(claim_resp.status_code, 200, claim_resp.text)
        claim = claim_resp.json()

        dec_resp = self.client.post(
            f"/mobile/pairing/challenges/{ch['challenge_id']}/decision",
            headers=self.primary_headers,
            json={
                "decision": "approve",
                "approved_scopes": approved_scopes or ["read_only", "app_operations"],
            },
        )
        self.assertEqual(dec_resp.status_code, 200, dec_resp.text)

        redeem_resp = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "claim_secret": claim["claim_secret"],
                "server_origin": ch["server_origin"],
            },
        )
        self.assertEqual(redeem_resp.status_code, 200, redeem_resp.text)
        paired = redeem_resp.json()
        paired["challenge"] = ch
        paired["claim"] = claim
        return paired

    def test_01_pairing_challenge_generation_and_expiry(self) -> None:
        # Unauthenticated or read-only primary user cannot issue pairing QR challenge
        self.assertEqual(self.client.post("/mobile/pairing/challenges").status_code, 401)
        ro_resp = self.client.post(
            "/mobile/pairing/challenges",
            headers={"Authorization": f"Bearer {self.read_only_session['token']}"},
        )
        self.assertEqual(ro_resp.status_code, 403)

        # Default challenge TTL is 120s
        default_resp = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers)
        self.assertEqual(default_resp.status_code, 201)
        default_data = default_resp.json()
        self.assertEqual(default_data["expires_in_seconds"], DEFAULT_PAIRING_TTL_SECONDS)
        self.assertEqual(default_data["status"], "pending")

        # Short-TTL challenge expires cleanly and rejects claim with 410
        short_resp = self.client.post(
            "/mobile/pairing/challenges",
            headers=self.primary_headers,
            json={"ttl_seconds": 0.08},
        )
        self.assertEqual(short_resp.status_code, 201)
        short_ch = short_resp.json()
        time.sleep(0.15)

        claim_expired = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": short_ch["challenge_id"],
                "pairing_token": short_ch["pairing_token"],
                "device_name": "Late Phone",
                "platform": "ios",
            },
        )
        self.assertEqual(claim_expired.status_code, 410)

        status_resp = self.client.get(
            f"/mobile/pairing/challenges/{short_ch['challenge_id']}",
            headers=self.primary_headers,
        )
        self.assertEqual(status_resp.status_code, 200)
        self.assertEqual(status_resp.json()["status"], "expired")

    def test_02_qr_payload_contains_no_secrets_or_permanent_credentials(self) -> None:
        resp = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers)
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        qr_uri = data["qr_uri"]
        qr_json = json.dumps(data["qr_payload"])

        self.assertTrue(qr_uri.startswith("nexora://pair?"))
        parsed = urlparse(qr_uri)
        qs = parse_qs(parsed.query)
        self.assertEqual(set(qs.keys()), {"v", "cid", "t", "origin"})
        self.assertEqual(qs["cid"][0], data["challenge_id"])
        self.assertEqual(qs["t"][0], data["pairing_token"])

        for forbidden_substr in (
            os.environ["GEMINI_API_KEY"],
            os.environ["NEXORA_AGENT_TOKEN"],
            self.primary_session["token"],
            self.primary_session["csrf_token"],
            "nxr_dev_",
            "gemini",
        ):
            self.assertNotIn(forbidden_substr, qr_uri)
            self.assertNotIn(forbidden_substr, qr_json)

    def test_03_single_use_and_replay_rejection(self) -> None:
        paired = self._pair_mobile_device(device_name="Replay Phone", platform="android")
        ch = paired["challenge"]
        claim = paired["claim"]

        # Replaying claim on already redeemed challenge -> 409
        replay_claim = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Attacker Phone",
                "platform": "android",
            },
        )
        self.assertEqual(replay_claim.status_code, 409)

        # Replaying redeem on already redeemed challenge -> 409
        replay_redeem = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "claim_secret": claim["claim_secret"],
            },
        )
        self.assertEqual(replay_redeem.status_code, 409)

    def test_04_concurrent_double_redemption_prevention(self) -> None:
        ch = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).json()
        claim = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Race Phone",
                "platform": "ios",
            },
        ).json()
        self.client.post(
            f"/mobile/pairing/challenges/{ch['challenge_id']}/decision",
            headers=self.primary_headers,
            json={"decision": "approve"},
        )

        payload = {
            "challenge_id": ch["challenge_id"],
            "pairing_token": ch["pairing_token"],
            "claim_secret": claim["claim_secret"],
        }

        def _redeem_once():
            c = TestClient(app)
            return c.post("/mobile/pairing/redeem", json=payload).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: _redeem_once(), range(4)))

        self.assertEqual(statuses.count(200), 1, f"Expected exactly 1 success, got {statuses}")
        self.assertEqual(statuses.count(409), 3, f"Expected 3 conflict rejections, got {statuses}")

    def test_05_pairing_attempt_limits_and_rate_limits(self) -> None:
        ch = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).json()
        for attempt in range(4):
            bad = self.client.post(
                "/mobile/pairing/claim",
                json={
                    "challenge_id": ch["challenge_id"],
                    "pairing_token": f"wrong-token-{attempt}",
                    "device_name": "Brute Force",
                    "platform": "android",
                },
            )
            self.assertEqual(bad.status_code, 401)

        # 5th failed attempt locks the challenge -> 423
        fifth = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": "wrong-token-final",
                "device_name": "Brute Force",
                "platform": "android",
            },
        )
        self.assertEqual(fifth.status_code, 423)

        # Even valid token is now locked out -> 409
        after_lock = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Legit Phone",
                "platform": "android",
            },
        )
        self.assertEqual(after_lock.status_code, 409)

        # Rate limit on excessive challenge creation (>15 per minute)
        reset_mobile_rate_limiters()
        codes = [
            self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).status_code
            for _ in range(16)
        ]
        self.assertEqual(codes[:15], [201] * 15)
        self.assertEqual(codes[15], 429)

    def test_06_server_origin_and_host_binding_verification(self) -> None:
        ch = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).json()

        # Mismatched explicit server_origin -> 403
        bad_origin = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Wrong Origin Phone",
                "platform": "ios",
                "server_origin": "https://other-nexora-server.example:8443",
            },
        )
        self.assertEqual(bad_origin.status_code, 403)

        # Mismatched Host header -> 403
        bad_host = self.client.post(
            "/mobile/pairing/claim",
            headers={"Host": "evil-proxy.local:9999"},
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Wrong Host Phone",
                "platform": "ios",
            },
        )
        self.assertEqual(bad_host.status_code, 403)

    def test_07_two_step_primary_approval_required(self) -> None:
        ch = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).json()

        # Primary cannot approve before phone has claimed challenge
        premature = self.client.post(
            f"/mobile/pairing/challenges/{ch['challenge_id']}/decision",
            headers=self.primary_headers,
            json={"decision": "approve"},
        )
        self.assertEqual(premature.status_code, 409)

        # Phone claims challenge
        claim = self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "iPhone 16 Pro",
                "platform": "ios",
            },
        ).json()
        self.assertEqual(claim["status"], "claimed_awaiting_approval")

        # Phone CANNOT redeem merely by scanning QR before primary approval
        pre_redeem = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "claim_secret": claim["claim_secret"],
            },
        )
        self.assertEqual(pre_redeem.status_code, 403)

        # Primary rejects -> phone cannot redeem
        rej = self.client.post(
            f"/mobile/pairing/challenges/{ch['challenge_id']}/decision",
            headers=self.primary_headers,
            json={"decision": "reject"},
        )
        self.assertEqual(rej.status_code, 200)
        self.assertEqual(rej.json()["status"], "rejected")

        post_reject_redeem = self.client.post(
            "/mobile/pairing/redeem",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "claim_secret": claim["claim_secret"],
            },
        )
        self.assertEqual(post_reject_redeem.status_code, 403)

    def test_08_unpaired_and_unauthenticated_mobile_requests_rejected(self) -> None:
        for method, path in (
            ("GET", "/mobile/companion/status"),
            ("POST", "/mobile/companion/voice-command"),
            ("GET", "/mobile/companion/voice-commands"),
            ("POST", "/mobile/companion/disconnect"),
            ("POST", "/mobile/companion/emergency-stop"),
        ):
            r = self.client.request(method, path)
            self.assertEqual(r.status_code, 401, f"{method} {path} returned {r.status_code}")

        bad = self.client.get(
            "/mobile/companion/status",
            headers={"Authorization": "Bearer nxr_dev_fake.invalidsecret"},
        )
        self.assertEqual(bad.status_code, 401)

    def test_09_least_privilege_scopes_for_mobile_devices(self) -> None:
        for forbidden_scope in (
            PermissionScope.ADMIN_CONFIG_OPS,
            PermissionScope.FILE_MODIFICATION_OPS,
            PermissionScope.SENSITIVE_DEVICE_OPS,
        ):
            r = self.client.post(
                "/mobile/pairing/challenges",
                headers=self.primary_headers,
                json={"requested_scopes": ["read_only", forbidden_scope]},
            )
            self.assertEqual(r.status_code, 403, f"Expected 403 for {forbidden_scope}")

        ch = self.client.post("/mobile/pairing/challenges", headers=self.primary_headers).json()
        self.client.post(
            "/mobile/pairing/claim",
            json={
                "challenge_id": ch["challenge_id"],
                "pairing_token": ch["pairing_token"],
                "device_name": "Scope Test Phone",
                "platform": "android",
            },
        )
        # Even at approval decision, primary cannot grant admin_config_ops or sensitive_device_ops to phone
        dec_forbidden = self.client.post(
            f"/mobile/pairing/challenges/{ch['challenge_id']}/decision",
            headers=self.primary_headers,
            json={"decision": "approve", "approved_scopes": ["admin_config_ops"]},
        )
        self.assertEqual(dec_forbidden.status_code, 403)

    def test_10_device_credential_hashed_no_plaintext_storage(self) -> None:
        paired = self._pair_mobile_device(device_name="Hashed Cred Phone", platform="ios")
        raw_cred = paired["device_credential"]
        device_id = paired["device_id"]

        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT credential_hash FROM paired_devices WHERE device_id = ?",
                (device_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        stored_hash = str(row["credential_hash"])
        self.assertTrue(stored_hash.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(stored_hash, raw_cred)
        self.assertNotIn(raw_cred, stored_hash)

        # Device listing API never leaks credential_hash
        list_resp = self.client.get("/mobile/devices", headers=self.primary_headers)
        self.assertEqual(list_resp.status_code, 200)
        body_text = json.dumps(list_resp.json())
        self.assertNotIn("credential_hash", body_text)
        self.assertNotIn(raw_cred, body_text)

    def test_11_device_rename_rotate_and_immediate_revocation(self) -> None:
        paired = self._pair_mobile_device(device_name="Original Phone", platform="android")
        dev_id = paired["device_id"]
        old_cred = paired["device_credential"]

        # Rename
        ren = self.client.patch(
            f"/mobile/devices/{dev_id}",
            headers=self.primary_headers,
            json={"device_name": "Work Pixel 9"},
        )
        self.assertEqual(ren.status_code, 200)
        self.assertEqual(ren.json()["device_name"], "Work Pixel 9")

        # Rotate credential -> old credential immediately invalid, new credential works
        rot = self.client.post(f"/mobile/devices/{dev_id}/rotate", headers=self.primary_headers)
        self.assertEqual(rot.status_code, 200)
        new_cred = rot.json()["device_credential"]
        self.assertNotEqual(new_cred, old_cred)
        self.assertEqual(rot.json()["credential_version"], 2)

        self.assertEqual(
            self.client.get(
                "/mobile/companion/status",
                headers={"Authorization": f"Bearer {old_cred}"},
            ).status_code,
            401,
        )
        ok_new = self.client.get(
            "/mobile/companion/status",
            headers={"Authorization": f"Bearer {new_cred}"},
        )
        self.assertEqual(ok_new.status_code, 200)
        self.assertEqual(ok_new.json()["device_name"], "Work Pixel 9")

        # Revoke immediately -> new credential rejected with 401
        rev = self.client.post(f"/mobile/devices/{dev_id}/revoke", headers=self.primary_headers)
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(rev.json()["status"], "revoked")
        self.assertEqual(
            self.client.get(
                "/mobile/companion/status",
                headers={"Authorization": f"Bearer {new_cred}"},
            ).status_code,
            401,
        )

    def test_12_cross_device_isolation(self) -> None:
        dev_a = self._pair_mobile_device(device_name="Phone A", platform="android")
        dev_b = self._pair_mobile_device(device_name="Phone B", platform="ios")

        headers_a = {"Authorization": f"Bearer {dev_a['device_credential']}"}
        headers_b = {"Authorization": f"Bearer {dev_b['device_credential']}"}

        # Device A cannot query Device B's status
        cross_status = self.client.get(
            f"/mobile/companion/status?device_id={dev_b['device_id']}",
            headers=headers_a,
        )
        self.assertEqual(cross_status.status_code, 403)

        # Device A submits a mutating command
        cmd_a = self.client.post(
            "/mobile/companion/voice-command",
            headers=headers_a,
            json={
                "command_text": "create task Isolated task for Phone A",
                "request_id": f"iso_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(cmd_a.status_code, 200)
        cmd_id = cmd_a.json()["command_id"]

        # Device B cannot confirm or cancel Device A's command
        self.assertEqual(
            self.client.post(
                f"/mobile/companion/voice-command/{cmd_id}/confirm",
                headers=headers_b,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/mobile/companion/voice-command/{cmd_id}/cancel",
                headers=headers_b,
            ).status_code,
            403,
        )

        # Device B's history never includes Device A's command
        hist_b = self.client.get("/mobile/companion/voice-commands", headers=headers_b)
        self.assertEqual(hist_b.status_code, 200)
        self.assertFalse(any(c["command_id"] == cmd_id for c in hist_b.json()["commands"]))

    def test_13_voice_command_scope_enforcement(self) -> None:
        ro_device = self._pair_mobile_device(
            device_name="ReadOnly Watch Companion",
            platform="other",
            approved_scopes=["read_only"],
        )
        ro_headers = {"Authorization": f"Bearer {ro_device['device_credential']}"}

        # Read-only status query succeeds
        ok_read = self.client.post(
            "/mobile/companion/voice-command",
            headers=ro_headers,
            json={
                "command_text": "check system status",
                "request_id": f"ro_ok_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(ok_read.status_code, 200)
        self.assertEqual(ok_read.json()["status"], "executed")

        # Mutating command denied for read_only device -> 403
        denied_mut = self.client.post(
            "/mobile/companion/voice-command",
            headers=ro_headers,
            json={
                "command_text": "create task Unauthorized task",
                "request_id": f"ro_den_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(denied_mut.status_code, 403)

    def test_14_voice_command_confirmation_for_mutating_actions(self) -> None:
        paired = self._pair_mobile_device(device_name="Confirm Phone", platform="ios")
        headers = {"Authorization": f"Bearer {paired['device_credential']}"}

        unique_title = f"Mobile Confirmed Task {secrets.token_hex(4)}"
        sub = self.client.post(
            "/mobile/companion/voice-command",
            headers=headers,
            json={
                "command_text": f"create task {unique_title}",
                "request_id": f"conf_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(sub.status_code, 200)
        data = sub.json()
        self.assertTrue(data["confirmation_required"])
        self.assertEqual(data["status"], "awaiting_confirmation")

        # A legacy/client-supplied confirm=true flag must never bypass the
        # server-persisted confirmation endpoint.
        bypass_title = f"Must Not Bypass Confirmation {secrets.token_hex(4)}"
        bypass_attempt = self.client.post(
            "/mobile/companion/voice-command",
            headers=headers,
            json={
                "command_text": f"create task {bypass_title}",
                "request_id": f"bypass_{secrets.token_hex(6)}",
                "confirm": True,
            },
        )
        self.assertEqual(bypass_attempt.status_code, 200)
        self.assertEqual(bypass_attempt.json()["status"], "awaiting_confirmation")
        self.assertTrue(bypass_attempt.json()["confirmation_required"])
        tasks_after_bypass = self.client.get("/tasks", headers=self.primary_headers).json()
        self.assertFalse(any(t["title"] == bypass_title for t in tasks_after_bypass))
        self.client.post(
            f"/mobile/companion/voice-command/{bypass_attempt.json()['command_id']}/cancel",
            headers=headers,
        )

        # Verify task does NOT exist yet before confirmation
        tasks_before = self.client.get("/tasks", headers=self.primary_headers).json()
        self.assertFalse(any(t["title"] == unique_title for t in tasks_before))

        # Parameter digest tampering rejected -> 400
        bad_conf = self.client.post(
            f"/mobile/companion/voice-command/{data['command_id']}/confirm",
            headers=headers,
            json={"expected_params_hash": "0" * 64},
        )
        self.assertEqual(bad_conf.status_code, 400)

        # Valid confirmation executes task creation
        ok_conf = self.client.post(
            f"/mobile/companion/voice-command/{data['command_id']}/confirm",
            headers=headers,
            json={"expected_params_hash": data["params_hash"]},
        )
        self.assertEqual(ok_conf.status_code, 200)
        self.assertEqual(ok_conf.json()["status"], "executed")
        self.assertEqual(ok_conf.json()["result"]["task"]["title"], unique_title)

        tasks_after = self.client.get("/tasks", headers=self.primary_headers).json()
        self.assertTrue(any(t["title"] == unique_title for t in tasks_after))

    def test_15_voice_command_replay_and_duplicate_prevention(self) -> None:
        paired = self._pair_mobile_device(device_name="Idempotent Phone", platform="android")
        headers = {"Authorization": f"Bearer {paired['device_credential']}"}
        req_id = f"idem_{secrets.token_hex(6)}"

        first = self.client.post(
            "/mobile/companion/voice-command",
            headers=headers,
            json={"command_text": "check system status", "request_id": req_id},
        )
        self.assertEqual(first.status_code, 200)

        replay = self.client.post(
            "/mobile/companion/voice-command",
            headers=headers,
            json={"command_text": "check system status", "request_id": req_id},
        )
        self.assertEqual(replay.status_code, 409)

    def test_16_paired_device_cannot_access_unrestricted_desktop_or_admin_ops(self) -> None:
        paired = self._pair_mobile_device(device_name="Bounded Phone", platform="android")
        mob_headers = {"Authorization": f"Bearer {paired['device_credential']}"}

        # Paired device credential MUST NOT grant access to admin, file, or primary desktop approval routes
        for method, path in (
            ("GET", "/security/audit-log"),
            ("GET", "/diagnostics"),
            ("GET", "/system/backups"),
            ("POST", "/files/validate-access"),
            ("GET", "/agent/workspace/files"),
            ("POST", "/agent/actions/request"),
            ("POST", "/agent/actions/fake_id/approve"),
            ("POST", "/mobile/pairing/challenges"),
            ("POST", f"/mobile/devices/{paired['device_id']}/rotate"),
        ):
            r = self.client.request(method, path, headers=mob_headers)
            self.assertIn(r.status_code, (401, 403), f"{method} {path} unexpectedly returned {r.status_code}")

        # Shell injection / arbitrary system commands from mobile voice blocked -> 400
        bad_shell = self.client.post(
            "/mobile/companion/voice-command",
            headers=mob_headers,
            json={
                "command_text": "powershell -Command rm -rf /",
                "request_id": f"shell_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(bad_shell.status_code, 400)

        # Allowlisted desktop launch request from mobile does NOT execute; queues Phase 5 approval
        desk_req = self.client.post(
            "/mobile/companion/voice-command",
            headers=mob_headers,
            json={
                "command_text": "launch calculator",
                "request_id": f"desk_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(desk_req.status_code, 200)
        desk_cmd = desk_req.json()
        self.assertEqual(desk_cmd["status"], "awaiting_confirmation")

        desk_conf = self.client.post(
            f"/mobile/companion/voice-command/{desk_cmd['command_id']}/confirm",
            headers=mob_headers,
        )
        self.assertEqual(desk_conf.status_code, 200)
        result = desk_conf.json()["result"]
        self.assertTrue(result["desktop_approval_required"])
        self.assertEqual(result["lifecycle_state"], "awaiting_approval")

        # Paired phone STILL cannot approve its own queued Phase 5 desktop action!
        self_approve = self.client.post(
            f"/agent/actions/{result['linked_action_id']}/approve",
            headers=mob_headers,
            json={"execute": True},
        )
        self.assertEqual(self_approve.status_code, 401)

    def test_17_emergency_stop_blocks_mobile_voice_commands(self) -> None:
        paired = self._pair_mobile_device(device_name="EStop Phone", platform="ios")
        mob_headers = {"Authorization": f"Bearer {paired['device_credential']}"}

        # Queue a pending command before E-Stop
        pending = self.client.post(
            "/mobile/companion/voice-command",
            headers=mob_headers,
            json={
                "command_text": "create task Before E-Stop",
                "request_id": f"pre_es_{secrets.token_hex(6)}",
            },
        ).json()

        # Trigger Emergency Stop from mobile companion
        estop = self.client.post("/mobile/companion/emergency-stop", headers=mob_headers)
        self.assertEqual(estop.status_code, 200)
        self.assertTrue(estop.json()["emergency_stopped"])

        # New voice commands & confirmations immediately blocked -> 423
        blocked_new = self.client.post(
            "/mobile/companion/voice-command",
            headers=mob_headers,
            json={
                "command_text": "check system status",
                "request_id": f"post_es_{secrets.token_hex(6)}",
            },
        )
        self.assertEqual(blocked_new.status_code, 423)

        blocked_conf = self.client.post(
            f"/mobile/companion/voice-command/{pending['command_id']}/confirm",
            headers=mob_headers,
        )
        self.assertEqual(blocked_conf.status_code, 423)

    def test_18_safe_additive_sqlite_migration_preserves_existing_data(self) -> None:
        iso_dir = tempfile.TemporaryDirectory(prefix="nexora_p6_mig_")
        try:
            mig_db = Path(iso_dir.name) / "migration_check.db"
            init_db(mig_db)
            init_security_schema(mig_db)
            with get_db_connection(mig_db) as conn:
                conn.execute(
                    "INSERT INTO memories (content, created_at) VALUES (?, ?)",
                    ("Preserved legacy user memory", "2026-01-01T00:00:00Z"),
                )
                conn.commit()

            # Run additive Phase 6 schema migration repeatedly
            init_mobile_companion_schema(mig_db)
            init_mobile_companion_schema(mig_db)

            with get_db_connection(mig_db) as conn:
                mem_rows = conn.execute("SELECT content FROM memories").fetchall()
                tables = {
                    r["name"]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
            self.assertEqual([r["content"] for r in mem_rows], ["Preserved legacy user memory"])
            self.assertTrue(
                {"mobile_pairing_challenges", "paired_devices", "mobile_voice_commands"}.issubset(
                    tables
                )
            )
        finally:
            iso_dir.cleanup()

    def test_19_security_audit_trail_for_mobile_events_without_secrets(self) -> None:
        paired = self._pair_mobile_device(device_name="Audit Phone", platform="android")
        dev_id = paired["device_id"]
        raw_cred = paired["device_credential"]
        mob_headers = {"Authorization": f"Bearer {raw_cred}"}

        self.client.post(
            "/mobile/companion/voice-command",
            headers=mob_headers,
            json={
                "command_text": "check system status",
                "request_id": f"aud_{secrets.token_hex(6)}",
            },
        )
        self.client.post(f"/mobile/devices/{dev_id}/revoke", headers=self.primary_headers)

        events = list_security_audit_events(limit=50)
        event_types = {e["event_type"] for e in events}
        self.assertIn("mobile_pairing_challenge_created", event_types)
        self.assertIn("mobile_pairing_claimed", event_types)
        self.assertIn("mobile_pairing_decision", event_types)
        self.assertIn("mobile_device_paired", event_types)
        self.assertIn("mobile_voice_command_submitted", event_types)
        self.assertIn("mobile_device_revoked", event_types)

        serialized = json.dumps(events)
        self.assertNotIn(raw_cred, serialized)
        self.assertNotIn(paired["challenge"]["pairing_token"], serialized)
        self.assertNotIn(paired["claim"]["claim_secret"], serialized)
        self.assertNotIn(os.environ["GEMINI_API_KEY"], serialized)


if __name__ == "__main__":
    unittest.main()
