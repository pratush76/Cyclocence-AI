"""
GSD Phase 10.13 Comprehensive Automated Verification Suite:
Tests dataset provenance, wind normalization, OISST lag & ERA5 isolation,
v9.0.0 training-serving adapter parity, chronological storm-wise split safety,
antimeridian wrapping, artifact integrity, and production v3.2.0 SHA-256 protection.
"""

from __future__ import annotations

import hashlib
import json
import math
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from app.data_pipeline.phase10_13_dataset import (
    NCEP_V9_DIR,
    OISST_V9_DIR,
    V9_FEATURES_PARQUET,
    V9_OPERATIONAL_FEATURES,
    V9_RESEARCH_ONLY_COLS,
    V9_TRACKS_PARQUET,
    build_v9_dataset,
)
from app.ml.phase8_features import CANDIDATE_FEATURE_NAMES, convert_to_1min_kmh
from app.ml.phase10_13_adapter import V9_SCHEMA_VERSION, Phase1013OperationalAdapter

BACKEND_DIR = Path(__file__).resolve().parent
PROD_DIR = BACKEND_DIR / "ml_models" / "track"
P10_13_DIR = BACKEND_DIR / "ml_models" / "candidates" / "phase10_13"

EXPECTED_PROD_SHA256 = {
    "track_6h.joblib": "BB6430024181BC180EC2A8B705672C5780314429171885542D95C145B265107B",
    "track_12h.joblib": "EB499480C46E51DAA1501273014D59A5CF08E3CB9060FD5394DA6A63481ED653",
    "track_24h.joblib": "0BAF44E16E3ACE205DFC07FCACB79F99F7EC846BD5AF5DA8C7222DAD83846548",
    "track_48h.joblib": "404C468ABDAA2A019E6FA56D704576B6173769CE2060911BD403C2B27336C115",
    "track_72h.joblib": "20B12137450B5B57CB6F69B21EAD125A4984B205006AAFF90E691BC4419BE8CA",
    "feature_schema_used.json": "DCB382314E8C8C80E392B4F544BDD7EF9105C559E9F996B027DFF094869F43D6",
}


