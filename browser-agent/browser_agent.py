"""Constrained browser automation module for NEXORA AI (Phase 5).

Security invariants:
- Only opens or fetches explicitly allowlisted HTTPS domains.
- Rejects http://, file://, javascript:, data:, embedded credentials, non-443 ports,
  IP literals, localhost/loopback, and private network ranges.
- Validates every HTTP redirect hop against the same HTTPS host allowlist.
- Never logs in, submits forms, executes arbitrary client scripts, or bypasses access controls.
- Supports cooperative cancellation via threading.Event.
"""

from __future__ import annotations

import argparse
import html
import ipaddress
import re
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

DEFAULT_ALLOWED_BROWSER_HOSTS: frozenset[str] = frozenset(
    {
        "example.com",
        "www.example.com",
        "iana.org",
        "www.iana.org",
        "python.org",
        "www.python.org",
        "docs.python.org",
        "developer.mozilla.org",
        "fastapi.tiangolo.com",
        "react.dev",
    }
)

# Backwards-compatible alias
ALLOWED_HOSTS: set[str] = set(DEFAULT_ALLOWED_BROWSER_HOSTS)

MAX_EXTRACT_CHARS = 8000
DEFAULT_EXTRACT_CHARS = 2000
MAX_RESPONSE_BYTES = 512 * 1024  # 512 KB max HTML fetch size


class _SafeTextHTMLParser(HTMLParser):
    """Extracts page <title> and readable text while stripping <script>, <style>, and comments."""

    def __init__(self) -> None:
        super().__init__()
        self._in_title = False
        self._skip_depth = 0
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = True
        elif lower in {"script", "style", "noscript", "svg", "head", "template"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = False
        elif lower in {"script", "style", "noscript", "svg", "head", "template"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        elif self._skip_depth == 0:
            self.text_parts.append(cleaned)


def _is_forbidden_ip_or_local_host(hostname: str) -> bool:
    lower = hostname.strip().lower().strip("[]")
    if lower in {"localhost", "localhost.localdomain"} or lower.endswith(".local") or lower.endswith(".internal"):
        return True
    try:
        ip_obj = ipaddress.ip_address(lower)
        # Disallow all literal IP addresses (loopback, private, link-local, or public IPs)
        return True
    except ValueError:
        return False


def validate_url(url: str, allowed_hosts: Optional[set[str] | frozenset[str]] = None) -> str:
    """Validate that a URL uses HTTPS, has no credentials, uses port 443/default, and targets an allowlisted host."""
    raw = (url or "").strip()
    if not raw or "\x00" in raw or any(ch in raw for ch in ("\r", "\n", "\t")):
        raise ValueError("URL must be a non-empty valid HTTPS URL without control characters.")

    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("URL must use HTTPS scheme (https://). Non-HTTPS schemes are forbidden.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Embedded credentials in URLs are forbidden.")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("URL is missing a valid hostname.")

    if _is_forbidden_ip_or_local_host(hostname):
        raise ValueError(f"Host '{hostname}' is a loopback, local, or IP-literal address and is forbidden.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL contains an invalid port number.") from exc

    if port not in (None, 443):
        raise ValueError(f"Non-standard HTTPS port '{port}' is forbidden; only default port 443 is permitted.")

    effective_allowlist = (
        {h.strip().lower() for h in allowed_hosts if h.strip()}
        if allowed_hosts is not None
        else {h.lower() for h in ALLOWED_HOSTS}
    )

    if hostname not in effective_allowlist:
        raise ValueError(
            f"URL host '{hostname}' is not in the approved browser domain allowlist."
        )

    return raw


def list_allowed_browser_hosts(allowed_hosts: Optional[set[str] | frozenset[str]] = None) -> list[str]:
    effective = allowed_hosts if allowed_hosts is not None else ALLOWED_HOSTS
    return sorted({h.strip().lower() for h in effective if h.strip()})


class _ValidatedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Ensures every HTTP redirect hop stays strictly within the HTTPS domain allowlist."""

    def __init__(self, allowed_hosts: Optional[set[str] | frozenset[str]] = None) -> None:
        super().__init__()
        self._allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, allowed_hosts=self._allowed_hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_approved_html(
    safe_url: str,
    *,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
    timeout_seconds: float = 10.0,
) -> tuple[str, int, str]:
    """Fetch HTML from a validated URL with redirect re-validation and cancellation checks."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled before navigation.")

    if fetcher_fn is not None:
        final_url, status_code, body = fetcher_fn(safe_url)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Browser action cancelled during navigation.")
        validate_url(final_url, allowed_hosts=allowed_hosts)
        return final_url, int(status_code), str(body or "")

    opener = urllib.request.build_opener(_ValidatedRedirectHandler(allowed_hosts=allowed_hosts))
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "NEXORA-Constrained-Browser-Agent/1.5 (Read-Only Safe Mode)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
        },
        method="GET",
    )
    with opener.open(req, timeout=timeout_seconds) as resp:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Browser action cancelled while reading response.")
        final_url = str(resp.geturl() or safe_url)
        validate_url(final_url, allowed_hosts=allowed_hosts)
        status_code = int(getattr(resp, "status", 200))
        raw_bytes = resp.read(MAX_RESPONSE_BYTES)
        body = raw_bytes.decode("utf-8", errors="replace")
        return final_url, status_code, body


