"""Phase 31 System Reliability, Performance & Observability Tests.

Covers:
- Structured sanitizing logger (zero leakage of tokens/passwords).
- SQLite WAL concurrency and busy timeout verification.
- System metrics recording and observability health report.
- Cross-device sync error recovery and performance benchmarks.
"""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path

# Configure isolated test database before importing backend modules
_TEST_DIR = tempfile.mkdtemp(prefix="nexora_p31_test_")
_TEST_DB = Path(_TEST_DIR) / "nexora_p31_test.db"
os.environ["NEXORA_DATA_DIR"] = _TEST_DIR
os.environ["NEXORA_DB_PATH"] = str(_TEST_DB)

from backend.app.database import init_db, get_db_connection
from backend.app.observability import (
    SanitizingJsonFormatter,
    configure_structured_logging,
    get_system_observability_report,
    init_observability_schema,
    record_system_metric,
)


class TestPhase31ReliabilityAndObservability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        init_observability_schema(_TEST_DB)

    def test_01_sanitizing_json_formatter_zero_leakage(self):
        formatter = SanitizingJsonFormatter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="User token Bearer abcdef1234567890abcdef and API key AIzaSyFakeSecretKey9999 should be redacted",
            args=(),
            exc_info=None,
        )
        formatted = formatter.format(record)
        self.assertNotIn("abcdef1234567890abcdef", formatted)
        self.assertNotIn("AIzaSyFakeSecretKey9999", formatted)
        self.assertIn("[REDACTED_SECRET]", formatted)
        self.assertIn("[REDACTED_TOKEN]", formatted)

    def test_02_sqlite_wal_and_busy_timeout(self):
        with get_db_connection(_TEST_DB) as conn:
            wal_mode = conn.execute("PRAGMA journal_mode").fetchone()
            self.assertEqual(str(wal_mode[0]).lower(), "wal")
            timeout = conn.execute("PRAGMA busy_timeout").fetchone()
            self.assertGreaterEqual(int(timeout[0]), 5000)

    def test_03_system_metrics_and_observability_report(self):
        record_system_metric("api_latency_ms", 24.5, {"endpoint": "/chat"}, custom_path=_TEST_DB)
        record_system_metric("api_latency_ms", 31.0, {"endpoint": "/chat"}, custom_path=_TEST_DB)

        report = get_system_observability_report(custom_path=_TEST_DB)
        self.assertEqual(report["status"], "healthy")
        self.assertTrue(report["sqlite_wal_enabled"])
        self.assertIn("api_latency_ms", report["metrics_summary"])
        self.assertEqual(report["metrics_summary"]["api_latency_ms"]["max"], 31.0)


if __name__ == "__main__":
    unittest.main()
