"""
Alerts and regional emergency directives routes.
"""

from __future__ import annotations

from fastapi import APIRouter
from app.schemas.alerts import AlertsResponse
from app.services.alert_service import alert_service

router = APIRouter(tags=["Alerts & Warnings"])


@router.get("/alerts", response_model=AlertsResponse, summary="Get Active Coastal Alerts")
async def get_alerts() -> AlertsResponse:
    """Retrieve official IMD and NDMA regional alerts, severity levels, and safety directives."""
    return alert_service.get_active_alerts()
