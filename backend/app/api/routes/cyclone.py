"""
Cyclone API routes for current active storm telemetry, tracking projections, and ML predictions.
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Query

from app.ml.prediction_service import prediction_service
from app.schemas.cyclone import Cyclone, CyclonePredictionResponse, CycloneTrack
from app.services.cyclone_service import cyclone_service

router = APIRouter(prefix="/cyclone", tags=["Cyclone Tracking"])


@router.get(
    "/current",
    response_model=Optional[Cyclone],
    response_model_by_alias=True,
    summary="Get Current Active Cyclone Telemetry",
)
async def get_current_cyclone(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> Optional[Cyclone]:
    """
    Retrieve current active cyclone telemetry.
    Returns null when no active tropical storm is present.
    """
    return cyclone_service.get_current_cyclone(cyclone_id=cyclone_id)


@router.get(
    "/track",
    response_model=CycloneTrack,
    response_model_by_alias=True,
    summary="Get Cyclone Track & Uncertainty Cone",
)
async def get_cyclone_track(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> CycloneTrack:
    """
    Retrieve chronological past observed positions, projected forecast track, and uncertainty cone.
    """
    return cyclone_service.get_cyclone_track(cyclone_id=cyclone_id)


@router.get(
    "/prediction",
    response_model=CyclonePredictionResponse,
    response_model_by_alias=True,
    summary="Get ML Cyclone Trajectory Predictions",
)
async def get_cyclone_prediction(
    cyclone_id: Optional[str] = Query(None, description="Optional target cyclone identifier"),
) -> CyclonePredictionResponse:
    """
    Retrieve AI model trajectory predictions produced by the trained ML model.
    Returns available=False when no trained model weights exist in the registry.
    """
    return prediction_service.get_prediction(cyclone_id=cyclone_id)

