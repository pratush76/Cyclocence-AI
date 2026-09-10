"""
Cyclone AI — NOAA GFS Meteorological Data Schemas

Pydantic models for normalized NOAA GFS grid data,
field metadata, and API response structures.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field


class MetFieldMeta(BaseModel):
    """Metadata for a single meteorological field/variable."""
    parameter: str = Field(..., description="GFS variable short name (e.g., PRMSL, UGRD, VGRD, TMP)")
    level: str = Field(..., description="Vertical level string (e.g., 'mean sea level', '10 m above ground', '850 mb')")
    unit: str = Field("", description="Physical unit (e.g., Pa, m/s, K, %)")
    description: str = Field("", description="Human-readable description")


class MetGridInfo(BaseModel):
    """Geographic grid specification."""
    north: float
    south: float
    east: float
    west: float
    nlat: Optional[int] = Field(None, description="Number of latitude grid points")
    nlon: Optional[int] = Field(None, description="Number of longitude grid points")
    resolution: float = Field(0.25, description="Grid spacing in degrees")


class MetFieldData(BaseModel):
    """A single parsed meteorological field with grid values."""
    parameter: str
    level: str
    unit: str
    description: str
    grid: MetGridInfo
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    mean_value: Optional[float] = None
    sample_lat: Optional[float] = None
    sample_lon: Optional[float] = None
    sample_value: Optional[float] = None
    shape: list[int] = Field(default_factory=list, description="[nlat, nlon]")
    missing_count: int = 0
    total_points: int = 0


class MetRunInfo(BaseModel):
    """NOAA GFS model run identification."""
    source: str = "NOAA"
    model: str = "GFS"
    resolution: float = 0.25
    run_time: str = Field(..., description="Model run initialization time ISO8601")
    valid_time: str = Field(..., description="Forecast valid time ISO8601")
    forecast_hour: int = Field(0, description="Forecast hour offset from run_time")
    cycle: str = Field("00", description="GFS run cycle (00, 06, 12, 18)")


class MetStatusResponse(BaseModel):
    """Response for GET /api/meteorology/status."""
    available: bool = False
    source: str = "NOAA"
    model: str = "GFS"
    resolution: float = 0.25
    run_time: Optional[str] = None
    latest_valid_time: Optional[str] = None
    cycle: Optional[str] = None
    forecast_hour: int = 0
    region: Optional[MetGridInfo] = None
    fields: dict[str, bool] = Field(default_factory=dict)
    error: Optional[str] = None
    cached: bool = False


class MetFieldResponse(BaseModel):
    """Response for GET /api/meteorology/field."""
    available: bool = False
    run: Optional[MetRunInfo] = None
    field: Optional[MetFieldData] = None
    error: Optional[str] = None
    cached: bool = False


class MetPointResponse(BaseModel):
    """Response for GET /api/meteorology/point — nearest grid-point lookup."""
    available: bool = False
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    grid_latitude: Optional[float] = None
    grid_longitude: Optional[float] = None
    parameter: Optional[str] = None
    level: Optional[str] = None
    value: Optional[float] = None
    unit: Optional[str] = None
    run: Optional[MetRunInfo] = None
    error: Optional[str] = None
