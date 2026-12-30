# NEXORA AI — Cloud Control Plane Deployment & Rollback Runbook

This runbook describes the current cloud topology: **FastAPI + SQLite WAL + Redis rate-limit coordination + Caddy TLS/WSS + Coturn TURN**.

> **Database status:** the backend runtime currently uses SQLite through `backend/app/database.py`. The PostgreSQL code is migration tooling only; it is not a runtime database adapter. This deployment therefore does not start PostgreSQL or set `DATABASE_URL`. Do not describe this topology as PostgreSQL/pgvector-backed or use the migration utility as proof of runtime cutover.
>
> **Exclusions:** Gmail and Google Calendar remain strictly excluded.

## 1. Prerequisites

- Linux cloud VM with Docker Engine and Docker Compose v2.
- A domain you control, with an A/AAAA record for the NEXORA host pointing to the VM.
- Public TCP ports 80 and 443 for Caddy.
- Coturn ports 3478 UDP/TCP, 5349 TCP, and relay range 49160–49200 UDP.
- Gemini API key (`GEMINI_API_KEY`).
- Optional Firebase project credentials for Android push notifications.

## 2. Environment preparation

1. Copy the production template and fill it locally. Never commit `.env.production`:
   ```bash
   cp .env.production.example .env.production
   cp deploy/coturn.conf.example deploy/coturn.conf
   ```
2. Generate high-entropy hex secrets (hex avoids URL-reserved characters in Redis connection strings):
   ```bash
   openssl rand -hex 32
   ```
   Set unique values for `NEXORA_AUTH_TOKEN`, `NEXORA_AGENT_TOKEN`, `REDIS_PASSWORD`, and `NEXORA_TURN_SECRET`. Set `NEXORA_DOMAIN` and `GEMINI_API_KEY`.
3. Configure `deploy/coturn.conf` with the matching TURN secret, realm, external IP, and TLS certificate paths. Protect all secret files and restrict their permissions.

## 3. Launch and verify

The backend persists to the `nexora_appdata` Docker volume using SQLite WAL. Redis is used for shared rate-limit coordination; its failure mode is configured to fail closed.

```bash
docker compose --env-file .env.production -f deploy/docker-compose.production.yml config
docker compose --env-file .env.production -f deploy/docker-compose.production.yml up -d --build
curl -fsS https://YOUR_DOMAIN/health/live
curl -fsS https://YOUR_DOMAIN/health/ready
```

Verify authenticated metrics:
```bash
curl -fsS -H "Authorization: Bearer $NEXORA_AUTH_TOKEN" https://YOUR_DOMAIN/metrics
```

Confirm readiness reports SQLite as the active database and Redis as available. A healthy container alone does not prove internet-wide Android/Windows connectivity; validate TURN and WSS from external networks.

## 4. Connect the Windows Desktop Agent

On the Windows host, configure the matching cloud agent token and WSS endpoint using the supported desktop-agent setup. The PC should establish an outbound WSS connection; do not expose the local desktop-agent bridge directly to the internet.

Verify `GET /connectivity/status` and confirm at least one cloud tunnel is online. Then test Android pairing and control over both Wi-Fi and mobile data.

## 5. Backup and rollback

Use the application's SQLite backup utility before upgrades:

```bash
docker compose --env-file .env.production -f deploy/docker-compose.production.yml exec nexora-backend python -m backend.app.db_backup backup
```

Also maintain an encrypted off-host backup of the application data volume. Test restore procedures before relying on a backup.

For rollback, stop the stack, restore the previously validated image/source revision and the matching SQLite backup, then start the stack and verify `/health/live` and `/health/ready`. Do not use `pg_dump` or PostgreSQL restore commands for this runtime.

## 6. PostgreSQL future cutover gate

PostgreSQL/pgvector may be enabled only after a real backend adapter replaces or abstracts SQLite-specific connection and query usage across application modules, migrations cover every runtime table and index, and integration tests run against a real PostgreSQL service. The current `backend.app.postgres_migration` utility only copies selected SQLite tables; it does not switch application runtime storage. Keep PostgreSQL out of the production compose stack until that gate passes.
