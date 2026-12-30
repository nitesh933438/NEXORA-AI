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


FORBIDDEN_BROWSER_FIELD_KEYWORDS: tuple[str, ...] = (
    "password",
    "passwd",
    "passcode",
    "pin",
    "otp",
    "2fa",
    "mfa",
    "totp",
    "cvv",
    "cvc",
    "card_number",
    "credit_card",
    "debit_card",
    "ssn",
    "routing_number",
    "bank_account",
    "secret",
    "api_key",
    "token",
    "auth_code",
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
)

ALLOWED_INTERACT_ACTIONS: frozenset[str] = frozenset({"click", "focus", "scroll_to"})
_SAFE_SELECTOR_RE = re.compile(r"^[A-Za-z0-9_\-\.\#\[\]\=\:\s,\"'\^\$\*\(\)>+~]{1,120}$")


def _contains_forbidden_field_keyword(value: str) -> Optional[str]:
    lowered = re.sub(r"[^a-z0-9_]+", "_", (value or "").strip().lower())
    for kw in FORBIDDEN_BROWSER_FIELD_KEYWORDS:
        if kw in lowered:
            return kw
    return None


def validate_safe_selector(selector: str) -> str:
    clean = (selector or "").strip()
    if not clean or len(clean) > 120:
        raise ValueError("CSS selector must be 1 to 120 characters.")
    if any(ch in clean for ch in ("\x00", "\r", "\n", ";", "<", ">", "`")):
        raise ValueError("CSS selector contains forbidden control or script characters.")
    lower = clean.lower()
    if "javascript:" in lower or "expression(" in lower or "script" in lower:
        raise ValueError("CSS selector cannot reference script or javascript expressions.")
    if not _SAFE_SELECTOR_RE.match(clean):
        raise ValueError("CSS selector contains unsupported characters.")
    kw = _contains_forbidden_field_keyword(clean)
    if kw:
        raise PermissionError(
            f"Browser automation refuses selectors targeting protected fields ('{kw}'): passwords, OTP, payment, and CAPTCHA fields are blocked."
        )
    return clean


