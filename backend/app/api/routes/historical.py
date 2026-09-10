"""
Historical archive and model reliability routes.
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Query

from app.schemas.historical import HistoricalResponse
from app.services.historical_service import historical_service

router = APIRouter(tags=["Historical Archive"])


@router.get("/historical", response_model=HistoricalResponse, summary="Filter Historical Cyclone Records")
async def get_historical_cyclones(
    region: Optional[str] = Query(None, description="Basin/region e.g. Bay of Bengal, Arabian Sea"),
    category: Optional[str] = Query(None, description="Category name or code e.g. SuCS, ESCS"),
    year: Optional[int] = Query(None, description="Specific calendar year"),
) -> HistoricalResponse:
    """Retrieve archived cyclone events along with recorded tracks and prediction accuracy scores."""
    return historical_service.get_historical_records(region=region, category=category, year=year)
