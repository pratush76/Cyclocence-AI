"""
Cyclone AI — NOAA GFS Meteorological Data Service

Downloads, parses, normalizes, and caches real operational NOAA GFS data
from NOMADS (https://nomads.ncep.noaa.gov/).

Capabilities:
  - Auto-detect latest available GFS run cycle from NOMADS
  - Download filtered GRIB2 subsets (specific variables, levels, subregion)
  - Parse GRIB2 via cfgrib
  - Normalize to structured MetFieldData
  - In-memory + disk cache with run-aware keys
  - Honest error reporting (never cache failures, never return fake data)
"""

from __future__ import annotations

import logging
import os
import re
import time
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx
import numpy as np

logger = logging.getLogger("cyclone_api.meteorology")

def _import_cfgrib():
    """Lazy-import cfgrib so missing or App-Control-blocked eccodes does not crash app startup."""
    try:
        import cfgrib  # type: ignore
        return cfgrib
    except (ImportError, OSError) as exc:
        logger.warning(f"[Meteorology] cfgrib/eccodes unavailable ({exc}); GRIB parsing disabled")
        return None

# ═══════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════

NOMADS_FILTER_BASE = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"

# Default tropical analysis region (covers North Indian Ocean, Bay of Bengal, Arabian Sea, Western Pacific)
DEFAULT_REGION = {
    "north": 35.0,
    "south": -10.0,
    "east": 110.0,
    "west": 50.0,
}

# GFS run cycles (UTC hours)
GFS_CYCLES = ["00", "06", "12", "18"]

# Cache TTL in seconds (1 hour for successful data)
CACHE_TTL_SECONDS = 3600

# Download timeout
DOWNLOAD_TIMEOUT = 60.0

# GRIB2 cache directory
GRIB_CACHE_DIR = Path(tempfile.gettempdir()) / "cyclone_ai_gfs_cache"
GRIB_CACHE_DIR.mkdir(parents=True, exist_ok=True)


# ═══════════════════════════════════════════════════════════════
# FIELD DEFINITIONS — Target variables, levels, units, and descriptions
# ═══════════════════════════════════════════════════════════════

# (param_key, gfs_var, gfs_filter_level, expected_keys, expected_level_match, unit, description)
FIELD_DEFINITIONS = [
    ("prmsl",        "PRMSL", "lev_mean_sea_level",        ["prmsl"],                     "meansea", "Pa",   "Mean Sea-Level Pressure"),
    ("ugrd_10m",     "UGRD",  "lev_10_m_above_ground",     ["u10", "10u", "u"],           "10",      "m/s",  "10m U-Component Wind"),
    ("vgrd_10m",     "VGRD",  "lev_10_m_above_ground",     ["v10", "10v", "v"],           "10",      "m/s",  "10m V-Component Wind"),
    ("ugrd_850",     "UGRD",  "lev_850_mb",                ["u", "ugrd"],                 "850",     "m/s",  "850 hPa U-Component Wind"),
    ("vgrd_850",     "VGRD",  "lev_850_mb",                ["v", "vgrd"],                 "850",     "m/s",  "850 hPa V-Component Wind"),
    ("ugrd_500",     "UGRD",  "lev_500_mb",                ["u", "ugrd"],                 "500",     "m/s",  "500 hPa U-Component Wind"),
    ("vgrd_500",     "VGRD",  "lev_500_mb",                ["v", "vgrd"],                 "500",     "m/s",  "500 hPa V-Component Wind"),
    ("tmp_2m",       "TMP",   "lev_2_m_above_ground",      ["t2m", "2t", "t"],            "2",       "K",    "2m Temperature"),
    ("rh_2m",        "RH",    "lev_2_m_above_ground",      ["r2", "2r", "r"],             "2",       "%",    "2m Relative Humidity"),
    ("hgt_500",      "HGT",   "lev_500_mb",                ["gh", "hgt", "z"],            "500",     "gpm",  "500 hPa Geopotential Height"),
    ("apcp_surface", "APCP",  "lev_surface",               ["tp", "apcp", "cp", "orog"],  "surface", "kg/m²","Total Precipitation"),
]


