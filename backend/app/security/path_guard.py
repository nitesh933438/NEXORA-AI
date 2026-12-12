"""Canonical Path Resolution & File Access Protection for NEXORA AI (Phase 9.1A).

Provides strict backend path validation:
- Canonical path resolution against an approved root directory
- Rejection of raw, URL-encoded, and double-encoded traversal sequences ('..')
- Rejection of null bytes, drive-letter crossovers, and UNC paths
- Symlink escape detection across every path segment
- Extension allowlist / dangerous executable blocklist enforcement
- Safe file size cap enforcement
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote


class PathSecurityError(PermissionError):
    """Raised when a file path violates directory confinement or security rules."""

    def __init__(self, message: str, status_code: int = 403) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


BLOCKED_EXECUTABLE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".ps1",
        ".psm1",
        ".vbs",
        ".vbe",
        ".js",  # Note: allowed in static dist serving when allow_static_assets=True
        ".jse",
        ".wsf",
        ".wsh",
        ".msi",
        ".msp",
        ".com",
        ".scr",
        ".hta",
        ".cpl",
        ".msc",
        ".jar",
        ".dll",
        ".sys",
        ".reg",
        ".sh",
        ".bash",
    }
)

STATIC_ASSET_BLOCKED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".ps1",
        ".vbs",
        ".msi",
        ".dll",
        ".sys",
        ".sh",
        ".env",
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pem",
        ".key",
    }
)

DEFAULT_WORKSPACE_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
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
        ".html",
        ".css",
        ".py",
        ".ts",
        ".tsx",
        ".pdf",
        ".docx",
    }
)


WINDOWS_RESERVED_DEVICE_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _contains_device_path_patterns(raw_path: str) -> bool:
    """Detect Windows reserved device names (CON, NUL, COM1, etc.) or special OS device paths."""
    for candidate in (raw_path, unquote(raw_path), unquote(unquote(raw_path))):
        normalized = candidate.replace("\\", "/").strip()
        lower = normalized.lower()
        if lower.startswith(("//./", "//?/", "/dev/", "/proc/", "/sys/")):
            return True
        if lower in {"/dev", "/proc", "/sys"}:
            return True
        for seg in normalized.split("/"):
            clean_seg = seg.strip().rstrip(". ")
            if not clean_seg:
                continue
            stem = clean_seg.split(".")[0].split(":")[0].upper()
            if stem in WINDOWS_RESERVED_DEVICE_NAMES:
                return True
    return False


def _contains_traversal_patterns(raw_path: str) -> bool:
    """Detect raw, single-encoded, or double-encoded directory traversal patterns."""
    if "\x00" in raw_path:
        return True
    decoded_once = unquote(raw_path)
    decoded_twice = unquote(decoded_once)

    for candidate in (raw_path, decoded_once, decoded_twice):
        if "\x00" in candidate:
            return True
        normalized = candidate.replace("\\", "/")
        # Reject UNC paths or Windows drive prefixes inside a relative path
        if normalized.startswith("//") or ":" in normalized.split("/")[0]:
            return True
        segments = [seg for seg in normalized.split("/") if seg]
        if any(seg in {"..", "."} or seg.startswith("..") for seg in segments):
            return True
        if "../" in normalized or "/.." in normalized or normalized == "..":
            return True
    return False


def resolve_confined_path(
    root_dir: Path | str,
    user_path: str | Path,
    *,
    allow_symlinks: bool = False,
    allowed_extensions: Iterable[str] | None = None,
    blocked_extensions: Iterable[str] | None = None,
    max_size_bytes: int | None = None,
    must_exist: bool = False,
    allow_directories: bool = False,
) -> Path:
    """Resolve user_path safely inside root_dir and verify strict confinement.

    Raises PathSecurityError if:
    - user_path is absolute or contains traversal sequences ('..', encoded '%2e%2e', etc.)
    - user_path references reserved device names (CON, PRN, AUX, NUL, COM1..9, LPT1..9, /dev/*)
    - any path component is a symlink (when allow_symlinks=False)
    - canonical resolved path escapes canonical root_dir
    - file extension is not in allowed_extensions or is in blocked_extensions
    - existing file size exceeds max_size_bytes
    """
    if user_path is None:
        raise PathSecurityError("File path cannot be empty.", status_code=400)

    raw_str = str(user_path).strip()
    if not raw_str:
        raise PathSecurityError("File path cannot be empty.", status_code=400)

    # Reject absolute paths immediately
    if os.path.isabs(raw_str) or raw_str.startswith(("/", "\\")):
        raise PathSecurityError("Absolute file paths are not permitted.", status_code=403)

    if _contains_device_path_patterns(raw_str):
        raise PathSecurityError("Reserved OS device names and special device paths are not permitted.", status_code=403)

    if _contains_traversal_patterns(raw_str):
        raise PathSecurityError("Directory traversal sequences are not permitted.", status_code=403)

    decoded_str = unquote(unquote(raw_str)).replace("\\", "/").lstrip("/")
    if _contains_device_path_patterns(decoded_str) or _contains_traversal_patterns(decoded_str):
        raise PathSecurityError("Encoded directory traversal or device sequences are not permitted.", status_code=403)

    root_path = Path(root_dir)
    try:
        canonical_root = root_path.resolve(strict=False)
    except Exception as exc:
        raise PathSecurityError("Invalid root directory configuration.", status_code=500) from exc

    # Construct candidate path without resolving first so we can inspect symlinks segment-by-segment
    candidate = root_path.joinpath(*[seg for seg in decoded_str.split("/") if seg])

    if not allow_symlinks:
        current = root_path
        for part in decoded_str.split("/"):
            if not part:
                continue
            current = current / part
            if current.is_symlink():
                raise PathSecurityError(
                    "Symlink traversal is not permitted inside confined directories.",
                    status_code=403,
                )

    try:
        canonical_target = candidate.resolve(strict=False)
    except Exception as exc:
        raise PathSecurityError("Unable to resolve requested path safely.", status_code=403) from exc

    # Enforce strict containment inside canonical_root
    try:
        is_inside = canonical_target.is_relative_to(canonical_root)
    except ValueError:
        is_inside = False

    if not is_inside or canonical_target == canonical_root and not allow_directories:
        raise PathSecurityError(
            "Access denied: path escapes approved root directory.",
            status_code=403,
        )

    # Check extension rules
    suffix = canonical_target.suffix.lower()
    if blocked_extensions is not None:
        blocked_set = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in blocked_extensions}
        if suffix in blocked_set:
            raise PathSecurityError(
                f"Access denied: file type '{suffix}' is blocked by security policy.",
                status_code=403,
            )

    if allowed_extensions is not None:
        allowed_set = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in allowed_extensions}
        if suffix not in allowed_set:
            raise PathSecurityError(
                f"Access denied: file type '{suffix or '(none)'}' is not in the approved allowlist.",
                status_code=403,
            )

    if must_exist and not canonical_target.exists():
        raise PathSecurityError("Requested file does not exist.", status_code=404)

    if canonical_target.exists():
        if canonical_target.is_dir() and not allow_directories:
            raise PathSecurityError("Directory access is not permitted for file operations.", status_code=403)
        if canonical_target.is_file() and max_size_bytes is not None:
            file_size = canonical_target.stat().st_size
            if file_size > max_size_bytes:
                raise PathSecurityError(
                    f"File size ({file_size} bytes) exceeds maximum allowed limit ({max_size_bytes} bytes).",
                    status_code=413,
                )

    return canonical_target
