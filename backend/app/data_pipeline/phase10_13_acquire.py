"""
GSD Phase 10.13 — Incremental Historical Multi-Source Data Acquisition Pipeline.

Acquires & caches checkpoint-resumable, leakage-guarded historical environmental and ocean datasets:
  1. NOAA IBTrACS v04r01 + HURDAT2 provenance & TRACK_TYPE refresh audit -> global_tracks_6h_v9.parquet
  2. NOAA PSL NCEP/NCAR Reanalysis 1 Extended (2000-2026):
     - Backfills 2000-2007 core 850/500/SLP fields (expanding coverage beyond Phase 8's 2008-2026 window)
     - Adds 200 hPa (uwnd, vwnd, hgt), 700 hPa (rhum), and 500 hPa (omega vertical velocity) across 2000-2026
       to compute deep 200-850 hPa wind shear and 3-level deep steering flow.
  3. NOAA OISST v2.1 Daily 0.25 deg SST + Anomaly (2015-2026) via PSL THREDDS NCSS NetCDF-3:
     - Sampled with a strict -2 day lag (obs_day - 2 days) so daily analysis latency never leaks future SST.
     - Extracts center sst_oisst_c, sst_anom_c, +-2 deg ambient SST mean, and spatial thermal gradient.
  4. Copernicus ERA5 Surface Hourly Research Sample (2015-2026 stratified cohort) via Open-Meteo Archive API:
     - Cached strictly for offline retrospective research comparisons (flagged is_research_only=True).

Also documents credential-gated or binary-library-constrained archives cleanly in phase10_13_acquisition_manifest.json:
  - CDS Bulk ERA5 Pressure Levels (~/.cdsapirc absent)
  - NASA GPM IMERG Final (~/.netrc Earthdata login absent; HTTP 302 URS redirect verified)
  - NOAA GridSat-B1 AWS S3 (HTTP 200 / HDF5 header verified; binary h5py/netCDF4 DLL absent under App Control)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import logging
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
import pandas as pd
import xarray as xr

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase8_env_enrichment import (
    PSL_NCSS_BASE,
    _fetch_ncss_bytes_with_retry,
    _pad_cyclic_lon,
    _vectorized_bilinear_sample,
    compute_relative_vorticity_grid,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase10_13_acquire")

DATA_DIR = BACKEND_DIR / "data"
RAW_IBTRACS_CSV = DATA_DIR / "raw" / "ibtracs" / "ibtracs.ALL.list.v04r01.csv"
RAW_HURDAT_ATL = DATA_DIR / "raw" / "hurdat2" / "hurdat2-atlantic.txt"
RAW_HURDAT_EPAC = DATA_DIR / "raw" / "hurdat2" / "hurdat2-nepac.txt"
CLEAN_TRACKS_6H = DATA_DIR / "clean" / "global_cyclone_tracks" / "global_tracks_6h.parquet"
V9_TRACKS_PARQUET = DATA_DIR / "clean" / "global_cyclone_tracks" / "global_tracks_6h_v9.parquet"

NCEP_P8_CACHE_DIR = DATA_DIR / "processed" / "ml" / "env_cache"
NCEP_V9_CACHE_DIR = DATA_DIR / "processed" / "ml" / "env_cache_v9"
OISST_V9_CACHE_DIR = DATA_DIR / "processed" / "ml" / "oisst_cache_v9"
ERA5_V9_SAMPLE_PARQUET = DATA_DIR / "processed" / "ml" / "era5_surface_sample_v9.parquet"
REPORTS_DIR = DATA_DIR / "reports" / "phase10_13"
MANIFEST_JSON = REPORTS_DIR / "phase10_13_acquisition_manifest.json"

CORE_VARS_NCEP: List[Tuple[str, str, str, Optional[int]]] = [
    ("slp", "surface/slp", "slp", None),
    ("u850", "pressure/uwnd", "uwnd", 850),
    ("v850", "pressure/vwnd", "vwnd", 850),
    ("u500", "pressure/uwnd", "uwnd", 500),
    ("v500", "pressure/vwnd", "vwnd", 500),
    ("z850", "pressure/hgt", "hgt", 850),
    ("z500", "pressure/hgt", "hgt", 500),
    ("t850", "pressure/air", "air", 850),
    ("rh850", "pressure/rhum", "rhum", 850),
]

UPPER_VARS_NCEP: List[Tuple[str, str, str, Optional[int]]] = [
    ("u200", "pressure/uwnd", "uwnd", 200),
    ("v200", "pressure/vwnd", "vwnd", 200),
    ("z200", "pressure/hgt", "hgt", 200),
    ("omega500", "pressure/omega", "omega", 500),
    ("rh700", "pressure/rhum", "rhum", 700),
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest()


def build_v9_tracks_with_provenance() -> Path:
    """
    Reconcile global_tracks_6h.parquet with raw IBTrACS TRACK_TYPE & agency wind metadata,
    explicitly preserving provisional vs main vs spur provenance without duplicating storms.
    """
    if V9_TRACKS_PARQUET.exists() and V9_TRACKS_PARQUET.stat().st_size > 1_000_000:
        logger.info("Using cached v9 tracks: %s", V9_TRACKS_PARQUET.name)
        return V9_TRACKS_PARQUET

    gt = pd.read_parquet(CLEAN_TRACKS_6H)
    gt["observation_time_dt"] = pd.to_datetime(gt["observation_time"], utc=True)

    if RAW_IBTRACS_CSV.exists():
        ib_meta = pd.read_csv(
            RAW_IBTRACS_CSV,
            skiprows=[1],
            usecols=["SID", "ISO_TIME", "TRACK_TYPE", "IFLAG", "USA_STATUS"],
            low_memory=False,
        )
        ib_meta["observation_time_dt"] = pd.to_datetime(ib_meta["ISO_TIME"], utc=True, errors="coerce")
        ib_meta = ib_meta.dropna(subset=["SID", "observation_time_dt"]).drop_duplicates(
            subset=["SID", "observation_time_dt"]
        )
        ib_meta = ib_meta.rename(columns={"SID": "storm_id"})
        merged = gt.merge(
            ib_meta[["storm_id", "observation_time_dt", "TRACK_TYPE", "IFLAG", "USA_STATUS"]],
            on=["storm_id", "observation_time_dt"],
            how="left",
        )
    else:
        merged = gt.copy()
        merged["TRACK_TYPE"] = "main"
        merged["IFLAG"] = None
        merged["USA_STATUS"] = None

    merged["track_type_provenance"] = merged["TRACK_TYPE"].fillna("main").astype(str)
    merged["is_provisional_track"] = merged["track_type_provenance"].str.upper().str.contains("PROVISIONAL", na=False)
    merged["is_spur_track"] = merged["track_type_provenance"].str.lower().str.startswith("spur", na=False)
    merged = merged.drop(columns=["observation_time_dt", "TRACK_TYPE"], errors="ignore")
    V9_TRACKS_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(V9_TRACKS_PARQUET, index=False)
    logger.info(
        "Built %s (%d rows, %d storms, provisional=%d, spur=%d)",
        V9_TRACKS_PARQUET.name,
        len(merged),
        merged["storm_id"].nunique(),
        int(merged["is_provisional_track"].sum()),
        int(merged["is_spur_track"].sum()),
    )
    return V9_TRACKS_PARQUET


async def _fetch_ncep_var(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    year: int,
    key: str,
    subpath: str,
    varname: str,
    vert: Optional[int],
) -> Tuple[str, Optional[xr.DataArray]]:
    url = (
        f"{PSL_NCSS_BASE}/ncep.reanalysis/{subpath}.{year}.nc"
        f"?var={varname}&north=55&west=0&east=357.5&south=-55"
        f"&time_start={year}-01-01T00:00:00Z&time_end={year}-12-31T18:00:00Z&accept=netcdf"
    )
    if vert is not None:
        url += f"&vertCoord={vert}"
    raw = await _fetch_ncss_bytes_with_retry(client, url, sem, retries=3)
    if not raw:
        return key, None
    ds = xr.open_dataset(io.BytesIO(raw), engine="scipy")
    da = ds[varname].load()
    if "level" in da.dims:
        da = da.isel(level=0, drop=True)
    return key, da


async def acquire_ncep_extended_year(year: int, year_df: pd.DataFrame) -> Optional[Path]:
    """
    Cache 1 year of extended NCEP R1 atmospheric predictors (core 850/500/SLP + 200hPa/700hPa/omega500).
    Reuses existing Phase 8 `env_cache/ncep_r1_<year>.parquet` core fields where already cached
    to minimize redundant PSL downloads!
    """
    NCEP_V9_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = NCEP_V9_CACHE_DIR / f"ncep_r1_ext_{year}.parquet"
    if out_path.exists() and out_path.stat().st_size > 1000:
        return out_path

    if year_df.empty:
        return None

    obs_utc = pd.to_datetime(year_df["observation_time"], utc=True)
    floored_hrs = (obs_utc.dt.hour // 6) * 6
    target_naive = obs_utc.dt.tz_convert(None).dt.floor("D") + pd.to_timedelta(floored_hrs, unit="h")
    lags_h = ((obs_utc.dt.tz_convert(None) - target_naive).dt.total_seconds() / 3600.0).astype(np.float32)

    lats = year_df["latitude"].to_numpy(dtype=np.float64)
    lons_360 = np.mod(year_df["longitude"].to_numpy(dtype=np.float64), 360.0)
    t_arr = target_naive.to_numpy()

    p8_existing = NCEP_P8_CACHE_DIR / f"ncep_r1_{year}.parquet"
    base_df: Optional[pd.DataFrame] = None
    if p8_existing.exists():
        p8_df = pd.read_parquet(p8_existing)
        if (
            len(p8_df) == len(year_df)
            and np.array_equal(p8_df["storm_id"].to_numpy(), year_df["storm_id"].to_numpy())
            and np.array_equal(p8_df["observation_time"].to_numpy(), year_df["observation_time"].to_numpy())
        ):
            base_df = p8_df.copy()

    vars_to_fetch = list(UPPER_VARS_NCEP)
    if base_df is None:
        vars_to_fetch = list(CORE_VARS_NCEP) + vars_to_fetch

    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=180.0, follow_redirects=True) as client:
        res = await asyncio.gather(
            *[_fetch_ncep_var(client, sem, year, k, sp, vn, lv) for k, sp, vn, lv in vars_to_fetch]
        )
    grids = {k: da for k, da in res if da is not None}

    if base_df is None:
        base_df = pd.DataFrame(
            {
                "storm_id": year_df["storm_id"].to_numpy(),
                "observation_time": year_df["observation_time"].to_numpy(),
                "calendar_year": year,
                "env_valid_time_utc": pd.to_datetime(target_naive).dt.tz_localize("UTC").dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "env_time_lag_hours": lags_h,
                "env_source": "NOAA_PSL_NCEP_R1_6H_EXT",
                "env_interp_method": "bilinear_floored_6h",
            }
        )
        slp_pa = _vectorized_bilinear_sample(grids.get("slp"), lats, lons_360, t_arr)
        base_df["environmental_mslp_hpa"] = np.where(np.isnan(slp_pa), np.nan, slp_pa / 100.0).astype(np.float32)
        u850 = _vectorized_bilinear_sample(grids.get("u850"), lats, lons_360, t_arr)
        v850 = _vectorized_bilinear_sample(grids.get("v850"), lats, lons_360, t_arr)
        u500 = _vectorized_bilinear_sample(grids.get("u500"), lats, lons_360, t_arr)
        v500 = _vectorized_bilinear_sample(grids.get("v500"), lats, lons_360, t_arr)
        z850 = _vectorized_bilinear_sample(grids.get("z850"), lats, lons_360, t_arr)
        z500 = _vectorized_bilinear_sample(grids.get("z500"), lats, lons_360, t_arr)
        t850_k = _vectorized_bilinear_sample(grids.get("t850"), lats, lons_360, t_arr)
        rh850 = _vectorized_bilinear_sample(grids.get("rh850"), lats, lons_360, t_arr)
        vort_grid = compute_relative_vorticity_grid(grids["u850"], grids["v850"]) if ("u850" in grids and "v850" in grids) else None
        vort850 = _vectorized_bilinear_sample(vort_grid, lats, lons_360, t_arr)

        base_df["u850_ms"] = u850
        base_df["v850_ms"] = v850
        base_df["u500_ms"] = u500
        base_df["v500_ms"] = v500
        base_df["z850_m"] = z850
        base_df["z500_m"] = z500
        base_df["t850_c"] = np.where(np.isnan(t850_k), np.nan, t850_k - 273.15).astype(np.float32)
        base_df["rh850_pct"] = np.clip(rh850, 0.0, 100.0).astype(np.float32)
        base_df["vorticity850_s1"] = vort850
        base_df["vertical_wind_shear_kts"] = (np.hypot(u500 - u850, v500 - v850) * 1.943844).astype(np.float32)

    u200 = _vectorized_bilinear_sample(grids.get("u200"), lats, lons_360, t_arr)
    v200 = _vectorized_bilinear_sample(grids.get("v200"), lats, lons_360, t_arr)
    z200 = _vectorized_bilinear_sample(grids.get("z200"), lats, lons_360, t_arr)
    omega500 = _vectorized_bilinear_sample(grids.get("omega500"), lats, lons_360, t_arr)
    rh700 = _vectorized_bilinear_sample(grids.get("rh700"), lats, lons_360, t_arr)

    u850_c = base_df["u850_ms"].to_numpy(dtype=np.float32)
    v850_c = base_df["v850_ms"].to_numpy(dtype=np.float32)
    u500_c = base_df["u500_ms"].to_numpy(dtype=np.float32)
    v500_c = base_df["v500_ms"].to_numpy(dtype=np.float32)

    base_df["u200_ms"] = u200
    base_df["v200_ms"] = v200
    base_df["z200_m"] = z200
    base_df["omega500_pas"] = omega500
    base_df["rh700_pct"] = np.clip(rh700, 0.0, 100.0).astype(np.float32)
    base_df["deep_shear_200_850_kts"] = (np.hypot(u200 - u850_c, v200 - v850_c) * 1.943844).astype(np.float32)
    base_df["deep_steering_3lvl_u_ms"] = (0.25 * u850_c + 0.50 * u500_c + 0.25 * u200).astype(np.float32)
    base_df["deep_steering_3lvl_v_ms"] = (0.25 * v850_c + 0.50 * v500_c + 0.25 * v200).astype(np.float32)

    tmp_p = out_path.with_suffix(".parquet.tmp")
    base_df.to_parquet(tmp_p, index=False)
    tmp_p.replace(out_path)
    logger.info("Cached NCEP extended %d: %d rows -> %s", year, len(base_df), out_path.name)
    return out_path


def _vectorized_oisst_sample_daily(
    da: Optional[xr.DataArray],
    lats: np.ndarray,
    lons_360: np.ndarray,
    lagged_day_naive: np.ndarray,
) -> np.ndarray:
    """Bilinear sample OISST grid strictly matching floored lagged day (zero future peeking)."""
    if da is not None and "lon" in da.coords:
        raw_lons = da["lon"].to_numpy().astype(np.float64)
        if len(raw_lons) > 0 and float(raw_lons.min()) >= 359.5:
            da = da.assign_coords(lon=raw_lons - 360.0)
        g_lons = da["lon"].to_numpy().astype(np.float64)
        if len(g_lons) > 1 and g_lons[0] > 0.0 and g_lons[-1] < 360.0:
            first_slice = da.isel(lon=0).expand_dims(lon=[float(g_lons[0]) + 360.0])
            last_slice = da.isel(lon=-1).expand_dims(lon=[float(g_lons[-1]) - 360.0])
            da = xr.concat([last_slice, da, first_slice], dim="lon")
    return _vectorized_bilinear_sample(da, lats, lons_360, lagged_day_naive)


async def acquire_oisst_year(year: int, year_df: pd.DataFrame) -> Optional[Path]:
    """
    Acquire NOAA OISST v2.1 daily SST + Anomaly (`0.50 deg` via `horizStride=2` sub-sampling of `0.25 deg` PSL grid)
    for one calendar year in active quarterly spans, strictly lagged by -2 days relative to each observation timestamp.
    Extracts center SST, anomaly, +-2 deg ambient mean SST, and SST spatial gradient (degC / 100km).
    """
    OISST_V9_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OISST_V9_CACHE_DIR / f"oisst_v21_{year}.parquet"
    if out_path.exists() and out_path.stat().st_size > 1000:
        return out_path
    if year_df.empty:
        return None

    obs_utc = pd.to_datetime(year_df["observation_time"], utc=True)
    # Apply strict -2 day latency lag (daily analysis for day D is published ~D+1/D+2)
    lagged_day = (obs_utc.dt.tz_convert(None).dt.floor("D") - pd.Timedelta(days=2))
    lats = year_df["latitude"].to_numpy(dtype=np.float64)
    lons_360 = np.mod(year_df["longitude"].to_numpy(dtype=np.float64), 360.0)
    t_arr = lagged_day.to_numpy()

    quarters = [
        ("P1", pd.Timestamp(f"{year}-01-01"), pd.Timestamp(f"{year}-02-14")),
        ("P2", pd.Timestamp(f"{year}-02-15"), pd.Timestamp(f"{year}-03-31")),
        ("P3", pd.Timestamp(f"{year}-04-01"), pd.Timestamp(f"{year}-05-15")),
        ("P4", pd.Timestamp(f"{year}-05-16"), pd.Timestamp(f"{year}-06-30")),
        ("P5", pd.Timestamp(f"{year}-07-01"), pd.Timestamp(f"{year}-08-15")),
        ("P6", pd.Timestamp(f"{year}-08-16"), pd.Timestamp(f"{year}-09-30")),
        ("P7", pd.Timestamp(f"{year}-10-01"), pd.Timestamp(f"{year}-11-15")),
        ("P8", pd.Timestamp(f"{year}-11-16"), pd.Timestamp(f"{year}-12-31")),
    ]
    sem = asyncio.Semaphore(1)
    sst_das: List[xr.DataArray] = []
    anom_das: List[xr.DataArray] = []

    async with httpx.AsyncClient(timeout=180.0, follow_redirects=True) as client:
        for q_tag, q_start, q_end in quarters:
            in_q = lagged_day[(lagged_day >= q_start) & (lagged_day <= q_end)]
            if in_q.empty:
                continue
            d_min = in_q.min()
            d_max = in_q.max()
            # Ensure at least a 2-day span when single day exists so THREDDS NCSS always returns time dim cleanly
            if d_max <= d_min:
                d_max = min(q_end, d_min + pd.Timedelta(days=1))
                if d_max <= d_min:
                    d_min = max(q_start, d_min - pd.Timedelta(days=1))
            ts = f"{d_min.strftime('%Y-%m-%d')}T00:00:00Z"
            te = f"{d_max.strftime('%Y-%m-%d')}T00:00:00Z"
            u_sst = (
                f"{PSL_NCSS_BASE}/noaa.oisst.v2.highres/sst.day.mean.{year}.nc"
                f"?var=sst&north=40&south=-40&west=0&east=359.75&horizStride=2&time_start={ts}&time_end={te}&accept=netcdf"
            )
            u_anom = (
                f"{PSL_NCSS_BASE}/noaa.oisst.v2.highres/sst.day.anom.{year}.nc"
                f"?var=anom&north=40&south=-40&west=0&east=359.75&horizStride=2&time_start={ts}&time_end={te}&accept=netcdf"
            )
            r_s, r_a = await asyncio.gather(
                _fetch_ncss_bytes_with_retry(client, u_sst, sem, retries=3),
                _fetch_ncss_bytes_with_retry(client, u_anom, sem, retries=3),
            )
            if r_s:
                ds_s = xr.open_dataset(io.BytesIO(r_s), engine="scipy")
                sst_das.append(ds_s["sst"].load())
            if r_a:
                ds_a = xr.open_dataset(io.BytesIO(r_a), engine="scipy")
                anom_das.append(ds_a["anom"].load())

    if not sst_das:
        logger.warning("OISST v2.1 download returned empty for %d", year)
        return None

    sst_full = xr.concat(sst_das, dim="time").sortby("time")
    anom_full = xr.concat(anom_das, dim="time").sortby("time") if anom_das else None

    center_sst = _vectorized_oisst_sample_daily(sst_full, lats, lons_360, t_arr)
    center_anom = _vectorized_oisst_sample_daily(anom_full, lats, lons_360, t_arr) if anom_full is not None else np.full(len(lats), np.nan, dtype=np.float32)

    # Sample 4 surrounding +-2 deg ocean points for ambient SST & local horizontal SST gradient
    n_sst = _vectorized_oisst_sample_daily(sst_full, np.clip(lats + 2.0, -39.5, 39.5), lons_360, t_arr)
    s_sst = _vectorized_oisst_sample_daily(sst_full, np.clip(lats - 2.0, -39.5, 39.5), lons_360, t_arr)
    e_sst = _vectorized_oisst_sample_daily(sst_full, lats, np.mod(lons_360 + 2.0, 360.0), t_arr)
    w_sst = _vectorized_oisst_sample_daily(sst_full, lats, np.mod(lons_360 - 2.0, 360.0), t_arr)

    env_stack = np.vstack([n_sst, s_sst, e_sst, w_sst])
    with np.errstate(all="ignore"):
        env_mean = np.nanmean(env_stack, axis=0).astype(np.float32)
        dy_km = 4.0 * 111.19
        dx_km = np.maximum(80.0, 4.0 * 111.19 * np.cos(np.deg2rad(lats)))
        grad_c_100km = (np.hypot((e_sst - w_sst) / dx_km, (n_sst - s_sst) / dy_km) * 100.0).astype(np.float32)

    out_df = pd.DataFrame(
        {
            "storm_id": year_df["storm_id"].to_numpy(),
            "observation_time": year_df["observation_time"].to_numpy(),
            "oisst_year": year,
            "oisst_lagged_date": pd.to_datetime(lagged_day).dt.strftime("%Y-%m-%d"),
            "oisst_source": "NOAA_OISST_V2_1_050DEG_DAILY_STRIDE2",
            "oisst_sst_c": center_sst.astype(np.float32),
            "oisst_anom_c": center_anom.astype(np.float32),
            "oisst_env_mean_c": env_mean,
            "oisst_grad_c_100km": grad_c_100km,
        }
    )
    tmp_p = out_path.with_suffix(".parquet.tmp")
    out_df.to_parquet(tmp_p, index=False)
    tmp_p.replace(out_path)
    logger.info("Cached OISST v2.1 %d: %d rows (valid=%.1f%%) -> %s", year, len(out_df), float(out_df["oisst_sst_c"].notna().mean() * 100), out_path.name)
    return out_path


async def acquire_era5_research_sample(tracks_df: pd.DataFrame, max_storms: int = 120) -> Path:
    """
    Acquire real Copernicus ERA5 0.25 deg hourly surface variables (MSLP, 10m wind, precipitation,
    cloud cover, VPD) via Open-Meteo Archive API for a stratified cohort across all 6 major basins (2018-2025).
    Strictly flagged as offline retrospective research-only (`is_research_only=True`).
    """
    if ERA5_V9_SAMPLE_PARQUET.exists() and ERA5_V9_SAMPLE_PARQUET.stat().st_size > 1000:
        logger.info("Using cached ERA5 research sample: %s", ERA5_V9_SAMPLE_PARQUET.name)
        return ERA5_V9_SAMPLE_PARQUET

    sub = tracks_df[(tracks_df["season_year"] >= 2018) & (tracks_df["season_year"] <= 2025)].copy()
    sub["obs_dt"] = pd.to_datetime(sub["observation_time"], utc=True)

    # Pick stratified storm IDs balanced across major basins (max ~20 storms per basin, taking peak fix + genesis fix + midpoint)
    selected_rows: List[pd.Series] = []
    per_basin = max(5, max_storms // 6)
    for basin, bgrp in sub.groupby("basin"):
        if basin == "South Atlantic":
            continue
        storm_ids = bgrp["storm_id"].drop_duplicates().head(per_basin).tolist()
        for sid in storm_ids:
            s_rows = bgrp[bgrp["storm_id"] == sid].sort_values("obs_dt")
            idxs = sorted({0, len(s_rows) // 2, max(0, len(s_rows) - 1)})
            for i in idxs:
                selected_rows.append(s_rows.iloc[i])

    sample_df = pd.DataFrame(selected_rows).reset_index(drop=True)
    logger.info("Acquiring Open-Meteo ERA5 surface reanalysis for %d stratified fixes across %d storms...", len(sample_df), sample_df["storm_id"].nunique())

    sem = asyncio.Semaphore(4)
    era_records: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20.0) as client:
        async def _fetch_one(row: pd.Series) -> Optional[Dict[str, Any]]:
            dt_utc = row["obs_dt"]
            day_str = dt_utc.strftime("%Y-%m-%d")
            hr_target = dt_utc.strftime("%Y-%m-%dT%H:00")
            async with sem:
                try:
                    r = await client.get(
                        "https://archive-api.open-meteo.com/v1/archive",
                        params={
                            "latitude": round(float(row["latitude"]), 3),
                            "longitude": round(float(row["longitude"]), 3),
                            "start_date": day_str,
                            "end_date": day_str,
                            "hourly": "pressure_msl,wind_speed_10m,precipitation,cloud_cover,vapour_pressure_deficit",
                            "models": "era5",
                            "timezone": "UTC",
                        },
                    )
                    if r.status_code != 200:
                        return None
                    hdata = (r.json().get("hourly") or {})
                    times = hdata.get("time") or []
                    idx = times.index(hr_target) if hr_target in times else 0
                    return {
                        "storm_id": row["storm_id"],
                        "observation_time": row["observation_time"],
                        "era5_valid_time_utc": times[idx] if idx < len(times) else hr_target,
                        "era5_mslp_hpa": (hdata.get("pressure_msl") or [None])[idx],
                        "era5_wind10m_kmh": (hdata.get("wind_speed_10m") or [None])[idx],
                        "era5_precip_mm": (hdata.get("precipitation") or [None])[idx],
                        "era5_cloud_cover_pct": (hdata.get("cloud_cover") or [None])[idx],
                        "era5_vpd_kpa": (hdata.get("vapour_pressure_deficit") or [None])[idx],
                        "era5_source": "Copernicus_ERA5_OpenMeteo_025deg",
                        "is_research_only": True,
                    }
                except Exception:
                    return None

        batch = await asyncio.gather(*[_fetch_one(row) for _, row in sample_df.iterrows()])
        era_records = [b for b in batch if b is not None]

    out_df = pd.DataFrame(era_records)
    ERA5_V9_SAMPLE_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_parquet(ERA5_V9_SAMPLE_PARQUET, index=False)
    logger.info("Cached ERA5 research sample: %d/%d fixes succeeded -> %s", len(out_df), len(sample_df), ERA5_V9_SAMPLE_PARQUET.name)
    return ERA5_V9_SAMPLE_PARQUET


async def run_acquisition(
    ncep_start_year: int = 2000,
    ncep_end_year: int = 2026,
    oisst_start_year: int = 2016,
    oisst_end_year: int = 2026,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    v9_tracks_path = build_v9_tracks_with_provenance()
    tracks_df = pd.read_parquet(v9_tracks_path)
    tracks_df["obs_year"] = pd.to_datetime(tracks_df["observation_time"], utc=True).dt.year

    # 1. NCEP Extended Multi-Level (bounded 2-year concurrent batches, checkpoint-resumable)
    ncep_files: List[Dict[str, Any]] = []
    yr_sem = asyncio.Semaphore(2)

    async def _run_ncep_yr(y: int) -> Optional[Path]:
        async with yr_sem:
            return await acquire_ncep_extended_year(y, tracks_df[tracks_df["obs_year"] == y])

    ncep_paths = await asyncio.gather(*[_run_ncep_yr(yr) for yr in range(ncep_start_year, ncep_end_year + 1)])
    for yr, p in zip(range(ncep_start_year, ncep_end_year + 1), ncep_paths):
        if p and p.exists():
            ncep_files.append({
                "year": yr,
                "path": str(p),
                "bytes": int(p.stat().st_size),
                "sha256": _sha256_file(p),
            })

    # 2. NOAA OISST v2.1 Daily (sequential years, quarterly active spans with horizStride=2)
    oisst_files: List[Dict[str, Any]] = []
    oi_sem = asyncio.Semaphore(1)

    async def _run_oisst_yr(y: int) -> Optional[Path]:
        async with oi_sem:
            return await acquire_oisst_year(y, tracks_df[tracks_df["obs_year"] == y])

    oisst_paths = await asyncio.gather(*[_run_oisst_yr(yr) for yr in range(oisst_start_year, oisst_end_year + 1)])
    for yr, p in zip(range(oisst_start_year, oisst_end_year + 1), oisst_paths):
        if p and p.exists():
            oisst_files.append({
                "year": yr,
                "path": str(p),
                "bytes": int(p.stat().st_size),
                "sha256": _sha256_file(p),
            })

    # 3. Open-Meteo Copernicus ERA5 Surface Hourly Research Sample (stratified 2018-2025)
    era_path = await acquire_era5_research_sample(tracks_df, max_storms=120)

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.perf_counter() - t0, 2),
        "sources": {
            "ibtracs_v04r01": {
                "url": "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.ALL.list.v04r01.csv",
                "local_path": str(RAW_IBTRACS_CSV),
                "bytes": int(RAW_IBTRACS_CSV.stat().st_size) if RAW_IBTRACS_CSV.exists() else 0,
                "sha256": _sha256_file(RAW_IBTRACS_CSV) if RAW_IBTRACS_CSV.exists() else None,
            },
            "hurdat2_atlantic": {
                "url": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-1851-2024-040425.txt",
                "local_path": str(RAW_HURDAT_ATL),
                "bytes": int(RAW_HURDAT_ATL.stat().st_size) if RAW_HURDAT_ATL.exists() else 0,
                "sha256": _sha256_file(RAW_HURDAT_ATL) if RAW_HURDAT_ATL.exists() else None,
            },
            "hurdat2_nepac": {
                "url": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-nepac-1949-2024-031725.txt",
                "local_path": str(RAW_HURDAT_EPAC),
                "bytes": int(RAW_HURDAT_EPAC.stat().st_size) if RAW_HURDAT_EPAC.exists() else 0,
                "sha256": _sha256_file(RAW_HURDAT_EPAC) if RAW_HURDAT_EPAC.exists() else None,
            },
            "ncep_r1_extended_multi_level": {
                "url": f"{PSL_NCSS_BASE}/ncep.reanalysis/",
                "years": f"{ncep_start_year}-{ncep_end_year}",
                "files_cached": len(ncep_files),
                "total_mb": round(sum(f["bytes"] for f in ncep_files) / 1048576, 2),
                "files": ncep_files,
            },
            "noaa_oisst_v2_1_daily": {
                "url": f"{PSL_NCSS_BASE}/noaa.oisst.v2.highres/",
                "years": f"{oisst_start_year}-{oisst_end_year}",
                "grid_resolution_deg": 0.5,
                "horiz_stride": 2,
                "latency_lag_days": 2,
                "files_cached": len(oisst_files),
                "total_mb": round(sum(f["bytes"] for f in oisst_files) / 1048576, 2),
                "files": oisst_files,
            },
            "era5_surface_open_meteo_sample": {
                "url": "https://archive-api.open-meteo.com/v1/archive?models=era5",
                "research_only": True,
                "local_path": str(era_path),
                "bytes": int(era_path.stat().st_size) if era_path.exists() else 0,
                "sha256": _sha256_file(era_path) if era_path.exists() else None,
            },
        },
        "external_limitations": {
            "copernicus_cds_pressure_levels": "Blocked on host: ~/.cdsapirc and cdsapi client absent; compensated using PSL NCEP R1 850/700/500/200 hPa (2000-2026) and Open-Meteo ERA5 surface archive.",
            "nasa_gpm_imerg_final": "Requires NASA Earthdata URS login (~/.netrc absent, HTTP 302 auth redirect verified); Open-Meteo ERA5 hourly precipitation included in research-only cohort.",
            "noaa_gridsat_b1": "AWS S3 HTTP 200 / HDF5 byte signature verified (34.07 MB/file); NCEI THREDDS subsetting timed out and h5py/netCDF4 C-extension absent under Windows App Control policy.",
        },
    }
    MANIFEST_JSON.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ncep-start", type=int, default=2000)
    parser.add_argument("--ncep-end", type=int, default=2026)
    parser.add_argument("--oisst-start", type=int, default=2016)
    parser.add_argument("--oisst-end", type=int, default=2026)
    args = parser.parse_args()
    rep = asyncio.run(run_acquisition(args.ncep_start, args.ncep_end, args.oisst_start, args.oisst_end))
    print(json.dumps({k: v for k, v in rep.items() if k != "sources"}, indent=2))
    print("Manifest saved:", MANIFEST_JSON)