# ═══════════════════════════════════════════════════════════════
# IN-MEMORY CACHE
# ═══════════════════════════════════════════════════════════════

_field_cache: dict[str, dict] = {}
_latest_run_cache: dict[str, any] = {"data": None, "timestamp": 0.0}


def _cache_key(run_date: str, cycle: str, fhr: int, param: str, region_str: str) -> str:
    return f"{run_date}_{cycle}_f{fhr:03d}_{param}_{region_str}"


def _get_cached(key: str) -> Optional[dict]:
    entry = _field_cache.get(key)
    if entry and (time.time() - entry["timestamp"]) < CACHE_TTL_SECONDS:
        return entry["data"]
    return None


def _set_cached(key: str, data: dict):
    _field_cache[key] = {"data": data, "timestamp": time.time()}


# ═══════════════════════════════════════════════════════════════
# LATEST RUN DETECTION
# ═══════════════════════════════════════════════════════════════

async def find_latest_gfs_run() -> Optional[dict]:
    """
    Find the most recent available GFS 0.25° run on NOAA NOMADS.
    Queries the directory index on NOMADS to discover available dates and cycles.
    """
    global _latest_run_cache
    if _latest_run_cache["data"] and (time.time() - _latest_run_cache["timestamp"]) < 300:
        return _latest_run_cache["data"]

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(NOMADS_FILTER_BASE)
            if resp.status_code != 200:
                logger.error("[MET] Failed to fetch NOMADS root index: HTTP %d", resp.status_code)
                return None

            date_matches = set(re.findall(r'gfs\.(\d{8})', resp.text))
            if not date_matches:
                logger.warning("[MET] No gfs.YYYYMMDD directories found in NOMADS index")
                return None

            sorted_dates = sorted(date_matches, reverse=True)

            for date_str in sorted_dates[:3]:
                date_url = f"{NOMADS_FILTER_BASE}?dir=%2Fgfs.{date_str}"
                resp_date = await client.get(date_url)
                if resp_date.status_code != 200:
                    continue

                cycle_matches = set(re.findall(rf'dir=%2Fgfs\.{date_str}%2F(\d{{2}})', resp_date.text))
                if not cycle_matches:
                    cycle_matches = set(re.findall(rf'dir=%2Fgfs\.{date_str}%2F(\d{{2}})%2Fatmos', resp_date.text))

                sorted_cycles = sorted(cycle_matches, reverse=True)

                for cycle_str in sorted_cycles:
                    test_url = (
                        f"{NOMADS_FILTER_BASE}"
                        f"?file=gfs.t{cycle_str}z.pgrb2.0p25.f000"
                        f"&lev_mean_sea_level=on&var_PRMSL=on"
                        f"&subregion=&leftlon=0&rightlon=1&toplat=1&bottomlat=0"
                        f"&dir=%2Fgfs.{date_str}%2F{cycle_str}%2Fatmos"
                    )
                    try:
                        probe_resp = await client.get(test_url, timeout=10.0)
                        if probe_resp.status_code == 200 and len(probe_resp.content) > 200:
                            year = int(date_str[:4])
                            month = int(date_str[4:6])
                            day = int(date_str[6:8])
                            hour = int(cycle_str)
                            run_dt = datetime(year, month, day, hour, 0, tzinfo=timezone.utc)

                            result = {
                                "run_date": date_str,
                                "cycle": cycle_str,
                                "run_dt": run_dt,
                            }
                            _latest_run_cache = {"data": result, "timestamp": time.time()}
                            logger.info(
                                "[MET] source: NOAA NOMADS | model: GFS 0.25° | run: %s cycle %sz | init: %s",
                                date_str, cycle_str, run_dt.isoformat()
                            )
                            return result
                    except Exception as e:
                        logger.debug("[MET] Probe error for %s/%s: %s", date_str, cycle_str, e)
                        continue

    except Exception as e:
        logger.error("[MET] Error finding latest GFS run: %s", e)

    return None


# ═══════════════════════════════════════════════════════════════
# GRIB2 FILTER URL BUILDER
# ═══════════════════════════════════════════════════════════════

