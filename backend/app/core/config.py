"""
Core configuration — loads all settings from environment variables.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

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
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174"
    )
    cors_origin_regex: str = ""

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def effective_cors_origin_regex(self) -> Optional[str]:
        explicit = self.cors_origin_regex.strip()
        if explicit:
            return explicit
        if self.app_env.strip().lower() in {"development", "dev", "local", "test"}:
            return r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$"
        return None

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
    env_fetch_budget_seconds: float = Field(default=6.0, validation_alias="ENV_FETCH_BUDGET_SECONDS")
    env_cache_ttl_seconds: int = Field(default=900, validation_alias="ENV_CACHE_TTL_SECONDS")
    prediction_cache_ttl_seconds: int = Field(default=300, validation_alias="PREDICTION_CACHE_TTL_SECONDS")

    # ── Official Cyclone Feeds ──
    jtwc_kmz_timeout_seconds: float = Field(default=15.0, validation_alias="JTWC_KMZ_TIMEOUT_SECONDS")
    jtwc_kmz_max_retries: int = Field(default=2, validation_alias="JTWC_KMZ_MAX_RETRIES")
    jtwc_kmz_total_budget_seconds: float = Field(default=18.0, validation_alias="JTWC_KMZ_TOTAL_BUDGET_SECONDS")
    jtwc_total_request_budget_seconds: float = Field(default=25.0, validation_alias="JTWC_TOTAL_REQUEST_BUDGET_SECONDS")

    # ── Persistent Track Storage & Scheduled Polling (Phase 6) ──
    track_db_path: str = Field(default="./data/cyclosence_tracks.db", validation_alias="TRACK_DB_PATH")
    polling_enabled: bool = Field(default=True, validation_alias="POLLING_ENABLED")
    poll_interval_nhc_seconds: int = Field(default=600, validation_alias="POLL_INTERVAL_NHC_SECONDS")
    poll_interval_jtwc_seconds: int = Field(default=900, validation_alias="POLL_INTERVAL_JTWC_SECONDS")
    poll_interval_imd_seconds: int = Field(default=900, validation_alias="POLL_INTERVAL_IMD_SECONDS")
    poll_interval_jma_seconds: int = Field(default=900, validation_alias="POLL_INTERVAL_JMA_SECONDS")
    poll_interval_supplementary_seconds: int = Field(default=1800, validation_alias="POLL_INTERVAL_SUPPLEMENTARY_SECONDS")
    poll_interval_regional_probe_seconds: int = Field(default=3600, validation_alias="POLL_INTERVAL_REGIONAL_PROBE_SECONDS")
    synoptic_backfill_interval_seconds: int = Field(default=21600, validation_alias="SYNOPTIC_BACKFILL_INTERVAL_SECONDS")

    @property
    def resolved_track_db_path(self) -> Path:
        """Resolve SQLite track database path relative to backend directory regardless of CWD."""
        p = Path(self.track_db_path)
        if not p.is_absolute():
            p = _BACKEND_DIR / p
        return p.resolve()

    # ── ML & Controlled Promotion Feature Flags (Phase 9) ──
    ml_models_dir: str = "./ml_models"
    ml_default_model: str = "cyclone_track_v1"
    phase8_candidate_shadow_enabled: bool = Field(default=True, validation_alias="PHASE8_CANDIDATE_SHADOW_ENABLED")
    phase8_promote_track: bool = Field(default=False, validation_alias="PHASE8_PROMOTE_TRACK")
    phase8_promote_intensity: bool = Field(default=False, validation_alias="PHASE8_PROMOTE_INTENSITY")
    phase8_promoted_track_horizons: str = Field(default="", validation_alias="PHASE8_PROMOTED_TRACK_HORIZONS")
    phase8_promoted_intensity_horizons: str = Field(default="", validation_alias="PHASE8_PROMOTED_INTENSITY_HORIZONS")

    # ── Production Security, Rate Limiting, Alerts & Disaster Recovery (Phase 10) ──
    admin_api_key: str = Field(default="", validation_alias="ADMIN_API_KEY")
    rate_limit_rpm: int = Field(default=180, validation_alias="RATE_LIMIT_RPM")
    alert_webhook_url: str = Field(default="", validation_alias="ALERT_WEBHOOK_URL")
    backup_dir: str = Field(default="./data/backups", validation_alias="BACKUP_DIR")
    backup_retention_count: int = Field(default=14, validation_alias="BACKUP_RETENTION_COUNT")
    serve_frontend_dist: bool = Field(default=False, validation_alias="SERVE_FRONTEND_DIST")

    # ── Logging & Persistent Worker Heartbeat (Phase 11) ──
    log_dir: str = Field(default="./logs", validation_alias="LOG_DIR")
    log_to_file: bool = Field(default=True, validation_alias="LOG_TO_FILE")
    log_max_bytes: int = Field(default=10_485_760, validation_alias="LOG_MAX_BYTES")
    log_backup_count: int = Field(default=7, validation_alias="LOG_BACKUP_COUNT")
    worker_heartbeat_interval_seconds: int = Field(default=30, validation_alias="WORKER_HEARTBEAT_INTERVAL_SECONDS")
    worker_heartbeat_stale_seconds: int = Field(default=120, validation_alias="WORKER_HEARTBEAT_STALE_SECONDS")
    core_poll_stale_seconds: int = Field(default=2100, validation_alias="CORE_POLL_STALE_SECONDS")
    startup_grace_seconds: int = Field(default=90, validation_alias="STARTUP_GRACE_SECONDS")

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def resolved_backup_dir(self) -> Path:
        p = Path(self.backup_dir)
        if not p.is_absolute():
            p = _BACKEND_DIR / p
        return p.resolve()

    @property
    def resolved_log_dir(self) -> Path:
        p = Path(self.log_dir)
        if not p.is_absolute():
            p = _BACKEND_DIR / p
        return p.resolve()


# Singleton instance — import this everywhere
settings = Settings()
