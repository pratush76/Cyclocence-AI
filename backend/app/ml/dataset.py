"""
Standardized dataset specification, feature engineering, and sequence generation
for historical cyclone observations (IMD / IBTrACS / RSMC Best Track formats).

Provides a single shared feature-engineering pipeline for both ML training and inference.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union
import numpy as np

logger = logging.getLogger("cyclone_api.ml")

# Milestone target horizons (hours and steps)
HORIZON_HOURS: Dict[str, int] = {
    "6h": 6,
    "12h": 12,
    "24h": 24,
    "48h": 48,
    "72h": 72,
}
TARGET_HORIZONS: List[str] = list(HORIZON_HOURS.keys())

# Standard 5-step 24h history window steps (from t-24h to t0)
STEP_TAGS: List[str] = ["t-24h", "t-18h", "t-12h", "t-6h", "t0h"]
DEFAULT_SEQ_LEN: int = len(STEP_TAGS)  # 5 steps = 24h history at 6-hour resolution

# 41 features per 6-hourly observation step
RAW_STEP_FEATURE_NAMES: List[str] = [
    # Cyclone kinematic and observation features
    "latitude",
    "longitude",
    "wind_kts",
    "wind_kmh",
    "wind_missing",
    "pressure_hpa",
    "pressure_missing",
    "translation_speed_kmh",
    "movement_direction_sin",
    "movement_direction_cos",
    "delta_hours",
    "latitude_change",
    "longitude_change",
    # Environmental meteorological reanalysis predictors + missing indicators
    "environmental_mslp_hpa",
    "environmental_mslp_hpa_missing",
    "surface_pressure_hpa",
    "surface_pressure_hpa_missing",
    "u850_ms",
    "u850_ms_missing",
    "v850_ms",
    "v850_ms_missing",
    "u500_ms",
    "u500_ms_missing",
    "v500_ms",
    "v500_ms_missing",
    "t850_c",
    "t850_c_missing",
    "rh850_pct",
    "rh850_pct_missing",
    "z850_m",
    "z850_m_missing",
    "z500_m",
    "z500_m_missing",
    "vorticity850_s1",
    "vorticity850_s1_missing",
    "vertical_wind_shear_kts",
    "vertical_wind_shear_kts_missing",
    "precipitation_mm",
    "precipitation_mm_missing",
    "sst_c",
    "sst_c_missing",
]

NUM_RAW_STEP_FEATURES: int = len(RAW_STEP_FEATURE_NAMES)  # 41

# Summary features computed across the 24h window
SUMMARY_FEATURE_NAMES: List[str] = [
    "net_lat_change_24h",
    "net_lon_change_24h",
    "wind_trend_kts_24h",
    "mean_speed_kmh_24h",
    "has_environmental_t0",
    "has_environmental_all_steps",
]

# Comprehensive 211-dimensional feature schema
FULL_FEATURE_NAMES: List[str] = [
    f"{tag}_{feat}" for tag in STEP_TAGS for feat in RAW_STEP_FEATURE_NAMES
] + SUMMARY_FEATURE_NAMES

NUM_FULL_FEATURES: int = len(FULL_FEATURE_NAMES)  # 211

# Backward-compatible 11 legacy features
LEGACY_FEATURE_NAMES: List[str] = [
    "latitude",
    "longitude",
    "wind_kts",
    "wind_kmh",
    "pressure_hpa",
    "translation_speed_kmh",
    "movement_direction_sin",
    "movement_direction_cos",
    "delta_hours",
    "latitude_change",
    "longitude_change",
]
FEATURE_NAMES: List[str] = FULL_FEATURE_NAMES
NUM_FEATURES: int = NUM_FULL_FEATURES


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate geodesic great-circle distance (km) between two points on Earth
    with correct International Date Line (+180/-180) unwrapping.
    """
    R = 6371.0  # Mean Earth radius in km
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlon = ((lon2 - lon1 + 180.0) % 360.0) - 180.0
    dlambda = np.radians(dlon)

    a = np.sin(dphi / 2.0) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlambda / 2.0) ** 2
    c = 2.0 * np.arctan2(np.sqrt(np.clip(a, 0.0, 1.0)), np.sqrt(np.clip(1.0 - a, 0.0, 1.0)))
    return float(R * c)


