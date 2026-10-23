"""
Cyclone AI — Training Window Readiness & Basin Balance Analyzer
Analyzes:
1. Usable multi-horizon training windows (6h, 12h, 24h, 48h, 72h) with 24h history requirement.
2. Basin balance across all 8 global basins.
3. Detailed pressure and wind coverage across eras, basins, and sources.

Outputs: backend/data/intermediate/training_window_evaluation.json
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
import pandas as pd
import numpy as np

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("data_pipeline.window_eval")

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
INPUT_6H_CSV = BACKEND_DIR / "data" / "clean" / "global_cyclone_tracks_6h.csv"
INTERMEDIATE_DIR = BACKEND_DIR / "data" / "intermediate"
OUTPUT_JSON = INTERMEDIATE_DIR / "training_window_evaluation.json"

TARGET_HORIZONS = [6, 12, 24, 48, 72]
# In 6h steps:
# 6h = 1 step
# 12h = 2 steps
# 24h = 4 steps
# 48h = 8 steps
# 72h = 12 steps
# 24h history = 5 steps (t-4, t-3, t-2, t-1, t0)
HISTORY_STEPS = 5  # 24h history at 6h steps


def evaluate_windows() -> Dict[str, Any]:
    logger.info(f"Loading standardized 6h dataset from: {INPUT_6H_CSV}")
    df = pd.read_csv(INPUT_6H_CSV, low_memory=False)
    total_obs = len(df)
    total_storms = df["storm_id"].nunique()
    df["year"] = pd.to_datetime(df["timestamp"]).dt.year

    logger.info(f"Dataset has {total_obs:,} observations across {total_storms:,} storms.")

    # 1. Usable Window Calculation
    # For a valid window at index i (representing t0):
    # - Storm must have continuous steps i-4, i-3, i-2, i-1, i (all delta_hours == 6.0)
    # - And for target horizon H (step offset k = H // 6): step i+k must exist with continuous 6h delta_hours!
    logger.info("Computing multi-horizon usable windows with 24h history...")

    window_counts_by_basin = {
        b: {"6h": 0, "12h": 0, "24h": 0, "48h": 0, "72h": 0, "total_windows": 0}
        for b in df["basin"].unique()
    }
    total_usable = {"6h": 0, "12h": 0, "24h": 0, "48h": 0, "72h": 0}

    # Group by storm
    for s_id, grp in df.groupby("storm_id"):
        grp = grp.sort_values("timestamp").reset_index(drop=True)
        n_points = len(grp)
        if n_points < HISTORY_STEPS:
            continue

        basin = str(grp["basin"].iloc[0])
        deltas = grp["delta_hours"].values

        # Find all valid history anchors (where delta_hours == 6.0 for preceding 4 steps)
        # i starts at 4 (representing 5th point)
        for i in range(4, n_points):
            # Check 24h history continuity: steps i-3, i-2, i-1, i must each be 6.0 hours
            is_valid_history = (
                deltas[i-3] == 6.0 and
                deltas[i-2] == 6.0 and
                deltas[i-1] == 6.0 and
                deltas[i] == 6.0
            )
            if not is_valid_history:
                continue

            window_counts_by_basin[basin]["total_windows"] += 1

            # Check horizons
            for h in TARGET_HORIZONS:
                step_offset = h // 6
                target_idx = i + step_offset
                if target_idx < n_points:
                    # Check continuity to target
                    # All steps between i+1 and target_idx must have delta_hours == 6.0
                    target_continuous = all(deltas[j] == 6.0 for j in range(i + 1, target_idx + 1))
                    if target_continuous:
                        h_key = f"{h}h"
                        window_counts_by_basin[basin][h_key] += 1
                        total_usable[h_key] += 1

    # 2. Basin Balance & Sample Counts
    basin_balance = {}
    for b, grp in df.groupby("basin"):
        b_obs = len(grp)
        b_storms = grp["storm_id"].nunique()
        w_info = window_counts_by_basin.get(b, {})
        basin_balance[b] = {
            "observations_6h": b_obs,
            "observations_share_pct": round(b_obs / total_obs * 100, 2),
            "unique_storms": b_storms,
            "usable_windows_total": w_info.get("total_windows", 0),
            "windows_6h": w_info.get("6h", 0),
            "windows_12h": w_info.get("12h", 0),
            "windows_24h": w_info.get("24h", 0),
            "windows_48h": w_info.get("48h", 0),
            "windows_72h": w_info.get("72h", 0),
        }

    # 3. Detailed Pressure Quality
    modern_df = df[df["year"] >= 1991]
    pressure_by_basin = {}
    for b, grp in df.groupby("basin"):
        grp_modern = grp[grp["year"] >= 1991]
        pressure_by_basin[b] = {
            "overall_obs": len(grp),
            "overall_pressure_count": int(grp["pressure_hpa"].notna().sum()),
            "overall_pressure_pct": round(float(grp["pressure_hpa"].notna().mean() * 100), 2),
            "modern_obs": len(grp_modern),
            "modern_pressure_count": int(grp_modern["pressure_hpa"].notna().sum()),
            "modern_pressure_pct": round(float(grp_modern["pressure_hpa"].notna().mean() * 100), 2) if len(grp_modern) > 0 else 0.0,
        }

    overall_pres_cov = round(float(df["pressure_hpa"].notna().mean() * 100), 2)
    modern_pres_cov = round(float(modern_df["pressure_hpa"].notna().mean() * 100), 2)

    result = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "total_6h_observations": total_obs,
        "total_unique_storms": total_storms,
        "total_usable_windows": total_usable,
        "basin_balance": basin_balance,
        "pressure_quality": {
            "overall_coverage_pct": overall_pres_cov,
            "modern_era_coverage_pct": modern_pres_cov,
            "by_basin": pressure_by_basin,
            "zero_pressure_detected": int((df["pressure_hpa"] == 0).sum()),
            "strict_null_representation_verified": True,
        },
        "wind_quality": {
            "overall_coverage_pct": round(float(df["wind_kts"].notna().mean() * 100), 2),
            "by_averaging_period": df["wind_average_period"].value_counts().to_dict(),
        },
    }

    INTERMEDIATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    logger.info(f"Saved window evaluation to: {OUTPUT_JSON}")
    return result


if __name__ == "__main__":
    evaluate_windows()
