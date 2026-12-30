"""
Cyclone API routes for:
1. Non-ML GFS Numerical Cyclone Detection & Tracking (Step 6)
2. Official Warning-Center Cyclone Telemetry & Observed Tracks (Step 5)
3. ML Cyclone Predictions (Placeholder / Inactive until trained)
"""

from __future__ import annotations

import re
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.security import require_admin_access
from app.ml.ai_vortex_detector import ai_vortex_detector
from app.ml.prediction_service import prediction_service
from app.schemas.cyclone import (
    ActiveCyclonesResponse,
    Cyclone,
    CycloneDetectionResponse,
    CyclonePredictionResponse,
    CycloneTrack,
    DetectedCyclone,
    DetectedCycloneTrack,
    IntensitySummaryResponse,
    OfficialValidationComparison,
)
from app.services.cyclone_detection_service import cyclone_detection_service
from app.services.cyclone_service import _ALLOWED_INTENSITY_FILTERS, cyclone_service
from app.services.polling_scheduler import polling_scheduler
from app.services.track_store import _parse_dt_utc, track_store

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
async def get_active_cyclones(
    intensity: Optional[str] = Query(None, description="Optional normalized intensity filter: TD | TS | STS | TY | STY | UNKNOWN | ALL"),
    basin: Optional[str] = Query(None, description="Optional ocean basin substring filter"),
) -> ActiveCyclonesResponse:
    """
    Retrieve list of all active official cyclone systems across global warning centers,
    optionally filtered by normalized display intensity or ocean basin.
    """
    if intensity is not None and intensity.strip():
        if intensity.strip().upper() not in _ALLOWED_INTENSITY_FILTERS:
            raise HTTPException(
                status_code=422,
                detail="Invalid intensity filter. Expected one of: STY, TY, STS, TS, TD, UNKNOWN, ALL.",
            )
    return await cyclone_service.get_active_cyclones(intensity=intensity, basin=basin)


@router.get(
    "/intensity-summary",
    response_model=IntensitySummaryResponse,
    response_model_by_alias=True,
    summary="Get Global 5-Level Cyclone Intensity Summary",
)
async def get_intensity_summary() -> IntensitySummaryResponse:
    """
    Retrieve global live cyclone counts across TD, TS, STS, TY, STY, unknown-intensity records,
    developing disturbances, ocean basins, and provider update telemetry.
    """
    return await cyclone_service.get_intensity_summary()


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


@router.get(
    "/prediction/candidate",
    summary="Get Phase 8 Candidate Multi-Horizon Track, Intensity, Q10/Q90 & Pressure Shadow Forecast",
)
async def get_cyclone_candidate_prediction(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
):
    """
    Versioned candidate prediction endpoint (Phase 8 v8.0.0-candidate, 244 features).
    Explicitly labeled as candidate shadow forecast (not official agency guidance).
    Production `/api/cyclone/prediction` remains unmodified on v3.2.0 unless promoted via gates.
    """
    from app.core.config import settings
    from app.ml.phase8_shadow_service import phase8_shadow_service
    from app.ml.promotion_manager import promotion_manager

    if not settings.phase8_candidate_shadow_enabled:
        return {
            "available": False,
            "status": "SHADOW_DISABLED",
            "isCandidate": True,
            "officialEndorsement": False,
            "reason": "Candidate shadow inference is disabled by configuration.",
            "predictions": [],
        }

    target_cyclone = await cyclone_service.get_current_cyclone(cyclone_id=cyclone_id)
    if not target_cyclone:
        return {
            "available": False,
            "status": "NO_ACTIVE_STORMS",
            "isCandidate": True,
            "officialEndorsement": False,
            "cycloneId": cyclone_id,
            "reason": (
                f"No active cyclone matching '{cyclone_id}' found in monitored basins"
                if cyclone_id else "No active cyclone currently monitored across official warning centers"
            ),
            "predictions": [],
        }

    res = await phase8_shadow_service.run_and_persist_shadow_for_cyclone(target_cyclone)
    res["deploymentState"] = promotion_manager.get_deployment_state()
    return res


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


# ═══════════════════════════════════════════════════════════════
# 5. PERSISTENT TRACK STORAGE & POLLING ENDPOINTS (PHASE 6)
# ═══════════════════════════════════════════════════════════════


def _validate_cyclone_id_param(cyclone_id: str) -> str:
    cleaned = (cyclone_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9 _.-]{2,48}", cleaned):
        raise HTTPException(status_code=422, detail="Invalid cyclone_id format.")
    return cleaned


@router.get(
    "/storage/status",
    summary="Get Persistent SQLite Track Store & Scheduler Status",
)
async def get_storage_and_polling_status():
    """Retrieve SQLite WAL database statistics, provider polling timestamps, worker heartbeat, and scheduler state."""
    storage = await track_store.get_storage_status()
    sched = polling_scheduler.get_scheduler_status()
    worker_meta = storage.get("worker") or {}
    worker_alive = bool(storage.get("worker_alive"))
    if worker_meta and not sched.get("activeJobs"):
        sched["activeJobs"] = worker_meta.get("activeJobs") or {}
    if worker_meta and not sched.get("startedAt"):
        sched["startedAt"] = worker_meta.get("startedAt")
    sched["running"] = bool(worker_alive or sched.get("running"))
    sched["workerAlive"] = worker_alive
    sched["feedHealth"] = storage.get("cyclone_feed_health", "STALE")
    sched["lastSuccessfulPollAt"] = storage.get("last_successful_poll_at")
    sched["pollAgeSeconds"] = storage.get("poll_age_seconds")
    sched["inStartupGrace"] = bool(storage.get("in_startup_grace"))
    storage["scheduler"] = sched
    return storage


