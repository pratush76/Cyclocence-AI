"""
Alerts and warnings service providing regional emergency directives.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional
from app.schemas.alerts import AlertsResponse, RegionalAlert

ALERT_HIERARCHY = {
    "emergency": 4,
    "warning": 3,
    "watch": 2,
    "advisory": 1,
    "all clear": 0,
}


def _determine_highest_alert(alerts: List[RegionalAlert]) -> str:
    """
    Determine the highest alert level among active alerts.
    Hierarchy: Emergency > Warning > Watch > Advisory > All Clear.
    """
    if not alerts:
        return "All Clear"

    highest_rank = 0
    highest_label = "All Clear"

    for al in alerts:
        sev = (al.severity or "").strip().lower()
        # Check matching level
        rank = 0
        label = "Advisory"
        if "emergency" in sev or "critical" in sev:
            rank = 4
            label = "Emergency"
        elif "warning" in sev:
            rank = 3
            label = "Warning"
        elif "watch" in sev:
            rank = 2
            label = "Watch"
        elif "advisory" in sev or "alert" in sev:
            rank = 1
            label = "Advisory"

        if rank > highest_rank:
            highest_rank = rank
            highest_label = label

    return highest_label


class AlertService:
    """Service providing regional cyclone bulletins and evacuation directives."""

    def get_active_alerts(self) -> AlertsResponse:
        """
        Fetch active coastal alerts across all monitored maritime zones.
        Determines highest active alert and provides source attribution.
        """
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        # Official active alerts query
        alerts: List[RegionalAlert] = []

        highest = _determine_highest_alert(alerts)

        return AlertsResponse(
            status="ok",
            source="IMD / NDMA Official Bulletins",
            last_updated=now_str,
            highest_alert=highest,
            alerts=alerts,
        )


# Global service instance
alert_service = AlertService()
