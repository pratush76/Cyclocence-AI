"""
Test Suite for Phase 4.2A — Live Inference Feature Parity & Adapter Audit.

Validates:
1. 211-feature mapping file integrity (backend/data/processed/ml/live_feature_mapping.json).
2. Live feature adapter produces exactly 211 ordered features matching schema.
3. Strict 24-hour history requirement (rejects < 5 points with structured state).
4. Missingness and NaN integrity (never zero-fills physical measurements).
5. Full compatibility with all 5 trained HistGradientBoosting track models:
   - track_6h.joblib
   - track_12h.joblib
   - track_24h.joblib
   - track_48h.joblib
   - track_72h.joblib
6. Real live active storm telemetry parsing (using actual NOAA NHC active cyclone observations).
"""

import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import math

from app.ml.dataset import FULL_FEATURE_NAMES, NUM_FULL_FEATURES
from app.ml.live_feature_adapter import live_feature_adapter, LiveFeatureAdapter

BASE_DIR = Path(__file__).resolve().parent
ML_DATA_DIR = BASE_DIR / "data" / "processed" / "ml"
MODEL_DIR = BASE_DIR / "ml_models" / "track"
SCHEMA_JSON = ML_DATA_DIR / "track_feature_schema.json"
MAPPING_JSON = ML_DATA_DIR / "live_feature_mapping.json"

HORIZONS = ["6h", "12h", "24h", "48h", "72h"]


