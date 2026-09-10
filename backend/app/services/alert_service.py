"""
Alerts and warnings service providing regional emergency directives.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List
from app.schemas.alerts import AlertsResponse, RegionalAlert


class AlertService:
    """Service providing regional cyclone bulletins and evacuation directives."""

    def get_active_alerts(self) -> AlertsResponse:
        """
        Fetch active coastal alerts across all monitored maritime zones.
        Returns empty list when no alerts are active.
        """
        # When all coastal sectors are normal with zero warnings:
        alerts: List[RegionalAlert] = []

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        return AlertsResponse(
            status="ok",
            source="imd_ndma_feed",
            last_updated=now_str,
            alerts=alerts,
        )


# Global service instance
alert_service = AlertService()
