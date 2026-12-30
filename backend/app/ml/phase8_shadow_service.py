"""
GSD Phase 8.9 & Phase 9.2 — Candidate Live Inference, Calibration,
Environmental Out-Of-Distribution Monitoring & Persistent Shadow Telemetry.

Does NOT modify or replace production `prediction_service` responses.
Features:
- Loads Phase 8 candidate Track (5) & Intensity (5) bundles alongside Phase 9 validation report
  (split-conformal Q10/Q90 calibration pads, NCEP R1 / ERSST v5 OOD reference quantiles, skill labels).
- Runs shadow inference on active cyclone observations + live Open-Meteo GFS/IFS environmental fields.
- Compares Candidate (v8.0.0, 244 features) side-by-side with Production (v3.2.0, 211 features).
- Evaluates live env inputs for Out-Of-Distribution (OOD) shift without fabricating missing values.
- Persists historical shadow predictions & env telemetry to SQLite WAL (`track_store`) idempotently.
"""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib

from app.ml.dataset import HORIZON_HOURS, TARGET_HORIZONS
from app.ml.live_feature_adapter import ENV_FIELD_NAMES, wrap_longitude
from app.ml.phase8_features import (
    CANDIDATE_FEATURE_NAMES,
    CANDIDATE_SCHEMA_VERSION,
    classify_wind_1min_band,
    convert_to_1min_kmh,
    phase8_candidate_adapter,
)

logger = logging.getLogger("cyclone_api.phase8_shadow")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
CAND_ROOT = BACKEND_DIR / "ml_models" / "candidates" / "phase8"
CAND_META_PATH = CAND_ROOT / "metadata" / "candidate_metadata.json"
P9_VAL_REPORT_PATH = CAND_ROOT / "evaluation" / "phase9_validation_report.json"

CANDIDATE_MODEL_VERSION = "8.0.0-candidate"

# Sensible physical fallback bounds matching tropical reanalysis if phase9 report unavailable
_DEFAULT_CONFORMAL_PADS: Dict[str, float] = {
    "6h": 0.0,
    "12h": 0.45,
    "24h": 1.59,
    "48h": 4.28,
    "72h": 7.73,
}

_DEFAULT_SKILL_TIERS: Dict[str, str] = {
    "6h": "Higher historical skill",
    "12h": "Higher historical skill",
    "24h": "Higher historical skill",
    "48h": "Moderate historical skill",
    "72h": "Limited historical skill",
}