def test_live_feature_mapping_file():
    """Verify live_feature_mapping.json covers all 211 features with required keys."""
    assert MAPPING_JSON.exists(), f"Missing mapping file: {MAPPING_JSON}"
    with open(MAPPING_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["total_features"] == 211
    mapping = data["mapping"]
    assert len(mapping) == 211

    # Check that every feature in FULL_FEATURE_NAMES is present
    for feat_name in FULL_FEATURE_NAMES:
        assert feat_name in mapping, f"Missing feature in mapping: {feat_name}"
        item = mapping[feat_name]
        assert "physical_meaning" in item
        assert "unit" in item
        assert "training_source" in item
        assert "live_source" in item
        assert "live_availability" in item
        assert "conversion_required" in item
        assert "safely_generable_at_inference" in item
        assert "missing_flag_required" in item


def test_insufficient_history_rejection():
    """Verify that fewer than 5 observations returns structured insufficient_history state."""
    adapter = LiveFeatureAdapter()

    # 0 observations
    res0 = adapter.prepare_inference_features([])
    assert res0["status"] == "insufficient_history"
    assert res0["available_steps"] == 0
    assert res0["feature_df"] is None

    # 3 observations
    obs3 = [
        {"latitude": 15.0, "longitude": -100.0, "timestamp": "0000 UTC SEP 20"},
        {"latitude": 15.5, "longitude": -100.5, "timestamp": "0600 UTC SEP 20"},
        {"latitude": 16.0, "longitude": -101.0, "timestamp": "1200 UTC SEP 20"},
    ]
    res3 = adapter.prepare_inference_features(obs3)
    assert res3["status"] == "insufficient_history"
    assert res3["available_steps"] == 3
    assert res3["required_steps"] == 5
    assert res3["feature_df"] is None
    assert "At least 5 sequential 6-hourly observations" in res3["message"]


def test_211_feature_generation_and_order():
    """Verify exact 211-feature matrix generation with exact schema ordering and dtypes."""
    adapter = LiveFeatureAdapter()

    # 5 synthetic test observations representing 24h history
    obs5 = [
        {"latitude": 14.0, "longitude": -100.0, "wind_speed": 65.0, "pressure": 1005.0, "timestamp": "t-24h"},
        {"latitude": 14.2, "longitude": -100.3, "wind_speed": 75.0, "pressure": 1002.0, "timestamp": "t-18h"},
        {"latitude": 14.5, "longitude": -100.7, "wind_speed": 85.0, "pressure": 998.0, "timestamp": "t-12h"},
        {"latitude": 14.8, "longitude": -101.0, "wind_speed": 100.0, "pressure": 990.0, "timestamp": "t-6h"},
        {"latitude": 15.1, "longitude": -101.4, "wind_speed": 120.0, "pressure": 980.0, "timestamp": "t0h"},
    ]

    # Live environmental sample at t0
    env_t0 = {
        "environmental_mslp_hpa": 1008.5,
        "surface_pressure_hpa": 1007.2,
        "u850_ms": -8.5,
        "v850_ms": 12.3,
        "u500_ms": -5.2,
        "v500_ms": 8.1,
        "t850_c": 19.2,
        "rh850_pct": 95.0,
        "z850_m": 1480.0,
        "z500_m": 5820.0,
        "vorticity850_s1": 4.5e-5,
        "vertical_wind_shear_kts": 14.2,
        "precipitation_mm": 5.0,
        "sst_c": 29.5,
    }

    res = adapter.prepare_inference_features(obs5, environmental_t0=env_t0)
    assert res["status"] == "ready"
    assert res["feature_count"] == 211
    df = res["feature_df"]
    assert df.shape == (1, 211)
    assert list(df.columns) == FULL_FEATURE_NAMES

    # Check t0 environmental values are populated
    assert math.isclose(df.loc[0, "t0h_environmental_mslp_hpa"], 1008.5, abs_tol=0.01)
    assert df.loc[0, "t0h_environmental_mslp_hpa_missing"] == 0.0
    assert math.isclose(df.loc[0, "t0h_sst_c"], 29.5, abs_tol=0.01)
    assert df.loc[0, "t0h_sst_c_missing"] == 0.0

    # Check t-24h environmental values are NaN with missing flag 1.0 (no arbitrary zero fill)
    assert np.isnan(df.loc[0, "t-24h_environmental_mslp_hpa"])
    assert df.loc[0, "t-24h_environmental_mslp_hpa_missing"] == 1.0

    # Check summary features
    assert df.loc[0, "has_environmental_t0"] == 1.0
    assert df.loc[0, "has_environmental_all_steps"] == 0.0
    assert math.isclose(df.loc[0, "net_lat_change_24h"], 15.1 - 14.0, abs_tol=0.01)
    assert math.isclose(df.loc[0, "net_lon_change_24h"], -101.4 - (-100.0), abs_tol=0.01)


def test_models_accept_feature_vector():
    """Verify that all 5 trained models accept the generated 211-feature DataFrame without error."""
    adapter = LiveFeatureAdapter()
    obs5 = [
        {"latitude": 14.0, "longitude": -100.0, "wind_speed": 65.0, "pressure": 1005.0, "timestamp": "t-24h"},
        {"latitude": 14.2, "longitude": -100.3, "wind_speed": 75.0, "pressure": 1002.0, "timestamp": "t-18h"},
        {"latitude": 14.5, "longitude": -100.7, "wind_speed": 85.0, "pressure": 998.0, "timestamp": "t-12h"},
        {"latitude": 14.8, "longitude": -101.0, "wind_speed": 100.0, "pressure": 990.0, "timestamp": "t-6h"},
        {"latitude": 15.1, "longitude": -101.4, "wind_speed": 120.0, "pressure": 980.0, "timestamp": "t0h"},
    ]
    res = adapter.prepare_inference_features(obs5)
    assert res["status"] == "ready"
    X = res["feature_df"]

    for h in HORIZONS:
        model_path = MODEL_DIR / f"track_{h}.joblib"
        assert model_path.exists(), f"Missing model: {model_path}"
        bundle = joblib.load(model_path)
        lat_model = bundle["lat_model"]
        lon_model = bundle["lon_model"]

        # Compatibility verification only (HistGradientBoosting predict)
        dlat_pred = lat_model.predict(X)
        dlon_pred = lon_model.predict(X)

        assert len(dlat_pred) == 1
        assert len(dlon_pred) == 1
        assert np.isfinite(dlat_pred[0]), f"Non-finite dlat for {h}"
        assert np.isfinite(dlon_pred[0]), f"Non-finite dlon for {h}"
        print(f"  [PASS {h}] Model Compatibility Verified. Sample delta: dLat={dlat_pred[0]:.2f} deg, dLon={dlon_pred[0]:.2f} deg")


def test_real_live_cyclone_telemetry_compatibility():
    """Verify that real live cyclone telemetry from active systems passes through the adapter."""
    from app.services.official_sources import get_all_active_official_cyclones
    import asyncio

    res = asyncio.run(get_all_active_official_cyclones())
    cyclones = res.get("cyclones", [])
    assert len(cyclones) > 0, "No live cyclones available for testing"

    adapter = LiveFeatureAdapter()

    for storm in cyclones:
        past = storm.past_track
        print(f"\nTesting real live storm: {storm.name} ({storm.id}) with {len(past)} track points")
        infer_res = adapter.prepare_inference_features(
            [p.dict() for p in past]
        )
        if len(past) >= 5:
            assert infer_res["status"] == "ready"
            assert infer_res["feature_count"] == 211
            X = infer_res["feature_df"]
            assert X.shape == (1, 211)
            print(f"  -> Generated 211-feature vector successfully for {storm.name}")
        else:
            assert infer_res["status"] == "insufficient_history"
            print(f"  -> Correctly identified insufficient history ({len(past)} < 5)")


if __name__ == "__main__":
    print("Running Phase 4.2A Verification Tests...")
    test_live_feature_mapping_file()
    print("[PASS] test_live_feature_mapping_file")
    test_insufficient_history_rejection()
    print("[PASS] test_insufficient_history_rejection")
    test_211_feature_generation_and_order()
    print("[PASS] test_211_feature_generation_and_order")
    test_models_accept_feature_vector()
    print("[PASS] test_models_accept_feature_vector")
    test_real_live_cyclone_telemetry_compatibility()
    print("[PASS] test_real_live_cyclone_telemetry_compatibility")
    print("\nALL PHASE 4.2A TESTS PASSED SUCCESSFULLY!")
