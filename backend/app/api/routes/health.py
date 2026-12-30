"""
Health check route.
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter
from pydantic import BaseModel

from app.ml.prediction_service import prediction_service
from app.services.camera_service import camera_service
from app.services.track_store import track_store
from app.services.weather_service import weather_service

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Health check response payload."""
    status: str = "ok"
    ml_service_status: str = "not_trained"
    weather_service_status: str = "not_monitored"
    cyclone_service_status: str = "stale"
    camera_service_status: str = "not_monitored"
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    worker_alive: bool = False
    cyclone_feed_health: str = "STALE"
    last_successful_poll_at: Optional[str] = None
    poll_age_seconds: Optional[int] = None


def _derive_camera_health() -> str:
    """Inspect real configured camera provider availability without blocking /api/health."""
    try:
        st = camera_service.get_providers_status()
        windy_ok = bool(st.windy) and st.windy_status_code not in (401, 403)
        if windy_ok or bool(st.mapillary) or bool(st.youtube):
            return "available"
        if bool(st.windy_configured) and st.windy_status_code in (401, 403):
            return "unavailable"
        return "not_monitored"
    except Exception:
        return "unavailable"


@router.get("/health", response_model=HealthResponse, summary="System Health Check")
async def get_health() -> HealthResponse:
    """Return backend operational status, real service availability, worker heartbeat, and ML engine status."""
    is_active = prediction_service.is_model_available
    model_info = prediction_service.get_model_info()

    worker_alive = False
    cyclone_feed_health = "STALE"
    last_successful_poll_at: Optional[str] = None
    poll_age_seconds: Optional[int] = None
    try:
        storage = await track_store.get_storage_status()
        worker_alive = bool(storage.get("worker_alive"))
        cyclone_feed_health = str(storage.get("cyclone_feed_health") or "STALE").upper()
        last_successful_poll_at = storage.get("last_successful_poll_at")
        poll_age_seconds = storage.get("poll_age_seconds")
    except Exception:
        pass

    return HealthResponse(
        status="ok",
        ml_service_status="model_active" if is_active else "not_trained",
        weather_service_status=weather_service.get_runtime_health(),
        cyclone_service_status="available" if cyclone_feed_health == "LIVE" else "stale",
        camera_service_status=_derive_camera_health(),
        model_name=model_info.name if is_active else None,
        model_version=model_info.version if is_active else None,
        worker_alive=worker_alive,
        cyclone_feed_health=cyclone_feed_health,
        last_successful_poll_at=last_successful_poll_at,
        poll_age_seconds=poll_age_seconds,
    )