@router.get(
    "/ai-candidates",
    summary="Get Isolated AI-Detected Potential Cyclonic Circulations (Unconfirmed)",
)
async def get_ai_vortex_candidates(
    basin: Optional[str] = Query(None, description="Optional basin filter"),
    status: Optional[str] = Query(
        None,
        description="Optional lifecycle filter: NEW_CANDIDATE|UNDER_OBSERVATION|DEVELOPING|MATCHED_TO_OFFICIAL_SYSTEM|REJECTED_NON_TROPICAL|DISSIPATED",
    ),
    include_closed: bool = Query(False, description="Include dissipated or rejected historical AI candidates"),
    limit: int = Query(50, ge=1, le=200),
):
    """
    Return unconfirmed AI-detected atmospheric vortices strictly separated from official active cyclones.
    NEVER inflates authoritative official cyclone counts.
    """
    candidates = await track_store.get_ai_candidates(
        include_closed=include_closed,
        basin=basin,
        status=status,
        limit=limit,
    )
    return {
        "status": "OK",
        "isOfficialInventory": False,
        "disclaimer": "Unconfirmed AI-detected atmospheric circulation candidates. Requires official warning-center verification before cyclone classification.",
        "count": len(candidates),
        "candidates": candidates,
        "modelVersion": "vortex-detector-1.0.0",
    }


@router.post(
    "/ai-candidates/scan",
    dependencies=[Depends(require_admin_access)],
    summary="Run Bounded Global Tropical AI Vortex Detection Scan",
)
async def run_ai_vortex_scan():
    """Execute one bounded global tropical environmental grid scan & reconcile candidate lifecycle state."""
    from app.services.official_sources import get_all_active_official_cyclones

    official_inv = await get_all_active_official_cyclones()
    return await ai_vortex_detector.scan_global_vortices(official_inventory=official_inv)


@router.get(
    "/ai-detector/evaluation",
    summary="Get Independent AI Vortex Detector Holdout Validation Metrics",
)
async def get_ai_detector_evaluation():
    """Return storm-wise chronological (2020-2026) evaluation report comparing physical baseline vs ML detector."""
    return ai_vortex_detector.get_evaluation_report()


@router.get(
    "/{cyclone_id}/history",
    summary="Get Stored Historical Track Fixes for a Cyclone",
)
async def get_stored_cyclone_history(
    cyclone_id: str,
    start_time: Optional[str] = Query(None, description="Inclusive ISO-8601 UTC start timestamp"),
    end_time: Optional[str] = Query(None, description="Inclusive ISO-8601 UTC end timestamp"),
    limit: int = Query(200, ge=1, le=1000, description="Maximum number of fixes returned"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
):
    """Retrieve chronological persisted observed fixes from SQLite for a given cyclone ID or alias."""
    cid = _validate_cyclone_id_param(cyclone_id)
    start_dt = _parse_dt_utc(start_time) if start_time else None
    end_dt = _parse_dt_utc(end_time) if end_time else None
    if start_time and start_dt is None:
        raise HTTPException(status_code=422, detail="Invalid start_time ISO-8601 UTC timestamp.")
    if end_time and end_dt is None:
        raise HTTPException(status_code=422, detail="Invalid end_time ISO-8601 UTC timestamp.")
    if start_dt and end_dt and start_dt > end_dt:
        raise HTTPException(status_code=422, detail="start_time must be earlier than or equal to end_time.")

    history = await track_store.get_cyclone_history(
        cid,
        start_time=start_time,
        end_time=end_time,
        limit=limit,
        offset=offset,
    )
    if history is None:
        raise HTTPException(status_code=404, detail=f"No stored track history found for cyclone '{cid}'.")
    return history


@router.get(
    "/{cyclone_id}/latest",
    summary="Get Latest Persisted Observation for a Cyclone",
)
async def get_stored_latest_observation(cyclone_id: str):
    """Retrieve the latest stored observation record for a cyclone ID or alias."""
    cid = _validate_cyclone_id_param(cyclone_id)
    latest = await track_store.get_latest_observation(cid)
    if latest is None:
        raise HTTPException(status_code=404, detail=f"No stored observation found for cyclone '{cid}'.")
    return latest


@router.get(
    "/{cyclone_id}/forecasts",
    summary="Get Stored Official Forecast Snapshots for a Cyclone",
)
async def get_stored_forecast_snapshots(
    cyclone_id: str,
    limit: int = Query(20, ge=1, le=100, description="Maximum number of advisory forecast snapshots"),
):
    """Retrieve official agency forecast snapshots stored separately from observed track history."""
    cid = _validate_cyclone_id_param(cyclone_id)
    snaps = await track_store.get_forecast_snapshots(cid, limit=limit)
    if snaps is None:
        raise HTTPException(status_code=404, detail=f"No stored forecast snapshots found for cyclone '{cid}'.")
    return snaps


@router.get(
    "/{cyclone_id}/intensity-history",
    summary="Get Stored Intensity Classification Progression for a Cyclone",
)
async def get_stored_intensity_history(cyclone_id: str):
    """Retrieve chronological intensity transitions (e.g. TD -> TS -> STS -> TY) preserved in SQLite."""
    cid = _validate_cyclone_id_param(cyclone_id)
    hist = await track_store.get_cyclone_intensity_history(cid)
    if hist is None:
        raise HTTPException(status_code=404, detail=f"No stored intensity history found for cyclone '{cid}'.")
    return hist

