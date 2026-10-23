"""
Cyclone API routes for:
1. Non-ML GFS Numerical Cyclone Detection & Tracking (Step 6)
2. Official Warning-Center Cyclone Telemetry & Observed Tracks (Step 5)
3. ML Cyclone Predictions (Placeholder / Inactive until trained)
"""

from __future__ import annotations

from typing import List, Optional
from fastapi import APIRouter, HTTPException, Query

from app.ml.prediction_service import prediction_service
from app.schemas.cyclone import (
    ActiveCyclonesResponse,
    Cyclone,
    CycloneDetectionResponse,
    CyclonePredictionResponse,
    CycloneTrack,
    DetectedCyclone,
    DetectedCycloneTrack,
    OfficialValidationComparison,
)
from app.services.cyclone_detection_service import cyclone_detection_service
from app.services.cyclone_service import cyclone_service

router = APIRouter(prefix="/cyclone", tags=["Cyclone Tracking & Detection"])

# ═══════════════════════════════════════════════════════════════

@router.get(
    "/detected",
    response_model=CycloneDetectionResponse,
    response_model_by_alias=True,
    summary="Run GFS Non-ML Cyclone Detection Pipeline",
)
async def get_detected_cyclones(
    north: Optional[float] = Query(None, description="North latitude bound (-90 to 90)"),
    south: Optional[float] = Query(None, description="South latitude bound (-90 to 90)"),
    east: Optional[float] = Query(None, description="East longitude bound (-180 to 180)"),
    west: Optional[float] = Query(None, description="West longitude bound (-180 to 180)"),
    min_score: float = Query(30.0, description="Minimum detection score threshold (0-100%)"),
    forecast_hour: int = Query(0, description="GFS forecast milestone hour (0=Analysis)"),
) -> CycloneDetectionResponse:
    """
    Executes the pure non-ML meteorological detection algorithm on live GFS numerical fields.
    Extracts pressure minima, validates low-level circulation and 850 hPa vorticity,
    computes model-derived intensity, associates tracks, and cross-validates against official centers.
    """
    region = None
    if all(v is not None for v in (north, south, east, west)):
        region = {"north": north, "south": south, "east": east, "west": west}

    return await cyclone_detection_service.detect_cyclones(
        region=region,
        min_score=min_score,
        forecast_hour=forecast_hour,
    )


@router.get(
    "/detected/validation",
    response_model=List[OfficialValidationComparison],
    response_model_by_alias=True,
    summary="Compare GFS Detected Candidates with Official Warning Center Positions",
)
async def get_detection_validation(
    north: Optional[float] = Query(None),
    south: Optional[float] = Query(None),
    east: Optional[float] = Query(None),
    west: Optional[float] = Query(None),
) -> List[OfficialValidationComparison]:
    """
    Evaluates detection error (Great-Circle distance error in km and nm)
    between GFS-detected candidate centers and live official agency positions (NHC / IMD).
    """
    region = None
    if all(v is not None for v in (north, south, east, west)):
        region = {"north": north, "south": south, "east": east, "west": west}
    res = await cyclone_detection_service.detect_cyclones(region=region)
    return res.validation or []


@router.get(
    "/detected/{track_id}",
    response_model=DetectedCyclone,
    response_model_by_alias=True,
    summary="Get Specific Detected System Details",
)
async def get_detected_cyclone_by_id(track_id: str) -> DetectedCyclone:
    """
    Retrieve single detected cyclone candidate by its stable track ID.
    """
    cyc = await cyclone_detection_service.get_detected_cyclone_by_id(track_id)
    if not cyc:
        raise HTTPException(status_code=404, detail=f"Detected system '{track_id}' not found in active GFS analysis.")
    return cyc


