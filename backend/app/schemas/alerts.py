"""
Pydantic schemas for alerts and warnings API responses.
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class SafetyDirective(BaseModel):
    """A single safety instruction for a region."""

    icon: str = Field(..., description="Material Symbols icon name")
    text: str


class RegionalAlert(BaseModel):
    """Warning data for a specific coastal region."""

    region: str
    severity: str = Field(..., description="e.g. CRITICAL, HIGH ALERT, ADVISORY")
    severity_color: str = Field(..., description="red | orange | yellow | green")
    message_type: str = Field(..., description="e.g. Red Message, Orange Message")
    message_text: str
    affected_districts: List[str]
    safety_directives: List[SafetyDirective]


class AlertsResponse(BaseModel):
    """Response for /api/alerts."""

    status: str = "ok"
    source: str
    last_updated: str
    alerts: List[RegionalAlert]
