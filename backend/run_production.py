"""Production ASGI Launcher for NEXORA AI (Standalone FastAPI + Pre-built Static Frontend).

Security & Reliability Defaults:
- Binds strictly to loopback (127.0.0.1:8000) unless NEXORA_ALLOW_REMOTE_BIND=true is explicitly set.
- Runs single Uvicorn worker (safe for SQLite WAL + in-process scheduler singleton).
- Disables hot-reload (--reload=False) for deterministic production operation.
- Validates environment configuration and initializes SQLite schemas before binding.
- Never prints API keys or secrets.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(BACKEND_DIR / ".env")
except ImportError:
    pass

try:
    from app.automation_engine import init_automation_schema
    from app.database import init_db
    from app.knowledge_base import init_knowledge_schema
    from app.logging_config import configure_logging
    from app.mobile_pairing import init_mobile_companion_schema
    from app.personal_intelligence import init_personal_intelligence_schema
    from app.proactive_intelligence import init_proactive_intelligence_schema
    from app.remote_control import init_remote_control_schema
    from app.security.auth import init_security_schema
    from app.security.rate_limit import init_rate_limit_schema
    from app.security.config import (
        resolve_nexora_host,
        resolve_nexora_port,
        validate_environment_config,
        validate_production_secrets,
    )
    from app.task_intelligence import init_task_intelligence_schema
except ImportError:
    from backend.app.automation_engine import init_automation_schema
    from backend.app.database import init_db
    from backend.app.knowledge_base import init_knowledge_schema
    from backend.app.logging_config import configure_logging
    from backend.app.mobile_pairing import init_mobile_companion_schema
    from backend.app.personal_intelligence import init_personal_intelligence_schema
    from backend.app.proactive_intelligence import init_proactive_intelligence_schema
    from backend.app.remote_control import init_remote_control_schema
    from backend.app.security.auth import init_security_schema
    from backend.app.security.rate_limit import init_rate_limit_schema
    from backend.app.security.config import (
        resolve_nexora_host,
        resolve_nexora_port,
        validate_environment_config,
        validate_production_secrets,
    )
    from backend.app.task_intelligence import init_task_intelligence_schema

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def resolve_tls_files() -> tuple[str | None, str | None]:
    """Resolve and validate optional TLS cert/key paths from environment."""
    certfile = (os.getenv("NEXORA_SSL_CERTFILE") or "").strip() or None
    keyfile = (os.getenv("NEXORA_SSL_KEYFILE") or "").strip() or None
    if bool(certfile) != bool(keyfile):
        raise RuntimeError("Both NEXORA_SSL_CERTFILE and NEXORA_SSL_KEYFILE must be configured together.")
    if certfile and not Path(certfile).is_file():
        raise RuntimeError(f"Configured NEXORA_SSL_CERTFILE does not exist: {certfile}")
    if keyfile and not Path(keyfile).is_file():
        raise RuntimeError(f"Configured NEXORA_SSL_KEYFILE does not exist: {keyfile}")
    return certfile, keyfile


def resolve_bind_address() -> tuple[str, int]:
    host = resolve_nexora_host("127.0.0.1")
    allow_remote = (os.getenv("NEXORA_ALLOW_REMOTE_BIND") or "false").strip().lower() == "true"
    allow_lan = (os.getenv("NEXORA_ALLOW_LAN_BIND") or "false").strip().lower() == "true"
    if host.lower() not in LOOPBACK_HOSTS:
        if allow_lan and not allow_remote:
            certfile, keyfile = resolve_tls_files()
            if not (certfile and keyfile):
                raise RuntimeError(
                    "Refusing to bind to LAN host without TLS certificates. "
                    "Configure NEXORA_SSL_CERTFILE and NEXORA_SSL_KEYFILE for HTTPS LAN mode."
                )
        elif not allow_remote:
            raise RuntimeError(
                f"Refusing to bind production server to non-loopback host '{host}'. "
                "Use 127.0.0.1 (recommended) or place behind an authenticated reverse proxy "
                "with NEXORA_ALLOW_REMOTE_BIND=true."
            )
    port = resolve_nexora_port(8000)
    return host, port


def preflight_startup() -> dict[str, object]:
    """Run configuration validation, logging setup, and idempotent SQLite schema initialization."""
    log_meta = configure_logging()
    logger = logging.getLogger("nexora.production")

    env_summary = validate_environment_config()
    for warning in env_summary.get("warnings", []):
        logger.warning("Config warning: %s", warning)
    if env_summary.get("errors"):
        for err in env_summary["errors"]:
            logger.error("Config error: %s", err)
        raise RuntimeError("Invalid NEXORA configuration: " + "; ".join(env_summary["errors"]))

    validate_production_secrets()

    # Idempotent SQLite initialization (preserves existing data)
    init_db()
    init_security_schema()
    init_rate_limit_schema()
    init_mobile_companion_schema()
    init_remote_control_schema()
    init_knowledge_schema()
    init_personal_intelligence_schema()
    init_task_intelligence_schema()
    init_proactive_intelligence_schema()
    init_automation_schema()

    logger.info(
        "NEXORA production preflight succeeded: env=%s ai_mode=%s log_file=%s",
        env_summary["env"],
        env_summary["ai_mode"],
        log_meta.get("log_file"),
    )
    return env_summary


def main() -> int:
    os.environ.setdefault("NEXORA_SERVE_FRONTEND", "true")
    host, port = resolve_bind_address()
    certfile, keyfile = resolve_tls_files()
    env_summary = preflight_startup()
    logger = logging.getLogger("nexora.production")

    try:
        import uvicorn  # type: ignore
    except ImportError:
        logger.error("uvicorn is not installed. Run INSTALL-WINDOWS.ps1 or pip install -r backend/requirements.txt.")
        return 1

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Received shutdown signal (%s); stopping NEXORA server gracefully...", signum)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    scheme = "https" if certfile and keyfile else "http"
    logger.info(
        "Starting NEXORA AI Production Server on %s://%s:%d (ai_mode=%s, workers=1)",
        scheme,
        host,
        port,
        env_summary["ai_mode"],
    )

    if getattr(sys, "frozen", False):
        try:
            from app.main import app as asgi_app
        except ImportError:
            from backend.app.main import app as asgi_app
        target_app: object = asgi_app
    else:
        target_app = "app.main:app"

    uvicorn_kwargs: dict[str, object] = {
        "host": host,
        "port": port,
        "workers": 1,
        "reload": False,
        "log_level": (os.getenv("NEXORA_LOG_LEVEL") or "info").lower(),
        "proxy_headers": False,
    }
    if certfile and keyfile:
        uvicorn_kwargs["ssl_certfile"] = certfile
        uvicorn_kwargs["ssl_keyfile"] = keyfile

    uvicorn.run(target_app, **uvicorn_kwargs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
