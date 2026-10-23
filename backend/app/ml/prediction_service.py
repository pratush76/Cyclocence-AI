"""
CYCLONE AI — LIVE TRACK MODEL PREDICTION SERVICE (PHASE 4.2B)

Executes multi-horizon trajectory inference (+6h, +12h, +24h, +48h, +72h)
using the 5 trained HistGradientBoosting displacement regressors:
- backend/ml_models/track/track_6h.joblib
- backend/ml_models/track/track_12h.joblib
- backend/ml_models/track/track_24h.joblib
- backend/ml_models/track/track_48h.joblib
- backend/ml_models/track/track_72h.joblib

Strict Architectural Guarantees:
1. NEVER invents fake/synthetic coordinates or mock predictions.
2. Uses the verified 211-feature live feature adapter (Phase 4.2A).
3. Requires at least 5 sequential 6-hourly observations (t-24h to t0).
4. Strictly enforces coordinate bounds [-90, 90] and dateline wrapping [-180, 180].
5. Attaches full provenance: storm ID/name, forecast origin, model version,
   feature schema version, observed source, and environmental source.
6. Does NOT label predictions as 'Official' or 'AI Prediction'. Strictly uses
   'Cyclosence Model Forecast' or 'Model Forecast'.
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import time
import joblib
import numpy as np

from app.core.config import settings
from app.ml.live_feature_adapter import (
    live_feature_adapter,
    wrap_longitude,
    isValidCoord,
    ENV_FIELD_NAMES,
)
from app.schemas.cyclone import (
    Cyclone,
    CyclonePredictionResponse,
    ModelPredictionPoint,
    PredictionModelInfo,
)
from app.services.weather_service import weather_service

logger = logging.getLogger("cyclone_api.ml_prediction")

TARGET_HORIZONS = ["6h", "12h", "24h", "48h", "72h"]
HORIZON_HOURS = {"6h": 6, "12h": 12, "24h": 24, "48h": 48, "72h": 72}
MODEL_VERSION = "3.2.0"
FEATURE_SCHEMA_VERSION = "3.2.0 (211 features)"


class PredictionService:
    """
    Production Live ML Prediction Service for tropical cyclone trajectory forecasting.
    Loads and serves predictions from multi-horizon track models.
    """

    def __init__(self) -> None:
        self.models_dir: Path = self._resolve_models_dir()
        self.models: Dict[str, Dict[str, Any]] = {}
        self._is_loaded: bool = False
        self._load_error: Optional[str] = None
        self._prediction_cache: Dict[str, Tuple[float, CyclonePredictionResponse]] = {}
        self._cache_ttl_seconds: float = 300.0

    def _resolve_models_dir(self) -> Path:
        """Resolve absolute path to backend/ml_models/track directory."""
        backend_root = Path(__file__).resolve().parent.parent.parent
        track_dir = backend_root / "ml_models" / "track"
        if track_dir.exists() and track_dir.is_dir():
            return track_dir
        # Fallback to configured settings path
        cfg_dir = Path(settings.ml_models_dir)
        if not cfg_dir.is_absolute():
            cfg_dir = backend_root / settings.ml_models_dir
        if (cfg_dir / "track").exists():
            return cfg_dir / "track"
        return cfg_dir

    @property
    def is_model_available(self) -> bool:
        """Return True if all 5 multi-horizon model artifacts exist on disk."""
        if self._is_loaded and len(self.models) == len(TARGET_HORIZONS):
            return True
        for h in TARGET_HORIZONS:
            p = self.models_dir / f"track_{h}.joblib"
            if not p.exists() or p.stat().st_size == 0:
                return False
        return True

    def get_model_info(self) -> PredictionModelInfo:
        """Return metadata describing the registered multi-horizon track models."""
        return PredictionModelInfo(
            name="CyclosenceTrackEnsemble",
            version=MODEL_VERSION,
            horizons=TARGET_HORIZONS,
            num_features=211,
            algorithm="HistGradientBoostingRegressor",
        )

    def load_models(self) -> bool:
        """
        Load all 5 multi-horizon models from backend/ml_models/track/.
        Returns True if all models loaded successfully.
        """
        if self._is_loaded and len(self.models) == len(TARGET_HORIZONS):
            return True

        logger.info("Loading Cyclosence ML track models from: %s", self.models_dir)
        loaded = {}
        try:
            for h in TARGET_HORIZONS:
                path = self.models_dir / f"track_{h}.joblib"
                if not path.exists():
                    raise FileNotFoundError(f"Missing required model checkpoint: {path}")

                bundle = joblib.load(path)
                if not isinstance(bundle, dict) or "lat_model" not in bundle or "lon_model" not in bundle:
                    raise ValueError(f"Corrupt or invalid model bundle at {path}")

                loaded[h] = bundle

            self.models = loaded
            self._is_loaded = True
            self._load_error = None
            logger.info("Successfully loaded all %d track forecast models (6h to 72h).", len(loaded))
            return True
        except Exception as exc:
            logger.error("Failed to load ML track models: %s", exc, exc_info=True)
            self._is_loaded = False
            self.models = {}
            self._load_error = str(exc)
            return False

    async def fetch_environmental_t0(
        self,
        latitude: float,
        longitude: float,
        timeout_seconds: float = 3.5,
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """
        Fetch live ambient environmental parameters at cyclone position t0.
        Uses Open-Meteo atmospheric and marine feeds.
        If fetch times out or fails, returns (None, source_description) gracefully;
        the live feature adapter natively applies NaN missingness and paired flags.
        """
        env_dict: Dict[str, Any] = {}
        source_desc = "Open-Meteo GFS/IFS Numerical Fields"

        try:
            async with asyncio.timeout(timeout_seconds):
                # 1. Atmospheric Surface & MSLP forecast
                fc_task = weather_service.get_forecast(latitude, longitude)
                # 2. Isobaric Pressure Levels (850 hPa and 500 hPa)
                pl_task = weather_service.get_pressure_level_forecast(
                    latitude, longitude, levels=[850, 500]
                )

                fc_res, pl_res = await asyncio.gather(fc_task, pl_task, return_exceptions=True)

                # Process surface & marine variables
                if not isinstance(fc_res, Exception) and fc_res and fc_res.status == "ok":
                    if fc_res.current:
                        env_dict["environmental_mslp_hpa"] = fc_res.current.pressure_msl
                        env_dict["surface_pressure_hpa"] = fc_res.current.surface_pressure
                        env_dict["precipitation_mm"] = fc_res.current.precipitation
                    if fc_res.marine and fc_res.marine.sea_surface_temperature is not None:
                        env_dict["sst_c"] = fc_res.marine.sea_surface_temperature

                # Process pressure levels
                u850 = v850 = u500 = v500 = None
                if not isinstance(pl_res, Exception) and pl_res and pl_res.status == "ok":
                    for lvl in pl_res.levels:
                        ws_kmh = lvl.wind_speed or 0.0
                        wd_deg = lvl.wind_direction or 0.0
                        ws_ms = ws_kmh / 3.6
                        wd_rad = math.radians(wd_deg)
                        u_comp = -ws_ms * math.sin(wd_rad)
                        v_comp = -ws_ms * math.cos(wd_rad)

                        if lvl.level_hpa == 850:
                            u850, v850 = u_comp, v_comp
                            env_dict["u850_ms"] = u_comp
                            env_dict["v850_ms"] = v_comp
                            env_dict["t850_c"] = lvl.temperature
                            env_dict["rh850_pct"] = lvl.relative_humidity
                            env_dict["z850_m"] = lvl.geopotential_height
                        elif lvl.level_hpa == 500:
                            u500, v500 = u_comp, v_comp
                            env_dict["u500_ms"] = u_comp
                            env_dict["v500_ms"] = v_comp
                            env_dict["z500_m"] = lvl.geopotential_height

                    # Compute vertical wind shear (850-500 hPa) in knots
                    if u850 is not None and v850 is not None and u500 is not None and v500 is not None:
                        shear_ms = math.hypot(u500 - u850, v500 - v850)
                        env_dict["vertical_wind_shear_kts"] = shear_ms * 1.94384

            if env_dict:
                return env_dict, source_desc
            return None, "Environmental Data Missing at t0 (Handled via learned split paths)"
        except (TimeoutError, Exception) as exc:
            logger.warning("Could not fetch live environmental predictors at (%.2f, %.2f): %s", latitude, longitude, exc)
            return None, "Environmental Data Fetch Timed Out (Handled via learned split paths)"

    def _parse_origin_timestamp(self, obs_t0: Dict[str, Any]) -> datetime:
        """Extract or parse a valid UTC timestamp for forecast origin t0."""
        ts_raw = obs_t0.get("timestamp") or obs_t0.get("time") or ""
        if ts_raw:
            # Try ISO 8601
            try:
                dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except ValueError:
                pass
        return datetime.now(timezone.utc)

    async def get_prediction(
        self,
        cyclone_id: Optional[str] = None,
        historical_observations: Optional[List[Dict[str, Any]]] = None,
    ) -> CyclonePredictionResponse:
        """
        Generate multi-horizon model forecast (+6h, +12h, +24h, +48h, +72h) for an active storm.
        """
        model_info = self.get_model_info()

        # 1. Model Availability Check
        if not self.is_model_available:
            return CyclonePredictionResponse(
                status="UNAVAILABLE",
                available=False,
                reason="AI track models not found in model registry",
                model=model_info,
                predictions=[],
            )

        if not self._is_loaded:
            loaded = self.load_models()
            if not loaded:
                return CyclonePredictionResponse(
                    status="UNAVAILABLE",
                    available=False,
                    reason=f"Failed to load ML track models: {self._load_error}",
                    model=model_info,
                    predictions=[],
                )

        # 2. Resolve Active Cyclone Context
        from app.services.cyclone_service import cyclone_service

        target_cyclone: Optional[Cyclone] = None
        obs_list: List[Dict[str, Any]] = []

        if historical_observations and len(historical_observations) >= 5:
            obs_list = historical_observations
        else:
            # Query official warning-center service
            target_cyclone = await cyclone_service.get_current_cyclone(cyclone_id=cyclone_id)
            if not target_cyclone:
                return CyclonePredictionResponse(
                    status="NO_ACTIVE_STORMS",
                    available=False,
                    reason=(
                        f"No active cyclone matching '{cyclone_id}' found in monitored basins"
                        if cyclone_id else "No active cyclone currently monitored across official warning centers"
                    ),
                    model=model_info,
                    predictions=[],
                )

            # Extract chronological observed track
            obs_list = [p.model_dump() for p in (target_cyclone.past_track or [])]

        if not obs_list:
            return CyclonePredictionResponse(
                status="INSUFFICIENT_HISTORY",
                available=False,
                reason="Cyclone has no recorded historical observations",
                model=model_info,
                cyclone_id=target_cyclone.id if target_cyclone else cyclone_id,
                cyclone_name=target_cyclone.name if target_cyclone else None,
                predictions=[],
            )

        # Check prediction cache for this storm and observation state
        cache_storm_id = (target_cyclone.id if target_cyclone else cyclone_id or "unknown").upper()
        cache_key = f"{cache_storm_id}:{len(obs_list)}"
        if cache_key in self._prediction_cache:
            c_time, c_resp = self._prediction_cache[cache_key]
            if (time.time() - c_time) < self._cache_ttl_seconds:
                return c_resp

        # 3. Verify Track Sufficiency via Feature Adapter
        # Pre-check observations to extract origin t0
        pre_features = live_feature_adapter.prepare_inference_features(obs_list)
        if pre_features["status"] != "ready":
            return CyclonePredictionResponse(
                status="INSUFFICIENT_HISTORY",
                available=False,
                reason=pre_features.get("message") or "Insufficient sequential 6-hourly observations (need >= 5 points)",
                model=model_info,
                cyclone_id=target_cyclone.id if target_cyclone else cyclone_id,
                cyclone_name=target_cyclone.name if target_cyclone else None,
                predictions=[],
            )

        t0_obs = pre_features["t0_observation"]
        t0_lat = float(t0_obs["latitude"])
        t0_lon = float(t0_obs["longitude"])
        t0_dt = self._parse_origin_timestamp(t0_obs)

        # 4. Fetch Ambient Environmental Snapshot at t0
        env_t0, env_source = await self.fetch_environmental_t0(t0_lat, t0_lon)

        # 5. Build Final 211-Dimensional Feature Vector
        full_prep = live_feature_adapter.prepare_inference_features(
            obs_list,
            environmental_t0=env_t0,
        )

        if full_prep["status"] != "ready":
            return CyclonePredictionResponse(
                status="INSUFFICIENT_HISTORY",
                available=False,
                reason=full_prep.get("message"),
                model=model_info,
                cyclone_id=target_cyclone.id if target_cyclone else cyclone_id,
                cyclone_name=target_cyclone.name if target_cyclone else None,
                predictions=[],
            )

        feat_vector = full_prep["feature_vector"]  # shape (1, 211)

        # 6. Execute Multi-Horizon Model Inference
        now_dt = datetime.now(timezone.utc)
        predictions: List[ModelPredictionPoint] = []
        failed_horizons: List[str] = []

        for h_name in TARGET_HORIZONS:
            hrs = HORIZON_HOURS[h_name]
            bundle = self.models.get(h_name)
            if not bundle:
                failed_horizons.append(h_name)
                continue

            try:
                lat_m = bundle["lat_model"]
                lon_m = bundle["lon_model"]

                d_lat = float(lat_m.predict(feat_vector)[0])
                d_lon = float(lon_m.predict(feat_vector)[0])

                if not np.isfinite(d_lat) or not np.isfinite(d_lon):
                    failed_horizons.append(h_name)
                    continue

                pred_lat = float(t0_lat + d_lat)
                pred_lon = wrap_longitude(float(t0_lon + d_lon))

                # Strictly validate coordinate bounds
                if not isValidCoord(pred_lat, pred_lon):
                    logger.warning("Predicted coordinate out of bounds at +%sh: (%.2f, %.2f)", h_name, pred_lat, pred_lon)
                    failed_horizons.append(h_name)
                    continue

                target_time = t0_dt + timedelta(hours=hrs)
                target_iso = target_time.isoformat()
                display_label = f"+{hrs}h ({target_time.strftime('%Y-%m-%d %H:%M UTC')})"

                predictions.append(
                    ModelPredictionPoint(
                        horizon=h_name,
                        horizon_hours=hrs,
                        target_timestamp=target_iso,
                        timestamp=display_label,
                        latitude=round(pred_lat, 3),
                        longitude=round(pred_lon, 3),
                        displacement_lat=round(d_lat, 3),
                        displacement_lon=round(d_lon, 3),
                        model_version=MODEL_VERSION,
                        feature_schema_version=FEATURE_SCHEMA_VERSION,
                    )
                )
            except Exception as h_exc:
                logger.error("Horizon +%s prediction failed: %s", h_name, h_exc)
                failed_horizons.append(h_name)

        if not predictions:
            return CyclonePredictionResponse(
                status="UNAVAILABLE",
                available=False,
                reason="All model forecast horizons failed coordinate validation or execution",
                model=model_info,
                cyclone_id=target_cyclone.id if target_cyclone else cyclone_id,
                cyclone_name=target_cyclone.name if target_cyclone else None,
                predictions=[],
            )

        # Provenance metadata
        storm_id = target_cyclone.id if target_cyclone else cyclone_id
        storm_name = target_cyclone.name if target_cyclone else None
        obs_source = target_cyclone.source if target_cyclone else "NOAA NHC / IMD RSMC Verified Track"
        has_official_forecast = bool(target_cyclone and target_cyclone.forecast_track and len(target_cyclone.forecast_track) > 0)

        resp = CyclonePredictionResponse(
            status="OK",
            available=True,
            reason=None if not failed_horizons else f"Partial forecast: horizons {failed_horizons} failed validation",
            model=model_info,
            cyclone_id=storm_id,
            cyclone_name=storm_name,
            forecast_origin=t0_dt.isoformat(),
            forecast_origin_coords={"latitude": round(t0_lat, 3), "longitude": round(t0_lon, 3)},
            prediction_generated_at=now_dt.isoformat(),
            observed_track_source=obs_source,
            environmental_source=env_source,
            horizons=[p.horizon for p in predictions],
            predictions=predictions,
            uncertainty_cone_status="UNAVAILABLE (Model provides point displacement forecasts only; empirical uncertainty cone not fitted)",
            official_forecast_status="AVAILABLE" if has_official_forecast else "NOT_AVAILABLE",
        )
        self._prediction_cache[cache_key] = (time.time(), resp)
        return resp


# Global singleton instance
prediction_service = PredictionService()
