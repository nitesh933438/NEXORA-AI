"""Structured operational logging with automatic secret & credential redaction for NEXORA AI (Phase 6.9).

Guarantees:
- Redacts API keys (AIza..., sk-..., ghp_...), Bearer tokens, password/secret assignments,
  and configured sensitive environment variable values before emitting any log record.
- Supports size-based log rotation via RotatingFileHandler outside temporary build directories.
- Uses only Python standard library modules.
"""

from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB per file
DEFAULT_LOG_BACKUP_COUNT = 5
DEFAULT_LOG_LEVEL = "INFO"

_SECRET_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{35}"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "[REDACTED_SECRET_KEY]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(secret[_-]?key\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(access[_-]?token\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(auth[_-]?token\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(password\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(passcode\s*[:=]\s*)([^\s,;\"']+)"), r"\1[REDACTED]"),
    (re.compile(r"-----BEGIN\s+[A-Z\s]+KEY-----[\s\S]*?-----END\s+[A-Z\s]+KEY-----"), "[REDACTED_PRIVATE_KEY]"),
]

_SENSITIVE_ENV_VARS = (
    "GEMINI_API_KEY",
    "NEXORA_SECRET",
    "NEXORA_AGENT_TOKEN",
    "SERPER_API_KEY",
    "TAVILY_API_KEY",
    "BRAVE_API_KEY",
)

_PLACEHOLDER_VALUES = {
    "",
    "YOUR_GEMINI_API_KEY",
    "PASTE_YOUR_API_KEY_HERE",
    "PASTE_YOUR_GEMINI_API_KEY_HERE",
    "PASTE_YOUR_NEW_GEMINI_API_KEY_HERE",
}


def redact_log_text(text: Any) -> str:
    """Redact API keys, Bearer tokens, passwords, and active environment secrets from any string."""
    if text is None:
        return ""
    cleaned = str(text)
    for pattern, replacement in _SECRET_REDACTION_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)

    # Also redact exact runtime secret values loaded in process environment
    for env_name in _SENSITIVE_ENV_VARS:
        val = (os.getenv(env_name) or "").strip()
        if len(val) >= 8 and val not in _PLACEHOLDER_VALUES and val in cleaned:
            cleaned = cleaned.replace(val, f"[REDACTED_{env_name}]")

    return cleaned


class SecretRedactionFilter(logging.Filter):
    """Logging filter that guarantees no credential or secret leaks into console or file logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted_msg = record.getMessage()
            redacted = redact_log_text(formatted_msg)
            record.msg = redacted
            record.args = ()
            if record.exc_text:
                record.exc_text = redact_log_text(record.exc_text)
        except Exception:
            record.msg = "[LOG_REDACTION_SAFE_FALLBACK]"
            record.args = ()
        return True


def resolve_log_dir(custom_log_dir: Optional[Path | str] = None) -> Path:
    """Resolve persistent operational log directory outside temporary build directories."""
    if custom_log_dir:
        return Path(custom_log_dir).expanduser().resolve()
    env_dir = (os.getenv("NEXORA_LOG_DIR") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    data_dir = (os.getenv("NEXORA_DATA_DIR") or "").strip()
    if data_dir:
        return (Path(data_dir).expanduser() / "logs").resolve()
    backend_dir = Path(__file__).resolve().parents[1]
    return (backend_dir / "logs").resolve()


def configure_logging(
    log_dir: Optional[Path | str] = None,
    log_level: Optional[str] = None,
    max_bytes: Optional[int] = None,
    backup_count: Optional[int] = None,
    enable_file_logging: bool = True,
) -> dict[str, Any]:
    """Configure structured, secret-redacted console and rotating file logging for NEXORA."""
    level_name = (log_level or os.getenv("NEXORA_LOG_LEVEL", DEFAULT_LOG_LEVEL)).strip().upper()
    numeric_level = getattr(logging, level_name, logging.INFO)

    try:
        resolved_max_bytes = int(max_bytes if max_bytes is not None else os.getenv("NEXORA_LOG_MAX_BYTES", str(DEFAULT_LOG_MAX_BYTES)))
    except ValueError:
        resolved_max_bytes = DEFAULT_LOG_MAX_BYTES
    resolved_max_bytes = max(64 * 1024, min(resolved_max_bytes, 100 * 1024 * 1024))

    try:
        resolved_backup_count = int(backup_count if backup_count is not None else os.getenv("NEXORA_LOG_BACKUP_COUNT", str(DEFAULT_LOG_BACKUP_COUNT)))
    except ValueError:
        resolved_backup_count = DEFAULT_LOG_BACKUP_COUNT
    resolved_backup_count = max(1, min(resolved_backup_count, 30))

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    redaction_filter = SecretRedactionFilter()

    nexora_logger = logging.getLogger("nexora")
    nexora_logger.setLevel(numeric_level)
    nexora_logger.propagate = False

    # Close and clear existing handlers to avoid duplicate lines on re-initialization
    for existing in list(nexora_logger.handlers):
        nexora_logger.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redaction_filter)
    nexora_logger.addHandler(console_handler)

    log_file_path: Optional[Path] = None
    file_logging_active = False
    if enable_file_logging and os.getenv("NEXORA_ENV", "").lower() != "test":
        try:
            resolved_dir = resolve_log_dir(log_dir)
            resolved_dir.mkdir(parents=True, exist_ok=True)
            log_file_path = resolved_dir / "nexora.log"
            file_handler = RotatingFileHandler(
                filename=str(log_file_path),
                maxBytes=resolved_max_bytes,
                backupCount=resolved_backup_count,
                encoding="utf-8",
            )
            file_handler.setLevel(numeric_level)
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redaction_filter)
            nexora_logger.addHandler(file_handler)
            file_logging_active = True
        except Exception as exc:
            nexora_logger.warning("Could not initialize rotating file log handler: %s", exc)
    elif enable_file_logging and log_dir is not None:
        # Allow explicit test log_dir to exercise RotatingFileHandler during unit tests
        resolved_dir = resolve_log_dir(log_dir)
        resolved_dir.mkdir(parents=True, exist_ok=True)
        log_file_path = resolved_dir / "nexora.log"
        file_handler = RotatingFileHandler(
            filename=str(log_file_path),
            maxBytes=resolved_max_bytes,
            backupCount=resolved_backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redaction_filter)
        nexora_logger.addHandler(file_handler)
        file_logging_active = True

    return {
        "level": logging.getLevelName(numeric_level),
        "file_logging_active": file_logging_active,
        "log_file": str(log_file_path) if log_file_path else None,
        "max_bytes": resolved_max_bytes,
        "backup_count": resolved_backup_count,
        "redaction_enabled": True,
    }
