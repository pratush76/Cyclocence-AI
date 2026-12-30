"""
Master API router aggregating all versioned or functional sub-routers.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import alerts, cameras, cyclone, health, historical, meteorology, model, system, weather
from app.schemas.cyclone import ActiveCyclonesResponse

api_router = APIRouter(prefix="/api")

api_router.include_router(health.router)
api_router.include_router(model.router)
api_router.include_router(weather.router)
api_router.include_router(cyclone.router)
api_router.include_router(alerts.router)
api_router.include_router(historical.router)
api_router.include_router(cameras.router)
api_router.include_router(meteorology.router)
api_router.include_router(system.router)

# Plural route alias /api/cyclones/active
api_router.add_api_route(
    "/cyclones/active",
    cyclone.get_active_cyclones,
    methods=["GET"],
    response_model=ActiveCyclonesResponse,
    response_model_by_alias=True,
    summary="Get All Active Official Cyclones (Plural Endpoint)",
    tags=["Cyclone Tracking & Detection"],
)
