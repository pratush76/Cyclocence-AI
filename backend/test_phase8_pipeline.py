"""
GSD Phase 8.10 — Comprehensive Verification Suite (19 Required Phase 8 Checks).

Tests environmental ingestion, temporal alignment & anti-leakage, feature schema versioning,
training/inference parity between offline Parquet builder and live candidate adapter,
track/intensity/transition/pressure candidate training, dateline-safe geodesics,
wind normalization, shadow inference, reproducibility, and production model protection.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase8_dataset import build_phase8_candidate_dataset  # noqa: E402
from app.data_pipeline.phase8_env_enrichment import (  # noqa: E402
    compute_non_leaking_env_times,
    compute_non_leaking_sst_month_starts,
    compute_relative_vorticity_grid,
    interpolate_ncep_for_year,
)
from app.data_pipeline.phase7_pipeline import _haversine_vec  # noqa: E402
from app.ml.dataset import FULL_FEATURE_NAMES as PROD_211_FEATURES  # noqa: E402
from app.ml.phase8_features import (  # noqa: E402
    CANDIDATE_FEATURE_NAMES,
    CANDIDATE_SCHEMA_VERSION,
    NUM_CANDIDATE_FEATURES,
    candidate_schema_dict,
    classify_wind_1min_band,
    convert_to_1min_kmh,
    phase8_candidate_adapter,
)
from app.ml.phase8_shadow_service import Phase8ShadowService  # noqa: E402
from app.ml.phase8_trainer import _motion_persistence_coords, train_and_evaluate_phase8  # noqa: E402

EXPECTED_PROD_SHA256 = {
    "track_6h.joblib": "bb6430024181bc180ec2a8b705672c5780314429171885542d95c145b265107b",
    "track_12h.joblib": "eb499480c46e51daa1501273014d59a5cf08e3cb9060fd5394da6a63481ed653",
    "track_24h.joblib": "0baf44e16e3ace205dfc07fcacb79f99f7ec846bd5af5da8c7222dad83846548",
    "track_48h.joblib": "404c468abdaa2a019e6fa56d704576b6173769ce2060911bd403c2b27336c115",
    "track_72h.joblib": "20b12137450b5b57cb6f69b21ead125a4984b205006aaff90e691bc4419be8ca",
    "feature_schema_used.json": "dcb382314e8c8c80e392b4f544bdd7ef9105c559e9f996b027dff094869f43d6",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest()


def _make_synthetic_storm_rows(
    sid: str,
    season_year: int,
    start_dt: datetime,
    n_steps: int,
    lat0: float,
    lon0: float,
    basin: str,
    period: str = "1min",
    wind_base: float = 55.0,
    with_env: bool = True,
) -> tuple[list[dict], list[dict]]:
    obs_rows = []
    env_rows = []
    for i in range(n_steps):
        ts = (start_dt + timedelta(hours=6 * i)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        lat = lat0 + 0.35 * i
        # Cross dateline intentionally if lon0 > 175
        raw_lon = lon0 + 0.65 * i
        lon = float(((raw_lon + 180.0) % 360.0) - 180.0)
        w1 = round(wind_base + 4.0 * i if i < n_steps // 2 else wind_base + 4.0 * (n_steps - i), 1)
        raw_kmh = round(w1 * (0.88 if period == "10min" else 1.0), 1)
        pres = round(1008.0 - (w1 - 40.0) * 0.35, 1) if i % 4 != 3 else np.nan  # test occasional missing pressure
        obs_rows.append({
            "storm_id": sid,
            "atcf_id": sid,
            "season_year": season_year,
            "name": sid,
            "basin": basin,
            "observation_time": ts,
            "latitude": lat,
            "longitude": lon,
            "wind_kts": round(raw_kmh / 1.852, 1),
            "wind_kmh": raw_kmh,
            "wind_1min_kmh": w1,
            "wind_averaging_period": period,
            "wind_source_agency": "TEST_AGENCY",
            "pressure_hpa": pres,
            "track_type": "MAIN",
            "nature": "TS",
            "source_dataset": "TEST_SYNTH",
        })
        if with_env:
            env_rows.append({
                "storm_id": sid,
                "observation_time": ts,
                "environmental_mslp_hpa": 1011.5 - 0.1 * i,
                "surface_pressure_hpa": np.nan,
                "u850_ms": -5.2 + 0.1 * i,
                "v850_ms": 2.4 + 0.05 * i,
                "u500_ms": -3.1 + 0.2 * i,
                "v500_ms": 4.0 + 0.1 * i,
                "t850_c": 19.2,
                "rh850_pct": 82.0,
                "z850_m": 1495.0,
                "z500_m": 5865.0,
                "vorticity850_s1": 2.5e-5,
                "vertical_wind_shear_kts": 5.1,
                "precipitation_mm": np.nan,
                "sst_c": 28.4 if i < n_steps - 1 else np.nan,
            })
    return obs_rows, env_rows


class TestPhase8Pipeline(unittest.TestCase):
    def test_1_to_5_env_ingestion_alignment_provenance_missingness_and_no_leakage(self):
        """1–5. Verify PSL NetCDF-style grid sampling, units, backward 6h/1m flooring (no future leakage), and NaN guard."""
        times = pd.date_range("2024-09-01 00:00", periods=4, freq="6h").to_numpy()
        lats = np.array([20.0, 15.0, 10.0])  # descending NCEP style
        lons = np.array([0.0, 2.5, 357.5])
        slp_grid = xr.DataArray(
            np.full((4, 3, 3), 101200.0, dtype=np.float32),
            coords={"time": times, "lat": lats, "lon": lons},
            dims=("time", "lat", "lon"),
        )
        u850 = xr.DataArray(np.full((4, 3, 3), -4.0, dtype=np.float32), coords={"time": times, "lat": lats, "lon": lons}, dims=("time", "lat", "lon"))
        v850 = xr.DataArray(np.full((4, 3, 3), 3.0, dtype=np.float32), coords={"time": times, "lat": lats, "lon": lons}, dims=("time", "lat", "lon"))
        u500 = xr.DataArray(np.full((4, 3, 3), -1.0, dtype=np.float32), coords={"time": times, "lat": lats, "lon": lons}, dims=("time", "lat", "lon"))
        v500 = xr.DataArray(np.full((4, 3, 3), 7.0, dtype=np.float32), coords={"time": times, "lat": lats, "lon": lons}, dims=("time", "lat", "lon"))
        air850 = xr.DataArray(np.full((4, 3, 3), 293.15, dtype=np.float32), coords={"time": times, "lat": lats, "lon": lons}, dims=("time", "lat", "lon"))

        vort = compute_relative_vorticity_grid(u850, v850)
        self.assertEqual(vort.shape, (4, 3, 3))

        df_obs = pd.DataFrame({
            "storm_id": ["S1", "S1", "S1"],
            "observation_time": [
                "2024-09-01T00:00:00+00:00",  # exact 00Z -> lag 0h
                "2024-09-01T09:00:00+00:00",  # 09Z -> must floor BACKWARD to 06Z (lag 3h, never 12Z!)
                "2024-09-01T12:00:00+00:00",  # lat 75 out of range -> NaN preserved
            ],
            "calendar_year": [2024, 2024, 2024],
            "latitude": [15.0, 16.0, 75.0],
            "longitude": [-1.0, 1.0, 1.0],
        })
        env_times, lags = compute_non_leaking_env_times(df_obs["observation_time"])
        self.assertEqual(env_times.iloc[1].strftime("%Y-%m-%dT%H:%M:%S"), "2024-09-01T06:00:00")
        self.assertEqual(list(lags), [0.0, 3.0, 0.0])

        sst_months = compute_non_leaking_sst_month_starts(df_obs["observation_time"])
        self.assertEqual(sst_months.iloc[0].strftime("%Y-%m-%d"), "2024-08-01")  # Strictly prior month!

        sampled = interpolate_ncep_for_year(df_obs, {"slp": slp_grid, "u850": u850, "v850": v850, "u500": u500, "v500": v500, "air850": None, "t850": air850})
        self.assertAlmostEqual(float(sampled.loc[0, "environmental_mslp_hpa"]), 1012.0, places=1)
        self.assertAlmostEqual(float(sampled.loc[0, "t850_c"]), 20.0, places=1)
        self.assertAlmostEqual(float(sampled.loc[0, "vertical_wind_shear_kts"]), 5.0 * 1.94384449, places=1)
        self.assertTrue(np.isnan(sampled.loc[2, "environmental_mslp_hpa"]))  # out of bounds remains NaN
        self.assertEqual(sampled.loc[0, "env_source"], "NOAA_PSL_NCEP_R1_6H")

    def test_6_to_7_schema_versioning_and_exact_training_inference_parity(self):
        """6–7. Candidate schema v8.0.0 extends 211 production features identically in Parquet builder and Live Adapter."""
        schema = candidate_schema_dict()
        self.assertEqual(schema["schema_version"], CANDIDATE_SCHEMA_VERSION)
        self.assertEqual(schema["feature_count"], NUM_CANDIDATE_FEATURES)
        self.assertEqual(schema["feature_order"][:211], PROD_211_FEATURES)

        obs_rows, env_rows = _make_synthetic_storm_rows(
            "PARITY01", 2024, datetime(2024, 9, 1, 0, 0, tzinfo=timezone.utc),
            n_steps=7, lat0=14.0, lon0=178.5, basin="Western Pacific", period="10min", wind_base=70.0,
        )
        df6 = pd.DataFrame(obs_rows)
        env_df = pd.DataFrame(env_rows)
        seq_df, _ = build_phase8_candidate_dataset(df_6h=df6, env_df=env_df, save=False)
        self.assertEqual(len(seq_df), 3)

        # Build sequence at index 1 (6 observations t-30h .. t0h where t0h is index 5) using live adapter
        live_obs = obs_rows[:6]
        live_env = env_rows[1:6]  # 5 steps [t-24h..t0h]
        adapted = phase8_candidate_adapter.build_features_from_observations(
            live_obs, environmental_history=live_env, basin="Western Pacific", default_averaging_period="10min"
        )
        self.assertEqual(adapted["status"], "ready")
        off_vec = seq_df.iloc[1][CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)
        live_vec = adapted["feature_vector"][0]

        for idx, col in enumerate(CANDIDATE_FEATURE_NAMES):
            ov, lv = float(off_vec[idx]), float(live_vec[idx])
            if np.isnan(ov) or np.isnan(lv):
                self.assertTrue(np.isnan(ov) and np.isnan(lv), f"NaN mismatch at {col}: off={ov} live={lv}")
            else:
                self.assertAlmostEqual(ov, lv, places=3, msg=f"Parity mismatch at {col}: off={ov} vs live={lv}")

    def test_8_to_18_end_to_end_training_metrics_splits_shadow_and_reproducibility(self):
        """8–18. Train track/intensity/transition/pressure candidates end-to-end, verify splits, persistence, shadow & seed determinism."""
        all_obs, all_env = [], []
        # Create train (<=2012), val (2013-2018), test (>=2019) storms spanning multiple basins & periods
        for i in range(6):
            o, e = _make_synthetic_storm_rows(f"TR_{i}", 2009 + (i % 3), datetime(2010 + (i % 3), 8, 1, tzinfo=timezone.utc), 18, 12.0 + i, 130.0 + i, "Western Pacific", "1min", 50.0 + i * 8)
            all_obs.extend(o)
            all_env.extend(e)
        for i in range(4):
            o, e = _make_synthetic_storm_rows(f"VA_{i}", 2014 + i, datetime(2014 + i, 9, 1, tzinfo=timezone.utc), 18, 15.0 + i, -60.0 + i, "North Atlantic", "1min", 55.0 + i * 10)
            all_obs.extend(o)
            all_env.extend(e)
        for i in range(4):
            o, e = _make_synthetic_storm_rows(f"TE_{i}", 2020 + i, datetime(2020 + i, 10, 1, tzinfo=timezone.utc), 18, 14.0 + i, 85.0 + i, "North Indian Ocean", "3min", 60.0 + i * 12)
            all_obs.extend(o)
            all_env.extend(e)

        # Wind normalization checks
        self.assertEqual(convert_to_1min_kmh(88.0, "10min"), 100.0)
        self.assertEqual(convert_to_1min_kmh(93.0, "3min"), 100.0)
        self.assertIsNone(convert_to_1min_kmh(None, "1min"))
        self.assertEqual(classify_wind_1min_band(50.0), "TD")
        self.assertEqual(classify_wind_1min_band(190.0), "STY")

        # Geodesic distance across antimeridian
        d_antimeridian = float(_haversine_vec(np.array([10.0]), np.array([179.5]), np.array([10.0]), np.array([-179.5]))[0])
        self.assertLess(d_antimeridian, 120.0)

        seq_df, stats = build_phase8_candidate_dataset(df_6h=pd.DataFrame(all_obs), env_df=pd.DataFrame(all_env), save=False)
        self.assertEqual(stats["overlap_violations"], {"train_val": 0, "train_test": 0, "val_test": 0})

        with tempfile.TemporaryDirectory() as tmp:
            pqt = Path(tmp) / "p8_test.parquet"
            seq_df.to_parquet(pqt, index=False)

            import app.ml.phase8_trainer as trainer_mod
            orig_track, orig_int, orig_meta, orig_eval = trainer_mod.P8_TRACK_DIR, trainer_mod.P8_INTENSITY_DIR, trainer_mod.P8_META_DIR, trainer_mod.P8_EVAL_DIR
            try:
                cand_root = Path(tmp) / "candidates" / "phase8"
                trainer_mod.P8_TRACK_DIR = cand_root / "track"
                trainer_mod.P8_INTENSITY_DIR = cand_root / "intensity"
                trainer_mod.P8_META_DIR = cand_root / "metadata"
                trainer_mod.P8_EVAL_DIR = cand_root / "evaluation"

                rep1 = train_and_evaluate_phase8(features_path=pqt, save_artifacts=True)
                self.assertIn("6h", rep1["track_evaluation"])
                self.assertIn("72h", rep1["intensity_wind_evaluation"])
                self.assertIn("24h", rep1["pressure_evaluation"])

                shadow = Phase8ShadowService(cand_root=cand_root)
                self.assertTrue(shadow.load_candidates())
                test_storm_obs = [r for r in all_obs if r["storm_id"] == "TE_0"][:6]
                test_storm_env = [r for r in all_env if r["storm_id"] == "TE_0"][5]
                spred1 = shadow.shadow_predict(test_storm_obs, environmental_t0=test_storm_env, basin="North Indian Ocean", default_averaging_period="3min")
                self.assertEqual(spred1["status"], "SHADOW_OK")
                self.assertEqual(len(spred1["predictions"]), 5)

                # Determinism check
                rep2 = train_and_evaluate_phase8(features_path=pqt, save_artifacts=True)
                self.assertEqual(rep1["track_evaluation"]["24h"]["test_candidate"]["mae_km"], rep2["track_evaluation"]["24h"]["test_candidate"]["mae_km"])
                self.assertEqual(rep1["intensity_wind_evaluation"]["24h"]["ml_mae_kmh"], rep2["intensity_wind_evaluation"]["24h"]["ml_mae_kmh"])
            finally:
                trainer_mod.P8_TRACK_DIR = orig_track
                trainer_mod.P8_INTENSITY_DIR = orig_int
                trainer_mod.P8_META_DIR = orig_meta
                trainer_mod.P8_EVAL_DIR = orig_eval

    def test_19_production_models_and_schema_untouched_sha256(self):
        """19. Verify all 5 production .joblib models and feature_schema_used.json remain bit-for-bit untouched."""
        prod_dir = BACKEND_DIR / "ml_models" / "track"
        for fname, expected_hash in EXPECTED_PROD_SHA256.items():
            fpath = prod_dir / fname
            self.assertTrue(fpath.exists(), f"Missing production file: {fpath}")
            self.assertEqual(_sha256(fpath), expected_hash, f"Production file hash mutated: {fname}")


if __name__ == "__main__":
    unittest.main()