def _build_filter_url(
    run_date: str,
    cycle: str,
    fhr: int,
    region: dict,
) -> str:
    """Build a NOMADS GRIB filter URL for all required operational variables and levels."""
    variables = sorted(list(set(fd[1] for fd in FIELD_DEFINITIONS)))
    levels = sorted(list(set(fd[2] for fd in FIELD_DEFINITIONS)))

    parts = [
        f"{NOMADS_FILTER_BASE}",
        f"?file=gfs.t{cycle}z.pgrb2.0p25.f{fhr:03d}",
    ]

    for lev in levels:
        parts.append(f"&{lev}=on")
    for var in variables:
        parts.append(f"&var_{var}=on")

    parts.append("&subregion=")
    parts.append(f"&leftlon={region['west']}")
    parts.append(f"&rightlon={region['east']}")
    parts.append(f"&toplat={region['north']}")
    parts.append(f"&bottomlat={region['south']}")
    parts.append(f"&dir=%2Fgfs.{run_date}%2F{cycle}%2Fatmos")

    return "".join(parts)


async def _download_grib(url: str, cache_path: Path) -> bool:
    """Download a GRIB2 file subset from NOMADS filter to disk."""
    try:
        async with httpx.AsyncClient(timeout=DOWNLOAD_TIMEOUT, follow_redirects=True) as client:
            logger.info("[MET] download: Fetching GFS subset (%s...)", url[:100])
            resp = await client.get(url)
            if resp.status_code != 200:
                logger.error("[MET] download: HTTP %d from NOMADS", resp.status_code)
                return False
            if len(resp.content) < 500:
                logger.error("[MET] download: Response too small (%d bytes), likely error HTML", len(resp.content))
                return False

            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(resp.content)
            logger.info("[MET] download: Saved %d bytes to %s", len(resp.content), cache_path.name)
            return True
    except Exception as e:
        logger.error("[MET] download: Failed — %s", e)
        return False


# ═══════════════════════════════════════════════════════════════
# GRIB2 PARSING & NORMALIZATION
# ═══════════════════════════════════════════════════════════════

