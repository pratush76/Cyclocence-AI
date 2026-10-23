"""
Generate and serialize multi-horizon historical track predictions for all unseen test cyclones (2001-2008).
Saves output to backend/data/evaluation/model_tracked_cyclones.json.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
import joblib
import numpy as np
import pandas as pd

from app.ml.dataset import (
    DEFAULT_SEQ_LEN,
    FEATURE_NAMES,
    HORIZON_HOURS,
    NUM_FEATURES,
    haversine_distance,
    unwrap_lon_diff,
)
from app.ml.train_track_model import flatten_and_impute_features, wrap_longitude

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.gen_test_preds")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
CLEAN_CSV_PATH = BASE_DIR / "data" / "clean" / "historical_tracks_clean.csv"
MODEL_DIR = BASE_DIR / "ml_models" / "track"
OUTPUT_JSON_PATH = BASE_DIR / "data" / "evaluation" / "model_tracked_cyclones.json"


def generate_test_predictions() -> Dict[str, Any]:
    logger.info("Loading cleaned historical tracks...")
    df = pd.read_csv(CLEAN_CSV_PATH)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)

    # Filter to unseen test storms only
    test_df = df[df["YEAR"] >= 2001].copy()
    logger.info(f"Loaded {len(test_df)} observations across {test_df['storm_id'].nunique()} unseen test storms.")

    # Load all 5 horizon models
    horizons = ["6h", "12h", "24h", "48h", "72h"]
    models = {}
    for h in horizons:
        model_path = MODEL_DIR / f"track_{h}.joblib"
        models[h] = joblib.load(model_path)
    logger.info(f"Successfully loaded {len(models)} horizon models.")

    median_pressure = models["6h"]["pressure_impute_val"]

    tracked_cyclones: List[Dict[str, Any]] = []

    for sid, storm_grp in test_df.groupby("storm_id", sort=False):
        grp = storm_grp.sort_values("timestamp").reset_index(drop=True)
        if len(grp) < DEFAULT_SEQ_LEN:
            continue

        storm_name = str(grp["NAME"].iloc[0])
        basin = str(grp["BASIN"].iloc[0])
        year = int(grp["YEAR"].iloc[0])

        # Actual complete track points for map polyline visualization
        actual_full_track = []
        for _, row in grp.iterrows():
            actual_full_track.append({
                "timestamp": row["timestamp"].isoformat(),
                "latitude": float(row["LAT"]),
                "longitude": float(row["LONG"]),
                "wind_kts": float(row["wind_kts"]),
                "wind_kmh": float(row["wind_kmh"]),
                "pressure_hpa": float(row["pressure_hpa"]) if pd.notna(row["pressure_hpa"]) else None,
            })

        ts_map = {row["timestamp"]: idx for idx, row in grp.iterrows()}

        # Find best evaluation anchor sequence for this storm (e.g. at or near peak intensity with maximum future horizon coverage)
        valid_anchors = []
        for i in range(DEFAULT_SEQ_LEN - 1, len(grp)):
            win = grp.iloc[i - DEFAULT_SEQ_LEN + 1 : i + 1]
            t0 = win.iloc[0]["timestamp"]
            t3 = win.iloc[3]["timestamp"]
            if (t3 - t0).total_seconds() != 3 * 21600:
                continue

            # Count available future horizons
            coverage_count = 0
            for h in horizons:
                tgt_time = t3 + pd.Timedelta(hours=HORIZON_HOURS[h])
                if tgt_time in ts_map:
                    coverage_count += 1

            valid_anchors.append({
                "anchor_idx": i,
                "coverage_count": coverage_count,
                "anchor_wind_kts": float(win.iloc[3]["wind_kts"]),
                "anchor_time": t3,
            })

        if not valid_anchors:
            continue

        # Sort anchors prioritizing horizon coverage, then peak wind intensity
        valid_anchors.sort(key=lambda a: (-a["coverage_count"], -a["anchor_wind_kts"]))
        best_anchor_info = valid_anchors[0]
        anchor_i = best_anchor_info["anchor_idx"]

        win = grp.iloc[anchor_i - DEFAULT_SEQ_LEN + 1 : anchor_i + 1]
        t0 = win.iloc[0]["timestamp"]
        t3 = win.iloc[3]["timestamp"]
        anchor_lat = float(win.iloc[3]["LAT"])
        anchor_lon = float(win.iloc[3]["LONG"])

        # Construct input sequence tensor (1, 4, 11)
        win_arr = np.zeros((1, DEFAULT_SEQ_LEN, NUM_FEATURES), dtype=np.float32)
        for s in range(DEFAULT_SEQ_LEN):
            row = win.iloc[s]
            p_val = float(row["pressure_hpa"]) if pd.notna(row["pressure_hpa"]) else np.nan
            win_arr[0, s, :] = [
                float(row["LAT"]),
                float(row["LONG"]),
                float(row["wind_kts"]),
                float(row["wind_kmh"]),
                p_val,
                float(row["translation_speed_kmh"]) if pd.notna(row["translation_speed_kmh"]) else 0.0,
                float(row["movement_direction_sin"]) if pd.notna(row["movement_direction_sin"]) else 0.0,
                float(row["movement_direction_cos"]) if pd.notna(row["movement_direction_cos"]) else 1.0,
                float(row["delta_hours"]) if pd.notna(row["delta_hours"]) else 6.0,
                float(row["latitude_change"]) if pd.notna(row["latitude_change"]) else 0.0,
                float(row["longitude_change"]) if pd.notna(row["longitude_change"]) else 0.0,
            ]

        flat_x, _ = flatten_and_impute_features(win_arr, median_pressure)

        # Generate predictions for all horizons
        horizon_results: Dict[str, Any] = {}
        model_track_points: List[Dict[str, Any]] = [
            {
                "horizon": "0h",
                "hours_ahead": 0,
                "timestamp": t3.isoformat(),
                "predicted_lat": anchor_lat,
                "predicted_lon": anchor_lon,
                "actual_lat": anchor_lat,
                "actual_lon": anchor_lon,
                "error_km": 0.0,
                "persistence_error_km": 0.0,
                "improvement_pct": 0.0,
                "is_available": True,
            }
        ]

        for h in horizons:
            h_hours = HORIZON_HOURS[h]
            m = models[h]
            dlat = float(m["lat_model"].predict(flat_x)[0])
            dlon = float(m["lon_model"].predict(flat_x)[0])

            pred_lat = float(np.clip(anchor_lat + dlat, -90.0, 90.0))
            pred_lon = float(wrap_longitude(anchor_lon + dlon))

            target_time = t3 + pd.Timedelta(hours=h_hours)
            if target_time in ts_map:
                tgt_row = grp.iloc[ts_map[target_time]]
                act_lat = float(tgt_row["LAT"])
                act_lon = float(tgt_row["LONG"])
                act_wind_kts = float(tgt_row["wind_kts"])

                err_km = float(haversine_distance(pred_lat, pred_lon, act_lat, act_lon))
                pers_err_km = float(haversine_distance(anchor_lat, anchor_lon, act_lat, act_lon))
                imp_pct = float(((pers_err_km - err_km) / pers_err_km * 100.0) if pers_err_km > 0 else 0.0)

                h_data = {
                    "horizon": h,
                    "hours_ahead": h_hours,
                    "target_timestamp": target_time.isoformat(),
                    "predicted_lat": round(pred_lat, 2),
                    "predicted_lon": round(pred_lon, 2),
                    "actual_lat": round(act_lat, 2),
                    "actual_lon": round(act_lon, 2),
                    "actual_wind_kts": act_wind_kts,
                    "error_km": round(err_km, 1),
                    "persistence_error_km": round(pers_err_km, 1),
                    "improvement_pct": round(imp_pct, 1),
                    "is_available": True,
                }
            else:
                h_data = {
                    "horizon": h,
                    "hours_ahead": h_hours,
                    "target_timestamp": target_time.isoformat(),
                    "predicted_lat": round(pred_lat, 2),
                    "predicted_lon": round(pred_lon, 2),
                    "actual_lat": None,
                    "actual_lon": None,
                    "actual_wind_kts": None,
                    "error_km": None,
                    "persistence_error_km": None,
                    "improvement_pct": None,
                    "is_available": False,
                }

            horizon_results[h] = h_data
            model_track_points.append(h_data)

        # Compute summary errors across valid horizons for this storm
        valid_errs = [h_data["error_km"] for h_data in horizon_results.values() if h_data["error_km"] is not None]
        mean_storm_err = round(float(np.mean(valid_errs)), 1) if valid_errs else None

        tracked_cyclones.append({
            "storm_id": sid,
            "name": storm_name,
            "year": year,
            "basin": basin,
            "display_title": f"{storm_name} · {year} ({basin})",
            "initial_time": t3.isoformat(),
            "initial_latitude": round(anchor_lat, 2),
            "initial_longitude": round(anchor_lon, 2),
            "mean_track_error_km": mean_storm_err,
            "horizons": horizon_results,
            "model_track_points": model_track_points,
            "actual_full_track": actual_full_track,
        })

    # Sort storms: popular / high-profile first (e.g. Katrina, Wilma, Ivan, Cosme, Polo, Gil, Dolores, Humberto)
    priority_names = ["COSME", "POLO", "GIL", "DOLORES", "HUMBERTO", "KATRINA", "IVAN", "WILMA", "RITA", "CHARLEY", "DEAN", "FELIX"]
    
    def sort_key(c: Dict[str, Any]):
        name = c["name"].upper()
        if name in priority_names:
            return (0, priority_names.index(name))
        return (1, -c["year"], c["name"])

    tracked_cyclones.sort(key=sort_key)

    OUTPUT_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "metadata": {
            "mode": "OFFLINE HISTORICAL MODEL EVALUATION",
            "model_type": "Multi-Horizon HistGradientBoostingRegressor",
            "dataset_split": "Unseen Test Set (2001-2008)",
            "total_tracked_storms": len(tracked_cyclones),
            "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        },
        "cyclones": tracked_cyclones,
    }

    with open(OUTPUT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    logger.info(f"Exported {len(tracked_cyclones)} historical model-tracked cyclones to {OUTPUT_JSON_PATH}")
    return payload


if __name__ == "__main__":
    generate_test_predictions()
