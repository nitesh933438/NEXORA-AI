"""Phase 24 Security Hardening Verification Tests.

Covers:
1. Desktop certificate/private-key packaging exclusion and packaged-output verifier.
2. Persistent SQLite-backed API request throttling, independent clients, trusted proxy
   enforcement, storage-failure handling (degrade_memory & fail_closed), and no-secret logging.
3. Server-side paired device revocation via disconnect_paired_device_by_request:
   success, unauthorized access, repeated idempotent revocation, revoked-token rejection,
   re-pairing preservation, and zero credential exposure in audit logs/responses.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.app.database import get_db_connection, init_db
from backend.app.mobile_pairing import (
    HTTPException as PairingHTTPException,
    claim_pairing_challenge,
    create_pairing_challenge,
    decide_pairing_challenge,
    disconnect_paired_device_by_request,
    init_mobile_companion_schema,
    redeem_pairing_challenge,
    register_device_revocation_hook,
    reset_mobile_rate_limiters,
    rotate_paired_device_credential,
    verify_paired_device_request,
    _DEVICE_REVOCATION_HOOKS,
)
from backend.app.security.auth import list_security_audit_events
from backend.app.security.rate_limit import (
    HTTPException as RateLimitHTTPException,
    SqliteSlidingWindowStore,
    check_request_rate_limit,
    init_rate_limit_schema,
    reset_rate_limiter,
    resolve_client_ip,
)


ROOT_DIR = Path(__file__).resolve().parent.parent


class _FakeHeaders(dict):
    def get(self, key: str, default: str | None = None) -> str | None:
        lower = key.lower()
        for k, v in self.items():
            if k.lower() == lower:
                return v
        return default


def _make_request(
    *,
    path: str = "/chat",
    method: str = "POST",
    client_host: str = "127.0.0.1",
    headers: dict[str, str] | None = None,
    scheme: str = "https",
    netloc: str = "desktop.nexora.local:8000",
) -> SimpleNamespace:
    return SimpleNamespace(
        url=SimpleNamespace(path=path, scheme=scheme, netloc=netloc),
        method=method,
        client=SimpleNamespace(host=client_host),
        headers=_FakeHeaders(headers or {}),
        cookies={},
    )


class TestPhase24DesktopCertificatePackaging(unittest.TestCase):
    def test_package_json_excludes_certs_keys_and_secrets(self) -> None:
        pkg_path = ROOT_DIR / "desktop-app" / "package.json"
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        extra = {item["to"]: set(item.get("filter", [])) for item in pkg["build"]["extraResources"]}
        backend_filter = extra["backend"]
        for rule in (
            "!**/certs/**",
            "!**/*.key",
            "!**/*.pem",
            "!**/*.p12",
            "!**/*.pfx",
            "!**/*.jks",
            "!**/.env",
            "!**/.env.*",
            "!**/*.db",
        ):
            self.assertIn(rule, backend_filter, f"Missing backend exclusion rule: {rule}")

        agent_filter = extra["desktop-agent"]
        for rule in ("!**/certs/**", "!**/*.key", "!**/*.pem", "!**/.env"):
            self.assertIn(rule, agent_filter, f"Missing desktop-agent exclusion rule: {rule}")

    def test_developer_certificates_are_not_committed_to_repository(self) -> None:
        # Developer-owned TLS material belongs in local ignored storage, never in Git.
        self.assertFalse((ROOT_DIR / "backend" / "certs" / "cert.pem").exists())
        self.assertFalse((ROOT_DIR / "backend" / "certs" / "key.pem").exists())

    def test_packaging_verifier_script_passes_clean_and_fails_dirty_output(self) -> None:
        script = ROOT_DIR / "desktop-app" / "scripts" / "verify_packaging_security.mjs"
        self.assertTrue(script.is_file())

        with tempfile.TemporaryDirectory(prefix="nexora_pkg_audit_") as tmp:
            clean_dir = Path(tmp) / "clean_resources"
            (clean_dir / "backend" / "app").mkdir(parents=True)
            (clean_dir / "backend" / "app" / "main.py").write_text("# ok\n", encoding="utf-8")
            (clean_dir / "backend" / "certifi").mkdir(parents=True)
            (clean_dir / "backend" / "certifi" / "cacert.pem").write_text(
                "-----BEGIN CERTIFICATE-----\nPUBLIC_CA\n-----END CERTIFICATE-----\n",
                encoding="utf-8",
            )

            clean_proc = subprocess.run(
                ["node", str(script), "--target", str(clean_dir), "--require-target"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(clean_proc.returncode, 0, clean_proc.stdout + clean_proc.stderr)

            dirty_dir = Path(tmp) / "dirty_resources"
            (dirty_dir / "backend" / "certs").mkdir(parents=True)
            (dirty_dir / "backend" / "certs" / "key.pem").write_text(
                "-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n",
                encoding="utf-8",
            )
            (dirty_dir / "backend" / ".env").write_text("GEMINI_API_KEY=test\n", encoding="utf-8")

            dirty_proc = subprocess.run(
                ["node", str(script), "--target", str(dirty_dir), "--require-target"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(dirty_proc.returncode, 0)
            self.assertIn("Forbidden sensitive files detected", dirty_proc.stderr)


class TestPhase24ApiRequestThrottling(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="nexora_p24_rl_")
        self.db_path = Path(self.tmp_dir.name) / "nexora_rl.db"
        init_db(self.db_path)
        init_rate_limit_schema(self.db_path)
        reset_rate_limiter(self.db_path)

    def tearDown(self) -> None:
        reset_rate_limiter(self.db_path)
        self.tmp_dir.cleanup()

    def test_normal_requests_exceeded_limit_and_window_reset(self) -> None:
        req = _make_request(path="/auth/bootstrap", client_host="10.10.0.1")
        t0 = 1_700_000_000.0

        d1 = check_request_rate_limit(
            req,
            policy_name="auth_bootstrap",
            limit=2,
            window_seconds=60.0,
            now=t0,
            custom_db_path=self.db_path,
        )
        self.assertTrue(d1.allowed)
        self.assertEqual(d1.remaining, 1)
        self.assertEqual(d1.backend_used, "sqlite")

        d2 = check_request_rate_limit(
            req,
            policy_name="auth_bootstrap",
            limit=2,
            window_seconds=60.0,
            now=t0 + 1.0,
            custom_db_path=self.db_path,
        )
        self.assertTrue(d2.allowed)
        self.assertEqual(d2.remaining, 0)

        with self.assertRaises(RateLimitHTTPException) as ctx:
            check_request_rate_limit(
                req,
                policy_name="auth_bootstrap",
                limit=2,
                window_seconds=60.0,
                now=t0 + 2.0,
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("Retry-After", ctx.exception.headers)
        self.assertEqual(ctx.exception.headers["X-RateLimit-Remaining"], "0")

        # After sliding window expires, requests succeed again
        d3 = check_request_rate_limit(
            req,
            policy_name="auth_bootstrap",
            limit=2,
            window_seconds=60.0,
            now=t0 + 61.0,
            custom_db_path=self.db_path,
        )
        self.assertTrue(d3.allowed)
        self.assertEqual(d3.remaining, 1)

    def test_independent_clients_have_isolated_limits(self) -> None:
        t0 = 1_700_001_000.0
        req_a = _make_request(
            path="/chat/stream",
            client_host="192.168.1.10",
            headers={"Authorization": "Bearer secret_token_alpha_123456"},
        )
        req_b = _make_request(
            path="/chat/stream",
            client_host="192.168.1.11",
            headers={"Authorization": "Bearer secret_token_beta_987654"},
        )
        req_a_other_principal = _make_request(
            path="/chat/stream",
            client_host="192.168.1.10",
            headers={"Authorization": "Bearer secret_token_gamma_555555"},
        )

        # Exhaust client A
        check_request_rate_limit(req_a, policy_name="ai_chat", limit=1, window_seconds=60.0, now=t0, custom_db_path=self.db_path)
        with self.assertRaises(RateLimitHTTPException) as ctx:
            check_request_rate_limit(req_a, policy_name="ai_chat", limit=1, window_seconds=60.0, now=t0 + 1.0, custom_db_path=self.db_path)
        self.assertEqual(ctx.exception.status_code, 429)

        # Client B (different IP) and different principal remain unaffected
        dec_b = check_request_rate_limit(req_b, policy_name="ai_chat", limit=1, window_seconds=60.0, now=t0 + 1.0, custom_db_path=self.db_path)
        self.assertTrue(dec_b.allowed)
        dec_gamma = check_request_rate_limit(
            req_a_other_principal,
            policy_name="ai_chat",
            limit=1,
            window_seconds=60.0,
            now=t0 + 1.0,
            custom_db_path=self.db_path,
        )
        self.assertTrue(dec_gamma.allowed)

        # Ensure raw tokens were NEVER stored in SQLite rate-limit table or audit logs
        with get_db_connection(self.db_path) as conn:
            keys = [r["bucket_key"] for r in conn.execute("SELECT bucket_key FROM api_rate_limit_events").fetchall()]
        joined_keys = " ".join(keys)
        self.assertNotIn("secret_token_alpha_123456", joined_keys)
        self.assertNotIn("secret_token_beta_987654", joined_keys)

        audits = list_security_audit_events(limit=20, custom_db_path=self.db_path)
        audit_blob = json.dumps(audits)
        self.assertNotIn("secret_token_alpha_123456", audit_blob)
        self.assertIn("rate_limit_exceeded", audit_blob)

    def test_shared_sqlite_store_consistency_across_worker_instances(self) -> None:
        worker_1 = SqliteSlidingWindowStore(custom_db_path=self.db_path)
        worker_2 = SqliteSlidingWindowStore(custom_db_path=self.db_path)
        t0 = 1_700_002_000.0

        self.assertTrue(worker_1.check_and_record("shared:client1", limit=2, window_seconds=60.0, now=t0).allowed)
        self.assertTrue(worker_2.check_and_record("shared:client1", limit=2, window_seconds=60.0, now=t0 + 1.0).allowed)
        third = worker_1.check_and_record("shared:client1", limit=2, window_seconds=60.0, now=t0 + 2.0)
        self.assertFalse(third.allowed)
        self.assertEqual(third.remaining, 0)

    def test_trusted_proxy_header_spoofing_protection(self) -> None:
        # Direct untrusted client spoofing X-Forwarded-For -> header MUST be ignored
        spoofed = _make_request(
            client_host="203.0.113.50",
            headers={"X-Forwarded-For": "198.51.100.99", "X-Real-IP": "198.51.100.88"},
        )
        self.assertEqual(resolve_client_ip(spoofed, trusted_proxies_override=""), "203.0.113.50")
        self.assertEqual(resolve_client_ip(spoofed, trusted_proxies_override="10.0.0.0/8"), "203.0.113.50")

        # Request arriving from configured trusted proxy -> right-to-left untrusted hop selected
        via_proxy = _make_request(
            client_host="10.0.0.5",
            headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.42, 10.0.0.9"},
        )
        self.assertEqual(resolve_client_ip(via_proxy, trusted_proxies_override="10.0.0.0/8"), "198.51.100.42")

    def test_storage_failure_modes_degrade_and_fail_closed(self) -> None:
        req = _make_request(path="/auth/bootstrap", client_host="10.20.30.40")
        t0 = 1_700_003_000.0

        with patch(
            "backend.app.security.rate_limit._SQLITE_STORE.check_and_record",
            side_effect=sqlite3.OperationalError("disk full"),
        ):
            # 1. degrade_memory mode: still enforces limit via emergency memory store (never wide-open)
            d1 = check_request_rate_limit(
                req,
                policy_name="auth_bootstrap",
                limit=1,
                window_seconds=60.0,
                now=t0,
                custom_db_path=self.db_path,
                failure_mode_override="degrade_memory",
            )
            self.assertTrue(d1.allowed)
            self.assertTrue(d1.degraded)
            self.assertEqual(d1.backend_used, "memory_degraded")

            with self.assertRaises(RateLimitHTTPException) as ctx429:
                check_request_rate_limit(
                    req,
                    policy_name="auth_bootstrap",
                    limit=1,
                    window_seconds=60.0,
                    now=t0 + 1.0,
                    custom_db_path=self.db_path,
                    failure_mode_override="degrade_memory",
                )
            self.assertEqual(ctx429.exception.status_code, 429)

            # 2. fail_closed mode: returns HTTP 503 when storage fails
            with self.assertRaises(RateLimitHTTPException) as ctx503:
                check_request_rate_limit(
                    req,
                    policy_name="auth_bootstrap",
                    limit=5,
                    window_seconds=60.0,
                    now=t0 + 2.0,
                    custom_db_path=self.db_path,
                    failure_mode_override="fail_closed",
                )
            self.assertEqual(ctx503.exception.status_code, 503)

        # 3. A configured Redis limiter must also fail closed when Redis is unavailable.
        with patch(
            "backend.app.redis_store.redis_coordination_store.sliding_window_allow",
            return_value=None,
        ):
            with self.assertRaises(RateLimitHTTPException) as redis_ctx503:
                check_request_rate_limit(
                    req,
                    policy_name="auth_bootstrap",
                    limit=5,
                    window_seconds=60.0,
                    now=t0 + 3.0,
                    custom_db_path=self.db_path,
                    backend_override="redis",
                    failure_mode_override="fail_closed",
                )
            self.assertEqual(redis_ctx503.exception.status_code, 503)

    def test_main_routes_use_dependency_throttling_not_streaming_middleware(self) -> None:
        main_src = (ROOT_DIR / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('@app.post("/auth/bootstrap", dependencies=[RateLimitAuthBootstrap])', main_src)
        self.assertIn('@app.post("/auth/revoke", dependencies=[RateLimitAuthRevoke])', main_src)
        self.assertIn('@app.post("/chat/stream", dependencies=[RequireAppOps, RateLimitAiChat])', main_src)
        self.assertIn('@app.post("/chat", dependencies=[RequireAppOps, RateLimitAiChat])', main_src)
        self.assertIn('@app.post("/research/run", dependencies=[RequireAppOps, RateLimitAiResearch])', main_src)
        self.assertIn('@app.post("/mobile/companion/disconnect", dependencies=[RateLimitMobileDisconnect])', main_src)
        self.assertNotIn("BaseHTTPMiddleware", main_src)


class TestPhase24ServerSideDeviceRevocation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="nexora_p24_revoke_")
        self.db_path = Path(self.tmp_dir.name) / "nexora_mobile.db"
        init_db(self.db_path)
        init_mobile_companion_schema(self.db_path)
        reset_mobile_rate_limiters()
        self.hook_calls: list[tuple[str, str]] = []
        self._hook = lambda dev_id, reason: self.hook_calls.append((dev_id, reason))
        register_device_revocation_hook(self._hook)

    def tearDown(self) -> None:
        if self._hook in _DEVICE_REVOCATION_HOOKS:
            _DEVICE_REVOCATION_HOOKS.remove(self._hook)
        reset_mobile_rate_limiters()
        self.tmp_dir.cleanup()

    def _pair_device(self, device_name: str = "Pixel 9 Pro") -> dict[str, str]:
        origin = "https://desktop.nexora.local:8000"
        create_req = _make_request(
            path="/mobile/pairing/challenges",
            headers={"Origin": origin, "Host": "desktop.nexora.local:8000"},
        )
        challenge = create_pairing_challenge(
            request=create_req,
            actor_token_id="nxr_primary_1",
            server_origin=origin,
            custom_db_path=self.db_path,
        )
        claim_req = _make_request(
            path="/mobile/pairing/claim",
            headers={"Host": "desktop.nexora.local:8000"},
        )
        claim = claim_pairing_challenge(
            request=claim_req,
            challenge_id=challenge["challenge_id"],
            pairing_token=challenge["pairing_token"],
            device_name=device_name,
            platform="android",
            server_origin=origin,
            custom_db_path=self.db_path,
        )
        decide_pairing_challenge(
            challenge_id=challenge["challenge_id"],
            decision="approve",
            actor_token_id="nxr_primary_1",
            custom_db_path=self.db_path,
        )
        redeem_req = _make_request(
            path="/mobile/pairing/redeem",
            headers={"Host": "desktop.nexora.local:8000"},
        )
        redeemed = redeem_pairing_challenge(
            request=redeem_req,
            challenge_id=challenge["challenge_id"],
            pairing_token=challenge["pairing_token"],
            claim_secret=claim["claim_secret"],
            server_origin=origin,
            custom_db_path=self.db_path,
        )
        return {
            "device_id": redeemed["device_id"],
            "device_credential": redeemed["device_credential"],
        }

    def test_authenticated_disconnect_revokes_idempotently_and_blocks_reuse(self) -> None:
        paired = self._pair_device("Pixel 9 Pro")
        device_id = paired["device_id"]
        credential = paired["device_credential"]

        # Active credential authenticates cleanly before revocation
        status_req = _make_request(
            path="/mobile/companion/status",
            method="GET",
            headers={"Authorization": f"Bearer {credential}"},
        )
        principal = verify_paired_device_request(status_req, custom_db_path=self.db_path)
        self.assertEqual(principal.device_id, device_id)

        # First disconnect succeeds and revokes device on server
        disc_req = _make_request(
            path="/mobile/companion/disconnect",
            method="POST",
            headers={"Authorization": f"Bearer {credential}"},
        )
        res1 = disconnect_paired_device_by_request(disc_req, custom_db_path=self.db_path)
        self.assertTrue(res1["disconnected"])
        self.assertTrue(res1["revoked"])
        self.assertFalse(res1["already_revoked"])
        self.assertEqual(res1["device_id"], device_id)
        self.assertEqual(res1["device"]["status"], "revoked")
        self.assertNotIn(credential, json.dumps(res1))
        self.assertEqual(len(self.hook_calls), 1)
        first_revoked_at = res1["revoked_at"]

        # Revoked credential MUST be rejected on normal companion endpoints
        with self.assertRaises(PairingHTTPException) as ctx:
            verify_paired_device_request(status_req, custom_db_path=self.db_path)
        self.assertEqual(ctx.exception.status_code, 401)

        # Repeated disconnect with exact same owning credential is idempotent (HTTP 200 equivalent)
        res2 = disconnect_paired_device_by_request(disc_req, custom_db_path=self.db_path)
        self.assertTrue(res2["disconnected"])
        self.assertTrue(res2["revoked"])
        self.assertTrue(res2["already_revoked"])
        self.assertEqual(res2["revoked_at"], first_revoked_at)
        self.assertEqual(len(self.hook_calls), 1)  # Hook does not fire redundantly

        # Verify raw credential never leaked into audit logs
        audits = list_security_audit_events(limit=50, custom_db_path=self.db_path)
        self.assertNotIn(credential, json.dumps(audits))

    def test_unauthorized_and_forged_disconnect_attempts_rejected(self) -> None:
        paired = self._pair_device("Galaxy S25")
        device_id = paired["device_id"]
        credential = paired["device_credential"]

        # 1. Missing credential -> 401
        with self.assertRaises(PairingHTTPException) as ctx_missing:
            disconnect_paired_device_by_request(
                _make_request(path="/mobile/companion/disconnect"),
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_missing.exception.status_code, 401)

        # 2. Forged secret for real device_id -> 401 (does NOT revoke device)
        forged_cred = f"nxr_dev_{device_id}.forged_wrong_secret_xyz"
        with self.assertRaises(PairingHTTPException) as ctx_forged:
            disconnect_paired_device_by_request(
                _make_request(
                    path="/mobile/companion/disconnect",
                    headers={"Authorization": f"Bearer {forged_cred}"},
                ),
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_forged.exception.status_code, 401)

        # Verify legitimate device is STILL active after forged attempt
        principal = verify_paired_device_request(
            _make_request(
                path="/mobile/companion/status",
                method="GET",
                headers={"Authorization": f"Bearer {credential}"},
            ),
            custom_db_path=self.db_path,
        )
        self.assertEqual(principal.device_id, device_id)

        # 3. Untrusted cross-origin request -> 403
        with self.assertRaises(PairingHTTPException) as ctx_origin:
            disconnect_paired_device_by_request(
                _make_request(
                    path="/mobile/companion/disconnect",
                    headers={
                        "Authorization": f"Bearer {credential}",
                        "Origin": "https://evil.attacker.example",
                    },
                ),
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_origin.exception.status_code, 403)

        # 4. Rotated-away old credential -> 401 on disconnect
        rotated = rotate_paired_device_credential(
            device_id,
            actor_token_id="nxr_primary_1",
            custom_db_path=self.db_path,
        )
        with self.assertRaises(PairingHTTPException) as ctx_old:
            disconnect_paired_device_by_request(
                _make_request(
                    path="/mobile/companion/disconnect",
                    headers={"Authorization": f"Bearer {credential}"},
                ),
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx_old.exception.status_code, 401)

        # New rotated credential CAN disconnect cleanly
        ok_res = disconnect_paired_device_by_request(
            _make_request(
                path="/mobile/companion/disconnect",
                headers={"Authorization": f"Bearer {rotated['device_credential']}"},
            ),
            custom_db_path=self.db_path,
        )
        self.assertTrue(ok_res["revoked"])
        self.assertFalse(ok_res["already_revoked"])

    def test_repairing_works_cleanly_after_revocation(self) -> None:
        first = self._pair_device("Pixel First")
        disconnect_paired_device_by_request(
            _make_request(
                path="/mobile/companion/disconnect",
                headers={"Authorization": f"Bearer {first['device_credential']}"},
            ),
            custom_db_path=self.db_path,
        )

        # Re-pair as a fresh device credential
        second = self._pair_device("Pixel Re-Paired")
        self.assertNotEqual(first["device_id"], second["device_id"])

        # New credential authenticates; old credential remains rejected
        principal = verify_paired_device_request(
            _make_request(
                path="/mobile/companion/status",
                method="GET",
                headers={"Authorization": f"Bearer {second['device_credential']}"},
            ),
            custom_db_path=self.db_path,
        )
        self.assertEqual(principal.device_id, second["device_id"])

        with self.assertRaises(PairingHTTPException) as ctx:
            verify_paired_device_request(
                _make_request(
                    path="/mobile/companion/status",
                    method="GET",
                    headers={"Authorization": f"Bearer {first['device_credential']}"},
                ),
                custom_db_path=self.db_path,
            )
        self.assertEqual(ctx.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
