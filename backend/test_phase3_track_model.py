"""
Verification Test Suite for Phase 3.2: Multi-Horizon Cyclone Track Model Training.
Validates:
1. Model artifacts integrity and 211-feature dimensionality.
2. Metadata, schema hash, and training configuration.
3. Chronological storm-level partition disjointness (0 leakage).
4. Statistical performance superiority over kinematic persistence baseline across all 5 horizons.
5. Completeness of the 15-section markdown evaluation report.
"""

from __future__ import annotations

import json
from pathlib import Path
import joblib
import numpy as np

BASE_DIR = Path(__file__).resolve().parent
MODEL_DIR = BASE_DIR / "ml_models" / "track"
META_JSON = MODEL_DIR / "model_metadata.json"
SCHEMA_USED_JSON = MODEL_DIR / "feature_schema_used.json"
SCHEMA_DEF_JSON = BASE_DIR / "data" / "processed" / "ml" / "track_feature_schema.json"
REPORT_MD = BASE_DIR / "data" / "processed" / "ml" / "model_training_report.md"

HORIZONS = ["6h", "12h", "24h", "48h", "72h"]


def test_models_exist_and_load():
    """Verify all 5 horizon model bundles exist, load properly, and enforce 211 features."""
    for h in HORIZONS:
        p = MODEL_DIR / f"track_{h}.joblib"
        assert p.exists(), f"Missing model artifact: {p}"
        bundle = joblib.load(p)
        assert "lat_model" in bundle, f"Missing lat_model in {h}"
        assert "lon_model" in bundle, f"Missing lon_model in {h}"
        assert bundle["horizon"] == h
        assert bundle["target_representation"] == "delta_lat_delta_lon"
        assert bundle["num_features"] == 211, f"Expected 211 features in {h}, got {bundle['num_features']}"
        assert len(bundle["feature_names"]) == 211
        assert bundle["trained_samples"] > 150000, f"Unexpectedly low trained samples: {bundle['trained_samples']}"


def test_metadata_and_schema_integrity():
    """Verify metadata and schema files are synchronized."""
    assert META_JSON.exists(), f"Missing: {META_JSON}"
    assert SCHEMA_USED_JSON.exists(), f"Missing: {SCHEMA_USED_JSON}"
    assert SCHEMA_DEF_JSON.exists(), f"Missing: {SCHEMA_DEF_JSON}"

    with open(META_JSON, "r", encoding="utf-8") as f:
        meta = json.load(f)

    with open(SCHEMA_USED_JSON, "r", encoding="utf-8") as f:
        schema_used = json.load(f)

    with open(SCHEMA_DEF_JSON, "r", encoding="utf-8") as f:
        schema_def = json.load(f)

    assert meta["total_input_features"] == 211
    assert schema_used["feature_count"] == 211
    assert len(schema_def["feature_order"]) == 211
    assert schema_used["feature_order"] == schema_def["feature_order"]
    assert meta["feature_schema_sha256"] == schema_used["feature_schema_sha256"]


def test_leakage_and_splits():
    """Verify partition rules and zero cross-split storm leakage."""
    with open(META_JSON, "r", encoding="utf-8") as f:
        meta = json.load(f)

    splits = meta["data_split"]
    assert splits["train_storms"] == 13712
    assert splits["val_storms"] == 611
    assert splits["test_storms"] == 801
    assert splits["train_val_overlap"] == 0, "Leakage detected between Train and Val"
    assert splits["train_test_overlap"] == 0, "Leakage detected between Train and Test"
    assert splits["val_test_overlap"] == 0, "Leakage detected between Val and Test"


def test_all_horizons_beat_persistence():
    """Verify that ML model outperforms kinematic motion persistence at every horizon."""
    with open(META_JSON, "r", encoding="utf-8") as f:
        meta = json.load(f)

    evals = meta["horizon_evaluations"]
    for h in HORIZONS:
        assert h in evals, f"Missing horizon evaluation for {h}"
        h_eval = evals[h]
        assert h_eval["ml_beats_persistence"] is True, f"ML failed to beat persistence at +{h}!"
        assert h_eval["improvement_vs_motion_km"] > 0, f"No positive km improvement at +{h}"
        assert h_eval["improvement_vs_motion_pct"] > 0, f"No positive % improvement at +{h}"
        assert h_eval["win_rate_vs_motion_pct"] > 50.0, f"Win rate <= 50% at +{h}"
        print(
            f"  [PASS +{h}] Motion Persistence: {h_eval['motion_persistence_mean_km']:.1f} km | "
            f"ML: {h_eval['ml_mean_km']:.1f} km | Improvement: +{h_eval['improvement_vs_motion_km']:.1f} km "
            f"(+{h_eval['improvement_vs_motion_pct']:.1f}%) | Win Rate: {h_eval['win_rate_vs_motion_pct']:.1f}%"
        )


def test_report_completeness():
    """Verify that the 15-section report exists and covers all required topics."""
    assert REPORT_MD.exists(), f"Missing report: {REPORT_MD}"
    content = REPORT_MD.read_text(encoding="utf-8")

    required_sections = [
        "## 1. Dataset Summary",
        "## 2. Split Summary",
        "## 3. Model Architecture",
        "## 4. Feature Count",
        "## 5. Horizon-by-Horizon Sample Counts",
        "## 6. Training Configuration",
        "## 7. Validation Results",
        "## 8. Final Test Results",
        "## 9. Persistence Baseline Results",
        "## 10. ML vs Baseline Comparison",
        "## 11. Storm-Level Evaluation",
        "## 12. Basin-Level Test Results",
        "## 13. Missing-Data Effects",
        "## 14. Warnings, Operating Envelopes, and Limitations",
        "## 15. Exact Paths of Saved Models & Artifacts",
    ]
    for sec in required_sections:
        assert sec in content, f"Report missing section: {sec}"

    assert "MODEL_TRAINING_COMPLETE" in content
    assert "OFFLINE HISTORICAL TEST EVALUATION ONLY" in content
    assert "Insufficient data" in content  # South Atlantic


if __name__ == "__main__":
    print("Running Phase 3.2 Verification Tests...")
    test_models_exist_and_load()
    print("[1/5] Models exist and load with 211 features: PASS")
    test_metadata_and_schema_integrity()
    print("[2/5] Metadata and schema integrity: PASS")
    test_leakage_and_splits()
    print("[3/5] Zero-leakage partitions: PASS")
    test_all_horizons_beat_persistence()
    print("[4/5] All horizons beat persistence: PASS")
    test_report_completeness()
    print("[5/5] Report completeness (15 sections): PASS")
    print("\nALL PHASE 3.2 VERIFICATION TESTS PASSED SUCCESSFULLY!")