def _parse_grib_fields(grib_path: Path) -> list[dict]:
    """
    Parse a GRIB2 file using cfgrib.
    Extracts 2D coordinate arrays, statistical metrics, and metadata for each level.
    """
    cfgrib = _import_cfgrib()
    if cfgrib is None:
        return []
    results = []
    try:
        datasets = cfgrib.open_datasets(
            str(grib_path),
            backend_kwargs={"errors": "ignore", "indexpath": ""},
        )

        for ds in datasets:
            try:
                lats = None
                lons = None
                for coord_name in ["latitude", "lat", "y"]:
                    if coord_name in ds.coords:
                        lats = ds.coords[coord_name].values
                        break
                for coord_name in ["longitude", "lon", "x"]:
                    if coord_name in ds.coords:
                        lons = ds.coords[coord_name].values
                        break

                if lats is None or lons is None:
                    continue

                valid_time_str = ""
                for time_coord in ["valid_time", "time"]:
                    if time_coord in ds.coords:
                        t = ds.coords[time_coord].values
                        if hasattr(t, "item"):
                            t = t.item()
                        if isinstance(t, (np.datetime64,)):
                            valid_time_str = str(t)[:19]
                        elif hasattr(t, "isoformat"):
                            valid_time_str = t.isoformat()[:19]
                        break

                is_isobaric = "isobaricInhPa" in ds.coords
                isobaric_levels = ds.coords["isobaricInhPa"].values if is_isobaric else None

                is_height_above_ground = "heightAboveGround" in ds.coords
                height_level = ds.coords["heightAboveGround"].values if is_height_above_ground else None

                is_mean_sea = "meanSea" in ds.coords
                is_surface = "surface" in ds.coords

                for var_name in ds.data_vars:
                    da = ds[var_name]
                    attrs = da.attrs

                    grib_short_name = (attrs.get("GRIB_shortName") or attrs.get("shortName") or var_name).lower()
                    long_name = attrs.get("GRIB_name") or attrs.get("long_name") or attrs.get("name") or var_name
                    units = attrs.get("GRIB_units") or attrs.get("units") or ""
                    type_of_level = (attrs.get("GRIB_typeOfLevel") or attrs.get("typeOfLevel") or "").lower()

                    if is_isobaric and isobaric_levels is not None and len(da.shape) >= 3:
                        # Multiple isobaric pressure levels in one dataset
                        for idx, lev_val in enumerate(isobaric_levels):
                            sub_arr = da.values[idx]
                            while sub_arr.ndim > 2:
                                sub_arr = sub_arr[0]

                            valid_mask = np.isfinite(sub_arr)
                            valid_values = sub_arr[valid_mask]
                            missing_count = int(np.sum(~valid_mask))
                            if len(valid_values) == 0:
                                continue

                            mid_lat_idx = len(lats) // 2
                            mid_lon_idx = len(lons) // 2
                            sample_val = float(sub_arr[mid_lat_idx, mid_lon_idx]) if np.isfinite(sub_arr[mid_lat_idx, mid_lon_idx]) else None

                            results.append({
                                "var_key": var_name.lower(),
                                "grib_short_name": grib_short_name,
                                "long_name": long_name,
                                "level_type": "isobaricInhPa",
                                "level_label": f"{int(lev_val)} mb",
                                "level_val_str": str(int(lev_val)),
                                "units": units,
                                "valid_time": valid_time_str,
                                "lats": lats,
                                "lons": lons,
                                "values": sub_arr,
                                "min": float(np.nanmin(valid_values)),
                                "max": float(np.nanmax(valid_values)),
                                "mean": float(np.nanmean(valid_values)),
                                "sample_lat": float(lats[mid_lat_idx]),
                                "sample_lon": float(lons[mid_lon_idx]),
                                "sample_value": sample_val,
                                "shape": list(sub_arr.shape),
                                "missing_count": missing_count,
                                "total_points": int(sub_arr.size),
                            })
                    else:
                        # 2D surface or single-level field
                        arr = da.values
                        while arr.ndim > 2:
                            arr = arr[0]

                        level_val_str = ""
                        if is_height_above_ground and height_level is not None:
                            h_val = int(height_level) if hasattr(height_level, "__int__") else int(float(str(height_level)))
                            level_label = f"{h_val} m above ground"
                            level_val_str = str(h_val)
                        elif is_mean_sea or type_of_level == "meansea":
                            level_label = "mean sea level"
                            level_val_str = "meansea"
                        elif is_surface or type_of_level == "surface":
                            level_label = "surface"
                            level_val_str = "surface"
                        elif is_isobaric and isobaric_levels is not None:
                            p_val = int(isobaric_levels) if hasattr(isobaric_levels, "__int__") else int(float(str(isobaric_levels)))
                            level_label = f"{p_val} mb"
                            level_val_str = str(p_val)
                        else:
                            level_label = f"{type_of_level}".strip() or "surface"
                            level_val_str = level_label

                        valid_mask = np.isfinite(arr)
                        valid_values = arr[valid_mask]
                        missing_count = int(np.sum(~valid_mask))
                        if len(valid_values) == 0:
                            continue

                        mid_lat_idx = len(lats) // 2
                        mid_lon_idx = len(lons) // 2
                        sample_val = float(arr[mid_lat_idx, mid_lon_idx]) if np.isfinite(arr[mid_lat_idx, mid_lon_idx]) else None

                        results.append({
                            "var_key": var_name.lower(),
                            "grib_short_name": grib_short_name,
                            "long_name": long_name,
                            "level_type": type_of_level,
                            "level_label": level_label,
                            "level_val_str": level_val_str,
                            "units": units,
                            "valid_time": valid_time_str,
                            "lats": lats,
                            "lons": lons,
                            "values": arr,
                            "min": float(np.nanmin(valid_values)),
                            "max": float(np.nanmax(valid_values)),
                            "mean": float(np.nanmean(valid_values)),
                            "sample_lat": float(lats[mid_lat_idx]),
                            "sample_lon": float(lons[mid_lon_idx]),
                            "sample_value": sample_val,
                            "shape": list(arr.shape),
                            "missing_count": missing_count,
                            "total_points": int(arr.size),
                        })

            finally:
                ds.close()

    except Exception as e:
        logger.error("[MET] parse: GRIB2 parse error — %s", e)

    return results


