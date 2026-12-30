# NEXORA AI — Cloud Control Plane Deployment & Rollback Runbook

This guide covers deploying the NEXORA AI Cloud Control Plane (`FastAPI + Caddy TLS/WSS + PostgreSQL/pgvector + Redis + Coturn TURN`) for internet-wide connectivity between Windows Desktop Agents and paired Android Companions.

> **Exclusions:** Gmail and Google Calendar remain strictly excluded.

## 1. Prerequisites

- Linux cloud VM/host with Docker Engine + Docker Compose v2.
- Public DNS A/AAAA records:
  - `nexora.example.com` -> Cloud proxy host (ports 80 & 443 open)
  - `turn.example.com` -> Coturn STUN/TURN host (ports 3478/udp+tcp, 5349/tcp, and relay range `49160-49200/udp` open)
- Valid Gemini API key (`GEMINI_API_KEY`).
- Optional Firebase project credentials (`FCM_PROJECT_ID` + service account JSON) for background Android push notifications.

## 2. Environment Preparation

1. Copy production templates and fill real high-entropy secrets (never commit `.env.production`):
   ```bash
   cp .env.production.example .env.production
   cp deploy/coturn.conf.example deploy/coturn.conf
   ```
2. Generate high-entropy tokens:
   ```bash
   openssl rand -hex 32   # use for NEXORA_AUTH_TOKEN, NEXORA_AGENT_TOKEN, NEXORA_TURN_SECRET
   ```
3. Update `deploy/coturn.conf` with the matching `static-auth-secret`, `realm`, `external-ip`, and TLS cert paths.

## 3. PostgreSQL + pgvector Migration (Dry-Run & Apply)

If upgrading from an existing SQLite WAL database (`data/nexora.db`):
1. Start Postgres first and verify readiness:
   ```bash
   docker compose -f deploy/docker-compose.production.yml up -d postgres redis
   ```
2. Preview migration without modifying target database:
   ```bash
   python3 -m backend.app.postgres_migration --source-sqlite ./data/nexora.db --target-dsn "$DATABASE_URL"
   ```
3. Execute idempotent DDL + row copy:
   ```bash
   python3 -m backend.app.postgres_migration --source-sqlite ./data/nexora.db --target-dsn "$DATABASE_URL" --apply
   ```

## 4. Launch & Verify Health / Telemetry

```bash
docker compose -f deploy/docker-compose.production.yml up -d --build
curl -fsS https://nexora.example.com/health/live
curl -fsS https://nexora.example.com/health/ready
```
Verify Prometheus metrics (authenticated with `NEXORA_AUTH_TOKEN`):
```bash
curl -fsS -H "Authorization: Bearer $NEXORA_AUTH_TOKEN" https://nexora.example.com/metrics
```

## 5. Connecting the Windows Desktop Agent via Outbound WSS

On the Windows host (no inbound PC firewall ports required):
```powershell
$env:NEXORA_AGENT_TOKEN = "<MATCHING_CLOUD_AGENT_TOKEN>"
$env:NEXORA_CLOUD_WSS_URL = "wss://nexora.example.com/ws/agent/tunnel"
python desktop-agent\agent.py --serve --cloud-tunnel-url $env:NEXORA_CLOUD_WSS_URL
```
Check `GET /connectivity/status` to confirm `transport_mode = "cloud_wss_tunnel"` or `"hybrid"` and `cloud_tunnels.online_count >= 1`.

## 6. Backup & Rollback Procedure

1. Before upgrades, snapshot PostgreSQL & local SQLite:
   ```bash
   docker compose -f deploy/docker-compose.production.yml exec -T postgres pg_dump -U nexora nexora > backup_nexora_$(date +%F).sql
   ```
2. To roll back cleanly to the previous image tag:
   ```bash
   docker compose -f deploy/docker-compose.production.yml down
   # Restore previous git tag / image digest, then restore dump if schema changed:
   psql "$DATABASE_URL" < backup_nexora_<DATE>.sql
   docker compose -f deploy/docker-compose.production.yml up -d
   ```
