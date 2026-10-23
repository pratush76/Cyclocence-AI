"""
Cyclone AI — Global Cyclone Dataset Normalization Engine
Harmonizes NOAA IBTrACS v04r01 with Historical Tropical Storm Tracks CSV into a unified,
clean, quality-audited dataset covering all global ocean basins.

Output: backend/data/clean/global_cyclone_tracks.csv
"""

from __future__ import annotations

import csv
import json
import logging
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("data_pipeline.normalize")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
RAW_CSV_HISTORICAL = BACKEND_DIR / "data" / "raw" / "Historical_Tropical_Storm_Tracks.csv"
RAW_IBTRACS_CSV = BACKEND_DIR / "data" / "raw" / "ibtracs" / "ibtracs.ALL.list.v04r01.csv"
CLEAN_OUTPUT_CSV = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks.csv"
INTERMEDIATE_DIR = BACKEND_DIR / "data" / "intermediate"
REPORTS_DIR = BACKEND_DIR / "data" / "reports"

# Basin Standardization Mapping
BASIN_MAP = {
    "NI": "North Indian Ocean",
    "BB": "North Indian Ocean",
    "AS": "North Indian Ocean",
    "WP": "Western Pacific",
    "NA": "North Atlantic",
    "EP": "Eastern Pacific",
    "CP": "Central Pacific",
    "SI": "South Indian Ocean",
    "SP": "South Pacific",
    "SA": "South Atlantic",
    "North Atlantic": "North Atlantic",
    "Eastern Pacific": "Eastern Pacific",
    "Central Pacific": "Central Pacific",
    "Western Pacific": "Western Pacific",
    "North Indian": "North Indian Ocean",
    "South Indian": "South Indian Ocean",
}

# Agency wind averaging standard conventions
AGENCY_WIND_PERIOD = {
    "hurdat_atl": "1min",
    "hurdat_epa": "1min",
    "atcf": "1min",
    "usa": "1min",
    "newdelhi": "3min",
    "imd": "3min",
    "tokyo": "10min",
    "jma": "10min",
    "bom": "10min",
    "reunion": "10min",
    "cma": "10min",
    "hko": "10min",
    "kma": "10min",
    "nadi": "10min",
    "wellington": "10min",
}


def normalize_longitude(lon: float) -> float:
    """Wraps longitude to standard [-180, 180] degrees."""
    if lon is None or math.isnan(lon):
        return lon
    return round(((((float(lon) + 180.0) % 360.0) + 360.0) % 360.0) - 180.0, 4)


