"""
Core configuration — loads all settings from environment variables.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ensure backend/.env is located reliably regardless of current working directory
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
_BACKEND_ENV = _BACKEND_DIR / ".env"
_WORKSPACE_ENV = _BACKEND_DIR.parent / ".env"


class Settings(BaseSettings):
    """Application-wide settings, populated from the .env file."""

    model_config = SettingsConfigDict(
        env_file=(_BACKEND_ENV, _WORKSPACE_ENV, ".env", "backend/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Server ──
    app_env: str = "development"
    app_debug: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # ── CORS ──
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    # ── Windy API Keys (Backend-only secrets) ──
    windy_api_key: str = Field(default="", validation_alias="WINDY_API_KEY")
    windy_map_api_key: str = Field(default="", validation_alias="WINDY_MAP_API_KEY")
    windy_point_forecast_api_key: str = Field(default="", validation_alias="WINDY_POINT_FORECAST_API_KEY")
    windy_api_base_url: str = Field(
        default="https://api.windy.com/api/point-forecast/v2",
        validation_alias="WINDY_API_BASE_URL",
    )

    @property
    def effective_windy_point_forecast_key(self) -> str:
        """Point forecast API key from backend environment."""
        return (self.windy_point_forecast_api_key or self.windy_api_key or "").strip()

    @property
    def point_forecast_configured(self) -> bool:
        """Returns True if a valid Windy Point Forecast key is present."""
        return bool(self.effective_windy_point_forecast_key)

    @property
    def weather_configured(self) -> bool:
        return self.point_forecast_configured

    # ── Live Cameras API Keys (Backend-only secrets) ──
    windy_webcams_api_key: str = Field(default="", validation_alias="WINDY_WEBCAMS_API_KEY")
    mapillary_access_token: str = Field(default="", validation_alias="MAPILLARY_ACCESS_TOKEN")
    youtube_api_key: str = Field(default="", validation_alias="YOUTUBE_API_KEY")

    @property
    def windy_configured(self) -> bool:
        """Safe boolean check: whether WINDY_WEBCAMS_API_KEY is configured."""
        return bool(self.windy_webcams_api_key and self.windy_webcams_api_key.strip())

    @property
    def windy_webcams_available(self) -> bool:
        return self.windy_configured

    @property
    def mapillary_available(self) -> bool:
        return bool(self.mapillary_access_token and self.mapillary_access_token.strip())

    @property
    def youtube_available(self) -> bool:
        return bool(self.youtube_api_key and self.youtube_api_key.strip())

    # ── Open-Meteo (Primary Weather Data Source) ──
    open_meteo_base_url: str = Field(
        default="https://api.open-meteo.com/v1/forecast",
        validation_alias="OPEN_METEO_BASE_URL",
    )
    open_meteo_marine_url: str = Field(
        default="https://marine-api.open-meteo.com/v1/marine",
        validation_alias="OPEN_METEO_MARINE_URL",
    )
    open_meteo_air_quality_url: str = Field(
        default="https://air-quality-api.open-meteo.com/v1/air-quality",
        validation_alias="OPEN_METEO_AIR_QUALITY_URL",
    )
    weather_cache_ttl_seconds: int = Field(default=300, validation_alias="WEATHER_CACHE_TTL_SECONDS")

    # ── ML ──
    ml_models_dir: str = "./ml_models"
    ml_default_model: str = "cyclone_track_v1"


# Singleton instance — import this everywhere
settings = Settings()
