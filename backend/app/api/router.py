"""
Master API router aggregating all versioned or functional sub-routers.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import alerts, cameras, cyclone, health, historical, meteorology, weather

api_router = APIRouter(prefix="/api")

api_router.include_router(health.router)
api_router.include_router(weather.router)
api_router.include_router(cyclone.router)
api_router.include_router(alerts.router)
api_router.include_router(historical.router)
api_router.include_router(cameras.router)
api_router.include_router(meteorology.router)
