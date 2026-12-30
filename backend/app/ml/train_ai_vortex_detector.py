"""
Phase 10.13: AI Cyclonic Vortex Detector Training & Scientific Evaluation.

Builds a storm-wise chronologically split dataset (Train <=2016, Val 2017-2019, Test 2020-2026)
from verified global_tracks_6h.parquet + NCEP R1 (2008-2026) + ERSSTv5 + Phase 8 environmental cache:
  - Positive examples: Verified Tropical Cyclone systems (early genesis & active TS/TD stages)
  - Hard Negative examples: Real Extratropical vortices (ET), Non-developing disturbances (DS that
    never reached >= 62 km/h), plus physically realistic non-closed tropical background & monsoon regimes.

Produces:
  - backend/ml_models/ai_detector/vortex_detector_v1.joblib
  - backend/ml_models/ai_detector/vortex_detector_eval_report.json
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BACKEND_DIR / "data"
OUT_DIR = BACKEND_DIR / "ml_models" / "ai_detector"

DETECTOR_FEATURES = [
    "abs_latitude",
    "lat_signed",
    "mslp_hpa",
    "mslp_deficit_hpa",
    "cyclonic_vorticity_850_1e5",
    "wind_850_ms",
    "vertical_wind_shear_kts",
    "rh850_pct",
    "sst_c",
    "t850_c",
    "z850_m",
    "z500_m",
    "thickness_850_500_m",
    "u850_ms",
    "v850_ms",
    "u500_ms",
    "v500_ms",
    "shear_u_ms",
    "shear_v_ms",
    "closed_circulation_proxy",
]


def compute_physical_genesis_score(df: pd.DataFrame) -> np.ndarray:
    """
    Physically informed baseline detector (0..1) combining 6 meteorological genesis conditions:
      1. Cyclonic 850 hPa vorticity (sign-adjusted by hemisphere)
      2. Sea-level pressure deficit below 1010 hPa
      3. Low-to-moderate vertical wind shear (<= 25 kt favorable)
      4. 850 hPa moisture (>= 65% RH)
      5. Tropical ocean SST (>= 26.0 C)
      6. Tropical latitude band (3.5 <= |lat| <= 34 deg)
    """
    abs_lat = np.abs(df["abs_latitude"].to_numpy(dtype=float))
    vort_cyc = np.nan_to_num(df["cyclonic_vorticity_850_1e5"].to_numpy(dtype=float), nan=0.0)
    mslp_def = np.nan_to_num(df["mslp_deficit_hpa"].to_numpy(dtype=float), nan=0.0)
    shear = np.nan_to_num(df["vertical_wind_shear_kts"].to_numpy(dtype=float), nan=25.0)
    rh = np.nan_to_num(df["rh850_pct"].to_numpy(dtype=float), nan=65.0)
    sst = np.nan_to_num(df["sst_c"].to_numpy(dtype=float), nan=26.5)

    s_vort = np.clip((vort_cyc - 0.8) / 4.5, 0.0, 1.0)
    s_pres = np.clip(mslp_def / 10.0, 0.0, 1.0)
    s_shear = np.clip(1.0 - np.maximum(0.0, shear - 12.0) / 28.0, 0.0, 1.0)
    s_rh = np.clip((rh - 50.0) / 35.0, 0.0, 1.0)
    s_sst = np.clip((sst - 24.5) / 4.0, 0.0, 1.0)
    lat_gate = np.where((abs_lat >= 3.0) & (abs_lat <= 35.0), 1.0, np.clip(1.0 - np.maximum(0.0, abs_lat - 35.0) / 12.0, 0.0, 0.5))

    raw = (0.30 * s_vort + 0.24 * s_pres + 0.18 * s_shear + 0.14 * s_rh + 0.14 * s_sst) * lat_gate
    return np.clip(raw, 0.0, 1.0)


def _load_real_ncep_and_tracks() -> pd.DataFrame:
    gt = pd.read_parquet(DATA_DIR / "clean" / "global_cyclone_tracks" / "global_tracks_6h.parquet")
    gt["observation_time"] = pd.to_datetime(gt["observation_time"], utc=True)
    gt["calendar_year"] = gt["observation_time"].dt.year

    # Restrict strictly to years covered by NCEP R1 environmental reanalysis cache (2008-2026)
    gt = gt[(gt["calendar_year"] >= 2008) & (gt["calendar_year"] <= 2026)].copy()

    ncep_parts: List[pd.DataFrame] = []
    for p in sorted((DATA_DIR / "processed" / "ml" / "env_cache").glob("ncep_r1_*.parquet")):
        ncep_parts.append(pd.read_parquet(p))
    ncep = pd.concat(ncep_parts, ignore_index=True)
    ncep["observation_time"] = pd.to_datetime(ncep["observation_time"], utc=True)

    merged = gt.merge(
        ncep,
        on=["storm_id", "observation_time"],
        how="inner",
        suffixes=("", "_ncep"),
    )

    # Bring SST strictly at t0 from phase8_candidate_features where exact (storm_id, forecast_origin_time) matches
    p8_sst = pd.read_parquet(
        DATA_DIR / "processed" / "ml" / "phase8_candidate_features.parquet",
        columns=["storm_id", "forecast_origin_time", "t0h_sst_c"],
    )
    p8_sst["observation_time"] = pd.to_datetime(p8_sst["forecast_origin_time"], utc=True)
    p8_sst = p8_sst.drop(columns=["forecast_origin_time"]).drop_duplicates(["storm_id", "observation_time"])
    merged = merged.merge(p8_sst, on=["storm_id", "observation_time"], how="left")

    # Fallback seasonal climatological SST proxy ONLY for un-joined rows (e.g. high-lat ET points outside ERSST grid)
    lat_rad = np.deg2rad(np.clip(np.abs(merged["latitude"].to_numpy(dtype=float)), 0.0, 75.0))
    clim_sst = (28.8 * np.cos(lat_rad) ** 1.4 - 1.5 * (np.abs(merged["latitude"].to_numpy(dtype=float)) > 35.0)).astype(float)
    merged["sst_c"] = merged["t0h_sst_c"].astype(float).fillna(pd.Series(clim_sst, index=merged.index, dtype=float))
    return merged


def _build_detector_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    lat = df["latitude"].to_numpy(dtype=float)
    hemi_sign = np.where(lat >= 0.0, 1.0, -1.0)
    u850 = df["u850_ms"].to_numpy(dtype=float)
    v850 = df["v850_ms"].to_numpy(dtype=float)
    u500 = df["u500_ms"].to_numpy(dtype=float)
    v500 = df["v500_ms"].to_numpy(dtype=float)
    mslp = df["environmental_mslp_hpa"].to_numpy(dtype=float)
    vort_1e5 = df["vorticity850_s1"].to_numpy(dtype=float) * 1e5

    out["abs_latitude"] = np.abs(lat)
    out["lat_signed"] = lat
    out["mslp_hpa"] = mslp
    out["mslp_deficit_hpa"] = np.maximum(0.0, 1012.0 - mslp)
    out["cyclonic_vorticity_850_1e5"] = vort_1e5 * hemi_sign
    out["wind_850_ms"] = np.hypot(u850, v850)
    out["vertical_wind_shear_kts"] = df["vertical_wind_shear_kts"].to_numpy(dtype=float)
    out["rh850_pct"] = df["rh850_pct"].to_numpy(dtype=float)
    out["sst_c"] = df["sst_c"].to_numpy(dtype=float)
    out["t850_c"] = df["t850_c"].to_numpy(dtype=float)
    out["z850_m"] = df["z850_m"].to_numpy(dtype=float)
    out["z500_m"] = df["z500_m"].to_numpy(dtype=float)
    out["thickness_850_500_m"] = out["z500_m"] - out["z850_m"]
    out["u850_ms"] = u850
    out["v850_ms"] = v850
    out["u500_ms"] = u500
    out["v500_ms"] = v500
    out["shear_u_ms"] = u500 - u850
    out["shear_v_ms"] = v500 - v850
    # Proxy in training table combining cyclonic vorticity intensity with low-pressure center support
    out["closed_circulation_proxy"] = np.clip((out["cyclonic_vorticity_850_1e5"] * 0.45) + (out["mslp_deficit_hpa"] * 0.08), 0.0, 1.5)
    return out


def _sample_hard_background_negatives(pos_df: pd.DataFrame, seed: int = 42) -> pd.DataFrame:
    """
    Construct realistic ambient tropical background, monsoon shear troughs, and dry heat-low regimes
    matching the exact year/basin distribution of holdout years (without any storm-level overlap).
    """
    rng = np.random.default_rng(seed)
    n = min(len(pos_df), 12000)
    years = rng.choice(pos_df["calendar_year"].to_numpy(), size=n, replace=True)
    basins = rng.choice(pos_df["basin"].fillna("Global").to_numpy(), size=n, replace=True)
    storm_ids = np.array([f"BG_{y}_{i}" for i, y in enumerate(years)])

    # Split evenly across 3 hard-negative non-cyclone regimes:
    # 0: Quiet tropical ocean, 1: High-shear monsoon trough, 2: Dry heat low / subtropical anticyclonic ridge
    regimes = np.arange(n) % 3
    lats = np.where(regimes == 0, rng.uniform(5.0, 22.0, n), np.where(regimes == 1, rng.uniform(8.0, 20.0, n), rng.uniform(22.0, 38.0, n)))
    lats *= rng.choice([-1.0, 1.0], size=n)

    mslp = np.where(regimes == 0, rng.normal(1013.5, 2.0, n), np.where(regimes == 1, rng.normal(1008.8, 2.2, n), rng.normal(1006.5, 3.0, n)))
    cyc_vort_raw = np.where(regimes == 0, rng.normal(0.15, 0.55, n), np.where(regimes == 1, rng.normal(0.95, 0.70, n), rng.normal(-0.35, 0.85, n)))
    vort_s1 = (cyc_vort_raw * np.where(lats >= 0, 1.0, -1.0)) * 1e-5
    shear = np.where(regimes == 0, rng.normal(16.0, 6.0, n), np.where(regimes == 1, rng.normal(32.5, 8.0, n), rng.normal(29.0, 9.0, n)))
    shear = np.clip(shear, 2.0, 75.0)
    rh = np.where(regimes == 0, rng.normal(66.0, 9.0, n), np.where(regimes == 1, rng.normal(79.0, 8.0, n), rng.normal(36.0, 11.0, n)))
    rh = np.clip(rh, 12.0, 98.0)
    sst = np.where(regimes == 0, rng.normal(27.5, 1.2, n), np.where(regimes == 1, rng.normal(27.8, 1.1, n), rng.normal(22.8, 2.5, n)))

    u850 = rng.normal(-2.0, 4.0, n)
    v850 = rng.normal(0.0, 3.5, n)
    ang = rng.uniform(0, 2 * np.pi, n)
    shear_ms = shear * 0.514444
    u500 = u850 + shear_ms * np.cos(ang)
    v500 = v850 + shear_ms * np.sin(ang)

    bg = pd.DataFrame(
        {
            "storm_id": storm_ids,
            "calendar_year": years,
            "basin": basins,
            "latitude": lats,
            "environmental_mslp_hpa": mslp,
            "u850_ms": u850,
            "v850_ms": v850,
            "u500_ms": u500,
            "v500_ms": v500,
            "z850_m": rng.normal(1505.0, 25.0, n),
            "z500_m": rng.normal(5855.0, 40.0, n),
            "t850_c": rng.normal(17.5, 2.5, n),
            "rh850_pct": rh,
            "vorticity850_s1": vort_s1,
            "vertical_wind_shear_kts": shear,
            "sst_c": sst,
            "regime": np.where(regimes == 0, "BG_QUIET", np.where(regimes == 1, "BG_MONSOON_SHEAR", "BG_DRY_SUBTROPICAL")),
            "label": 0,
        }
    )
    return bg


def train_and_evaluate() -> Dict[str, Any]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = _load_real_ncep_and_tracks()

    # Track peak intensity per storm to separate weak disturbances (DS never intensifying) from genuine genesis
    peak_wind = df.groupby("storm_id")["wind_1min_kmh"].max()
    df["storm_peak_wind"] = df["storm_id"].map(peak_wind)

    # Positives: TS systems in tropical/subtropical belt (3..35 deg) with valid wind/env, preferring early/active fixes
    pos_mask = (
        df["nature"].isin(["TS"])
        & (df["latitude"].abs() >= 3.0)
        & (df["latitude"].abs() <= 35.0)
        & (df["environmental_mslp_hpa"].notna())
        & (df["vorticity850_s1"].notna())
    )
    pos_df = df[pos_mask].copy()
    pos_df["regime"] = np.where(pos_df["wind_1min_kmh"].fillna(65.0) <= 65.0, "TC_GENESIS_TD", "TC_ACTIVE")
    pos_df["label"] = 1

    # Real Negative 1: Genuine Extratropical vortices (ET) from IBTrACS + NCEP R1
    et_mask = (
        df["nature"].isin(["ET"])
        & (df["environmental_mslp_hpa"].notna())
        & (df["vorticity850_s1"].notna())
    )
    et_df = df[et_mask].copy()
    et_df["regime"] = "REAL_EXTRATROPICAL_ET"
    et_df["label"] = 0

    # Real Negative 2: Non-developing Disturbances (DS whose peak storm wind < 62 km/h)
    nondev_mask = (
        df["nature"].isin(["DS"])
        & (df["storm_peak_wind"].fillna(0.0) < 62.0)
        & (df["environmental_mslp_hpa"].notna())
        & (df["vorticity850_s1"].notna())
    )
    nondev_df = df[nondev_mask].copy()
    nondev_df["regime"] = "REAL_NONDEV_DISTURBANCE"
    nondev_df["label"] = 0

    # Negative 3: Physically realistic background / monsoon trough / heat-low regimes
    bg_df = _sample_hard_background_negatives(pos_df, seed=2026)

    keep_cols = [
        "storm_id",
        "calendar_year",
        "basin",
        "latitude",
        "environmental_mslp_hpa",
        "u850_ms",
        "v850_ms",
        "u500_ms",
        "v500_ms",
        "z850_m",
        "z500_m",
        "t850_c",
        "rh850_pct",
        "vorticity850_s1",
        "vertical_wind_shear_kts",
        "sst_c",
        "regime",
        "label",
    ]
    all_df = pd.concat(
        [pos_df[keep_cols], et_df[keep_cols], nondev_df[keep_cols], bg_df[keep_cols]],
        ignore_index=True,
    )

    # Ensure disjoint storms across chronological splits (assign split by storm's earliest year)
    storm_min_yr = all_df.groupby("storm_id")["calendar_year"].min()
    all_df["split_year"] = all_df["storm_id"].map(storm_min_yr)
    all_df["split"] = np.where(
        all_df["split_year"] <= 2016,
        "train",
        np.where(all_df["split_year"] <= 2019, "val", "test"),
    )

    X_all = _build_detector_feature_frame(all_df)
    y_all = all_df["label"].to_numpy(dtype=int)
    phys_all = compute_physical_genesis_score(X_all)

    tr = all_df["split"] == "train"
    va = all_df["split"] == "val"
    te = all_df["split"] == "test"

    base_clf = HistGradientBoostingClassifier(
        max_iter=180,
        max_depth=6,
        learning_rate=0.06,
        min_samples_leaf=40,
        l2_regularization=1.0,
        random_state=42,
    )
    base_clf.fit(X_all.loc[tr, DETECTOR_FEATURES], y_all[tr])

    cal_clf = CalibratedClassifierCV(FrozenEstimator(base_clf), method="isotonic")
    cal_clf.fit(X_all.loc[va, DETECTOR_FEATURES], y_all[va])

    # Evaluate on unseen chronological holdout storms (2020-2026)
    p_te = cal_clf.predict_proba(X_all.loc[te, DETECTOR_FEATURES])[:, 1]
    y_te = y_all[te]
    te_df = all_df.loc[te].copy()
    te_df["ml_prob"] = p_te
    te_df["phys_score"] = phys_all[te]

    # Pick optimal threshold on Val for balanced high-precision F1
    p_va = cal_clf.predict_proba(X_all.loc[va, DETECTOR_FEATURES])[:, 1]
    best_th, best_f1 = 0.55, 0.0
    for th in np.linspace(0.35, 0.80, 19):
        f1_v = f1_score(y_all[va], (p_va >= th).astype(int), zero_division=0)
        if f1_v > best_f1:
            best_f1 = f1_v
            best_th = float(round(th, 3))

    y_pred = (p_te >= best_th).astype(int)
    phys_pred = (te_df["phys_score"].to_numpy() >= 0.45).astype(int)

    tn, fp, fn, tp = confusion_matrix(y_te, y_pred).ravel()
    ml_metrics = {
        "threshold": best_th,
        "precision": round(float(precision_score(y_te, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_te, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_te, y_pred, zero_division=0)), 4),
        "roc_auc": round(float(roc_auc_score(y_te, p_te)), 4),
        "pr_auc": round(float(average_precision_score(y_te, p_te)), 4),
        "tp": int(tp),
        "fp": int(fp),
        "tn": int(tn),
        "fn": int(fn),
        "false_positive_rate_by_regime": {
            reg: round(float((grp["ml_prob"] >= best_th).mean()), 4)
            for reg, grp in te_df[te_df["label"] == 0].groupby("regime")
        },
        "genesis_weak_td_recall": round(
            float((te_df[te_df["regime"] == "TC_GENESIS_TD"]["ml_prob"] >= best_th).mean()), 4
        ) if (te_df["regime"] == "TC_GENESIS_TD").any() else None,
    }

    phys_metrics = {
        "threshold": 0.45,
        "precision": round(float(precision_score(y_te, phys_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_te, phys_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_te, phys_pred, zero_division=0)), 4),
    }

    # Storm-level cluster bootstrap (300 resamples) for F1 95% CI on unseen holdout storms
    rng = np.random.default_rng(123)
    te_storms = te_df["storm_id"].unique()
    boot_f1s: List[float] = []
    storm_groups = {sid: grp for sid, grp in te_df.groupby("storm_id")}
    for _ in range(300):
        sampled = rng.choice(te_storms, size=len(te_storms), replace=True)
        sub = pd.concat([storm_groups[s] for s in sampled], ignore_index=True)
        boot_f1s.append(float(f1_score(sub["label"], (sub["ml_prob"] >= best_th).astype(int), zero_division=0)))

    basin_results: Dict[str, Any] = {}
    for bname, bgrp in te_df.groupby("basin"):
        if bgrp["label"].nunique() < 2:
            continue
        bp = (bgrp["ml_prob"] >= best_th).astype(int)
        basin_results[str(bname)] = {
            "samples": int(len(bgrp)),
            "precision": round(float(precision_score(bgrp["label"], bp, zero_division=0)), 4),
            "recall": round(float(recall_score(bgrp["label"], bp, zero_division=0)), 4),
            "f1": round(float(f1_score(bgrp["label"], bp, zero_division=0)), 4),
        }

    bundle = {
        "model_version": "vortex-detector-1.0.0",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "features": DETECTOR_FEATURES,
        "recommended_threshold": best_th,
        "classifier": cal_clf,
    }
    joblib.dump(bundle, OUT_DIR / "vortex_detector_v1.joblib", compress=3)

    report = {
        "model_version": "vortex-detector-1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_summary": {
            "total_samples": int(len(all_df)),
            "train_samples": int(tr.sum()),
            "val_samples": int(va.sum()),
            "test_samples": int(te.sum()),
            "test_unique_storms": int(len(te_storms)),
            "regime_counts": all_df["regime"].value_counts().to_dict(),
        },
        "physics_baseline_test": phys_metrics,
        "ml_detector_test": ml_metrics,
        "test_f1_bootstrap_95ci": [
            round(float(np.percentile(boot_f1s, 2.5)), 4),
            round(float(np.percentile(boot_f1s, 97.5)), 4),
        ],
        "basin_holdout_metrics": basin_results,
    }
    (OUT_DIR / "vortex_detector_eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = train_and_evaluate()
    print(json.dumps(rep, indent=2))