def parse_float_or_none(val: Any, min_val: Optional[float] = None, max_val: Optional[float] = None) -> Optional[float]:
    """Safely converts string or number to float. Strips empty or invalid values."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("nan", "null", "none", "", " "):
        return None
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return None
        if min_val is not None and f < min_val:
            return None
        if max_val is not None and f > max_val:
            return None
        return f
    except (ValueError, TypeError):
        return None


def parse_historical_csv() -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Parses and normalizes backend/data/raw/Historical_Tropical_Storm_Tracks.csv."""
    logger.info(f"Loading Historical Tracks CSV from: {RAW_CSV_HISTORICAL}")
    df = pd.read_csv(RAW_CSV_HISTORICAL)
    total_raw_rows = len(df)

    records = []
    invalid_rows = 0

    for _, row in df.iterrows():
        try:
            year = int(row["YEAR"])
            month = int(row["MONTH"])
            day = int(row["DAY"])
            ad_time = str(row["AD_TIME"]).strip().upper().replace("Z", "")
            hour = int(ad_time[:2]) if len(ad_time) >= 2 else 0
            minute = int(ad_time[2:4]) if len(ad_time) >= 4 else 0

            dt = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
            iso_ts = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            invalid_rows += 1
            continue

        raw_lat = parse_float_or_none(row.get("LAT"), min_val=-90.0, max_val=90.0)
        raw_lon = parse_float_or_none(row.get("LONG"))
        if raw_lat is None or raw_lon is None:
            invalid_rows += 1
            continue

        lon_norm = normalize_longitude(raw_lon)
        btid = str(row.get("BTID", "")).strip()
        raw_basin = str(row.get("BASIN", "")).strip()
        std_basin = BASIN_MAP.get(raw_basin, raw_basin)
        name = str(row.get("NAME", "UNNAMED")).strip()
        if not name:
            name = "UNNAMED"

        # Unique storm ID for historical CSV
        storm_id = f"HIST_{year}_{std_basin.replace(' ', '')}_{btid}"

        # Wind & Pressure
        wind_kts = parse_float_or_none(row.get("WIND_KTS"), min_val=0.0, max_val=350.0)
        raw_pres = parse_float_or_none(row.get("PRESSURE"))
        # Strict rule: pressure <= 0 is missing
        pressure_hpa = raw_pres if (raw_pres is not None and raw_pres > 500.0 and raw_pres < 1100.0) else None

        storm_type = str(row.get("CAT", "")).strip() or None

        records.append({
            "storm_id": storm_id,
            "source_storm_id": btid,
            "name": name,
            "basin": std_basin,
            "timestamp": iso_ts,
            "latitude": round(raw_lat, 4),
            "longitude": lon_norm,
            "wind_kts": round(wind_kts, 1) if wind_kts is not None else None,
            "wind_average_period": "1min",  # HURDAT uses 1-minute maximum sustained wind
            "pressure_hpa": round(pressure_hpa, 1) if pressure_hpa is not None else None,
            "storm_type": storm_type,
            "source_dataset": "Historical_Tracks_CSV",
            "source_agency": "NOAA_HURDAT",
        })

    hist_df = pd.DataFrame(records)
    logger.info(f"Historical CSV parsed: {len(hist_df):,} valid observations from {total_raw_rows:,} raw rows ({invalid_rows} skipped).")
    stats = {
        "raw_rows": total_raw_rows,
        "valid_rows": len(hist_df),
        "invalid_rows": invalid_rows,
        "unique_storms": hist_df["storm_id"].nunique() if len(hist_df) > 0 else 0,
    }
    return hist_df, stats


def resolve_basin(basin_raw: str, subbasin_raw: str, atcf_id: str, agency: str, lat: float, lon: float) -> str:
    """Accurately maps IBTrACS basin, subbasin, ATCF, and coordinates to full basin name."""
    b = str(basin_raw).strip().upper() if basin_raw and str(basin_raw) != "nan" else ""
    sub = str(subbasin_raw).strip().upper() if subbasin_raw and str(subbasin_raw) != "nan" else ""
    atcf = str(atcf_id).strip().upper() if atcf_id and str(atcf_id) != "nan" else ""
    ag = str(agency).strip().lower() if agency and str(agency) != "nan" else ""

    if b == "NI" or sub in ("BB", "AS"):
        return "North Indian Ocean"
    if b == "WP":
        return "Western Pacific"
    if b == "SI" or sub == "WA":
        return "South Indian Ocean"
    if b == "SP" or sub == "EA":
        return "South Pacific"
    if b == "SA":
        return "South Atlantic"
    if b == "EP":
        return "Eastern Pacific"
    if b == "CP" or sub == "CP":
        return "Central Pacific"
    if b == "NA" or sub in ("CS", "GM"):
        return "North Atlantic"

    # Check ATCF code prefix
    if atcf.startswith("AL"):
        return "North Atlantic"
    if atcf.startswith("EP"):
        return "Eastern Pacific"
    if atcf.startswith("CP"):
        return "Central Pacific"
    if atcf.startswith("WP"):
        return "Western Pacific"
    if atcf.startswith("IO"):
        return "North Indian Ocean" if lat >= 0 else "South Indian Ocean"
    if atcf.startswith("SH"):
        return "South Indian Ocean" if lon < 135.0 else "South Pacific"

    if "hurdat_atl" in ag:
        return "North Atlantic"
    if "hurdat_epa" in ag or "jtwc_ep" in ag:
        return "Eastern Pacific"

    # Geographic coordinate resolution
    if lat >= 0:
        if -105.0 <= lon <= 15.0:
            return "North Atlantic"
        elif -180.0 <= lon < -105.0:
            return "Eastern Pacific"
        elif 30.0 <= lon <= 100.0:
            return "North Indian Ocean"
        else:
            return "Western Pacific"
    else:
        if 20.0 <= lon <= 135.0:
            return "South Indian Ocean"
        elif 135.0 < lon or lon < -120.0:
            return "South Pacific"
        else:
            return "South Atlantic"


