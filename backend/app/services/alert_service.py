"""
Alerts and warnings service providing regional emergency directives.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.schemas.alerts import AlertsResponse, RegionalAlert, SafetyDirective
from app.services.official_sources import get_all_active_official_cyclones

logger = logging.getLogger("cyclone_api.alert_service")

ALERT_HIERARCHY = {
    "emergency": 4,
    "warning": 3,
    "watch": 2,
    "advisory": 1,
    "all clear": 0,
}


def _default_valid_until(issue_iso: Optional[str], hours: int = 12) -> Optional[str]:
    if not issue_iso:
        return None
    try:
        dt = datetime.fromisoformat(issue_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (dt.astimezone(timezone.utc) + timedelta(hours=hours)).replace(microsecond=0).isoformat()
    except ValueError:
        return None


def _format_coord_pair(lat: float, lon: float) -> str:
    lat_dir = "N" if lat >= 0 else "S"
    lon_dir = "E" if lon >= 0 else "W"
    return f"{abs(lat):.2f}°{lat_dir}, {abs(lon):.2f}°{lon_dir}"


def _classify_alert_severity(wind_1min_kmh: Optional[float], category: Optional[str], is_disturbance: bool) -> tuple[str, str, str]:
    """
    Derive (severity, severity_color, message_type) strictly from verified agency wind/category data.
    Never invents numeric values.
    """
    if is_disturbance:
        return "Advisory", "yellow", "Developing Tropical Disturbance Advisory"

    cat_up = (category or "").upper()
    w = wind_1min_kmh or 0.0
    if w >= 185.0 or any(k in cat_up for k in ("SUPER", "MAJOR", "EXTREMELY SEVERE", "CATEGORY 3", "CATEGORY 4", "CATEGORY 5")):
        return "Emergency", "red", "Major Tropical Cyclone Warning"
    if w >= 89.0 or any(k in cat_up for k in ("HURRICANE", "TYPHOON", "SEVERE CYCLONIC", "TROPICAL CYCLONE")):
        return "Warning", "red", "Tropical Cyclone Warning"
    if w >= 62.0 or "TROPICAL STORM" in cat_up:
        return "Watch", "orange", "Tropical Storm Watch"
    return "Advisory", "yellow", "Tropical Depression Advisory"


def _safety_directives_for_severity(severity: str, is_disturbance: bool) -> List[SafetyDirective]:
    if is_disturbance:
        return [
            SafetyDirective(icon="monitoring", text="Monitor official warning center updates for possible tropical cyclone development."),
            SafetyDirective(icon="sailing", text="Mariners should check regional marine advisories before transit."),
        ]
    if severity in ("Emergency", "Warning"):
        return [
            SafetyDirective(icon="warning", text="Monitor official agency warning bulletins continuously and heed coastal authority instructions."),
            SafetyDirective(icon="anchor", text="Suspend coastal fishing and maritime operations in affected marine zones."),
            SafetyDirective(icon="storm", text="Prepare emergency communications, backup lighting, and essential supplies."),
        ]
    return [
        SafetyDirective(icon="visibility", text="Track official agency position and forecast updates at 6-hourly advisory intervals."),
        SafetyDirective(icon="directions_boat", text="Exercise caution in coastal waters near storm wind fields."),
    ]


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


def derive_alerts_from_inventory(inventory: Dict[str, Any]) -> AlertsResponse:
    """
    Build verified coastal/basin alerts directly from live official warning-center inventory.
    Never returns 'All Clear' when all primary providers are unavailable.
    """
    now_str = inventory.get("retrieved_at") or inventory.get("updated_at") or datetime.now(timezone.utc).isoformat()
    is_available = bool(inventory.get("available", False))
    source_str = inventory.get("source") or "Global Official Warning Centers (NHC / JTWC / IMD / JMA)"

    channels = {
        "in_app": True,
        "browser_notifications": "opt_in_client",
        "webhook_configured": bool(settings.alert_webhook_url and settings.alert_webhook_url.strip()),
        "standalone_ri_alerts": False,
    }

    if not is_available:
        return AlertsResponse(
            status="UNAVAILABLE",
            source=source_str,
            last_updated=now_str,
            highest_alert="Unavailable",
            alerts=[],
            active_count=0,
            history_count=0,
            notification_channels=channels,
            error=inventory.get("error") or "All official warning center feeds unavailable; alert status cannot be verified.",
        )

    alerts: List[RegionalAlert] = []
    seen_keys: set[str] = set()
    cyclones = inventory.get("cyclones") or []
    disturbances = inventory.get("disturbances") or []

    for cyc in cyclones:
        wind_val = cyc.wind_speed_1min_kmh if cyc.wind_speed_1min_kmh is not None else cyc.wind_speed
        severity, color, msg_type = _classify_alert_severity(wind_val, cyc.category, is_disturbance=False)
        coord_str = _format_coord_pair(cyc.latitude, cyc.longitude)
        wind_note = (
            f"Max sustained winds ~{round(cyc.wind_speed)} km/h ({cyc.wind_averaging_period} avg)"
            if cyc.wind_speed is not None
            else "Sustained wind telemetry pending"
        )
        pres_note = f", central pressure {round(cyc.pressure)} hPa" if cyc.pressure is not None else ""
        issue_ts = cyc.advisory_issue_time or cyc.last_updated or now_str
        fcst_valid = cyc.forecast_track[-1].timestamp if getattr(cyc, "forecast_track", None) else None
        valid_ts = fcst_valid or _default_valid_until(issue_ts, hours=12) or cyc.observation_time or cyc.last_updated
        cid = (getattr(cyc, "canonical_id", None) or cyc.id or cyc.name).strip().upper()
        dkey = f"OFFICIAL:{cid}:{severity.upper()}"
        if dkey in seen_keys:
            continue
        seen_keys.add(dkey)

        alerts.append(
            RegionalAlert(
                region=f"{cyc.basin} — {cyc.name} ({cyc.id})",
                severity=severity,
                severity_color=color,
                message_type=msg_type,
                message_text=(
                    f"{cyc.category or 'Tropical Cyclone'} {cyc.name} located near {coord_str}. "
                    f"{wind_note}{pres_note}."
                ),
                affected_districts=[cyc.basin],
                safety_directives=_safety_directives_for_severity(severity, is_disturbance=False),
                source=cyc.source,
                issue_time=issue_ts,
                valid_time=valid_ts,
                dedup_key=dkey,
                cyclone_id=cid,
                basin=cyc.basin,
                intensity_code=(getattr(cyc, "normalized_category", None) or "UNKNOWN").upper(),
                alert_category="OFFICIAL_CYCLONE_WARNING",
                is_active=True,
                expired=False,
                first_seen_at=now_str,
                last_seen_at=now_str,
            )
        )

    for dist in disturbances:
        coord_str = _format_coord_pair(dist.latitude, dist.longitude)
        wind_note = f"Estimated winds ~{round(dist.wind_speed)} km/h." if dist.wind_speed is not None else "No closed gale-force winds reported."
        issue_ts = dist.advisory_issue_time or dist.last_updated or now_str
        valid_ts = _default_valid_until(issue_ts, hours=24) or dist.observation_time or dist.last_updated
        cid = (getattr(dist, "canonical_id", None) or dist.id or dist.name).strip().upper()
        dkey = f"DISTURBANCE:{cid}"
        if dkey in seen_keys:
            continue
        seen_keys.add(dkey)

        alerts.append(
            RegionalAlert(
                region=f"{dist.basin} — {dist.name} ({dist.id})",
                severity="Advisory",
                severity_color="yellow",
                message_type="Developing Disturbance Advisory",
                message_text=f"{dist.status} near {coord_str}. {wind_note}",
                affected_districts=[dist.basin],
                safety_directives=_safety_directives_for_severity("Advisory", is_disturbance=True),
                source=dist.source,
                issue_time=issue_ts,
                valid_time=valid_ts,
                dedup_key=dkey,
                cyclone_id=cid,
                basin=dist.basin,
                intensity_code="DISTURBANCE",
                alert_category="DEVELOPING_DISTURBANCE",
                is_active=True,
                expired=False,
                first_seen_at=now_str,
                last_seen_at=now_str,
            )
        )

    alerts.sort(key=lambda a: ALERT_HIERARCHY.get((a.severity or "").lower(), 0), reverse=True)
    highest = _determine_highest_alert(alerts)
    return AlertsResponse(
        status="ok",
        source=source_str,
        last_updated=now_str,
        highest_alert=highest,
        alerts=alerts,
        active_count=len(alerts),
        notification_channels=channels,
        error=inventory.get("error"),
    )


def _filter_alerts(
    alerts: List[RegionalAlert],
    basin: Optional[str] = None,
    severity: Optional[str] = None,
    intensity: Optional[str] = None,
) -> List[RegionalAlert]:
    out = list(alerts)
    if basin and basin.strip().upper() not in ("ALL", "GLOBAL"):
        bq = basin.strip().lower()
        out = [a for a in out if bq in (a.basin or a.region or "").lower()]
    if severity and severity.strip().upper() != "ALL":
        sq = severity.strip().lower()
        out = [a for a in out if (a.severity or "").lower() == sq]
    if intensity and intensity.strip().upper() != "ALL":
        iq = intensity.strip().upper()
        out = [a for a in out if (a.intensity_code or "").upper() == iq]
    return out


class AlertService:
    """Service providing verified cyclone bulletins derived from official warning-center feeds."""

    def __init__(self) -> None:
        self._dispatched_webhook_keys: set[str] = set()

    async def _maybe_dispatch_webhooks(self, alerts: List[RegionalAlert]) -> None:
        webhook_url = (settings.alert_webhook_url or "").strip()
        if not webhook_url:
            return
        high_alerts = [
            a for a in alerts
            if a.severity in ("Emergency", "Warning")
            and a.dedup_key
            and a.dedup_key not in self._dispatched_webhook_keys
        ]
        if not high_alerts:
            return
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                for al in high_alerts[:5]:
                    await client.post(
                        webhook_url,
                        json={
                            "service": "cyclosence-ai",
                            "dedup_key": al.dedup_key,
                            "severity": al.severity,
                            "region": al.region,
                            "basin": al.basin,
                            "category": al.alert_category,
                            "message": al.message_text,
                            "source": al.source,
                            "issue_time": al.issue_time,
                            "valid_time": al.valid_time,
                        },
                    )
                    if al.dedup_key:
                        self._dispatched_webhook_keys.add(al.dedup_key)
        except Exception as exc:
            logger.warning("Optional alert webhook dispatch failed: %s", exc)

    async def get_active_alerts(
        self,
        basin: Optional[str] = None,
        severity: Optional[str] = None,
        intensity: Optional[str] = None,
        include_history: bool = False,
    ) -> AlertsResponse:
        """
        Fetch active warnings and advisories from consolidated official warning-center feeds,
        persist deduplicated alert history, and apply optional basin/severity/intensity filters.
        """
        from app.services.track_store import track_store

        inventory = await get_all_active_official_cyclones()
        base_res = derive_alerts_from_inventory(inventory)

        is_available = base_res.status != "UNAVAILABLE"
        try:
            await track_store.upsert_alerts(
                [a.model_dump() for a in base_res.alerts],
                feed_available=is_available,
                observed_at=base_res.last_updated,
            )
        except Exception as exc:
            logger.debug("Alert history persistence skipped: %s", exc)

        if is_available and base_res.alerts:
            asyncio.create_task(self._maybe_dispatch_webhooks(base_res.alerts))

        filtered = _filter_alerts(base_res.alerts, basin=basin, severity=severity, intensity=intensity)
        history_items: List[RegionalAlert] = []
        if include_history:
            try:
                hist_rows = await track_store.get_alert_history(
                    basin=basin,
                    severity=severity,
                    intensity=intensity,
                    limit=50,
                )
                history_items = [RegionalAlert(**row) for row in hist_rows if not row.get("is_active", True)]
            except Exception as exc:
                logger.debug("Alert history query failed: %s", exc)

        base_res.alerts = filtered
        base_res.active_count = len(filtered)
        base_res.highest_alert = (
            "Unavailable" if not is_available else _determine_highest_alert(filtered)
        )
        base_res.history = history_items
        base_res.history_count = len(history_items)
        base_res.filters = {
            "basin": basin,
            "severity": severity,
            "intensity": intensity,
            "include_history": str(include_history).lower(),
        }
        return base_res


# Global service instance
alert_service = AlertService()
