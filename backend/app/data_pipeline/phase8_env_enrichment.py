"""
GSD Phase 8.2 — Historical Environmental Data Enrichment Pipeline.

Acquires genuine historical atmospheric and oceanic reanalysis grids with strict anti-leakage guarantees:
1. NOAA PSL NCEP/NCAR Reanalysis 1 (6-hourly 00/06/12/18 UTC, 2.5° x 2.5°, via THREDDS NCSS NetCDF-3):
   - slp -> environmental_mslp_hpa (hPa = Pa / 100.0)
   - uwnd / vwnd at 850 hPa -> u850_ms, v850_ms (m/s) + finite-difference vorticity850_s1 (s^-1)
   - uwnd / vwnd at 500 hPa -> u500_ms, v500_ms (m/s) + vertical_wind_shear_kts (|V500 - V850| * 1.94384)
   - hgt at 850 hPa & 500 hPa -> z850_m, z500_m (m)
   - air at 850 hPa -> t850_c (°C = K - 273.15)
   - rhum at 850 hPa -> rh850_pct (%)
2. NOAA ERSST v5 (monthly 2.0° x 2.0°, via THREDDS NCSS NetCDF-3):
   - sst -> sst_c (°C), strictly lagged to the prior completed calendar month so future days within the
     observation month never leak into t0.

All interpolated environmental matches are cached per year in compact Parquet checkpoints under
backend/data/processed/ml/env_cache/ and consolidated into phase8_env_observations.parquet.
Never fabricates atmospheric values; missing cells remain NaN.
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase8_env")

RAW_ENV_DIR = BACKEND_DIR / "data" / "raw" / "environmental"
ENV_CACHE_DIR = BACKEND_DIR / "data" / "processed" / "ml" / "env_cache"
TRACKS_6H_PARQUET = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks" / "global_tracks_6h.parquet"
ENV_OBS_PARQUET = BACKEND_DIR / "data" / "processed" / "ml" / "phase8_env_observations.parquet"
REPORTS_P8_DIR = BACKEND_DIR / "data" / "reports" / "phase8"
ENV_MANIFEST_JSON = REPORTS_P8_DIR / "phase8_env_manifest.json"
ERSST_LOCAL_PATH = RAW_ENV_DIR / "ersst_v5_1998_2026.nc"

PSL_NCSS_BASE = "https://psl.noaa.gov/thredds/ncss/grid/Datasets"
EARTH_RADIUS_M = 6_371_008.8

# (field_key, ncep_nc_subpath, nc_var_name, pressure_level_hpa_or_None)
NCEP_VARIABLES: List[Tuple[str, str, str, Optional[int]]] = [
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


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _pad_cyclic_lon(da: xr.DataArray) -> xr.DataArray:
    """Append lon=360.0 slice copied from lon=0.0 so bilinear interpolation wraps cleanly across 357.5°–360°."""
    if "lon" not in da.coords:
        return da
    lons = da["lon"].to_numpy()
    if len(lons) > 0 and float(lons[-1]) < 360.0 and float(lons[0]) == 0.0:
        first_slice = da.isel(lon=0).expand_dims(lon=[360.0])
        return xr.concat([da, first_slice], dim="lon")
    return da


def compute_relative_vorticity_grid(u850: xr.DataArray, v850: xr.DataArray) -> xr.DataArray:
    """
    Compute 850 hPa relative vorticity zeta = dv/dx - du/dy (s^-1) using spherical central differences
    with cyclic longitude wrapping and latitude cosine scaling clamped away from exact poles.
    """
    lats_deg = u850["lat"].to_numpy().astype(np.float64)
    lons_deg = u850["lon"].to_numpy().astype(np.float64)
    dlat_rad = np.radians(np.abs(np.gradient(lats_deg)))
    dlon_rad = np.radians(np.abs(np.gradient(lons_deg)))
    cos_lat = np.clip(np.cos(np.radians(lats_deg)), 0.15, 1.0)

    u_vals = u850.to_numpy().astype(np.float64)
    v_vals = v850.to_numpy().astype(np.float64)
    if u_vals.ndim == 4:
        # Squeeze singleton level dimension if present
        u_vals = u_vals[:, 0, :, :]
        v_vals = v_vals[:, 0, :, :]

    # Cyclic central difference in longitude (axis=-1), standard gradient in latitude (axis=-2)
    dv_dlon = (np.roll(v_vals, -1, axis=-1) - np.roll(v_vals, 1, axis=-1)) / (2.0 * dlon_rad[None, None, :])
    du_dlat = np.gradient(u_vals, axis=-2) / dlat_rad[None, :, None]
    # Note: NCEP latitudes decrease from +60 to -60, preserve sign of latitude direction
    if len(lats_deg) >= 2 and lats_deg[1] < lats_deg[0]:
        du_dlat = -du_dlat

    dx = EARTH_RADIUS_M * cos_lat[None, :, None]
    dy = EARTH_RADIUS_M
    zeta = (dv_dlon / dx) - (du_dlat / dy)
    coords = {"time": u850["time"], "lat": u850["lat"], "lon": u850["lon"]}
    return xr.DataArray(zeta.astype(np.float32), coords=coords, dims=("time", "lat", "lon"))


def compute_non_leaking_env_times(obs_times_utc: pd.Series) -> Tuple[pd.Series, np.ndarray]:
    """
    Floor each observation timestamp backward to the latest 6-hourly synoptic reanalysis grid <= obs_time.
    Guarantees zero future atmospheric leakage (lag_hours >= 0.0).
    """
    dt = pd.to_datetime(obs_times_utc, utc=True)
    floored = dt.dt.floor("6h")
    lag_hours = ((dt - floored).dt.total_seconds() / 3600.0).to_numpy(dtype=np.float32)
    return floored, lag_hours


def compute_non_leaking_sst_month_starts(obs_times_utc: pd.Series) -> pd.Series:
    """
    Map each observation timestamp to the PREVIOUS completed calendar month start (YYYY-MM-01 UTC)
    so monthly mean ERSST values never incorporate days after obs_time.
    """
    dt = pd.to_datetime(obs_times_utc, utc=True).dt.tz_localize(None)
    first_of_month = dt.dt.to_period("M").dt.to_timestamp(how="start")
    prev_month_start = (first_of_month - pd.Timedelta(days=1)).dt.to_period("M").dt.to_timestamp(how="start")
    return prev_month_start.dt.tz_localize("UTC")


async def _fetch_ncss_bytes_with_retry(
    client: httpx.AsyncClient,
    url: str,
    semaphore: asyncio.Semaphore,
    retries: int = 3,
) -> Optional[bytes]:
    for attempt in range(1, retries + 1):
        async with semaphore:
            try:
                resp = await client.get(url, timeout=120.0)
                if resp.status_code == 200 and resp.content[:3] == b"CDF":
                    return resp.content
                logger.warning("PSL NCSS status=%s attempt=%d/%d url=%s", resp.status_code, attempt, retries, url)
            except Exception as exc:
                logger.warning("PSL NCSS error attempt=%d/%d url=%s: %s", attempt, retries, url, exc)
        await asyncio.sleep(min(4.0, 1.0 * attempt))
    return None


async def ensure_ersst_archive(
    start_year: int = 1998,
    end_year: int = 2026,
    target_path: Path = ERSST_LOCAL_PATH,
) -> Optional[Path]:
    """Download and locally cache NOAA ERSST v5 NetCDF-3 subset cleanly."""
    RAW_ENV_DIR.mkdir(parents=True, exist_ok=True)
    if target_path.exists() and target_path.stat().st_size > 5_000_000:
        with open(target_path, "rb") as f:
            if f.read(3) == b"CDF":
                logger.info("Using cached ERSST v5 archive: %s (%.2f MB)", target_path.name, target_path.stat().st_size / 1048576)
                return target_path

    url = (
        f"{PSL_NCSS_BASE}/noaa.ersst.v5/sst.mnmean.nc"
        f"?var=sst&north=60&west=0&east=358&south=-60"
        f"&time_start={start_year}-01-01T00:00:00Z&time_end={end_year}-12-01T00:00:00Z&accept=netcdf"
    )
    logger.info("Downloading ERSST v5 NetCDF-3 (%d–%d)...", start_year, end_year)
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        raw = await _fetch_ncss_bytes_with_retry(client, url, asyncio.Semaphore(1), retries=3)
    if not raw:
        logger.error("Failed acquiring ERSST v5 NetCDF-3 subset.")
        return None
    tmp = target_path.with_suffix(".nc.tmp")
    tmp.write_bytes(raw)
    tmp.replace(target_path)
    logger.info("Cached ERSST v5: %s (%.2f MB)", target_path.name, target_path.stat().st_size / 1048576)
    return target_path


async def _acquire_year_ncep_grids(year: int, max_concurrency: int = 4) -> Dict[str, xr.DataArray]:
    """Fetch all NCEP Reanalysis 1 variables for one calendar year into in-memory DataArrays."""
    sem = asyncio.Semaphore(max_concurrency)
    time_start = f"{year}-01-01T00:00:00Z"
    time_end = f"{year}-12-31T18:00:00Z"

    async def _get_var(key: str, subpath: str, varname: str, vert: Optional[int]) -> Tuple[str, Optional[xr.DataArray]]:
        url = (
            f"{PSL_NCSS_BASE}/ncep.reanalysis/{subpath}.{year}.nc"
            f"?var={varname}&north=60&west=0&east=357.5&south=-60"
            f"&time_start={time_start}&time_end={time_end}&accept=netcdf"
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

    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
        results = await asyncio.gather(*[_get_var(k, sp, vn, lv) for k, sp, vn, lv in NCEP_VARIABLES])

    grids: Dict[str, xr.DataArray] = {}
    for k, da in results:
        if da is not None:
            grids[k] = da
    return grids


def _vectorized_bilinear_sample(
    da: Optional[xr.DataArray],
    lats: np.ndarray,
    lons_360: np.ndarray,
    target_times_naive: np.ndarray,
) -> np.ndarray:
    """Fast O(N) vectorized bilinear spatial interpolation at exact floored time index (zero future peeking)."""
    n_obs = len(lats)
    out = np.full(n_obs, np.nan, dtype=np.float32)
    if da is None or n_obs == 0:
        return out

    padded = _pad_cyclic_lon(da)
    grid_vals = padded.to_numpy().astype(np.float64)
    grid_times = pd.to_datetime(padded["time"].to_numpy()).to_numpy().astype("datetime64[s]")
    target_secs = pd.to_datetime(target_times_naive).to_numpy().astype("datetime64[s]")
    grid_lats = padded["lat"].to_numpy().astype(np.float64)
    grid_lons = padded["lon"].to_numpy().astype(np.float64)

    # Sort latitude ascending if descending (e.g., NCEP +60 -> -60)
    if len(grid_lats) > 1 and grid_lats[1] < grid_lats[0]:
        grid_lats = grid_lats[::-1]
        grid_vals = grid_vals[:, ::-1, :]

    # Exact or floored time lookup: require exact match or prior timestamp <= target
    t_idx = np.searchsorted(grid_times, target_secs, side="right") - 1
    in_bounds = (
        (t_idx >= 0)
        & (t_idx < len(grid_times))
        & (lats >= grid_lats[0])
        & (lats <= grid_lats[-1])
        & (lons_360 >= grid_lons[0])
        & (lons_360 <= grid_lons[-1])
    )
    if not np.any(in_bounds):
        return out

    idx = np.where(in_bounds)[0]
    ti = t_idx[idx]
    la = lats[idx]
    lo = lons_360[idx]

    y0 = np.clip(np.searchsorted(grid_lats, la, side="right") - 1, 0, len(grid_lats) - 2)
    x0 = np.clip(np.searchsorted(grid_lons, lo, side="right") - 1, 0, len(grid_lons) - 2)
    y1 = y0 + 1
    x1 = x0 + 1

    wy = (la - grid_lats[y0]) / np.maximum(1e-9, grid_lats[y1] - grid_lats[y0])
    wx = (lo - grid_lons[x0]) / np.maximum(1e-9, grid_lons[x1] - grid_lons[x0])

    v00 = grid_vals[ti, y0, x0]
    v01 = grid_vals[ti, y0, x1]
    v10 = grid_vals[ti, y1, x0]
    v11 = grid_vals[ti, y1, x1]

    sampled = (
        (1.0 - wy) * (1.0 - wx) * v00
        + (1.0 - wy) * wx * v01
        + wy * (1.0 - wx) * v10
        + wy * wx * v11
    )
    out[idx] = sampled.astype(np.float32)
    return out


def interpolate_ncep_for_year(df_year: pd.DataFrame, grids: Dict[str, xr.DataArray]) -> pd.DataFrame:
    """
    Bilinearly interpolate NCEP 6-hourly reanalysis grids onto cyclone positions at floored synoptic UTC time.
    Uses NaN when out of grid range or missing (never fabricates constants).
    """
    out = pd.DataFrame({
        "storm_id": df_year["storm_id"].values,
        "observation_time": df_year["observation_time"].values,
        "calendar_year": df_year["calendar_year"].values,
    })

    floored_dt, lag_hrs = compute_non_leaking_env_times(df_year["observation_time"])
    out["env_valid_time_utc"] = floored_dt.dt.strftime("%Y-%m-%dT%H:%M:%S+00:00").values
    out["env_time_lag_hours"] = lag_hrs
    out["env_source"] = "NOAA_PSL_NCEP_R1_6H"
    out["env_interp_method"] = "bilinear_spatial_floor6h"

    lats = df_year["latitude"].to_numpy(dtype=np.float64)
    lons_360 = np.mod(df_year["longitude"].to_numpy(dtype=np.float64), 360.0)
    times_naive = pd.to_datetime(floored_dt).dt.tz_localize(None).to_numpy()

    def _interp_var(da: Optional[xr.DataArray]) -> np.ndarray:
        return _vectorized_bilinear_sample(da, lats, lons_360, times_naive)

    slp_pa = _interp_var(grids.get("slp"))
    out["environmental_mslp_hpa"] = np.round(slp_pa / 100.0, 2)
    out["u850_ms"] = np.round(_interp_var(grids.get("u850")), 3)
    out["v850_ms"] = np.round(_interp_var(grids.get("v850")), 3)
    out["u500_ms"] = np.round(_interp_var(grids.get("u500")), 3)
    out["v500_ms"] = np.round(_interp_var(grids.get("v500")), 3)
    out["z850_m"] = np.round(_interp_var(grids.get("z850")), 1)
    out["z500_m"] = np.round(_interp_var(grids.get("z500")), 1)
    t850_k = _interp_var(grids.get("t850"))
    out["t850_c"] = np.round(t850_k - 273.15, 2)
    rh850 = _interp_var(grids.get("rh850"))
    out["rh850_pct"] = np.round(np.clip(rh850, 0.0, 100.0), 1)

    if "u850" in grids and "v850" in grids:
        vort_grid = compute_relative_vorticity_grid(grids["u850"], grids["v850"])
        out["vorticity850_s1"] = _interp_var(vort_grid)
    else:
        out["vorticity850_s1"] = np.nan

    du = out["u500_ms"].to_numpy(dtype=np.float32) - out["u850_ms"].to_numpy(dtype=np.float32)
    dv = out["v500_ms"].to_numpy(dtype=np.float32) - out["v850_ms"].to_numpy(dtype=np.float32)
    shear_kts = np.sqrt(du ** 2 + dv ** 2) * 1.94384449
    out["vertical_wind_shear_kts"] = np.round(shear_kts, 2)
    return out


def interpolate_ersst_for_df(df: pd.DataFrame, ersst_path: Optional[Path]) -> pd.DataFrame:
    """
    Bilinearly interpolate monthly ERSST v5 onto cyclone coordinates using the strictly prior completed month
    so future days in the observation month never leak into t0. Preserves NaN over land.
    """
    res = pd.DataFrame({
        "storm_id": df["storm_id"].values,
        "observation_time": df["observation_time"].values,
        "sst_c": np.full(len(df), np.nan, dtype=np.float32),
        "sst_valid_month_utc": [None] * len(df),
        "sst_source": [None] * len(df),
    })
    if not ersst_path or not ersst_path.exists() or len(df) == 0:
        return res

    ds = xr.open_dataset(ersst_path, engine="scipy")
    da_sst = ds["sst"].load()
    prev_month = compute_non_leaking_sst_month_starts(df["observation_time"])
    times_naive = prev_month.dt.tz_localize(None).to_numpy()
    lats = df["latitude"].to_numpy(dtype=np.float64)
    lons_360 = np.mod(df["longitude"].to_numpy(dtype=np.float64), 360.0)

    sampled = _vectorized_bilinear_sample(da_sst, lats, lons_360, times_naive)
    valid = ~np.isnan(sampled)
    res.loc[valid, "sst_c"] = np.round(sampled[valid], 2)
    res.loc[valid, "sst_valid_month_utc"] = prev_month[valid].dt.strftime("%Y-%m-%dT%H:%M:%S+00:00").values
    res.loc[valid, "sst_source"] = "NOAA_ERSST_V5_LAGGED_1M"
    ds.close()
    return res


async def run_environmental_enrichment(
    start_year: int = 2008,
    end_year: int = 2026,
    sst_start_year: int = 1998,
    max_concurrency: int = 4,
    year_concurrency: int = 2,
) -> Dict[str, Any]:
    """Acquire & cache NCEP Reanalysis 1 (2008-2026) and ERSST v5 (1998-2026) for 6-hourly tracks."""
    t0 = time.time()
    ENV_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_P8_DIR.mkdir(parents=True, exist_ok=True)

    df6 = pd.read_parquet(TRACKS_6H_PARQUET)
    dt_col = pd.to_datetime(df6["observation_time"], utc=True)
    df6["calendar_year"] = dt_col.dt.year

    # 1. Acquire & match ERSST v5 for >= sst_start_year through 2026
    ersst_path = await ensure_ersst_archive(start_year=sst_start_year, end_year=max(2026, end_year))
    sst_df_mask = (df6["calendar_year"] >= sst_start_year) & (df6["calendar_year"] <= max(2026, end_year))
    sst_matched = interpolate_ersst_for_df(df6.loc[sst_df_mask].reset_index(drop=True), ersst_path)

    # 2. Acquire & cache NCEP Reanalysis 1 per calendar year with bounded year concurrency
    yearly_frames: List[pd.DataFrame] = []
    year_stats: Dict[int, Any] = {}
    yr_sem = asyncio.Semaphore(max(1, year_concurrency))

    async def _process_year(yr: int) -> Tuple[int, Optional[pd.DataFrame], Optional[Dict[str, Any]]]:
        cache_file = ENV_CACHE_DIR / f"ncep_r1_{yr}.parquet"
        df_yr = df6.loc[df6["calendar_year"] == yr].reset_index(drop=True)
        if len(df_yr) == 0:
            return yr, None, None
        if cache_file.exists() and cache_file.stat().st_size > 1000:
            cached = pd.read_parquet(cache_file)
            if len(cached) == len(df_yr):
                logger.info("Loaded cached NCEP R1 %d (%d obs)", yr, len(cached))
                return yr, cached, {"rows": len(cached), "cached": True, "mslp_valid_pct": round(float(cached["environmental_mslp_hpa"].notna().mean() * 100), 1)}
        async with yr_sem:
            logger.info("Fetching NCEP R1 grids for %d (%d 6-hourly observations)...", yr, len(df_yr))
            grids = await _acquire_year_ncep_grids(yr, max_concurrency=max_concurrency)
            interp_df = interpolate_ncep_for_year(df_yr, grids)
            interp_df.to_parquet(cache_file, index=False)
            logger.info("Cached NCEP R1 %d (%d obs, %d vars)", yr, len(interp_df), len(grids))
            return yr, interp_df, {
                "rows": len(interp_df),
                "cached": False,
                "vars_acquired": sorted(grids.keys()),
                "mslp_valid_pct": round(float(interp_df["environmental_mslp_hpa"].notna().mean() * 100), 1),
            }

    year_results = await asyncio.gather(*[_process_year(yr) for yr in range(start_year, end_year + 1)])
    for yr, frame, st in year_results:
        if frame is not None:
            yearly_frames.append(frame)
        if st is not None:
            year_stats[yr] = st

    ncep_all = pd.concat(yearly_frames, ignore_index=True) if yearly_frames else pd.DataFrame()
    if len(ncep_all) > 0:
        merged = pd.merge(
            sst_matched,
            ncep_all,
            on=["storm_id", "observation_time"],
            how="outer",
        )
    else:
        merged = sst_matched

    merged = merged.drop_duplicates(subset=["storm_id", "observation_time"]).reset_index(drop=True)
    merged.to_parquet(ENV_OBS_PARQUET, index=False)

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.time() - t0, 2),
        "ncep_year_range": {"min": start_year, "max": end_year},
        "ersst_year_range": {"min": sst_start_year, "max": end_year},
        "total_env_matched_observations": int(len(merged)),
        "ersst_file": str(ersst_path) if ersst_path else None,
        "ersst_sha256": _sha256_file(ersst_path) if ersst_path and ersst_path.exists() else None,
        "output_parquet": str(ENV_OBS_PARQUET),
        "output_sha256": _sha256_file(ENV_OBS_PARQUET),
        "coverage_pct": {
            col: round(float(merged[col].notna().mean() * 100), 2)
            for col in (
                "environmental_mslp_hpa",
                "u850_ms",
                "v850_ms",
                "u500_ms",
                "v500_ms",
                "z850_m",
                "z500_m",
                "t850_c",
                "rh850_pct",
                "vorticity850_s1",
                "vertical_wind_shear_kts",
                "sst_c",
            )
            if col in merged.columns
        },
        "year_stats": year_stats,
    }
    with open(ENV_MANIFEST_JSON, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    logger.info("Phase 8 environmental enrichment completed in %.1fs: %d matched obs", manifest["duration_sec"], len(merged))
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Acquire Phase 8 historical environmental predictors.")
    parser.add_argument("--start-year", type=int, default=2008)
    parser.add_argument("--end-year", type=int, default=2026)
    parser.add_argument("--sst-start-year", type=int, default=1998)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--year-concurrency", type=int, default=2)
    args = parser.parse_args()
    asyncio.run(run_environmental_enrichment(args.start_year, args.end_year, args.sst_start_year, args.concurrency, args.year_concurrency))