@router.get(
    "/detected/{track_id}/track",
    response_model=DetectedCycloneTrack,
    response_model_by_alias=True,
    summary="Get Historical GFS Detection Track",
)
async def get_detected_cyclone_track(track_id: str) -> DetectedCycloneTrack:
    """
    Retrieve historical detection observation points along a GFS-derived track.
    """
    return await cyclone_detection_service.get_detected_track(track_id)


# ═══════════════════════════════════════════════════════════════
# 2. OFFICIAL WARNING-CENTER ENDPOINTS (STEP 5)
# ═══════════════════════════════════════════════════════════════

@router.get(
    "/current",
    response_model=Optional[Cyclone],
    response_model_by_alias=True,
    summary="Get Current Primary Active Cyclone Telemetry",
)
async def get_current_cyclone(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> Optional[Cyclone]:
    """
    Retrieve current active cyclone telemetry from official feeds (IMD, NHC, JTWC).
    Returns null when no active tropical storm is present in monitored basins.
    """
    return await cyclone_service.get_current_cyclone(cyclone_id=cyclone_id)


@router.get(
    "/active",
    response_model=ActiveCyclonesResponse,
    response_model_by_alias=True,
    summary="Get All Active Official Cyclones",
)
async def get_active_cyclones() -> ActiveCyclonesResponse:
    """
    Retrieve list of all active official cyclone systems across global warning centers.
    """
    return await cyclone_service.get_active_cyclones()


@router.get(
    "/track",
    response_model=CycloneTrack,
    response_model_by_alias=True,
    summary="Get Official Observed & Forecast Track",
)
async def get_cyclone_track(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> CycloneTrack:
    """
    Retrieve chronological past observed positions, projected forecast track, and uncertainty cone.
    """
    return await cyclone_service.get_cyclone_track(cyclone_id=cyclone_id)


# ═══════════════════════════════════════════════════════════════
# 3. CYCLOSENCE MODEL FORECAST (PHASE 4.2B LIVE INFERENCE)
# ═══════════════════════════════════════════════════════════════

@router.get(
    "/prediction",
    response_model=CyclonePredictionResponse,
    response_model_by_alias=True,
    summary="Get Cyclosence Model Forecast Trajectory Predictions",
)
async def get_cyclone_prediction(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> CyclonePredictionResponse:
    """
    Retrieve Cyclosence Model Forecast trajectory predictions produced by the trained
    multi-horizon ML track ensemble (+6h, +12h, +24h, +48h, +72h).
    """
    return await prediction_service.get_prediction(cyclone_id=cyclone_id)


# ═══════════════════════════════════════════════════════════════
# 4. OFFLINE HISTORICAL MODEL EVALUATION TRACKS (TEST STORMS 2001-2008)
# ═══════════════════════════════════════════════════════════════

@router.get(
    "/historical-model-tracks",
    summary="Get Offline Historical Model-Tracked Cyclones (Unseen Test Storms 2001-2008)",
)
async def get_historical_model_tracks(
    search: Optional[str] = Query(None, description="Search term for cyclone name, year, or basin"),
):
    """
    Retrieve offline historical model predictions and actual tracks for unseen test storms (2001-2008).
    Includes multi-horizon (6h, 12h, 24h, 48h, 72h) coordinates, error metrics, and persistence baselines.
    """
    import json
    from pathlib import Path
    eval_file = Path(__file__).resolve().parent.parent.parent.parent / "data" / "evaluation" / "model_tracked_cyclones.json"
    if not eval_file.exists():
        raise HTTPException(status_code=404, detail="Historical model tracks evaluation file not found.")

    with open(eval_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    if search:
        s_lower = search.strip().lower()
        data["cyclones"] = [
            c for c in data.get("cyclones", [])
            if s_lower in c.get("name", "").lower()
            or s_lower in str(c.get("year", ""))
            or s_lower in c.get("basin", "").lower()
            or s_lower in c.get("display_title", "").lower()
        ]
        data["metadata"]["total_tracked_storms"] = len(data["cyclones"])

    return data