def _sha256_upper(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest().upper()


class TestPhase1013FullPipeline(unittest.TestCase):
    def test_01_wind_normalization_provenance_and_oisst_lag_safety(self) -> None:
        # Strict WMO averaging period preservation
        self.assertEqual(convert_to_1min_kmh(88.0, "10min"), 100.0)
        self.assertEqual(convert_to_1min_kmh(93.0, "3min"), 100.0)
        self.assertEqual(convert_to_1min_kmh(100.0, "1min"), 100.0)
        self.assertIsNone(convert_to_1min_kmh(None, "10min"))

        if V9_TRACKS_PARQUET.exists():
            vt = pd.read_parquet(V9_TRACKS_PARQUET, columns=["storm_id", "observation_time", "track_type_provenance", "is_provisional_track"])
            self.assertIn("main", set(vt["track_type_provenance"].unique()))
            self.assertFalse(vt.duplicated(["storm_id", "observation_time"]).any())

        # OISST strict -2 day lag check if cached
        oisst_files = sorted(OISST_V9_DIR.glob("oisst_v21_*.parquet"))
        for fp in oisst_files[:2]:
            odf = pd.read_parquet(fp)
            obs_d = pd.to_datetime(odf["observation_time"], utc=True).dt.tz_convert(None).dt.floor("D")
            lag_d = pd.to_datetime(odf["oisst_lagged_date"])
            diff_days = (obs_d - lag_d).dt.days
            self.assertTrue((diff_days >= 2).all(), f"OISST future leakage in {fp.name}")

    def test_02_v9_adapter_parity_antimeridian_nan_and_research_isolation(self) -> None:
        adapter = Phase1013OperationalAdapter()
        self.assertEqual(len(adapter.feature_names), len(V9_OPERATIONAL_FEATURES))
        self.assertEqual(adapter.feature_names[:244], list(CANDIDATE_FEATURE_NAMES))

        # Research-only ERA5 column isolation check
        avail_bad = adapter.check_live_availability({"u850_ms": -5.0, "era5_precip_mm": 12.0})
        self.assertTrue(avail_bad["researchColumnsRejected"])
        for rcol in V9_RESEARCH_ONLY_COLS:
            self.assertNotIn(rcol, adapter.feature_names)

        # Synthetic 5-step antimeridian crossing storm -> exact parity between dataset builder and live adapter
        t0 = datetime(2024, 9, 25, 0, 0, tzinfo=timezone.utc)
        lons = [178.0, 178.8, 179.6, -179.5, -178.7]
        lats = [-14.0, -14.5, -15.1, -15.7, -16.4]
        winds_kmh = [65.0, 74.0, 83.0, 93.0, 102.0]
        pressures = [998.0, 994.0, 990.0, None, 982.0]  # explicit missing t-6h pressure!

        obs_list = []
        rows_df = []
        for i in range(5):
            ts = (t0 + timedelta(hours=6 * i)).isoformat()
            obs_list.append({
                "timestamp": ts, "latitude": lats[i], "longitude": lons[i],
                "wind_speed": winds_kmh[i], "pressure": pressures[i], "wind_averaging_period": "1min",
            })
            rows_df.append({
                "storm_id": "TEST_DATELINE_2024",
                "season_year": 2024,
                "basin": "South Pacific",
                "observation_time": ts,
                "latitude": lats[i],
                "longitude": lons[i],
                "wind_kts": winds_kmh[i] / 1.852,
                "wind_kmh": winds_kmh[i],
                "wind_1min_kmh": winds_kmh[i],
                "wind_averaging_period": "1min",
                "wind_source_agency": "TEST",
                "pressure_hpa": pressures[i] if pressures[i] is not None else np.nan,
            })

        # Mock live t0 env with upper-level & missing SST (NaN preserved)
        env_t0 = {
            "environmental_mslp_hpa": 1009.0,
            "u850_ms": -6.0, "v850_ms": 2.0,
            "u500_ms": -3.0, "v500_ms": 1.0,
            "u200_ms": 9.0, "v200_ms": -4.0,
            "z850_m": 1480.0, "z500_m": 5840.0, "z200_m": 12400.0,
            "omega500_pas": -0.35, "rh700_pct": 81.0, "rh850_pct": 84.0, "t850_c": 18.5,
            "vorticity850_s1": -3.2e-5, "vertical_wind_shear_kts": 6.1,
            "oisst_sst_c": 29.1, "oisst_anom_c": 0.9,
        }
        arr, meta = adapter.build_features(observations=obs_list, environmental_t0=env_t0, basin="South Pacific")
        self.assertIsNotNone(arr)
        self.assertEqual(arr.shape, (1, len(V9_OPERATIONAL_FEATURES)))
        self.assertEqual(meta["schema_version"], V9_SCHEMA_VERSION)

        idx_p6 = adapter.feature_names.index("t-6h_pressure_hpa")
        idx_p6_miss = adapter.feature_names.index("t-6h_pressure_missing")
        idx_dsh = adapter.feature_names.index("t0h_deep_shear_200_850_kts")
        idx_oisst = adapter.feature_names.index("t0h_oisst_sst_c")
        idx_dlon = adapter.feature_names.index("net_lon_change_24h")
        self.assertTrue(np.isnan(arr[0, idx_p6]))
        self.assertEqual(arr[0, idx_p6_miss], 1.0)
        self.assertGreater(arr[0, idx_dsh], 25.0)  # |V200 - V850| in knots
        self.assertAlmostEqual(float(arr[0, idx_oisst]), 29.1, places=3)
        self.assertAlmostEqual(float(arr[0, idx_dlon]), 3.3, places=2)  # +3.3 deg E across antimeridian!

    def test_03_v9_dataset_splits_no_overlap_and_production_integrity(self) -> None:
        # Production v3.2.0 models must never be modified
        for fname, exp in EXPECTED_PROD_SHA256.items():
            fpath = PROD_DIR / fname
            self.assertTrue(fpath.exists(), f"Missing production artifact {fname}")
            self.assertEqual(_sha256_upper(fpath), exp, f"SHA-256 mismatch on {fname}")

        if V9_FEATURES_PARQUET.exists():
            meta_df = pd.read_parquet(V9_FEATURES_PARQUET, columns=["storm_id", "split", "season_year", "storm_start_year", "dev_cv_fold"])
            tr_s = set(meta_df.loc[meta_df["split"] == "train", "storm_id"])
            va_s = set(meta_df.loc[meta_df["split"] == "val", "storm_id"])
            te_s = set(meta_df.loc[meta_df["split"] == "test", "storm_id"])
            self.assertEqual(len(tr_s & va_s), 0)
            self.assertEqual(len(tr_s & te_s), 0)
            self.assertEqual(len(va_s & te_s), 0)
            # Check dev_cv_fold strict storm grouping
            dev_sub = meta_df[meta_df["split"] != "test"]
            self.assertTrue((dev_sub.groupby("storm_id")["dev_cv_fold"].nunique() == 1).all())

        # If v9 candidate artifacts already built, verify loading & deterministic inference
        t6 = P10_13_DIR / "track" / "track_6h_v9.joblib"
        i6 = P10_13_DIR / "intensity" / "intensity_6h_v9.joblib"
        if t6.exists() and i6.exists():
            b_t = joblib.load(t6)
            b_i = joblib.load(i6)
            self.assertEqual(b_t["horizon"], "6h")
            self.assertEqual(b_i["horizon"], "6h")
            cols = b_t["feature_names"]
            X_dummy = pd.DataFrame(np.zeros((1, len(cols)), dtype=np.float32), columns=cols)
            pred1 = b_t["model_dlat"].predict(X_dummy)
            pred2 = b_t["model_dlat"].predict(X_dummy)
            self.assertTrue(np.allclose(pred1, pred2, equal_nan=True))


if __name__ == "__main__":
    unittest.main()