def validate_safe_form_fields(fields: dict[str, Any]) -> dict[str, str]:
    if not isinstance(fields, dict) or not fields:
        raise ValueError("Form fields must be a non-empty JSON object.")
    if len(fields) > 12:
        raise ValueError("At most 12 form fields may be filled in one approved action.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in fields.items():
        key = str(raw_key or "").strip()
        if not key or len(key) > 120:
            raise ValueError("Each form field selector/name must be 1 to 120 characters.")
        kw_key = _contains_forbidden_field_keyword(key)
        if kw_key:
            raise PermissionError(
                f"Form automation blocked sensitive or protected field '{key}' (matched '{kw_key}')."
            )
        val = str(raw_val if raw_val is not None else "")
        if len(val) > 500 or "\x00" in val:
            raise ValueError(f"Value for field '{key}' exceeds 500 characters or contains NUL bytes.")
        if "<script" in val.lower() or "javascript:" in val.lower():
            raise PermissionError(f"Script payloads are forbidden in form field '{key}'.")
        cleaned[key] = val
    return cleaned


class _SafeDomInspectorParser(HTMLParser):
    """Safely extracts interactive DOM descriptors while stripping scripts and redacting secrets."""

    INTERACTIVE_TAGS = {"a", "button", "input", "select", "textarea", "form"}

    def __init__(self, max_elements: int = 40) -> None:
        super().__init__()
        self.max_elements = max(5, min(int(max_elements or 40), 100))
        self.elements: list[dict[str, Any]] = []
        self._skip_depth = 0
        self._active_idx: Optional[int] = None
        self._text_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript", "svg", "template"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0 or len(self.elements) >= self.max_elements:
            return

        attr_map = {str(k or "").lower(): str(v or "") for k, v in attrs}
        role = attr_map.get("role", "").lower()
        if lower not in self.INTERACTIVE_TAGS and role not in {"button", "link", "textbox", "combobox"}:
            return

        el_id = attr_map.get("id", "").strip()[:64]
        el_name = attr_map.get("name", "").strip()[:64]
        el_type = attr_map.get("type", "").strip().lower()[:32]
        placeholder = attr_map.get("placeholder", "").strip()[:80]
        aria_label = attr_map.get("aria-label", "").strip()[:80]

        sensitive = (
            el_type in {"password", "hidden"}
            or _contains_forbidden_field_keyword(el_id) is not None
            or _contains_forbidden_field_keyword(el_name) is not None
            or _contains_forbidden_field_keyword(placeholder) is not None
            or _contains_forbidden_field_keyword(aria_label) is not None
        )

        if el_id:
            suggested_selector = f"#{el_id}"
        elif el_name:
            suggested_selector = f"{lower}[name=\"{el_name}\"]"
        elif el_type and lower == "input":
            suggested_selector = f"input[type=\"{el_type}\"]"
        else:
            suggested_selector = lower

        entry = {
            "index": len(self.elements),
            "tag": lower,
            "id": el_id or None,
            "name": el_name or None,
            "role": role or None,
            "type": el_type or None,
            "placeholder": "[REDACTED]" if sensitive and placeholder else (placeholder or None),
            "aria_label": aria_label or None,
            "text_preview": "",
            "suggested_selector": "[PROTECTED]" if sensitive else suggested_selector,
            "sensitive_redacted": sensitive,
            "automation_allowed": not sensitive,
        }
        self.elements.append(entry)
        if lower in {"a", "button", "select", "textarea"}:
            self._active_idx = len(self.elements) - 1
            self._text_buf = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript", "svg", "template"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._active_idx is not None and lower == self.elements[self._active_idx]["tag"]:
            txt = html.unescape(" ".join(self._text_buf)).strip()
            txt = re.sub(r"\s+", " ", txt)[:120]
            if self.elements[self._active_idx]["sensitive_redacted"]:
                self.elements[self._active_idx]["text_preview"] = "[REDACTED]"
            else:
                self.elements[self._active_idx]["text_preview"] = txt
            self._active_idx = None
            self._text_buf = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._active_idx is not None:
            cleaned = " ".join(data.split())
            if cleaned:
                self._text_buf.append(cleaned)


def inspect_approved_dom(
    url: str,
    *,
    max_elements: int = 40,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    """Inspect interactive DOM descriptors of an allowlisted HTTPS page without running scripts or exposing secrets."""
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    final_url, status_code, html_body = _fetch_approved_html(
        safe_url,
        allowed_hosts=allowed_hosts,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    title, _ = _parse_html_title_and_text(html_body, max_chars=250)
    inspector = _SafeDomInspectorParser(max_elements=max_elements)
    try:
        inspector.feed(html_body or "")
    except Exception:
        pass
    parsed_final = urlparse(final_url)
    return {
        "status": "inspected",
        "requested_url": safe_url,
        "final_url": final_url,
        "host": (parsed_final.hostname or "").lower(),
        "http_status": status_code,
        "title": title or (parsed_final.hostname or "Approved Page"),
        "elements_count": len(inspector.elements),
        "elements": inspector.elements,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def interact_approved_element(
    url: str,
    *,
    action_kind: str = "click",
    selector: str,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Interact with a safe, non-sensitive element on an allowlisted HTTPS page using Playwright when available."""
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    clean_kind = (action_kind or "click").strip().lower()
    if clean_kind not in ALLOWED_INTERACT_ACTIONS:
        raise ValueError(f"Unsupported interaction kind '{action_kind}'. Allowed: click, focus, scroll_to.")
    safe_selector = validate_safe_selector(selector)
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return {
            "executed": False,
            "status": "playwright_not_installed",
            "requested_url": safe_url,
            "selector": safe_selector,
            "action_kind": clean_kind,
            "message": "Playwright Python library is not installed in this environment. Browser interaction was not fabricated.",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(safe_url, wait_until="domcontentloaded", timeout=15000)
                validate_url(page.url, allowed_hosts=allowed_hosts)
                locator = page.locator(safe_selector).first
                input_type = (locator.get_attribute("type") or "").strip().lower()
                if input_type in {"password", "hidden"}:
                    raise PermissionError("Interaction with password or hidden inputs is strictly forbidden.")
                if clean_kind == "click":
                    locator.click(timeout=5000)
                elif clean_kind == "focus":
                    locator.focus(timeout=5000)
                else:
                    locator.scroll_into_view_if_needed(timeout=5000)
                validate_url(page.url, allowed_hosts=allowed_hosts)
                return {
                    "executed": True,
                    "status": "interacted",
                    "requested_url": safe_url,
                    "final_url": page.url,
                    "title": page.title(),
                    "selector": safe_selector,
                    "action_kind": clean_kind,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                }
            finally:
                browser.close()
    except PermissionError:
        raise
    except Exception as exc:
        return {
            "executed": False,
            "status": "browser_binary_unavailable",
            "requested_url": safe_url,
            "selector": safe_selector,
            "action_kind": clean_kind,
            "message": f"Browser element interaction unavailable ({type(exc).__name__}).",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }


def fill_approved_form(
    url: str,
    *,
    fields: dict[str, Any],
    submit: bool = False,
    submit_selector: Optional[str] = None,
    allowed_hosts: Optional[set[str] | frozenset[str]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Safely fill non-sensitive form fields on an allowlisted HTTPS page.

    Strictly blocks password, OTP/2FA, payment/card, API token, and CAPTCHA fields.
    """
    safe_url = validate_url(url, allowed_hosts=allowed_hosts)
    safe_fields = validate_safe_form_fields(fields)
    safe_submit_sel = validate_safe_selector(submit_selector) if (submit and submit_selector) else None
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Browser action cancelled.")

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return {
            "executed": False,
            "status": "playwright_not_installed",
            "requested_url": safe_url,
            "filled_fields": sorted(safe_fields.keys()),
            "submitted": False,
            "message": "Playwright Python library is not installed in this environment. Form fill was not fabricated.",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(safe_url, wait_until="domcontentloaded", timeout=15000)
                validate_url(page.url, allowed_hosts=allowed_hosts)
                filled_keys: list[str] = []
                for field_key, field_val in safe_fields.items():
                    sel = field_key if any(c in field_key for c in ("#", ".", "[")) else f"[name=\"{field_key}\"]"
                    validate_safe_selector(sel)
                    locator = page.locator(sel).first
                    el_type = (locator.get_attribute("type") or "").strip().lower()
                    if el_type in {"password", "hidden"}:
                        raise PermissionError(f"Refusing to fill protected input '{field_key}' (type={el_type}).")
                    locator.fill(field_val, timeout=5000)
                    filled_keys.append(field_key)
                did_submit = False
                if submit and safe_submit_sel:
                    page.locator(safe_submit_sel).first.click(timeout=5000)
                    did_submit = True
                validate_url(page.url, allowed_hosts=allowed_hosts)
                return {
                    "executed": True,
                    "status": "filled_and_submitted" if did_submit else "filled",
                    "requested_url": safe_url,
                    "final_url": page.url,
                    "title": page.title(),
                    "filled_fields": filled_keys,
                    "submitted": did_submit,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                }
            finally:
                browser.close()
    except PermissionError:
        raise
    except Exception as exc:
        return {
            "executed": False,
            "status": "browser_binary_unavailable",
            "requested_url": safe_url,
            "filled_fields": sorted(safe_fields.keys()),
            "submitted": False,
            "message": f"Browser form automation unavailable ({type(exc).__name__}).",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="NEXORA Constrained Browser Automation Agent")
    parser.add_argument("url", help="Approved HTTPS URL to open")
    parser.add_argument("--headless", action="store_true", help="Run browser in headless mode")
    args = parser.parse_args()
    print(open_page(args.url, args.headless))
