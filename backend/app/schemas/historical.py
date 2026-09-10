"""
Pydantic schemas for historical cyclone archive and prediction comparison.
"""

from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class HistoricalCycloneRecord(BaseModel):
    """A historical cyclone event record with prediction accuracy telemetry."""

    id: str
    name: str
    category_code: str
    category_name: str
    dates: str
    region: str
    year: int
    max_wind_kmh: str
    lowest_pressure_hpa: str
    landfall_point: str
    prediction_accuracy_pct: str
    actual_track_url: Optional[str] = None
    predicted_track_url: Optional[str] = None
    border_primary: bool = False


class HistoricalResponse(BaseModel):
    """Response wrapper for /api/historical."""

    status: str = "ok"
    source: str
    total_records: int
    records: List[HistoricalCycloneRecord]