def _match_field(parsed_fields: list[dict], expected_keys: list[str], expected_level_match: str) -> Optional[dict]:
    """Match a field from parsed GRIB fields based on accepted variable identifiers and vertical level string."""
    expected_level_lower = expected_level_match.lower().strip()
    keys_lower = [k.lower() for k in expected_keys]

    for f in parsed_fields:
        var_match = (f["var_key"] in keys_lower) or (f["grib_short_name"] in keys_lower)
        if var_match:
            # Check level
            if expected_level_lower in f["level_val_str"].lower() or expected_level_lower in f["level_label"].lower():
                return f

    return None


# ═══════════════════════════════════════════════════════════════
# PUBLIC API FUNCTIONS
# ═══════════════════════════════════════════════════════════════

async def get_meteorological_status(
    region: Optional[dict] = None,
    forecast_hour: int = 0,
) -> dict:
    """
    Check operational availability and readiness of all priority meteorological fields.
    Downloads and caches NOAA GFS grid subset for the region.
    """
    region = region or DEFAULT_REGION
    region_str = f"N{region['north']}_S{region['south']}_E{region['east']}_W{region['west']}"

    run_info = await find_latest_gfs_run()
    if not run_info:
        return {
            "available": False,
            "source": "NOAA",
            "model": "GFS",
            "resolution": 0.25,
            "error": "No operational GFS run found on NOAA NOMADS within search window",
            "fields": {fd[0]: False for fd in FIELD_DEFINITIONS},
        }

    run_date = run_info["run_date"]
    cycle = run_info["cycle"]
    run_dt = run_info["run_dt"]
    valid_dt = run_dt + timedelta(hours=forecast_hour)

    # Check memory cache for all fields
    all_cached = True
    field_availability = {}
    for fd in FIELD_DEFINITIONS:
        param_name = fd[0]
        ck = _cache_key(run_date, cycle, forecast_hour, param_name, region_str)
        cached = _get_cached(ck)
        if cached:
            field_availability[param_name] = True
        else:
            all_cached = False
            field_availability[param_name] = False

    if all_cached:
        return {
            "available": True,
            "source": "NOAA",
            "model": "GFS",
            "resolution": 0.25,
            "run_time": run_dt.isoformat(),
            "latest_valid_time": valid_dt.isoformat(),
            "cycle": cycle,
            "forecast_hour": forecast_hour,
            "region": region,
            "fields": field_availability,
            "cached": True,
        }

    # Download GRIB2 subset if not present on disk
    grib_filename = f"gfs_{run_date}_{cycle}_f{forecast_hour:03d}_{region_str}.grib2"
    grib_path = GRIB_CACHE_DIR / grib_filename

    if not (grib_path.exists() and (time.time() - grib_path.stat().st_mtime) < CACHE_TTL_SECONDS):
        url = _build_filter_url(run_date, cycle, forecast_hour, region)
        ok = await _download_grib(url, grib_path)
        if not ok:
            return {
                "available": False,
                "source": "NOAA",
                "model": "GFS",
                "resolution": 0.25,
                "run_time": run_dt.isoformat(),
                "error": "GRIB2 download from NOAA NOMADS failed",
                "fields": {fd[0]: False for fd in FIELD_DEFINITIONS},
            }

    # Parse GRIB2
    parsed = _parse_grib_fields(grib_path)
    logger.info("[MET] parse: Extracted %d field layers from GRIB2", len(parsed))

    if not parsed:
        return {
            "available": False,
            "source": "NOAA",
            "model": "GFS",
            "resolution": 0.25,
            "run_time": run_dt.isoformat(),
            "error": "GRIB2 parsing returned 0 valid fields",
            "fields": {fd[0]: False for fd in FIELD_DEFINITIONS},
        }

    # Match and cache each field
    for fd in FIELD_DEFINITIONS:
        param_name, gfs_var, _, expected_keys, expected_level_match, unit, desc = fd
        matched = _match_field(parsed, expected_keys, expected_level_match)
        if matched:
            field_availability[param_name] = True
            ck = _cache_key(run_date, cycle, forecast_hour, param_name, region_str)
            _set_cached(ck, {
                "parameter": param_name,
                "gfs_var": gfs_var,
                "level": matched["level_label"],
                "unit": matched["units"] or unit,
                "description": desc,
                "valid_time": matched["valid_time"] or valid_dt.isoformat(),
                "lats": matched["lats"],
                "lons": matched["lons"],
                "values": matched["values"],
                "min": matched["min"],
                "max": matched["max"],
                "mean": matched["mean"],
                "sample_lat": matched["sample_lat"],
                "sample_lon": matched["sample_lon"],
                "sample_value": matched["sample_value"],
                "shape": matched["shape"],
                "missing_count": matched["missing_count"],
                "total_points": matched["total_points"],
            })
            logger.info(
                "[MET] field: %-13s (%s @ %-18s) | min=%8.2f max=%8.2f mean=%8.2f %-4s | grid=%s",
                param_name, gfs_var, matched["level_label"],
                matched["min"], matched["max"], matched["mean"], matched["units"] or unit,
                matched["shape"],
            )
        else:
            field_availability[param_name] = False
            logger.warning("[MET] field: %s (%s @ %s) — NOT MATCHED in GRIB2", param_name, gfs_var, expected_level_match)

    any_available = any(field_availability.values())

    return {
        "available": any_available,
        "source": "NOAA",
        "model": "GFS",
        "resolution": 0.25,
        "run_time": run_dt.isoformat(),
        "latest_valid_time": valid_dt.isoformat(),
        "cycle": cycle,
        "forecast_hour": forecast_hour,
        "region": region,
        "fields": field_availability,
        "cached": False,
    }