def parse_ibtracs_csv(max_rows: Optional[int] = None) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Parses and normalizes NOAA IBTrACS v04r01 dataset."""
    logger.info(f"Loading IBTrACS CSV from: {RAW_IBTRACS_CSV}")

    # Columns of interest to optimize memory
    cols_to_use = [
        "SID", "SEASON", "BASIN", "SUBBASIN", "NAME", "ISO_TIME", "NATURE",
        "LAT", "LON", "WMO_WIND", "WMO_PRES", "WMO_AGENCY",
        "USA_AGENCY", "USA_ATCF_ID", "USA_WIND", "USA_PRES", "USA_STATUS",
        "NEWDELHI_WIND", "NEWDELHI_PRES",
        "TOKYO_WIND", "TOKYO_PRES",
        "BOM_WIND", "BOM_PRES",
        "REUNION_WIND", "REUNION_PRES",
    ]

    # Read IBTrACS skipping the units row (row index 1)
    df = pd.read_csv(
        RAW_IBTRACS_CSV,
        skiprows=[1],
        usecols=lambda c: c in cols_to_use,
        low_memory=False,
        nrows=max_rows,
    )
    total_raw = len(df)
    logger.info(f"IBTrACS raw rows read: {total_raw:,}")

    records = []
    invalid_rows = 0

    for _, row in df.iterrows():
        sid = str(row.get("SID", "")).strip()
        if not sid:
            invalid_rows += 1
            continue

        iso_time_str = str(row.get("ISO_TIME", "")).strip()
        if not iso_time_str or iso_time_str.lower() in ("nan", "null"):
            invalid_rows += 1
            continue

        try:
            # ISO format: 1842-10-25 03:00:00 -> 1842-10-25T03:00:00Z
            dt = datetime.strptime(iso_time_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            iso_ts = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            invalid_rows += 1
            continue

        # Position (prefer consensus WMO LAT/LON)
        lat = parse_float_or_none(row.get("LAT"), min_val=-90.0, max_val=90.0)
        lon = parse_float_or_none(row.get("LON"))
        if lat is None or lon is None:
            invalid_rows += 1
            continue

        lon_norm = normalize_longitude(lon)

        raw_basin = str(row.get("BASIN", "")).strip()
        subbasin = str(row.get("SUBBASIN", "")).strip()
        atcf_id = str(row.get("USA_ATCF_ID", "")).strip()
        usa_agency = str(row.get("USA_AGENCY", "")).strip()

        std_basin = resolve_basin(raw_basin, subbasin, atcf_id, usa_agency, lat, lon_norm)

        name = str(row.get("NAME", "UNNAMED")).strip()
        if not name or name.lower() == "nan":
            name = "UNNAMED"

        storm_id = f"IBTRACS_{sid}"

        # Wind & Agency Resolution
        wmo_wind = parse_float_or_none(row.get("WMO_WIND"), min_val=0.0, max_val=350.0)
        wmo_agency = str(row.get("WMO_AGENCY", "")).strip().lower()
        usa_wind = parse_float_or_none(row.get("USA_WIND"), min_val=0.0, max_val=350.0)
        usa_agency = str(row.get("USA_AGENCY", "")).strip()

        # Basin-specific agency winds
        delhi_wind = parse_float_or_none(row.get("NEWDELHI_WIND"), min_val=0.0, max_val=350.0)
        tokyo_wind = parse_float_or_none(row.get("TOKYO_WIND"), min_val=0.0, max_val=350.0)
        bom_wind = parse_float_or_none(row.get("BOM_WIND"), min_val=0.0, max_val=350.0)
        reunion_wind = parse_float_or_none(row.get("REUNION_WIND"), min_val=0.0, max_val=350.0)

        wind_kts = None
        wind_period = "unknown"
        agency = "WMO"

        if wmo_wind is not None and wmo_wind > 0:
            wind_kts = wmo_wind
            agency = wmo_agency or "WMO"
            wind_period = AGENCY_WIND_PERIOD.get(wmo_agency, "unknown")
        elif usa_wind is not None and usa_wind > 0:
            wind_kts = usa_wind
            agency = usa_agency or "JTWC/NHC"
            wind_period = "1min"
        elif std_basin == "North Indian Ocean" and delhi_wind is not None and delhi_wind > 0:
            wind_kts = delhi_wind
            agency = "IMD"
            wind_period = "3min"
        elif std_basin == "Western Pacific" and tokyo_wind is not None and tokyo_wind > 0:
            wind_kts = tokyo_wind
            agency = "JMA"
            wind_period = "10min"
        elif bom_wind is not None and bom_wind > 0:
            wind_kts = bom_wind
            agency = "BoM"
            wind_period = "10min"
        elif reunion_wind is not None and reunion_wind > 0:
            wind_kts = reunion_wind
            agency = "Meteo-France"
            wind_period = "10min"

        # Pressure Resolution (strict: no 0 hPa)
        wmo_pres = parse_float_or_none(row.get("WMO_PRES"), min_val=500.0, max_val=1100.0)
        usa_pres = parse_float_or_none(row.get("USA_PRES"), min_val=500.0, max_val=1100.0)
        delhi_pres = parse_float_or_none(row.get("NEWDELHI_PRES"), min_val=500.0, max_val=1100.0)
        tokyo_pres = parse_float_or_none(row.get("TOKYO_PRES"), min_val=500.0, max_val=1100.0)
        bom_pres = parse_float_or_none(row.get("BOM_PRES"), min_val=500.0, max_val=1100.0)
        reunion_pres = parse_float_or_none(row.get("REUNION_PRES"), min_val=500.0, max_val=1100.0)

        pressure_hpa = None
        for p_cand in (wmo_pres, usa_pres, delhi_pres, tokyo_pres, bom_pres, reunion_pres):
            if p_cand is not None and p_cand > 500.0 and p_cand < 1100.0:
                pressure_hpa = p_cand
                break

        storm_type = str(row.get("NATURE", "")).strip() or str(row.get("USA_STATUS", "")).strip() or None
        if storm_type and storm_type.lower() == "nan":
            storm_type = None

        records.append({
            "storm_id": storm_id,
            "source_storm_id": sid,
            "name": name,
            "basin": std_basin,
            "timestamp": iso_ts,
            "latitude": round(lat, 4),
            "longitude": lon_norm,
            "wind_kts": round(wind_kts, 1) if wind_kts is not None else None,
            "wind_average_period": wind_period,
            "pressure_hpa": round(pressure_hpa, 1) if pressure_hpa is not None else None,
            "storm_type": storm_type,
            "source_dataset": "IBTrACS_v04r01",
            "source_agency": agency.upper(),
        })

    ib_df = pd.DataFrame(records)
    logger.info(f"IBTrACS parsed: {len(ib_df):,} valid observations from {total_raw:,} rows ({invalid_rows} skipped).")
    stats = {
        "raw_rows": total_raw,
        "valid_rows": len(ib_df),
        "invalid_rows": invalid_rows,
        "unique_storms": ib_df["storm_id"].nunique() if len(ib_df) > 0 else 0,
    }
    return ib_df, stats


def compute_delta_hours_and_deduplicate(df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Sorts chronologically per storm, detects and resolves duplicates,
    and computes delta_hours between consecutive track points.
    """
    logger.info("Computing chronological sequences, delta_hours, and deduplicating...")
    initial_count = len(df)

    # Sort strictly by storm_id and timestamp
    df = df.sort_values(by=["storm_id", "timestamp"]).reset_index(drop=True)

    # 1. Deduplicate on storm_id + timestamp
    # Resolution rule: prioritize record with highest completeness (has valid wind & valid pressure)
    df["completeness_score"] = (df["wind_kts"].notna().astype(int) * 2) + (df["pressure_hpa"].notna().astype(int) * 2)

    duplicate_mask = df.duplicated(subset=["storm_id", "timestamp"], keep=False)
    num_duplicate_rows = int(duplicate_mask.sum())
    unique_duplicate_keys = int(df.loc[duplicate_mask, ["storm_id", "timestamp"]].drop_duplicates().shape[0])

    # Sort by completeness descending, then drop duplicate timestamp keeping highest score
    df = df.sort_values(by=["storm_id", "timestamp", "completeness_score"], ascending=[True, True, False])
    dedup_df = df.drop_duplicates(subset=["storm_id", "timestamp"], keep="first").copy()
    dedup_df = dedup_df.drop(columns=["completeness_score"])

    # Re-sort clean sequence
    dedup_df = dedup_df.sort_values(by=["storm_id", "timestamp"]).reset_index(drop=True)

    # 2. Compute delta_hours and antimeridian movement displacement
    dedup_df["dt"] = pd.to_datetime(dedup_df["timestamp"])
    dedup_df["prev_dt"] = dedup_df.groupby("storm_id")["dt"].shift(1)
    dedup_df["prev_lat"] = dedup_df.groupby("storm_id")["latitude"].shift(1)
    dedup_df["prev_lon"] = dedup_df.groupby("storm_id")["longitude"].shift(1)

    delta_hours_series = (dedup_df["dt"] - dedup_df["prev_dt"]).dt.total_seconds() / 3600.0
    dedup_df["delta_hours"] = delta_hours_series.fillna(0.0).round(2)

    # Compute modular displacement across the dateline
    # dlon = ((lon2 - lon1 + 180) % 360) - 180
    dlon = ((dedup_df["longitude"] - dedup_df["prev_lon"] + 180.0) % 360.0) - 180.0
    dlat = dedup_df["latitude"] - dedup_df["prev_lat"]

    dedup_df["delta_lat"] = dlat.fillna(0.0).round(4)
    dedup_df["delta_lon"] = dlon.fillna(0.0).round(4)

    # Drop temporary calculation columns
    dedup_df = dedup_df.drop(columns=["dt", "prev_dt", "prev_lat", "prev_lon"])

    dedup_count = len(dedup_df)
    logger.info(f"Deduplication complete: {initial_count:,} -> {dedup_count:,} records ({initial_count - dedup_count:,} duplicates resolved).")

    stats = {
        "initial_observations": initial_count,
        "clean_observations": dedup_count,
        "duplicates_resolved": initial_count - dedup_count,
        "duplicate_events_count": unique_duplicate_keys,
    }
    return dedup_df, stats


