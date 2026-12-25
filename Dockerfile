# Multi-stage production Dockerfile for CycloSence AI (Frontend + FastAPI + ML)

FROM node:20-alpine AS frontend-builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js tailwind.config.js postcss.config.js ./
COPY public ./public
COPY src ./src
ARG VITE_API_BASE_URL=
ARG VITE_WINDY_MAP_API_KEY=
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
ENV VITE_WINDY_MAP_API_KEY=$VITE_WINDY_MAP_API_KEY
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app/backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    APP_DEBUG=false \
    SERVE_FRONTEND_DIST=true \
    TRACK_DB_PATH=/app/backend/data/cyclosence_tracks.db \
    BACKUP_DIR=/app/backend/data/backups \
    PORT=8000

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY --from=frontend-builder /app/dist /app/dist

RUN mkdir -p /app/backend/data/backups

VOLUME ["/app/backend/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=25s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", 8000)}/api/health', timeout=5)"

# IMPORTANT: Use single worker (--workers 1) so CyclonePollingScheduler & SQLite WAL backup remain singleton.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