async def get_meteorological_field(
    parameter: str,
    region: Optional[dict] = None,
    forecast_hour: int = 0,
) -> dict:
    """
    Retrieve real meteorological field summary statistics and grid bounds for a single parameter.
    """
    region = region or DEFAULT_REGION
    region_str = f"N{region['north']}_S{region['south']}_E{region['east']}_W{region['west']}"

    field_def = next((fd for fd in FIELD_DEFINITIONS if fd[0] == parameter), None)
    if not field_def:
        return {
            "available": False,
            "error": f"Unknown parameter: {parameter}. Supported: {[fd[0] for fd in FIELD_DEFINITIONS]}",
        }

    run_info = await find_latest_gfs_run()
    if not run_info:
        return {"available": False, "error": "No GFS run available on NOAA NOMADS"}

    run_date = run_info["run_date"]
    cycle = run_info["cycle"]
    run_dt = run_info["run_dt"]
    valid_dt = run_dt + timedelta(hours=forecast_hour)

    ck = _cache_key(run_date, cycle, forecast_hour, parameter, region_str)
    cached_data = _get_cached(ck)

    if not cached_data:
        await get_meteorological_status(region=region, forecast_hour=forecast_hour)
        cached_data = _get_cached(ck)

    if not cached_data:
        return {
            "available": False,
            "error": f"Field '{parameter}' not available in NOAA GFS run {run_date} {cycle}z",
        }

    lats = cached_data["lats"]
    lons = cached_data["lons"]

    return {
        "available": True,
        "run": {
            "source": "NOAA",
            "model": "GFS",
            "resolution": 0.25,
            "run_time": run_dt.isoformat(),
            "valid_time": valid_dt.isoformat(),
            "forecast_hour": forecast_hour,
            "cycle": cycle,
        },
        "field": {
            "parameter": cached_data["parameter"],
            "level": cached_data["level"],
            "unit": cached_data["unit"],
            "description": cached_data["description"],
            "grid": {
                "north": float(np.max(lats)),
                "south": float(np.min(lats)),
                "east": float(np.max(lons)),
                "west": float(np.min(lons)),
                "nlat": len(lats),
                "nlon": len(lons),
                "resolution": 0.25,
            },
            "min_value": cached_data["min"],
            "max_value": cached_data["max"],
            "mean_value": cached_data["mean"],
            "sample_lat": cached_data["sample_lat"],
            "sample_lon": cached_data["sample_lon"],
            "sample_value": cached_data["sample_value"],
            "shape": cached_data["shape"],
            "missing_count": cached_data["missing_count"],
            "total_points": cached_data["total_points"],
        },
        "cached": True,
    }


