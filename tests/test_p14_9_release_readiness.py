import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from backend.app.database import get_db_connection, resolve_db_path
from backend.app.logging_config import resolve_log_dir
import backend.app.network_discovery as network_discovery
import backend.run_production as run_production


class TestPhase149ReleaseReadiness(unittest.TestCase):
    def test_resolve_db_path_honors_nexora_data_dir_and_explicit_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"NEXORA_DATA_DIR": tmpdir}, clear=False):
                os.environ.pop("NEXORA_DB_PATH", None)
                resolved = resolve_db_path()
                self.assertEqual(resolved, Path(tmpdir) / "database" / "nexora.db")
                conn = get_db_connection()
                conn.close()
                self.assertTrue(resolved.parent.exists())

            explicit_db = Path(tmpdir) / "custom" / "override.db"
            with patch.dict(
                os.environ,
                {"NEXORA_DATA_DIR": tmpdir, "NEXORA_DB_PATH": str(explicit_db)},
                clear=False,
            ):
                resolved_override = resolve_db_path()
                self.assertEqual(resolved_override, explicit_db)
                conn = get_db_connection()
                conn.close()
                self.assertTrue(resolved_override.parent.exists())

    def test_resolve_log_dir_honors_nexora_data_dir_and_explicit_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"NEXORA_DATA_DIR": tmpdir}, clear=False):
                os.environ.pop("NEXORA_LOG_DIR", None)
                resolved = resolve_log_dir()
                self.assertEqual(resolved.resolve(), (Path(tmpdir) / "logs").resolve())

            explicit_logs = Path(tmpdir) / "custom_logs"
            with patch.dict(
                os.environ,
                {"NEXORA_DATA_DIR": tmpdir, "NEXORA_LOG_DIR": str(explicit_logs)},
                clear=False,
            ):
                resolved_override = resolve_log_dir()
                self.assertEqual(resolved_override.resolve(), explicit_logs.resolve())

    def test_mdns_advertiser_blocks_desktop_agent_port_8765_and_missing_certs(self):
        with patch.object(network_discovery, "Zeroconf", MagicMock()), patch.object(
            network_discovery, "ServiceInfo", MagicMock()
        ):
            with patch.dict(
                os.environ,
                {
                    "NEXORA_ALLOW_LAN_BIND": "true",
                },
                clear=False,
            ):
                self.assertFalse(network_discovery.start_mdns_advertisement(port=8765))

            with patch.dict(
                os.environ,
                {
                    "NEXORA_ALLOW_LAN_BIND": "true",
                    "NEXORA_SSL_CERTFILE": "/nonexistent/cert.pem",
                    "NEXORA_SSL_KEYFILE": "/nonexistent/key.pem",
                },
                clear=False,
            ):
                self.assertFalse(network_discovery.start_mdns_advertisement(port=8000))

    def test_run_production_rejects_lan_bind_without_valid_tls_certificates(self):
        with patch.dict(
            os.environ,
            {
                "NEXORA_HOST": "0.0.0.0",
                "NEXORA_ALLOW_LAN_BIND": "true",
                "NEXORA_SSL_CERTFILE": "",
                "NEXORA_SSL_KEYFILE": "",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                run_production.resolve_bind_address()
            self.assertIn("Refusing to bind to LAN host without TLS certificates", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