def forward_azimuth(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate geodesic initial bearing / forward azimuth (degrees [0, 360))
    from point 1 to point 2 with dateline unwrapping.
    """
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dlon = ((lon2 - lon1 + 180.0) % 360.0) - 180.0
    dlambda = np.radians(dlon)

    y = np.sin(dlambda) * np.cos(phi2)
    x = np.cos(phi1) * np.sin(phi2) - np.sin(phi1) * np.cos(phi2) * np.cos(dlambda)
    bearing_rad = np.arctan2(y, x)
    return float((np.degrees(bearing_rad) + 360.0) % 360.0)


def unwrap_lon_diff(lon1: float, lon2: float) -> float:
    """
    Calculate shortest longitudinal delta (lon2 - lon1) in degrees [-180, 180],
    correctly unwrapping around the 180° meridian.
    """
    return float(((lon2 - lon1 + 180.0) % 360.0) - 180.0)


@dataclass
class CycloneObservation:
    """A single clean historical or operational observation point."""
    timestamp: datetime
    latitude: float
    longitude: float
    wind_kts: float
    pressure_hpa: Optional[float] = None
    wind_kmh: Optional[float] = None
    wind_ms: Optional[float] = None
    translation_distance_km: Optional[float] = None
    translation_speed_kmh: Optional[float] = None
    movement_direction_deg: Optional[float] = None
    movement_direction_sin: Optional[float] = None
    movement_direction_cos: Optional[float] = None
    delta_hours: Optional[float] = None
    latitude_change: Optional[float] = None
    longitude_change: Optional[float] = None

    def __post_init__(self) -> None:
        # Guarantee derived wind units
        if self.wind_kmh is None and self.wind_kts is not None:
            self.wind_kmh = float(self.wind_kts * 1.852)
        if self.wind_ms is None and self.wind_kts is not None:
            self.wind_ms = float(self.wind_kts * (1852.0 / 3600.0))
        # Ensure pressure 0 is treated as missing
        if self.pressure_hpa is not None and (self.pressure_hpa <= 0 or np.isnan(self.pressure_hpa)):
            self.pressure_hpa = None


def compute_step_features(
    curr_obs: CycloneObservation,
    prev_obs: Optional[CycloneObservation] = None,
) -> np.ndarray:
    """
    Compute standard 11-dimensional feature vector for an observation step.
    Shared identically across both ML training dataset construction and live inference.

    Features:
      0: latitude (deg)
      1: longitude (deg in [-180, 180])
      2: wind_kts (knots)
      3: wind_kmh (km/h)
      4: pressure_hpa (hPa, np.nan if missing)
      5: translation_speed_kmh (km/h, 0.0 or np.nan if no prior step)
      6: movement_direction_sin (sin of bearing)
      7: movement_direction_cos (cos of bearing)
      8: delta_hours (hours elapsed from previous observation)
      9: latitude_change (curr_lat - prev_lat)
      10: longitude_change (curr_lon - prev_lon unwrap)
    """
    lat = float(curr_obs.latitude)
    lon = float(curr_obs.longitude)
    w_kts = float(curr_obs.wind_kts)
    w_kmh = float(curr_obs.wind_kmh if curr_obs.wind_kmh is not None else w_kts * 1.852)
    p_hpa = float(curr_obs.pressure_hpa) if curr_obs.pressure_hpa is not None else np.nan

    if prev_obs is not None:
        delta_sec = (curr_obs.timestamp - prev_obs.timestamp).total_seconds()
        d_hrs = float(delta_sec / 3600.0) if delta_sec > 0 else 6.0
        d_km = haversine_distance(prev_obs.latitude, prev_obs.longitude, lat, lon)
        speed = float(d_km / d_hrs) if d_hrs > 0 else 0.0
        lat_chg = float(lat - prev_obs.latitude)
        lon_chg = unwrap_lon_diff(prev_obs.longitude, lon)

        if d_km > 1e-4:
            az = forward_azimuth(prev_obs.latitude, prev_obs.longitude, lat, lon)
            az_rad = np.radians(az)
            sin_az = float(np.sin(az_rad))
            cos_az = float(np.cos(az_rad))
        else:
            sin_az = 0.0
            cos_az = 1.0
    else:
        # First observation: use stored values if available, else standard baseline
        d_hrs = curr_obs.delta_hours if curr_obs.delta_hours is not None else 6.0
        speed = curr_obs.translation_speed_kmh if curr_obs.translation_speed_kmh is not None else 0.0
        sin_az = curr_obs.movement_direction_sin if curr_obs.movement_direction_sin is not None else 0.0
        cos_az = curr_obs.movement_direction_cos if curr_obs.movement_direction_cos is not None else 1.0
        lat_chg = curr_obs.latitude_change if curr_obs.latitude_change is not None else 0.0
        lon_chg = curr_obs.longitude_change if curr_obs.longitude_change is not None else 0.0

    return np.array([
        lat,
        lon,
        w_kts,
        w_kmh,
        p_hpa,
        speed,
        sin_az,
        cos_az,
        d_hrs,
        lat_chg,
        lon_chg,
    ], dtype=np.float32)


@dataclass
class CycloneTrackSequence:
    """A chronological sequence of verified historical cyclone observations."""
    storm_id: str
    name: str
    basin: str
    year: int
    observations: List[CycloneObservation] = field(default_factory=list)


def extract_track_training_windows(
    tracks: List[CycloneTrackSequence],
    seq_len: int = DEFAULT_SEQ_LEN,
    horizons: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """
    Extract contiguous 6-hourly sliding window sequences and multi-horizon targets.
    
    Guarantees:
      - All seq_len input steps are strictly consecutive 6-hour points (delta_hours == 6.0).
      - Zero gap-crossing sequences.
      - Targets are genuine future observations at exact timestamps (or marked invalid if missing).
    """
    target_horizons = horizons or HORIZON_HOURS
    
    samples_X: List[np.ndarray] = []
    sample_metadata: List[Dict[str, Any]] = []
    
    targets_lat_lon: Dict[str, List[Tuple[float, float]]] = {h: [] for h in target_horizons}
    targets_wind_kts: Dict[str, List[float]] = {h: [] for h in target_horizons}
    targets_mask: Dict[str, List[bool]] = {h: [] for h in target_horizons}
    
    for track in tracks:
        obs = track.observations
        n_obs = len(obs)
        if n_obs < seq_len:
            continue
            
        # Timestamp index map for O(1) exact future point lookup
        ts_map = {o.timestamp: idx for idx, o in enumerate(obs)}
        
        for i in range(seq_len - 1, n_obs):
            win_obs = obs[i - seq_len + 1 : i + 1]
            
            # Verify 6-hour contiguous pacing across all window steps
            is_contiguous = True
            for k in range(1, seq_len):
                dt_sec = (win_obs[k].timestamp - win_obs[k - 1].timestamp).total_seconds()
                if abs(dt_sec - 21600) > 1.0:  # 21600 sec = 6 hours
                    is_contiguous = False
                    break
                    
            if not is_contiguous:
                continue
                
            # Build feature array (seq_len, 11)
            feat_matrix = []
            for k in range(seq_len):
                prev_o = win_obs[k - 1] if k > 0 else (obs[i - seq_len] if (i - seq_len >= 0) else None)
                feat_vec = compute_step_features(win_obs[k], prev_o)
                feat_matrix.append(feat_vec)
                
            anchor_obs = win_obs[-1]
            anchor_ts = anchor_obs.timestamp
            
            samples_X.append(np.array(feat_matrix, dtype=np.float32))
            sample_metadata.append({
                "storm_id": track.storm_id,
                "name": track.name,
                "basin": track.basin,
                "year": track.year,
                "anchor_timestamp": anchor_ts.isoformat(),
            })
            
            # Lookup target for each horizon
            for h_name, h_hours in target_horizons.items():
                target_ts = anchor_ts + np.timedelta64(h_hours, "h")
                # Check in timestamp map
                target_dt = anchor_ts.replace(tzinfo=anchor_ts.tzinfo) + (
                    # Use standard timedelta
                    datetime.resolution * 0
                )
                from datetime import timedelta
                expected_dt = anchor_ts + timedelta(hours=h_hours)
                
                if expected_dt in ts_map:
                    tgt_obs = obs[ts_map[expected_dt]]
                    targets_lat_lon[h_name].append((tgt_obs.latitude, tgt_obs.longitude))
                    targets_wind_kts[h_name].append(tgt_obs.wind_kts)
                    targets_mask[h_name].append(True)
                else:
                    targets_lat_lon[h_name].append((np.nan, np.nan))
                    targets_wind_kts[h_name].append(np.nan)
                    targets_mask[h_name].append(False)

    num_samples = len(samples_X)
    if num_samples == 0:
        X_arr = np.empty((0, seq_len, NUM_FEATURES), dtype=np.float32)
    else:
        X_arr = np.array(samples_X, dtype=np.float32)
        
    y_lat_lon = {h: np.array(targets_lat_lon[h], dtype=np.float32) for h in target_horizons}
    y_wind = {h: np.array(targets_wind_kts[h], dtype=np.float32) for h in target_horizons}
    y_mask = {h: np.array(targets_mask[h], dtype=bool) for h in target_horizons}

    return {
        "X": X_arr,
        "y_lat_lon": y_lat_lon,
        "y_wind": y_wind,
        "y_mask": y_mask,
        "metadata": sample_metadata,
        "feature_names": FEATURE_NAMES,
        "horizons": target_horizons,
    }