def run_pipeline() -> Path:
    logger.info("=== STARTING GLOBAL CYCLONE DATASET NORMALIZATION PIPELINE ===")

    # Ensure output dirs
    CLEAN_OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    INTERMEDIATE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Parse Historical CSV
    hist_df, hist_stats = parse_historical_csv()

    # 2. Parse IBTrACS
    ib_df, ib_stats = parse_ibtracs_csv()

    # 3. Combine both sources
    logger.info("Merging parsed sources into unified global dataset...")
    combined_df = pd.concat([ib_df, hist_df], ignore_index=True)

    # 4. Deduplicate & compute delta_hours
    clean_df, dedup_stats = compute_delta_hours_and_deduplicate(combined_df)

    # Reorder columns as required by schema
    output_columns = [
        "storm_id",
        "source_storm_id",
        "name",
        "basin",
        "timestamp",
        "latitude",
        "longitude",
        "wind_kts",
        "wind_average_period",
        "pressure_hpa",
        "storm_type",
        "delta_hours",
        "delta_lat",
        "delta_lon",
        "source_dataset",
        "source_agency",
    ]
    clean_df = clean_df[output_columns]

    logger.info(f"Saving final cleaned global dataset to: {CLEAN_OUTPUT_CSV}")
    clean_df.to_csv(CLEAN_OUTPUT_CSV, index=False)
    size_mb = CLEAN_OUTPUT_CSV.stat().st_size / (1024 * 1024)
    logger.info(f"Clean global dataset saved successfully! ({size_mb:.1f} MB, {len(clean_df):,} records).")

    # Save summary stats to intermediate
    summary_meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_records": len(clean_df),
        "total_unique_storms": int(clean_df["storm_id"].nunique()),
        "historical_stats": hist_stats,
        "ibtracs_stats": ib_stats,
        "dedup_stats": dedup_stats,
    }
    with open(INTERMEDIATE_DIR / "normalization_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary_meta, f, indent=2)

    return CLEAN_OUTPUT_CSV


if __name__ == "__main__":
    run_pipeline()
