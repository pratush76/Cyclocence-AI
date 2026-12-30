"""
Alerts and regional emergency directives routes.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query
from app.schemas.alerts import AlertsResponse
from app.services.alert_service import alert_service

router = APIRouter(tags=["Alerts & Warnings"])


@router.get("/alerts", response_model=AlertsResponse, summary="Get Active Coastal Alerts")
async def get_alerts(
    basin: Optional[str] = Query(default=None, description="Filter alerts by ocean basin (e.g. South Indian Ocean)"),
    severity: Optional[str] = Query(default=None, description="Filter alerts by severity (Emergency|Warning|Watch|Advisory)"),
    intensity: Optional[str] = Query(default=None, description="Filter alerts by normalized intensity (TD|TS|STS|TY|STY)"),
    include_history: bool = Query(default=False, description="Include recent persisted/expired alerts from SQLite history"),
) -> AlertsResponse:
    """Retrieve verified regional cyclone alerts, severity levels, and safety directives from official warning centers."""
    return await alert_service.get_active_alerts(
        basin=basin,
        severity=severity,
        intensity=intensity,
        include_history=include_history,
    )
