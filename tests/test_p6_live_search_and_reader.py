"""Automated unit tests for Phase 6.1 Live Web Search, SSRF Web Reader, and Research Mode.
"""

from __future__ import annotations

import unittest
from pathlib import Path
import tempfile
import os
import socket
from unittest.mock import patch

try:
    from backend.app.web_reader import is_safe_external_url, read_webpage_content, SSRFBlockedError
    from backend.app.agent_tools import APPROVED_TOOLS, validate_tool_call, execute_registered_tool, UnconfiguredWebSearchProvider
except ImportError:
    from app.web_reader import is_safe_external_url, read_webpage_content, SSRFBlockedError
    from app.agent_tools import APPROVED_TOOLS, validate_tool_call, execute_registered_tool, UnconfiguredWebSearchProvider


class TestPhase61LiveSearchAndReader(unittest.TestCase):
    def test_01_ssrf_protection_blocks_localhost_and_private_ips(self):
        """Ensure SSRF protection blocks local network, loopback, and cloud metadata URLs."""
        unsafe_urls = [
            "http://localhost/admin",
            "http://127.0.0.1:8080/",
            "http://0.0.0.0/",
            "http://[::1]/",
            "http://10.0.0.1/metadata",
            "http://192.168.1.1/config",
            "http://169.254.169.254/latest/meta-data/",
            "http://metadata.google.internal/",
            "ftp://example.com/file",
            "file:///etc/passwd",
        ]
        for url in unsafe_urls:
            self.assertFalse(
                is_safe_external_url(url),
                f"URL should have been blocked by SSRF protection: {url}"
            )

    def test_02_safe_external_url_validation(self):
        """Ensure legitimate public HTTP/HTTPS URLs pass validation."""
        safe_urls = [
            "https://example.com/",
            "http://example.org/path?q=test",
            "https://www.python.org/doc/",
        ]
        # Keep this unit test deterministic and independent of public DNS/network access.
        # Production validation still performs real DNS resolution and fails closed when
        # resolution is unavailable; this test supplies a known public address instead.
        public_ip = "93.184.216.34"
        addr_info = (socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, 0))
        with patch.object(socket, "gethostbyname", return_value=public_ip), \
             patch.object(socket, "getaddrinfo", return_value=[addr_info]):
            for url in safe_urls:
                self.assertTrue(
                    is_safe_external_url(url),
                    f"Valid public URL was incorrectly blocked: {url}"
                )

    def test_03_search_web_tool_is_allowlisted(self):
        """Verify search_web tool is present in the allowlisted tool registry."""
        self.assertIn("search_web", APPROVED_TOOLS)
        tool_def = APPROVED_TOOLS["search_web"]
        self.assertEqual(tool_def.permission_boundary, "external_untrusted_web_read")

    def test_04_read_web_page_tool_is_allowlisted(self):
        """Verify read_web_page tool is present in the allowlisted tool registry."""
        self.assertIn("read_web_page", APPROVED_TOOLS)
        tool_def = APPROVED_TOOLS["read_web_page"]
        self.assertEqual(tool_def.permission_boundary, "external_untrusted_web_read")

    def test_05_unconfigured_search_provider_returns_graceful_unavailable(self):
        """Ensure unconfigured search provider returns clean status without crashing."""
        provider = UnconfiguredWebSearchProvider()
        res = provider.search("Latest Python 3.13 release notes", max_results=3)
        self.assertEqual(res["status"], "unavailable")
        self.assertFalse(res["live_search_performed"])
        self.assertEqual(res["results"], [])

    def test_06_ssrf_blocked_read_raises_or_returns_error(self):
        """Verify attempting to read a blocked private IP raises SSRFBlockedError."""
        with self.assertRaises(SSRFBlockedError):
            read_webpage_content("http://127.0.0.1/secret")


if __name__ == "__main__":
    unittest.main()
