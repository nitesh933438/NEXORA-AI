# NEXORA AI Cloud Control Plane & Unified Frontend Image (Phase 8)
FROM node:20-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NEXORA_ENV=production \
    NEXORA_HOST=0.0.0.0 \
    NEXORA_PORT=8000 \
    NEXORA_SERVE_FRONTEND=true \
    NEXORA_FRONTEND_DIST=/app/frontend/dist

WORKDIR /app

RUN groupadd --system nexora && useradd --system --gid nexora --home /app nexora

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY desktop-agent /app/desktop-agent
COPY browser-agent /app/browser-agent
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

RUN mkdir -p /app/data && chown -R nexora:nexora /app

USER nexora
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)"

CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
