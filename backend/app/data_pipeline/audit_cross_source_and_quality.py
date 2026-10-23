"""
Cyclone AI — Cross-Source Overlap and Track Quality Auditor
Audits:
1. Cross-source duplicate storms and overlapping observations between
   Historical_Tropical_Storm_Tracks.csv and NOAA IBTrACS v04r01.
2. Track quality (physical movement jumps, impossible coordinates,
   duplicate timestamps, negative intervals, dateline continuity).

Outputs: backend/data/intermediate/cross_source_overlap_audit.json
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("data_pipeline.cross_audit")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
CLEAN_CSV = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks.csv"
INTERMEDIATE_DIR = BACKEND_DIR / "data" / "intermediate"
OUTPUT_AUDIT_JSON = INTERMEDIATE_DIR / "cross_source_overlap_audit.json"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Computes Great-Circle distance in km handling antimeridian crossing."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    # Modular delta lambda
    dlon_deg = ((lon2 - lon1 + 180.0) % 360.0) - 180.0
    delta_lambda = math.radians(dlon_deg)

    a = math.sin(delta_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(max(0.0, a)), math.sqrt(max(0.0, 1.0 - a)))
    return r * c


def audit_cross_source_overlap(df: pd.DataFrame) -> Dict[str, Any]:
    logger.info("Auditing cross-source overlap between Historical CSV and IBTrACS...")

    hist_df = df[df["source_dataset"] == "Historical_Tracks_CSV"].copy()
    ib_df = df[df["source_dataset"] == "IBTrACS_v04r01"].copy()

    # Pre-index Historical storms: (basin, min_ts, max_ts, name)
    hist_storms_summary = []
    for s_id, grp in hist_df.groupby("storm_id"):
        grp_sorted = grp.sort_values("timestamp")
        hist_storms_summary.append({
            "storm_id": s_id,
            "source_storm_id": str(grp_sorted["source_storm_id"].iloc[0]),
            "name": str(grp_sorted["name"].iloc[0]).upper(),
            "basin": str(grp_sorted["basin"].iloc[0]),
            "start_time": grp_sorted["timestamp"].iloc[0],
            "end_time": grp_sorted["timestamp"].iloc[-1],
            "obs_count": len(grp_sorted),
            "start_lat": float(grp_sorted["latitude"].iloc[0]),
            "start_lon": float(grp_sorted["longitude"].iloc[0]),
            "year": int(grp_sorted["timestamp"].iloc[0][:4]),
        })
    hist_meta_df = pd.DataFrame(hist_storms_summary)

    # Pre-index IBTrACS storms in Atlantic & Eastern Pacific (1851-2008)
    ib_candidate_df = ib_df[
        ib_df["basin"].isin(["North Atlantic", "Eastern Pacific"]) &
        (pd.to_datetime(ib_df["timestamp"]).dt.year <= 2008) &
        (pd.to_datetime(ib_df["timestamp"]).dt.year >= 1851)
    ]

    ib_storms_summary = []
    for s_id, grp in ib_candidate_df.groupby("storm_id"):
        grp_sorted = grp.sort_values("timestamp")
        ib_storms_summary.append({
            "storm_id": s_id,
            "source_storm_id": str(grp_sorted["source_storm_id"].iloc[0]),
            "name": str(grp_sorted["name"].iloc[0]).upper(),
            "basin": str(grp_sorted["basin"].iloc[0]),
            "start_time": grp_sorted["timestamp"].iloc[0],
            "end_time": grp_sorted["timestamp"].iloc[-1],
            "obs_count": len(grp_sorted),
            "start_lat": float(grp_sorted["latitude"].iloc[0]),
            "start_lon": float(grp_sorted["longitude"].iloc[0]),
            "year": int(grp_sorted["timestamp"].iloc[0][:4]),
        })
    ib_meta_df = pd.DataFrame(ib_storms_summary)

    logger.info(f"Comparing {len(hist_meta_df):,} Historical storms against {len(ib_meta_df):,} candidate IBTrACS storms...")

    confirmed_duplicates = []
    possible_duplicates = []
    unique_historical_storms = []

    # Map timestamps in Historical for quick timestamp-level coordinate distance verification
    hist_points_map = {}
    for _, row in hist_df.iterrows():
        hist_points_map[(row["storm_id"], row["timestamp"])] = (row["latitude"], row["longitude"])

    ib_points_map = {}
    for _, row in ib_candidate_df.iterrows():
        ib_points_map[(row["storm_id"], row["timestamp"])] = (row["latitude"], row["longitude"])

    # Match each historical storm against IBTrACS candidates in the same year and basin
    for _, h_storm in hist_meta_df.iterrows():
        h_id = h_storm["storm_id"]
        h_year = h_storm["year"]
        h_basin = h_storm["basin"]
        h_name = h_storm["name"]
        h_start = h_storm["start_time"]
        h_end = h_storm["end_time"]

        # Filter IBTrACS candidates in same year and basin
        candidates = ib_meta_df[
            (ib_meta_df["year"] == h_year) &
            (ib_meta_df["basin"] == h_basin)
        ]

        matched = False
        for _, ib_storm in candidates.iterrows():
            ib_id = ib_storm["storm_id"]
            ib_start = ib_storm["start_time"]
            ib_end = ib_storm["end_time"]
            ib_name = ib_storm["name"]

            # Check for temporal overlap: max(start1, start2) <= min(end1, end2)
            has_time_overlap = max(h_start, ib_start) <= min(h_end, ib_end)
            if not has_time_overlap:
                continue

            # Check distance at start or overlapping points
            # Check coincident timestamps
            h_sub = hist_df[hist_df["storm_id"] == h_id]
            ib_sub = ib_candidate_df[ib_candidate_df["storm_id"] == ib_id]

            merged_pts = pd.merge(h_sub, ib_sub, on="timestamp", suffixes=("_hist", "_ib"))
            if len(merged_pts) > 0:
                # Compute median distance between points at same timestamp
                distances = [
                    haversine_km(r["latitude_hist"], r["longitude_hist"], r["latitude_ib"], r["longitude_ib"])
                    for _, r in merged_pts.iterrows()
                ]
                median_dist = float(np.median(distances))
                name_match = (h_name == ib_name and h_name not in ("UNNAMED", "NOTNAMED"))

                match_record = {
                    "historical_storm_id": h_id,
                    "ibtracs_storm_id": ib_id,
                    "historical_name": h_name,
                    "ibtracs_name": ib_name,
                    "basin": h_basin,
                    "year": h_year,
                    "coincident_observations": len(merged_pts),
                    "median_distance_km": round(median_dist, 2),
                }

                if median_dist < 60.0 or (name_match and median_dist < 150.0):
                    confirmed_duplicates.append(match_record)
                    matched = True
                    break
                elif median_dist < 300.0:
                    possible_duplicates.append(match_record)
                    matched = True
                    break

        if not matched:
            unique_historical_storms.append({
                "historical_storm_id": h_id,
                "name": h_name,
                "basin": h_basin,
                "year": h_year,
                "obs_count": h_storm["obs_count"],
            })

    total_overlapping_obs = sum(c["coincident_observations"] for c in confirmed_duplicates)

    logger.info(f"Cross-source audit complete: {len(confirmed_duplicates):,} confirmed duplicates, "
                f"{len(possible_duplicates):,} possible duplicates, {len(unique_historical_storms):,} unique historical storms.")

    return {
        "historical_total_storms": len(hist_meta_df),
        "ibtracs_candidate_storms_1851_2008": len(ib_meta_df),
        "confirmed_duplicate_storms_count": len(confirmed_duplicates),
        "possible_duplicate_storms_count": len(possible_duplicates),
        "unique_historical_storms_count": len(unique_historical_storms),
        "total_coincident_observations": total_overlapping_obs,
        "sample_confirmed_duplicates": confirmed_duplicates[:10],
        "sample_possible_duplicates": possible_duplicates[:10],
        "sample_unique_historical": unique_historical_storms[:10],
    }


def audit_track_quality(df: pd.DataFrame) -> Dict[str, Any]:
    logger.info("Auditing physical track quality, movement velocities, and coordinate bounds...")

    total_records = len(df)

    # 1. Coordinate Validity
    lat_invalid = df[(df["latitude"] < -90.0) | (df["latitude"] > 90.0)]
    lon_invalid = df[(df["longitude"] < -180.0) | (df["longitude"] > 180.0)]

    # 2. Duplicate Timestamps within same storm
    dup_ts = df[df.duplicated(subset=["storm_id", "timestamp"], keep=False)]

    # 3. Negative Time Intervals
    neg_intervals = df[df["delta_hours"] < 0]

    # 4. Large Unexplained Movement (Speed > 115 km/h / ~62 knots translation speed)
    # Exclude delta_hours == 0
    moving_steps = df[df["delta_hours"] > 0].copy()

    # Approximate translation speed: haversine distance / delta_hours
    # We can use delta_lat and delta_lon
    # Approx distance: sqrt((dlat*111)^2 + (dlon*111*cos(lat))^2)
    mean_lat_rad = np.radians(moving_steps["latitude"])
    dist_km = np.sqrt(
        (moving_steps["delta_lat"] * 111.0) ** 2 +
        (moving_steps["delta_lon"] * 111.0 * np.cos(mean_lat_rad)) ** 2
    )
    speed_kmh = dist_km / moving_steps["delta_hours"]
    moving_steps["speed_kmh"] = speed_kmh

    high_speed_threshold = 115.0  # ~62 knots translation speed
    suspicious_speed = moving_steps[moving_steps["speed_kmh"] > high_speed_threshold]

    # 5. Dateline Continuity Check (|delta_lon| > 180 is impossible if wrapped properly)
    dateline_leaks = df[df["delta_lon"].abs() > 180.0]

    # 6. Pressure sanity (pressure_hpa == 0)
    zero_pres = df[df["pressure_hpa"] == 0.0]

    track_quality = {
        "total_records_checked": total_records,
        "invalid_latitude_count": len(lat_invalid),
        "invalid_longitude_count": len(lon_invalid),
        "duplicate_timestamps_count": len(dup_ts),
        "negative_intervals_count": len(neg_intervals),
        "dateline_crossing_violations_count": len(dateline_leaks),
        "fake_zero_pressure_count": len(zero_pres),
        "high_translation_speed_count": len(suspicious_speed),
        "high_translation_speed_pct": round(len(suspicious_speed) / max(len(moving_steps), 1) * 100, 3),
        "max_translation_speed_kmh": round(float(speed_kmh.max()), 1) if len(moving_steps) > 0 else 0.0,
        "sample_suspicious_movement": suspicious_speed[["storm_id", "timestamp", "latitude", "longitude", "delta_hours", "speed_kmh"]].head(10).to_dict(orient="records") if len(suspicious_speed) > 0 else [],
    }

    logger.info(f"Track quality audit complete: {len(suspicious_speed):,} suspicious speed steps (>115 km/h) out of {len(moving_steps):,} movements.")
    return track_quality


def run_audit() -> Dict[str, Any]:
    INTERMEDIATE_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(CLEAN_CSV, low_memory=False)

    cross_audit = audit_cross_source_overlap(df)
    track_audit = audit_track_quality(df)

    audit_result = {
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "cross_source_overlap": cross_audit,
        "track_quality": track_audit,
    }

    with open(OUTPUT_AUDIT_JSON, "w", encoding="utf-8") as f:
        json.dump(audit_result, f, indent=2)

    logger.info(f"Saved complete audit report to: {OUTPUT_AUDIT_JSON}")
    return audit_result


if __name__ == "__main__":
    run_audit()
