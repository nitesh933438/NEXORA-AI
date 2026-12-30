# NEXORA AI — Deployment Architecture

## Overview
NEXORA AI supports two primary runtime deployment topologies:

1. **Integrated Development Runtime (Vite Dev Server + Node.js Middleware API)**
   - Used during development and preview in AI Studio.
   - Frontend runs on Vite (`http://localhost:3000` or `http://127.0.0.1:3000`).
   - Vite middleware handles API requests (`/api/*`, `/health`, `/chat`, etc.) and persists data locally in `.nexora-store.json`.
   - Bound to loopback by default (`127.0.0.1`).

2. **Standalone Production Runtime (FastAPI ASGI + Pre-built Static Frontend)**
   - Designed for reliable local deployment on Windows 10/11 or Linux hosts.
   - FastAPI server (`backend/run_production.py`) binds to `127.0.0.1:8000`.
   - Serves pre-built frontend static assets (`frontend/dist`) with robust SPA fallback routing.
   - Uses SQLite (`nexora.db`) with WAL journal mode, busy timeouts, and foreign-key referential integrity.
   - Completely offline-capable (local SQLite storage + fallback mode when `GEMINI_API_KEY` is not configured).

## Security Boundaries & Network Binding
- **Loopback-Only Default:** Both backend and frontend bind exclusively to `127.0.0.1` (`localhost`) by default.
- **CORS Policy:** Restricted strictly to configured origins (`http://localhost:3000`, `http://127.0.0.1:3000`, `http://localhost:5173`, `http://127.0.0.1:5173`).
- **Windows Local Agent Bridge:** Operates strictly on `127.0.0.1:8765`, protected by high-entropy Bearer token authentication (`NEXORA_AGENT_TOKEN`), rate limiting, request replay prevention (nonce + timestamp), and explicit human approval gates for read-only system/process inspection.
- **SSRF Protection:** External web reader (`web_reader.py`) validates URLs, blocks private/loopback/cloud-metadata IPs, and restricts redirects.

## Deterministic Port Resolution (`NEXORA_PORT`)
- **Default Host & Port:** `NEXORA_HOST=127.0.0.1`, `NEXORA_PORT=8000` (preserves standard Windows local setup).
- **Deterministic Shared Rule:** Both Python (`backend/app/security/config.py`, `backend/run_production.py`) and Vite (`resolveNexoraBackendPort()` / `resolveNexoraBackendTarget()` in `frontend/vite.config.ts`) resolve the backend port strictly from environment (`NEXORA_PORT`) or `backend/.env` before defaulting to `8000`. Neither side randomly picks an alternate port behind the other's back.
- **Container Environments:** When port `8000` is reserved by a host control plane (such as `/app/control-plane-api` in AI Studio), set `NEXORA_PORT=8001` (or `NEXORA_PROXY_TARGET`) explicitly before launching FastAPI and Vite so both agree on the exact same port, and ensure CORS origins include `http://127.0.0.1:<NEXORA_PORT>`.

## Startup & Shutdown Lifecycle
- **FastAPI Startup (`app.main.startup` & `backend/run_production.py`):**
  1. Loads `backend/.env` if `python-dotenv` is available and validates environment/secret rules (`validate_environment_config()`, `validate_production_secrets()`).
  2. Runs idempotent SQLite WAL initialization across core, security, knowledge, personal intelligence, task intelligence, and proactive schemas.
  3. Starts `DEFAULT_SCHEDULER` only when `scheduler_enabled` and `proactive_enabled` are active (guarded by process lock).
- **FastAPI Shutdown (`app.main.shutdown` & `run_production.py` signal handlers):**
  1. Traps `SIGINT` / `SIGTERM` in `run_production.py` for clean single-worker exit.
  2. Stops `DEFAULT_SCHEDULER.stop()` cleanly during ASGI shutdown.
  3. SQLite connections opened via `db()` commit or roll back and close deterministically per operation.

## Verified Backup & Rollback Commands
- **Create WAL-safe SQLite backup (defaults to `<repo_root>/backups`):**
  `python3 -m backend.app.db_backup backup`
- **Verify database or backup integrity:**
  `python3 -m backend.app.db_backup verify backend/nexora.db`
- **List backups:**
  `python3 -m backend.app.db_backup list`
- **Restore backup safely (creates a pre-restore safety snapshot automatically):**
  `python3 -m backend.app.db_backup restore <backup_file.db> --force`

## Cloud Runtime Database Boundary (Current)

The production Compose stack uses the same SQLite WAL runtime as the FastAPI application, stored on the persistent `nexora_appdata` volume. Redis is used for shared rate-limit coordination. Caddy terminates TLS and proxies HTTPS, WebSockets, and SSE; Coturn provides the configured STUN/TURN service.

**PostgreSQL/pgvector is not an active application runtime backend.** `backend/app/postgres_migration.py` is a one-time migration utility and does not replace the SQLite connection layer used across application modules. Do not set `DATABASE_URL` or deploy a PostgreSQL service as though the application has cut over. A future PostgreSQL rollout requires a complete storage adapter, full schema/index migrations, and real PostgreSQL integration tests before deployment.

Production Compose configures Redis rate limiting with `fail_closed`; if the shared Redis limiter is unavailable, requests requiring throttling receive HTTP 503 rather than silently using per-process SQLite state.
