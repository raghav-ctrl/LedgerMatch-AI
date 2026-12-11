# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS frontend
WORKDIR /build/frontend
ENV NEXT_TELEMETRY_DISABLED=1 \
    LEDGERMATCH_STATIC_EXPORT=1 \
    NEXT_PUBLIC_DEMO_MODE=true \
    NEXT_PUBLIC_API_BASE_URL=""
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run typecheck && npm run build

FROM python:3.14-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEDGERMATCH_CLOUD_MODE=true \
    LEDGERMATCH_DEMO_MODE=true \
    LEDGERMATCH_DATA_DIR=/var/lib/ledgermatch-demo \
    LEDGERMATCH_STATIC_DIR=/app/frontend-out
WORKDIR /app/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 ledgermatch \
    && useradd --uid 10001 --gid ledgermatch --no-create-home ledgermatch \
    && mkdir -p /var/lib/ledgermatch-demo \
    && chown ledgermatch:ledgermatch /var/lib/ledgermatch-demo
COPY backend/ ./
COPY --from=frontend /build/frontend/out /app/frontend-out
USER ledgermatch
EXPOSE 10000
CMD ["python", "serve.py"]
