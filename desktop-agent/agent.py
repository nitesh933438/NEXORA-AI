"""NEXORA local Windows agent & secure loopback HTTP bridge (Phase 4.2 & Phase 5).

Safety defaults:
- Runs locally in the current user's session.
- CLI mode defaults to dry-run unless --execute is explicitly supplied.
- HTTP bridge mode (--serve) binds EXCLUSIVELY to loopback (127.0.0.1).
- Authenticates every request with a high-entropy Bearer token via hmac.compare_digest.
- Rejects cross-origin browser requests, oversized payloads, and rate-limit violations.
- Supports predefined read-only telemetry (system_info, list_processes,
  list_installed_applications, agent_status) and Phase 5 permission-gated operations:
  * Explicit allowlisted application launching (no arbitrary paths, PowerShell, cmd.exe, or shell chaining)
  * Confined workspace file operations inside NEXORA_WORKSPACE_ROOT (no traversal, symlinks, device paths, or deletion)
  * Constrained HTTPS allowlisted browser workflows
"""

from __future__ import annotations

import argparse
import collections
import hmac
import http.server
import importlib.util
import json
import logging
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import unquote, urlparse

import hashlib
import math

logger = logging.getLogger("nexora.desktop_agent")

AGENT_VERSION = "1.7.0"
DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 8765
MAX_BRIDGE_REQUEST_BYTES = 8192
DEFAULT_RATE_LIMIT_REQUESTS = 30
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
REPLAY_WINDOW_SECONDS = 60.0
MAX_PROCESS_RESULTS = 50
MAX_APP_RESULTS = 40

DEFAULT_MAX_WORKSPACE_FILE_BYTES = 64 * 1024  # 64 KB text read/write cap
MAX_WORKSPACE_LIST_RESULTS = 200

READ_ONLY_ACTIONS = {
    "system_info",
    "list_processes",
    "list_installed_applications",
    "agent_status",
    "list_open_windows",
}

PHASE5_AGENT_ACTIONS = {
    "list_allowlisted_apps",
    "launch_allowlisted_app",
    "focus_allowlisted_app_window",
    "send_desktop_notification",
    "workspace_list_files",
    "workspace_read_file",
    "workspace_create_file",
    "workspace_write_file",
    "browser_list_allowed_hosts",
    "browser_open_url",
    "browser_extract_text",
    "browser_capture_screenshot",
    "browser_inspect_dom",
    "browser_interact_element",
    "browser_fill_form",
}

ALLOWED_ACTIONS = READ_ONLY_ACTIONS | PHASE5_AGENT_ACTIONS

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Sensitive substrings/patterns that must never appear in agent outputs
_SENSITIVE_OUTPUT_RE = re.compile(
    r"(?:AIza[0-9A-Za-z\-_]{35}|sk-[a-zA-Z0-9]{20,}|ghp_[a-zA-Z0-9]{30,}|"
    r"Bearer\s+[A-Za-z0-9\-._~+/]+=*|password\s*[:=]\s*\S+|api[_-]?key\s*[:=]\s*\S+)",
    re.IGNORECASE,
)
_WINDOWS_USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\/\s\"']+", re.IGNORECASE)
_UNIX_USER_PATH_RE = re.compile(r"/(?:home|Users)/[^/\s\"']+", re.IGNORECASE)
_SAFE_FILTER_RE = re.compile(r"^[A-Za-z0-9_.\-\s]{0,60}$")
_SAFE_APP_ID_RE = re.compile(r"^[a-z0-9_]{2,48}$")
_SHELL_CHAINING_RE = re.compile(r"[;&|`$><\r\n\x00]|\$\(|\|\||&&")

_AGENT_START_MONOTONIC = time.monotonic()

# =====================================================================
# SECTION 2: EXPLICIT APPLICATION LAUNCH ALLOWLIST
# =====================================================================

FORBIDDEN_EXECUTABLES_AND_SHELLS: frozenset[str] = frozenset(
    {
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "cmd",
        "cmd.exe",
        "bash",
        "sh",
        "zsh",
        "fish",
        "dash",
        "ksh",
        "csh",
        "wscript",
        "wscript.exe",
        "cscript",
        "cscript.exe",
        "mshta",
        "mshta.exe",
        "regedit",
        "regedit.exe",
        "rundll32",
        "rundll32.exe",
        "regsvr32",
        "regsvr32.exe",
        "certutil",
        "certutil.exe",
        "bitsadmin",
        "bitsadmin.exe",
    }
)

ALLOWLISTED_APPLICATIONS: dict[str, dict[str, Any]] = {
    "notepad": {
        "app_id": "notepad",
        "display_name": "Windows Notepad",
        "description": "Standard Windows plain-text editor (notepad.exe).",
        "windows_executables": [r"C:\Windows\System32\notepad.exe", "notepad.exe"],
        "posix_executables": [],
        "fixed_args": [],
    },
    "calculator": {
        "app_id": "calculator",
        "display_name": "Windows Calculator",
        "description": "Standard Windows Calculator desktop app (calc.exe).",
        "windows_executables": [r"C:\Windows\System32\calc.exe", "calc.exe"],
        "posix_executables": [],
        "fixed_args": [],
    },
    "mspaint": {
        "app_id": "mspaint",
        "display_name": "Microsoft Paint",
        "description": "Standard Windows Paint utility (mspaint.exe).",
        "windows_executables": [r"C:\Windows\System32\mspaint.exe", "mspaint.exe"],
        "posix_executables": [],
        "fixed_args": [],
    },
    "vscode": {
        "app_id": "vscode",
        "display_name": "Visual Studio Code",
        "description": "Visual Studio Code editor.",
        "windows_executables": ["Code.exe", "code.cmd"],
        "posix_executables": ["code"],
        "fixed_args": [],
    },
    "chrome": {
        "app_id": "chrome",
        "display_name": "Google Chrome",
        "description": "Google Chrome desktop web browser.",
        "windows_executables": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            "chrome.exe",
        ],
        "posix_executables": ["google-chrome", "chromium-browser", "chromium"],
        "fixed_args": [],
    },
    "msedge": {
        "app_id": "msedge",
        "display_name": "Microsoft Edge",
        "description": "Microsoft Edge desktop web browser.",
        "windows_executables": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "msedge.exe",
        ],
        "posix_executables": ["microsoft-edge"],
        "fixed_args": [],
    },
    "python_version_check": {
        "app_id": "python_version_check",
        "display_name": "Python Runtime Diagnostic",
        "description": "Cross-platform read-only Python runtime version check (python -V).",
        "windows_executables": ["python.exe", "py.exe"],
        "posix_executables": ["python3", "python"],
        "fixed_args": ["-V"],
    },
}

# =====================================================================
# SECTION 3: WORKSPACE PATH & FILE CONFINEMENT CONSTANTS
# =====================================================================

BLOCKED_AGENT_EXTENSIONS = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".ps1",
        ".psm1",
        ".vbs",
        ".vbe",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".msi",
        ".scr",
        ".hta",
        ".cpl",
        ".jar",
        ".dll",
        ".sys",
        ".reg",
        ".sh",
        ".py",
        ".pyc",
        ".so",
        ".bin",
        ".com",
    }
)

ALLOWED_WORKSPACE_FILE_EXTENSIONS = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".log",
    }
)

WINDOWS_RESERVED_DEVICE_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

FORBIDDEN_SYSTEM_ROOTS = frozenset(
    {
        "/",
        "/etc",
        "/bin",
        "/sbin",
        "/usr",
        "/var",
        "/proc",
        "/sys",
        "/dev",
        "/root",
        "c:\\",
        "c:\\windows",
        "c:\\windows\\system32",
        "c:\\program files",
        "c:\\program files (x86)",
    }
)


def _load_browser_agent_module():
    """Dynamically load browser-agent/browser_agent.py."""
    browser_agent_path = Path(__file__).resolve().parent.parent / "browser-agent" / "browser_agent.py"
    spec = importlib.util.spec_from_file_location("nexora_browser_agent", browser_agent_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load browser-agent/browser_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def validate_loopback_host(host: str) -> str:
    """Ensure the agent bridge binds exclusively to loopback (127.0.0.1).
    Never allows 0.0.0.0, wildcard, or LAN IP binding.
    """
    clean = (host or "").strip().lower()
    if clean not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Security violation: Desktop Agent Bridge must bind exclusively to loopback "
            f"(127.0.0.1), got '{host}'."
        )
    return "127.0.0.1" if clean == "localhost" else clean


def redact_sensitive_text(text: str) -> str:
    """Strip personal user home directory paths and credential patterns from string values."""
    if not text:
        return ""
    cleaned = _SENSITIVE_OUTPUT_RE.sub("[REDACTED_SECRET]", str(text))
    cleaned = _WINDOWS_USER_PATH_RE.sub(r"C:\\Users\\[REDACTED_USER]", cleaned)
    cleaned = _UNIX_USER_PATH_RE.sub("/home/[REDACTED_USER]", cleaned)
    try:
        home_str = str(Path.home())
        if home_str and len(home_str) > 3 and home_str in cleaned:
            cleaned = cleaned.replace(home_str, "[REDACTED_HOME]")
    except Exception:
        pass
    return cleaned


