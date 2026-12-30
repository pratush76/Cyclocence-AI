"""
System operational, disaster recovery, and security posture routes (Phase 10).
Privileged backup & verification operations require ADMIN_API_KEY via require_admin_access.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.config import settings
from app.core.security import require_admin_access
from app.services.backup_manager import backup_manager

router = APIRouter(prefix="/system", tags=["System & Disaster Recovery"])


@router.get("/security-status", summary="Non-secret Security & Operational Posture")
async def get_security_posture() -> Dict[str, Any]:
    """Return non-secret boolean flags indicating active security & disaster recovery configuration."""
    return {
        "environment": settings.app_env,
        "isProduction": settings.is_production,
        "adminAuthConfigured": bool(settings.admin_api_key and settings.admin_api_key.strip()),
        "rateLimitRpm": max(0, int(settings.rate_limit_rpm)),
        "corsAllowOriginRegexEnabled": bool(settings.effective_cors_origin_regex),
        "corsConfiguredOriginCount": len(settings.cors_origin_list),
        "serveFrontendDist": bool(settings.serve_frontend_dist),
        "backupDir": str(settings.resolved_backup_dir),
        "backupRetentionCount": backup_manager.retention_count,
    }


@router.get("/backups", dependencies=[Depends(require_admin_access)], summary="List SQLite Disaster Recovery Backups")
async def list_backups() -> Dict[str, Any]:
    items = await backup_manager.list_backups()
    return {
        "status": "OK",
        "backupDir": str(backup_manager.backup_dir),
        "count": len(items),
        "backups": items,
    }


@router.post("/backup", dependencies=[Depends(require_admin_access)], summary="Create Verified Online SQLite Backup")
async def create_backup(reason: str = Query(default="api_manual")) -> Dict[str, Any]:
    try:
        meta = await backup_manager.create_backup(reason=reason)
        return {"status": "OK", "backup": meta}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Backup creation failed: {exc}") from exc


@router.get("/backup/verify", dependencies=[Depends(require_admin_access)], summary="Verify SQLite Backup Integrity & SHA-256")
async def verify_backup(filename: str = Query(..., description="Backup filename inside BACKUP_DIR")) -> Dict[str, Any]:
    safe_name = Path(filename).name
    try:
        return await backup_manager.verify_backup(safe_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
