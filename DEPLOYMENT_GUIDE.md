# CycloSence AI — Production Deployment & Operations Guide

## 1. Runtime & Hosting Requirements
CycloSence AI is **not** a static-only site: it requires a long-running Python 3.12 FastAPI service running:
- **Five production `.joblib` track models (`v3.2.0`)** + optional **ten Phase 8 candidate models (`8.0.0-candidate`)** in `backend/ml_models/`.
- **`CyclonePollingScheduler`** (background async loops polling NOAA NHC, JTWC, IMD, JMA, GDACS, CIRA RAMMB).
- **Persistent disk storage** mounted at `/app/backend/data` for SQLite WAL (`cyclosence_tracks.db`) and verified online backups (`/app/backend/data/backups`).

> **Important:** Ephemeral container filesystems (hosts that wipe disk on redeploy/sleep without persistent volumes) will lose historical tracks, alert history, and shadow verifications across restarts unless a persistent volume is mounted or backups are synced externally.

## 2. Container Worker Rule
Always start FastAPI with **`--workers 1`**:
```bash
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1
```
Multiple Uvicorn workers would spawn duplicate `CyclonePollingScheduler` instances and contend on SQLite WAL writes.

## 3. Single-Origin Deployment (Docker / PaaS / VPS)
1. Copy `.env.production.example` to `.env.production` and set real secrets (`ADMIN_API_KEY`, `CORS_ORIGINS`, `WINDY_*`, `VITE_WINDY_MAP_API_KEY`).
2. Build & start:
   ```bash
   docker compose up -d --build
   ```
3. Verify health & active cyclones:
   ```bash
   curl -fsS https://your-domain/api/health
   curl -fsS https://your-domain/api/cyclone/active
   ```
4. Place an HTTPS reverse proxy (Caddy / Nginx / Cloudflare / PaaS TLS edge) in front of port `8000`.

## 4. Database Backup & Disaster Recovery
Create an online WAL-safe snapshot with SHA-256 and `PRAGMA integrity_check`:
```bash
python -m app.services.backup_manager create --reason pre_deploy
python -m app.services.backup_manager verify cyclosence_tracks_<stamp>.db
python -m app.services.backup_manager restore cyclosence_tracks_<stamp>.db
```
Or over HTTP using `ADMIN_API_KEY`:
```bash
curl -X POST https://your-domain/api/system/backup \
  -H "X-Admin-Token: $ADMIN_API_KEY"
```

## 5. Model Promotion & Instant Rollback
Candidate models (`8.0.0-candidate`) default to shadow-only (`promote_track=false`, `promote_intensity=false`).
To roll back to pure production `v3.2.0` immediately:
```bash
curl -X POST https://your-domain/api/model/promotion/rollback \
  -H "X-Admin-Token: $ADMIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"reason":"emergency rollback"}'
```

## 6. TENLIFIVE Hosting Note
No public documentation, CLI tool, or MCP plugin for a hosting platform named **Tenlifive** was found in this environment or public search. Deployment to Tenlifive requires uploading the built Docker image (`Dockerfile`) or connecting this repository via the Tenlifive dashboard/CLI with Python 3.12 support, `--workers 1`, port `$PORT` (`8000`), environment secrets from `.env.production.example`, and a mounted persistent volume at `/app/backend/data`.
