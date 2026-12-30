"""
Pydantic schemas for alerts and warnings API responses.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class SafetyDirective(BaseModel):
    """A single safety instruction for a region."""

    icon: str = Field(..., description="Material Symbols icon name")
    text: str


class RegionalAlert(BaseModel):
    """Warning data for a specific coastal region."""

    region: str
    severity: str = Field(..., description="e.g. Emergency | Warning | Watch | Advisory")
    severity_color: str = Field("orange", description="red | orange | yellow | green")
    message_type: str = Field("Advisory Bulletin", description="e.g. Red Warning, Cyclone Watch, Advisory Bulletin")
    message_text: str
    affected_districts: List[str] = Field(default_factory=list)
    safety_directives: List[SafetyDirective] = Field(default_factory=list)
    source: Optional[str] = Field(None, description="Issuing agency e.g. IMD RSMC / NDMA")
    issue_time: Optional[str] = Field(None, description="Issue timestamp")
    valid_time: Optional[str] = Field(None, description="Valid through timestamp")
    dedup_key: Optional[str] = Field(None, description="Deterministic deduplication key")
    cyclone_id: Optional[str] = Field(None, description="Associated cyclone identifier")
    basin: Optional[str] = Field(None, description="Ocean basin")
    intensity_code: Optional[str] = Field(None, description="TD | TS | STS | TY | STY | UNKNOWN | DISTURBANCE")
    alert_category: str = Field(
        "OFFICIAL_CYCLONE_WARNING",
        description="OFFICIAL_CYCLONE_WARNING | DEVELOPING_DISTURBANCE | AI_ADVISORY_NOTE",
    )
    is_active: bool = True
    expired: bool = False
    first_seen_at: Optional[str] = None
    last_seen_at: Optional[str] = None


class AlertsResponse(BaseModel):
    """Response for /api/alerts."""

    status: str = Field("ok", description="ok | UNAVAILABLE")
    source: Optional[str] = Field("IMD / NDMA Official Bulletins", description="Issuing authority source")
    last_updated: str = Field(..., description="Timestamp of last verification")
    highest_alert: Optional[str] = Field("All Clear", description="Highest active alert: All Clear | Advisory | Watch | Warning | Emergency | None")
    alerts: List[RegionalAlert] = Field(default_factory=list)
    history: List[RegionalAlert] = Field(default_factory=list)
    active_count: int = 0
    history_count: int = 0
    filters: Dict[str, Optional[str]] = Field(default_factory=dict)
    notification_channels: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
