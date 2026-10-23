"""
Verification test suite for ML Phase 2: Cyclone Track Model Training and Evaluation.
"""

from __future__ import annotations

import json
from pathlib import Path
import joblib
import numpy as np

BASE_DIR = Path(__file__).resolve().parent
MODEL_DIR = BASE_DIR / "ml_models" / "track"
PLOTS_DIR = BASE_DIR / "data" / "reports" / "track_predictions"
REPORT_JSON = BASE_DIR / "data" / "reports" / "ml_track_evaluation_report.json"
REPORT_MD = BASE_DIR / "data" / "reports" / "ml_track_evaluation_report.md"


def test_models_exist_and_load():
    horizons = ["6h", "12h", "24h", "48h", "72h"]
    for h in horizons:
        p = MODEL_DIR / f"track_{h}.joblib"
        assert p.exists(), f"Missing model: {p}"
        bundle = joblib.load(p)
        assert "lat_model" in bundle
        assert "lon_model" in bundle
        assert bundle["horizon"] == h
        assert bundle["target_representation"] == "delta_lat_delta_lon"
        assert bundle["num_features"] == 52


def test_metadata_and_schema_exist():
    schema_path = MODEL_DIR / "feature_schema.json"
    meta_path = MODEL_DIR / "training_metadata.json"
    assert schema_path.exists(), "Missing feature_schema.json"
    assert meta_path.exists(), "Missing training_metadata.json"

    with open(schema_path, "r", encoding="utf-8") as f:
        schema = json.load(f)
        assert schema["num_features"] == 52
        assert len(schema["input_feature_names"]) == 52

    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
        assert meta["data_split_rules"]["test_storms"] == 247
        assert meta["data_split_rules"]["train_storms"] == 1739


def test_plots_exist():
    assert (PLOTS_DIR / "horizon_error_comparison.png").exists()
    assert (PLOTS_DIR / "test_track_comparisons.png").exists()


def test_all_horizons_beat_persistence():
    with open(REPORT_JSON, "r", encoding="utf-8") as f:
        rep = json.load(f)

    for h in ["6h", "12h", "24h", "48h", "72h"]:
        comp = rep["horizon_evaluations"][h]["comparison"]
        assert comp["ml_beats_persistence"] == "YES", f"ML did not beat persistence at {h}!"
        assert comp["improvement_km"] > 0, f"No positive improvement at {h}"
        assert comp["windows_beating_persistence_pct"] > 80.0, f"Less than 80% windows beat persistence at {h}"


if __name__ == "__main__":
    test_models_exist_and_load()
    test_metadata_and_schema_exist()
    test_plots_exist()
    test_all_horizons_beat_persistence()
    print("ALL PHASE 2 TRACK MODEL TESTS PASSED SUCCESSFULLY!")