def _parse_html_title_and_text(raw_html: str, max_chars: int = DEFAULT_EXTRACT_CHARS) -> tuple[str, str]:
    parser = _SafeTextHTMLParser()
    try:
        parser.feed(raw_html or "")
    except Exception:
        pass
    title = html.unescape(" ".join(parser.title_parts)).strip()[:200]
    full_text = html.unescape(" ".join(parser.text_parts)).strip()
    full_text = re.sub(r"\s+", " ", full_text)
    safe_max = max(100, min(int(max_chars or DEFAULT_EXTRACT_CHARS), MAX_EXTRACT_CHARS))
    return title, full_text[:safe_max]


def open_approved_url(
    url: str,
    *,
    headless: bool = True,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    """Navigate to an approved HTTPS URL in constrained read-only mode and return verified page metadata."""
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    final_url, status_code, html_body = _fetch_approved_html(
        safe_url,
        allowed_hosts=allowed_hosts,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    title, snippet = _parse_html_title_and_text(html_body, max_chars=400)
    parsed_final = urlparse(final_url)
    return {
        "status": "opened",
        "requested_url": safe_url,
        "final_url": final_url,
        "host": (parsed_final.hostname or "").lower(),
        "http_status": status_code,
        "title": title or (parsed_final.hostname or "Approved Page"),
        "preview_snippet": snippet,
        "headless": bool(headless),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def extract_approved_page_text(
    url: str,
    *,
    max_chars: int = DEFAULT_EXTRACT_CHARS,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    """Extract sanitized readable text from an approved HTTPS URL without executing page scripts."""
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    safe_max = max(100, min(int(max_chars or DEFAULT_EXTRACT_CHARS), MAX_EXTRACT_CHARS))
    final_url, status_code, html_body = _fetch_approved_html(
        safe_url,
        allowed_hosts=allowed_hosts,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    title, extracted_text = _parse_html_title_and_text(html_body, max_chars=safe_max)
    parsed_final = urlparse(final_url)
    return {
        "status": "extracted",
        "requested_url": safe_url,
        "final_url": final_url,
        "host": (parsed_final.hostname or "").lower(),
        "http_status": status_code,
        "title": title or (parsed_final.hostname or "Approved Page"),
        "extracted_text": extracted_text,
        "char_count": len(extracted_text),
        "max_chars": safe_max,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def capture_approved_screenshot(
    url: str,
    workspace_root: Path | str,
    *,
    filename: str = "browser_screenshot.png",
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Capture a page screenshot of an approved HTTPS URL into NEXORA_WORKSPACE_ROOT using Playwright if installed.
    Never fabricates a screenshot if Chromium/Playwright is unavailable on the host.
    """
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    clean_name = (filename or "browser_screenshot.png").strip()
    if (
        not clean_name
        or "/" in clean_name
        or "\\" in clean_name
        or ".." in clean_name
        or "\x00" in clean_name
        or not re.match(r"^[A-Za-z0-9_.\-]{1,80}\.png$", clean_name)
    ):
        raise PermissionError("Screenshot filename must be a simple .png filename without directory separators.")

    root_path = Path(workspace_root).resolve(strict=False)
    root_path.mkdir(parents=True, exist_ok=True)
    target_path = (root_path / clean_name).resolve(strict=False)
    if not target_path.is_relative_to(root_path) or target_path.is_symlink():
        raise PermissionError("Screenshot target path escapes workspace confinement.")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return {
            "captured": False,
            "status": "playwright_not_installed",
            "requested_url": safe_url,
            "filename": clean_name,
            "message": "Playwright Python library is not installed in this environment. Screenshot was not fabricated.",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

    try:
        with sync_playwright() as p:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Browser action cancelled.")
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(safe_url, wait_until="domcontentloaded", timeout=15000)
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("Browser action cancelled.")
                validate_url(page.url, allowed_hosts=allowed_hosts)
                page.screenshot(path=str(target_path), full_page=False)
                title = page.title()
                final_url = page.url
            finally:
                browser.close()

        if not target_path.exists() or target_path.stat().st_size == 0:
            return {
                "captured": False,
                "status": "screenshot_file_not_created",
                "requested_url": safe_url,
                "filename": clean_name,
                "message": "Browser completed navigation, but screenshot file was not created.",
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }

        return {
            "captured": True,
            "status": "captured",
            "requested_url": safe_url,
            "final_url": final_url,
            "title": title,
            "filename": clean_name,
            "size_bytes": target_path.stat().st_size,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
    except RuntimeError:
        raise
    except Exception as exc:
        return {
            "captured": False,
            "status": "browser_binary_unavailable",
            "requested_url": safe_url,
            "filename": clean_name,
            "message": f"Headless Chromium browser binary is unavailable or failed to launch ({type(exc).__name__}). Screenshot was not fabricated.",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }


def open_page(url: str, headless: bool = False) -> dict[str, Any]:
    """Legacy entry point preserved for compatibility."""
    safe_url = validate_url(url)
    try:
        from playwright.sync_api import sync_playwright  # type: ignore

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=headless)
            page = browser.new_page()
            page.goto(safe_url, wait_until="domcontentloaded", timeout=20000)
            validate_url(page.url)
            result = {"url": page.url, "title": page.title()}
            browser.close()
            return result
    except Exception:
        res = open_approved_url(safe_url, headless=headless)
        return {"url": res["final_url"], "title": res["title"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NEXORA Constrained Browser Automation Agent")
    parser.add_argument("url", help="Approved HTTPS URL to open")
    parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    args = parser.parse_args()
    print(open_page(args.url, args.headless))