class Phase8ShadowService:
    """Isolated shadow runner loading Phase 8 candidate track & intensity artifacts read-only."""

    def __init__(self, cand_root: Optional[Path] = None) -> None:
        self.cand_root = Path(cand_root) if cand_root else CAND_ROOT
        self.track_models: Dict[str, Dict[str, Any]] = {}
        self.intensity_models: Dict[str, Dict[str, Any]] = {}
        self._loaded: bool = False
        self._load_error: Optional[str] = None
        self._conformal_pads: Dict[str, float] = dict(_DEFAULT_CONFORMAL_PADS)
        self._skill_tiers: Dict[str, str] = dict(_DEFAULT_SKILL_TIERS)
        self._env_ref_stats: Dict[str, Any] = {}
        self._calibration_meta: Dict[str, Any] = {}
        self._last_generated_at: Optional[str] = None
        self._candidate_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    def _load_validation_calibration(self) -> None:
        """Load validation-derived conformal calibration pads & NCEP/ERSST reference distributions."""
        rep_path = self.cand_root / "evaluation" / "phase9_validation_report.json"
        if not rep_path.exists():
            rep_path = P9_VAL_REPORT_PATH
        if not rep_path.exists():
            return
        try:
            with open(rep_path, "r", encoding="utf-8") as f:
                rep = json.load(f)
            iv = rep.get("intensity_validation") or {}
            for h in TARGET_HORIZONS:
                hinfo = iv.get(h) or {}
                cal = hinfo.get("q10_q90_calibration") or {}
                if "conformal_pad_kmh_from_val" in cal:
                    self._conformal_pads[h] = float(cal["conformal_pad_kmh_from_val"])
                if "honest_skill_tier" in hinfo:
                    self._skill_tiers[h] = str(hinfo["honest_skill_tier"])
                self._calibration_meta[h] = cal
            self._env_ref_stats = (rep.get("environmental_reference_distributions") or {}).get("variables") or {}
        except Exception as exc:
            logger.warning("Failed reading phase9 validation calibration metadata: %s", exc)

    def load_candidates(self) -> bool:
        tdir = self.cand_root / "track"
        idir = self.cand_root / "intensity"
        if not tdir.exists() or not idir.exists():
            self._load_error = "Candidate track/intensity directory missing"
            return False

        loaded_t: Dict[str, Dict[str, Any]] = {}
        loaded_i: Dict[str, Dict[str, Any]] = {}
        try:
            for h in TARGET_HORIZONS:
                tp = tdir / f"track_{h}.joblib"
                ip = idir / f"intensity_{h}.joblib"
                if not tp.exists() or not ip.exists():
                    self._load_error = f"Missing candidate artifact for +{h}"
                    return False
                loaded_t[h] = joblib.load(tp)
                loaded_i[h] = joblib.load(ip)

            self.track_models = loaded_t
            self.intensity_models = loaded_i
            self._load_validation_calibration()
            self._loaded = True
            self._load_error = None
            return True
        except Exception as exc:
            self._loaded = False
            self._load_error = str(exc)
            logger.error("Failed loading Phase 8 candidate artifacts: %s", exc)
            return False

    def assess_environmental_ood(self, env_dict: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Compare live Open-Meteo environmental predictors against Phase 8 training/validation
        NCEP R1 + ERSST v5 empirical bounds ([p01, p99] & |z| > 3.5) without fabricating data.
        """
        if not env_dict or not isinstance(env_dict, dict):
            return {
                "checked": False,
                "missingCount": len(ENV_FIELD_NAMES),
                "availableCount": 0,
                "oodCount": 0,
                "oodFlags": [],
                "status": "NO_LIVE_ENV_DATA",
                "trainingDistributionNote": "Training used NCEP R1 (2.5deg) + ERSST v5; live uses Open-Meteo GFS/IFS (~0.25deg). Live env unavailable so learned NaN paths applied.",
            }

        missing_cnt = 0
        avail_cnt = 0
        ood_flags: List[Dict[str, Any]] = []
        monitored_snapshot: Dict[str, Optional[float]] = {}

        for var in ENV_FIELD_NAMES:
            raw_v = env_dict.get(var)
            if raw_v is None or (isinstance(raw_v, float) and not math.isfinite(raw_v)):
                missing_cnt += 1
                continue
            try:
                val = float(raw_v)
            except (TypeError, ValueError):
                missing_cnt += 1
                continue
            if not math.isfinite(val):
                missing_cnt += 1
                continue
            avail_cnt += 1
            monitored_snapshot[var] = round(val, 4)

            ref = self._env_ref_stats.get(var)
            if ref and ref.get("available"):
                p01 = ref.get("p01")
                p99 = ref.get("p99")
                mean = ref.get("mean")
                std = ref.get("std")
                z = (val - mean) / std if (mean is not None and std and std > 1e-9) else None
                out_pct = (p01 is not None and val < p01) or (p99 is not None and val > p99)
                out_z = z is not None and abs(z) > 3.5
                if out_pct or out_z:
                    ood_flags.append({
                        "variable": var,
                        "liveValue": round(val, 3),
                        "trainP01": p01,
                        "trainP99": p99,
                        "zScore": round(z, 2) if z is not None else None,
                        "reason": "Extreme sigma (|z|>3.5)" if out_z else "Outside training p01-p99 envelope",
                    })

        return {
            "checked": True,
            "missingCount": missing_cnt,
            "availableCount": avail_cnt,
            "oodCount": len(ood_flags),
            "oodFlags": ood_flags,
            "status": "OOD_ALERT" if ood_flags else ("PARTIAL" if missing_cnt > 0 else "IN_DISTRIBUTION"),
            "snapshot": monitored_snapshot,
            "trainingResolution": "NCEP R1 2.5deg / ERSST v5 2.0deg",
            "servingResolution": "Open-Meteo GFS/IFS ~0.25deg (~25km)",
        }

    def shadow_predict(
        self,
        observations: List[Dict[str, Any]],
        environmental_t0: Optional[Dict[str, Any]] = None,
        basin: str = "Global",
        default_averaging_period: str = "1min",
        prod_comparison: Optional[List[Dict[str, Any]]] = None,
        cyclone_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Run isolated candidate track + calibrated intensity inference on live storm telemetry."""
        t_start = time.perf_counter()
        if not self._loaded and not self.load_candidates():
            return {"available": False, "status": "CANDIDATES_UNAVAILABLE", "reason": self._load_error, "predictions": []}

        env_t0_unwrapped = (
            environmental_t0.get("env_dict")
            if isinstance(environmental_t0, dict) and isinstance(environmental_t0.get("env_dict"), dict)
            else environmental_t0
        )
        ood_assessment = self.assess_environmental_ood(env_t0_unwrapped)

        adapted = phase8_candidate_adapter.build_features_from_observations(
            observations=observations,
            environmental_t0=env_t0_unwrapped,
            basin=basin,
            default_averaging_period=default_averaging_period,
        )
        if adapted["status"] != "ready":
            return {
                "available": False,
                "status": "INSUFFICIENT_HISTORY",
                "reason": adapted.get("message") or "Requires >= 5 sequential observed fixes",
                "predictions": [],
            }

        t0_obs = adapted["t0_observation"]
        t0_lat = float(t0_obs["latitude"])
        t0_lon = float(t0_obs["longitude"])
        t0_w1 = t0_obs.get("wind_1min_kmh")
        t0_p = t0_obs.get("pressure_hpa")
        t0_dt = t0_obs.get("_dt") or datetime.now(timezone.utc)
        vec = adapted["feature_vector"]

        prod_by_h: Dict[str, Dict[str, Any]] = {}
        if prod_comparison:
            for p in prod_comparison:
                prod_by_h[str(p.get("horizon"))] = p

        # Original t0 wind metadata for provenance transparency
        last_raw_obs = observations[-1] if observations else {}
        orig_w = last_raw_obs.get("wind_speed") or last_raw_obs.get("windSpeed")
        orig_period = (
            (cyclone_meta or {}).get("wind_averaging_period")
            or last_raw_obs.get("wind_averaging_period")
            or default_averaging_period
            or "1min"
        )
        has_valid_t0_wind = t0_w1 is not None and math.isfinite(float(t0_w1))
        has_valid_t0_pressure = t0_p is not None and math.isfinite(float(t0_p)) and float(t0_p) > 0

        out_preds: List[Dict[str, Any]] = []
        for h in TARGET_HORIZONS:
            hrs = HORIZON_HOURS[h]
            tb = self.track_models[h]
            ib = self.intensity_models[h]

            dlat = float(tb["model_dlat"].predict(vec)[0])
            dlon = float(tb["model_dlon"].predict(vec)[0])
            plat = max(-90.0, min(90.0, t0_lat + dlat))
            plon = wrap_longitude(t0_lon + dlon)
            target_dt = t0_dt + timedelta(hours=hrs)

            pred_w1: Optional[float] = None
            pred_q10: Optional[float] = None
            pred_q90: Optional[float] = None
            pred_q10_cal: Optional[float] = None
            pred_q90_cal: Optional[float] = None
            pred_cat: Optional[str] = None
            pred_trans: Optional[str] = None
            if has_valid_t0_wind:
                dw = float(ib["model_delta_wind_1min"].predict(vec)[0])
                pred_w1 = round(max(18.5, min(325.0, float(t0_w1) + dw)), 1)
                if "model_q10_dwind" in ib and "model_q90_dwind" in ib:
                    raw_lo = max(18.5, min(325.0, float(t0_w1) + float(ib["model_q10_dwind"].predict(vec)[0])))
                    raw_hi = max(18.5, min(325.0, float(t0_w1) + float(ib["model_q90_dwind"].predict(vec)[0])))
                    lo_sorted, hi_sorted = min(raw_lo, raw_hi), max(raw_lo, raw_hi)
                    pred_q10 = round(lo_sorted, 1)
                    pred_q90 = round(hi_sorted, 1)
                    pad = float(self._conformal_pads.get(h, 0.0))
                    pred_q10_cal = round(max(18.5, lo_sorted - pad), 1)
                    pred_q90_cal = round(min(325.0, hi_sorted + pad), 1)
                pred_cat = classify_wind_1min_band(pred_w1)
                if "model_transition" in ib:
                    tcls = int(ib["model_transition"].predict(vec)[0])
                    pred_trans = ["WEAKENING", "STABLE", "STRENGTHENING"][tcls] if 0 <= tcls <= 2 else None

            pred_pres: Optional[float] = None
            pres_unavail_reason: Optional[str] = None
            if has_valid_t0_pressure and "model_delta_pressure" in ib:
                dp = float(ib["model_delta_pressure"].predict(vec)[0])
                pred_pres = round(max(860.0, min(1025.0, float(t0_p) + dp)), 1)
            else:
                pres_unavail_reason = "Initial t0 central pressure missing in active feed (never fabricated)"

            p_comp = prod_by_h.get(h)
            prod_lat = p_comp.get("latitude") if p_comp else None
            prod_lon = p_comp.get("longitude") if p_comp else None
            track_diff_km: Optional[float] = None
            if prod_lat is not None and prod_lon is not None:
                from app.services.track_store import SQLiteTrackStore
                track_diff_km = round(SQLiteTrackStore._haversine_km(float(prod_lat), float(prod_lon), plat, plon), 2)

            cal_info = self._calibration_meta.get(h) or {}
            out_preds.append({
                "horizon": h,
                "horizonHours": hrs,
                "targetTimestamp": target_dt.isoformat(),
                "timestamp": f"+{hrs}h ({target_dt.strftime('%Y-%m-%d %H:%M UTC')})",
                "predictedLat": round(plat, 4),
                "predictedLon": round(plon, 4),
                "displacementLat": round(dlat, 4),
                "displacementLon": round(dlon, 4),
                "prodLat": prod_lat,
                "prodLon": prod_lon,
                "trackDiffVsProdKm": track_diff_km,
                "predictedWind1minKmh": pred_w1,
                "predictedWindQ10Kmh": pred_q10,
                "predictedWindQ90Kmh": pred_q90,
                "predictedWindQ10CalKmh": pred_q10_cal,
                "predictedWindQ90CalKmh": pred_q90_cal,
                "conformalPadKmh": self._conformal_pads.get(h, 0.0),
                "calibratedCoveragePct": cal_info.get("test_calibrated_coverage_pct"),
                "rawCoveragePct": cal_info.get("test_raw_coverage_pct"),
                "predictedCategory": pred_cat,
                "predictedTransition": pred_trans,
                "predictedPressureHpa": pred_pres,
                "pressureUnavailableReason": pres_unavail_reason,
                "historicalSkillLabel": self._skill_tiers.get(h, "Moderate historical skill"),
                "riStandaloneAlertEnabled": False,
                "modelVersion": CANDIDATE_MODEL_VERSION,
                "featureSchemaVersion": CANDIDATE_SCHEMA_VERSION,
            })

        latency_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        gen_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self._last_generated_at = gen_iso

        return {
            "available": True,
            "status": "SHADOW_OK",
            "isCandidate": True,
            "officialEndorsement": False,
            "shadowOnly": True,
            "candidateModelVersion": CANDIDATE_MODEL_VERSION,
            "productionModelVersion": "3.2.0",
            "schemaVersion": CANDIDATE_SCHEMA_VERSION,
            "featureCount": len(CANDIDATE_FEATURE_NAMES),
            "cycloneId": (cyclone_meta or {}).get("id"),
            "cycloneName": (cyclone_meta or {}).get("name"),
            "basin": basin,
            "forecastOrigin": t0_dt.isoformat(),
            "forecastOriginCoords": {"latitude": round(t0_lat, 4), "longitude": round(t0_lon, 4)},
            "predictionGeneratedAt": gen_iso,
            "observedInputProvenance": (cyclone_meta or {}).get("source") or "Verified Warning Center Track",
            "observedWindAtT0": {
                "originalWindKmh": float(orig_w) if orig_w is not None else None,
                "originalAveragingPeriod": orig_period,
                "normalized1minKmh": round(float(t0_w1), 1) if has_valid_t0_wind else None,
                "officialCategory": (cyclone_meta or {}).get("category"),
                "normalizedCategory": (cyclone_meta or {}).get("normalized_category") or classify_wind_1min_band(t0_w1) if has_valid_t0_wind else "UNKNOWN",
            },
            "observedPressureAtT0Hpa": float(t0_p) if has_valid_t0_pressure else None,
            "environmentalAssessment": ood_assessment,
            "latencyMs": latency_ms,
            "predictions": out_preds,
        }

    async def run_and_persist_shadow_for_cyclone(
        self,
        cyclone_obj: Any,
        prod_response: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute live shadow comparison against Production v3.2.0 using active observations
        & live environmental snapshot, then persist telemetry idempotently into SQLite WAL.
        """
        from app.ml.prediction_service import prediction_service
        from app.services.track_store import track_store

        cid = str(getattr(cyclone_obj, "id", None) or cyclone_obj.get("id"))
        cname = getattr(cyclone_obj, "name", None) or (cyclone_obj.get("name") if isinstance(cyclone_obj, dict) else cid)
        basin = getattr(cyclone_obj, "basin", None) or (cyclone_obj.get("basin") if isinstance(cyclone_obj, dict) else "Global")
        source = getattr(cyclone_obj, "source", None) or (cyclone_obj.get("source") if isinstance(cyclone_obj, dict) else "Official Warning Center")
        avg_period = getattr(cyclone_obj, "wind_averaging_period", None) or "1min"

        raw_past = getattr(cyclone_obj, "past_track", None) or []
        obs_list = [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in raw_past]

        # Hydrate persisted historical fixes from SQLite if active feed only has brief slice
        if len(obs_list) < 5:
            db_hist = await track_store.get_cyclone_history(cid, limit=100)
            if db_hist and db_hist.get("fixes"):
                obs_list = db_hist["fixes"]

        if len(obs_list) < 5:
            return {
                "available": False,
                "status": "INSUFFICIENT_HISTORY",
                "isCandidate": True,
                "officialEndorsement": False,
                "cycloneId": cid,
                "cycloneName": cname,
                "reason": "Fewer than 5 observed sequential fixes available",
                "predictions": [],
            }

        # Reuse Production prediction service for baseline comparison & cache-shared env fetch
        if prod_response is None:
            prod_response = await prediction_service.get_prediction(cyclone_id=cid, historical_observations=obs_list)

        t0_lat = float(obs_list[-1]["latitude"])
        t0_lon = float(obs_list[-1]["longitude"])
        env_t0, env_source = await prediction_service.fetch_environmental_t0(t0_lat, t0_lon)
        env_status = (getattr(prod_response, "environmental_status", None) or ("available" if env_t0 else "unavailable"))

        prod_pts = []
        if prod_response and getattr(prod_response, "available", False):
            prod_pts = [p.model_dump() if hasattr(p, "model_dump") else dict(p) for p in prod_response.predictions]

        res = self.shadow_predict(
            observations=obs_list,
            environmental_t0=env_t0,
            basin=basin or "Global",
            default_averaging_period=avg_period,
            prod_comparison=prod_pts,
            cyclone_meta={
                "id": cid,
                "name": cname,
                "source": source,
                "wind_averaging_period": avg_period,
                "category": getattr(cyclone_obj, "category", None),
                "normalized_category": getattr(cyclone_obj, "normalized_category", None),
            },
        )
        res["environmentalStatus"] = env_status
        res["environmentalSource"] = env_source
        res["environmentalCacheAgeSeconds"] = getattr(prod_response, "environmental_cache_age_seconds", None) if prod_response else None
        res["productionAvailable"] = bool(prod_response and getattr(prod_response, "available", False))

        if res.get("available") and res.get("predictions"):
            ood = res.get("environmentalAssessment") or {}
            records = [
                {
                    "cyclone_id": cid,
                    "cyclone_name": cname,
                    "basin": basin,
                    "forecast_origin": res["forecastOrigin"],
                    "horizon": p["horizon"],
                    "horizon_hours": p["horizonHours"],
                    "valid_time": p["targetTimestamp"],
                    "model_version": CANDIDATE_MODEL_VERSION,
                    "schema_version": CANDIDATE_SCHEMA_VERSION,
                    "prod_model_version": "3.2.0" if prod_pts else None,
                    "prod_lat": p.get("prodLat"),
                    "prod_lon": p.get("prodLon"),
                    "cand_lat": p["predictedLat"],
                    "cand_lon": p["predictedLon"],
                    "cand_wind_1min_kmh": p.get("predictedWind1minKmh"),
                    "cand_wind_q10_kmh": p.get("predictedWindQ10Kmh"),
                    "cand_wind_q90_kmh": p.get("predictedWindQ90Kmh"),
                    "cand_wind_q10_cal_kmh": p.get("predictedWindQ10CalKmh"),
                    "cand_wind_q90_cal_kmh": p.get("predictedWindQ90CalKmh"),
                    "cand_category": p.get("predictedCategory"),
                    "cand_transition": p.get("predictedTransition"),
                    "cand_pressure_hpa": p.get("predictedPressureHpa"),
                    "env_status": env_status,
                    "env_source": env_source,
                    "env_missing_count": ood.get("missingCount", 0),
                    "env_ood_flags": ood.get("oodFlags") or [],
                    "obs_provenance": source,
                    "latency_ms": res.get("latencyMs"),
                }
                for p in res["predictions"]
            ]
            env_tele = {
                "cyclone_id": cid,
                "observation_time": res["forecastOrigin"],
                "source": env_source or "Open-Meteo GFS/IFS",
                "spatial_resolution": "~0.25deg (~25km)",
                "env_status": env_status,
                "missing_count": ood.get("missingCount", 0),
                "ood_flags": ood.get("oodFlags") or [],
                "snapshot": ood.get("snapshot") or {},
            }
            try:
                await track_store.record_shadow_batch(records, env_telemetry=env_tele)
                await track_store.verify_pending_shadow_predictions()
            except Exception as db_exc:
                logger.warning("Failed persisting shadow telemetry for %s: %s", cid, db_exc)

        return res


phase8_shadow_service = Phase8ShadowService()
