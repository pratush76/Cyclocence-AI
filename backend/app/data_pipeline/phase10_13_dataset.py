"""
GSD Phase 10.13.7 — Expanded Candidate Feature Dataset Builder (Schema v9.0.0).

Strictly preserves Phase 8 `phase8_candidate_features.parquet` & `v8.0.0` unchanged.
Builds separately versioned `phase10_13_features_v9.parquet` and `candidate_feature_schema_v9.json`:
  - Combines global_tracks_6h_v9.parquet (with IBTrACS TRACK_TYPE provenance)
  - Extends NCEP R1 6-hourly coverage cleanly back to 2000-2026 + adds 200 hPa, 700 hPa, omega500
  - Joins NOAA OISST v2.1 daily 0.25 deg SST + Anomaly (-2 day lagged) while retaining ERSST v5
  - Adds Coriolis beta-drift, 3-level steering divergence, baroclinic trough, and intensity physics
  - Joins stratified Open-Meteo ERA5 surface reanalysis STRICTLY as isolated offline research columns
  - Enforces storm-wise chronological splits & nested GroupKFold CV folds on development storms (<= 2018).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase7_pipeline import _forward_azimuth_vec, _haversine_vec, _unwrap_lon_diff
from app.ml.dataset import HORIZON_HOURS, STEP_TAGS
from app.ml.live_feature_adapter import ENV_FIELD_NAMES
from app.ml.phase8_features import BASIN_CANONICAL_TAGS, CANDIDATE_FEATURE_NAMES, signed_angle_diff_deg

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase10_13_dataset")

DATA_DIR = BACKEND_DIR / "data"
V9_TRACKS_PARQUET = DATA_DIR / "clean" / "global_cyclone_tracks" / "global_tracks_6h_v9.parquet"
CLEAN_TRACKS_6H = DATA_DIR / "clean" / "global_cyclone_tracks" / "global_tracks_6h.parquet"
NCEP_V9_DIR = DATA_DIR / "processed" / "ml" / "env_cache_v9"
NCEP_P8_DIR = DATA_DIR / "processed" / "ml" / "env_cache"
ERSST_ENV_OBS = DATA_DIR / "processed" / "ml" / "phase8_env_observations.parquet"
OISST_V9_DIR = DATA_DIR / "processed" / "ml" / "oisst_cache_v9"
ERA5_V9_PARQUET = DATA_DIR / "processed" / "ml" / "era5_surface_sample_v9.parquet"

V9_FEATURES_PARQUET = DATA_DIR / "processed" / "ml" / "phase10_13_features_v9.parquet"
OUT_ROOT = BACKEND_DIR / "ml_models" / "candidates" / "phase10_13"
V9_SCHEMA_JSON = OUT_ROOT / "schemas" / "candidate_feature_schema_v9.json"
V9_STATS_JSON = DATA_DIR / "reports" / "phase10_13" / "phase10_13_dataset_stats.json"

TRAIN_MAX_YEAR = 2012
VAL_MAX_YEAR = 2018

V9_UPPER_AND_PHYS_EXTRA_FEATURES: List[str] = [
    # Upper & mid-tropospheric NCEP R1 (operational GFS/IFS parity at 200/700/500 hPa)
    "t0h_u200_ms",
    "t0h_v200_ms",
    "t0h_z200_m",
    "t0h_omega500_pas",
    "t0h_rh700_pct",
    "t0h_upper_env_missing",
    "t0h_deep_shear_200_850_kts",
    "t0h_deep_steering_3lvl_u_ms",
    "t0h_deep_steering_3lvl_v_ms",
    "t0h_deep_steering_speed_ms",
    "t0h_shear_200_850_trend_6h_kts",
    "t0h_vorticity_trend_6h_1e5",
    # Kinematic steering-divergence & Coriolis physics
    "t0h_steer_motion_du_ms",
    "t0h_steer_motion_dv_ms",
    "t0h_steer_cross_motion",
    "t0h_steer_dot_motion",
    "t0h_coriolis_beta_1e11",
    "t0h_beta_steering_coupling",
    "t0h_baroclinic_lat_v500",
    "t0h_thickness_anomaly_m",
    "t0h_hemi_cos_doy",
    "t0h_hemi_sin_doy",
    # High-resolution daily NOAA OISST v2.1 ocean environment (-2d lagged) + ERSST-compatible MPI
    "t0h_oisst_sst_c",
    "t0h_oisst_anom_c",
    "t0h_oisst_env_mean_c",
    "t0h_oisst_grad_c_100km",
    "t0h_oisst_missing",
    "t0h_best_sst_c",
    "t0h_mpi_headroom_kmh",
    "t0h_sst_shear_index",
    "t0h_moisture_shear_ratio",
]

V9_OPERATIONAL_FEATURES: List[str] = list(CANDIDATE_FEATURE_NAMES) + V9_UPPER_AND_PHYS_EXTRA_FEATURES
V9_RESEARCH_ONLY_COLS: List[str] = [
    "era5_mslp_hpa",
    "era5_wind10m_kmh",
    "era5_precip_mm",
    "era5_cloud_cover_pct",
    "era5_vpd_kpa",
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest()


def _load_extended_env() -> pd.DataFrame:
    """Merge Phase 8 ERSST + NCEP R1 with extended 2000-2026 upper-air NCEP R1 & OISST v2.1 caches."""
    v9_parts = sorted(NCEP_V9_DIR.glob("ncep_r1_ext_*.parquet"))
    if v9_parts:
        ncep_ext = pd.concat([pd.read_parquet(p) for p in v9_parts], ignore_index=True)
        ncep_ext = ncep_ext.drop_duplicates(["storm_id", "observation_time"])
    elif NCEP_P8_DIR.exists() and list(NCEP_P8_DIR.glob("ncep_r1_*.parquet")):
        ncep_ext = pd.concat([pd.read_parquet(p) for p in sorted(NCEP_P8_DIR.glob("ncep_r1_*.parquet"))], ignore_index=True)
        ncep_ext = ncep_ext.drop_duplicates(["storm_id", "observation_time"])
    else:
        ncep_ext = pd.DataFrame(columns=["storm_id", "observation_time"])

    # Bring ERSST sst_c strictly from Phase 8 env observations where available
    if ERSST_ENV_OBS.exists():
        ers = pd.read_parquet(ERSST_ENV_OBS, columns=["storm_id", "observation_time", "sst_c"]).drop_duplicates(
            ["storm_id", "observation_time"]
        )
        ncep_ext = ncep_ext.merge(ers, on=["storm_id", "observation_time"], how="outer")

    # Join daily OISST v2.1 (-2 day lagged)
    oisst_parts = sorted(OISST_V9_DIR.glob("oisst_v21_*.parquet"))
    if oisst_parts:
        oisst = pd.concat([pd.read_parquet(p) for p in oisst_parts], ignore_index=True).drop_duplicates(
            ["storm_id", "observation_time"]
        )
        ncep_ext = ncep_ext.merge(
            oisst[["storm_id", "observation_time", "oisst_sst_c", "oisst_anom_c", "oisst_env_mean_c", "oisst_grad_c_100km"]],
            on=["storm_id", "observation_time"],
            how="outer",
        )
    else:
        for col in ("oisst_sst_c", "oisst_anom_c", "oisst_env_mean_c", "oisst_grad_c_100km"):
            ncep_ext[col] = np.nan

    return ncep_ext


def build_v9_dataset(save: bool = True) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    t0 = time.perf_counter()
    tracks_path = V9_TRACKS_PARQUET if V9_TRACKS_PARQUET.exists() else CLEAN_TRACKS_6H
    work = pd.read_parquet(tracks_path)
    work["dt"] = pd.to_datetime(work["observation_time"], utc=True)
    work = work.sort_values(["storm_id", "dt"]).reset_index(drop=True)

    work["storm_start_year"] = work.groupby("storm_id")["season_year"].transform("min")
    work["split"] = np.where(
        work["storm_start_year"] <= TRAIN_MAX_YEAR,
        "train",
        np.where(work["storm_start_year"] <= VAL_MAX_YEAR, "val", "test"),
    )
    # Deterministic nested storm-grouped CV fold (0..4) across development storms (<= 2018)
    unique_dev_storms = np.sort(work.loc[work["storm_start_year"] <= VAL_MAX_YEAR, "storm_id"].unique())
    fold_map = {sid: int(i % 5) for i, sid in enumerate(unique_dev_storms)}
    work["dev_cv_fold"] = work["storm_id"].map(fold_map).fillna(-1).astype(int)

    env_ext = _load_extended_env()
    work = work.merge(env_ext, on=["storm_id", "observation_time"], how="left")

    # Join isolated ERA5 surface research sample (NEVER added to V9_OPERATIONAL_FEATURES)
    if ERA5_V9_PARQUET.exists():
        era = pd.read_parquet(ERA5_V9_PARQUET).drop_duplicates(["storm_id", "observation_time"])
        work = work.merge(
            era[["storm_id", "observation_time", *V9_RESEARCH_ONLY_COLS]],
            on=["storm_id", "observation_time"],
            how="left",
        )
    else:
        for col in V9_RESEARCH_ONLY_COLS:
            work[col] = np.nan

    env_all_base = list(ENV_FIELD_NAMES)
    for ev in env_all_base + [
        "u200_ms", "v200_ms", "z200_m", "omega500_pas", "rh700_pct",
        "deep_shear_200_850_kts", "deep_steering_3lvl_u_ms", "deep_steering_3lvl_v_ms",
        "oisst_sst_c", "oisst_anom_c", "oisst_env_mean_c", "oisst_grad_c_100km",
    ]:
        if ev not in work.columns:
            work[ev] = np.nan
        work[ev] = pd.to_numeric(work[ev], errors="coerce").astype(np.float32)

    # Kinematics within each storm (6-hourly transitions)
    same_prev = work["storm_id"] == work["storm_id"].shift(1)
    p_lat = work["latitude"].shift(1).to_numpy(dtype=np.float64)
    p_lon = work["longitude"].shift(1).to_numpy(dtype=np.float64)
    c_lat = work["latitude"].to_numpy(dtype=np.float64)
    c_lon = work["longitude"].to_numpy(dtype=np.float64)
    dh = ((work["dt"] - work["dt"].shift(1)).dt.total_seconds() / 3600.0).to_numpy(dtype=np.float64)
    dh = np.where(same_prev.to_numpy() & (dh > 0.1), dh, 6.0)
    dist = np.where(same_prev.to_numpy(), _haversine_vec(p_lat, p_lon, c_lat, c_lon), 0.0)
    az = np.where(same_prev.to_numpy() & (dist > 1e-3), _forward_azimuth_vec(p_lat, p_lon, c_lat, c_lon), 0.0)
    az_rad = np.radians(az)

    work["kin_speed_kmh"] = np.where(same_prev.to_numpy(), dist / dh, 0.0).astype(np.float32)
    work["kin_sin"] = np.where(same_prev.to_numpy(), np.sin(az_rad), 0.0).astype(np.float32)
    work["kin_cos"] = np.where(same_prev.to_numpy(), np.cos(az_rad), 1.0).astype(np.float32)
    work["kin_dh"] = dh.astype(np.float32)
    work["kin_dlat"] = np.where(same_prev.to_numpy(), c_lat - p_lat, 0.0).astype(np.float32)
    work["kin_dlon"] = np.where(same_prev.to_numpy(), _unwrap_lon_diff(p_lon, c_lon), 0.0).astype(np.float32)
    work["kin_az_deg"] = np.where(same_prev.to_numpy(), az, 0.0).astype(np.float32)
    work["kin_dist_km"] = dist.astype(np.float32)

    valid_seq = work["storm_id"] == work["storm_id"].shift(4)
    for k in range(4):
        step_dh = (work["dt"].shift(k) - work["dt"].shift(k + 1)).dt.total_seconds() / 3600.0
        valid_seq &= np.isclose(step_dh.fillna(-1.0), 6.0, atol=0.5)

    feat: Dict[str, np.ndarray] = {}
    shifts = [4, 3, 2, 1, 0]
    w1_s = pd.to_numeric(work["wind_1min_kmh"], errors="coerce").where(lambda s: s > 0.0, np.nan)

    for sh, tag in zip(shifts, STEP_TAGS):
        w_kts = pd.to_numeric(work["wind_kts"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        w_kmh = pd.to_numeric(work["wind_kmh"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        w_kts = np.where(w_kts > 0.0, w_kts, np.nan).astype(np.float32)
        w_kmh = np.where(w_kmh > 0.0, w_kmh, np.nan).astype(np.float32)
        w_1min = w1_s.shift(sh).to_numpy(dtype=np.float32)
        p_hpa = pd.to_numeric(work["pressure_hpa"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        p_hpa = np.where((p_hpa >= 800.0) & (p_hpa <= 1060.0), p_hpa, np.nan).astype(np.float32)

        feat[f"{tag}_latitude"] = work["latitude"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_longitude"] = work["longitude"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_wind_kts"] = w_kts
        feat[f"{tag}_wind_kmh"] = w_kmh
        feat[f"{tag}_wind_missing"] = np.where(np.isnan(w_kts), 1.0, 0.0).astype(np.float32)
        feat[f"{tag}_pressure_hpa"] = p_hpa
        feat[f"{tag}_pressure_missing"] = np.where(np.isnan(p_hpa), 1.0, 0.0).astype(np.float32)
        feat[f"{tag}_translation_speed_kmh"] = work["kin_speed_kmh"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_movement_direction_sin"] = work["kin_sin"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_movement_direction_cos"] = work["kin_cos"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_delta_hours"] = work["kin_dh"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_latitude_change"] = work["kin_dlat"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_longitude_change"] = work["kin_dlon"].shift(sh).to_numpy(dtype=np.float32)
        feat[f"{tag}_wind_1min_kmh"] = w_1min

        for ev in ENV_FIELD_NAMES:
            arr = work[ev].shift(sh).to_numpy(dtype=np.float32)
            feat[f"{tag}_{ev}"] = arr
            feat[f"{tag}_{ev}_missing"] = np.where(np.isnan(arr), 1.0, 0.0).astype(np.float32)

    lat_s = work["latitude"].shift(4).to_numpy(dtype=np.float64)
    lon_s = work["longitude"].shift(4).to_numpy(dtype=np.float64)
    feat["net_lat_change_24h"] = (c_lat - lat_s).astype(np.float32)
    feat["net_lon_change_24h"] = _unwrap_lon_diff(lon_s, c_lon).astype(np.float32)
    w_s, w_0 = feat["t-24h_wind_kts"], feat["t0h_wind_kts"]
    feat["wind_trend_kts_24h"] = np.where(~np.isnan(w_s) & ~np.isnan(w_0), w_0 - w_s, np.nan).astype(np.float32)

    has_6 = (work["storm_id"] == work["storm_id"].shift(5)).to_numpy()
    sp0 = work["kin_speed_kmh"].to_numpy(dtype=np.float32)
    sp1 = work["kin_speed_kmh"].shift(1).to_numpy(dtype=np.float32)
    sp2 = work["kin_speed_kmh"].shift(2).to_numpy(dtype=np.float32)
    sp3 = work["kin_speed_kmh"].shift(3).to_numpy(dtype=np.float32)
    sp4 = work["kin_speed_kmh"].shift(4).to_numpy(dtype=np.float32)
    feat["mean_speed_kmh_24h"] = np.where(has_6, (sp4 + sp3 + sp2 + sp1 + sp0) / 5.0, (sp3 + sp2 + sp1 + sp0) / 4.0).astype(np.float32)

    env_pres = [np.any([~np.isnan(feat[f"{tag}_{ev}"]) for ev in ENV_FIELD_NAMES], axis=0) for tag in STEP_TAGS]
    feat["has_environmental_t0"] = env_pres[4].astype(np.float32)
    feat["has_environmental_all_steps"] = (env_pres[0] & env_pres[1] & env_pres[2] & env_pres[3] & env_pres[4]).astype(np.float32)

    w1_0, w1_6, w1_12, w1_24 = feat["t0h_wind_1min_kmh"], feat["t-6h_wind_1min_kmh"], feat["t-12h_wind_1min_kmh"], feat["t-24h_wind_1min_kmh"]
    feat["wind_1min_trend_24h"] = np.where(~np.isnan(w1_0) & ~np.isnan(w1_24), w1_0 - w1_24, np.nan).astype(np.float32)
    feat["wind_1min_trend_6h"] = np.where(~np.isnan(w1_0) & ~np.isnan(w1_6), w1_0 - w1_6, np.nan).astype(np.float32)
    feat["wind_1min_accel_6h"] = np.where(~np.isnan(w1_0) & ~np.isnan(w1_6) & ~np.isnan(w1_12), (w1_0 - w1_6) - (w1_6 - w1_12), np.nan).astype(np.float32)
    feat["speed_accel_6h_kmh"] = (sp0 - sp1).astype(np.float32)
    feat["speed_accel_12h_kmh"] = (sp0 - sp2).astype(np.float32)

    az0 = work["kin_az_deg"].to_numpy(dtype=np.float64)
    az1 = work["kin_az_deg"].shift(1).to_numpy(dtype=np.float64)
    az2 = work["kin_az_deg"].shift(2).to_numpy(dtype=np.float64)
    feat["heading_turn_deg_6h"] = (((az1 - az0 + 180.0) % 360.0) - 180.0).astype(np.float32)
    feat["heading_turn_deg_12h"] = (((az2 - az0 + 180.0) % 360.0) - 180.0).astype(np.float32)

    net_24_km = _haversine_vec(lat_s, lon_s, c_lat, c_lon)
    path_24_km = (
        work["kin_dist_km"].to_numpy(dtype=np.float64)
        + work["kin_dist_km"].shift(1).fillna(0).to_numpy(dtype=np.float64)
        + work["kin_dist_km"].shift(2).fillna(0).to_numpy(dtype=np.float64)
        + work["kin_dist_km"].shift(3).fillna(0).to_numpy(dtype=np.float64)
    )
    feat["net_displacement_km_24h"] = net_24_km.astype(np.float32)
    feat["straightness_ratio_24h"] = np.where(path_24_km > 1.0, np.clip(net_24_km / path_24_km, 0.0, 1.0), 1.0).astype(np.float32)

    doy = work["dt"].dt.dayofyear.to_numpy(dtype=np.float64)
    feat["t0h_abs_latitude"] = np.abs(c_lat).astype(np.float32)
    feat["t0h_sin_doy"] = np.sin(2.0 * np.pi * doy / 365.25).astype(np.float32)
    feat["t0h_cos_doy"] = np.cos(2.0 * np.pi * doy / 365.25).astype(np.float32)

    u850_0, v850_0 = feat["t0h_u850_ms"], feat["t0h_v850_ms"]
    u500_0, v500_0 = feat["t0h_u500_ms"], feat["t0h_v500_ms"]
    steer_ok = (~np.isnan(u850_0)) & (~np.isnan(v850_0)) & (~np.isnan(u500_0)) & (~np.isnan(v500_0))
    st_u = np.where(steer_ok, 0.6 * u500_0 + 0.4 * u850_0, np.nan).astype(np.float32)
    st_v = np.where(steer_ok, 0.6 * v500_0 + 0.4 * v850_0, np.nan).astype(np.float32)
    feat["t0h_deep_steering_u_ms"] = st_u
    feat["t0h_deep_steering_v_ms"] = st_v
    feat["t0h_steering_speed_ms"] = np.where(steer_ok, np.hypot(st_u, st_v), np.nan).astype(np.float32)
    feat["t0h_height_gradient_500_850_m"] = (feat["t0h_z500_m"] - feat["t0h_z850_m"]).astype(np.float32)

    mslp0 = feat["t0h_environmental_mslp_hpa"]
    p0, p6, p24 = feat["t0h_pressure_hpa"], feat["t-6h_pressure_hpa"], feat["t-24h_pressure_hpa"]
    feat["t0h_pressure_deficit_hpa"] = np.where(~np.isnan(mslp0) & ~np.isnan(p0), mslp0 - p0, np.nan).astype(np.float32)
    feat["t0h_pressure_tendency_6h_hpa"] = np.where(~np.isnan(p0) & ~np.isnan(p6), p0 - p6, np.nan).astype(np.float32)
    feat["t0h_pressure_tendency_24h_hpa"] = np.where(~np.isnan(p0) & ~np.isnan(p24), p0 - p24, np.nan).astype(np.float32)

    sst0 = feat["t0h_sst_c"]
    feat["t0h_mpi_sst_excess_c"] = np.where(~np.isnan(sst0), sst0 - 26.5, np.nan).astype(np.float32)
    sh0, sh12 = feat["t0h_vertical_wind_shear_kts"], feat["t-12h_vertical_wind_shear_kts"]
    feat["t0h_shear_trend_12h_kts"] = np.where(~np.isnan(sh0) & ~np.isnan(sh12), sh0 - sh12, np.nan).astype(np.float32)
    rh0, rh12 = feat["t0h_rh850_pct"], feat["t-12h_rh850_pct"]
    feat["t0h_rh850_trend_12h_pct"] = np.where(~np.isnan(rh0) & ~np.isnan(rh12), rh0 - rh12, np.nan).astype(np.float32)

    basin_upper = work["basin"].fillna("").astype(str).str.upper()
    for b_col, b_name in BASIN_CANONICAL_TAGS:
        feat[b_col] = basin_upper.str.contains(b_name, regex=False).to_numpy(dtype=np.float32)

    # ── Phase 10.13 v9.0.0 Expanded Physical, Upper-Air & OISST Features ──
    u200 = work["u200_ms"].to_numpy(dtype=np.float32)
    v200 = work["v200_ms"].to_numpy(dtype=np.float32)
    z200 = work["z200_m"].to_numpy(dtype=np.float32)
    om500 = work["omega500_pas"].to_numpy(dtype=np.float32)
    rh700 = work["rh700_pct"].to_numpy(dtype=np.float32)
    d_sh = work["deep_shear_200_850_kts"].to_numpy(dtype=np.float32)
    st3_u = work["deep_steering_3lvl_u_ms"].to_numpy(dtype=np.float32)
    st3_v = work["deep_steering_3lvl_v_ms"].to_numpy(dtype=np.float32)

    feat["t0h_u200_ms"] = u200
    feat["t0h_v200_ms"] = v200
    feat["t0h_z200_m"] = z200
    feat["t0h_omega500_pas"] = om500
    feat["t0h_rh700_pct"] = rh700
    feat["t0h_upper_env_missing"] = np.where(np.isnan(u200) & np.isnan(om500), 1.0, 0.0).astype(np.float32)
    feat["t0h_deep_shear_200_850_kts"] = d_sh
    feat["t0h_deep_steering_3lvl_u_ms"] = st3_u
    feat["t0h_deep_steering_3lvl_v_ms"] = st3_v
    feat["t0h_deep_steering_speed_ms"] = np.hypot(st3_u, st3_v).astype(np.float32)
    d_sh_prev = work["deep_shear_200_850_kts"].shift(1).to_numpy(dtype=np.float32)
    feat["t0h_shear_200_850_trend_6h_kts"] = np.where(~np.isnan(d_sh) & ~np.isnan(d_sh_prev), d_sh - d_sh_prev, np.nan).astype(np.float32)
    vort0 = feat["t0h_vorticity850_s1"] * 1e5 * np.where(c_lat >= 0, 1.0, -1.0)
    vort6 = feat["t-6h_vorticity850_s1"] * 1e5 * np.where(c_lat >= 0, 1.0, -1.0)
    feat["t0h_vorticity_trend_6h_1e5"] = np.where(~np.isnan(vort0) & ~np.isnan(vort6), vort0 - vort6, np.nan).astype(np.float32)

    tr_spd_ms = np.nan_to_num(feat["t0h_translation_speed_kmh"], nan=0.0) / 3.6
    tr_u = tr_spd_ms * np.nan_to_num(feat["t0h_movement_direction_sin"], nan=0.0)
    tr_v = tr_spd_ms * np.nan_to_num(feat["t0h_movement_direction_cos"], nan=0.0)
    use_u = np.where(~np.isnan(st3_u), st3_u, st_u)
    use_v = np.where(~np.isnan(st3_v), st3_v, st_v)
    feat["t0h_steer_motion_du_ms"] = (use_u - tr_u).astype(np.float32)
    feat["t0h_steer_motion_dv_ms"] = (use_v - tr_v).astype(np.float32)
    feat["t0h_steer_cross_motion"] = ((use_u * tr_v) - (use_v * tr_u)).astype(np.float32)
    feat["t0h_steer_dot_motion"] = ((use_u * tr_u) + (use_v * tr_v)).astype(np.float32)

    omega_rot = 7.2921e-5
    r_earth = 6_371_000.0
    coriolis_beta = 2.0 * omega_rot * np.cos(np.deg2rad(np.clip(c_lat, -65.0, 65.0))) / r_earth
    feat["t0h_coriolis_beta_1e11"] = (coriolis_beta * 1e11).astype(np.float32)
    feat["t0h_beta_steering_coupling"] = (np.sign(c_lat) * coriolis_beta * 1e11 * np.hypot(use_u, use_v)).astype(np.float32)
    feat["t0h_baroclinic_lat_v500"] = (np.abs(c_lat) * np.sign(c_lat) * feat["t0h_v500_ms"]).astype(np.float32)
    feat["t0h_thickness_anomaly_m"] = (feat["t0h_height_gradient_500_850_m"] - 4360.0).astype(np.float32)
    feat["t0h_hemi_cos_doy"] = (np.sign(c_lat) * feat["t0h_cos_doy"]).astype(np.float32)
    feat["t0h_hemi_sin_doy"] = (np.sign(c_lat) * feat["t0h_sin_doy"]).astype(np.float32)

    oisst_sst = work["oisst_sst_c"].to_numpy(dtype=np.float32)
    oisst_anom = work["oisst_anom_c"].to_numpy(dtype=np.float32)
    oisst_env = work["oisst_env_mean_c"].to_numpy(dtype=np.float32)
    oisst_grad = work["oisst_grad_c_100km"].to_numpy(dtype=np.float32)
    best_sst = np.where(~np.isnan(oisst_sst), oisst_sst, sst0).astype(np.float32)

    feat["t0h_oisst_sst_c"] = oisst_sst
    feat["t0h_oisst_anom_c"] = oisst_anom
    feat["t0h_oisst_env_mean_c"] = oisst_env
    feat["t0h_oisst_grad_c_100km"] = oisst_grad
    feat["t0h_oisst_missing"] = np.where(np.isnan(oisst_sst), 1.0, 0.0).astype(np.float32)
    feat["t0h_best_sst_c"] = best_sst
    mpi_cap = np.where(~np.isnan(best_sst), 40.0 + 36.0 * np.maximum(0.0, best_sst - 24.5), np.nan)
    feat["t0h_mpi_headroom_kmh"] = np.where(~np.isnan(mpi_cap), mpi_cap - np.nan_to_num(w1_0, nan=65.0), np.nan).astype(np.float32)
    eff_shear = np.where(~np.isnan(d_sh), d_sh, sh0)
    feat["t0h_sst_shear_index"] = np.where(
        ~np.isnan(best_sst) & ~np.isnan(eff_shear),
        np.maximum(0.0, best_sst - 25.0) / (1.0 + eff_shear / 18.0),
        np.nan,
    ).astype(np.float32)
    feat["t0h_moisture_shear_ratio"] = np.where(
        ~np.isnan(rh0) & ~np.isnan(eff_shear),
        np.clip(rh0, 10.0, 100.0) / np.maximum(4.0, eff_shear),
        np.nan,
    ).astype(np.float32)

    out = pd.DataFrame({col: feat[col] for col in V9_OPERATIONAL_FEATURES})
    out["storm_id"] = work["storm_id"]
    out["season_year"] = work["season_year"]
    out["storm_start_year"] = work["storm_start_year"]
    out["basin"] = work["basin"]
    out["split"] = work["split"]
    out["dev_cv_fold"] = work["dev_cv_fold"]
    out["forecast_origin_time"] = work["observation_time"]
    out["track_type_provenance"] = work.get("track_type_provenance", pd.Series("main", index=work.index))
    out["is_provisional_track"] = work.get("is_provisional_track", pd.Series(False, index=work.index))
    out["is_spur_track"] = work.get("is_spur_track", pd.Series(False, index=work.index))
    out["t0_wind_1min_kmh"] = w1_0
    out["t0_pressure_hpa"] = p0
    out["has_ncep_env_t0"] = (~np.isnan(feat["t0h_u850_ms"])).astype(bool)
    out["has_upper_ncep_t0"] = (~np.isnan(feat["t0h_u200_ms"])).astype(bool)
    out["has_oisst_t0"] = (~np.isnan(feat["t0h_oisst_sst_c"])).astype(bool)
    out["has_ersst_t0"] = (~np.isnan(feat["t0h_sst_c"])).astype(bool)
    for col in V9_RESEARCH_ONLY_COLS:
        out[col] = work[col].astype(np.float32)

    # Targets strictly > t0 (lead = horizon_hours // 6 steps forward inside the SAME storm)
    for h_lbl, h_hrs in HORIZON_HOURS.items():
        steps = h_hrs // 6
        same_fut = (work["storm_id"] == work["storm_id"].shift(-steps)).to_numpy()
        fut_dt_h = ((work["dt"].shift(-steps) - work["dt"]).dt.total_seconds() / 3600.0).to_numpy()
        t_lat = work["latitude"].shift(-steps).to_numpy(dtype=np.float64)
        t_lon = work["longitude"].shift(-steps).to_numpy(dtype=np.float64)
        valid_pos = same_fut & np.isclose(fut_dt_h, float(h_hrs), atol=0.5) & ~np.isnan(t_lat) & ~np.isnan(t_lon)

        out[f"target_{h_lbl}_valid"] = valid_pos
        out[f"target_{h_lbl}_lat"] = np.where(valid_pos, t_lat, np.nan).astype(np.float32)
        out[f"target_{h_lbl}_lon"] = np.where(valid_pos, t_lon, np.nan).astype(np.float32)
        out[f"target_{h_lbl}_dlat"] = np.where(valid_pos, t_lat - c_lat, np.nan).astype(np.float32)
        out[f"target_{h_lbl}_dlon"] = np.where(valid_pos, _unwrap_lon_diff(c_lon, t_lon), np.nan).astype(np.float32)

        t_w = w1_s.shift(-steps).to_numpy(dtype=np.float64)
        valid_w = valid_pos & ~np.isnan(t_w) & (t_w > 0.0) & ~np.isnan(w1_0)
        out[f"target_{h_lbl}_wind_valid"] = valid_w
        out[f"target_{h_lbl}_wind_1min_kmh"] = np.where(valid_w, t_w, np.nan).astype(np.float32)
        out[f"target_{h_lbl}_delta_wind_1min"] = np.where(valid_w, t_w - w1_0, np.nan).astype(np.float32)

        t_p = pd.to_numeric(work["pressure_hpa"], errors="coerce").shift(-steps).to_numpy(dtype=np.float64)
        t_p = np.where((t_p >= 800.0) & (t_p <= 1060.0), t_p, np.nan)
        valid_p = valid_pos & ~np.isnan(t_p)
        out[f"target_{h_lbl}_pressure_valid"] = valid_p
        out[f"target_{h_lbl}_pressure_hpa"] = np.where(valid_p, t_p, np.nan).astype(np.float32)

    out = out[valid_seq.to_numpy()].reset_index(drop=True)

    stats = {
        "schema_version": "9.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.perf_counter() - t0, 2),
        "operational_feature_count": len(V9_OPERATIONAL_FEATURES),
        "research_only_columns": V9_RESEARCH_ONLY_COLS,
        "total_sequences": int(len(out)),
        "unique_storms": int(out["storm_id"].nunique()),
        "splits": out.groupby("split").agg(rows=("storm_id", "size"), storms=("storm_id", "nunique")).to_dict("index"),
        "coverage_rates": {
            "has_ncep_env_t0": round(float(out["has_ncep_env_t0"].mean()), 4),
            "has_upper_ncep_t0": round(float(out["has_upper_ncep_t0"].mean()), 4),
            "has_oisst_t0": round(float(out["has_oisst_t0"].mean()), 4),
            "has_ersst_t0": round(float(out["has_ersst_t0"].mean()), 4),
        },
    }

    if save:
        V9_FEATURES_PARQUET.parent.mkdir(parents=True, exist_ok=True)
        out.to_parquet(V9_FEATURES_PARQUET, index=False)
        V9_SCHEMA_JSON.parent.mkdir(parents=True, exist_ok=True)
        V9_STATS_JSON.parent.mkdir(parents=True, exist_ok=True)

        schema_doc = {
            "schema_version": "9.0.0",
            "dataset_parquet": str(V9_FEATURES_PARQUET),
            "dataset_sha256": _sha256_file(V9_FEATURES_PARQUET),
            "feature_count": len(V9_OPERATIONAL_FEATURES),
            "base_phase8_features": len(CANDIDATE_FEATURE_NAMES),
            "v9_extra_operational_features": len(V9_UPPER_AND_PHYS_EXTRA_FEATURES),
            "research_only_columns": V9_RESEARCH_ONLY_COLS,
            "feature_order": V9_OPERATIONAL_FEATURES,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        V9_SCHEMA_JSON.write_text(json.dumps(schema_doc, indent=2), encoding="utf-8")
        V9_STATS_JSON.write_text(json.dumps(stats, indent=2), encoding="utf-8")

    logger.info("Built v9.0.0 dataset: %d sequences, %d storms, env=%.1f%%, upper=%.1f%%, oisst=%.1f%%",
                len(out), out["storm_id"].nunique(),
                stats["coverage_rates"]["has_ncep_env_t0"] * 100,
                stats["coverage_rates"]["has_upper_ncep_t0"] * 100,
                stats["coverage_rates"]["has_oisst_t0"] * 100)
    return out, stats


if __name__ == "__main__":
    _, st = build_v9_dataset(save=True)
    print(json.dumps(st, indent=2))
