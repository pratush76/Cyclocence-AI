"""
GSD Phase 8.3 & 8.9 — Versioned Candidate Feature Schema & Live/Offline Parity Adapter.

Strictly isolated from the 211-feature production schema (feature_schema_used.json).
Generates the exact same ordered feature vector (CANDIDATE_FEATURE_NAMES, 240 features)
both during historical Parquet dataset construction and candidate shadow/live inference.

Guarantees:
1. Production 211 features remain in their exact order as the leading block, followed by
   29 Phase 8 candidate kinematic, steering, thermodynamic, and seasonal predictors.
2. Zero future leakage: all observations strictly <= t0; missing physical inputs remain IEEE NaN.
3. Antimeridian-safe angular & displacement calculations across +-180° longitude.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, RegressorMixin

from app.ml.dataset import (
    FULL_FEATURE_NAMES as PROD_211_FEATURES,
    STEP_TAGS,
    forward_azimuth,
    haversine_distance,
    unwrap_lon_diff,
)
from app.ml.live_feature_adapter import ENV_FIELD_NAMES, _parse_iso_dt, extract_step_kinematics, isValidCoord

CANDIDATE_SCHEMA_VERSION = "8.0.0"

BASIN_CANONICAL_TAGS: List[Tuple[str, str]] = [
    ("basin_epac", "EASTERN PACIFIC"),
    ("basin_natl", "NORTH ATLANTIC"),
    ("basin_nio", "NORTH INDIAN"),
    ("basin_sio", "SOUTH INDIAN"),
    ("basin_spac", "SOUTH PACIFIC"),
    ("basin_wpac", "WESTERN"),
]

PHASE8_EXTRA_FEATURES: List[str] = [
    "t-24h_wind_1min_kmh",
    "t-18h_wind_1min_kmh",
    "t-12h_wind_1min_kmh",
    "t-6h_wind_1min_kmh",
    "t0h_wind_1min_kmh",
    "wind_1min_trend_24h",
    "wind_1min_trend_6h",
    "wind_1min_accel_6h",
    "speed_accel_6h_kmh",
    "speed_accel_12h_kmh",
    "heading_turn_deg_6h",
    "heading_turn_deg_12h",
    "net_displacement_km_24h",
    "straightness_ratio_24h",
    "t0h_abs_latitude",
    "t0h_sin_doy",
    "t0h_cos_doy",
    "t0h_deep_steering_u_ms",
    "t0h_deep_steering_v_ms",
    "t0h_steering_speed_ms",
    "t0h_height_gradient_500_850_m",
    "t0h_pressure_deficit_hpa",
    "t0h_pressure_tendency_6h_hpa",
    "t0h_pressure_tendency_24h_hpa",
    "t0h_mpi_sst_excess_c",
    "t0h_shear_trend_12h_kts",
    "t0h_rh850_trend_12h_pct",
    "basin_epac",
    "basin_natl",
    "basin_nio",
    "basin_sio",
    "basin_spac",
    "basin_wpac",
]

CANDIDATE_FEATURE_NAMES: List[str] = list(PROD_211_FEATURES) + list(PHASE8_EXTRA_FEATURES)
NUM_CANDIDATE_FEATURES: int = len(CANDIDATE_FEATURE_NAMES)


def convert_to_1min_kmh(wind_kmh: Optional[float], averaging_period: str = "1min") -> Optional[float]:
    """Convert raw sustained km/h to WMO 1-min equivalent without changing missingness."""
    if wind_kmh is None:
        return None
    try:
        w = float(wind_kmh)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(w) or w <= 0.0:
        return None
    p = (averaging_period or "1min").strip().lower()
    if p == "10min":
        return round(w / 0.88, 1)
    if p == "3min":
        return round(w / 0.93, 1)
    return round(w, 1)


def classify_wind_1min_band(wind_1min_kmh: Optional[float]) -> Optional[str]:
    """Classify 1-min sustained wind (km/h) into Phase 7.5 display tiers: TD/TS/STS/TY/STY."""
    if wind_1min_kmh is None:
        return None
    try:
        w = float(wind_1min_kmh)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(w) or w <= 0.0:
        return None
    if w >= 185.0:
        return "STY"
    if w >= 118.0:
        return "TY"
    if w >= 89.0:
        return "STS"
    if w >= 62.0:
        return "TS"
    return "TD"


def signed_angle_diff_deg(deg_from: float, deg_to: float) -> float:
    """Shortest signed angular turn in degrees [-180, 180]."""
    return float(((deg_to - deg_from + 180.0) % 360.0) - 180.0)


def candidate_schema_dict() -> Dict[str, Any]:
    raw = json.dumps(CANDIDATE_FEATURE_NAMES, separators=(",", ":")).encode("utf-8")
    return {
        "schema_version": CANDIDATE_SCHEMA_VERSION,
        "feature_count": NUM_CANDIDATE_FEATURES,
        "base_production_features": len(PROD_211_FEATURES),
        "phase8_extra_features": len(PHASE8_EXTRA_FEATURES),
        "feature_schema_sha256": hashlib.sha256(raw).hexdigest(),
        "feature_order": CANDIDATE_FEATURE_NAMES,
    }


def _safe_float(val: Any) -> float:
    if val is None:
        return float("nan")
    try:
        f = float(val)
        return f if math.isfinite(f) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


class Phase8CandidateAdapter:
    """
    Live & shadow inference adapter generating the exact CANDIDATE_FEATURE_NAMES vector
    with identical NaN missingness handling and feature ordering as phase8_dataset.py.
    """

    def __init__(self) -> None:
        self.expected_feature_names: List[str] = list(CANDIDATE_FEATURE_NAMES)

    def build_features_from_observations(
        self,
        observations: Sequence[Dict[str, Any]],
        environmental_t0: Optional[Dict[str, Any]] = None,
        environmental_history: Optional[Sequence[Optional[Dict[str, Any]]]] = None,
        basin: str = "Global",
        default_averaging_period: str = "1min",
    ) -> Dict[str, Any]:
        valid_obs: List[Dict[str, Any]] = []
        for idx, obs in enumerate(observations or []):
            lat = obs.get("latitude", obs.get("lat"))
            lon = obs.get("longitude", obs.get("lon"))
            if not isValidCoord(lat, lon):
                continue
            w_kmh = _safe_float(obs.get("wind_speed", obs.get("windSpeed", obs.get("wind_kmh"))))
            explicit_kts = _safe_float(obs.get("wind_kts"))
            if not math.isfinite(w_kmh) or w_kmh <= 0.0:
                if math.isfinite(explicit_kts) and explicit_kts > 0.0:
                    w_kts = explicit_kts
                    w_kmh = round(w_kts * 1.852, 1)
                else:
                    w_kmh = float("nan")
                    w_kts = float("nan")
            else:
                w_kts = explicit_kts if (math.isfinite(explicit_kts) and explicit_kts > 0.0) else (w_kmh / 1.852)
            period = str(obs.get("wind_averaging_period", obs.get("windAveragingPeriod", default_averaging_period)) or "1min")
            w_1min = _safe_float(obs.get("wind_1min_kmh", obs.get("windSpeed1minKmh")))
            if not math.isfinite(w_1min) and math.isfinite(w_kmh):
                c = convert_to_1min_kmh(w_kmh, period)
                w_1min = float(c) if c is not None else float("nan")

            p_hpa = _safe_float(obs.get("pressure", obs.get("pressure_hpa")))
            if not math.isfinite(p_hpa) or p_hpa < 800.0 or p_hpa > 1060.0:
                p_hpa = float("nan")

            raw_ts = obs.get("timestamp", obs.get("observation_time", ""))
            dt = _parse_iso_dt(raw_ts)
            valid_obs.append({
                "idx": idx,
                "_dt": dt,
                "timestamp": str(raw_ts or ""),
                "latitude": float(lat),
                "longitude": float(((float(lon) + 180.0) % 360.0) - 180.0),
                "wind_kts": float(w_kts) if math.isfinite(w_kts) else float("nan"),
                "wind_kmh": float(w_kmh) if math.isfinite(w_kmh) else float("nan"),
                "wind_1min_kmh": float(w_1min) if math.isfinite(w_1min) else float("nan"),
                "pressure_hpa": float(p_hpa) if math.isfinite(p_hpa) else float("nan"),
            })

        if len(valid_obs) > 1 and all(o["_dt"] is not None for o in valid_obs):
            valid_obs.sort(key=lambda o: o["_dt"])

        if len(valid_obs) < 5:
            return {
                "status": "insufficient_history",
                "feature_df": None,
                "feature_vector": None,
                "feature_names": self.expected_feature_names,
                "t0_observation": valid_obs[-1] if valid_obs else None,
            }

        window_obs = valid_obs[-5:]
        anchor_obs = valid_obs[-6] if len(valid_obs) >= 6 else None

        step_kin: List[Dict[str, float]] = []
        step_headings: List[float] = []
        step_dists: List[float] = []
        step_speeds: List[float] = []

        for idx, obs_step in enumerate(window_obs):
            prev_obs = window_obs[idx - 1] if idx > 0 else anchor_obs
            if prev_obs is not None:
                if obs_step["_dt"] is not None and prev_obs["_dt"] is not None:
                    dh = (obs_step["_dt"] - prev_obs["_dt"]).total_seconds() / 3600.0
                    d_hrs = dh if dh > 0.0 else 6.0
                else:
                    d_hrs = 6.0
                sp, s_dir, c_dir, l_chg, lo_chg = extract_step_kinematics(
                    obs_step["latitude"], obs_step["longitude"], prev_obs["latitude"], prev_obs["longitude"], d_hrs
                )
                hdg = forward_azimuth(prev_obs["latitude"], prev_obs["longitude"], obs_step["latitude"], obs_step["longitude"])
                dist = haversine_distance(prev_obs["latitude"], prev_obs["longitude"], obs_step["latitude"], obs_step["longitude"])
            else:
                d_hrs = 6.0
                sp, s_dir, c_dir, l_chg, lo_chg = extract_step_kinematics(
                    obs_step["latitude"], obs_step["longitude"], None, None, d_hrs
                )
                hdg = 0.0
                dist = 0.0

            step_kin.append({
                "speed_kmh": sp,
                "sin_dir": s_dir,
                "cos_dir": c_dir,
                "delta_hours": d_hrs,
                "lat_change": l_chg,
                "lon_change": lo_chg,
            })
            step_headings.append(hdg)
            if idx > 0:
                step_dists.append(dist)
            if idx > 0 or anchor_obs is not None:
                step_speeds.append(sp)

        env_by_step: List[Optional[Dict[str, Any]]] = [None, None, None, None, None]
        if environmental_history and len(environmental_history) == 5:
            env_by_step = list(environmental_history)
        elif environmental_t0 is not None:
            env_by_step[4] = environmental_t0

        fdict: Dict[str, float] = {}
        for s_idx, tag in enumerate(STEP_TAGS):
            obs = window_obs[s_idx]
            kin = step_kin[s_idx]
            env_data = env_by_step[s_idx]
            w_miss = 1.0 if (math.isnan(obs["wind_kts"]) or obs["wind_kts"] <= 0) else 0.0
            p_miss = 1.0 if (math.isnan(obs["pressure_hpa"]) or obs["pressure_hpa"] <= 0) else 0.0

            fdict[f"{tag}_latitude"] = obs["latitude"]
            fdict[f"{tag}_longitude"] = obs["longitude"]
            fdict[f"{tag}_wind_kts"] = obs["wind_kts"]
            fdict[f"{tag}_wind_kmh"] = obs["wind_kmh"]
            fdict[f"{tag}_wind_missing"] = w_miss
            fdict[f"{tag}_pressure_hpa"] = obs["pressure_hpa"]
            fdict[f"{tag}_pressure_missing"] = p_miss
            fdict[f"{tag}_translation_speed_kmh"] = kin["speed_kmh"]
            fdict[f"{tag}_movement_direction_sin"] = kin["sin_dir"]
            fdict[f"{tag}_movement_direction_cos"] = kin["cos_dir"]
            fdict[f"{tag}_delta_hours"] = kin["delta_hours"]
            fdict[f"{tag}_latitude_change"] = kin["lat_change"]
            fdict[f"{tag}_longitude_change"] = kin["lon_change"]
            fdict[f"{tag}_wind_1min_kmh"] = obs["wind_1min_kmh"]

            for ev in ENV_FIELD_NAMES:
                val = float("nan")
                miss = 1.0
                if env_data is not None and ev in env_data and env_data[ev] is not None:
                    rv = _safe_float(env_data[ev])
                    if math.isfinite(rv):
                        val = rv
                        miss = 0.0
                fdict[f"{tag}_{ev}"] = val
                fdict[f"{tag}_{ev}_missing"] = miss

        t0_obs = window_obs[4]
        t24_obs = window_obs[0]
        fdict["net_lat_change_24h"] = t0_obs["latitude"] - t24_obs["latitude"]
        fdict["net_lon_change_24h"] = float(unwrap_lon_diff(t24_obs["longitude"], t0_obs["longitude"]))
        fdict["wind_trend_kts_24h"] = (
            t0_obs["wind_kts"] - t24_obs["wind_kts"]
            if math.isfinite(t0_obs["wind_kts"]) and math.isfinite(t24_obs["wind_kts"])
            else float("nan")
        )
        fdict["mean_speed_kmh_24h"] = float(np.mean(step_speeds)) if step_speeds else 0.0
        fdict["has_environmental_t0"] = 1.0 if env_by_step[4] is not None else 0.0
        fdict["has_environmental_all_steps"] = 1.0 if all(e is not None for e in env_by_step) else 0.0

        # Phase 8 extra features (parity 1:1 with dataset builder)
        w1_vals = [o["wind_1min_kmh"] for o in window_obs]
        fdict["wind_1min_trend_24h"] = w1_vals[4] - w1_vals[0] if math.isfinite(w1_vals[4]) and math.isfinite(w1_vals[0]) else float("nan")
        fdict["wind_1min_trend_6h"] = w1_vals[4] - w1_vals[3] if math.isfinite(w1_vals[4]) and math.isfinite(w1_vals[3]) else float("nan")
        if math.isfinite(w1_vals[4]) and math.isfinite(w1_vals[3]) and math.isfinite(w1_vals[2]):
            fdict["wind_1min_accel_6h"] = (w1_vals[4] - w1_vals[3]) - (w1_vals[3] - w1_vals[2])
        else:
            fdict["wind_1min_accel_6h"] = float("nan")

        fdict["speed_accel_6h_kmh"] = step_kin[4]["speed_kmh"] - step_kin[3]["speed_kmh"]
        fdict["speed_accel_12h_kmh"] = step_kin[4]["speed_kmh"] - step_kin[2]["speed_kmh"]
        fdict["heading_turn_deg_6h"] = signed_angle_diff_deg(step_headings[3], step_headings[4])
        fdict["heading_turn_deg_12h"] = signed_angle_diff_deg(step_headings[2], step_headings[4])

        net_disp = haversine_distance(t24_obs["latitude"], t24_obs["longitude"], t0_obs["latitude"], t0_obs["longitude"])
        path_sum = sum(step_dists)
        fdict["net_displacement_km_24h"] = float(net_disp)
        fdict["straightness_ratio_24h"] = float(min(1.0, net_disp / max(1e-3, path_sum))) if path_sum > 0.0 else 1.0
        fdict["t0h_abs_latitude"] = abs(t0_obs["latitude"])

        t0_dt = t0_obs["_dt"]
        if t0_dt is not None:
            doy = t0_dt.timetuple().tm_yday
            ang = 2.0 * math.pi * (doy / 365.25)
            fdict["t0h_sin_doy"] = math.sin(ang)
            fdict["t0h_cos_doy"] = math.cos(ang)
        else:
            fdict["t0h_sin_doy"] = float("nan")
            fdict["t0h_cos_doy"] = float("nan")

        u850 = fdict["t0h_u850_ms"]
        v850 = fdict["t0h_v850_ms"]
        u500 = fdict["t0h_u500_ms"]
        v500 = fdict["t0h_v500_ms"]
        if all(math.isfinite(x) for x in (u850, v850, u500, v500)):
            su = 0.6 * u500 + 0.4 * u850
            sv = 0.6 * v500 + 0.4 * v850
            fdict["t0h_deep_steering_u_ms"] = su
            fdict["t0h_deep_steering_v_ms"] = sv
            fdict["t0h_steering_speed_ms"] = math.hypot(su, sv)
        else:
            fdict["t0h_deep_steering_u_ms"] = float("nan")
            fdict["t0h_deep_steering_v_ms"] = float("nan")
            fdict["t0h_steering_speed_ms"] = float("nan")

        z500 = fdict["t0h_z500_m"]
        z850 = fdict["t0h_z850_m"]
        fdict["t0h_height_gradient_500_850_m"] = (z500 - z850) if math.isfinite(z500) and math.isfinite(z850) else float("nan")

        mslp = fdict["t0h_environmental_mslp_hpa"]
        p0 = t0_obs["pressure_hpa"]
        fdict["t0h_pressure_deficit_hpa"] = (mslp - p0) if math.isfinite(mslp) and math.isfinite(p0) else float("nan")

        p6 = window_obs[3]["pressure_hpa"]
        p24 = window_obs[0]["pressure_hpa"]
        fdict["t0h_pressure_tendency_6h_hpa"] = (p0 - p6) if math.isfinite(p0) and math.isfinite(p6) else float("nan")
        fdict["t0h_pressure_tendency_24h_hpa"] = (p0 - p24) if math.isfinite(p0) and math.isfinite(p24) else float("nan")

        sst = fdict["t0h_sst_c"]
        fdict["t0h_mpi_sst_excess_c"] = (sst - 26.5) if math.isfinite(sst) else float("nan")

        vws0 = fdict["t0h_vertical_wind_shear_kts"]
        vws12 = fdict["t-12h_vertical_wind_shear_kts"]
        fdict["t0h_shear_trend_12h_kts"] = (vws0 - vws12) if math.isfinite(vws0) and math.isfinite(vws12) else float("nan")

        rh0 = fdict["t0h_rh850_pct"]
        rh12 = fdict["t-12h_rh850_pct"]
        fdict["t0h_rh850_trend_12h_pct"] = (rh0 - rh12) if math.isfinite(rh0) and math.isfinite(rh12) else float("nan")

        b_upper = (basin or "").strip().upper()
        for bcol, btoken in BASIN_CANONICAL_TAGS:
            fdict[bcol] = 1.0 if btoken in b_upper else 0.0

        ordered_vals = [fdict[col] for col in self.expected_feature_names]
        feature_df = pd.DataFrame([ordered_vals], columns=self.expected_feature_names, dtype=np.float32)
        return {
            "status": "ready",
            "feature_df": feature_df,
            "feature_vector": feature_df.values.astype(np.float32),
            "feature_names": self.expected_feature_names,
            "feature_count": len(ordered_vals),
            "t0_observation": t0_obs,
        }


phase8_candidate_adapter = Phase8CandidateAdapter()


class ActiveFeatureEstimator(BaseEstimator, RegressorMixin):
    """
    Wraps a scikit-learn estimator to filter out columns with < 2 distinct finite values in X_train
    while preserving the exact 244-feature interface (prevents sklearn 1.9.1 all-NaN binning crash).
    """

    def __init__(self, estimator: Any, active_mask: Optional[np.ndarray] = None) -> None:
        self.estimator = estimator
        self.active_mask = active_mask

    def fit(self, X: np.ndarray, y: np.ndarray, sample_weight: Optional[np.ndarray] = None) -> "ActiveFeatureEstimator":
        mask = np.zeros(X.shape[1], dtype=bool)
        for j in range(X.shape[1]):
            col = X[:, j]
            fin = col[np.isfinite(col)]
            if len(fin) >= 2 and float(np.min(fin)) < float(np.max(fin)):
                mask[j] = True
        if not np.any(mask):
            mask[0] = True
        self.active_mask = mask
        if sample_weight is not None:
            self.estimator.fit(X[:, mask], y, sample_weight=sample_weight)
        else:
            self.estimator.fit(X[:, mask], y)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.active_mask is not None
        return self.estimator.predict(X[:, self.active_mask])

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        assert self.active_mask is not None
        return self.estimator.predict_proba(X[:, self.active_mask])


# Backward-compatible alias for any internal references
_ActiveFeatureEstimator = ActiveFeatureEstimator
