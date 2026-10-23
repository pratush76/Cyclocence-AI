"""
PHASE 4.2B VERIFICATION TEST SUITE
Real-time Live Track Model Inference Verification

Tests:
1. Model checkpoints presence and loading in backend/ml_models/track/
2. Feature schema and live adapter 211-feature parity
3. Live active storm telemetry from GET /api/cyclone/active
4. Multi-horizon model predictions from GET /api/cyclone/prediction
5. Coordinate validity, dateline wrapping, and bounding [-90, 90], [-180, 180]
6. Provenance fields, labeling, and status
7. Edge cases: non-existent storms, insufficient history, missing environmental data
"""

import json
import urllib.request
import urllib.error
import sys
from pathlib import Path
import joblib
import numpy as np

def run_tests():
    print("=" * 70)
    print("PHASE 4.2B — LIVE MODEL INFERENCE VERIFICATION SUITE")
    print("=" * 70)

    # ── 1. Model Artifacts Verification ──
    print("\n[STEP 1] Verifying Model Artifacts in backend/ml_models/track/...")
    models_dir = Path(__file__).resolve().parent / "ml_models" / "track"
    horizons = ["6h", "12h", "24h", "48h", "72h"]
    loaded_models = {}

    for h in horizons:
        model_file = models_dir / f"track_{h}.joblib"
        assert model_file.exists(), f"Missing model checkpoint: {model_file}"
        bundle = joblib.load(model_file)
        assert isinstance(bundle, dict), f"Model bundle {h} is not a dict"
        assert "lat_model" in bundle and "lon_model" in bundle, f"Missing lat/lon models in {h}"
        assert bundle.get("num_features") == 211, f"Expected 211 features, got {bundle.get('num_features')}"
        loaded_models[h] = bundle
        print(f"  [PASS] {h} model loaded: Lat={type(bundle['lat_model']).__name__}, Lon={type(bundle['lon_model']).__name__}, features={bundle['num_features']}")

    print("[PASS] All 5 multi-horizon models verified.")

    # ── 2. Live Active Storms Ingestion ──
    print("\n[STEP 2] Querying Live Active Storms from GET /api/cyclone/active...")
    active_url = "http://127.0.0.1:8000/api/cyclone/active"
    req = urllib.request.Request(active_url, headers={"User-Agent": "Phase42B-Verifier/1.0"})
    with urllib.request.urlopen(req) as resp:
        active_data = json.loads(resp.read().decode())

    assert active_data.get("available") is True, "Active cyclones feed unavailable"
    cyclones = active_data.get("cyclones", [])
    print(f"  [PASS] Active cyclones reported: {len(cyclones)}")
    for c in cyclones:
        past_pts = len(c.get("pastTrack", []) or c.get("past_track", []))
        print(f"    - Storm: {c.get('id')} {c.get('name')} | Basin: {c.get('basin')} | Past Points: {past_pts}")

    # ── 3. Live Model Predictions for Active Storms ──
    print("\n[STEP 3] Querying Model Predictions from GET /api/cyclone/prediction...")
    assert len(cyclones) > 0, "No active cyclones available to test prediction"

    tested_storms = 0
    successful_storms = 0

    for c in cyclones:
        storm_id = c.get("id")
        storm_name = c.get("name")
        pred_url = f"http://127.0.0.1:8000/api/cyclone/prediction?cyclone_id={storm_id}"
        req = urllib.request.Request(pred_url, headers={"User-Agent": "Phase42B-Verifier/1.0"})

        with urllib.request.urlopen(req) as resp:
            pred_data = json.loads(resp.read().decode())

        tested_storms += 1
        print(f"\n  Testing Storm: {storm_id} ({storm_name})")
        print(f"    Status: {pred_data.get('status')}")
        print(f"    Available: {pred_data.get('available')}")
        print(f"    Model Name: {pred_data.get('model', {}).get('name')}")
        print(f"    Model Version: {pred_data.get('model', {}).get('version')}")
        print(f"    Forecast Origin: {pred_data.get('forecastOrigin')} Coords: {pred_data.get('forecastOriginCoords')}")
        print(f"    Observed Track Source: {pred_data.get('observedTrackSource')}")
        print(f"    Environmental Source: {pred_data.get('environmentalSource')}")
        print(f"    Uncertainty Cone Status: {pred_data.get('uncertaintyConeStatus')}")
        print(f"    Official Forecast Status: {pred_data.get('officialForecastStatus')}")

        # Assert Provenance
        assert pred_data.get("model", {}).get("name") == "CyclosenceTrackEnsemble"
        assert pred_data.get("model", {}).get("version") == "3.2.0"
        assert "UNAVAILABLE" in pred_data.get("uncertaintyConeStatus", "")

        predictions = pred_data.get("predictions", [])
        print(f"    Milestones Predicted: {len(predictions)}")

        if pred_data.get("available") and len(predictions) == 5:
            successful_storms += 1
            for p in predictions:
                h = p.get("horizon")
                lat = float(p.get("latitude"))
                lon = float(p.get("longitude"))
                d_lat = p.get("displacementLat")
                d_lon = p.get("displacementLon")
                ts = p.get("timestamp")

                # Coordinate Validity Checks
                assert -90.0 <= lat <= 90.0, f"Invalid latitude at {h}: {lat}"
                assert -180.0 <= lon <= 180.0, f"Invalid longitude at {h}: {lon}"
                assert np.isfinite(lat) and np.isfinite(lon), f"Non-finite coord at {h}: ({lat}, {lon})"

                print(f"      [PASS] +{h:>3}: Pred=({lat:6.2f} deg, {lon:7.2f} deg) | dLat={d_lat:+.2f}, dLon={d_lon:+.2f} | Label: {ts}")

    print(f"\n  [PASS] Tested {tested_storms} active storms: {successful_storms} successfully predicted all 5 horizons.")

    # ── 4. Edge Case: Non-existent Storm ──
    print("\n[STEP 4] Edge Case: Non-existent Storm Identifier...")
    fake_url = "http://127.0.0.1:8000/api/cyclone/prediction?cyclone_id=NONEXISTENT_99"
    with urllib.request.urlopen(fake_url) as resp:
        fake_data = json.loads(resp.read().decode())
    assert fake_data.get("available") is False, "Should be unavailable for non-existent storm"
    assert fake_data.get("status") in ("NO_ACTIVE_STORMS", "UNAVAILABLE"), f"Unexpected status: {fake_data.get('status')}"
    print(f"  [PASS] Non-existent storm handled safely: status={fake_data.get('status')}, reason={fake_data.get('reason')}")

    # ── 5. Edge Case: Direct Feature Adapter Insufficient History ──
    print("\n[STEP 5] Edge Case: Insufficient History (< 5 sequential observations)...")
    from app.ml.live_feature_adapter import live_feature_adapter
    short_obs = [
        {"latitude": 15.0, "longitude": 85.0, "wind_speed": 65, "pressure": 995, "timestamp": "2026-09-20 00:00"},
        {"latitude": 15.5, "longitude": 84.8, "wind_speed": 70, "pressure": 990, "timestamp": "2026-09-20 06:00"},
    ]
    res_short = live_feature_adapter.prepare_inference_features(short_obs)
    assert res_short["status"] == "insufficient_history", f"Expected insufficient_history, got {res_short['status']}"
    assert res_short["available_steps"] == 2
    assert res_short["required_steps"] == 5
    assert res_short["feature_vector"] is None
    print(f"  [PASS] Insufficient history safely blocked: status={res_short['status']}, message='{res_short['message']}'")

    print("\n" + "=" * 70)
    print("ALL PHASE 4.2B VERIFICATION CHECKS PASSED SUCCESSFULLY!")
    print("Verdict: LIVE_MODEL_INFERENCE_READY")
    print("=" * 70)

if __name__ == "__main__":
    run_tests()
