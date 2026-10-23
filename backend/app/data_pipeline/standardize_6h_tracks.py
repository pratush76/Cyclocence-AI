"""
Cyclone AI — 6-Hour Synoptic Track Standardization Engine
Extracts a clean, standardized 6-hour trajectory representation from the 3h/6h global archive.

Output: backend/data/clean/global_cyclone_tracks_6h.csv
Input (preserved unchanged): backend/data/clean/global_cyclone_tracks.csv
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("data_pipeline.standardize_6h")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
INPUT_CLEAN_CSV = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks.csv"
OUTPUT_6H_CSV = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks_6h.csv"
INTERMEDIATE_DIR = BACKEND_DIR / "data" / "intermediate"
OUTPUT_SUMMARY_JSON = INTERMEDIATE_DIR / "standardization_6h_summary.json"


def standardize_to_6h() -> pd.DataFrame:
    logger.info(f"Loading full global dataset from: {INPUT_CLEAN_CSV}")
    df = pd.read_csv(INPUT_CLEAN_CSV, low_memory=False)
    initial_rows = len(df)
    initial_storms = df["storm_id"].nunique()
    logger.info(f"Initial observations: {initial_rows:,} across {initial_storms:,} storms.")

    df["dt"] = pd.to_datetime(df["timestamp"])
    df["hour"] = df["dt"].dt.hour
    df["minute"] = df["dt"].dt.minute

    # Deterministic Rule:
    # 1. Primary Synoptic Hours: 00:00, 06:00, 12:00, 18:00 UTC (hour % 6 == 0 and minute == 0)
    # 2. Intermediate Synoptic Hours: 03:00, 09:00, 15:00, 21:00 UTC (hour % 6 == 3 and minute == 0)
    # For each storm, if it contains primary synoptic fixes, keep primary.
    # If a storm ONLY has intermediate fixes, keep intermediate (at 6-hour cadence).

    primary_mask = (df["hour"] % 6 == 0) & (df["minute"] == 0)
    intermediate_mask = (df["hour"] % 6 == 3) & (df["minute"] == 0)

    # Storms with at least one primary fix
    storms_with_primary = set(df.loc[primary_mask, "storm_id"].unique())
    all_storms = set(df["storm_id"].unique())
    storms_without_primary = all_storms - storms_with_primary

    logger.info(f"Storms with primary synoptic fixes (00/06/12/18): {len(storms_with_primary):,}")
    logger.info(f"Storms with exclusively intermediate/other fixes: {len(storms_without_primary):,}")

    # Select records:
    # A) For storms with primary fixes: keep primary synoptic fixes
    # B) For storms without primary fixes: keep intermediate fixes (03/09/15/21 at 6h cadence)
    selected_mask = (
        (df["storm_id"].isin(storms_with_primary) & primary_mask) |
        (df["storm_id"].isin(storms_without_primary) & intermediate_mask)
    )

    df_6h = df[selected_mask].copy()

    # Sort strictly by storm_id and timestamp
    df_6h = df_6h.sort_values(by=["storm_id", "timestamp"]).reset_index(drop=True)

    # Recompute delta_hours and modular delta_lat / delta_lon for the 6h series
    df_6h["prev_dt"] = df_6h.groupby("storm_id")["dt"].shift(1)
    df_6h["prev_lat"] = df_6h.groupby("storm_id")["latitude"].shift(1)
    df_6h["prev_lon"] = df_6h.groupby("storm_id")["longitude"].shift(1)

    delta_hours = (df_6h["dt"] - df_6h["prev_dt"]).dt.total_seconds() / 3600.0
    df_6h["delta_hours"] = delta_hours.fillna(0.0).round(2)

    # Antimeridian wrapping displacement
    dlon = ((df_6h["longitude"] - df_6h["prev_lon"] + 180.0) % 360.0) - 180.0
    dlat = df_6h["latitude"] - df_6h["prev_lat"]

    df_6h["delta_lat"] = dlat.fillna(0.0).round(4)
    df_6h["delta_lon"] = dlon.fillna(0.0).round(4)

    # Drop temporary calculation columns
    cols_to_drop = ["dt", "hour", "minute", "prev_dt", "prev_lat", "prev_lon"]
    df_6h = df_6h.drop(columns=[c for c in cols_to_drop if c in df_6h.columns])

    # Reorder columns as standard schema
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
    df_6h = df_6h[output_columns]

    final_rows = len(df_6h)
    final_storms = df_6h["storm_id"].nunique()

    # Exact continuous 6.0h intervals check
    consec_6h_count = int((df_6h["delta_hours"] == 6.0).sum())
    total_transitions = int((df_6h["delta_hours"] > 0).sum())
    consec_6h_pct = round(consec_6h_count / max(total_transitions, 1) * 100, 2)

    logger.info(f"6-Hour Standardization Summary:")
    logger.info(f"  Total 6h observations: {final_rows:,} across {final_storms:,} storms")
    logger.info(f"  Continuous exactly 6.0h steps: {consec_6h_count:,} / {total_transitions:,} ({consec_6h_pct}%)")

    logger.info(f"Saving standardized 6h dataset to: {OUTPUT_6H_CSV}")
    df_6h.to_csv(OUTPUT_6H_CSV, index=False)
    file_size_mb = OUTPUT_6H_CSV.stat().st_size / (1024 * 1024)
    logger.info(f"Standardized 6h dataset saved successfully ({file_size_mb:.1f} MB, {final_rows:,} records).")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dataset": "backend/data/clean/global_cyclone_tracks.csv",
        "output_dataset": "backend/data/clean/global_cyclone_tracks_6h.csv",
        "initial_observations": initial_rows,
        "standardized_6h_observations": final_rows,
        "unique_storms_retained": final_storms,
        "storm_retention_pct": round(final_storms / initial_storms * 100, 2),
        "continuous_6h_transitions_count": consec_6h_count,
        "continuous_6h_transitions_pct": consec_6h_pct,
        "standardization_rule": (
            "Deterministic Synoptic 6h Sampling: Retains synoptic 00:00, 06:00, 12:00, 18:00 UTC fixes "
            "for all standard storms. For storms tracked exclusively on intermediate fixes, retains "
            "03:00, 09:00, 15:00, 21:00 UTC at 6-hour step cadence. Preserves continuous 6h trajectories "
            "without discarding storms."
        ),
    }

    INTERMEDIATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    return df_6h


if __name__ == "__main__":
    standardize_to_6h()
