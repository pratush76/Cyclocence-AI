"""
Health check route.
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter
from pydantic import BaseModel

from app.ml.prediction_service import prediction_service

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Health check response payload."""
    status: str = "ok"
    ml_service_status: str = "not_trained"
    model_name: Optional[str] = None
    model_version: Optional[str] = None


@router.get("/health", response_model=HealthResponse, summary="System Health Check")
async def get_health() -> HealthResponse:
    """Return backend operational status and ML engine availability."""
    is_active = prediction_service.is_model_available
    model_info = prediction_service.get_model_info()
    return HealthResponse(
        status="ok",
        ml_service_status="model_active" if is_active else "not_trained",
        model_name=model_info.name if is_active else None,
        model_version=model_info.version if is_active else None,
    )
