"""Safe Webpage Content Reader with SSRF Protection for NEXORA AI (Phase 6.1).
Strictly validates URLs, blocks private networks/localhost and cloud metadata endpoints,
enforces request timeouts, caps response sizes, strips scripts/styles, and extracts readable text.
"""

from __future__ import annotations

import html
import ipaddress
import logging
import socket
import re
from typing import Any, Optional
from urllib.parse import urlparse
import urllib.request

logger = logging.getLogger("nexora.web_reader")

MAX_WEB_BYTES = 512 * 1024  # 512 KB
DEFAULT_TIMEOUT_SECONDS = 5.0


class SSRFBlockedError(ValueError):
    """Raised when a URL targets localhost, private IP ranges, or cloud metadata endpoints."""


def _is_ip_blocked(ip_str: str) -> bool:
    """Return True if an IPv4 or IPv6 address is private, loopback, link-local, reserved, or metadata."""
    clean_ip = ip_str.strip().strip("[]").split("%")[0]
    ip_obj = ipaddress.ip_address(clean_ip)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def is_safe_external_url(url_str: str) -> bool:
    """Validate URL schema and prevent SSRF attacks against IPv4 and IPv6 private/local networks."""
    try:
        parsed = urlparse(url_str)
        if parsed.scheme not in {"http", "https"}:
            return False
        hostname = parsed.hostname
        if not hostname:
            return False

        lower_host = hostname.lower().strip("[]")
        if lower_host in {
            "localhost",
            "127.0.0.1",
            "0.0.0.0",
            "::1",
            "::",
            "internal",
            "metadata.google.internal",
            "169.254.169.254",
        }:
            return False

        # If hostname is a literal IP address, validate it directly
        try:
            if _is_ip_blocked(lower_host):
                return False
        except ValueError:
            pass

        # Resolve IPv4 and IPv6 records to check for private or loopback ranges
        resolved_ips: set[str] = set()
        try:
            ip4 = socket.gethostbyname(hostname)
            if ip4:
                resolved_ips.add(ip4)
        except Exception:
            pass

        try:
            addr_infos = socket.getaddrinfo(hostname, None)
            for info in addr_infos:
                sockaddr = info[4]
                if sockaddr and isinstance(sockaddr[0], str):
                    resolved_ips.add(sockaddr[0])
        except Exception:
            pass

        if not resolved_ips:
            return False

        for ip_candidate in resolved_ips:
            if _is_ip_blocked(ip_candidate):
                return False

        return True
    except Exception:
        return False


MAX_REDIRECTS = 3


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every HTTP redirect destination against SSRF rules and caps redirect depth."""

    def __init__(self) -> None:
        super().__init__()
        self._redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._redirect_count += 1
        if self._redirect_count > MAX_REDIRECTS:
            raise SSRFBlockedError(f"Maximum redirect depth ({MAX_REDIRECTS}) exceeded for URL '{newurl}'.")
        if not is_safe_external_url(newurl):
            raise SSRFBlockedError(
                f"Redirect target '{newurl}' is blocked due to security restrictions (SSRF redirect protection)."
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_webpage_content(url_str: str, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Safely fetch and extract readable text from an external HTTP/HTTPS URL."""
    if not is_safe_external_url(url_str):
        raise SSRFBlockedError(f"URL '{url_str}' is blocked due to security restrictions (SSRF protection).")

    req = urllib.request.Request(
        url_str,
        headers={"User-Agent": "NEXORA-AI-Research-Agent/1.0 (+https://nexora.local)"},
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())

    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            final_url = resp.geturl() or url_str
            if not is_safe_external_url(final_url):
                raise SSRFBlockedError(
                    f"Final URL '{final_url}' is blocked due to security restrictions (SSRF protection)."
                )
            content_type = resp.headers.get("Content-Type", "")
            if "text/html" not in content_type.lower() and "text/plain" not in content_type.lower() and "application/json" not in content_type.lower():
                return {
                    "status": "unsupported_content_type",
                    "url": url_str,
                    "content_type": content_type,
                    "text": "",
                }

            raw_bytes = resp.read(MAX_WEB_BYTES)
            html_text = raw_bytes.decode("utf-8", errors="ignore")
    except SSRFBlockedError:
        raise
    except Exception as exc:
        if isinstance(getattr(exc, "reason", None), SSRFBlockedError):
            raise exc.reason
        logger.warning("Failed to fetch URL %s: %s", url_str, exc)
        return {
            "status": "error",
            "url": url_str,
            "error": str(exc),
            "text": "",
        }

    cleaned = re.sub(r"(?is)<script.*?>.*?</script>", "", html_text)
    cleaned = re.sub(r"(?is)<style.*?>.*?</style>", "", cleaned)
    cleaned = re.sub(r"(?is)<nav.*?>.*?</nav>", "", cleaned)
    cleaned = re.sub(r"(?is)<footer.*?>.*?</footer>", "", cleaned)

    title_match = re.search(r"(?is)<title>(.*?)</title>", cleaned)
    page_title = html.unescape(title_match.group(1).strip()) if title_match else "Web Page"

    text_only = re.sub(r"<[^>]+>", " ", cleaned)
    text_only = html.unescape(text_only)
    normalized_text = " ".join(text_only.split())
    if len(normalized_text) > 4000:
        normalized_text = normalized_text[:4000] + "…"

    parsed_url = urlparse(url_str)
    domain = parsed_url.netloc

    return {
        "status": "ok",
        "url": url_str,
        "domain": domain,
        "title": page_title[:150],
        "text": normalized_text,
    }
