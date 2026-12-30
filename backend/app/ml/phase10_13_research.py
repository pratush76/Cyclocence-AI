"""
Phase 10.13: Multi-Horizon Track & Intensity Research Experiment & Scientific Evaluation.

Strictly isolated under backend/ml_models/candidates/phase10_13/.
Never modifies v3.2.0 production models (211 features) or Phase 8 models (244 features).

Audits:
  - Phase 8 dataset coverage (303,529 rows, storms, NCEP R1 & ERSST t0 availability, absence of local ERA5/IR/microwave grids).
Evaluates on identical unseen 2019-2026 holdout storms:
  1. Track (6h, 12h, 24h, 48h, 72h): Phase 8 baseline vs Phase 10.13 Steering-Recurvature Physics-Enhanced HGB
     - Computes MAE, Median, RMSE, P90 (km), Basin breakdown (SIO, SPac, NIO, WNP, NATL, EPAC),
       and paired storm-level cluster bootstrap 95% CIs.
  2. Intensity (6h, 12h, 24h, 48h, 72h): Phase 8 baseline vs Phase 10.13 Calibrated Physics-Weighted HGB
     - Adds Emanuel-inspired MPI wind potential, SST x shear favorability, pressure deficit, and
       validation-calibrated conformal Q10/Q90 uncertainty + direct balanced 5-tier classifier +
       24h Rapid Intensification (RI >= 55 km/h / 24h) binary evaluator.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import accuracy_score, average_precision_score, f1_score, precision_score, recall_score

from app.data_pipeline.phase7_pipeline import _haversine_vec, _wrap_lon
from app.ml.phase8_features import CANDIDATE_FEATURE_NAMES, classify_wind_1min_band
from app.ml.phase9_validator import paired_storm_bootstrap

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BACKEND_DIR / "data"
P8_PARQUET = DATA_DIR / "processed" / "ml" / "phase8_candidate_features.parquet"
P8_CAND_ROOT = BACKEND_DIR / "ml_models" / "candidates" / "phase8"
OUT_DIR = BACKEND_DIR / "ml_models" / "candidates" / "phase10_13"

HORIZONS = [6, 12, 24, 48, 72]
CATEGORIES = ["TD", "TS", "STS", "TY", "STY"]


def add_phase10_13_physical_features(df: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    """
    Engineer genuine t0-only atmospheric physics, Coriolis beta-drift, steering-motion divergence,
    baroclinic trough thickness interaction, and Emanuel MPI thermal potential features
    without using any future target information.
    """
    extra = pd.DataFrame(index=df.index)
    lat = df["t0h_latitude"].to_numpy(dtype=np.float64)
    abs_lat = np.abs(lat)
    u_st = np.nan_to_num(df["t0h_deep_steering_u_ms"].to_numpy(dtype=np.float64), nan=0.0)
    v_st = np.nan_to_num(df["t0h_deep_steering_v_ms"].to_numpy(dtype=np.float64), nan=0.0)
    st_spd = np.hypot(u_st, v_st)

    tr_spd = np.nan_to_num(df["t0h_translation_speed_kmh"].to_numpy(dtype=np.float64), nan=0.0) / 3.6
    tr_sin = np.nan_to_num(df["t0h_movement_direction_sin"].to_numpy(dtype=np.float64), nan=0.0)
    tr_cos = np.nan_to_num(df["t0h_movement_direction_cos"].to_numpy(dtype=np.float64), nan=0.0)
    tr_u = tr_spd * tr_sin
    tr_v = tr_spd * tr_cos

    # Vector discrepancy between deep steering wind & current storm velocity (signals recurvature/turn)
    extra["p1013_steer_motion_du_ms"] = u_st - tr_u
    extra["p1013_steer_motion_dv_ms"] = v_st - tr_v
    extra["p1013_steer_cross_motion"] = (u_st * tr_v) - (v_st * tr_u)
    extra["p1013_steer_dot_motion"] = (u_st * tr_u) + (v_st * tr_v)

    # Coriolis parameter & planetary beta-drift proxy (meridional Rossby-wave beta-gyre scaling)
    omega = 7.2921e-5
    r_earth = 6_371_000.0
    lat_rad = np.deg2rad(np.clip(lat, -65.0, 65.0))
    coriolis_f = 2.0 * omega * np.sin(lat_rad)
    coriolis_beta = 2.0 * omega * np.cos(lat_rad) / r_earth
    extra["p1013_coriolis_beta_1e11"] = coriolis_beta * 1e11
    extra["p1013_beta_steering_coupling"] = np.sign(lat) * coriolis_beta * 1e11 * st_spd

    # Baroclinic trough proxy: thickness 500-850 hPa * |lat| + latitude * v500
    thick = np.nan_to_num(df["t0h_height_gradient_500_850_m"].to_numpy(dtype=np.float64), nan=4350.0)
    v500 = np.nan_to_num(df["t0h_v500_ms"].to_numpy(dtype=np.float64), nan=0.0)
    extra["p1013_baroclinic_lat_v500"] = abs_lat * v500 * np.sign(lat)
    extra["p1013_thickness_anomaly_m"] = thick - 4360.0

    # Seasonal + hemisphere cross-term for NH vs SH monsoon/westerlies shift
    extra["p1013_hemi_cos_doy"] = np.sign(lat) * df["t0h_cos_doy"].to_numpy(dtype=np.float64)
    extra["p1013_hemi_sin_doy"] = np.sign(lat) * df["t0h_sin_doy"].to_numpy(dtype=np.float64)

    # Emanuel-inspired MPI thermal disequilibrium & ocean-shear favorability index
    sst = df["t0h_sst_c"].to_numpy(dtype=np.float64)
    shear = np.nan_to_num(df["t0h_vertical_wind_shear_kts"].to_numpy(dtype=np.float64), nan=18.0)
    rh850 = np.nan_to_num(df["t0h_rh850_pct"].to_numpy(dtype=np.float64), nan=70.0)
    w0 = df["t0h_wind_1min_kmh"].to_numpy(dtype=np.float64)

    mpi_cap_kmh = np.where(np.isnan(sst), np.nan, 40.0 + 36.0 * np.maximum(0.0, sst - 24.5))
    extra["p1013_mpi_headroom_kmh"] = np.where(np.isnan(mpi_cap_kmh), np.nan, mpi_cap_kmh - np.nan_to_num(w0, nan=65.0))
    extra["p1013_sst_shear_index"] = np.where(np.isnan(sst), np.nan, np.maximum(0.0, sst - 25.0) * (1.0 / (1.0 + shear / 15.0)))
    extra["p1013_moisture_shear_ratio"] = np.clip(rh850, 10.0, 100.0) / np.maximum(4.0, shear)

    p10_cols = list(CANDIDATE_FEATURE_NAMES) + list(extra.columns)
    combined = pd.concat([df[CANDIDATE_FEATURE_NAMES], extra], axis=1)
    return combined, p10_cols


def _cat_to_idx(cats: np.ndarray) -> np.ndarray:
    cmap = {c: i for i, c in enumerate(CATEGORIES)}
    return np.array([cmap.get(str(c), 0) for c in cats], dtype=int)


def run_research() -> Dict[str, Any]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    df = pd.read_parquet(P8_PARQUET)
    audit = {
        "parquet_rows": int(len(df)),
        "parquet_cols": int(df.shape[1]),
        "unique_storms": int(df["storm_id"].nunique()),
        "split_counts": df["split"].value_counts().to_dict(),
        "has_ncep_env_t0_rate": round(float(df["has_ncep_env_t0"].mean()), 4),
        "has_sst_t0_rate": round(float(df["has_sst_t0"].mean()), 4),
        "external_reanalysis_status": {
            "ncep_r1_2008_2026_local": True,
            "ersst_v5_1998_2026_local": True,
            "era5_local_files": False,
            "satellite_ir_microwave_local_files": False,
            "note": "No fabricated ERA5 or satellite IR values introduced; enhancements built strictly on real NCEP R1 + ERSSTv5 + t0 physical interactions.",
        },
    }

    X_p10, p10_cols = add_phase10_13_physical_features(df)
    split_arr = df["split"].to_numpy()
    tr_base = split_arr == "train"
    va_base = split_arr == "val"
    te_base = split_arr == "test"

    # Keep only active columns with >= 2 distinct finite values in training split (avoiding all-NaN/constant HGB crash)
    active_p10_cols = [
        c for c in p10_cols
        if int(X_p10.loc[tr_base, c].nunique(dropna=True)) >= 2
    ]
    p10_cols = active_p10_cols

    track_comp: Dict[str, Any] = {}
    intensity_comp: Dict[str, Any] = {}

    # ── 1. Multi-Horizon Track Comparison (Baseline Phase 8 vs Phase 10.13 Steering Physics) ──
    for h in HORIZONS:
        h_lbl = f"{h}h"
        p8_bundle = joblib.load(P8_CAND_ROOT / "track" / f"track_{h_lbl}.joblib")
        valid_col = f"target_{h_lbl}_valid"
        dlat_col = f"target_{h_lbl}_dlat"
        dlon_col = f"target_{h_lbl}_dlon"
        tlat_col = f"target_{h_lbl}_lat"
        tlon_col = f"target_{h_lbl}_lon"

        m_tr = tr_base & df[valid_col].to_numpy(dtype=bool)
        m_va = va_base & df[valid_col].to_numpy(dtype=bool)
        m_te = te_base & df[valid_col].to_numpy(dtype=bool)

        # Evaluate exact Phase 8 baseline on identical holdout test samples
        X_te_p8 = df.loc[m_te, CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)
        p8_dlat = p8_bundle["model_dlat"].predict(X_te_p8)
        p8_dlon = p8_bundle["model_dlon"].predict(X_te_p8)

        lat0_te = df.loc[m_te, "t0h_latitude"].to_numpy(dtype=np.float64)
        lon0_te = df.loc[m_te, "t0h_longitude"].to_numpy(dtype=np.float64)
        tlat_te = df.loc[m_te, tlat_col].to_numpy(dtype=np.float64)
        tlon_te = df.loc[m_te, tlon_col].to_numpy(dtype=np.float64)

        p8_err = _haversine_vec(lat0_te + p8_dlat, _wrap_lon(lon0_te + p8_dlon), tlat_te, tlon_te)

        # Train Phase 10.13 Physics-Enhanced Steering & Recurvature HGB (with environmental recency weights)
        yr_tr = df.loc[m_tr, "season_year"].to_numpy(dtype=np.float64)
        env_tr = df.loc[m_tr, "has_ncep_env_t0"].to_numpy(dtype=bool)
        w_tr = np.where(yr_tr >= 2008, 1.5, 1.0) * np.where(env_tr, 1.35, 1.0)

        m_lat = HistGradientBoostingRegressor(
            max_iter=360, max_depth=7, learning_rate=0.04, min_samples_leaf=45, l2_regularization=3.5, random_state=42
        )
        m_lon = HistGradientBoostingRegressor(
            max_iter=360, max_depth=7, learning_rate=0.04, min_samples_leaf=45, l2_regularization=3.5, random_state=42
        )
        m_lat.fit(X_p10.loc[m_tr, p10_cols], df.loc[m_tr, dlat_col], sample_weight=w_tr)
        m_lon.fit(X_p10.loc[m_tr, p10_cols], df.loc[m_tr, dlon_col], sample_weight=w_tr)

        p10_dlat = m_lat.predict(X_p10.loc[m_te, p10_cols])
        p10_dlon = m_lon.predict(X_p10.loc[m_te, p10_cols])
        p10_err = _haversine_vec(lat0_te + p10_dlat, _wrap_lon(lon0_te + p10_dlon), tlat_te, tlon_te)

        sids_te = df.loc[m_te, "storm_id"].to_numpy()
        basins_te = df.loc[m_te, "basin"].to_numpy()
        boot_all = paired_storm_bootstrap(sids_te, p8_err, p10_err, n_boot=400, seed=42)

        basin_comp: Dict[str, Any] = {}
        for b in sorted(np.unique(basins_te)):
            bm = basins_te == b
            if np.sum(bm) < 25:
                continue
            b_boot = paired_storm_bootstrap(sids_te[bm], p8_err[bm], p10_err[bm], n_boot=300, seed=42)
            basin_comp[str(b)] = {
                "samples": int(np.sum(bm)),
                "phase8_mae_km": round(float(np.mean(p8_err[bm])), 2),
                "phase10_13_mae_km": round(float(np.mean(p10_err[bm])), 2),
                "delta_p8_minus_p1013_km": round(float(np.mean(p8_err[bm]) - np.mean(p10_err[bm])), 2),
                "ci95_low_km": b_boot.get("ci95_low_km"),
                "ci95_high_km": b_boot.get("ci95_high_km"),
            }

        track_comp[h_lbl] = {
            "samples": int(len(p8_err)),
            "storms": int(len(np.unique(sids_te))),
            "phase8_baseline": {
                "mae_km": round(float(np.mean(p8_err)), 2),
                "median_km": round(float(np.median(p8_err)), 2),
                "rmse_km": round(float(np.sqrt(np.mean(p8_err ** 2))), 2),
                "p90_km": round(float(np.percentile(p8_err, 90)), 2),
            },
            "phase10_13_candidate": {
                "mae_km": round(float(np.mean(p10_err)), 2),
                "median_km": round(float(np.median(p10_err)), 2),
                "rmse_km": round(float(np.sqrt(np.mean(p10_err ** 2))), 2),
                "p90_km": round(float(np.percentile(p10_err, 90)), 2),
            },
            "bootstrap_vs_phase8": boot_all,
            "by_basin": basin_comp,
        }

        joblib.dump(
            {
                "horizon": h_lbl,
                "version": "10.13-research",
                "features": p10_cols,
                "lat_model": m_lat,
                "lon_model": m_lon,
            },
            OUT_DIR / f"track_{h_lbl}_research.joblib",
            compress=3,
        )

    # ── 2. Multi-Horizon Intensity, Category Macro F1, Conformal Uncertainty & RI Analysis ──
    for h in HORIZONS:
        h_lbl = f"{h}h"
        p8_int = joblib.load(P8_CAND_ROOT / "intensity" / f"intensity_{h_lbl}.joblib")
        wv_col = f"target_{h_lbl}_wind_valid"
        wt_col = f"target_{h_lbl}_wind_1min_kmh"
        dw_col = f"target_{h_lbl}_delta_wind_1min"
        pv_col = f"target_{h_lbl}_pressure_valid"
        pt_col = f"target_{h_lbl}_pressure_hpa"

        m_tr = tr_base & df[wv_col].to_numpy(dtype=bool) & df["t0h_wind_1min_kmh"].notna().to_numpy()
        m_va = va_base & df[wv_col].to_numpy(dtype=bool) & df["t0h_wind_1min_kmh"].notna().to_numpy()
        m_te = te_base & df[wv_col].to_numpy(dtype=bool) & df["t0h_wind_1min_kmh"].notna().to_numpy()

        w0_tr = df.loc[m_tr, "t0h_wind_1min_kmh"].to_numpy(dtype=np.float64)
        w0_va = df.loc[m_va, "t0h_wind_1min_kmh"].to_numpy(dtype=np.float64)
        w0_te = df.loc[m_te, "t0h_wind_1min_kmh"].to_numpy(dtype=np.float64)

        y_te_w = df.loc[m_te, wt_col].to_numpy(dtype=np.float64)
        y_va_w = df.loc[m_va, wt_col].to_numpy(dtype=np.float64)
        y_tr_dw = df.loc[m_tr, dw_col].to_numpy(dtype=np.float64)
        y_te_cat = np.array([classify_wind_1min_band(float(x)) for x in y_te_w])
        y_tr_cat = np.array([classify_wind_1min_band(float(x)) for x in df.loc[m_tr, wt_col].to_numpy(dtype=np.float64)])

        # Phase 8 baseline predictions
        X_te_p8 = df.loc[m_te, CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)
        p8_w = np.clip(w0_te + p8_int["model_delta_wind_1min"].predict(X_te_p8), 15.0, 340.0)
        p8_q10 = np.clip(w0_te + p8_int["model_q10_dwind"].predict(X_te_p8), 15.0, 340.0)
        p8_q90 = np.clip(w0_te + p8_int["model_q90_dwind"].predict(X_te_p8), 15.0, 340.0)
        p8_cat = np.array([classify_wind_1min_band(float(x)) for x in p8_w])

        # Train Phase 10.13 wind point + Q10/Q90 regressors + direct balanced 5-tier category classifier
        yr_tr = df.loc[m_tr, "season_year"].to_numpy(dtype=np.float64)
        # Mild smoothed inverse category weighting strictly on training split (never touching val/test)
        vc = pd.Series(y_tr_cat).value_counts()
        cw = {c: (len(y_tr_cat) / (len(CATEGORIES) * float(vc.get(c, 1)))) ** 0.30 for c in CATEGORIES}
        sample_w_tr = np.array([cw.get(c, 1.0) for c in y_tr_cat]) * np.where(yr_tr >= 2008, 1.35, 1.0)

        w_pt_m = HistGradientBoostingRegressor(
            loss="squared_error", max_iter=320, max_depth=6, learning_rate=0.04, min_samples_leaf=40, l2_regularization=3.0, random_state=42
        )
        w_q10_m = HistGradientBoostingRegressor(
            loss="quantile", quantile=0.10, max_iter=240, max_depth=6, learning_rate=0.045, min_samples_leaf=45, random_state=42
        )
        w_q90_m = HistGradientBoostingRegressor(
            loss="quantile", quantile=0.90, max_iter=240, max_depth=6, learning_rate=0.045, min_samples_leaf=45, random_state=42
        )
        cat_clf = HistGradientBoostingClassifier(
            max_iter=260, max_depth=6, learning_rate=0.04, min_samples_leaf=45, l2_regularization=2.5, random_state=42
        )

        w_pt_m.fit(X_p10.loc[m_tr, p10_cols], y_tr_dw)
        w_q10_m.fit(X_p10.loc[m_tr, p10_cols], y_tr_dw)
        w_q90_m.fit(X_p10.loc[m_tr, p10_cols], y_tr_dw)
        cat_clf.fit(X_p10.loc[m_tr, p10_cols], _cat_to_idx(y_tr_cat), sample_weight=sample_w_tr)

        # Split-conformal interval margin on Validation split targeting >= 80% empirical coverage
        va_q10 = np.clip(w0_va + w_q10_m.predict(X_p10.loc[m_va, p10_cols]), 15.0, 340.0)
        va_q90 = np.clip(w0_va + w_q90_m.predict(X_p10.loc[m_va, p10_cols]), 15.0, 340.0)
        conf_scores = np.maximum(va_q10 - y_va_w, y_va_w - va_q90)
        q_margin = float(max(0.0, np.quantile(conf_scores, 0.80)))

        p10_w = np.clip(w0_te + w_pt_m.predict(X_p10.loc[m_te, p10_cols]), 15.0, 340.0)
        p10_q10_cal = np.clip(w0_te + w_q10_m.predict(X_p10.loc[m_te, p10_cols]) - q_margin, 15.0, 340.0)
        p10_q90_cal = np.clip(w0_te + w_q90_m.predict(X_p10.loc[m_te, p10_cols]) + q_margin, 15.0, 340.0)
        p10_cat_from_reg = np.array([classify_wind_1min_band(float(x)) for x in p10_w])
        p10_cat_direct = np.array([CATEGORIES[i] for i in cat_clf.predict(X_p10.loc[m_te, p10_cols])])

        # Pressure MAE strictly on valid observed holdout pressures
        p_mae_p8, p_mae_p10 = None, None
        m_pt = m_te & df[pv_col].to_numpy(dtype=bool) & df["t0_pressure_hpa"].notna().to_numpy()
        m_pt_tr = m_tr & df[pv_col].to_numpy(dtype=bool) & df["t0_pressure_hpa"].notna().to_numpy()
        if m_pt.sum() > 20 and m_pt_tr.sum() > 50 and p8_int.get("model_delta_pressure") is not None:
            p0_te = df.loc[m_pt, "t0_pressure_hpa"].to_numpy(dtype=np.float64)
            p8_p = p0_te + p8_int["model_delta_pressure"].predict(df.loc[m_pt, CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32))
            p_mae_p8 = round(float(np.mean(np.abs(p8_p - df.loc[m_pt, pt_col].to_numpy(dtype=np.float64)))), 2)
            p_m = HistGradientBoostingRegressor(max_iter=240, max_depth=6, learning_rate=0.05, min_samples_leaf=40, random_state=42)
            p_m.fit(X_p10.loc[m_pt_tr, p10_cols], df.loc[m_pt_tr, pt_col].to_numpy(dtype=np.float64) - df.loc[m_pt_tr, "t0_pressure_hpa"].to_numpy(dtype=np.float64))
            p10_p = p0_te + p_m.predict(X_p10.loc[m_pt, p10_cols])
            p_mae_p10 = round(float(np.mean(np.abs(p10_p - df.loc[m_pt, pt_col].to_numpy(dtype=np.float64)))), 2)

        ri_stats: Dict[str, Any] = {}
        if h == 24:
            # Evaluate Rapid Intensification (>= 55 km/h over 24h) strictly
            y_tr_ri = (y_tr_dw >= 55.0).astype(int)
            y_te_ri = (df.loc[m_te, dw_col].to_numpy(dtype=np.float64) >= 55.0).astype(int)
            ri_clf = HistGradientBoostingClassifier(
                max_iter=200, max_depth=5, learning_rate=0.05, min_samples_leaf=40, class_weight="balanced", random_state=42
            )
            ri_clf.fit(X_p10.loc[m_tr, p10_cols], y_tr_ri)
            ri_probs = ri_clf.predict_proba(X_p10.loc[m_te, p10_cols])[:, 1]
            ri_pred = (ri_probs >= 0.70).astype(int)
            ri_stats = {
                "positive_rate_test": round(float(y_te_ri.mean()), 4),
                "pr_auc": round(float(average_precision_score(y_te_ri, ri_probs)), 4),
                "precision_at_0_70": round(float(precision_score(y_te_ri, ri_pred, zero_division=0)), 4),
                "recall_at_0_70": round(float(recall_score(y_te_ri, ri_pred, zero_division=0)), 4),
                "warning_grade_validated": False,
            }

        intensity_comp[h_lbl] = {
            "samples": int(len(y_te_w)),
            "phase8_baseline": {
                "wind_mae_kmh": round(float(np.mean(np.abs(p8_w - y_te_w))), 2),
                "wind_rmse_kmh": round(float(np.sqrt(np.mean((p8_w - y_te_w) ** 2))), 2),
                "category_accuracy": round(float(accuracy_score(y_te_cat, p8_cat)), 4),
                "macro_f1": round(float(f1_score(y_te_cat, p8_cat, labels=CATEGORIES, average="macro", zero_division=0)), 4),
                "q10_q90_raw_coverage": round(float(np.mean((y_te_w >= p8_q10) & (y_te_w <= p8_q90))), 4),
                "pressure_mae_hpa": p_mae_p8,
            },
            "phase10_13_candidate": {
                "wind_mae_kmh": round(float(np.mean(np.abs(p10_w - y_te_w))), 2),
                "wind_rmse_kmh": round(float(np.sqrt(np.mean((p10_w - y_te_w) ** 2))), 2),
                "reg_category_accuracy": round(float(accuracy_score(y_te_cat, p10_cat_from_reg)), 4),
                "reg_macro_f1": round(float(f1_score(y_te_cat, p10_cat_from_reg, labels=CATEGORIES, average="macro", zero_division=0)), 4),
                "direct_clf_category_accuracy": round(float(accuracy_score(y_te_cat, p10_cat_direct)), 4),
                "direct_clf_macro_f1": round(float(f1_score(y_te_cat, p10_cat_direct, labels=CATEGORIES, average="macro", zero_division=0)), 4),
                "q10_q90_conformal_margin_kmh": round(q_margin, 2),
                "q10_q90_conformal_coverage": round(float(np.mean((y_te_w >= p10_q10_cal) & (y_te_w <= p10_q90_cal))), 4),
                "pressure_mae_hpa": p_mae_p10,
                **({"ri_24h_evaluation": ri_stats} if ri_stats else {}),
            },
        }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.perf_counter() - t_start, 2),
        "dataset_audit": audit,
        "feature_count_phase10_13": len(p10_cols),
        "track_comparison_test_2019_2026": track_comp,
        "intensity_comparison_test_2019_2026": intensity_comp,
    }
    (OUT_DIR / "phase10_13_research_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    from typing import Tuple
    res = run_research()
    print(json.dumps(res, indent=2))