def sanitize_output_structure(obj: Any) -> Any:
    """Recursively sanitize dictionaries and lists to guarantee zero path or secret leakage."""
    if isinstance(obj, str):
        return redact_sensitive_text(obj)
    if isinstance(obj, dict):
        return {str(k): sanitize_output_structure(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_output_structure(item) for item in obj]
    return obj


def system_info() -> dict[str, Any]:
    """Read-only Windows/Host system summary without personal paths, usernames, or env vars."""
    result: dict[str, Any] = {
        "os_family": platform.system(),
        "os_release": platform.release(),
        "platform": redact_sensitive_text(platform.platform()),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "agent_version": AGENT_VERSION,
        "read_only_mode": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        usage = shutil.disk_usage(Path.cwd())
        result["disk_summary"] = {
            "total_gb": round(usage.total / (1024 ** 3), 2),
            "free_gb": round(usage.free / (1024 ** 3), 2),
            "used_percent": round(((usage.total - usage.free) / usage.total) * 100, 1)
            if usage.total
            else 0.0,
        }
    except Exception:
        result["disk_summary"] = "unavailable"

    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        result.update(
            {
                "cpu_percent": psutil.cpu_percent(interval=0.1),
                "memory_percent": round(vm.percent, 1),
                "memory_total_gb": round(vm.total / (1024 ** 3), 2),
                "memory_available_gb": round(vm.available / (1024 ** 3), 2),
            }
        )
    except ImportError:
        result["note"] = "Install desktop-agent requirements (psutil) for live CPU and RAM percentages."
    return sanitize_output_structure(result)


def list_processes(limit: int = 25, name_filter: str = "") -> dict[str, Any]:
    """Read-only process listing.
    Strictly omits command-line arguments, environment variables, usernames, and file paths.
    """
    safe_limit = max(1, min(int(limit or 25), MAX_PROCESS_RESULTS))
    clean_filter = (name_filter or "").strip()
    if clean_filter and not _SAFE_FILTER_RE.match(clean_filter):
        raise ValueError("Invalid process name_filter: only alphanumeric characters, dots, hyphens, and spaces are allowed.")
    lower_filter = clean_filter.lower()

    try:
        import psutil  # type: ignore
    except ImportError:
        return {
            "processes": [],
            "count": 0,
            "limit": safe_limit,
            "note": "Install desktop-agent/requirements.txt (psutil) to list processes.",
        }

    rows: list[dict[str, Any]] = []
    # Only request pid, name, status, and memory_info — NEVER cmdline, environ, username, or exe
    for proc in psutil.process_iter(["pid", "name", "status", "memory_info"]):
        try:
            info = proc.info
            proc_name = redact_sensitive_text(str(info.get("name") or "unknown"))
            # Strip any accidental directory prefix from process name
            proc_name = proc_name.replace("\\", "/").split("/")[-1]
            if lower_filter and lower_filter not in proc_name.lower():
                continue
            mem_info = info.get("memory_info")
            rss_mb = round(getattr(mem_info, "rss", 0) / (1024 * 1024), 1) if mem_info else None
            entry: dict[str, Any] = {
                "pid": int(info.get("pid") or 0),
                "name": proc_name[:80],
                "status": str(info.get("status") or "running")[:24],
            }
            if rss_mb is not None:
                entry["memory_mb"] = rss_mb
            rows.append(entry)
            if len(rows) >= safe_limit:
                break
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    return sanitize_output_structure(
        {
            "processes": rows,
            "count": len(rows),
            "limit": safe_limit,
            "filter": clean_filter or None,
            "omitted_fields": ["cmdline", "environ", "username", "cwd", "exe_path"],
        }
    )


def list_installed_applications(limit: int = 20, name_filter: str = "") -> dict[str, Any]:
    """Read-only installed application summary (names and versions only, never personal paths)."""
    safe_limit = max(1, min(int(limit or 20), MAX_APP_RESULTS))
    clean_filter = (name_filter or "").strip()
    if clean_filter and not _SAFE_FILTER_RE.match(clean_filter):
        raise ValueError("Invalid application name_filter: only alphanumeric characters, dots, hyphens, and spaces are allowed.")
    lower_filter = clean_filter.lower()

    apps: list[dict[str, str]] = []
    seen_names: set[str] = set()

    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore

            uninstall_paths = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            ]
            for hive, subkey_path in uninstall_paths:
                try:
                    with winreg.OpenKey(hive, subkey_path, 0, winreg.KEY_READ) as root_key:
                        num_subkeys = winreg.QueryInfoKey(root_key)[0]
                        for i in range(num_subkeys):
                            if len(apps) >= safe_limit:
                                break
                            try:
                                sub_name = winreg.EnumKey(root_key, i)
                                with winreg.OpenKey(root_key, sub_name, 0, winreg.KEY_READ) as app_key:
                                    display_name, _ = winreg.QueryValueEx(app_key, "DisplayName")
                                    clean_name = redact_sensitive_text(str(display_name or "").strip())
                                    if not clean_name or clean_name.lower() in seen_names:
                                        continue
                                    if lower_filter and lower_filter not in clean_name.lower():
                                        continue
                                    try:
                                        version_val, _ = winreg.QueryValueEx(app_key, "DisplayVersion")
                                        clean_ver = redact_sensitive_text(str(version_val or "").strip())[:40]
                                    except OSError:
                                        clean_ver = "unknown"
                                    seen_names.add(clean_name.lower())
                                    apps.append({"name": clean_name[:100], "version": clean_ver})
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass
    else:
        # Non-Windows host fallback: check common safe runtime tools without exposing filesystem trees
        common_runtimes = ["python3", "node", "npm", "bun", "git", "sqlite3", "curl"]
        for bin_name in common_runtimes:
            if len(apps) >= safe_limit:
                break
            if lower_filter and lower_filter not in bin_name.lower():
                continue
            if shutil.which(bin_name):
                apps.append({"name": bin_name, "version": "installed"})

    return sanitize_output_structure(
        {
            "applications": apps[:safe_limit],
            "count": len(apps[:safe_limit]),
            "limit": safe_limit,
            "filter": clean_filter or None,
            "platform": platform.system(),
            "read_only_mode": True,
        }
    )


def agent_status() -> dict[str, Any]:
    """Return current Windows Local Agent health, heartbeat, and capability metadata."""
    return {
        "status": "online",
        "agent_version": AGENT_VERSION,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "bind_host": DEFAULT_BRIDGE_HOST,
        "read_only_mode": True,
        "uptime_seconds": round(time.monotonic() - _AGENT_START_MONOTONIC, 1),
        "heartbeat_utc": datetime.now(timezone.utc).isoformat(),
        "supported_actions": sorted(ALLOWED_ACTIONS),
    }


_DESKTOP_NOTIFICATION_LOG: collections.deque[dict[str, Any]] = collections.deque(maxlen=50)


def list_open_windows(limit: int = 20) -> dict[str, Any]:
    """Read-only enumeration of top-level visible window titles (sanitized, zero secrets)."""
    safe_limit = max(1, min(int(limit or 20), 50))
    windows: list[dict[str, Any]] = []
    supported = False

    if sys.platform.startswith("win"):
        try:
            import ctypes

            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            titles: list[str] = []

            def _enum_cb(hwnd, _lparam):
                if len(titles) >= safe_limit:
                    return False
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
                        user32.GetWindowTextW(hwnd, buf, len(buf))
                        title = buf.value.strip()
                        if title:
                            titles.append(title)
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
            windows = [{"title": redact_sensitive_text(t)[:120], "visible": True} for t in titles[:safe_limit]]
            supported = True
        except Exception:
            supported = False

    return sanitize_output_structure(
        {
            "windows": windows,
            "count": len(windows),
            "limit": safe_limit,
            "supported": supported,
            "platform": platform.system(),
            "message": (
                f"Enumerated {len(windows)} visible window(s)."
                if supported
                else f"Top-level window enumeration is not supported natively on {platform.system()}."
            ),
        }
    )


def focus_allowlisted_app_window(
    app_id: str,
    *,
    custom_registry: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Bring an allowlisted desktop application window to foreground without spawning shells."""
    entry = validate_app_launch_request(app_id, custom_registry=custom_registry)
    clean_id = str(entry["app_id"])
    display_name = str(entry.get("display_name") or clean_id)
    focused = False
    matched_title: Optional[str] = None

    if sys.platform.startswith("win"):
        try:
            import ctypes

            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            keywords = {clean_id.lower(), display_name.lower()}
            target_hwnd: list[int] = []

            def _find_cb(hwnd, _lparam):
                nonlocal matched_title
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
                        user32.GetWindowTextW(hwnd, buf, len(buf))
                        t = buf.value.strip()
                        t_low = t.lower()
                        if any(k in t_low for k in keywords):
                            target_hwnd.append(hwnd)
                            matched_title = t[:120]
                            return False
                return True

            user32.EnumWindows(WNDENUMPROC(_find_cb), 0)
            if target_hwnd:
                user32.ShowWindow(target_hwnd[0], 9)  # SW_RESTORE
                focused = bool(user32.SetForegroundWindow(target_hwnd[0]))
        except Exception:
            focused = False

    return sanitize_output_structure(
        {
            "app_id": clean_id,
            "display_name": display_name,
            "focused": focused,
            "matched_title": matched_title,
            "supported": sys.platform.startswith("win"),
            "platform": platform.system(),
            "message": (
                f"Focused window for '{display_name}'."
                if focused
                else f"No active visible '{display_name}' window focused on {platform.system()}."
            ),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
    )


def send_desktop_notification(
    title: str,
    message: str,
    *,
    dispatcher_fn: Optional[Callable[[str, str], bool]] = None,
) -> dict[str, Any]:
    """Validate plaintext notification and dispatch cleanly without PowerShell or shell execution."""
    clean_title = str(title or "").strip()
    clean_msg = str(message or "").strip()
    if not clean_title or len(clean_title) > 100:
        raise ValueError("Notification title must be between 1 and 100 characters.")
    if not clean_msg or len(clean_msg) > 300:
        raise ValueError("Notification message must be between 1 and 300 characters.")
    if _SHELL_CHAINING_RE.search(clean_title) or _SHELL_CHAINING_RE.search(clean_msg):
        raise ValueError("Forbidden control or shell characters detected in notification payload.")

    native_shown = False
    delivery_channel = "desktop_agent_queue"
    if dispatcher_fn is not None:
        native_shown = bool(dispatcher_fn(clean_title, clean_msg))
        delivery_channel = "custom_dispatcher"
    elif sys.platform.startswith("win"):
        try:
            import ctypes

            # Audio cue via Win32 MessageBeep without blocking dialog modal or spawning PowerShell
            ctypes.windll.user32.MessageBeep(0x00000040)
            native_shown = True
            delivery_channel = "win32_tray_cue"
        except Exception:
            native_shown = False

    entry = {
        "title": redact_sensitive_text(clean_title),
        "message": redact_sensitive_text(clean_msg),
        "dispatched": True,
        "native_cue_triggered": native_shown,
        "delivery_channel": delivery_channel,
        "platform": platform.system(),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    _DESKTOP_NOTIFICATION_LOG.append(entry)
    return sanitize_output_structure(entry)



# =====================================================================
# SECTION 2 IMPLEMENTATION: SECURE APPLICATION LAUNCHING
# =====================================================================

def _resolve_allowlisted_executable(entry: dict[str, Any]) -> Optional[str]:
    """Locate an approved executable path on the current OS without executing anything."""
    candidates: list[str] = []
    if "executables" in entry and isinstance(entry["executables"], list):
        candidates.extend(str(x) for x in entry["executables"])
    if sys.platform.startswith("win"):
        candidates.extend(str(x) for x in entry.get("windows_executables", []))
    else:
        candidates.extend(str(x) for x in entry.get("posix_executables", []))

    for candidate in candidates:
        cand_clean = candidate.strip()
        if not cand_clean:
            continue
        base_name = Path(cand_clean.replace("\\", "/")).name.lower()
        if base_name in FORBIDDEN_EXECUTABLES_AND_SHELLS:
            continue
        cand_path = Path(cand_clean)
        if cand_path.is_absolute() and cand_path.is_file():
            return str(cand_path)
        found = shutil.which(cand_clean)
        if found:
            found_base = Path(found.replace("\\", "/")).name.lower()
            if found_base not in FORBIDDEN_EXECUTABLES_AND_SHELLS:
                return found
    return None


def validate_app_launch_request(
    app_id: str,
    *,
    raw_command: Optional[str] = None,
    extra_args: Optional[list[str]] = None,
    custom_registry: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Strictly validate an application launch request against the static allowlist.
    Rejects arbitrary executable paths, PowerShell, cmd.exe, shell chaining, and user CLI args.
    """
    if raw_command is not None and str(raw_command).strip() != "":
        raise ValueError("Arbitrary executable paths and raw shell commands are forbidden.")
    if extra_args:
        raise ValueError("Custom command-line arguments are forbidden for application launches.")

    raw_id = str(app_id or "").strip()
    if not raw_id:
        raise ValueError("Application ID (app_id) is required.")

    if _SHELL_CHAINING_RE.search(raw_id):
        raise ValueError("Shell chaining, command substitution, and control characters are forbidden.")

    if "/" in raw_id or "\\" in raw_id or ":" in raw_id or ".." in raw_id or "." in raw_id:
        raise ValueError(
            "Direct file paths and executable filenames are forbidden; provide an approved app_id."
        )

    clean_id = raw_id.lower()
    if clean_id in FORBIDDEN_EXECUTABLES_AND_SHELLS:
        raise ValueError(f"Execution of shell or script interpreter '{clean_id}' is strictly forbidden.")

    if not _SAFE_APP_ID_RE.match(clean_id):
        raise ValueError(f"Invalid application ID format: '{raw_id}'.")

    registry = custom_registry if custom_registry is not None else ALLOWLISTED_APPLICATIONS
    if clean_id not in registry:
        raise ValueError(f"Application ID '{clean_id}' is not in the approved application allowlist.")

    entry = registry[clean_id]
    # Defensive check on the registry entry itself so even a misconfigured registry cannot run shells
    all_bins = (
        list(entry.get("executables", []))
        + list(entry.get("windows_executables", []))
        + list(entry.get("posix_executables", []))
    )
    for bin_item in all_bins:
        base = Path(str(bin_item).replace("\\", "/")).name.lower()
        if base in FORBIDDEN_EXECUTABLES_AND_SHELLS or _SHELL_CHAINING_RE.search(str(bin_item)):
            raise ValueError(f"Allowlist entry '{clean_id}' contains a forbidden shell executable.")

    for arg in entry.get("fixed_args", []):
        if _SHELL_CHAINING_RE.search(str(arg)):
            raise ValueError(f"Allowlist entry '{clean_id}' contains forbidden shell metacharacters in args.")

    return entry


def list_allowlisted_apps(
    custom_registry: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Return the explicit allowlist of desktop applications and their host availability."""
    registry = custom_registry if custom_registry is not None else ALLOWLISTED_APPLICATIONS
    items: list[dict[str, Any]] = []
    for app_id, entry in sorted(registry.items()):
        resolved = _resolve_allowlisted_executable(entry)
        items.append(
            {
                "app_id": app_id,
                "display_name": str(entry.get("display_name") or app_id),
                "description": str(entry.get("description") or ""),
                "available_on_host": resolved is not None,
                "platform": platform.system(),
                "requires_approval": True,
            }
        )
    return sanitize_output_structure(
        {
            "applications": items,
            "count": len(items),
            "platform": platform.system(),
        }
    )


def launch_allowlisted_app(
    app_id: str,
    *,
    raw_command: Optional[str] = None,
    extra_args: Optional[list[str]] = None,
    custom_registry: Optional[dict[str, dict[str, Any]]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """Launch an allowlisted application using subprocess.Popen(..., shell=False).
    Never claims success unless OS process creation (pid > 0) is confirmed.
    """
    entry = validate_app_launch_request(
        app_id,
        raw_command=raw_command,
        extra_args=extra_args,
        custom_registry=custom_registry,
    )
    clean_id = str(entry["app_id"])
    resolved_exe = _resolve_allowlisted_executable(entry)
    now_iso = datetime.now(timezone.utc).isoformat()

    if not resolved_exe:
        logger.warning("Allowlisted application '%s' is not available on host platform %s", clean_id, platform.system())
        return sanitize_output_structure(
            {
                "app_id": clean_id,
                "display_name": str(entry.get("display_name") or clean_id),
                "launched": False,
                "verified_process": False,
                "pid": None,
                "status": "executable_not_available_on_host",
                "platform": platform.system(),
                "message": (
                    f"Application '{entry.get('display_name', clean_id)}' is allowlisted for Windows, "
                    f"but its executable is not installed on the current {platform.system()} host."
                ),
                "timestamp_utc": now_iso,
            }
        )

    fixed_args = [str(a) for a in entry.get("fixed_args", [])]
    cmd_vector = [resolved_exe, *fixed_args]
    launcher = popen_fn if popen_fn is not None else subprocess.Popen

    try:
        proc = launcher(
            cmd_vector,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        pid = getattr(proc, "pid", None)
        if not isinstance(pid, int) or pid <= 0:
            logger.error("Application launch for '%s' did not return a valid OS PID", clean_id)
            return sanitize_output_structure(
                {
                    "app_id": clean_id,
                    "display_name": str(entry.get("display_name") or clean_id),
                    "launched": False,
                    "verified_process": False,
                    "pid": None,
                    "status": "process_creation_unconfirmed",
                    "platform": platform.system(),
                    "message": "OS process creation could not be confirmed (no valid PID returned).",
                    "timestamp_utc": now_iso,
                }
            )

        logger.info("Allowlisted application '%s' launched with PID %d", clean_id, pid)
        return sanitize_output_structure(
            {
                "app_id": clean_id,
                "display_name": str(entry.get("display_name") or clean_id),
                "launched": True,
                "verified_process": True,
                "pid": pid,
                "executable_name": Path(resolved_exe.replace("\\", "/")).name,
                "status": "launched",
                "platform": platform.system(),
                "message": f"Launched '{entry.get('display_name', clean_id)}' (PID {pid}).",
                "timestamp_utc": now_iso,
            }
        )
    except Exception as exc:
        logger.error("Failed to launch allowlisted application '%s': %s", clean_id, type(exc).__name__)
        return sanitize_output_structure(
            {
                "app_id": clean_id,
                "display_name": str(entry.get("display_name") or clean_id),
                "launched": False,
                "verified_process": False,
                "pid": None,
                "status": "launch_failed",
                "platform": platform.system(),
                "message": f"OS process launch failed ({type(exc).__name__}).",
                "timestamp_utc": now_iso,
            }
        )


# =====================================================================
# SECTION 3 IMPLEMENTATION: CONFINED WORKSPACE FILE OPERATIONS
# =====================================================================

def _has_reserved_device_segment(raw_or_decoded: str) -> bool:
    norm = raw_or_decoded.replace("\\", "/").strip()
    lower = norm.lower()
    if lower.startswith(("//./", "//?/", "/dev/", "/proc/", "/sys/")):
        return True
    if lower in {"/dev", "/proc", "/sys"}:
        return True
    for seg in norm.split("/"):
        clean_seg = seg.strip().rstrip(". ")
        if not clean_seg:
            continue
        stem = clean_seg.split(".")[0].split(":")[0].upper()
        if stem in WINDOWS_RESERVED_DEVICE_NAMES:
            return True
    return False


def validate_safe_agent_file_path(
    approved_root: Path | str,
    requested_path: str | Path,
    *,
    allow_symlinks: bool = False,
    allowed_extensions: Optional[set[str] | frozenset[str]] = None,
    max_size_bytes: int = 5 * 1024 * 1024,
) -> Path:
    """Validate a file path against an approved root directory with canonical resolution.

    - Rejects traversal sequences ('..', URL-encoded '%2e%2e'), null bytes, and absolute paths.
    - Rejects Windows reserved device names (CON, PRN, AUX, NUL, COM1..9, LPT1..9) and /dev/* paths.
    - Rejects symlink escapes across any path segment and root symlink checks.
    - Rejects executable/script extensions.
    - Enforces file size limits on existing files.
    """
    raw = str(requested_path or "").strip()
    if not raw or "\x00" in raw:
        raise PermissionError("Invalid or empty file path.")
    if os.path.isabs(raw) or raw.startswith(("/", "\\")):
        raise PermissionError("Absolute file paths are forbidden.")

    decoded = unquote(unquote(raw)).replace("\\", "/")
    if "\x00" in decoded or ":" in decoded.split("/")[0] or decoded.startswith("//"):
        raise PermissionError("Drive prefixes and UNC/device paths are forbidden.")

    if _has_reserved_device_segment(raw) or _has_reserved_device_segment(decoded):
        raise PermissionError("Reserved OS device names and special device paths are forbidden.")

    segments = [seg for seg in decoded.split("/") if seg]
    if not segments or any(seg in {".", ".."} or seg.startswith("..") for seg in segments):
        raise PermissionError("Directory traversal sequences are forbidden.")

    root_path = Path(approved_root)
    canonical_root = root_path.resolve(strict=False)
    candidate = root_path.joinpath(*segments)

    if not allow_symlinks:
        if root_path.is_symlink():
            raise PermissionError("Workspace root directory must not be a symlink.")
        curr = root_path
        for seg in segments:
            curr = curr / seg
            if curr.is_symlink():
                raise PermissionError("Symlink traversal is forbidden in agent directories.")

    canonical_target = candidate.resolve(strict=False)
    try:
        inside = canonical_target.is_relative_to(canonical_root)
    except ValueError:
        inside = False

    if not inside or canonical_target == canonical_root:
        raise PermissionError("Path escapes approved directory boundary.")

    ext = canonical_target.suffix.lower()
    if ext in BLOCKED_AGENT_EXTENSIONS:
        raise PermissionError(f"Executable or script extension '{ext}' is forbidden.")
    if allowed_extensions is not None:
        norm_allowed = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in allowed_extensions}
        if ext not in norm_allowed:
            raise PermissionError(f"File extension '{ext}' is not in the approved allowlist.")

    if canonical_target.exists() and canonical_target.is_file():
        if canonical_target.stat().st_size > max_size_bytes:
            raise PermissionError(f"File exceeds maximum allowed size ({max_size_bytes} bytes).")

    return canonical_target


def resolve_agent_workspace_root(override_root: Optional[Path | str] = None) -> Path:
    """Resolve and validate NEXORA_WORKSPACE_ROOT on the desktop agent."""
    if override_root is not None and str(override_root).strip():
        raw_root = Path(str(override_root).strip())
    else:
        env_root = (os.getenv("NEXORA_WORKSPACE_ROOT") or "").strip()
        if env_root:
            raw_root = Path(env_root)
        else:
            raw_root = Path(__file__).resolve().parent.parent / "workspace"

    if raw_root.exists() and raw_root.is_symlink():
        raise PermissionError("NEXORA_WORKSPACE_ROOT cannot be a symbolic link.")

    canonical_root = raw_root.resolve(strict=False)
    norm_str = str(canonical_root).lower().rstrip("/\\")
    if not norm_str or norm_str in FORBIDDEN_SYSTEM_ROOTS or canonical_root == canonical_root.anchor:
        raise PermissionError("NEXORA_WORKSPACE_ROOT cannot point to an OS system root directory.")

    canonical_root.mkdir(parents=True, exist_ok=True)
    return canonical_root


def workspace_list_files(
    workspace_root: Optional[Path | str] = None,
    subdirectory: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    """List approved text files confined inside NEXORA_WORKSPACE_ROOT."""
    root = resolve_agent_workspace_root(workspace_root)
    safe_limit = max(1, min(int(limit or 100), MAX_WORKSPACE_LIST_RESULTS))

    clean_sub = (subdirectory or "").strip()
    if clean_sub and clean_sub not in {".", "/"}:
        # Validate subdirectory stays inside root without symlinks
        raw_sub = unquote(unquote(clean_sub)).replace("\\", "/")
        if os.path.isabs(clean_sub) or raw_sub.startswith("/") or ":" in raw_sub or _has_reserved_device_segment(raw_sub):
            raise PermissionError("Invalid workspace subdirectory path.")
        segs = [s for s in raw_sub.split("/") if s]
        if any(s in {".", ".."} or s.startswith("..") for s in segs):
            raise PermissionError("Directory traversal sequences are forbidden.")
        curr = root
        for s in segs:
            curr = curr / s
            if curr.is_symlink():
                raise PermissionError("Symlink traversal is forbidden in workspace directories.")
        scan_dir = curr.resolve(strict=False)
        if not scan_dir.is_relative_to(root):
            raise PermissionError("Subdirectory escapes NEXORA_WORKSPACE_ROOT.")
    else:
        scan_dir = root

    if not scan_dir.exists() or not scan_dir.is_dir():
        return {
            "files": [],
            "count": 0,
            "subdirectory": clean_sub or "",
            "allowed_extensions": sorted(ALLOWED_WORKSPACE_FILE_EXTENSIONS),
            "max_file_size_bytes": DEFAULT_MAX_WORKSPACE_FILE_BYTES,
        }

    files: list[dict[str, Any]] = []
    for entry in sorted(scan_dir.rglob("*")):
        if len(files) >= safe_limit:
            break
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
            resolved_entry = entry.resolve(strict=False)
            if not resolved_entry.is_relative_to(root):
                continue
            # Ensure no intermediate parent directory is a symlink
            rel_parts = resolved_entry.relative_to(root).parts
            check_curr = root
            has_symlink_parent = False
            for part in rel_parts:
                check_curr = check_curr / part
                if check_curr.is_symlink():
                    has_symlink_parent = True
                    break
            if has_symlink_parent:
                continue

            ext = resolved_entry.suffix.lower()
            if ext not in ALLOWED_WORKSPACE_FILE_EXTENSIONS or ext in BLOCKED_AGENT_EXTENSIONS:
                continue

            stat = resolved_entry.stat()
            rel_posix = resolved_entry.relative_to(root).as_posix()
            files.append(
                {
                    "path": rel_posix,
                    "name": resolved_entry.name,
                    "extension": ext,
                    "size_bytes": int(stat.st_size),
                    "modified_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
        except OSError:
            continue

    return {
        "files": files,
        "count": len(files),
        "subdirectory": clean_sub or "",
        "allowed_extensions": sorted(ALLOWED_WORKSPACE_FILE_EXTENSIONS),
        "max_file_size_bytes": DEFAULT_MAX_WORKSPACE_FILE_BYTES,
    }


def workspace_read_file(
    relative_path: str,
    workspace_root: Optional[Path | str] = None,
    max_size_bytes: int = DEFAULT_MAX_WORKSPACE_FILE_BYTES,
) -> dict[str, Any]:
    """Read an approved UTF-8 text file confined inside NEXORA_WORKSPACE_ROOT."""
    root = resolve_agent_workspace_root(workspace_root)
    effective_max = max(256, min(int(max_size_bytes or DEFAULT_MAX_WORKSPACE_FILE_BYTES), 5 * 1024 * 1024))
    target = validate_safe_agent_file_path(
        root,
        relative_path,
        allow_symlinks=False,
        allowed_extensions=ALLOWED_WORKSPACE_FILE_EXTENSIONS,
        max_size_bytes=effective_max,
    )

    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Workspace file not found: '{relative_path}'.")

    raw_bytes = target.read_bytes()
    if len(raw_bytes) > effective_max:
        raise PermissionError(f"File exceeds maximum allowed size ({effective_max} bytes).")
    if b"\x00" in raw_bytes:
        raise PermissionError("Binary files containing null bytes cannot be read as workspace text.")

    try:
        text_content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Workspace file is not valid UTF-8 text.") from exc

    rel_posix = target.relative_to(root).as_posix()
    return {
        "path": rel_posix,
        "name": target.name,
        "size_bytes": len(raw_bytes),
        "content": text_content,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def _atomic_write_confined_text_file(
    root: Path,
    target: Path,
    content: str,
    *,
    max_size_bytes: int,
    must_not_exist: bool,
) -> dict[str, Any]:
    """Perform a safe atomic write via temporary file in the same confined directory + os.replace."""
    if not isinstance(content, str):
        raise ValueError("File content must be a UTF-8 string.")
    if "\x00" in content:
        raise ValueError("Null bytes are forbidden in workspace text files.")

    encoded = content.encode("utf-8")
    if len(encoded) > max_size_bytes:
        raise PermissionError(
            f"Content size ({len(encoded)} bytes) exceeds maximum allowed limit ({max_size_bytes} bytes)."
        )

    if must_not_exist and target.exists():
        raise FileExistsError(f"Workspace file already exists: '{target.relative_to(root).as_posix()}'.")

    # Ensure parent directories inside root exist and none are symlinks
    parent = target.parent
    rel_parent_parts = parent.relative_to(root).parts
    curr = root
    for part in rel_parent_parts:
        curr = curr / part
        if curr.is_symlink():
            raise PermissionError("Symlink directory traversal is forbidden in workspace.")
        curr.mkdir(exist_ok=True)

    if target.exists() and target.is_symlink():
        raise PermissionError("Cannot overwrite a symbolic link.")

    fd, tmp_path_str = tempfile.mkstemp(prefix=".nexora_tmp_", suffix=".tmp", dir=str(parent))
    tmp_path = Path(tmp_path_str)
    try:
        with os.fdopen(fd, "wb") as f_obj:
            f_obj.write(encoded)
            f_obj.flush()
            os.fsync(f_obj.fileno())
        if must_not_exist and target.exists():
            raise FileExistsError(f"Workspace file already exists: '{target.relative_to(root).as_posix()}'.")
        os.replace(str(tmp_path), str(target))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    rel_posix = target.relative_to(root).as_posix()
    stat = target.stat()
    return {
        "status": "created" if must_not_exist else "written",
        "path": rel_posix,
        "name": target.name,
        "size_bytes": int(stat.st_size),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def workspace_create_file(
    relative_path: str,
    content: str,
    workspace_root: Optional[Path | str] = None,
    max_size_bytes: int = DEFAULT_MAX_WORKSPACE_FILE_BYTES,
) -> dict[str, Any]:
    """Create a new text file inside NEXORA_WORKSPACE_ROOT. Fails if file already exists."""
    root = resolve_agent_workspace_root(workspace_root)
    effective_max = max(256, min(int(max_size_bytes or DEFAULT_MAX_WORKSPACE_FILE_BYTES), 5 * 1024 * 1024))
    target = validate_safe_agent_file_path(
        root,
        relative_path,
        allow_symlinks=False,
        allowed_extensions=ALLOWED_WORKSPACE_FILE_EXTENSIONS,
        max_size_bytes=effective_max,
    )
    return _atomic_write_confined_text_file(
        root,
        target,
        content,
        max_size_bytes=effective_max,
        must_not_exist=True,
    )


def workspace_write_file(
    relative_path: str,
    content: str,
    workspace_root: Optional[Path | str] = None,
    max_size_bytes: int = DEFAULT_MAX_WORKSPACE_FILE_BYTES,
) -> dict[str, Any]:
    """Create or update an approved text file inside NEXORA_WORKSPACE_ROOT using atomic replacement."""
    root = resolve_agent_workspace_root(workspace_root)
    effective_max = max(256, min(int(max_size_bytes or DEFAULT_MAX_WORKSPACE_FILE_BYTES), 5 * 1024 * 1024))
    target = validate_safe_agent_file_path(
        root,
        relative_path,
        allow_symlinks=False,
        allowed_extensions=ALLOWED_WORKSPACE_FILE_EXTENSIONS,
        max_size_bytes=effective_max,
    )
    return _atomic_write_confined_text_file(
        root,
        target,
        content,
        max_size_bytes=effective_max,
        must_not_exist=False,
    )


# =====================================================================
# SECTION 5 IMPLEMENTATION: CONSTRAINED BROWSER WORKFLOWS
# =====================================================================

def browser_list_allowed_hosts() -> dict[str, Any]:
    mod = _load_browser_agent_module()
    hosts = mod.list_allowed_browser_hosts()
    return {
        "allowed_hosts": hosts,
        "count": len(hosts),
        "scheme": "https",
    }


def browser_open_url(
    url: str,
    *,
    headless: bool = True,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    res = mod.open_approved_url(
        url,
        headless=headless,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    return sanitize_output_structure(res)


def browser_extract_text(
    url: str,
    *,
    max_chars: int = 2000,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    res = mod.extract_approved_page_text(
        url,
        max_chars=max_chars,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    return sanitize_output_structure(res)


def browser_capture_screenshot(
    url: str,
    *,
    filename: str = "browser_screenshot.png",
    workspace_root: Optional[Path | str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    root = resolve_agent_workspace_root(workspace_root)
    res = mod.capture_approved_screenshot(
        url,
        workspace_root=root,
        filename=filename,
        cancel_event=cancel_event,
    )
    return sanitize_output_structure(res)


def browser_inspect_dom(
    url: str,
    *,
    max_elements: int = 40,
    cancel_event: Optional[threading.Event] = None,
    fetcher_fn: Optional[Callable[[str], tuple[str, int, str]]] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    res = mod.inspect_approved_dom(
        url,
        max_elements=max_elements,
        cancel_event=cancel_event,
        fetcher_fn=fetcher_fn,
    )
    return sanitize_output_structure(res)


def browser_interact_element(
    url: str,
    *,
    action_kind: str = "click",
    selector: str,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    res = mod.interact_approved_element(
        url,
        action_kind=action_kind,
        selector=selector,
        cancel_event=cancel_event,
    )
    return sanitize_output_structure(res)


def browser_fill_form(
    url: str,
    *,
    fields: dict[str, Any],
    submit: bool = False,
    submit_selector: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    mod = _load_browser_agent_module()
    res = mod.fill_approved_form(
        url,
        fields=fields,
        submit=submit,
        submit_selector=submit_selector,
        cancel_event=cancel_event,
    )
    return sanitize_output_structure(res)


def run_action(
    action: str,
    execute: bool = False,
    params: Optional[dict[str, Any]] = None,
    *,
    workspace_root: Optional[Path | str] = None,
) -> dict[str, Any]:
    """Execute an allowlisted desktop agent action.
    Preserves dry-run default when execute=False.
    Explicitly rejects forbidden actions like write_file, delete_file, run_shell, execute_powershell, etc.
    """
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Action not allowed: {action}")
    if not execute:
        return {"dry_run": True, "action": action, "message": "No system action executed."}

    opts = params if isinstance(params, dict) else {}
    effective_ws_root = workspace_root if workspace_root is not None else opts.get("workspace_root")

    if action == "system_info":
        return system_info()
    if action == "list_processes":
        return list_processes(
            limit=int(opts.get("limit", 25)),
            name_filter=str(opts.get("name_filter") or ""),
        )
    if action == "list_installed_applications":
        return list_installed_applications(
            limit=int(opts.get("limit", 20)),
            name_filter=str(opts.get("name_filter") or ""),
        )
    if action == "agent_status":
        return agent_status()
    if action == "list_open_windows":
        return list_open_windows(limit=int(opts.get("limit", 20)))

    # Phase 5 & Phase 27 allowlisted operations
    if action == "list_allowlisted_apps":
        return list_allowlisted_apps()
    if action == "launch_allowlisted_app":
        return launch_allowlisted_app(
            app_id=str(opts.get("app_id") or ""),
            raw_command=opts.get("raw_command"),
            extra_args=opts.get("extra_args"),
        )
    if action == "focus_allowlisted_app_window":
        return focus_allowlisted_app_window(app_id=str(opts.get("app_id") or ""))
    if action == "send_desktop_notification":
        return send_desktop_notification(
            title=str(opts.get("title") or "NEXORA Notification"),
            message=str(opts.get("message") or ""),
        )
    if action == "workspace_list_files":
        return workspace_list_files(
            workspace_root=effective_ws_root,
            subdirectory=str(opts.get("subdirectory") or ""),
            limit=int(opts.get("limit", 100)),
        )
    if action == "workspace_read_file":
        return workspace_read_file(
            relative_path=str(opts.get("path") or opts.get("relative_path") or ""),
            workspace_root=effective_ws_root,
            max_size_bytes=int(opts.get("max_size_bytes", DEFAULT_MAX_WORKSPACE_FILE_BYTES)),
        )
    if action == "workspace_create_file":
        return workspace_create_file(
            relative_path=str(opts.get("path") or opts.get("relative_path") or ""),
            content=str(opts.get("content") if opts.get("content") is not None else ""),
            workspace_root=effective_ws_root,
            max_size_bytes=int(opts.get("max_size_bytes", DEFAULT_MAX_WORKSPACE_FILE_BYTES)),
        )
    if action == "workspace_write_file":
        return workspace_write_file(
            relative_path=str(opts.get("path") or opts.get("relative_path") or ""),
            content=str(opts.get("content") if opts.get("content") is not None else ""),
            workspace_root=effective_ws_root,
            max_size_bytes=int(opts.get("max_size_bytes", DEFAULT_MAX_WORKSPACE_FILE_BYTES)),
        )
    if action == "browser_list_allowed_hosts":
        return browser_list_allowed_hosts()
    if action == "browser_open_url":
        return browser_open_url(
            url=str(opts.get("url") or ""),
            headless=bool(opts.get("headless", True)),
        )
    if action == "browser_extract_text":
        return browser_extract_text(
            url=str(opts.get("url") or ""),
            max_chars=int(opts.get("max_chars", 2000)),
        )
    if action == "browser_capture_screenshot":
        return browser_capture_screenshot(
            url=str(opts.get("url") or ""),
            filename=str(opts.get("filename") or "browser_screenshot.png"),
            workspace_root=effective_ws_root,
        )
    if action == "browser_inspect_dom":
        return browser_inspect_dom(
            url=str(opts.get("url") or ""),
            max_elements=int(opts.get("max_elements", 40)),
        )
    if action == "browser_interact_element":
        return browser_interact_element(
            url=str(opts.get("url") or ""),
            action_kind=str(opts.get("action_kind") or "click"),
            selector=str(opts.get("selector") or ""),
        )
    if action == "browser_fill_form":
        return browser_fill_form(
            url=str(opts.get("url") or ""),
            fields=opts.get("fields") if isinstance(opts.get("fields"), dict) else {},
            submit=bool(opts.get("submit", False)),
            submit_selector=opts.get("submit_selector"),
        )

    raise ValueError("Unsupported action")


# =====================================================================
# SECTION 7: PHASE 7 SESSION-SCOPED REMOTE INPUT BRIDGE (ISOLATED FROM PHASE 5)
# =====================================================================

ALLOWED_REMOTE_MOUSE_ACTIONS: frozenset[str] = frozenset({"move", "click", "double_click", "scroll"})
ALLOWED_REMOTE_MOUSE_BUTTONS: frozenset[str] = frozenset({"left", "right", "middle"})
ALLOWED_REMOTE_KEYBOARD_ACTIONS: frozenset[str] = frozenset({"key_press", "type_text"})
ALLOWED_REMOTE_KEYS: frozenset[str] = frozenset(
    {
        "Enter",
        "Tab",
        "Escape",
        "Backspace",
        "Space",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "Home",
        "End",
        "PageUp",
        "PageDown",
    }
)
ALLOWED_REMOTE_MODIFIERS: frozenset[str] = frozenset({"shift"})
FORBIDDEN_REMOTE_MODIFIERS: frozenset[str] = frozenset(
    {"ctrl", "control", "alt", "meta", "win", "windows", "super", "cmd", "command"}
)

MAX_REMOTE_TYPE_TEXT_LEN = 32
_REMOTE_UNSAFE_TEXT_RE = re.compile(
    r"(?:\b(?:powershell|pwsh|cmd\.exe|cmd\s+/c|/bin/sh|/bin/bash|bash\s+-c|sh\s+-c|"
    r"rm\s+-rf|rmdir\s+/s|del\s+/f|sudo\s+|regedit|taskkill|shutdown\s+-[sr]|"
    r"eval\s*\(|child_process|os\.system|subprocess\.)\b|"
    r"<\s*script\b|javascript:|&&|\|\||`[^`]+`|\$\([^)]+\)|;\s*(?:rm|del|curl|wget|bash|sh|python|powershell)\b)",
    re.IGNORECASE,
)
_REMOTE_SENSITIVE_TEXT_RE = re.compile(
    r"(?:\b(?:password|passcode|api[_-]?key|secret[_-]?key|access[_-]?token|session[_-]?token)\s*[:=is]+\s*\S+|"
    r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|nxr_dev_[0-9A-Za-z._\-]+)\b|"
    r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}\b)",
    re.IGNORECASE,
)


def get_screen_bounds() -> dict[str, Any]:
    """Query current primary display bounds on Windows or return honest fallback metadata."""
    if sys.platform.startswith("win"):
        try:
            import ctypes

            user32 = ctypes.windll.user32
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return {"width": w, "height": h, "detected": True, "platform": "Windows"}
        except Exception:
            pass
    return {
        "width": 1920,
        "height": 1080,
        "detected": False,
        "platform": platform.system(),
    }


def validate_remote_mouse_event(
    event: dict[str, Any],
    *,
    screen_width: int,
    screen_height: int,
) -> dict[str, Any]:
    """Validate remote mouse coordinates strictly against current screen bounds."""
    if not isinstance(event, dict):
        raise ValueError("Mouse event must be an object.")
    if screen_width < 320 or screen_height < 240 or screen_width > 15360 or screen_height > 8640:
        raise ValueError("Invalid screen bounds configuration.")

    action = str(event.get("action") or "").strip().lower()
    if action not in ALLOWED_REMOTE_MOUSE_ACTIONS:
        raise ValueError(f"Unsupported mouse action '{action}'. Allowed: {sorted(ALLOWED_REMOTE_MOUSE_ACTIONS)}")

    if "x_norm" in event or "y_norm" in event:
        if "x_norm" not in event or "y_norm" not in event:
            raise ValueError("Both x_norm and y_norm are required when using normalized coordinates.")
        try:
            xn = float(event["x_norm"])
            yn = float(event["y_norm"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Normalized mouse coordinates must be finite numbers.") from exc
        if not (math.isfinite(xn) and math.isfinite(yn)):
            raise ValueError("Mouse coordinates must be finite numbers.")
        if xn < 0.0 or xn > 1.0 or yn < 0.0 or yn > 1.0:
            raise ValueError("Normalized mouse coordinates must lie within [0.0, 1.0].")
        px = int(round(xn * (screen_width - 1)))
        py = int(round(yn * (screen_height - 1)))
    else:
        if "x" not in event or "y" not in event:
            raise ValueError("Mouse coordinates (x, y) or (x_norm, y_norm) are required.")
        raw_x, raw_y = event["x"], event["y"]
        if isinstance(raw_x, bool) or isinstance(raw_y, bool):
            raise ValueError("Mouse coordinates must be numeric.")
        try:
            fx = float(raw_x)
            fy = float(raw_y)
        except (TypeError, ValueError) as exc:
            raise ValueError("Mouse coordinates must be finite numbers.") from exc
        if not (math.isfinite(fx) and math.isfinite(fy)):
            raise ValueError("Mouse coordinates must be finite numbers.")
        if fx < 0 or fy < 0 or fx >= screen_width or fy >= screen_height:
            raise ValueError(
                f"Mouse coordinates ({fx}, {fy}) are outside screen bounds ({screen_width}x{screen_height})."
            )
        px = int(round(fx))
        py = int(round(fy))

    if px < 0 or px >= screen_width or py < 0 or py >= screen_height:
        raise ValueError(f"Resolved mouse pixel ({px}, {py}) exceeds screen bounds ({screen_width}x{screen_height}).")

    out: dict[str, Any] = {
        "kind": "mouse",
        "action": action,
        "x": px,
        "y": py,
        "screen_width": screen_width,
        "screen_height": screen_height,
    }

    if action in {"click", "double_click"}:
        button = str(event.get("button") or "left").strip().lower()
        if button not in ALLOWED_REMOTE_MOUSE_BUTTONS:
            raise ValueError(f"Unsupported mouse button '{button}'.")
        out["button"] = button

    if action == "scroll":
        raw_dy = event.get("delta_y", 0)
        if isinstance(raw_dy, bool):
            raise ValueError("Scroll delta_y must be an integer.")
        try:
            dy = int(raw_dy)
        except (TypeError, ValueError) as exc:
            raise ValueError("Scroll delta_y must be an integer.") from exc
        if dy < -10 or dy > 10 or dy == 0:
            raise ValueError("Scroll delta_y must be a non-zero integer between -10 and 10.")
        out["delta_y"] = dy

    return out


def validate_remote_keyboard_event(event: dict[str, Any]) -> dict[str, Any]:
    """Strictly validate remote keyboard events; block system shortcuts, shells, scripts, and secrets.

    Security & Privacy Notice:
    - OS keyboard text injection types into whichever element currently has OS focus on the PC.
    - Password fields are NOT specially protected or masked unless technical OS-level privilege isolation is active.
    - Never keylog or echo typed data back to mobile companions.
    - Remote input is disabled by default; local Emergency Stop terminates capability immediately.
    """
    if not isinstance(event, dict):
        raise ValueError("Keyboard event must be an object.")

    action = str(event.get("action") or "").strip().lower()
    if action not in ALLOWED_REMOTE_KEYBOARD_ACTIONS:
        raise ValueError(f"Unsupported keyboard action '{action}'. Allowed: {sorted(ALLOWED_REMOTE_KEYBOARD_ACTIONS)}")

    raw_mods = event.get("modifiers") or []
    if not isinstance(raw_mods, list):
        raise ValueError("Keyboard modifiers must be a list.")
    clean_mods: list[str] = []
    for m in raw_mods:
        ms = str(m).strip().lower()
        if not ms:
            continue
        if ms in FORBIDDEN_REMOTE_MODIFIERS:
            raise ValueError(
                f"System/command modifier '{ms}' is forbidden for remote mobile keyboard input."
            )
        if ms not in ALLOWED_REMOTE_MODIFIERS:
            raise ValueError(f"Unsupported keyboard modifier '{ms}'.")
        if ms not in clean_mods:
            clean_mods.append(ms)

    if action == "key_press":
        key = str(event.get("key") or "").strip()
        if key not in ALLOWED_REMOTE_KEYS:
            raise ValueError(
                f"Key '{key}' is not in the remote keyboard allowlist. Allowed: {sorted(ALLOWED_REMOTE_KEYS)}"
            )
        return {
            "kind": "keyboard",
            "action": "key_press",
            "key": key,
            "modifiers": clean_mods,
        }

    # action == "type_text"
    text = event.get("text")
    if not isinstance(text, str) or not text:
        raise ValueError("type_text requires a non-empty string.")
    if len(text) > MAX_REMOTE_TYPE_TEXT_LEN:
        raise ValueError(f"type_text exceeds maximum length of {MAX_REMOTE_TYPE_TEXT_LEN} characters per event.")
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code > 0x7E:
            raise ValueError("Control characters and non-ASCII bytes are forbidden in remote type_text events.")
    if _REMOTE_UNSAFE_TEXT_RE.search(text):
        raise ValueError("Blocked unsafe remote keyboard payload matching shell or script execution patterns.")
    if _REMOTE_SENSITIVE_TEXT_RE.search(text):
        raise ValueError("Blocked sensitive credential/secret text in remote keyboard payload.")

    return {
        "kind": "keyboard",
        "action": "type_text",
        "text": text,
        "length": len(text),
        "modifiers": clean_mods,
    }


_WIN32_VK_MAP: dict[str, int] = {
    "Enter": 0x0D,
    "Tab": 0x09,
    "Escape": 0x1B,
    "Backspace": 0x08,
    "Space": 0x20,
    "ArrowLeft": 0x25,
    "ArrowUp": 0x26,
    "ArrowRight": 0x27,
    "ArrowDown": 0x28,
    "Home": 0x24,
    "End": 0x23,
    "PageUp": 0x21,
    "PageDown": 0x22,
}


def execute_os_remote_input(
    validated_event: dict[str, Any],
    *,
    input_executor_fn: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Execute a validated mouse/keyboard event natively on Windows or honestly report unsupported platform."""
    if input_executor_fn is not None:
        return input_executor_fn(validated_event)

    if sys.platform.startswith("win"):
        try:
            import ctypes

            user32 = ctypes.windll.user32
            kind = validated_event.get("kind")
            action = validated_event.get("action")
            if kind == "mouse":
                x = int(validated_event["x"])
                y = int(validated_event["y"])
                user32.SetCursorPos(x, y)
                if action == "click" or action == "double_click":
                    btn = validated_event.get("button", "left")
                    down_up = {
                        "left": (0x0002, 0x0004),
                        "right": (0x0008, 0x0010),
                        "middle": (0x0020, 0x0040),
                    }[btn]
                    clicks = 2 if action == "double_click" else 1
                    for _ in range(clicks):
                        user32.mouse_event(down_up[0], 0, 0, 0, 0)
                        user32.mouse_event(down_up[1], 0, 0, 0, 0)
                elif action == "scroll":
                    dy = int(validated_event.get("delta_y", 0))
                    user32.mouse_event(0x0800, 0, 0, dy * 120, 0)
                return {
                    "executed": True,
                    "supported": True,
                    "status": "executed",
                    "platform": "Windows",
                }

            if kind == "keyboard":
                KEYEVENTF_KEYUP = 0x0002
                if action == "key_press":
                    vk = _WIN32_VK_MAP[validated_event["key"]]
                    use_shift = "shift" in (validated_event.get("modifiers") or [])
                    if use_shift:
                        user32.keybd_event(0x10, 0, 0, 0)
                    user32.keybd_event(vk, 0, 0, 0)
                    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
                    if use_shift:
                        user32.keybd_event(0x10, 0, KEYEVENTF_KEYUP, 0)
                    return {
                        "executed": True,
                        "supported": True,
                        "status": "executed",
                        "platform": "Windows",
                    }
                if action == "type_text":
                    for ch in validated_event["text"]:
                        vk_res = user32.VkKeyScanW(ord(ch))
                        if vk_res == -1:
                            continue
                        vk = vk_res & 0xFF
                        shift_needed = bool((vk_res >> 8) & 1)
                        if shift_needed:
                            user32.keybd_event(0x10, 0, 0, 0)
                        user32.keybd_event(vk, 0, 0, 0)
                        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
                        if shift_needed:
                            user32.keybd_event(0x10, 0, KEYEVENTF_KEYUP, 0)
                    return {
                        "executed": True,
                        "supported": True,
                        "status": "executed",
                        "platform": "Windows",
                    }
        except Exception as exc:
            return {
                "executed": False,
                "supported": False,
                "status": "os_input_failed",
                "platform": "Windows",
                "message": f"Windows SendInput failed ({type(exc).__name__}).",
            }

    return {
        "executed": False,
        "supported": False,
        "status": "unsupported_on_platform",
        "platform": platform.system(),
        "message": (
            f"Native OS mouse/keyboard injection is not supported on {platform.system()} "
            "without a dedicated desktop session helper (Wayland/X11 permissions or Windows user32)."
        ),
    }


class RemoteInputCapabilityRegistry:
    """Thread-safe session-scoped capability store on the loopback desktop agent."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._caps: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _hash_secret(secret: str) -> str:
        return hashlib.sha256(secret.encode("utf-8")).hexdigest()

    def grant(
        self,
        *,
        session_id: str,
        device_id: str,
        capability_id: str,
        capability_secret: str,
        allow_mouse: bool,
        allow_keyboard: bool,
        expires_at_epoch: float,
        screen_width: int,
        screen_height: int,
    ) -> dict[str, Any]:
        if not session_id or not device_id or not capability_id or len(capability_secret or "") < 16:
            raise ValueError("Invalid remote-input capability grant parameters.")
        if not (allow_mouse or allow_keyboard):
            raise ValueError("Capability must enable mouse or keyboard.")
        if float(expires_at_epoch) <= time.time():
            raise ValueError("Capability expiration must be in the future.")

        with self._lock:
            self._caps[session_id] = {
                "session_id": session_id,
                "device_id": device_id,
                "capability_id": capability_id,
                "secret_hash": self._hash_secret(capability_secret),
                "allow_mouse": bool(allow_mouse),
                "allow_keyboard": bool(allow_keyboard),
                "expires_at_epoch": float(expires_at_epoch),
                "screen_width": int(screen_width),
                "screen_height": int(screen_height),
                "revoked": False,
                "seen_event_ids": set(),
            }
            return {
                "session_id": session_id,
                "device_id": device_id,
                "capability_id": capability_id,
                "allow_mouse": bool(allow_mouse),
                "allow_keyboard": bool(allow_keyboard),
            }

    def revoke(self, session_id: Optional[str] = None) -> int:
        with self._lock:
            if session_id:
                rec = self._caps.pop(session_id, None)
                return 1 if rec is not None else 0
            count = len(self._caps)
            self._caps.clear()
            return count

    def validate_and_authorize(
        self,
        *,
        session_id: str,
        device_id: str,
        capability_id: str,
        capability_secret: str,
        event_id: str,
        input_event: dict[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._caps.get(session_id)
            if rec is None or rec.get("revoked"):
                raise PermissionError("No active remote-input capability for this session.")
            if time.time() > float(rec["expires_at_epoch"]):
                self._caps.pop(session_id, None)
                raise PermissionError("Remote-input session capability has expired.")
            if rec["device_id"] != device_id:
                raise PermissionError("Remote-input capability is bound to a different device_id.")
            if not hmac.compare_digest(str(rec["capability_id"]), str(capability_id or "")):
                raise PermissionError("Invalid remote-input capability_id.")
            cand_hash = self._hash_secret(str(capability_secret or ""))
            if not hmac.compare_digest(cand_hash, str(rec["secret_hash"])):
                raise PermissionError("Invalid remote-input capability secret.")
            if not event_id or event_id in rec["seen_event_ids"]:
                raise PermissionError("Duplicate or missing remote-input event_id (replay rejected).")

            kind = str((input_event or {}).get("kind") or "").strip().lower()
            if kind == "mouse":
                if not rec["allow_mouse"]:
                    raise PermissionError("Mouse input is not permitted by this session capability.")
                validated = validate_remote_mouse_event(
                    input_event,
                    screen_width=int(rec["screen_width"]),
                    screen_height=int(rec["screen_height"]),
                )
            elif kind == "keyboard":
                if not rec["allow_keyboard"]:
                    raise PermissionError("Keyboard input is not permitted by this session capability.")
                validated = validate_remote_keyboard_event(input_event)
            else:
                raise ValueError("input_event.kind must be 'mouse' or 'keyboard'.")

            rec["seen_event_ids"].add(event_id)
            if len(rec["seen_event_ids"]) > 2000:
                rec["seen_event_ids"].clear()
            return validated

    def active_count(self) -> int:
        now = time.time()
        with self._lock:
            expired = [sid for sid, rec in self._caps.items() if now > float(rec["expires_at_epoch"]) or rec.get("revoked")]
            for sid in expired:
                self._caps.pop(sid, None)
            return len(self._caps)


# =====================================================================
# SECURE LOOPBACK HTTP BRIDGE SERVER (PHASE 4.2, PHASE 5 & PHASE 7)
# =====================================================================

class BridgeRateLimiter:
    """Thread-safe sliding-window rate limiter for the loopback bridge."""

    def __init__(
        self,
        max_requests: int = DEFAULT_RATE_LIMIT_REQUESTS,
        window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
    ):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._timestamps: collections.deque[float] = collections.deque()
        self._lock = threading.Lock()

    def allow_request(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._timestamps and (now - self._timestamps[0]) > self.window_seconds:
                self._timestamps.popleft()
            if len(self._timestamps) >= self.max_requests:
                return False
            self._timestamps.append(now)
            return True


class BridgeNonceTracker:
    """Prevents replay of signed/nonce-tagged bridge requests within REPLAY_WINDOW_SECONDS."""

    def __init__(self, window_seconds: float = REPLAY_WINDOW_SECONDS):
        self.window_seconds = window_seconds
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def verify_and_record(self, nonce: Optional[str], timestamp_str: Optional[str]) -> tuple[bool, str]:
        if not nonce and not timestamp_str:
            return True, "ok"
        if not nonce or not timestamp_str:
            return False, "Both X-Nexora-Nonce and X-Nexora-Timestamp headers are required when replay protection headers are used."
        try:
            req_ts = float(timestamp_str)
        except ValueError:
            return False, "Invalid X-Nexora-Timestamp header."

        now_epoch = time.time()
        if abs(now_epoch - req_ts) > self.window_seconds:
            return False, "Bridge request timestamp is outside the permitted replay window."

        now_mono = time.monotonic()
        with self._lock:
            expired = [k for k, t in self._seen.items() if (now_mono - t) > self.window_seconds * 2]
            for k in expired:
                del self._seen[k]
            if nonce in self._seen:
                return False, "Duplicate X-Nexora-Nonce detected (replay rejected)."
            self._seen[nonce] = now_mono
        return True, "ok"


class DesktopAgentBridgeServer:
    """Loopback-only authenticated HTTP bridge for the NEXORA Windows Desktop Agent."""

    def __init__(
        self,
        auth_token: str,
        host: str = DEFAULT_BRIDGE_HOST,
        port: int = DEFAULT_BRIDGE_PORT,
        max_requests_per_window: int = DEFAULT_RATE_LIMIT_REQUESTS,
        rate_window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
        action_delay_seconds: float = 0.0,
        workspace_root: Optional[Path | str] = None,
    ):
        self.bind_host = validate_loopback_host(host)
        clean_token = (auth_token or "").strip()
        if len(clean_token) < 16:
            raise ValueError(
                "Desktop Agent Bridge requires a high-entropy authentication token of at least 16 characters."
            )
        self._auth_token = clean_token
        self.requested_port = int(port)
        self.rate_limiter = BridgeRateLimiter(max_requests_per_window, rate_window_seconds)
        self.nonce_tracker = BridgeNonceTracker()
        self.action_delay_seconds = action_delay_seconds
        self.workspace_root = workspace_root
        self.connected = True
        self.emergency_stopped = False
        self.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
        self.security_audit_events: collections.deque[dict[str, Any]] = collections.deque(maxlen=200)
        self.remote_input_capabilities = RemoteInputCapabilityRegistry()
        self.custom_input_executor_fn: Optional[Callable[[dict[str, Any]], dict[str, Any]]] = None
        self._httpd: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def record_audit_event(self, event_type: str, status: str, detail: str = "") -> None:
        """Record a security-sensitive bridge action without logging secrets or tokens."""
        self.security_audit_events.append(
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "event_type": event_type,
                "status": status,
                "detail": redact_sensitive_text(detail)[:300],
            }
        )

    @property
    def server_port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self.requested_port

    def verify_token(self, candidate: Optional[str]) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(self._auth_token, candidate.strip())

    def dispatch_rpc_request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> tuple[int, dict[str, Any]]:
        """Execute a validated bridge endpoint request cleanly for loopback HTTP or outbound WSS tunnel."""
        clean_method = (method or "GET").upper().strip()
        clean_path = (path or "").strip()
        body = payload if isinstance(payload, dict) else {}

        if clean_method == "GET":
            if clean_path in {"/heartbeat", "/health"}:
                if self.emergency_stopped:
                    return 423, {
                        "status": "emergency_stopped",
                        "error": "Desktop Agent is locked by Emergency Stop.",
                    }
                if not self.connected:
                    return 503, {
                        "status": "disconnected",
                        "error": "Desktop Agent is currently disconnected.",
                    }
                self.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                data = agent_status()
                data["last_heartbeat_utc"] = self.last_heartbeat_utc
                data["emergency_stopped"] = self.emergency_stopped
                return 200, data

            if clean_path == "/audit-log":
                return 200, {
                    "status": "ok",
                    "events": list(self.security_audit_events),
                }

            if clean_path == "/remote-input/status":
                return 200, {
                    "status": "ok",
                    "emergency_stopped": self.emergency_stopped,
                    "connected": self.connected,
                    "active_capabilities": self.remote_input_capabilities.active_count(),
                    "screen_bounds": get_screen_bounds(),
                }

            return 404, {"status": "error", "error": "Unknown agent bridge endpoint."}

        if clean_method == "POST":
            if clean_path == "/emergency-stop":
                self.emergency_stopped = True
                self.connected = False
                revoked_caps = self.remote_input_capabilities.revoke(None)
                reason = str(body.get("reason") or "Emergency stop triggered by user.")
                self.record_audit_event("emergency_stop", "locked", f"{reason} (revoked_caps={revoked_caps})")
                return 200, {
                    "status": "emergency_stopped",
                    "emergency_stopped": True,
                    "revoked_remote_capabilities": revoked_caps,
                    "message": "Windows Local Agent Emergency Stop engaged. All actions and remote input capabilities are locked.",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }

            if clean_path == "/disconnect":
                self.connected = False
                revoked_caps = self.remote_input_capabilities.revoke(None)
                self.record_audit_event("disconnect", "ok", f"Agent disconnected (revoked_caps={revoked_caps}).")
                return 200, {
                    "status": "disconnected",
                    "revoked_remote_capabilities": revoked_caps,
                    "message": "Windows Local Agent disconnected from bridge.",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }

            if clean_path == "/connect":
                self.emergency_stopped = False
                self.connected = True
                self.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                self.record_audit_event("connect", "ok", "Agent connected and armed.")
                return 200, {
                    "status": "online",
                    "message": "Windows Local Agent connected to bridge.",
                    "last_heartbeat_utc": self.last_heartbeat_utc,
                }

            if clean_path == "/execute":
                if self.emergency_stopped:
                    self.record_audit_event("execute_blocked_emergency_stop", "denied", "Emergency stop active")
                    return 423, {
                        "status": "emergency_stopped",
                        "error": "Windows Local Agent is locked by Emergency Stop. Reconnect explicitly to resume.",
                    }

                if not self.connected:
                    return 503, {
                        "status": "disconnected",
                        "error": "Windows Local Agent is disconnected. Reconnect the agent to execute read-only tools.",
                    }

                action = str(body.get("action") or "").strip()
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                execute_flag = bool(body.get("execute", True))

                if action not in ALLOWED_ACTIONS:
                    self.record_audit_event("disallowed_action_rejected", "denied", f"action={action}")
                    return 400, {
                        "status": "error",
                        "error": f"Action '{action}' is not in the desktop agent allowlist.",
                    }

                if self.action_delay_seconds > 0:
                    time.sleep(self.action_delay_seconds)

                try:
                    self.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                    result = run_action(
                        action,
                        execute=execute_flag,
                        params=params,
                        workspace_root=self.workspace_root,
                    )
                    self.record_audit_event("action_executed", "ok", f"action={action}")
                    return 200, {"status": "ok", "action": action, "data": result}
                except PermissionError as perm_err:
                    self.record_audit_event("action_permission_denied", "denied", f"action={action}: {perm_err}")
                    return 403, {"status": "error", "error": str(perm_err)}
                except FileNotFoundError as fnf_err:
                    self.record_audit_event("action_file_not_found", "denied", f"action={action}: {fnf_err}")
                    return 404, {"status": "error", "error": str(fnf_err)}
                except (ValueError, FileExistsError) as val_err:
                    self.record_audit_event("action_validation_error", "denied", f"action={action}: {val_err}")
                    return 400, {"status": "error", "error": str(val_err)}
                except Exception:
                    self.record_audit_event("action_execution_failed", "error", f"action={action}")
                    return 500, {"status": "error", "error": "Agent action execution failed."}

            if clean_path == "/remote-input/grant":
                if self.emergency_stopped:
                    return 423, {"status": "error", "error": "Desktop Agent is locked by Emergency Stop."}
                if not self.connected:
                    return 503, {"status": "error", "error": "Desktop Agent is disconnected."}
                try:
                    granted = self.remote_input_capabilities.grant(
                        session_id=str(body.get("session_id") or ""),
                        device_id=str(body.get("device_id") or ""),
                        capability_id=str(body.get("capability_id") or ""),
                        capability_secret=str(body.get("capability_secret") or ""),
                        allow_mouse=bool(body.get("allow_mouse", False)),
                        allow_keyboard=bool(body.get("allow_keyboard", False)),
                        expires_at_epoch=float(body.get("expires_at_epoch") or 0.0),
                        screen_width=int(body.get("screen_width") or 1920),
                        screen_height=int(body.get("screen_height") or 1080),
                    )
                    self.record_audit_event(
                        "remote_input_capability_granted",
                        "ok",
                        f"session_id={granted['session_id']} device_id={granted['device_id']}",
                    )
                    return 200, {"status": "ok", "data": granted}
                except Exception as exc:
                    self.record_audit_event("remote_input_grant_rejected", "denied", str(exc))
                    return 400, {"status": "error", "error": str(exc)}

            if clean_path == "/remote-input/revoke":
                sid = body.get("session_id")
                revoked_n = self.remote_input_capabilities.revoke(str(sid) if sid else None)
                self.record_audit_event(
                    "remote_input_capability_revoked",
                    "ok",
                    f"session_id={sid or 'ALL'} count={revoked_n}",
                )
                return 200, {"status": "ok", "revoked_count": revoked_n}

            if clean_path == "/remote-input/execute":
                if self.emergency_stopped:
                    self.record_audit_event("remote_input_blocked_emergency_stop", "denied", "emergency_stop")
                    return 423, {"status": "error", "error": "Desktop Agent is locked by Emergency Stop."}
                if not self.connected:
                    return 503, {"status": "error", "error": "Desktop Agent is disconnected."}
                try:
                    validated_ev = self.remote_input_capabilities.validate_and_authorize(
                        session_id=str(body.get("session_id") or ""),
                        device_id=str(body.get("device_id") or ""),
                        capability_id=str(body.get("capability_id") or ""),
                        capability_secret=str(body.get("capability_secret") or ""),
                        event_id=str(body.get("event_id") or ""),
                        input_event=body.get("input_event") if isinstance(body.get("input_event"), dict) else {},
                    )
                    exec_out = execute_os_remote_input(
                        validated_ev,
                        input_executor_fn=self.custom_input_executor_fn,
                    )
                    self.record_audit_event(
                        "remote_input_executed",
                        str(exec_out.get("status", "ok")),
                        f"session_id={body.get('session_id')} kind={validated_ev.get('kind')} action={validated_ev.get('action')}",
                    )
                    return 200, {"status": "ok", "data": exec_out}
                except PermissionError as perm_err:
                    self.record_audit_event("remote_input_denied", "denied", str(perm_err))
                    return 403, {"status": "error", "error": str(perm_err)}
                except ValueError as val_err:
                    self.record_audit_event("remote_input_invalid", "denied", str(val_err))
                    return 400, {"status": "error", "error": str(val_err)}
                except Exception:
                    self.record_audit_event("remote_input_error", "error", "execution_failed")
                    return 500, {"status": "error", "error": "Remote input execution failed."}

            return 404, {"status": "error", "error": "Unknown agent bridge endpoint."}

        return 405, {"status": "error", "error": f"Unsupported method '{clean_method}'."}

    def _build_handler(self):
        bridge = self

        class BridgeRequestHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                # Suppress default stderr logging to prevent token or header leakage
                return

            def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _validate_security_headers(self) -> bool:
                # 1. Verify client IP is strictly loopback
                client_ip = self.client_address[0] if self.client_address else ""
                if client_ip not in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}:
                    bridge.record_audit_event("non_loopback_rejected", "denied", f"ip={client_ip}")
                    self._send_json(403, {"status": "error", "error": "Non-loopback client rejected."})
                    return False

                # 2. Validate Host header to prevent DNS rebinding
                host_hdr = (self.headers.get("Host") or "").strip().lower()
                host_only = host_hdr.split(":")[0]
                if host_only not in {"127.0.0.1", "localhost", "[::1]"}:
                    bridge.record_audit_event("invalid_host_header", "denied", f"host={host_only}")
                    self._send_json(403, {"status": "error", "error": "Invalid Host header rejected."})
                    return False

                # 3. Reject cross-origin browser requests (Origin / Sec-Fetch-Site)
                origin_hdr = (self.headers.get("Origin") or "").strip()
                if origin_hdr:
                    bridge.record_audit_event("browser_origin_rejected", "denied", f"origin={origin_hdr}")
                    self._send_json(
                        403,
                        {
                            "status": "error",
                            "error": "Direct browser cross-origin requests to the local agent bridge are forbidden.",
                        },
                    )
                    return False

                sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if sec_fetch_site and sec_fetch_site not in {"none", "same-origin"}:
                    bridge.record_audit_event("sec_fetch_site_rejected", "denied", f"site={sec_fetch_site}")
                    self._send_json(
                        403,
                        {"status": "error", "error": "Cross-site browser fetch rejected."},
                    )
                    return False

                # 4. Enforce rate limit
                if not bridge.rate_limiter.allow_request():
                    bridge.record_audit_event("rate_limit_exceeded", "denied", self.path)
                    self._send_json(
                        429,
                        {"status": "error", "error": "Desktop Agent bridge rate limit exceeded."},
                    )
                    return False

                # 5. Enforce Bearer token authentication
                auth_hdr = self.headers.get("Authorization") or ""
                token_candidate = ""
                if auth_hdr.startswith("Bearer "):
                    token_candidate = auth_hdr[len("Bearer ") :].strip()
                elif self.headers.get("X-Nexora-Agent-Token"):
                    token_candidate = (self.headers.get("X-Nexora-Agent-Token") or "").strip()

                if not token_candidate:
                    bridge.record_audit_event("missing_token", "denied", self.path)
                    self._send_json(401, {"status": "error", "error": "Missing bridge authentication token."})
                    return False

                if not bridge.verify_token(token_candidate):
                    bridge.record_audit_event("invalid_token", "denied", self.path)
                    self._send_json(401, {"status": "error", "error": "Invalid bridge authentication token."})
                    return False

                # 6. Verify replay protection headers (nonce + timestamp)
                nonce = self.headers.get("X-Nexora-Nonce")
                ts_hdr = self.headers.get("X-Nexora-Timestamp")
                nonce_ok, nonce_msg = bridge.nonce_tracker.verify_and_record(nonce, ts_hdr)
                if not nonce_ok:
                    bridge.record_audit_event("replay_rejected", "denied", nonce_msg)
                    self._send_json(401, {"status": "error", "error": nonce_msg})
                    return False

                return True

            def do_GET(self) -> None:
                if not self._validate_security_headers():
                    return

                if self.path == "/heartbeat" or self.path == "/health":
                    if bridge.emergency_stopped:
                        self._send_json(
                            423,
                            {
                                "status": "emergency_stopped",
                                "error": "Desktop Agent is locked by Emergency Stop.",
                            },
                        )
                        return
                    if not bridge.connected:
                        self._send_json(
                            503,
                            {"status": "disconnected", "error": "Desktop Agent is currently disconnected."},
                        )
                        return
                    bridge.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                    data = agent_status()
                    data["last_heartbeat_utc"] = bridge.last_heartbeat_utc
                    data["emergency_stopped"] = bridge.emergency_stopped
                    self._send_json(200, data)
                    return

                if self.path == "/audit-log":
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "events": list(bridge.security_audit_events),
                        },
                    )
                    return

                if self.path == "/remote-input/status":
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "emergency_stopped": bridge.emergency_stopped,
                            "connected": bridge.connected,
                            "active_capabilities": bridge.remote_input_capabilities.active_count(),
                            "screen_bounds": get_screen_bounds(),
                        },
                    )
                    return

                self._send_json(404, {"status": "error", "error": "Unknown agent bridge endpoint."})

            def do_POST(self) -> None:
                if not self._validate_security_headers():
                    return

                content_len_str = self.headers.get("Content-Length") or "0"
                try:
                    content_len = int(content_len_str)
                except ValueError:
                    self._send_json(400, {"status": "error", "error": "Invalid Content-Length header."})
                    return

                if content_len < 0 or content_len > MAX_BRIDGE_REQUEST_BYTES:
                    self._send_json(
                        413,
                        {
                            "status": "error",
                            "error": f"Request payload exceeds maximum limit of {MAX_BRIDGE_REQUEST_BYTES} bytes.",
                        },
                    )
                    return

                raw_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
                try:
                    payload = json.loads(raw_body.decode("utf-8"))
                    if not isinstance(payload, dict):
                        raise ValueError("Payload must be a JSON object.")
                except Exception:
                    self._send_json(400, {"status": "error", "error": "Malformed JSON request payload."})
                    return

                if self.path == "/emergency-stop":
                    bridge.emergency_stopped = True
                    bridge.connected = False
                    revoked_caps = bridge.remote_input_capabilities.revoke(None)
                    reason = str(payload.get("reason") or "Emergency stop triggered by user.")
                    bridge.record_audit_event("emergency_stop", "locked", f"{reason} (revoked_caps={revoked_caps})")
                    self._send_json(
                        200,
                        {
                            "status": "emergency_stopped",
                            "emergency_stopped": True,
                            "revoked_remote_capabilities": revoked_caps,
                            "message": "Windows Local Agent Emergency Stop engaged. All actions and remote input capabilities are locked.",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    return

                if self.path == "/disconnect":
                    bridge.connected = False
                    revoked_caps = bridge.remote_input_capabilities.revoke(None)
                    bridge.record_audit_event("disconnect", "ok", f"Agent disconnected (revoked_caps={revoked_caps}).")
                    self._send_json(
                        200,
                        {
                            "status": "disconnected",
                            "revoked_remote_capabilities": revoked_caps,
                            "message": "Windows Local Agent disconnected from bridge.",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    return

                if self.path == "/connect":
                    bridge.emergency_stopped = False
                    bridge.connected = True
                    bridge.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                    bridge.record_audit_event("connect", "ok", "Agent connected and armed.")
                    self._send_json(
                        200,
                        {
                            "status": "online",
                            "message": "Windows Local Agent connected to bridge.",
                            "last_heartbeat_utc": bridge.last_heartbeat_utc,
                        },
                    )
                    return

                if self.path == "/execute":
                    if bridge.emergency_stopped:
                        bridge.record_audit_event("execute_blocked_emergency_stop", "denied", "Emergency stop active")
                        self._send_json(
                            423,
                            {
                                "status": "emergency_stopped",
                                "error": "Windows Local Agent is locked by Emergency Stop. Reconnect explicitly to resume.",
                            },
                        )
                        return

                    if not bridge.connected:
                        self._send_json(
                            503,
                            {
                                "status": "disconnected",
                                "error": "Windows Local Agent is disconnected. Reconnect the agent to execute read-only tools.",
                            },
                        )
                        return

                    action = str(payload.get("action") or "").strip()
                    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
                    execute_flag = bool(payload.get("execute", True))

                    if action not in ALLOWED_ACTIONS:
                        bridge.record_audit_event("disallowed_action_rejected", "denied", f"action={action}")
                        self._send_json(
                            400,
                            {
                                "status": "error",
                                "error": f"Action '{action}' is not in the desktop agent allowlist.",
                            },
                        )
                        return

                    if bridge.action_delay_seconds > 0:
                        time.sleep(bridge.action_delay_seconds)

                    try:
                        bridge.last_heartbeat_utc = datetime.now(timezone.utc).isoformat()
                        result = run_action(
                            action,
                            execute=execute_flag,
                            params=params,
                            workspace_root=bridge.workspace_root,
                        )
                        bridge.record_audit_event("action_executed", "ok", f"action={action}")
                        self._send_json(200, {"status": "ok", "action": action, "data": result})
                    except PermissionError as perm_err:
                        bridge.record_audit_event("action_permission_denied", "denied", f"action={action}: {perm_err}")
                        self._send_json(403, {"status": "error", "error": str(perm_err)})
                    except FileNotFoundError as fnf_err:
                        bridge.record_audit_event("action_file_not_found", "denied", f"action={action}: {fnf_err}")
                        self._send_json(404, {"status": "error", "error": str(fnf_err)})
                    except (ValueError, FileExistsError) as val_err:
                        bridge.record_audit_event("action_validation_error", "denied", f"action={action}: {val_err}")
                        self._send_json(400, {"status": "error", "error": str(val_err)})
                    except Exception:
                        bridge.record_audit_event("action_execution_failed", "error", f"action={action}")
                        self._send_json(500, {"status": "error", "error": "Agent action execution failed."})
                    return

                if self.path == "/remote-input/grant":
                    if bridge.emergency_stopped:
                        self._send_json(423, {"status": "error", "error": "Desktop Agent is locked by Emergency Stop."})
                        return
                    if not bridge.connected:
                        self._send_json(503, {"status": "error", "error": "Desktop Agent is disconnected."})
                        return
                    try:
                        granted = bridge.remote_input_capabilities.grant(
                            session_id=str(payload.get("session_id") or ""),
                            device_id=str(payload.get("device_id") or ""),
                            capability_id=str(payload.get("capability_id") or ""),
                            capability_secret=str(payload.get("capability_secret") or ""),
                            allow_mouse=bool(payload.get("allow_mouse", False)),
                            allow_keyboard=bool(payload.get("allow_keyboard", False)),
                            expires_at_epoch=float(payload.get("expires_at_epoch") or 0.0),
                            screen_width=int(payload.get("screen_width") or 1920),
                            screen_height=int(payload.get("screen_height") or 1080),
                        )
                        bridge.record_audit_event(
                            "remote_input_capability_granted",
                            "ok",
                            f"session_id={granted['session_id']} device_id={granted['device_id']}",
                        )
                        self._send_json(200, {"status": "ok", "data": granted})
                    except Exception as exc:
                        bridge.record_audit_event("remote_input_grant_rejected", "denied", str(exc))
                        self._send_json(400, {"status": "error", "error": str(exc)})
                    return

                if self.path == "/remote-input/revoke":
                    sid = payload.get("session_id")
                    revoked_n = bridge.remote_input_capabilities.revoke(str(sid) if sid else None)
                    bridge.record_audit_event(
                        "remote_input_capability_revoked",
                        "ok",
                        f"session_id={sid or 'ALL'} count={revoked_n}",
                    )
                    self._send_json(200, {"status": "ok", "revoked_count": revoked_n})
                    return

                if self.path == "/remote-input/execute":
                    if bridge.emergency_stopped:
                        bridge.record_audit_event("remote_input_blocked_emergency_stop", "denied", "emergency_stop")
                        self._send_json(423, {"status": "error", "error": "Desktop Agent is locked by Emergency Stop."})
                        return
                    if not bridge.connected:
                        self._send_json(503, {"status": "error", "error": "Desktop Agent is disconnected."})
                        return
                    try:
                        validated_ev = bridge.remote_input_capabilities.validate_and_authorize(
                            session_id=str(payload.get("session_id") or ""),
                            device_id=str(payload.get("device_id") or ""),
                            capability_id=str(payload.get("capability_id") or ""),
                            capability_secret=str(payload.get("capability_secret") or ""),
                            event_id=str(payload.get("event_id") or ""),
                            input_event=payload.get("input_event") if isinstance(payload.get("input_event"), dict) else {},
                        )
                        exec_out = execute_os_remote_input(
                            validated_ev,
                            input_executor_fn=bridge.custom_input_executor_fn,
                        )
                        bridge.record_audit_event(
                            "remote_input_executed",
                            str(exec_out.get("status", "ok")),
                            f"session_id={payload.get('session_id')} kind={validated_ev.get('kind')} action={validated_ev.get('action')}",
                        )
                        self._send_json(200, {"status": "ok", "data": exec_out})
                    except PermissionError as perm_err:
                        bridge.record_audit_event("remote_input_denied", "denied", str(perm_err))
                        self._send_json(403, {"status": "error", "error": str(perm_err)})
                    except ValueError as val_err:
                        bridge.record_audit_event("remote_input_invalid", "denied", str(val_err))
                        self._send_json(400, {"status": "error", "error": str(val_err)})
                    except Exception:
                        bridge.record_audit_event("remote_input_error", "error", "execution_failed")
                        self._send_json(500, {"status": "error", "error": "Remote input execution failed."})
                    return

                self._send_json(404, {"status": "error", "error": "Unknown agent bridge endpoint."})

        return BridgeRequestHandler

    def start(self, background: bool = False, blocking: Optional[bool] = None) -> None:
        if blocking is not None:
            background = not blocking
        handler_cls = self._build_handler()
        self._httpd = http.server.ThreadingHTTPServer((self.bind_host, self.requested_port), handler_cls)
        if background:
            self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
            self._thread.start()
        else:
            self._httpd.serve_forever()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def validate_cloud_wss_url(raw_url: str) -> str:
    """Validate outbound cloud control-plane tunnel URL (must use wss:// or loopback ws:// for local tests)."""
    clean = (raw_url or "").strip()
    parsed = urlparse(clean)
    scheme = (parsed.scheme or "").lower()
    hostname = (parsed.hostname or "").lower()
    if not clean or not parsed.netloc:
        raise ValueError("Cloud tunnel URL cannot be empty.")
    if scheme == "wss":
        return clean
    if scheme == "ws" and hostname in {"127.0.0.1", "localhost", "::1"}:
        return clean
    raise ValueError("Cloud tunnel URL must use wss:// (ws:// is only permitted on local loopback).")


class OutboundCloudTunnelClient:
    """Authenticated outbound WSS tunnel connecting the Windows agent to the cloud control plane."""

    def __init__(
        self,
        *,
        cloud_wss_url: str,
        auth_token: str,
        bridge: DesktopAgentBridgeServer,
        agent_id: Optional[str] = None,
        heartbeat_interval_seconds: float = 20.0,
    ):
        self.cloud_wss_url = validate_cloud_wss_url(cloud_wss_url)
        self.auth_token = (auth_token or "").strip()
        if len(self.auth_token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"Agent token must be at least {MIN_TOKEN_LENGTH} characters.")
        self.bridge = bridge
        self.agent_id = (agent_id or f"pc_{socket.gethostname()}").strip()[:80]
        self.heartbeat_interval_seconds = max(5.0, float(heartbeat_interval_seconds))
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.connected = False
        self.last_error: Optional[str] = None

    def build_auth_envelope(self) -> dict[str, Any]:
        return {
            "type": "auth",
            "token": self.auth_token,
            "agent_id": self.agent_id,
            "device_name": socket.gethostname()[:64] or "Windows PC",
            "platform": platform.system() or "Windows",
            "app_version": AGENT_VERSION,
            "capabilities": sorted(ALLOWED_ACTIONS),
        }

    def handle_control_frame(self, frame: dict[str, Any]) -> list[dict[str, Any]]:
        """Process a single incoming cloud tunnel control frame and return outgoing response frames."""
        if not isinstance(frame, dict):
            return []
        ftype = str(frame.get("type") or "").strip().lower()
        if ftype == "emergency_stop":
            reason = str(frame.get("reason") or "Emergency stop pushed from cloud control plane.")
            self.bridge.emergency_stopped = True
            self.bridge.connected = False
            self.bridge.remote_input_capabilities.revoke(None)
            self.bridge.record_audit_event("tunnel_emergency_stop", "locked", reason[:180])
            return [
                {
                    "type": "emergency_stop_ack",
                    "agent_id": self.agent_id,
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                }
            ]
        if ftype == "rpc_request":
            req_id = str(frame.get("request_id") or "").strip()
            method = str(frame.get("method") or "GET").upper()
            path = str(frame.get("path") or "/")
            payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
            ack_frame = {
                "type": "rpc_ack",
                "request_id": req_id,
                "agent_id": self.agent_id,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            status_code, resp_body = self.bridge.dispatch_rpc_request(method, path, payload)
            resp_frame = {
                "type": "rpc_response",
                "request_id": req_id,
                "agent_id": self.agent_id,
                "status_code": status_code,
                "body": resp_body,
                "error": resp_body.get("error") if status_code >= 400 else None,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            return [ack_frame, resp_frame]
        return []

    async def _run_async_loop(self) -> None:
        import asyncio
        try:
            import websockets  # type: ignore
        except ImportError as exc:
            self.last_error = "Python package 'websockets' is required for outbound WSS tunnel mode."
            raise RuntimeError(self.last_error) from exc

        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self.cloud_wss_url,
                    additional_headers={"Authorization": f"Bearer {self.auth_token}"},
                    ping_interval=self.heartbeat_interval_seconds,
                    ping_timeout=15.0,
                    max_size=1024 * 1024,
                ) as ws:
                    await ws.send(json.dumps(self.build_auth_envelope()))
                    self.connected = True
                    self.last_error = None
                    backoff = 1.0
                    self.bridge.record_audit_event("cloud_tunnel_connected", "ok", f"agent_id={self.agent_id}")

                    async def _heartbeat_sender() -> None:
                        while not self._stop_event.is_set():
                            await asyncio.sleep(self.heartbeat_interval_seconds)
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "ping",
                                        "agent_id": self.agent_id,
                                        "client_ts_ms": int(time.time() * 1000),
                                    }
                                )
                            )

                    hb_task = asyncio.create_task(_heartbeat_sender())
                    try:
                        async for raw_msg in ws:
                            if self._stop_event.is_set():
                                break
                            try:
                                frame = json.loads(raw_msg)
                            except Exception:
                                continue
                            for out_frame in self.handle_control_frame(frame):
                                await ws.send(json.dumps(out_frame))
                    finally:
                        hb_task.cancel()
            except Exception as exc:
                self.connected = False
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.bridge.record_audit_event("cloud_tunnel_reconnect_wait", "warning", self.last_error[:180])
                if self._stop_event.is_set():
                    break
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

    def start_background(self) -> None:
        import asyncio

        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _runner() -> None:
            asyncio.run(self._run_async_loop())

        self._thread = threading.Thread(target=_runner, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.connected = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


def main() -> None:
    parser = argparse.ArgumentParser(description="NEXORA local desktop agent and loopback/WSS bridge")
    parser.add_argument(
        "action",
        nargs="?",
        choices=sorted(ALLOWED_ACTIONS),
        help="Action to run in CLI mode.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Explicitly run this allowlisted action in CLI mode.",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Start the authenticated loopback HTTP bridge on 127.0.0.1.",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("NEXORA_AGENT_HOST", DEFAULT_BRIDGE_HOST),
        help="Loopback address to bind (must be 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("NEXORA_AGENT_PORT", str(DEFAULT_BRIDGE_PORT))),
        help="Loopback port to bind (default: 8765).",
    )
    parser.add_argument(
        "--cloud-tunnel-url",
        default=os.getenv("NEXORA_CLOUD_WSS_URL", ""),
        help="Optional authenticated outbound WSS cloud tunnel endpoint (e.g. wss://api.example.com/ws/agent/tunnel).",
    )
    parser.add_argument(
        "--generate-token",
        action="store_true",
        help="Generate a cryptographically secure 256-bit NEXORA_AGENT_TOKEN and exit.",
    )
    args = parser.parse_args()

    if args.generate_token:
        print(secrets.token_urlsafe(32))
        return

    if args.serve:
        token = os.getenv("NEXORA_AGENT_TOKEN", "").strip()
        if not token:
            raise SystemExit(
                "Error: NEXORA_AGENT_TOKEN environment variable is required to start the bridge.\n"
                "Generate one with: py agent.py --generate-token"
            )
        server = DesktopAgentBridgeServer(auth_token=token, host=args.host, port=args.port)
        tunnel_client: Optional[OutboundCloudTunnelClient] = None
        if (args.cloud_tunnel_url or "").strip():
            tunnel_client = OutboundCloudTunnelClient(
                cloud_wss_url=args.cloud_tunnel_url.strip(),
                auth_token=token,
                bridge=server,
            )
            tunnel_client.start_background()
            print(f"NEXORA Outbound WSS Tunnel armed -> {tunnel_client.cloud_wss_url}")
        print(
            f"NEXORA Windows Local Agent Bridge v{AGENT_VERSION} listening on "
            f"http://{server.bind_host}:{server.requested_port} (permission-gated allowlist mode)"
        )
        try:
            server.start(background=False)
        except KeyboardInterrupt:
            print("\nShutting down NEXORA Windows Local Agent Bridge gracefully...")
            if tunnel_client is not None:
                tunnel_client.stop()
            server.stop()
        return

    if not args.action:
        parser.error("Provide an action (e.g. 'system_info') or use '--serve' / '--generate-token'.")

    print(json.dumps(run_action(args.action, args.execute), indent=2))


if __name__ == "__main__":
    main()
