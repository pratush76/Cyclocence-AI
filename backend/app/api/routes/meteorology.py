"""
Cyclone AI — NOAA GFS Operational Meteorology API Routes

Endpoints:
  GET /api/meteorology/status     - Operational status & field availability of latest GFS run
  GET /api/meteorology/field      - Field metadata, statistical summary, and bounds
  GET /api/meteorology/point      - Nearest real grid-point lookup for a coordinate
  GET /api/meteorology/parameters - List of supported meteorological parameters
"""

from __future__ import annotations

import logging
from typing import Optional
from fastapi import APIRouter, Query, HTTPException

from app.schemas.meteorology import (
    MetStatusResponse,
    MetFieldResponse,
    MetPointResponse,
)
from app.services.meteorological_service import (
    get_meteorological_status,
    get_meteorological_field,
    get_meteorological_point,
    get_available_parameters,
)

logger = logging.getLogger("cyclone_api.meteorology")

router = APIRouter(prefix="/meteorology", tags=["Meteorology — NOAA GFS"])


@router.get("/status", response_model=MetStatusResponse)
async def meteorology_status(
    forecast_hour: int = Query(0, ge=0, le=384, description="Forecast hour offset (0, 3, 6, ...)"),
    north: Optional[float] = Query(None, ge=-90.0, le=90.0),
    south: Optional[float] = Query(None, ge=-90.0, le=90.0),
    east: Optional[float] = Query(None, ge=-180.0, le=180.0),
    west: Optional[float] = Query(None, ge=-180.0, le=180.0),
):
    """
    Get operational availability and field readiness from the latest NOAA GFS model run.
    Never returns fake data.
    """
    region = None
    if all(v is not None for v in [north, south, east, west]):
        region = {"north": north, "south": south, "east": east, "west": west}

    result = await get_meteorological_status(region=region, forecast_hour=forecast_hour)
    return result


@router.get("/field", response_model=MetFieldResponse)
async def meteorology_field(
    parameter: str = Query(..., description="Parameter key, e.g. prmsl, ugrd_10m, vgrd_10m, tmp_2m, rh_2m"),
    forecast_hour: int = Query(0, ge=0, le=384, description="Forecast hour offset"),
    north: Optional[float] = Query(None, ge=-90.0, le=90.0),
    south: Optional[float] = Query(None, ge=-90.0, le=90.0),
    east: Optional[float] = Query(None, ge=-180.0, le=180.0),
    west: Optional[float] = Query(None, ge=-180.0, le=180.0),
):
    """
    Retrieve real meteorological field summary statistics and grid bounds for a variable.
    """
    region = None
    if all(v is not None for v in [north, south, east, west]):
        region = {"north": north, "south": south, "east": east, "west": west}

    result = await get_meteorological_field(parameter=parameter, region=region, forecast_hour=forecast_hour)
    if not result.get("available") and "error" in result:
        # If unknown parameter
        if "Unknown parameter" in result.get("error", ""):
            raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/point", response_model=MetPointResponse)
async def meteorology_point(
    parameter: str = Query(..., description="Parameter key, e.g. prmsl, ugrd_10m, tmp_2m"),
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Target latitude in degrees"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Target longitude in degrees"),
    forecast_hour: int = Query(0, ge=0, le=384, description="Forecast hour offset"),
):
    """
    Query the nearest actual grid-point value from NOAA GFS at source resolution (0.25°).
    """
    result = await get_meteorological_point(
        parameter=parameter,
        latitude=latitude,
        longitude=longitude,
        forecast_hour=forecast_hour,
    )
    if not result.get("available") and "error" in result:
        if "Unknown parameter" in result.get("error", ""):
            raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/parameters")
async def meteorology_parameters():
    """
    List all supported NOAA GFS parameters with vertical levels and units.
    """
    return {"parameters": get_available_parameters()}
