"""
GSD Phase 7.3 – 7.8: Reproducible Historical Cyclone Normalization, Reconciliation,
211-Feature Construction & 5-Horizon Production Model Skill Verification Pipeline.

IMPORTANT:
- Strictly READ-ONLY against existing .joblib production models & feature_schema_used.json.
- Never retrains or overwrites production models.
- Never modifies operational SQLite tables (reads observed/forecast tables read-only for verification).
- Outputs all Phase 7 archives & reports under backend/data/clean/, processed/ml/, and reports/phase7/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.normalize_global_cyclones import AGENCY_WIND_PERIOD, BASIN_MAP
from app.ml.dataset import FULL_FEATURE_NAMES, HORIZON_HOURS, NUM_FULL_FEATURES, STEP_TAGS, TARGET_HORIZONS
from app.services.historical_dataset_pipeline import export_verified_sqlite_observations, ingest_hurdat2_lines

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase7_pipeline")

RAW_IBTRACS_CSV = BACKEND_DIR / "data" / "raw" / "ibtracs" / "ibtracs.ALL.list.v04r01.csv"
RAW_HURDAT_ATL = BACKEND_DIR / "data" / "raw" / "hurdat2" / "hurdat2-atlantic.txt"
RAW_HURDAT_EPAC = BACKEND_DIR / "data" / "raw" / "hurdat2" / "hurdat2-nepac.txt"
OPERATIONAL_SQLITE_DB = BACKEND_DIR / "data" / "cyclosence_tracks.db"

CLEAN_ARCHIVE_DIR = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks"
RECONCILED_PARQUET = CLEAN_ARCHIVE_DIR / "global_tracks_reconciled.parquet"
RECONCILED_6H_PARQUET = CLEAN_ARCHIVE_DIR / "global_tracks_6h.parquet"

PROCESSED_ML_DIR = BACKEND_DIR / "data" / "processed" / "ml"
FEATURES_PARQUET = PROCESSED_ML_DIR / "phase7_track_features.parquet"


def _save_archive_df(df: pd.DataFrame, target_path: Path) -> Path:
    """Save DataFrame as Parquet when pyarrow DLLs are allowed, else gzip-compressed Pickle cleanly."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        df.to_parquet(target_path, index=False)
        return target_path
    except (ImportError, OSError) as exc:
        fallback = target_path.with_suffix(".pkl.gz")
        logger.info("Parquet unavailable (%s); writing archive natively to %s", exc, fallback.name)
        df.to_pickle(fallback, compression="gzip")
        return fallback


def _load_archive_df(target_path: Path) -> pd.DataFrame:
    fallback = target_path.with_suffix(".pkl.gz")
    if target_path.exists():
        try:
            return pd.read_parquet(target_path)
        except (ImportError, OSError):
            pass
    if fallback.exists():
        return pd.read_pickle(fallback, compression="gzip")
    raise FileNotFoundError(f"Neither {target_path} nor {fallback} exists.")

REPORTS_DIR = BACKEND_DIR / "data" / "reports" / "phase7"
QUALITY_REPORT_JSON = REPORTS_DIR / "phase7_quality_report.json"
RECONCILIATION_JSON = REPORTS_DIR / "phase7_reconciliation_report.json"
EVAL_RESULTS_JSON = REPORTS_DIR / "phase7_evaluation_results.json"

MODEL_DIR = BACKEND_DIR / "ml_models" / "track"
FEATURE_SCHEMA_USED = MODEL_DIR / "feature_schema_used.json"

EARTH_RADIUS_KM = 6371.0088
TRAIN_MAX_YEAR = 2012
VAL_MAX_YEAR = 2018

IBTRACS_USECOLS = [
    "SID", "SEASON", "NUMBER", "BASIN", "SUBBASIN", "NAME", "ISO_TIME", "NATURE",
    "LAT", "LON", "WMO_WIND", "WMO_PRES", "WMO_AGENCY", "TRACK_TYPE",
    "USA_ATCF_ID", "USA_WIND", "USA_PRES", "TOKYO_WIND", "TOKYO_PRES",
    "NEWDELHI_WIND", "REUNION_WIND", "BOM_WIND", "NADI_WIND",
]


def _unwrap_lon_diff(lon1: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    return ((lon2 - lon1 + 180.0) % 360.0) - 180.0


def _wrap_lon(lon: np.ndarray) -> np.ndarray:
    return ((lon + 180.0) % 360.0) - 180.0


def _haversine_vec(lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    phi1 = np.radians(lat1)
    phi2 = np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlmb = np.radians(_unwrap_lon_diff(lon1, lon2))
    a = np.sin(dphi / 2.0) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlmb / 2.0) ** 2
    a = np.clip(a, 0.0, 1.0)
    return EARTH_RADIUS_KM * 2.0 * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))


