"""Phase 43 regression tests for production throttling and strict origin allowlists."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from backend.app.security.config import get_allowed_origins, is_origin_allowed
from backend.app.security.rate_limit import is_rate_limiting_enabled


class Phase43SecurityPolicyTests(unittest.TestCase):
    def test_hardcoded_remote_cloud_origins_are_not_trusted(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALLOWED_ORIGINS": "https://nexora.example",
                "APP_URL": "",
                "NEXORA_ENV": "production",
            },
            clear=False,
        ):
            origins = get_allowed_origins()
            self.assertIn("https://nexora.example", origins)
            self.assertNotIn(
                "https://ais-dev-wjte4i5fase7izy4ciapln-378684240832.asia-southeast1.run.app",
                origins,
            )
            self.assertNotIn(
                "https://ais-pre-wjte4i5fase7izy4ciapln-378684240832.asia-southeast1.run.app",
                origins,
            )
            self.assertTrue(is_origin_allowed("https://nexora.example"))
            self.assertFalse(is_origin_allowed("https://attacker.example"))

    def test_rate_limiting_cannot_be_disabled_in_production(self) -> None:
        with patch.dict(
            os.environ,
            {"NEXORA_ENV": "production", "NEXORA_RATE_LIMIT_ENABLED": "false"},
            clear=False,
        ):
            self.assertTrue(is_rate_limiting_enabled())

    def test_development_can_explicitly_disable_rate_limiting(self) -> None:
        with patch.dict(
            os.environ,
            {"NEXORA_ENV": "development", "NEXORA_RATE_LIMIT_ENABLED": "false"},
            clear=False,
        ):
            self.assertFalse(is_rate_limiting_enabled())


if __name__ == "__main__":
    unittest.main()
