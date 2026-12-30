"""
GSD Phase 10.13.8–10.13.13 — Multi-Architecture Candidate Training, Nested Storm-Grouped CV,
OISST-vs-ERSST Ablation, Vortex Detector v2 Retraining, and Artifact Management.

Stores all candidate artifacts strictly under:
  backend/ml_models/candidates/phase10_13/{track,intensity,vortex_detection,schemas,metadata,evaluation}/
Never overwrites production v3.2.0 models, feature_schema_used.json, or Phase 8 candidate bundles.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase7_pipeline import _haversine_vec, _wrap_lon
from app.data_pipeline.phase10_13_dataset import (
    NCEP_V9_DIR,
    OISST_V9_DIR,
    V9_FEATURES_PARQUET,
    V9_OPERATIONAL_FEATURES,
    V9_TRACKS_PARQUET,
)
from app.ml.dataset import FULL_FEATURE_NAMES as PROD_211_FEATURES
from app.ml.phase8_features import CANDIDATE_FEATURE_NAMES as P8_244_FEATURES, classify_wind_1min_band
from app.ml.phase9_validator import paired_storm_bootstrap

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase10_13_trainer")

OUT_ROOT = BACKEND_DIR / "ml_models" / "candidates" / "phase10_13"
PROD_DIR = BACKEND_DIR / "ml_models" / "track"
P8_DIR = BACKEND_DIR / "ml_models" / "candidates" / "phase8"

HORIZONS = [6, 12, 24, 48, 72]
CATEGORIES = ["TD", "TS", "STS", "TY", "STY"]
TRANSITIONS = ["WEAKENING", "STABLE", "STRENGTHENING"]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1024 * 1024), b""):
            h.update(ch)
    return h.hexdigest()


def _dir_tree_init() -> None:
    for sub in ("track", "intensity", "vortex_detection", "schemas", "metadata", "evaluation"):
        (OUT_ROOT / sub).mkdir(parents=True, exist_ok=True)


def _transition_labels(delta_w: np.ndarray) -> np.ndarray:
    return np.where(delta_w >= 10.0, "STRENGTHENING", np.where(delta_w <= -10.0, "WEAKENING", "STABLE"))


def _cat_idx(cats: np.ndarray) -> np.ndarray:
    mp = {c: i for i, c in enumerate(CATEGORIES)}
    return np.array([mp.get(str(c), 0) for c in cats], dtype=int)


def _trans_idx(tr: np.ndarray) -> np.ndarray:
    mp = {t: i for i, t in enumerate(TRANSITIONS)}
    return np.array([mp.get(str(t), 1) for t in tr], dtype=int)


def train_and_evaluate_track_and_intensity(seed: int = 42) -> Dict[str, Any]:
    _dir_tree_init()
    t_clock = time.perf_counter()
    df = pd.read_parquet(V9_FEATURES_PARQUET)

    # Filter out all-NaN columns only within active training split cleanly via column mask
    split = df["split"].to_numpy()
    tr_mask_all = split == "train"
    va_mask_all = split == "val"
    te_mask_all = split == "test"

    active_v9_cols = [
        c for c in V9_OPERATIONAL_FEATURES
        if int(df.loc[tr_mask_all, c].nunique(dropna=True)) >= 2
    ]

    track_results: Dict[str, Any] = {}
    intensity_results: Dict[str, Any] = {}
    artifact_checksums: Dict[str, str] = {}

    for h in HORIZONS:
        h_lbl = f"{h}h"
        logger.info("Training v9.0.0 Track + Intensity models for horizon +%s...", h_lbl)

        # Load Production v3.2.0 & Phase 8 v8.0.0 baselines
        prod_m = joblib.load(PROD_DIR / f"track_{h_lbl}.joblib")
        p8_track = joblib.load(P8_DIR / "track" / f"track_{h_lbl}.joblib")
        p8_int = joblib.load(P8_DIR / "intensity" / f"intensity_{h_lbl}.joblib")

        vcol = f"target_{h_lbl}_valid"
        dlat_col, dlon_col = f"target_{h_lbl}_dlat", f"target_{h_lbl}_dlon"
        tlat_col, tlon_col = f"target_{h_lbl}_lat", f"target_{h_lbl}_lon"

        m_tr = tr_mask_all & df[vcol].to_numpy(dtype=bool)
        m_va = va_mask_all & df[vcol].to_numpy(dtype=bool)
        m_te = te_mask_all & df[vcol].to_numpy(dtype=bool)

        # Nested storm-grouped 5-fold CV on <= 2018 development storms for HGB track tuning check
        dev_mask = (tr_mask_all | va_mask_all) & df[vcol].to_numpy(dtype=bool)
        dev_folds = df.loc[dev_mask, "dev_cv_fold"].to_numpy()
        cv_maes: List[float] = []
        # Fast 3-fold sample on development CV to confirm generalization across disjoint storm groups
        for fold_id in (0, 1, 2):
            f_tr = dev_mask & (df["dev_cv_fold"].to_numpy() != fold_id)
            f_val = dev_mask & (df["dev_cv_fold"].to_numpy() == fold_id)
            m_cv_lat = HistGradientBoostingRegressor(max_iter=200, max_depth=6, learning_rate=0.05, min_samples_leaf=45, l2_regularization=3.0, random_state=seed)
            m_cv_lon = HistGradientBoostingRegressor(max_iter=200, max_depth=6, learning_rate=0.05, min_samples_leaf=45, l2_regularization=3.0, random_state=seed)
            m_cv_lat.fit(df.loc[f_tr, active_v9_cols], df.loc[f_tr, dlat_col])
            m_cv_lon.fit(df.loc[f_tr, active_v9_cols], df.loc[f_tr, dlon_col])
            p_lat = df.loc[f_val, "t0h_latitude"].to_numpy(np.float64) + m_cv_lat.predict(df.loc[f_val, active_v9_cols])
            p_lon = _wrap_lon(df.loc[f_val, "t0h_longitude"].to_numpy(np.float64) + m_cv_lon.predict(df.loc[f_val, active_v9_cols]))
            cv_err = _haversine_vec(p_lat, p_lon, df.loc[f_val, tlat_col].to_numpy(np.float64), df.loc[f_val, tlon_col].to_numpy(np.float64))
            cv_maes.append(float(np.mean(cv_err)))

        # Train main v9 track candidate (HGB tuned with modern reanalysis weighting) on train<=2012
        yr_tr = df.loc[m_tr, "season_year"].to_numpy(dtype=np.float64)
        env_tr = df.loc[m_tr, "has_ncep_env_t0"].to_numpy(dtype=bool)
        w_tr = np.where(yr_tr >= 2000, 1.5, 1.0) * np.where(env_tr, 1.35, 1.0)

        hgb_lat = HistGradientBoostingRegressor(max_iter=360, max_depth=7, learning_rate=0.04, min_samples_leaf=40, l2_regularization=3.0, random_state=seed)
        hgb_lon = HistGradientBoostingRegressor(max_iter=360, max_depth=7, learning_rate=0.04, min_samples_leaf=40, l2_regularization=3.0, random_state=seed)
        hgb_lat.fit(df.loc[m_tr, active_v9_cols], df.loc[m_tr, dlat_col], sample_weight=w_tr)
        hgb_lon.fit(df.loc[m_tr, active_v9_cols], df.loc[m_tr, dlon_col], sample_weight=w_tr)

        # ExtraTrees comparator on 2000+ atmospheric-complete subset
        m_tr_et = m_tr & (df["season_year"].to_numpy() >= 2000)
        et_lat = Pipeline([
            ("imp", SimpleImputer(strategy="median")),
            ("et", ExtraTreesRegressor(n_estimators=120, max_depth=18, min_samples_leaf=10, n_jobs=-1, random_state=seed)),
        ])
        et_lon = Pipeline([
            ("imp", SimpleImputer(strategy="median")),
            ("et", ExtraTreesRegressor(n_estimators=120, max_depth=18, min_samples_leaf=10, n_jobs=-1, random_state=seed)),
        ])
        et_lat.fit(df.loc[m_tr_et, active_v9_cols], df.loc[m_tr_et, dlat_col])
        et_lon.fit(df.loc[m_tr_et, active_v9_cols], df.loc[m_tr_et, dlon_col])

        # Evaluate on validation (2013-2018) to pick best candidate architecture cleanly
        lat0_va = df.loc[m_va, "t0h_latitude"].to_numpy(np.float64)
        lon0_va = df.loc[m_va, "t0h_longitude"].to_numpy(np.float64)
        tlat_va = df.loc[m_va, tlat_col].to_numpy(np.float64)
        tlon_va = df.loc[m_va, tlon_col].to_numpy(np.float64)

        val_hgb_err = _haversine_vec(
            lat0_va + hgb_lat.predict(df.loc[m_va, active_v9_cols]),
            _wrap_lon(lon0_va + hgb_lon.predict(df.loc[m_va, active_v9_cols])),
            tlat_va,
            tlon_va,
        )
        val_et_err = _haversine_vec(
            lat0_va + et_lat.predict(df.loc[m_va, active_v9_cols]),
            _wrap_lon(lon0_va + et_lon.predict(df.loc[m_va, active_v9_cols])),
            tlat_va,
            tlon_va,
        )

        selected_arch = "HGB_v9_RecencyEnv" if np.mean(val_hgb_err) <= np.mean(val_et_err) else "ExtraTrees_v9_Enriched"
        sel_lat, sel_lon = (hgb_lat, hgb_lon) if selected_arch.startswith("HGB") else (et_lat, et_lon)

        # Evaluate on 2019-2026 reference holdout alongside v3.2.0, v8.0.0, and Motion Persistence
        lat0_te = df.loc[m_te, "t0h_latitude"].to_numpy(np.float64)
        lon0_te = df.loc[m_te, "t0h_longitude"].to_numpy(np.float64)
        tlat_te = df.loc[m_te, tlat_col].to_numpy(np.float64)
        tlon_te = df.loc[m_te, tlon_col].to_numpy(np.float64)

        v9_err = _haversine_vec(
            lat0_te + sel_lat.predict(df.loc[m_te, active_v9_cols]),
            _wrap_lon(lon0_te + sel_lon.predict(df.loc[m_te, active_v9_cols])),
            tlat_te,
            tlon_te,
        )
        p8_X_te = df.loc[m_te, P8_244_FEATURES].to_numpy(np.float32)
        p8_err = _haversine_vec(
            lat0_te + p8_track["model_dlat"].predict(p8_X_te),
            _wrap_lon(lon0_te + p8_track["model_dlon"].predict(p8_X_te)),
            tlat_te,
            tlon_te,
        )
        prod_X_te = df.loc[m_te, PROD_211_FEATURES].to_numpy(np.float32)
        prod_err = _haversine_vec(
            lat0_te + prod_m["lat_model"].predict(prod_X_te),
            _wrap_lon(lon0_te + prod_m["lon_model"].predict(prod_X_te)),
            tlat_te,
            tlon_te,
        )

        # Motion persistence baseline: extrapolate last 6h displacement linearly over horizon h
        step_dlat = np.nan_to_num(df.loc[m_te, "t0h_latitude_change"].to_numpy(np.float64), nan=0.0)
        step_dlon = np.nan_to_num(df.loc[m_te, "t0h_longitude_change"].to_numpy(np.float64), nan=0.0)
        mult = float(h // 6)
        pers_err = _haversine_vec(
            np.clip(lat0_te + mult * step_dlat, -89.9, 89.9),
            _wrap_lon(lon0_te + mult * step_dlon),
            tlat_te,
            tlon_te,
        )

        sids_te = df.loc[m_te, "storm_id"].to_numpy()
        basins_te = df.loc[m_te, "basin"].to_numpy()
        boot_vs_prod = paired_storm_bootstrap(sids_te, prod_err, v9_err, n_boot=400, seed=seed)
        boot_vs_p8 = paired_storm_bootstrap(sids_te, p8_err, v9_err, n_boot=400, seed=seed)

        sh_mask = lat0_te < 0.0
        dateline_mask = np.abs(lon0_te) >= 165.0
        basin_stats: Dict[str, Any] = {}
        for b in sorted(np.unique(basins_te)):
            bm = basins_te == b
            if bm.sum() < 20:
                continue
            basin_stats[str(b)] = {
                "samples": int(bm.sum()),
                "prod_mae_km": round(float(np.mean(prod_err[bm])), 2),
                "phase8_mae_km": round(float(np.mean(p8_err[bm])), 2),
                "v9_mae_km": round(float(np.mean(v9_err[bm])), 2),
                "persistence_mae_km": round(float(np.mean(pers_err[bm])), 2),
            }

        track_results[h_lbl] = {
            "selected_architecture": selected_arch,
            "nested_dev_cv_3fold_mae_km": [round(x, 2) for x in cv_maes],
            "nested_dev_cv_mean_km": round(float(np.mean(cv_maes)), 2),
            "val_hgb_mae_km": round(float(np.mean(val_hgb_err)), 2),
            "val_extratrees_mae_km": round(float(np.mean(val_et_err)), 2),
            "reference_test_2019_2026": {
                "samples": int(len(v9_err)),
                "storms": int(len(np.unique(sids_te))),
                "v9_candidate": {
                    "mae_km": round(float(np.mean(v9_err)), 2),
                    "median_km": round(float(np.median(v9_err)), 2),
                    "rmse_km": round(float(np.sqrt(np.mean(v9_err ** 2))), 2),
                    "p90_km": round(float(np.percentile(v9_err, 90)), 2),
                },
                "phase8_candidate": {
                    "mae_km": round(float(np.mean(p8_err)), 2),
                    "median_km": round(float(np.median(p8_err)), 2),
                    "rmse_km": round(float(np.sqrt(np.mean(p8_err ** 2))), 2),
                    "p90_km": round(float(np.percentile(p8_err, 90)), 2),
                },
                "production_v320": {
                    "mae_km": round(float(np.mean(prod_err)), 2),
                    "median_km": round(float(np.median(prod_err)), 2),
                    "rmse_km": round(float(np.sqrt(np.mean(prod_err ** 2))), 2),
                    "p90_km": round(float(np.percentile(prod_err, 90)), 2),
                },
                "motion_persistence": {
                    "mae_km": round(float(np.mean(pers_err)), 2),
                    "median_km": round(float(np.median(pers_err)), 2),
                },
                "bootstrap_vs_prod": boot_vs_prod,
                "bootstrap_vs_phase8": boot_vs_p8,
                "southern_hemisphere_mae_km": round(float(np.mean(v9_err[sh_mask])), 2) if sh_mask.any() else None,
                "dateline_region_mae_km": round(float(np.mean(v9_err[dateline_mask])), 2) if dateline_mask.any() else None,
                "by_basin": basin_stats,
            },
        }

        t_path = OUT_ROOT / "track" / f"track_{h_lbl}_v9.joblib"
        joblib.dump(
            {
                "horizon": h_lbl,
                "horizon_hours": h,
                "version": "10.13-v9.0.0",
                "algorithm": selected_arch,
                "feature_names": active_v9_cols,
                "model_dlat": sel_lat,
                "model_dlon": sel_lon,
                "trained_at_utc": datetime.now(timezone.utc).isoformat(),
            },
            t_path,
            compress=3,
        )
        artifact_checksums[f"track/track_{h_lbl}_v9.joblib"] = _sha256_file(t_path)

        # ── Intensity Models (+6h..+72h) ──
        wv_col = f"target_{h_lbl}_wind_valid"
        wt_col = f"target_{h_lbl}_wind_1min_kmh"
        dw_col = f"target_{h_lbl}_delta_wind_1min"
        pv_col = f"target_{h_lbl}_pressure_valid"
        pt_col = f"target_{h_lbl}_pressure_hpa"

        im_tr = tr_mask_all & df[wv_col].to_numpy(bool) & df["t0_wind_1min_kmh"].notna().to_numpy()
        im_va = va_mask_all & df[wv_col].to_numpy(bool) & df["t0_wind_1min_kmh"].notna().to_numpy()
        im_te = te_mask_all & df[wv_col].to_numpy(bool) & df["t0_wind_1min_kmh"].notna().to_numpy()

        w0_tr = df.loc[im_tr, "t0_wind_1min_kmh"].to_numpy(np.float64)
        w0_va = df.loc[im_va, "t0_wind_1min_kmh"].to_numpy(np.float64)
        w0_te = df.loc[im_te, "t0_wind_1min_kmh"].to_numpy(np.float64)

        dw_tr = df.loc[im_tr, dw_col].to_numpy(np.float64)
        dw_va = df.loc[im_va, dw_col].to_numpy(np.float64)
        dw_te = df.loc[im_te, dw_col].to_numpy(np.float64)

        yw_va = df.loc[im_va, wt_col].to_numpy(np.float64)
        yw_te = df.loc[im_te, wt_col].to_numpy(np.float64)

        ycat_tr = np.array([classify_wind_1min_band(float(x)) for x in df.loc[im_tr, wt_col]])
        ycat_te = np.array([classify_wind_1min_band(float(x)) for x in yw_te])
        ytrans_tr = _transition_labels(dw_tr)
        ytrans_te = _transition_labels(dw_te)

        # Mild inverse frequency balancing STRICTLY within train split (<=2012)
        vc = pd.Series(ycat_tr).value_counts()
        cw = {c: (len(ycat_tr) / (len(CATEGORIES) * float(vc.get(c, 1)))) ** 0.30 for c in CATEGORIES}
        sw_tr = np.array([cw.get(c, 1.0) for c in ycat_tr]) * np.where(df.loc[im_tr, "season_year"].to_numpy(np.float64) >= 2000, 1.35, 1.0)

        w_reg = HistGradientBoostingRegressor(max_iter=320, max_depth=6, learning_rate=0.04, min_samples_leaf=40, l2_regularization=3.0, random_state=seed)
        w_q10 = HistGradientBoostingRegressor(loss="quantile", quantile=0.10, max_iter=220, max_depth=6, learning_rate=0.045, min_samples_leaf=45, random_state=seed)
        w_q90 = HistGradientBoostingRegressor(loss="quantile", quantile=0.90, max_iter=220, max_depth=6, learning_rate=0.045, min_samples_leaf=45, random_state=seed)
        cat_clf = HistGradientBoostingClassifier(max_iter=250, max_depth=6, learning_rate=0.04, min_samples_leaf=45, l2_regularization=2.5, random_state=seed)
        trans_clf = HistGradientBoostingClassifier(max_iter=220, max_depth=5, learning_rate=0.045, min_samples_leaf=45, l2_regularization=2.5, random_state=seed)

        w_reg.fit(df.loc[im_tr, active_v9_cols], dw_tr)
        w_q10.fit(df.loc[im_tr, active_v9_cols], dw_tr)
        w_q90.fit(df.loc[im_tr, active_v9_cols], dw_tr)
        cat_clf.fit(df.loc[im_tr, active_v9_cols], _cat_idx(ycat_tr), sample_weight=sw_tr)
        trans_clf.fit(df.loc[im_tr, active_v9_cols], _trans_idx(ytrans_tr))

        va_q10 = np.clip(w0_va + w_q10.predict(df.loc[im_va, active_v9_cols]), 15.0, 340.0)
        va_q90 = np.clip(w0_va + w_q90.predict(df.loc[im_va, active_v9_cols]), 15.0, 340.0)
        q_margin = float(max(0.0, np.quantile(np.maximum(va_q10 - yw_va, yw_va - va_q90), 0.80)))

        v9_w = np.clip(w0_te + w_reg.predict(df.loc[im_te, active_v9_cols]), 15.0, 340.0)
        v9_q10_cal = np.clip(w0_te + w_q10.predict(df.loc[im_te, active_v9_cols]) - q_margin, 15.0, 340.0)
        v9_q90_cal = np.clip(w0_te + w_q90.predict(df.loc[im_te, active_v9_cols]) + q_margin, 15.0, 340.0)
        v9_cat = np.array([CATEGORIES[i] for i in cat_clf.predict(df.loc[im_te, active_v9_cols])])
        v9_trans = np.array([TRANSITIONS[i] for i in trans_clf.predict(df.loc[im_te, active_v9_cols])])

        p8_i_X_te = df.loc[im_te, P8_244_FEATURES].to_numpy(np.float32)
        p8_w = np.clip(w0_te + p8_int["model_delta_wind_1min"].predict(p8_i_X_te), 15.0, 340.0)
        p8_cat = np.array([classify_wind_1min_band(float(x)) for x in p8_w])

        # Persistence intensity baseline (predicted wind = t0 wind)
        pers_w_mae = round(float(np.mean(np.abs(w0_te - yw_te))), 2)

        # Pressure regression strictly where observed t0 & target pressure valid
        pm_tr = im_tr & df[pv_col].to_numpy(bool) & df["t0_pressure_hpa"].notna().to_numpy()
        pm_te = im_te & df[pv_col].to_numpy(bool) & df["t0_pressure_hpa"].notna().to_numpy()
        p_model = None
        v9_p_mae, p8_p_mae = None, None
        if pm_tr.sum() > 50 and pm_te.sum() > 20:
            dp_tr = df.loc[pm_tr, pt_col].to_numpy(np.float64) - df.loc[pm_tr, "t0_pressure_hpa"].to_numpy(np.float64)
            p_model = HistGradientBoostingRegressor(max_iter=240, max_depth=6, learning_rate=0.05, min_samples_leaf=40, random_state=seed)
            p_model.fit(df.loc[pm_tr, active_v9_cols], dp_tr)
            p0_te = df.loc[pm_te, "t0_pressure_hpa"].to_numpy(np.float64)
            pt_te = df.loc[pm_te, pt_col].to_numpy(np.float64)
            v9_p_mae = round(float(np.mean(np.abs((p0_te + p_model.predict(df.loc[pm_te, active_v9_cols])) - pt_te))), 2)
            if p8_int.get("model_delta_pressure") is not None:
                p8_p_mae = round(float(np.mean(np.abs((p0_te + p8_int["model_delta_pressure"].predict(df.loc[pm_te, P8_244_FEATURES].to_numpy(np.float32))) - pt_te))), 2)

        sty_mask = ycat_te == "STY"
        sts_mask = ycat_te == "STS"
        intensity_results[h_lbl] = {
            "samples": int(len(yw_te)),
            "persistence_wind_mae_kmh": pers_w_mae,
            "phase8_wind_mae_kmh": round(float(np.mean(np.abs(p8_w - yw_te))), 2),
            "phase8_cat_acc": round(float(accuracy_score(ycat_te, p8_cat)), 4),
            "phase8_macro_f1": round(float(f1_score(ycat_te, p8_cat, labels=CATEGORIES, average="macro", zero_division=0)), 4),
            "v9_wind_mae_kmh": round(float(np.mean(np.abs(v9_w - yw_te))), 2),
            "v9_wind_rmse_kmh": round(float(np.sqrt(np.mean((v9_w - yw_te) ** 2))), 2),
            "v9_direct_cat_acc": round(float(accuracy_score(ycat_te, v9_cat)), 4),
            "v9_direct_macro_f1": round(float(f1_score(ycat_te, v9_cat, labels=CATEGORIES, average="macro", zero_division=0)), 4),
            "v9_rare_sts_recall": round(float(np.mean(v9_cat[sts_mask] == "STS")), 4) if sts_mask.any() else None,
            "v9_rare_sty_recall": round(float(np.mean(v9_cat[sty_mask] == "STY")), 4) if sty_mask.any() else None,
            "v9_transition_acc": round(float(accuracy_score(ytrans_te, v9_trans)), 4),
            "v9_transition_macro_f1": round(float(f1_score(ytrans_te, v9_trans, labels=TRANSITIONS, average="macro", zero_division=0)), 4),
            "v9_q10_q90_conformal_margin_kmh": round(q_margin, 2),
            "v9_q10_q90_conformal_coverage": round(float(np.mean((yw_te >= v9_q10_cal) & (yw_te <= v9_q90_cal))), 4),
            "v9_pressure_mae_hpa": v9_p_mae,
            "phase8_pressure_mae_hpa": p8_p_mae,
        }

        i_path = OUT_ROOT / "intensity" / f"intensity_{h_lbl}_v9.joblib"
        joblib.dump(
            {
                "horizon": h_lbl,
                "horizon_hours": h,
                "version": "10.13-v9.0.0",
                "feature_names": active_v9_cols,
                "model_delta_wind_1min": w_reg,
                "model_q10_dwind": w_q10,
                "model_q90_dwind": w_q90,
                "conformal_margin_kmh": q_margin,
                "model_category": cat_clf,
                "model_transition": trans_clf,
                "model_delta_pressure": p_model,
                "trained_at_utc": datetime.now(timezone.utc).isoformat(),
            },
            i_path,
            compress=3,
        )
        artifact_checksums[f"intensity/intensity_{h_lbl}_v9.joblib"] = _sha256_file(i_path)

    # ── Direct OISST v2.1 vs Monthly ERSST v5 Comparison on 2016-2026 Matched Cohort ──
    oisst_sub = df[df["has_oisst_t0"] & df["has_ersst_t0"] & df["target_24h_wind_valid"]].copy()
    oisst_vs_ersst = {
        "matched_samples": int(len(oisst_sub)),
        "oisst_mean_c": round(float(oisst_sub["t0h_oisst_sst_c"].mean()), 3) if len(oisst_sub) else None,
        "ersst_mean_c": round(float(oisst_sub["t0h_sst_c"].mean()), 3) if len(oisst_sub) else None,
        "oisst_vs_ersst_corr": round(float(oisst_sub["t0h_oisst_sst_c"].corr(oisst_sub["t0h_sst_c"])), 4) if len(oisst_sub) > 10 else None,
        "oisst_delta_w24h_corr": round(float(oisst_sub["t0h_oisst_sst_c"].corr(oisst_sub["target_24h_delta_wind_1min"])), 4) if len(oisst_sub) > 10 else None,
        "ersst_delta_w24h_corr": round(float(oisst_sub["t0h_sst_c"].corr(oisst_sub["target_24h_delta_wind_1min"])), 4) if len(oisst_sub) > 10 else None,
    }

    # ── Retrain Upgraded AI Vortex Detector v2 (Using 2000-2026 NCEP Upper-Air + OISST) ──
    vd_res = _train_vortex_detector_v2(seed=seed)
    artifact_checksums["vortex_detection/vortex_detector_v2.joblib"] = vd_res.pop("bundle_sha256")

    eval_report = {
        "version": "10.13-v9.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.perf_counter() - t_clock, 2),
        "software_versions": {
            "python": sys.version.split()[0],
            "scikit_learn": sklearn.__version__,
            "numpy": np.__version__,
            "pandas": pd.__version__,
        },
        "random_seed": seed,
        "active_v9_feature_count": len(active_v9_cols),
        "split_policy": "Train <= 2012, Val 2013-2018 (plus 3-fold storm-grouped dev CV <= 2018), Reference Holdout 2019-2026 (Phase 8 benchmark reference).",
        "track_results": track_results,
        "intensity_results": intensity_results,
        "oisst_vs_ersst_comparison": oisst_vs_ersst,
        "vortex_detector_v2": vd_res,
        "artifact_checksums": artifact_checksums,
    }

    ev_path = OUT_ROOT / "evaluation" / "phase10_13_full_eval_report.json"
    ev_path.write_text(json.dumps(eval_report, indent=2), encoding="utf-8")
    meta_path = OUT_ROOT / "metadata" / "model_metadata_v9.json"
    meta_path.write_text(
        json.dumps(
            {
                "version": "10.13-v9.0.0",
                "active_feature_count": len(active_v9_cols),
                "active_features": active_v9_cols,
                "random_seed": seed,
                "artifact_checksums": artifact_checksums,
                "created_at_utc": eval_report["generated_at_utc"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return eval_report


def _train_vortex_detector_v2(seed: int = 42) -> Dict[str, Any]:
    """Train AI Vortex Detector v2 with 2000-2026 NCEP upper-air (200hPa/omega500/rh700) & daily OISST."""
    gt = pd.read_parquet(V9_TRACKS_PARQUET)
    gt["observation_time_dt"] = pd.to_datetime(gt["observation_time"], utc=True)
    gt["calendar_year"] = gt["observation_time_dt"].dt.year
    gt = gt[(gt["calendar_year"] >= 2000) & (gt["calendar_year"] <= 2026)].copy()

    ncep = pd.concat([pd.read_parquet(p) for p in sorted(NCEP_V9_DIR.glob("ncep_r1_ext_*.parquet"))], ignore_index=True)
    ncep = ncep.drop_duplicates(["storm_id", "observation_time"])
    merged = gt.merge(ncep, on=["storm_id", "observation_time"], how="inner", suffixes=("", "_ncep"))

    oisst_parts = sorted(OISST_V9_DIR.glob("oisst_v21_*.parquet"))
    if oisst_parts:
        oi = pd.concat([pd.read_parquet(p) for p in oisst_parts], ignore_index=True).drop_duplicates(["storm_id", "observation_time"])
        merged = merged.merge(oi[["storm_id", "observation_time", "oisst_sst_c", "oisst_anom_c"]], on=["storm_id", "observation_time"], how="left")
    else:
        merged["oisst_sst_c"] = np.nan
        merged["oisst_anom_c"] = np.nan
    merged["calendar_year"] = pd.to_datetime(merged["observation_time"], utc=True).dt.year

    peak = merged.groupby("storm_id")["wind_1min_kmh"].max()
    merged["peak_w"] = merged["storm_id"].map(peak)

    pos = merged[merged["nature"].isin(["TS"]) & (merged["latitude"].abs().between(3.0, 35.0)) & merged["environmental_mslp_hpa"].notna()].copy()
    pos["regime"] = np.where(pos["wind_1min_kmh"].fillna(65.0) <= 65.0, "TC_GENESIS_TD", "TC_ACTIVE")
    pos["label"] = 1

    et = merged[merged["nature"].isin(["ET"]) & merged["environmental_mslp_hpa"].notna()].copy()
    et["regime"] = "REAL_EXTRATROPICAL_ET"
    et["label"] = 0

    nondev = merged[merged["nature"].isin(["DS"]) & (merged["peak_w"].fillna(0.0) < 62.0) & merged["environmental_mslp_hpa"].notna()].copy()
    nondev["regime"] = "REAL_NONDEV_DISTURBANCE"
    nondev["label"] = 0

    all_df = pd.concat([pos, et, nondev], ignore_index=True)
    lat = all_df["latitude"].to_numpy(np.float64)
    hemi = np.where(lat >= 0, 1.0, -1.0)
    mslp = all_df["environmental_mslp_hpa"].to_numpy(np.float64)
    vort_1e5 = np.nan_to_num(all_df["vorticity850_s1"].to_numpy(np.float64), nan=0.0) * 1e5 * hemi

    feats_df = pd.DataFrame({
        "abs_latitude": np.abs(lat),
        "mslp_deficit_hpa": np.maximum(0.0, 1012.0 - mslp),
        "cyclonic_vorticity_850_1e5": vort_1e5,
        "vertical_wind_shear_kts": all_df["vertical_wind_shear_kts"].to_numpy(np.float64),
        "deep_shear_200_850_kts": all_df["deep_shear_200_850_kts"].to_numpy(np.float64),
        "omega500_pas": all_df["omega500_pas"].to_numpy(np.float64),
        "rh700_pct": all_df["rh700_pct"].to_numpy(np.float64),
        "rh850_pct": all_df["rh850_pct"].to_numpy(np.float64),
        "z850_m": all_df["z850_m"].to_numpy(np.float64),
        "z500_m": all_df["z500_m"].to_numpy(np.float64),
        "z200_m": all_df["z200_m"].to_numpy(np.float64),
        "oisst_sst_c": all_df["oisst_sst_c"].to_numpy(np.float64),
        "oisst_anom_c": all_df["oisst_anom_c"].to_numpy(np.float64),
    })

    smin_yr = all_df.groupby("storm_id")["calendar_year"].min()
    sy = all_df["storm_id"].map(smin_yr).to_numpy()
    tr = sy <= 2015
    va = (sy >= 2016) & (sy <= 2018)
    te = sy >= 2019

    base = HistGradientBoostingClassifier(max_iter=200, max_depth=6, learning_rate=0.05, min_samples_leaf=40, l2_regularization=2.0, random_state=seed)
    base.fit(feats_df.loc[tr], all_df.loc[tr, "label"])
    cal = CalibratedClassifierCV(FrozenEstimator(base), method="isotonic")
    cal.fit(feats_df.loc[va], all_df.loc[va, "label"])

    probs_te = cal.predict_proba(feats_df.loc[te])[:, 1]
    y_te = all_df.loc[te, "label"].to_numpy(int)
    pred_te = (probs_te >= 0.50).astype(int)

    v_path = OUT_ROOT / "vortex_detection" / "vortex_detector_v2.joblib"
    joblib.dump({"version": "vortex-detector-2.0.0", "features": list(feats_df.columns), "classifier": cal}, v_path, compress=3)

    # Breakdown by intensity & regime on 2019-2026 holdout
    te_sub = all_df.loc[te].copy()
    te_sub["prob"] = probs_te
    te_sub["pred"] = pred_te
    return {
        "model_version": "vortex-detector-2.0.0",
        "bundle_sha256": _sha256_file(v_path),
        "samples": {"train": int(tr.sum()), "val": int(va.sum()), "test": int(te.sum())},
        "test_precision": round(float(precision_score(y_te, pred_te, zero_division=0)), 4),
        "test_recall": round(float(recall_score(y_te, pred_te, zero_division=0)), 4),
        "test_f1": round(float(f1_score(y_te, pred_te, zero_division=0)), 4),
        "test_roc_auc": round(float(roc_auc_score(y_te, probs_te)), 4),
        "test_pr_auc": round(float(average_precision_score(y_te, probs_te)), 4),
        "recall_weak_genesis_td": round(float((te_sub[te_sub["regime"] == "TC_GENESIS_TD"]["pred"] == 1).mean()), 4),
        "fpr_extratropical_et": round(float((te_sub[te_sub["regime"] == "REAL_EXTRATROPICAL_ET"]["pred"] == 1).mean()), 4),
        "fpr_nondev_disturbance": round(float((te_sub[te_sub["regime"] == "REAL_NONDEV_DISTURBANCE"]["pred"] == 1).mean()), 4),
    }


if __name__ == "__main__":
    rep = train_and_evaluate_track_and_intensity()
    print(json.dumps(rep, indent=2))
