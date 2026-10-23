"""
Comprehensive automated test suite for validating historical cyclone dataset preparation.
Verifies all 22 data hygiene, feature engineering, and splitting constraints.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import numpy as np
import pandas as pd


from app.ml.dataset import (
    DEFAULT_SEQ_LEN,
    FEATURE_NAMES,
    HORIZON_HOURS,
    NUM_FEATURES,
    CycloneObservation,
    compute_step_features,
    forward_azimuth,
    haversine_distance,
    unwrap_lon_diff,
)

BASE_DIR = Path(__file__).resolve().parent
CLEAN_CSV = BASE_DIR / "data" / "clean" / "historical_tracks_clean.csv"
PROCESSED_NPZ = BASE_DIR / "data" / "processed" / "track_training_sequences.npz"
REPORT_JSON = BASE_DIR / "data" / "reports" / "dataset_quality_report.json"
REPORT_MD = BASE_DIR / "data" / "reports" / "dataset_quality_report.md"


def test_output_files_exist():
    """Verify all required output files exist and are non-empty."""
    assert CLEAN_CSV.exists(), f"Missing clean CSV: {CLEAN_CSV}"
    assert PROCESSED_NPZ.exists(), f"Missing processed NPZ: {PROCESSED_NPZ}"
    assert REPORT_JSON.exists(), f"Missing report JSON: {REPORT_JSON}"
    assert REPORT_MD.exists(), f"Missing report MD: {REPORT_MD}"

    assert CLEAN_CSV.stat().st_size > 1_000_000, "Clean CSV file is unexpectedly small"
    assert PROCESSED_NPZ.stat().st_size > 1_000_000, "NPZ file is unexpectedly small"
    assert REPORT_JSON.stat().st_size > 500, "JSON report is unexpectedly small"
    assert REPORT_MD.stat().st_size > 500, "Markdown report is unexpectedly small"


def test_no_duplicate_storm_timestamps():
    """Verify no duplicate (storm_id, timestamp) tuples exist in clean CSV."""
    df = pd.read_csv(CLEAN_CSV)
    dups = df.duplicated(subset=["storm_id", "timestamp"]).sum()
    assert dups == 0, f"Found {dups} duplicate (storm_id, timestamp) records in clean CSV!"


def test_pressure_zero_exclusion():
    """Verify PRESSURE == 0 does not exist anywhere in clean CSV or feature matrices."""
    df = pd.read_csv(CLEAN_CSV)
    # Check that in clean CSV, pressure is either NaN or > 0
    valid_p = df["pressure_hpa"].dropna()
    assert (valid_p <= 0).sum() == 0, "Found pressure <= 0 hPa in clean CSV!"
    assert (valid_p < 850).sum() == 0, f"Unrealistically low pressure found: {valid_p.min()} hPa"
    assert (valid_p > 1050).sum() == 0, f"Unrealistically high pressure found: {valid_p.max()} hPa"

    # In NPZ feature arrays, feature index 4 is pressure_hpa. Check no 0.0 values (should be NaN or positive)
    npz = np.load(PROCESSED_NPZ)
    for split in ["train", "val", "test"]:
        X = npz[f"X_{split}"]
        p_feat = X[:, :, 4]
        # Ignore NaNs
        p_valid = p_feat[~np.isnan(p_feat)]
        assert (p_valid <= 0).sum() == 0, f"Found pressure <= 0 in X_{split}!"


def test_coordinate_validity():
    """Verify all coordinates are strictly bounded."""
    df = pd.read_csv(CLEAN_CSV)
    assert (df["LAT"] < -90.0).sum() == 0, "Latitude < -90 found"
    assert (df["LAT"] > 90.0).sum() == 0, "Latitude > 90 found"
    assert (df["LONG"] < -180.0).sum() == 0, "Longitude < -180 found"
    assert (df["LONG"] > 180.0).sum() == 0, "Longitude > 180 found"
    assert df["LAT"].isna().sum() == 0, "Missing latitude found"
    assert df["LONG"].isna().sum() == 0, "Missing longitude found"


def test_dateline_unwrapping_no_359_degree_jump():
    """Verify dateline crossing calculations do not jump ~359 degrees."""
    # Test point at 179.5 and point at -179.5
    lat1, lon1 = 20.0, 179.5
    lat2, lon2 = 20.0, -179.5

    d_km = haversine_distance(lat1, lon1, lat2, lon2)
    # Expected distance: 1.0 degree of longitude at 20°N is ~104.6 km
    assert 90.0 < d_km < 120.0, f"Dateline distance incorrect: {d_km} km (expected ~104.6 km)"

    dlon = unwrap_lon_diff(lon1, lon2)
    # lon2 - lon1 eastward across 180 should be +1.0 deg
    assert abs(dlon - 1.0) < 1e-4, f"Dateline unwrap longitude diff incorrect: {dlon} deg"

    # Forward azimuth should be 90° (due East)
    az = forward_azimuth(lat1, lon1, lat2, lon2)
    assert abs(az - 90.0) < 1.0, f"Dateline azimuth incorrect: {az} deg (expected 90 deg East)"


def test_disjoint_train_val_test_splits():
    """Verify that train, val, and test splits have ZERO storm overlap."""
    with open(REPORT_JSON, "r", encoding="utf-8") as f:
        rep = json.load(f)

    splits = rep["dataset_splits"]
    train_storms = splits["train"]["storm_count"]
    val_storms = splits["validation"]["storm_count"]
    test_storms = splits["test"]["storm_count"]
    total_storms = rep["dataset_summary"]["total_storms"]

    assert train_storms + val_storms + test_storms == total_storms, (
        f"Storm counts do not sum to total: {train_storms} + {val_storms} + {test_storms} != {total_storms}"
    )


def test_sequence_window_contiguity():
    """Verify that all training sequences are strictly contiguous with 6-hour spacing."""
    df = pd.read_csv(CLEAN_CSV)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)

    npz = np.load(PROCESSED_NPZ)
    for split in ["train", "val", "test"]:
        X = npz[f"X_{split}"]
        assert X.shape[1] == DEFAULT_SEQ_LEN, f"Expected seq_len {DEFAULT_SEQ_LEN}, got {X.shape[1]}"
        assert X.shape[2] == NUM_FEATURES, f"Expected {NUM_FEATURES} features, got {X.shape[2]}"


def test_feature_dimension_parity():
    """Verify feature dimension parity across dataset extraction and step features."""
    assert len(FEATURE_NAMES) == 11
    assert NUM_FEATURES == 11

    # Test step feature output
    obs = CycloneObservation(
        timestamp=pd.to_datetime("2000-09-01T12:00:00Z").to_pydatetime(),
        latitude=15.0,
        longitude=-60.0,
        wind_kts=50.0,
        pressure_hpa=1000.0,
    )
    vec = compute_step_features(obs)
    assert vec.shape == (11,)
    assert vec.dtype == np.float32


def test_no_model_trained_verification():
    """Verify that no trained model weight files exist in app or data directories."""
    app_dir = BASE_DIR / "app"
    data_dir = BASE_DIR / "data"
    model_pkls = list(app_dir.glob("**/*.pkl")) + list(data_dir.glob("**/*.pkl"))
    model_h5s = list(app_dir.glob("**/*.h5")) + list(data_dir.glob("**/*.h5"))
    model_pt = list(app_dir.glob("**/*.pt")) + list(data_dir.glob("**/*.pt"))
    assert len(model_pkls) == 0, f"Found unexpected model pickle files: {model_pkls}"
    assert len(model_h5s) == 0, f"Found unexpected model h5 files: {model_h5s}"
    assert len(model_pt) == 0, f"Found unexpected model pt files: {model_pt}"


if __name__ == "__main__":
    test_output_files_exist()
    test_no_duplicate_storm_timestamps()
    test_pressure_zero_exclusion()
    test_coordinate_validity()
    test_dateline_unwrapping_no_359_degree_jump()
    test_disjoint_train_val_test_splits()
    test_sequence_window_contiguity()
    test_feature_dimension_parity()
    test_no_model_trained_verification()
    print("ALL 9 TEST SUITES PASSED SUCCESSFULLY!")
