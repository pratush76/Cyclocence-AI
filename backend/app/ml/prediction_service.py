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
import hashlib
import json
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
        self._env_cache: Dict[str, Dict[str, Any]] = {}
        self._last_env_meta: Dict[str, Dict[str, Any]] = {}
        self._cache_ttl_seconds: float = float(settings.prediction_cache_ttl_seconds)
        self._env_cache_ttl_seconds: float = float(settings.env_cache_ttl_seconds)
        self._max_env_cache_entries: int = 200
        self._promotion_manager_override: Optional[Any] = None
        self._shadow_service_override: Optional[Any] = None

    def _get_routing_plan(self) -> Dict[str, Any]:
        from app.ml.promotion_manager import promotion_manager
        from app.ml.phase8_shadow_service import phase8_shadow_service

        pm = self._promotion_manager_override or promotion_manager
        svc = self._shadow_service_override or phase8_shadow_service
        return pm.get_active_routing_plan(shadow_service=svc)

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
        """Return metadata describing the registered multi-horizon models (and active routing if promoted)."""
        routing = self._get_routing_plan()
        if routing.get("has_active_promotion"):
            return PredictionModelInfo(
                name="CyclosenceTrackEnsemble",
                version=str(routing["active_version"]),
                horizons=TARGET_HORIZONS,
                num_features=244 if routing.get("promote_track") else 211,
                algorithm="HistGradientBoostingRegressor",
            )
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

    @staticmethod
    def _env_cache_key(latitude: float, longitude: float) -> str:
        """Build location-exact (~1 km) cache key for environmental snapshots."""
        return f"{round(float(latitude), 2):.2f},{round(float(longitude), 2):.2f}"

    @staticmethod
    def _format_env_source_desc(
        status: str,
        sources: Dict[str, str],
        valid_time: Optional[str] = None,
        cache_age_seconds: Optional[float] = None,
    ) -> str:
        """Produce explicit human-readable environmental status and provenance label."""
        if status == "available":
            base = "Open-Meteo GFS/IFS Numerical Fields"
        elif status == "partial":
            ok_srcs = [k for k, v in sources.items() if v == "ok"]
            bad_srcs = [f"{k}:{v}" for k, v in sources.items() if v != "ok"]
            base = f"Open-Meteo Partial (ok={','.join(ok_srcs)}; missing={','.join(bad_srcs)})"
        elif status == "timed_out":
            return "Environmental Data Fetch Timed Out (Handled via learned split paths)"
        else:
            return "Environmental Data Unavailable at t0 (Handled via learned split paths)"

        details: List[str] = []
        if cache_age_seconds is not None:
            details.append(f"cached, age {int(cache_age_seconds)}s")
        if valid_time:
            details.append(f"valid {valid_time}")
        if details:
            return f"{base} ({', '.join(details)})"
        return base

    async def fetch_environmental_t0(
        self,
        latitude: float,
        longitude: float,
        timeout_seconds: Optional[float] = None,
        allow_cache: bool = True,
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """
        Fetch live ambient environmental parameters at cyclone position t0 using concurrent
        Open-Meteo surface, 850/500 hPa, and marine SST requests with location/time caching.
        If fetch partially or completely fails, returns real retrieved fields (or None) cleanly;
        the live feature adapter natively applies NaN missingness and paired flags.
        """
        env_key = self._env_cache_key(latitude, longitude)
        now_mono = time.monotonic()

        if allow_cache and env_key in self._env_cache:
            entry = self._env_cache[env_key]
            age_sec = now_mono - entry["fetched_at_mono"]
            if age_sec < self._env_cache_ttl_seconds:
                desc = self._format_env_source_desc(
                    status=entry["status"],
                    sources=entry["sources"],
                    valid_time=entry.get("valid_time"),
                    cache_age_seconds=age_sec,
                )
                self._last_env_meta[env_key] = {
                    "status": entry["status"],
                    "variables_available": sorted(entry["env_dict"].keys()),
                    "cache_hit": True,
                    "cache_age_seconds": round(age_sec, 1),
                    "valid_time": entry.get("valid_time"),
                }
                return dict(entry["env_dict"]), desc
            del self._env_cache[env_key]

        budget = float(timeout_seconds if timeout_seconds is not None else settings.env_fetch_budget_seconds)
        try:
            snapshot = await weather_service.get_cyclone_env_snapshot(
                latitude,
                longitude,
                timeout_budget_seconds=budget,
            )
            status = snapshot.get("status", "unavailable")
            env_dict = snapshot.get("env_dict")
            sources = snapshot.get("sources", {})
            valid_time = snapshot.get("valid_time")

            if env_dict and status in ("available", "partial"):
                if len(self._env_cache) >= self._max_env_cache_entries:
                    oldest_key = min(self._env_cache, key=lambda k: self._env_cache[k]["fetched_at_mono"])
                    del self._env_cache[oldest_key]
                self._env_cache[env_key] = {
                    "env_dict": dict(env_dict),
                    "status": status,
                    "sources": dict(sources),
                    "valid_time": valid_time,
                    "fetched_at_mono": time.monotonic(),
                    "fetched_at_iso": snapshot.get("retrieved_at"),
                }
                self._last_env_meta[env_key] = {
                    "status": status,
                    "variables_available": sorted(env_dict.keys()),
                    "cache_hit": False,
                    "cache_age_seconds": 0.0,
                    "valid_time": valid_time,
                }
                return env_dict, self._format_env_source_desc(status, sources, valid_time=valid_time)

            self._last_env_meta[env_key] = {
                "status": status,
                "variables_available": [],
                "cache_hit": False,
                "cache_age_seconds": None,
                "valid_time": valid_time,
            }
            return None, self._format_env_source_desc(status, sources)
        except (TimeoutError, Exception) as exc:
            logger.warning("Could not fetch live environmental predictors at (%.2f, %.2f): %s", latitude, longitude, exc)
            self._last_env_meta[env_key] = {
                "status": "timed_out",
                "variables_available": [],
                "cache_hit": False,
                "cache_age_seconds": None,
                "valid_time": None,
            }
            return None, self._format_env_source_desc("timed_out", {})

    @staticmethod
    def _build_prediction_cache_key(
        storm_id: str,
        t0_dt: datetime,
        pre_features: Dict[str, Any],
        routing_sig: str = "v3.2.0:none",
    ) -> str:
        """
        Build a deterministic cache key incorporating storm ID, t0 timestamp,
        5-step observation window digest, model/schema versions, and active promotion routing.
        """
        summary = pre_features.get("history_summary") or {}
        df = pre_features.get("feature_df")
        window_rows: List[List[Any]] = []
        if df is not None:
            for tag in ("t-24h", "t-18h", "t-12h", "t-6h", "t0h"):
                lat_v = float(df[f"{tag}_latitude"].iloc[0])
                lon_v = float(df[f"{tag}_longitude"].iloc[0])
                w_v = float(df[f"{tag}_wind_kts"].iloc[0])
                p_v = float(df[f"{tag}_pressure_hpa"].iloc[0])
                window_rows.append([
                    summary.get(tag, ""),
                    round(lat_v, 4),
                    round(lon_v, 4),
                    None if np.isnan(w_v) else round(w_v, 2),
                    None if np.isnan(p_v) else round(p_v, 2),
                ])
        digest = hashlib.sha256(json.dumps(window_rows, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        return f"{storm_id}:{t0_dt.isoformat()}:{digest}:{MODEL_VERSION}:{FEATURE_SCHEMA_VERSION}:{routing_sig}"

    def _resolve_env_metadata(
        self,
        env_key: str,
        env_t0: Optional[Dict[str, Any]],
        env_source: str,
    ) -> Dict[str, Any]:
        """Resolve structured environmental status, honoring mocked fetch_environmental_t0 calls."""
        recorded = self._last_env_meta.pop(env_key, None)
        if recorded is not None:
            return recorded
        if env_t0:
            is_partial = "partial" in (env_source or "").lower()
            return {
                "status": "partial" if is_partial else "available",
                "variables_available": sorted(env_t0.keys()),
                "cache_hit": False,
                "cache_age_seconds": 0.0,
            }
        is_timeout = "timed out" in (env_source or "").lower() or "timeout" in (env_source or "").lower()
        return {
            "status": "timed_out" if is_timeout else "unavailable",
            "variables_available": [],
            "cache_hit": False,
            "cache_age_seconds": None,
        }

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

        # 3. Verify Track Sufficiency via Feature Adapter (extract normalized t0 & 5-step window)
        pre_features = live_feature_adapter.prepare_inference_features(obs_list)
        has_official_fc_early = bool(target_cyclone and target_cyclone.forecast_track and len(target_cyclone.forecast_track) > 0)
        if pre_features["status"] != "ready":
            return CyclonePredictionResponse(
                status="INSUFFICIENT_HISTORY",
                available=False,
                reason=pre_features.get("message") or "Insufficient sequential 6-hourly observations (need >= 5 points)",
                model=model_info,
                cyclone_id=target_cyclone.id if target_cyclone else cyclone_id,
                cyclone_name=target_cyclone.name if target_cyclone else None,
                official_forecast_status="AVAILABLE" if has_official_fc_early else "NOT_AVAILABLE",
                predictions=[],
            )

        t0_obs = pre_features["t0_observation"]
        t0_lat = float(t0_obs["latitude"])
        t0_lon = float(t0_obs["longitude"])
        t0_dt = self._parse_origin_timestamp(t0_obs)

        # Check prediction cache keyed by storm ID, t0 timestamp, 5-step window digest, and active routing
        routing = self._get_routing_plan()
        cache_storm_id = (target_cyclone.id if target_cyclone else cyclone_id or "unknown").upper()
        cache_key = self._build_prediction_cache_key(
            cache_storm_id,
            t0_dt,
            pre_features,
            routing_sig=routing.get("signature", "v3.2.0:none"),
        )
        if cache_key in self._prediction_cache:
            c_time, c_resp = self._prediction_cache[cache_key]
            effective_ttl = (
                min(60.0, self._cache_ttl_seconds)
                if c_resp.environmental_status in ("timed_out", "unavailable")
                else self._cache_ttl_seconds
            )
            if (time.monotonic() - c_time) < effective_ttl:
                return c_resp
            del self._prediction_cache[cache_key]

        # 4. Fetch Ambient Environmental Snapshot at t0
        env_key = self._env_cache_key(t0_lat, t0_lon)
        env_t0, env_source = await self.fetch_environmental_t0(t0_lat, t0_lon)
        env_meta = self._resolve_env_metadata(env_key, env_t0, env_source)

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

        # 7. Controlled Promotion Routing (Disabled by default; falls back to v3.2.0 on any failure)
        routing_note: Optional[str] = None
        if routing.get("fallback_triggered"):
            routing_note = f"Fallback to v3.2.0 ({routing.get('fallback_reason')})"
        elif routing.get("has_active_promotion"):
            try:
                from app.ml.phase8_shadow_service import CANDIDATE_MODEL_VERSION, phase8_shadow_service

                svc = self._shadow_service_override or phase8_shadow_service
                cand_res = svc.shadow_predict(
                    observations=obs_list,
                    environmental_t0=env_t0,
                    basin=(target_cyclone.basin if target_cyclone else "Global") or "Global",
                    default_averaging_period=(target_cyclone.wind_averaging_period if target_cyclone else "1min") or "1min",
                )
                if cand_res.get("available") and cand_res.get("predictions"):
                    cand_by_h = {str(cp["horizon"]): cp for cp in cand_res["predictions"]}
                    t_set = set(routing.get("track_horizons") or [])
                    i_set = set(routing.get("intensity_horizons") or [])
                    updated_preds: List[ModelPredictionPoint] = []
                    for pt in predictions:
                        cp = cand_by_h.get(pt.horizon)
                        if not cp:
                            updated_preds.append(pt)
                            continue
                        new_pt = pt.model_copy()
                        if pt.horizon in t_set:
                            clat = float(cp["predictedLat"])
                            clon = wrap_longitude(float(cp["predictedLon"]))
                            if isValidCoord(clat, clon):
                                new_pt.latitude = round(clat, 3)
                                new_pt.longitude = round(clon, 3)
                                new_pt.displacement_lat = round(float(cp["displacementLat"]), 3)
                                new_pt.displacement_lon = round(float(cp["displacementLon"]), 3)
                                new_pt.model_version = CANDIDATE_MODEL_VERSION
                                new_pt.feature_schema_version = "8.0.0 (244 features)"
                        if pt.horizon in i_set:
                            if cp.get("predictedWind1minKmh") is not None:
                                new_pt.wind_speed = round(float(cp["predictedWind1minKmh"]), 1)
                            if cp.get("predictedPressureHpa") is not None:
                                new_pt.pressure = round(float(cp["predictedPressureHpa"]), 1)
                            if new_pt.model_version == MODEL_VERSION:
                                new_pt.model_version = f"3.2.0+{CANDIDATE_MODEL_VERSION}"
                        updated_preds.append(new_pt)
                    predictions = updated_preds
                else:
                    routing_note = f"Fallback to v3.2.0 ({cand_res.get('reason') or cand_res.get('status')})"
            except Exception as r_exc:
                logger.warning("Candidate promotion routing failed cleanly; falling back to v3.2.0: %s", r_exc)
                routing_note = f"Fallback to v3.2.0 ({r_exc})"

        # Provenance metadata
        storm_id = target_cyclone.id if target_cyclone else cyclone_id
        storm_name = target_cyclone.name if target_cyclone else None
        obs_source = target_cyclone.source if target_cyclone else "NOAA NHC / IMD RSMC Verified Track"
        has_official_forecast = bool(target_cyclone and target_cyclone.forecast_track and len(target_cyclone.forecast_track) > 0)

        reason_parts = []
        if failed_horizons:
            reason_parts.append(f"Partial forecast: horizons {failed_horizons} failed validation")
        if routing_note:
            reason_parts.append(routing_note)

        resp = CyclonePredictionResponse(
            status="OK",
            available=True,
            reason="; ".join(reason_parts) if reason_parts else None,
            model=model_info,
            cyclone_id=storm_id,
            cyclone_name=storm_name,
            forecast_origin=t0_dt.isoformat(),
            forecast_origin_coords={"latitude": round(t0_lat, 3), "longitude": round(t0_lon, 3)},
            prediction_generated_at=now_dt.isoformat(),
            observed_track_source=obs_source,
            environmental_source=env_source,
            environmental_status=env_meta["status"],
            environmental_variables_available=env_meta["variables_available"],
            environmental_cache_age_seconds=env_meta["cache_age_seconds"],
            horizons=[p.horizon for p in predictions],
            predictions=predictions,
            uncertainty_cone_status="UNAVAILABLE (Model provides point displacement forecasts only; empirical uncertainty cone not fitted)",
            official_forecast_status="AVAILABLE" if has_official_forecast else "NOT_AVAILABLE",
        )
        self._prediction_cache[cache_key] = (time.monotonic(), resp)
        return resp


# Global singleton instance
prediction_service = PredictionService()
