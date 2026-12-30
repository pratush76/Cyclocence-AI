"""
GSD Phase 8.3 & 8.4 — Vectorized Candidate Track & Intensity Dataset Builder.

Combines:
- backend/data/clean/global_cyclone_tracks/global_tracks_6h.parquet
- backend/data/processed/ml/phase8_env_observations.parquet (NOAA PSL NCEP R1 + ERSST v5)

Produces:
- backend/data/processed/ml/phase8_candidate_features.parquet
- backend/ml_models/candidates/phase8/metadata/candidate_feature_schema_v1.json

Strictly preserves missing values as IEEE NaN (never fabricates zero wind, pressure, or environmental fields),
maintains exact feature parity with Phase8CandidateAdapter, and enforces storm-wise chronological splits:
  train <= 2012 | val 2013..2018 | test >= 2019 (zero storm overlap).
"""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase7_pipeline import _forward_azimuth_vec, _haversine_vec, _unwrap_lon_diff
from app.ml.dataset import HORIZON_HOURS, STEP_TAGS
from app.ml.live_feature_adapter import ENV_FIELD_NAMES
from app.ml.phase8_features import (
    BASIN_CANONICAL_TAGS,
    CANDIDATE_FEATURE_NAMES,
    candidate_schema_dict,
    signed_angle_diff_deg,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase8_dataset")

TRACKS_6H_PARQUET = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks" / "global_tracks_6h.parquet"
ENV_OBS_PARQUET = BACKEND_DIR / "data" / "processed" / "ml" / "phase8_env_observations.parquet"
P8_FEATURES_PARQUET = BACKEND_DIR / "data" / "processed" / "ml" / "phase8_candidate_features.parquet"
P8_CAND_META_DIR = BACKEND_DIR / "ml_models" / "candidates" / "phase8" / "metadata"
P8_SCHEMA_JSON = P8_CAND_META_DIR / "candidate_feature_schema_v1.json"
P8_DATASET_STATS_JSON = BACKEND_DIR / "data" / "reports" / "phase8" / "phase8_dataset_stats.json"

TRAIN_MAX_YEAR = 2012
VAL_MAX_YEAR = 2018


def build_phase8_candidate_dataset(
    df_6h: pd.DataFrame | None = None,
    env_df: pd.DataFrame | None = None,
    save: bool = True,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    t0_clock = time.time()
    if df_6h is None:
        df_6h = pd.read_parquet(TRACKS_6H_PARQUET)
    if env_df is None and ENV_OBS_PARQUET.exists():
        env_df = pd.read_parquet(ENV_OBS_PARQUET)
    elif env_df is None:
        env_df = pd.DataFrame(columns=["storm_id", "observation_time"])

    work = df_6h.copy()
    work["dt"] = pd.to_datetime(work["observation_time"], utc=True)
    work = work.sort_values(["storm_id", "dt"]).reset_index(drop=True)

    # Storm-wise chronological split strictly by storm_start_year
    storm_start = work.groupby("storm_id")["season_year"].transform("min")
    work["storm_start_year"] = storm_start
    work["split"] = np.where(
        work["storm_start_year"] <= TRAIN_MAX_YEAR,
        "train",
        np.where(work["storm_start_year"] <= VAL_MAX_YEAR, "val", "test"),
    )

    # Merge genuine environmental predictors left-preserving NaN where absent
    env_keep = ["storm_id", "observation_time"] + [
        c for c in (
            "environmental_mslp_hpa", "surface_pressure_hpa",
            "u850_ms", "v850_ms", "u500_ms", "v500_ms",
            "t850_c", "rh850_pct", "z850_m", "z500_m",
            "vorticity850_s1", "vertical_wind_shear_kts",
            "precipitation_mm", "sst_c",
        )
        if c in env_df.columns
    ]
    work = work.merge(env_df[env_keep].drop_duplicates(["storm_id", "observation_time"]), on=["storm_id", "observation_time"], how="left")
    for ev in ENV_FIELD_NAMES:
        if ev not in work.columns:
            work[ev] = np.nan
        work[ev] = pd.to_numeric(work[ev], errors="coerce").astype(np.float32)

    # Stepwise kinematics matching LiveFeatureAdapter & Phase8CandidateAdapter 1:1
    prev_same = work["storm_id"] == work["storm_id"].shift(1)
    p_lat = work["latitude"].shift(1).where(prev_same, work["latitude"]).to_numpy(dtype=np.float64)
    p_lon = work["longitude"].shift(1).where(prev_same, work["longitude"]).to_numpy(dtype=np.float64)
    c_lat = work["latitude"].to_numpy(dtype=np.float64)
    c_lon = work["longitude"].to_numpy(dtype=np.float64)
    dh = ((work["dt"] - work["dt"].shift(1)).dt.total_seconds() / 3600.0).where(prev_same, 6.0).fillna(6.0).to_numpy(dtype=np.float64)
    dh = np.where(dh <= 0.0, 6.0, dh)

    dist = _haversine_vec(p_lat, p_lon, c_lat, c_lon)
    dist = np.where(prev_same.to_numpy(), dist, 0.0)
    speed = np.where(prev_same.to_numpy(), dist / dh, 0.0)
    az = _forward_azimuth_vec(p_lat, p_lon, c_lat, c_lon)
    az_rad = np.radians(az)
    dlat = np.where(prev_same.to_numpy(), c_lat - p_lat, 0.0)
    dlon = np.where(prev_same.to_numpy(), _unwrap_lon_diff(p_lon, c_lon), 0.0)

    work["kin_speed_kmh"] = speed.astype(np.float32)
    work["kin_sin"] = np.where(prev_same.to_numpy(), np.sin(az_rad), 0.0).astype(np.float32)
    work["kin_cos"] = np.where(prev_same.to_numpy(), np.cos(az_rad), 1.0).astype(np.float32)
    work["kin_dh"] = dh.astype(np.float32)
    work["kin_dlat"] = dlat.astype(np.float32)
    work["kin_dlon"] = dlon.astype(np.float32)
    work["kin_az_deg"] = np.where(prev_same.to_numpy(), az, 0.0).astype(np.float32)
    work["kin_dist_km"] = dist.astype(np.float32)

    # Require 5 consecutive 6-hourly observations (t-24h -> t0h) within the same storm
    valid_seq_mask = work["storm_id"] == work["storm_id"].shift(4)
    for k in range(4):
        step_dh = ((work["dt"].shift(k) - work["dt"].shift(k + 1)).dt.total_seconds() / 3600.0)
        valid_seq_mask &= np.isclose(step_dh.fillna(-1.0), 6.0, atol=0.5)

    feat_cols: Dict[str, np.ndarray] = {}
    shifts = [4, 3, 2, 1, 0]
    w1_series = pd.to_numeric(work["wind_1min_kmh"], errors="coerce")
    w1_series = w1_series.where(w1_series > 0.0, np.nan)

    for sh, tag in zip(shifts, STEP_TAGS):
        w_kts = pd.to_numeric(work["wind_kts"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        w_kmh = pd.to_numeric(work["wind_kmh"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        w_kts = np.where(w_kts > 0.0, w_kts, np.nan).astype(np.float32)
        w_kmh = np.where(w_kmh > 0.0, w_kmh, np.nan).astype(np.float32)
        w_1min = w1_series.shift(sh).to_numpy(dtype=np.float32)
        p_hpa = pd.to_numeric(work["pressure_hpa"], errors="coerce").shift(sh).to_numpy(dtype=np.float32)
        p_hpa = np.where((p_hpa >= 800.0) & (p_hpa <= 1060.0), p_hpa, np.nan).astype(np.float32)

        w_miss = np.where(np.isnan(w_kts) | (w_kts <= 0), 1.0, 0.0).astype(np.float32)
        p_miss = np.where(np.isnan(p_hpa) | (p_hpa <= 0), 1.0, 0.0).astype(np.float32)

        feat_cols[f"{tag}_latitude"] = work["latitude"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_longitude"] = work["longitude"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_wind_kts"] = w_kts
        feat_cols[f"{tag}_wind_kmh"] = w_kmh
        feat_cols[f"{tag}_wind_missing"] = w_miss
        feat_cols[f"{tag}_pressure_hpa"] = p_hpa
        feat_cols[f"{tag}_pressure_missing"] = p_miss
        feat_cols[f"{tag}_translation_speed_kmh"] = work["kin_speed_kmh"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_movement_direction_sin"] = work["kin_sin"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_movement_direction_cos"] = work["kin_cos"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_delta_hours"] = work["kin_dh"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_latitude_change"] = work["kin_dlat"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_longitude_change"] = work["kin_dlon"].shift(sh).to_numpy(dtype=np.float32)
        feat_cols[f"{tag}_wind_1min_kmh"] = w_1min

        for ev in ENV_FIELD_NAMES:
            ev_arr = work[ev].shift(sh).to_numpy(dtype=np.float32)
            ev_miss = np.where(np.isnan(ev_arr), 1.0, 0.0).astype(np.float32)
            feat_cols[f"{tag}_{ev}"] = ev_arr
            feat_cols[f"{tag}_{ev}_missing"] = ev_miss

    # Base summary features
    lat_start = work["latitude"].shift(4).to_numpy(dtype=np.float64)
    lon_start = work["longitude"].shift(4).to_numpy(dtype=np.float64)
    w_start = feat_cols["t-24h_wind_kts"]
    w_t0 = feat_cols["t0h_wind_kts"]

    feat_cols["net_lat_change_24h"] = (c_lat - lat_start).astype(np.float32)
    feat_cols["net_lon_change_24h"] = _unwrap_lon_diff(lon_start, c_lon).astype(np.float32)
    feat_cols["wind_trend_kts_24h"] = np.where(~np.isnan(w_start) & ~np.isnan(w_t0), w_t0 - w_start, np.nan).astype(np.float32)

    # First-step anchor speed availability mirrors LiveFeatureAdapter cleanly
    has_6th = (work["storm_id"] == work["storm_id"].shift(5)).to_numpy()
    sp_4 = work["kin_speed_kmh"].shift(4).to_numpy(dtype=np.float32)
    sp_3 = work["kin_speed_kmh"].shift(3).to_numpy(dtype=np.float32)
    sp_2 = work["kin_speed_kmh"].shift(2).to_numpy(dtype=np.float32)
    sp_1 = work["kin_speed_kmh"].shift(1).to_numpy(dtype=np.float32)
    sp_0 = work["kin_speed_kmh"].to_numpy(dtype=np.float32)
    mean_sp_with_6 = (sp_4 + sp_3 + sp_2 + sp_1 + sp_0) / 5.0
    mean_sp_no_6 = (sp_3 + sp_2 + sp_1 + sp_0) / 4.0
    feat_cols["mean_speed_kmh_24h"] = np.where(has_6th, mean_sp_with_6, mean_sp_no_6).astype(np.float32)

    # Check environmental step presence (same logic as LiveFeatureAdapter)
    env_present_by_step = []
    for tag in STEP_TAGS:
        present = np.zeros(len(work), dtype=bool)
        for ev in ENV_FIELD_NAMES:
            present |= ~np.isnan(feat_cols[f"{tag}_{ev}"])
        env_present_by_step.append(present)
    feat_cols["has_environmental_t0"] = env_present_by_step[4].astype(np.float32)
    all_env_present = env_present_by_step[0] & env_present_by_step[1] & env_present_by_step[2] & env_present_by_step[3] & env_present_by_step[4]
    feat_cols["has_environmental_all_steps"] = all_env_present.astype(np.float32)

    # Phase 8 candidate extra features
    w1_0 = feat_cols["t0h_wind_1min_kmh"]
    w1_6 = feat_cols["t-6h_wind_1min_kmh"]
    w1_12 = feat_cols["t-12h_wind_1min_kmh"]
    w1_24 = feat_cols["t-24h_wind_1min_kmh"]
    feat_cols["wind_1min_trend_24h"] = np.where(~np.isnan(w1_0) & ~np.isnan(w1_24), w1_0 - w1_24, np.nan).astype(np.float32)
    feat_cols["wind_1min_trend_6h"] = np.where(~np.isnan(w1_0) & ~np.isnan(w1_6), w1_0 - w1_6, np.nan).astype(np.float32)
    feat_cols["wind_1min_accel_6h"] = np.where(
        ~np.isnan(w1_0) & ~np.isnan(w1_6) & ~np.isnan(w1_12),
        (w1_0 - w1_6) - (w1_6 - w1_12),
        np.nan,
    ).astype(np.float32)

    feat_cols["speed_accel_6h_kmh"] = (sp_0 - sp_1).astype(np.float32)
    feat_cols["speed_accel_12h_kmh"] = (sp_0 - sp_2).astype(np.float32)

    az0 = work["kin_az_deg"].to_numpy(dtype=np.float64)
    az1 = work["kin_az_deg"].shift(1).to_numpy(dtype=np.float64)
    az2 = work["kin_az_deg"].shift(2).to_numpy(dtype=np.float64)
    feat_cols["heading_turn_deg_6h"] = (((az0 - az1 + 180.0) % 360.0) - 180.0).astype(np.float32)
    feat_cols["heading_turn_deg_12h"] = (((az0 - az2 + 180.0) % 360.0) - 180.0).astype(np.float32)

    net_disp = _haversine_vec(lat_start, lon_start, c_lat, c_lon)
    path_sum = (
        work["kin_dist_km"].shift(3).to_numpy(dtype=np.float64)
        + work["kin_dist_km"].shift(2).to_numpy(dtype=np.float64)
        + work["kin_dist_km"].shift(1).to_numpy(dtype=np.float64)
        + work["kin_dist_km"].to_numpy(dtype=np.float64)
    )
    feat_cols["net_displacement_km_24h"] = net_disp.astype(np.float32)
    feat_cols["straightness_ratio_24h"] = np.where(path_sum > 0.0, np.minimum(1.0, net_disp / np.maximum(1e-3, path_sum)), 1.0).astype(np.float32)
    feat_cols["t0h_abs_latitude"] = np.abs(c_lat).astype(np.float32)

    doy = work["dt"].dt.day_of_year.to_numpy(dtype=np.float64)
    ang_doy = 2.0 * np.pi * (doy / 365.25)
    feat_cols["t0h_sin_doy"] = np.sin(ang_doy).astype(np.float32)
    feat_cols["t0h_cos_doy"] = np.cos(ang_doy).astype(np.float32)

    u850 = feat_cols["t0h_u850_ms"]
    v850 = feat_cols["t0h_v850_ms"]
    u500 = feat_cols["t0h_u500_ms"]
    v500 = feat_cols["t0h_v500_ms"]
    steer_valid = (~np.isnan(u850)) & (~np.isnan(v850)) & (~np.isnan(u500)) & (~np.isnan(v500))
    su = np.where(steer_valid, 0.6 * u500 + 0.4 * u850, np.nan)
    sv = np.where(steer_valid, 0.6 * v500 + 0.4 * v850, np.nan)
    feat_cols["t0h_deep_steering_u_ms"] = su.astype(np.float32)
    feat_cols["t0h_deep_steering_v_ms"] = sv.astype(np.float32)
    feat_cols["t0h_steering_speed_ms"] = np.where(steer_valid, np.hypot(su, sv), np.nan).astype(np.float32)

    z500 = feat_cols["t0h_z500_m"]
    z850 = feat_cols["t0h_z850_m"]
    feat_cols["t0h_height_gradient_500_850_m"] = np.where(~np.isnan(z500) & ~np.isnan(z850), z500 - z850, np.nan).astype(np.float32)

    mslp0 = feat_cols["t0h_environmental_mslp_hpa"]
    p0 = feat_cols["t0h_pressure_hpa"]
    p6 = feat_cols["t-6h_pressure_hpa"]
    p24 = feat_cols["t-24h_pressure_hpa"]
    feat_cols["t0h_pressure_deficit_hpa"] = np.where(~np.isnan(mslp0) & ~np.isnan(p0), mslp0 - p0, np.nan).astype(np.float32)
    feat_cols["t0h_pressure_tendency_6h_hpa"] = np.where(~np.isnan(p0) & ~np.isnan(p6), p0 - p6, np.nan).astype(np.float32)
    feat_cols["t0h_pressure_tendency_24h_hpa"] = np.where(~np.isnan(p0) & ~np.isnan(p24), p0 - p24, np.nan).astype(np.float32)

    sst0 = feat_cols["t0h_sst_c"]
    feat_cols["t0h_mpi_sst_excess_c"] = np.where(~np.isnan(sst0), sst0 - 26.5, np.nan).astype(np.float32)

    vws0 = feat_cols["t0h_vertical_wind_shear_kts"]
    vws12 = feat_cols["t-12h_vertical_wind_shear_kts"]
    feat_cols["t0h_shear_trend_12h_kts"] = np.where(~np.isnan(vws0) & ~np.isnan(vws12), vws0 - vws12, np.nan).astype(np.float32)

    rh0 = feat_cols["t0h_rh850_pct"]
    rh12 = feat_cols["t-12h_rh850_pct"]
    feat_cols["t0h_rh850_trend_12h_pct"] = np.where(~np.isnan(rh0) & ~np.isnan(rh12), rh0 - rh12, np.nan).astype(np.float32)

    basin_upper = work["basin"].fillna("").astype(str).str.upper()
    for bcol, btoken in BASIN_CANONICAL_TAGS:
        feat_cols[bcol] = basin_upper.str.contains(btoken, regex=False).to_numpy(dtype=np.float32)

    seq_df = pd.DataFrame({col: feat_cols[col][valid_seq_mask] for col in CANDIDATE_FEATURE_NAMES})

    # Metadata & traceability
    seq_df["storm_id"] = work.loc[valid_seq_mask, "storm_id"].values
    seq_df["season_year"] = work.loc[valid_seq_mask, "season_year"].values
    seq_df["storm_start_year"] = work.loc[valid_seq_mask, "storm_start_year"].values
    seq_df["basin"] = work.loc[valid_seq_mask, "basin"].values
    seq_df["split"] = work.loc[valid_seq_mask, "split"].values
    seq_df["forecast_origin_time"] = work.loc[valid_seq_mask, "observation_time"].values
    seq_df["wind_averaging_period"] = work.loc[valid_seq_mask, "wind_averaging_period"].values
    seq_df["wind_source_agency"] = work.loc[valid_seq_mask, "wind_source_agency"].values
    seq_df["t0_wind_1min_kmh"] = feat_cols["t0h_wind_1min_kmh"][valid_seq_mask]
    seq_df["t0_pressure_hpa"] = feat_cols["t0h_pressure_hpa"][valid_seq_mask]
    seq_df["has_ncep_env_t0"] = (~np.isnan(feat_cols["t0h_u850_ms"][valid_seq_mask])).astype(bool)
    seq_df["has_sst_t0"] = (~np.isnan(feat_cols["t0h_sst_c"][valid_seq_mask])).astype(bool)

    # Strictly post-t0 future ground-truth targets for +6h, +12h, +24h, +48h, +72h
    p_clean = pd.to_numeric(work["pressure_hpa"], errors="coerce")
    p_clean = p_clean.where((p_clean >= 800.0) & (p_clean <= 1060.0), np.nan)

    for h_name, h_hours in HORIZON_HOURS.items():
        step_ahead = h_hours // 6
        neg_sh = -step_ahead
        fut_same = work["storm_id"] == work["storm_id"].shift(neg_sh)
        fut_dh = (work["dt"].shift(neg_sh) - work["dt"]).dt.total_seconds() / 3600.0
        fut_valid = fut_same & np.isclose(fut_dh.fillna(-1.0), float(h_hours), atol=0.5)

        t_lat = work["latitude"].shift(neg_sh).to_numpy(dtype=np.float32)
        t_lon = work["longitude"].shift(neg_sh).to_numpy(dtype=np.float32)
        seq_df[f"target_{h_name}_valid"] = fut_valid[valid_seq_mask].values
        seq_df[f"target_{h_name}_lat"] = t_lat[valid_seq_mask]
        seq_df[f"target_{h_name}_lon"] = t_lon[valid_seq_mask]
        seq_df[f"target_{h_name}_dlat"] = (t_lat[valid_seq_mask] - seq_df["t0h_latitude"].to_numpy(dtype=np.float32)).astype(np.float32)
        seq_df[f"target_{h_name}_dlon"] = _unwrap_lon_diff(seq_df["t0h_longitude"].to_numpy(dtype=np.float64), t_lon[valid_seq_mask].astype(np.float64)).astype(np.float32)

        t_w1 = w1_series.shift(neg_sh).to_numpy(dtype=np.float32)[valid_seq_mask]
        w_ok = fut_valid[valid_seq_mask].to_numpy() & (~np.isnan(t_w1)) & (t_w1 > 0.0)
        seq_df[f"target_{h_name}_wind_valid"] = w_ok
        seq_df[f"target_{h_name}_wind_1min_kmh"] = np.where(w_ok, t_w1, np.nan).astype(np.float32)
        t0_w1 = seq_df["t0_wind_1min_kmh"].to_numpy(dtype=np.float32)
        dw = np.where(w_ok & (~np.isnan(t0_w1)), t_w1 - t0_w1, np.nan).astype(np.float32)
        seq_df[f"target_{h_name}_delta_wind_1min"] = dw

        t_p = p_clean.shift(neg_sh).to_numpy(dtype=np.float32)[valid_seq_mask]
        p_ok = fut_valid[valid_seq_mask].to_numpy() & (~np.isnan(t_p))
        seq_df[f"target_{h_name}_pressure_valid"] = p_ok
        seq_df[f"target_{h_name}_pressure_hpa"] = np.where(p_ok, t_p, np.nan).astype(np.float32)

    schema_meta = candidate_schema_dict()
    stats = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.time() - t0_clock, 2),
        "schema_version": schema_meta["schema_version"],
        "feature_count": schema_meta["feature_count"],
        "schema_sha256": schema_meta["feature_schema_sha256"],
        "total_sequences": int(len(seq_df)),
        "unique_storms": int(seq_df["storm_id"].nunique()),
        "env_matched_sequences": int(seq_df["has_ncep_env_t0"].sum()),
        "sst_matched_sequences": int(seq_df["has_sst_t0"].sum()),
        "splits": {
            sp: {
                "sequences": int((seq_df["split"] == sp).sum()),
                "storms": int(seq_df.loc[seq_df["split"] == sp, "storm_id"].nunique()),
                "env_sequences": int(seq_df.loc[seq_df["split"] == sp, "has_ncep_env_t0"].sum()),
                "sst_sequences": int(seq_df.loc[seq_df["split"] == sp, "has_sst_t0"].sum()),
            }
            for sp in ("train", "val", "test")
        },
        "overlap_violations": {
            "train_val": len(set(seq_df.loc[seq_df["split"] == "train", "storm_id"]) & set(seq_df.loc[seq_df["split"] == "val", "storm_id"])),
            "train_test": len(set(seq_df.loc[seq_df["split"] == "train", "storm_id"]) & set(seq_df.loc[seq_df["split"] == "test", "storm_id"])),
            "val_test": len(set(seq_df.loc[seq_df["split"] == "val", "storm_id"]) & set(seq_df.loc[seq_df["split"] == "test", "storm_id"])),
        },
    }

    if save:
        P8_FEATURES_PARQUET.parent.mkdir(parents=True, exist_ok=True)
        P8_CAND_META_DIR.mkdir(parents=True, exist_ok=True)
        P8_DATASET_STATS_JSON.parent.mkdir(parents=True, exist_ok=True)
        seq_df.to_parquet(P8_FEATURES_PARQUET, index=False)
        with open(P8_SCHEMA_JSON, "w", encoding="utf-8") as f:
            json.dump(schema_meta, f, indent=2)
        with open(P8_DATASET_STATS_JSON, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)
        logger.info("Saved %s (%d sequences across %d storms in %.2fs)", P8_FEATURES_PARQUET.name, len(seq_df), seq_df["storm_id"].nunique(), stats["duration_sec"])

    return seq_df, stats


if __name__ == "__main__":
    build_phase8_candidate_dataset(save=True)