def _forward_azimuth_vec(lat1: np.ndarray, lon1: np.ndarray, lat2: np.ndarray, lon2: np.ndarray) -> np.ndarray:
    phi1 = np.radians(lat1)
    phi2 = np.radians(lat2)
    dlmb = np.radians(_unwrap_lon_diff(lon1, lon2))
    y = np.sin(dlmb) * np.cos(phi2)
    x = np.cos(phi1) * np.sin(phi2) - np.sin(phi1) * np.cos(phi2) * np.cos(dlmb)
    return (np.degrees(np.arctan2(y, x)) + 360.0) % 360.0


def _convert_to_1min_kmh(wind_kmh: pd.Series, period: pd.Series) -> pd.Series:
    factor = np.where(period == "10min", 1.0 / 0.88, np.where(period == "3min", 1.0 / 0.93, 1.0))
    return (wind_kmh * factor).round(1)


def normalize_and_reconcile_archives() -> Tuple[pd.DataFrame, Dict[str, Any], Dict[str, Any]]:
    """
    Phase 7.3 & 7.4: Normalize IBTrACS v04r01, HURDAT2 (Atlantic & NEPAC), and SQLite archive
    into a clean reconciled historical dataset, preserving averaging periods & provenance.
    """
    if not RAW_IBTRACS_CSV.exists():
        raise FileNotFoundError(f"Missing IBTrACS archive at {RAW_IBTRACS_CSV}")

    t_start = time.time()
    logger.info("Loading IBTrACS v04r01 CSV (%s)...", RAW_IBTRACS_CSV)
    # Row 1 in IBTrACS CSV is units header ('#') -> skiprows=[1]
    df = pd.read_csv(
        RAW_IBTRACS_CSV,
        usecols=lambda c: c in IBTRACS_USECOLS,
        skiprows=[1],
        low_memory=False,
        keep_default_na=False,
        na_values=[" ", "", "NaN", "nan", "-999", "-99"],
    )
    raw_row_count = len(df)
    logger.info("Loaded %d raw IBTrACS rows.", raw_row_count)

    # Parse core numeric & timestamp columns cleanly
    df["SID"] = df["SID"].astype(str).str.strip().str.upper()
    df["dt"] = pd.to_datetime(df["ISO_TIME"], format="%Y-%m-%d %H:%M:%S", errors="coerce", utc=True)
    invalid_ts_count = int(df["dt"].isna().sum())

    df["latitude"] = pd.to_numeric(df["LAT"], errors="coerce")
    df["longitude_raw"] = pd.to_numeric(df["LON"], errors="coerce")
    coord_valid = (
        df["latitude"].between(-90.0, 90.0)
        & df["longitude_raw"].between(-360.0, 360.0)
        & df["dt"].notna()
        & (df["SID"] != "")
        & (df["SID"] != "NAN")
    )
    invalid_coord_count = int((~df["latitude"].between(-90.0, 90.0) | ~df["longitude_raw"].between(-360.0, 360.0)).sum())
    df = df.loc[coord_valid].copy()

    df["longitude"] = _wrap_lon(df["longitude_raw"].to_numpy(dtype=np.float64)).round(4)
    df["latitude"] = df["latitude"].round(4)

    # Numeric agency winds (preserve original averaging period!)
    for col in ("WMO_WIND", "USA_WIND", "NEWDELHI_WIND", "TOKYO_WIND", "BOM_WIND", "REUNION_WIND", "NADI_WIND", "WMO_PRES", "USA_PRES", "TOKYO_PRES"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
            if "WIND" in col:
                df.loc[(df[col] < 0) | (df[col] > 300), col] = np.nan
            else:
                df.loc[(df[col] < 800) | (df[col] > 1060), col] = np.nan

    # Conflicting agency wind diagnostic (retains rows; records divergence > 15 kt)
    conflict_mask = df["USA_WIND"].notna() & df["TOKYO_WIND"].notna() & ((df["USA_WIND"] - df["TOKYO_WIND"]).abs() > 15.0)
    conflicting_agency_wind_count = int(conflict_mask.sum())

    # Resolve primary wind & explicit averaging period per row without silently rewriting history
    wmo_ag = df["WMO_AGENCY"].fillna("").astype(str).str.strip().str.lower()
    wmo_period = wmo_ag.map(AGENCY_WIND_PERIOD).fillna("10min")

    has_wmo = df["WMO_WIND"].notna() & (wmo_ag != "")
    has_usa = df["USA_WIND"].notna()
    has_imd = df["NEWDELHI_WIND"].notna()
    has_jma = df["TOKYO_WIND"].notna()

    df["wind_kts"] = np.where(
        has_wmo, df["WMO_WIND"],
        np.where(has_usa, df["USA_WIND"],
        np.where(has_imd, df["NEWDELHI_WIND"],
        np.where(has_jma, df["TOKYO_WIND"], df["WMO_WIND"]))),
    )
    df["wind_averaging_period"] = np.where(
        has_wmo, wmo_period,
        np.where(has_usa, "1min",
        np.where(has_imd, "3min",
        np.where(has_jma, "10min", "1min"))),
    )
    df["wind_source_agency"] = np.where(
        has_wmo, wmo_ag.str.upper(),
        np.where(has_usa, "USA_JTWC_NHC",
        np.where(has_imd, "IMD",
        np.where(has_jma, "JMA", "IBTRACS"))),
    )
    df["wind_kmh"] = (df["wind_kts"] * 1.852).round(1)
    df["wind_1min_kmh"] = _convert_to_1min_kmh(df["wind_kmh"], df["wind_averaging_period"])
    df["pressure_hpa"] = df["WMO_PRES"].combine_first(df["USA_PRES"]).combine_first(df["TOKYO_PRES"])

    raw_basin = df["BASIN"].fillna("Global").astype(str).str.strip()
    df["basin"] = raw_basin.map(BASIN_MAP).fillna(raw_basin)
    df["season_year"] = pd.to_numeric(df["SEASON"], errors="coerce").fillna(df["dt"].dt.year).astype(int)
    df["name"] = df["NAME"].fillna("UNNAMED").astype(str).str.strip().str.title()
    df["atcf_id"] = df["USA_ATCF_ID"].fillna("").astype(str).str.strip().str.upper()
    df["track_type"] = df["TRACK_TYPE"].fillna("").astype(str).str.strip()
    df["nature"] = df["NATURE"].fillna("").astype(str).str.strip()
    df["storm_id"] = df["SID"]
    df["observation_time"] = df["dt"].dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")
    df["source_dataset"] = "IBTrACS_v04r01"

    # Sort & check exact duplicates on (storm_id, observation_time)
    df = df.sort_values(["storm_id", "dt"]).reset_index(drop=True)
    dup_mask = df.duplicated(subset=["storm_id", "observation_time"], keep="first")
    duplicate_obs_count = int(dup_mask.sum())
    if duplicate_obs_count:
        df = df.loc[~dup_mask].reset_index(drop=True)

    # Discontinuity, dateline crossing, and time-gap diagnostics
    prev_sid = df["storm_id"].shift(1)
    same_storm = df["storm_id"] == prev_sid
    dt_delta = (df["dt"] - df["dt"].shift(1)).dt.total_seconds() / 3600.0
    dt_delta = dt_delta.where(same_storm, np.nan)
    step_km = _haversine_vec(
        df["latitude"].shift(1).fillna(df["latitude"]).to_numpy(),
        df["longitude"].shift(1).fillna(df["longitude"]).to_numpy(),
        df["latitude"].to_numpy(),
        df["longitude"].to_numpy(),
    )
    step_km = np.where(same_storm, step_km, 0.0)
    implied_kmh = np.where(same_storm & (dt_delta > 0), step_km / dt_delta, 0.0)
    lon_jump = (df["longitude"] - df["longitude"].shift(1)).abs()

    unreasonable_gaps = int((same_storm & (dt_delta > 24.0)).sum())
    dateline_crossings = int((same_storm & (lon_jump > 180.0)).sum())
    discontinuity_count = int((implied_kmh > 120.0).sum())

    # Cross-dataset Reconciliation with NHC HURDAT2 (Atlantic + NEPAC) & SQLite archive
    reconciled_stats: Dict[str, Any] = {
        "ibtracs_storms": int(df["storm_id"].nunique()),
        "ibtracs_observations": int(len(df)),
        "hurdat2_atlantic_records": 0,
        "hurdat2_nepac_records": 0,
        "hurdat2_matched_atcf": 0,
        "hurdat2_matched_spatiotemporal": 0,
        "hurdat2_unmatched_for_review": [],
        "sqlite_verified_observed_records": 0,
        "sqlite_matched_storms": 0,
    }

    ib_atcf_map = (
        df.loc[df["atcf_id"] != "", ["atcf_id", "storm_id"]]
        .drop_duplicates()
        .set_index("atcf_id")["storm_id"]
        .to_dict()
    )
    # Build (year, name) lookup for secondary check
    ib_name_year_map = (
        df.loc[df["name"] != "Unnamed", ["season_year", "name", "storm_id"]]
        .drop_duplicates()
        .groupby(["season_year", "name"])["storm_id"]
        .apply(list)
        .to_dict()
    )

    hurdat_frames: List[pd.DataFrame] = []
    for key_lbl, hpath, bname in (
        ("hurdat2_atlantic_records", RAW_HURDAT_ATL, "North Atlantic"),
        ("hurdat2_nepac_records", RAW_HURDAT_EPAC, "Eastern Pacific"),
    ):
        if hpath.exists():
            with open(hpath, "r", encoding="utf-8", errors="ignore") as hf:
                h_recs = ingest_hurdat2_lines(hf, basin_name=bname)
            reconciled_stats[key_lbl] = len(h_recs)
            if h_recs:
                hdf = pd.DataFrame([r.__dict__ for r in h_recs])
                hurdat_frames.append(hdf)

    if hurdat_frames:
        all_h = pd.concat(hurdat_frames, ignore_index=True)
        unique_h = all_h[["storm_id", "season_year", "name", "basin"]].drop_duplicates()
        for row in unique_h.itertuples(index=False):
            if row.storm_id in ib_atcf_map:
                reconciled_stats["hurdat2_matched_atcf"] += 1
            elif (row.season_year, row.name) in ib_name_year_map:
                reconciled_stats["hurdat2_matched_spatiotemporal"] += 1
            else:
                if len(reconciled_stats["hurdat2_unmatched_for_review"]) < 25:
                    reconciled_stats["hurdat2_unmatched_for_review"].append(
                        {"hurdat_id": row.storm_id, "season": int(row.season_year), "name": row.name}
                    )
        reconciled_stats["hurdat2_total_storms"] = int(len(unique_h))

    sqlite_recs = export_verified_sqlite_observations(OPERATIONAL_SQLITE_DB)
    reconciled_stats["sqlite_verified_observed_records"] = len(sqlite_recs)
    reconciled_stats["sqlite_distinct_storms"] = len({r.storm_id for r in sqlite_recs})
    if sqlite_recs:
        sqlite_names = {(r.season_year, r.name.upper()) for r in sqlite_recs}
        for yr, nm in sqlite_names:
            if any(y == yr and str(n).upper() == nm for (y, n) in ib_name_year_map.keys()):
                reconciled_stats["sqlite_matched_storms"] += 1

    # Save clean reconciled full & 6-hourly Parquet archives cleanly
    CLEAN_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    keep_cols = [
        "storm_id", "atcf_id", "season_year", "name", "basin", "observation_time",
        "latitude", "longitude", "wind_kts", "wind_kmh", "wind_1min_kmh",
        "wind_averaging_period", "wind_source_agency", "pressure_hpa",
        "track_type", "nature", "source_dataset",
    ]
    out_df = df[keep_cols].copy()
    _save_archive_df(out_df, RECONCILED_PARQUET)

    # Standardized 6-hourly selection (primary 00/06/12/18 UTC, fallback 03/09/15/21 only if no primary)
    hours = df["dt"].dt.hour
    mins = df["dt"].dt.minute
    primary_mask = (hours % 6 == 0) & (mins == 0)
    interm_mask = (hours % 6 == 3) & (mins == 0)
    storms_primary = set(df.loc[primary_mask, "storm_id"].unique())
    sel_mask = ((df["storm_id"].isin(storms_primary)) & primary_mask) | ((~df["storm_id"].isin(storms_primary)) & interm_mask)
    df_6h = out_df.loc[sel_mask].reset_index(drop=True)
    _save_archive_df(df_6h, RECONCILED_6H_PARQUET)

    # Quality & coverage breakdown
    basin_summary = {}
    for b, grp in out_df.groupby("basin"):
        basin_summary[b] = {
            "storms": int(grp["storm_id"].nunique()),
            "observations": int(len(grp)),
            "wind_coverage_pct": round(float(grp["wind_kts"].notna().mean() * 100), 2),
            "pressure_coverage_pct": round(float(grp["pressure_hpa"].notna().mean() * 100), 2),
        }

    period_counts = {str(k): int(v) for k, v in out_df["wind_averaging_period"].value_counts().items()}

    quality_report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.time() - t_start, 2),
        "raw_ibtracs_rows": raw_row_count,
        "clean_observations": int(len(out_df)),
        "clean_6h_observations": int(len(df_6h)),
        "unique_storms": int(out_df["storm_id"].nunique()),
        "year_range": {"min": int(out_df["season_year"].min()), "max": int(out_df["season_year"].max())},
        "missing_stats": {
            "wind_missing_count": int(out_df["wind_kts"].isna().sum()),
            "wind_missing_pct": round(float(out_df["wind_kts"].isna().mean() * 100), 2),
            "pressure_missing_count": int(out_df["pressure_hpa"].isna().sum()),
            "pressure_missing_pct": round(float(out_df["pressure_hpa"].isna().mean() * 100), 2),
        },
        "anomaly_checks": {
            "invalid_timestamps_dropped": invalid_ts_count,
            "invalid_coordinates_dropped": invalid_coord_count,
            "duplicate_observations_deduplicated": duplicate_obs_count,
            "unreasonable_time_gaps_gt_24h": unreasonable_gaps,
            "dateline_crossings": dateline_crossings,
            "implied_speed_gt_120kmh_retained": discontinuity_count,
            "conflicting_usa_vs_jma_winds_gt_15kt_retained": conflicting_agency_wind_count,
        },
        "wind_averaging_periods": period_counts,
        "basin_coverage": basin_summary,
    }

    with open(QUALITY_REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(quality_report, f, indent=2)
    with open(RECONCILIATION_JSON, "w", encoding="utf-8") as f:
        json.dump(reconciled_stats, f, indent=2)

    logger.info(
        "Normalized %d observations across %d storms (%d–%d); 6h archive=%d rows",
        len(out_df), out_df["storm_id"].nunique(), quality_report["year_range"]["min"], quality_report["year_range"]["max"], len(df_6h),
    )
    return df_6h, quality_report, reconciled_stats


def build_211_feature_dataset(df_6h: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Phase 7.5: Construct vectorized leakage-free 211-feature multi-horizon dataset
    matching `feature_schema_used.json` & `LiveFeatureAdapter` conventions identically.
    Environmental columns remain NaN + *_missing=1.0 cleanly (no fake historical environmental values).
    """
    PROCESSED_ML_DIR.mkdir(parents=True, exist_ok=True)
    with open(FEATURE_SCHEMA_USED, "r", encoding="utf-8") as f:
        schema_used = json.load(f)
    expected_features: List[str] = schema_used["feature_order"]
    assert expected_features == FULL_FEATURE_NAMES and len(expected_features) == 211, "Feature schema parity mismatch!"

    t_start = time.time()
    work = df_6h.copy()
    work["dt"] = pd.to_datetime(work["observation_time"], utc=True)
    work = work.sort_values(["storm_id", "dt"]).reset_index(drop=True)

    # Group storm-level start season_year for disjoint chronological splits (matches model_metadata.json!)
    storm_start_year = work.groupby("storm_id")["season_year"].min().rename("storm_start_year")
    work = work.join(storm_start_year, on="storm_id")
    work["split"] = np.where(
        work["storm_start_year"] <= TRAIN_MAX_YEAR, "train",
        np.where(work["storm_start_year"] <= VAL_MAX_YEAR, "val", "test"),
    )

    # Precompute 1-step kinematics per storm
    same_prev = work["storm_id"] == work["storm_id"].shift(1)
    delta_h = ((work["dt"] - work["dt"].shift(1)).dt.total_seconds() / 3600.0).where(same_prev, 6.0)
    delta_h = delta_h.where(delta_h > 0, 6.0)

    p_lat = work["latitude"].shift(1).to_numpy(dtype=np.float64)
    p_lon = work["longitude"].shift(1).to_numpy(dtype=np.float64)
    c_lat = work["latitude"].to_numpy(dtype=np.float64)
    c_lon = work["longitude"].to_numpy(dtype=np.float64)

    dist_km = np.where(same_prev.to_numpy(), _haversine_vec(p_lat, p_lon, c_lat, c_lon), 0.0)
    dh_arr = delta_h.to_numpy(dtype=np.float64)
    speed_kmh = np.where(same_prev.to_numpy() & (dh_arr > 0), dist_km / dh_arr, 0.0)
    lat_chg = np.where(same_prev.to_numpy(), c_lat - p_lat, 0.0)
    lon_chg = np.where(same_prev.to_numpy(), _unwrap_lon_diff(p_lon, c_lon), 0.0)

    az = np.where(same_prev.to_numpy() & (dist_km > 1e-4), _forward_azimuth_vec(p_lat, p_lon, c_lat, c_lon), 0.0)
    az_rad = np.radians(az)
    dir_sin = np.where(same_prev.to_numpy() & (dist_km > 1e-4), np.sin(az_rad), 0.0)
    dir_cos = np.where(same_prev.to_numpy() & (dist_km > 1e-4), np.cos(az_rad), 1.0)

    work["kin_speed_kmh"] = speed_kmh.astype(np.float32)
    work["kin_sin"] = dir_sin.astype(np.float32)
    work["kin_cos"] = dir_cos.astype(np.float32)
    work["kin_dh"] = dh_arr.astype(np.float32)
    work["kin_dlat"] = lat_chg.astype(np.float32)
    work["kin_dlon"] = lon_chg.astype(np.float32)

    # Identify valid 24h continuous history windows (4 consecutive +6h intervals: shift(0..3) delta_h == 6.0 and shift(4) same storm)
    hist_valid = work["storm_id"] == work["storm_id"].shift(4)
    for k in range(4):
        step_same = work["storm_id"].shift(k) == work["storm_id"].shift(k + 1)
        step_dh = (work["dt"].shift(k) - work["dt"].shift(k + 1)).dt.total_seconds() / 3600.0
        hist_valid = hist_valid & step_same & np.isclose(step_dh.fillna(-1.0), 6.0, atol=0.1)

    # Also require at least +6h target strictly after t0 at 6.0h step
    next_6h_same = work["storm_id"] == work["storm_id"].shift(-1)
    next_6h_dh = (work["dt"].shift(-1) - work["dt"]).dt.total_seconds() / 3600.0
    has_6h_target = next_6h_same & np.isclose(next_6h_dh.fillna(-1.0), 6.0, atol=0.1)

    valid_seq_mask = hist_valid & has_6h_target
    n_valid = int(valid_seq_mask.sum())
    logger.info("Valid 5-step +6h target sequences found: %d (out of %d 6h rows)", n_valid, len(work))

    # Build 211 feature dictionary cleanly in vectorized shifts matching FULL_FEATURE_NAMES
    feat_cols: Dict[str, np.ndarray] = {}
    env_var_names = [
        "environmental_mslp_hpa", "surface_pressure_hpa", "u850_ms", "v850_ms",
        "u500_ms", "v500_ms", "t850_c", "rh850_pct", "z850_m", "z500_m",
        "vorticity850_s1", "vertical_wind_shear_kts", "precipitation_mm", "sst_c",
    ]
    nan_col = np.full(len(work), np.nan, dtype=np.float32)
    one_col = np.ones(len(work), dtype=np.float32)

    shifts = [4, 3, 2, 1, 0]  # t-24h -> t0h
    for sh, tag in zip(shifts, STEP_TAGS):
        w_kts = work["wind_kts"].shift(sh).to_numpy(dtype=np.float32)
        w_kmh = work["wind_kmh"].shift(sh).to_numpy(dtype=np.float32)
        p_hpa = work["pressure_hpa"].shift(sh).to_numpy(dtype=np.float32)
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

        for ev in env_var_names:
            feat_cols[f"{tag}_{ev}"] = nan_col
            feat_cols[f"{tag}_{ev}_missing"] = one_col

    # Summary features
    lat_start = work["latitude"].shift(4).to_numpy(dtype=np.float64)
    lon_start = work["longitude"].shift(4).to_numpy(dtype=np.float64)
    w_start = work["wind_kts"].shift(4).to_numpy(dtype=np.float32)
    w_t0 = work["wind_kts"].to_numpy(dtype=np.float32)

    feat_cols["net_lat_change_24h"] = (c_lat - lat_start).astype(np.float32)
    feat_cols["net_lon_change_24h"] = _unwrap_lon_diff(lon_start, c_lon).astype(np.float32)
    feat_cols["wind_trend_kts_24h"] = np.where(~np.isnan(w_start) & ~np.isnan(w_t0), w_t0 - w_start, np.nan).astype(np.float32)
    mean_sp = np.mean([work["kin_speed_kmh"].shift(k).to_numpy(dtype=np.float32) for k in range(4)], axis=0)
    feat_cols["mean_speed_kmh_24h"] = mean_sp.astype(np.float32)
    feat_cols["has_environmental_t0"] = np.zeros(len(work), dtype=np.float32)
    feat_cols["has_environmental_all_steps"] = np.zeros(len(work), dtype=np.float32)

    seq_df = pd.DataFrame({col: feat_cols[col][valid_seq_mask] for col in expected_features})

    # Add traceability & chronological split columns
    seq_df["storm_id"] = work.loc[valid_seq_mask, "storm_id"].values
    seq_df["season_year"] = work.loc[valid_seq_mask, "season_year"].values
    seq_df["storm_start_year"] = work.loc[valid_seq_mask, "storm_start_year"].values
    seq_df["basin"] = work.loc[valid_seq_mask, "basin"].values
    seq_df["split"] = work.loc[valid_seq_mask, "split"].values
    seq_df["forecast_origin_time"] = work.loc[valid_seq_mask, "observation_time"].values
    seq_df["wind_averaging_period"] = work.loc[valid_seq_mask, "wind_averaging_period"].values

    # Extract strictly post-t0 future ground-truth targets for +6h, +12h, +24h, +48h, +72h
    for h_name, h_hours in HORIZON_HOURS.items():
        step_ahead = h_hours // 6
        neg_sh = -step_ahead
        fut_same = work["storm_id"] == work["storm_id"].shift(neg_sh)
        fut_dh = (work["dt"].shift(neg_sh) - work["dt"]).dt.total_seconds() / 3600.0
        fut_valid = fut_same & np.isclose(fut_dh.fillna(-1.0), float(h_hours), atol=0.5)
        seq_df[f"target_{h_name}_valid"] = fut_valid[valid_seq_mask].values
        seq_df[f"target_{h_name}_lat"] = work["latitude"].shift(neg_sh)[valid_seq_mask].values
        seq_df[f"target_{h_name}_lon"] = work["longitude"].shift(neg_sh)[valid_seq_mask].values

    saved_feat_path = _save_archive_df(seq_df, FEATURES_PARQUET)

    # Storm-wise split verification (must be 0 overlap)
    s_train = set(seq_df.loc[seq_df["split"] == "train", "storm_id"].unique())
    s_val = set(seq_df.loc[seq_df["split"] == "val", "storm_id"].unique())
    s_test = set(seq_df.loc[seq_df["split"] == "test", "storm_id"].unique())

    stats = {
        "duration_sec": round(time.time() - t_start, 2),
        "total_sequences": int(len(seq_df)),
        "unique_storms": int(seq_df["storm_id"].nunique()),
        "feature_count": len(expected_features),
        "schema_sha256": schema_used.get("feature_schema_sha256"),
        "splits": {
            "train": {"storms": len(s_train), "sequences": int((seq_df["split"] == "train").sum()), "rule": f"<= {TRAIN_MAX_YEAR}"},
            "val": {"storms": len(s_val), "sequences": int((seq_df["split"] == "val").sum()), "rule": f"{TRAIN_MAX_YEAR + 1}..{VAL_MAX_YEAR}"},
            "test": {"storms": len(s_test), "sequences": int((seq_df["split"] == "test").sum()), "rule": f"> {VAL_MAX_YEAR}"},
        },
        "overlap_violations": {
            "train_val": len(s_train & s_val),
            "train_test": len(s_train & s_test),
            "val_test": len(s_val & s_test),
        },
        "excluded_irregular_or_short_6h_rows": int((~valid_seq_mask).sum()),
    }
    logger.info("Built %s (%d sequences across %d storms in %.2fs)", FEATURES_PARQUET.name, len(seq_df), seq_df["storm_id"].nunique(), stats["duration_sec"])
    return seq_df, stats


def _calc_error_summary(errors_km: np.ndarray, storm_ids: np.ndarray) -> Dict[str, Any]:
    """Compute geodesic error statistics plus storm-level uncertainty standard error."""
    if len(errors_km) == 0:
        return {"samples": 0, "storms": 0}
    per_storm_means = pd.Series(errors_km).groupby(storm_ids).mean().to_numpy()
    storm_se = float(np.std(per_storm_means, ddof=1) / np.sqrt(len(per_storm_means))) if len(per_storm_means) > 1 else 0.0
    return {
        "samples": int(len(errors_km)),
        "storms": int(len(per_storm_means)),
        "mae_km": round(float(np.mean(errors_km)), 2),
        "median_km": round(float(np.median(errors_km)), 2),
        "rmse_km": round(float(np.sqrt(np.mean(errors_km ** 2))), 2),
        "p90_km": round(float(np.percentile(errors_km, 90)), 2),
        "storm_mean_se_km": round(storm_se, 2),
    }


def evaluate_production_models(seq_df: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
    """
    Phase 7.6 & 7.7: Objectively evaluate existing production track_6h..72h models on test holdout (2019-2026)
    against Motion Persistence baseline across horizons, basins, time periods, and intensity groups.
    Strictly READ-ONLY against saved models.
    """
    if seq_df is None:
        seq_df = _load_archive_df(FEATURES_PARQUET)

    with open(FEATURE_SCHEMA_USED, "r", encoding="utf-8") as f:
        feature_order: List[str] = json.load(f)["feature_order"]

    test_df = seq_df.loc[seq_df["split"] == "test"].reset_index(drop=True)
    val_df = seq_df.loc[seq_df["split"] == "val"].reset_index(drop=True)

    eval_out: Dict[str, Any] = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "test_holdout_rule": f"storm_start_year > {VAL_MAX_YEAR} (2019-2026)",
        "test_total_sequences": int(len(test_df)),
        "test_unique_storms": int(test_df["storm_id"].nunique()),
        "environmental_note": "Evaluated with historical kinematic observations only (environmental predictors NaN / *_missing=1.0 via trained missing-value split paths, zero fabricated reanalysis).",
        "horizons": {},
        "validation_split_summary": {},
        "official_forecast_comparison": {
            "status": "INSUFFICIENT_MATCHED_ARCHIVE",
            "detail": "Operational SQLite official_forecast_snapshots only began recording on 2026-12-15; no archived past synoptic initializations with realized +6h..+72h best-track verification fixes exist yet.",
            "matched_samples": 0,
        },
    }

    # Check if SQLite happens to hold any matched historical forecast fixes already verified
    if OPERATIONAL_SQLITE_DB.exists():
        try:
            conn = sqlite3.connect(str(OPERATIONAL_SQLITE_DB), timeout=5.0)
            row = conn.execute(
                """
                SELECT COUNT(*) FROM official_forecast_snapshots f
                JOIN observed_track_fixes o
                  ON f.canonical_id = o.canonical_id AND f.valid_time = o.observation_time
                """
            ).fetchone()
            matched_cnt = int(row[0]) if row else 0
            conn.close()
            if matched_cnt > 0:
                eval_out["official_forecast_comparison"] = {"status": "MATCHED_AVAILABLE", "matched_samples": matched_cnt}
        except Exception:
            pass

    for h_name, h_hours in HORIZON_HOURS.items():
        model_path = MODEL_DIR / f"track_{h_name}.joblib"
        bundle = joblib.load(model_path)
        lat_model = bundle["lat_model"]
        lon_model = bundle["lon_model"]
        step_scale = float(h_hours) / 6.0

        for split_label, split_df, target_dict in (
            ("test", test_df, eval_out["horizons"]),
            ("val", val_df, eval_out["validation_split_summary"]),
        ):
            valid_col = f"target_{h_name}_valid"
            sub = split_df.loc[split_df[valid_col] == True].reset_index(drop=True)
            if len(sub) == 0:
                target_dict[h_name] = {"samples": 0, "storms": 0}
                continue

            X = sub[feature_order].to_numpy(dtype=np.float32)
            pred_dlat = lat_model.predict(X)
            pred_dlon = lon_model.predict(X)

            t0_lat = sub["t0h_latitude"].to_numpy(dtype=np.float64)
            t0_lon = sub["t0h_longitude"].to_numpy(dtype=np.float64)
            true_lat = sub[f"target_{h_name}_lat"].to_numpy(dtype=np.float64)
            true_lon = sub[f"target_{h_name}_lon"].to_numpy(dtype=np.float64)

            pred_lat = np.clip(t0_lat + pred_dlat, -90.0, 90.0)
            pred_lon = _wrap_lon(t0_lon + pred_dlon)
            ml_err_km = _haversine_vec(true_lat, true_lon, pred_lat, pred_lon)

            # Motion persistence baseline: extrapolate last 6h displacement at t0
            pers_lat = np.clip(t0_lat + sub["t0h_latitude_change"].to_numpy(dtype=np.float64) * step_scale, -90.0, 90.0)
            pers_lon = _wrap_lon(t0_lon + sub["t0h_longitude_change"].to_numpy(dtype=np.float64) * step_scale)
            pers_err_km = _haversine_vec(true_lat, true_lon, pers_lat, pers_lon)

            s_ids = sub["storm_id"].to_numpy()
            ml_stats = _calc_error_summary(ml_err_km, s_ids)
            pers_stats = _calc_error_summary(pers_err_km, s_ids)
            win_rate = round(float(np.mean(ml_err_km < pers_err_km) * 100.0), 2)
            imp_km = round(pers_stats["mae_km"] - ml_stats["mae_km"], 2)
            imp_pct = round((imp_km / pers_stats["mae_km"]) * 100.0, 2) if pers_stats["mae_km"] > 0 else 0.0

            entry: Dict[str, Any] = {
                "ml": ml_stats,
                "persistence": pers_stats,
                "improvement_vs_persistence_km": imp_km,
                "improvement_vs_persistence_pct": imp_pct,
                "win_rate_vs_persistence_pct": win_rate,
                "ml_beats_persistence": bool(ml_stats["mae_km"] < pers_stats["mae_km"]),
            }

            if split_label == "test":
                # Basin breakdown
                by_basin: Dict[str, Any] = {}
                for b_name, b_idx in sub.groupby("basin").groups.items():
                    idx_arr = np.asarray(list(b_idx), dtype=int)
                    b_ml = _calc_error_summary(ml_err_km[idx_arr], s_ids[idx_arr])
                    b_ps = _calc_error_summary(pers_err_km[idx_arr], s_ids[idx_arr])
                    by_basin[str(b_name)] = {
                        "ml_mae_km": b_ml["mae_km"],
                        "persistence_mae_km": b_ps["mae_km"],
                        "ml_median_km": b_ml["median_km"],
                        "samples": b_ml["samples"],
                        "storms": b_ml["storms"],
                    }
                entry["by_basin"] = by_basin

                # Intensity group breakdown (strictly 1-min convention records to keep classification reliable)
                by_intensity: Dict[str, Any] = {}
                is_1min = (sub["wind_averaging_period"] == "1min") & sub["t0h_wind_kts"].notna()
                w1 = sub["t0h_wind_kts"].to_numpy(dtype=np.float64)
                for lbl, cond in (
                    ("TD (<34 kt, 1min)", is_1min & (w1 < 34.0)),
                    ("TS (34-63 kt, 1min)", is_1min & (w1 >= 34.0) & (w1 < 64.0)),
                    ("Hurricane/Typhoon (>=64 kt, 1min)", is_1min & (w1 >= 64.0)),
                ):
                    idx_arr = np.where(cond.to_numpy())[0]
                    if len(idx_arr) > 0:
                        i_ml = _calc_error_summary(ml_err_km[idx_arr], s_ids[idx_arr])
                        i_ps = _calc_error_summary(pers_err_km[idx_arr], s_ids[idx_arr])
                        by_intensity[lbl] = {
                            "ml_mae_km": i_ml["mae_km"],
                            "persistence_mae_km": i_ps["mae_km"],
                            "samples": i_ml["samples"],
                            "storms": i_ml["storms"],
                        }
                entry["by_intensity_1min"] = by_intensity

            target_dict[h_name] = entry

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(EVAL_RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(eval_out, f, indent=2)
    logger.info("Phase 7 skill evaluation saved to %s", EVAL_RESULTS_JSON)
    return eval_out


def run_all() -> None:
    df_6h, q_rep, rec_rep = normalize_and_reconcile_archives()
    seq_df, feat_stats = build_211_feature_dataset(df_6h)
    eval_res = evaluate_production_models(seq_df)
    summary_path = REPORTS_DIR / "phase7_feature_stats.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(feat_stats, f, indent=2)
    print(json.dumps({
        "clean_6h_rows": q_rep["clean_6h_observations"],
        "unique_storms": q_rep["unique_storms"],
        "feature_sequences": feat_stats["total_sequences"],
        "overlap_violations": feat_stats["overlap_violations"],
        "test_horizon_mae_km": {h: eval_res["horizons"][h].get("ml", {}).get("mae_km") for h in TARGET_HORIZONS},
        "persistence_horizon_mae_km": {h: eval_res["horizons"][h].get("persistence", {}).get("mae_km") for h in TARGET_HORIZONS},
    }, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cyclosence AI Phase 7 Historical Pipeline & Skill Verification")
    parser.add_argument("--eval-only", action="store_true", help="Run evaluation on existing phase7_track_features.parquet")
    args = parser.parse_args()
    if args.eval_only and FEATURES_PARQUET.exists():
        print(json.dumps(evaluate_production_models()["horizons"], indent=2))
    else:
        run_all()
