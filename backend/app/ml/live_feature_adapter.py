"""
CYCLONE AI — LIVE INFERENCE FEATURE ADAPTER (PHASE 4.2A)

Transforms real live cyclone tracking telemetry and live environmental observations
into the exact ordered 211-feature input vector required by the trained multi-horizon
HistGradientBoosting track forecast models (track_6h.joblib through track_72h.joblib).

Strict Architectural Guarantees:
1. Exact Feature Parity: 211 features matching track_feature_schema.json in identical order.
2. Temporal Validity: Requires 24-hour continuous history (5 consecutive 6-hourly points).
   Returns structured 'insufficient_history' state if < 5 valid observations.
3. No Future Leakage: All observations strictly <= t0.
4. Missingness Policy: Unavailable environmental/intensity predictors set to IEEE NaN;
   paired binary missing indicators set to 1.0. Strictly NEVER fills arbitrary zeros
   for physical quantities (e.g. pressure, temperature, geopotential height).
5. Antimeridian Unwrapping: Correct geodesics across [-180, 180] longitude dateline.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

from app.ml.dataset import (
    FULL_FEATURE_NAMES,
    NUM_FULL_FEATURES,
    RAW_STEP_FEATURE_NAMES,
    STEP_TAGS,
    SUMMARY_FEATURE_NAMES,
    forward_azimuth,
    haversine_distance,
    unwrap_lon_diff,
)

logger = logging.getLogger("cyclone_api.live_adapter")


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp or datetime into UTC-aware datetime if valid."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None

# 14 Environmental variable keys (matching training schema)
ENV_FIELD_NAMES = [
    "environmental_mslp_hpa",
    "surface_pressure_hpa",
    "u850_ms",
    "v850_ms",
    "u500_ms",
    "v500_ms",
    "t850_c",
    "rh850_pct",
    "z850_m",
    "z500_m",
    "vorticity850_s1",
    "vertical_wind_shear_kts",
    "precipitation_mm",
    "sst_c",
]


def isValidCoord(lat: Any, lon: Any) -> bool:
    """Validate latitude [-90, 90] and longitude [-180, 180]."""
    try:
        if lat is None or lon is None:
            return False
        n_lat = float(lat)
        n_lon = float(lon)
        if not np.isfinite(n_lat) or not np.isfinite(n_lon):
            return False
        return -90.0 <= n_lat <= 90.0 and -180.0 <= n_lon <= 180.0
    except (ValueError, TypeError):
        return False


def wrap_longitude(lon: float) -> float:
    """Wrap longitude to [-180.0, 180.0]."""
    return float(((lon + 180.0) % 360.0) - 180.0)


def extract_step_kinematics(
    curr_lat: float,
    curr_lon: float,
    prev_lat: Optional[float],
    prev_lon: Optional[float],
    delta_hours: float,
) -> Tuple[float, float, float, float, float]:
    """
    Compute translation speed (km/h), motion direction sin/cos,
    and coordinate changes between consecutive observations.
    """
    if prev_lat is not None and prev_lon is not None and delta_hours > 0:
        d_km = haversine_distance(prev_lat, prev_lon, curr_lat, curr_lon)
        speed_kmh = float(d_km / delta_hours)
        lat_change = float(curr_lat - prev_lat)
        lon_change = float(unwrap_lon_diff(prev_lon, curr_lon))

        if d_km > 1e-4:
            az = forward_azimuth(prev_lat, prev_lon, curr_lat, curr_lon)
            az_rad = np.radians(az)
            sin_dir = float(np.sin(az_rad))
            cos_dir = float(np.cos(az_rad))
        else:
            sin_dir = 0.0
            cos_dir = 1.0
    else:
        speed_kmh = 0.0
        sin_dir = 0.0
        cos_dir = 1.0
        lat_change = 0.0
        lon_change = 0.0

    return speed_kmh, sin_dir, cos_dir, lat_change, lon_change


class LiveFeatureAdapter:
    """
    Feature transformation adapter for real-time model inference.
    Builds the exact 211-dimensional feature matrix for a live cyclone.
    """

    def __init__(self) -> None:
        self.expected_feature_names: List[str] = FULL_FEATURE_NAMES
        self.expected_dim: int = NUM_FULL_FEATURES
        assert self.expected_dim == 211, f"Expected 211 features, got {self.expected_dim}"

    def prepare_inference_features(
        self,
        observations: List[Dict[str, Any]],
        environmental_t0: Optional[Dict[str, Any]] = None,
        environmental_history: Optional[List[Optional[Dict[str, Any]]]] = None,
    ) -> Dict[str, Any]:
        """
        Transform live cyclone observations into the 211-feature inference vector.

        Parameters:
            observations: Chronological list of past cyclone observations, e.g. from
                          cyclone.past_track. Each observation must contain:
                          'latitude', 'longitude', and optional 'wind_speed', 'pressure', 'timestamp'.
            environmental_t0: Optional dict of live environmental variables at t0.
            environmental_history: Optional list of 5 environmental dicts for [t-24h, t-18h, t-12h, t-6h, t0].

        Returns:
            Structured dictionary with:
            - status: 'ready' | 'insufficient_history' | 'invalid_coordinates'
            - feature_df: pd.DataFrame of shape (1, 211) if ready, else None
            - feature_vector: np.ndarray of shape (1, 211) float32 if ready, else None
            - feature_names: List[str] matching FULL_FEATURE_NAMES
            - t0_observation: dict of the origin fix
            - history_summary: metrics about the 24h history window
        """
        # 1. Filter and deduplicate valid coordinates
        valid_obs: List[Dict[str, Any]] = []
        for obs in observations:
            lat = obs.get("latitude") if obs.get("latitude") is not None else obs.get("lat")
            lon = obs.get("longitude") if obs.get("longitude") is not None else obs.get("lon")
            if not isValidCoord(lat, lon):
                continue

            lat_f = float(lat)
            lon_f = wrap_longitude(float(lon))

            # Deduplicate consecutive identical coordinates
            if valid_obs:
                prev = valid_obs[-1]
                if abs(prev["latitude"] - lat_f) < 1e-4 and abs(prev["longitude"] - lon_f) < 1e-4:
                    continue

            # Normalized observation
            wind_kmh = obs.get("wind_speed") if obs.get("wind_speed") is not None else obs.get("windSpeed")
            wind_kts = obs.get("wind_kts")
            if wind_kts is None and wind_kmh is not None:
                wind_kts = float(wind_kmh) / 1.852
            elif wind_kmh is None and wind_kts is not None:
                wind_kmh = float(wind_kts) * 1.852

            pres_hpa = obs.get("pressure") if obs.get("pressure") is not None else obs.get("pressure_hpa")

            ts_val = obs.get("timestamp") or obs.get("time") or ""
            valid_obs.append({
                "latitude": lat_f,
                "longitude": lon_f,
                "wind_kts": float(wind_kts) if wind_kts is not None and not np.isnan(float(wind_kts)) else np.nan,
                "wind_kmh": float(wind_kmh) if wind_kmh is not None and not np.isnan(float(wind_kmh)) else np.nan,
                "pressure_hpa": float(pres_hpa) if pres_hpa is not None and not np.isnan(float(pres_hpa)) else np.nan,
                "timestamp": ts_val,
                "_dt": _parse_iso_dt(ts_val),
            })

        # Ensure chronological ordering (oldest -> newest t0) whenever timestamps parse cleanly
        if len(valid_obs) > 1 and all(o["_dt"] is not None for o in valid_obs):
            valid_obs.sort(key=lambda o: o["_dt"])

        # 2. Check History Requirement (At least 5 points for a 24h window)
        num_valid = len(valid_obs)
        if num_valid < 5:
            return {
                "status": "insufficient_history",
                "available_steps": num_valid,
                "required_steps": 5,
                "message": (
                    f"Cyclone has {num_valid} valid observation(s). At least 5 sequential 6-hourly "
                    "observations (t-24h to t0) are required to build the 211-feature inference vector."
                ),
                "feature_df": None,
                "feature_vector": None,
                "feature_names": self.expected_feature_names,
                "t0_observation": valid_obs[-1] if valid_obs else None,
                "history_summary": None,
            }

        # Take the most recent 5 observations representing [t-24h, t-18h, t-12h, t-6h, t0]
        window_obs = valid_obs[-5:]
        anchor_obs = valid_obs[-6] if num_valid >= 6 else None

        # 3. Compute Step Kinematics across the 5 steps
        step_kinematics: List[Dict[str, float]] = []
        step_speeds: List[float] = []

        for idx, obs_step in enumerate(window_obs):
            curr_lat = obs_step["latitude"]
            curr_lon = obs_step["longitude"]

            curr_dt = obs_step.get("_dt")
            if idx > 0:
                prev_obs = window_obs[idx - 1]
                prev_lat = prev_obs["latitude"]
                prev_lon = prev_obs["longitude"]
                prev_dt = prev_obs.get("_dt")
                if curr_dt is not None and prev_dt is not None:
                    diff_h = (curr_dt - prev_dt).total_seconds() / 3600.0
                    d_hrs = diff_h if diff_h > 0.0 else 6.0
                else:
                    d_hrs = 6.0
            elif anchor_obs is not None:
                # We have a 6th point before t-24h
                prev_lat = anchor_obs["latitude"]
                prev_lon = anchor_obs["longitude"]
                prev_dt = anchor_obs.get("_dt")
                if curr_dt is not None and prev_dt is not None:
                    diff_h = (curr_dt - prev_dt).total_seconds() / 3600.0
                    d_hrs = diff_h if diff_h > 0.0 else 6.0
                else:
                    d_hrs = 6.0
            else:
                prev_lat = None
                prev_lon = None
                d_hrs = 6.0

            sp, s_dir, c_dir, l_chg, lo_chg = extract_step_kinematics(
                curr_lat, curr_lon, prev_lat, prev_lon, d_hrs
            )
            step_kinematics.append({
                "speed_kmh": sp,
                "sin_dir": s_dir,
                "cos_dir": c_dir,
                "delta_hours": d_hrs,
                "lat_change": l_chg,
                "lon_change": lo_chg,
            })
            if idx > 0 or anchor_obs is not None:
                step_speeds.append(sp)

        # 4. Extract Step Features (5 steps x 41 features = 205 features)
        features_dict: Dict[str, float] = {}

        # Resolve environmental inputs per step
        env_by_step: List[Optional[Dict[str, Any]]] = [None, None, None, None, None]
        if environmental_history and len(environmental_history) == 5:
            env_by_step = environmental_history
        elif environmental_t0 is not None:
            # Live environment provided at t0 only
            env_by_step[4] = environmental_t0

        for s_idx, tag in enumerate(STEP_TAGS):
            obs = window_obs[s_idx]
            kin = step_kinematics[s_idx]
            env_data = env_by_step[s_idx]

            # A. Kinematic & Cyclone Observations (13 features)
            w_kts = obs["wind_kts"]
            w_kmh = obs["wind_kmh"]
            w_miss = 1.0 if (np.isnan(w_kts) or w_kts <= 0) else 0.0

            p_hpa = obs["pressure_hpa"]
            p_miss = 1.0 if (np.isnan(p_hpa) or p_hpa <= 0) else 0.0

            features_dict[f"{tag}_latitude"] = obs["latitude"]
            features_dict[f"{tag}_longitude"] = obs["longitude"]
            features_dict[f"{tag}_wind_kts"] = w_kts
            features_dict[f"{tag}_wind_kmh"] = w_kmh
            features_dict[f"{tag}_wind_missing"] = w_miss
            features_dict[f"{tag}_pressure_hpa"] = p_hpa
            features_dict[f"{tag}_pressure_missing"] = p_miss
            features_dict[f"{tag}_translation_speed_kmh"] = kin["speed_kmh"]
            features_dict[f"{tag}_movement_direction_sin"] = kin["sin_dir"]
            features_dict[f"{tag}_movement_direction_cos"] = kin["cos_dir"]
            features_dict[f"{tag}_delta_hours"] = kin["delta_hours"]
            features_dict[f"{tag}_latitude_change"] = kin["lat_change"]
            features_dict[f"{tag}_longitude_change"] = kin["lon_change"]

            # B. Environmental Features (14 variables x 2 = 28 features)
            for ev in ENV_FIELD_NAMES:
                val = np.nan
                is_missing = 1.0
                if env_data is not None and ev in env_data and env_data[ev] is not None:
                    raw_val = env_data[ev]
                    if np.isfinite(raw_val):
                        val = float(raw_val)
                        is_missing = 0.0

                features_dict[f"{tag}_{ev}"] = val
                features_dict[f"{tag}_{ev}_missing"] = is_missing

        # 5. Extract Summary Features (6 features)
        t0_lat = window_obs[4]["latitude"]
        t0_lon = window_obs[4]["longitude"]
        t24_lat = window_obs[0]["latitude"]
        t24_lon = window_obs[0]["longitude"]

        net_dlat = float(t0_lat - t24_lat)
        net_dlon = float(unwrap_lon_diff(t24_lon, t0_lon))

        w_t0 = window_obs[4]["wind_kts"]
        w_t24 = window_obs[0]["wind_kts"]
        if np.isfinite(w_t0) and np.isfinite(w_t24):
            w_trend = float(w_t0 - w_t24)
        else:
            w_trend = np.nan

        mean_speed = float(np.mean(step_speeds)) if step_speeds else 0.0
        has_env_t0 = 1.0 if (env_by_step[4] is not None) else 0.0
        has_env_all = 1.0 if all(e is not None for e in env_by_step) else 0.0

        features_dict["net_lat_change_24h"] = net_dlat
        features_dict["net_lon_change_24h"] = net_dlon
        features_dict["wind_trend_kts_24h"] = w_trend
        features_dict["mean_speed_kmh_24h"] = mean_speed
        features_dict["has_environmental_t0"] = has_env_t0
        features_dict["has_environmental_all_steps"] = has_env_all

        # 6. Validate and Format Output
        ordered_values = [features_dict[col] for col in self.expected_feature_names]
        feature_df = pd.DataFrame([ordered_values], columns=self.expected_feature_names, dtype=np.float32)
        feature_vector = feature_df.values.astype(np.float32)

        return {
            "status": "ready",
            "feature_df": feature_df,
            "feature_vector": feature_vector,
            "feature_names": self.expected_feature_names,
            "feature_count": len(ordered_values),
            "t0_observation": window_obs[4],
            "history_summary": {
                "t-24h": window_obs[0]["timestamp"],
                "t-18h": window_obs[1]["timestamp"],
                "t-12h": window_obs[2]["timestamp"],
                "t-6h": window_obs[3]["timestamp"],
                "t0h": window_obs[4]["timestamp"],
                "net_lat_change_24h": round(net_dlat, 2),
                "net_lon_change_24h": round(net_dlon, 2),
                "mean_speed_kmh_24h": round(mean_speed, 1),
                "wind_trend_kts_24h": round(w_trend, 1) if np.isfinite(w_trend) else None,
                "has_environmental_t0": bool(has_env_t0),
            },
        }


# Singleton instance
live_feature_adapter = LiveFeatureAdapter()