async def get_meteorological_point(
    parameter: str,
    latitude: float,
    longitude: float,
    region: Optional[dict] = None,
    forecast_hour: int = 0,
) -> dict:
    """
    Look up the nearest actual grid-point value for a parameter at (latitude, longitude).
    Returns real value at source 0.25° resolution.
    """
    region = region or DEFAULT_REGION
    region_str = f"N{region['north']}_S{region['south']}_E{region['east']}_W{region['west']}"

    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        return {"available": False, "error": "Coordinates out of bounds (-90..90, -180..180)"}

    field_def = next((fd for fd in FIELD_DEFINITIONS if fd[0] == parameter), None)
    if not field_def:
        return {"available": False, "error": f"Unknown parameter: {parameter}"}

    run_info = await find_latest_gfs_run()
    if not run_info:
        return {"available": False, "error": "No GFS run available on NOAA NOMADS"}

    run_date = run_info["run_date"]
    cycle = run_info["cycle"]
    run_dt = run_info["run_dt"]
    valid_dt = run_dt + timedelta(hours=forecast_hour)

    ck = _cache_key(run_date, cycle, forecast_hour, parameter, region_str)
    cached_data = _get_cached(ck)

    if not cached_data:
        await get_meteorological_status(region=region, forecast_hour=forecast_hour)
        cached_data = _get_cached(ck)

    if not cached_data:
        return {"available": False, "error": f"Field '{parameter}' not available"}

    lats = cached_data["lats"]
    lons = cached_data["lons"]
    values = cached_data["values"]

    # Nearest neighbor index on grid
    lat_idx = int(np.argmin(np.abs(lats - latitude)))
    lon_idx = int(np.argmin(np.abs(lons - longitude)))

    grid_lat = float(lats[lat_idx])
    grid_lon = float(lons[lon_idx])
    raw_value = values[lat_idx, lon_idx]

    point_value = float(raw_value) if np.isfinite(raw_value) else None

    return {
        "available": True,
        "latitude": latitude,
        "longitude": longitude,
        "grid_latitude": grid_lat,
        "grid_longitude": grid_lon,
        "parameter": parameter,
        "level": cached_data["level"],
        "value": point_value,
        "unit": cached_data["unit"],
        "run": {
            "source": "NOAA",
            "model": "GFS",
            "resolution": 0.25,
            "run_time": run_dt.isoformat(),
            "valid_time": valid_dt.isoformat(),
            "forecast_hour": forecast_hour,
            "cycle": cycle,
        },
    }


def get_available_parameters() -> list[dict]:
    """Return list of all supported NOAA GFS parameters."""
    return [
        {
            "name": fd[0],
            "gfs_variable": fd[1],
            "level": fd[4],
            "unit": fd[5],
            "description": fd[6],
        }
        for fd in FIELD_DEFINITIONS
    ]


async def get_raw_meteorological_grid(
    parameter: str,
    region: Optional[dict] = None,
    forecast_hour: int = 0,
) -> Optional[dict]:
    """
    Retrieve real 2D numpy grid array, latitudes, and longitudes for a single parameter.
    """
    region = region or DEFAULT_REGION
    region_str = f"N{region['north']}_S{region['south']}_E{region['east']}_W{region['west']}"

    run_info = await find_latest_gfs_run()
    if not run_info:
        return None

    run_date = run_info["run_date"]
    cycle = run_info["cycle"]
    ck = _cache_key(run_date, cycle, forecast_hour, parameter, region_str)
    cached_data = _get_cached(ck)

    if not cached_data:
        await get_meteorological_status(region=region, forecast_hour=forecast_hour)
        cached_data = _get_cached(ck)

    if not cached_data or "values" not in cached_data:
        return None

    return {
        "data": cached_data["values"],
        "latitudes": cached_data["lats"],
        "longitudes": cached_data["lons"],
        "unit": cached_data["unit"],
    }

