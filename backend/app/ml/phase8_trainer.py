"""
GSD Phase 8.3 – 8.8 — Candidate Multi-Horizon Track, Wind Intensity, Transition & Pressure Models.

Strictly isolated from production artifacts:
- Production 5 .joblib models & feature_schema_used.json are NEVER overwritten or modified.
- Reads phase8_candidate_features.parquet and trains candidates under:
    backend/ml_models/candidates/phase8/{track,intensity,metadata,evaluation}/

Compares candidates on identical Test holdout samples (storm_start_year >= 2019) against:
- Existing Production 211-feature ML models
- Motion Persistence baseline (for track)
- Intensity Persistence & Trend baselines (for wind, categories, transitions, pressure)
"""

from __future__ import annotations

import hashlib
import json
import logging
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import BaseEstimator, ClassifierMixin, RegressorMixin
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.pipeline import Pipeline

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.data_pipeline.phase7_pipeline import _calc_error_summary, _haversine_vec, _unwrap_lon_diff, _wrap_lon
from app.ml.dataset import FULL_FEATURE_NAMES as PROD_211_FEATURES, HORIZON_HOURS, TARGET_HORIZONS
from app.ml.phase8_features import (
    CANDIDATE_FEATURE_NAMES,
    CANDIDATE_SCHEMA_VERSION,
    ActiveFeatureEstimator as _ActiveFeatureEstimator,
    candidate_schema_dict,
    classify_wind_1min_band,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("cyclone_api.phase8_trainer")

RANDOM_SEED = 42
PROD_MODEL_DIR = BACKEND_DIR / "ml_models" / "track"
P8_FEATURES_PARQUET = BACKEND_DIR / "data" / "processed" / "ml" / "phase8_candidate_features.parquet"
P8_CAND_ROOT = BACKEND_DIR / "ml_models" / "candidates" / "phase8"
P8_TRACK_DIR = P8_CAND_ROOT / "track"
P8_INTENSITY_DIR = P8_CAND_ROOT / "intensity"
P8_META_DIR = P8_CAND_ROOT / "metadata"
P8_EVAL_DIR = P8_CAND_ROOT / "evaluation"

DISPLAY_CATEGORIES = ["TD", "TS", "STS", "TY", "STY"]
TRANSITION_LABELS = ["WEAKENING", "STABLE", "STRENGTHENING"]  # 0, 1, 2
TRANSITION_THRESHOLD_KMH = 10.0  # ~5.4 kt standard operational change threshold


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _motion_persistence_coords(df_sub: pd.DataFrame, horizon_hours: int) -> Tuple[np.ndarray, np.ndarray]:
    """24h-smoothed linear motion vector extrapolated to +H hours cleanly across dateline."""
    t0_lat = df_sub["t0h_latitude"].to_numpy(dtype=np.float64)
    t0_lon = df_sub["t0h_longitude"].to_numpy(dtype=np.float64)
    dlat_rate = df_sub["net_lat_change_24h"].to_numpy(dtype=np.float64) / 24.0
    dlon_rate = df_sub["net_lon_change_24h"].to_numpy(dtype=np.float64) / 24.0
    pred_lat = np.clip(t0_lat + dlat_rate * float(horizon_hours), -90.0, 90.0)
    pred_lon = _wrap_lon(t0_lon + dlon_rate * float(horizon_hours))
    return pred_lat, pred_lon


def _transition_class_array(delta_wind: np.ndarray) -> np.ndarray:
    """Map wind delta (km/h) to 0=WEAKENING, 1=STABLE, 2=STRENGTHENING."""
    return np.where(
        delta_wind <= -TRANSITION_THRESHOLD_KMH,
        0,
        np.where(delta_wind >= TRANSITION_THRESHOLD_KMH, 2, 1),
    ).astype(np.int32)


def _cat_series(winds: np.ndarray) -> List[str]:
    return [classify_wind_1min_band(float(w)) or "UNKNOWN" for w in winds]


def _basin_track_breakdown(
    df_sub: pd.DataFrame,
    cand_errs: np.ndarray,
    prod_errs: Optional[np.ndarray],
    pers_errs: np.ndarray,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for basin, grp in df_sub.groupby("basin"):
        idx = grp.index.to_numpy()
        storms_n = int(grp["storm_id"].nunique())
        entry: Dict[str, Any] = {
            "samples": int(len(idx)),
            "storms": storms_n,
            "candidate_mae_km": round(float(np.mean(cand_errs[idx])), 2),
            "candidate_median_km": round(float(np.median(cand_errs[idx])), 2),
            "persistence_mae_km": round(float(np.mean(pers_errs[idx])), 2),
        }
        if prod_errs is not None:
            entry["production_mae_km"] = round(float(np.mean(prod_errs[idx])), 2)
            entry["delta_vs_prod_km"] = round(entry["production_mae_km"] - entry["candidate_mae_km"], 2)
        if storms_n < 15:
            entry["evidence_note"] = f"INSUFFICIENT_BASIN_TEST_SAMPLES (only {storms_n} storms)"
        out[str(basin)] = entry
    return out


# _ActiveFeatureEstimator is imported from app.ml.phase8_features so joblib pickles under an importable module path.


def _build_sample_weights(df_train: pd.DataFrame, mode: str) -> Optional[np.ndarray]:
    if mode == "uniform":
        return None
    yrs = df_train["season_year"].to_numpy(dtype=np.int32)
    has_env = df_train["has_ncep_env_t0"].to_numpy(dtype=bool)
    w = np.ones(len(df_train), dtype=np.float64)
    w = np.where(yrs >= 1979, 2.0, w)
    w = np.where(yrs >= 1998, 3.0, w)
    w = np.where(has_env, 4.5, w)
    return w


def train_and_evaluate_phase8(
    features_path: Path = P8_FEATURES_PARQUET,
    save_artifacts: bool = True,
) -> Dict[str, Any]:
    t0_all = time.time()
    for d in (P8_TRACK_DIR, P8_INTENSITY_DIR, P8_META_DIR, P8_EVAL_DIR):
        d.mkdir(parents=True, exist_ok=True)

    logger.info("Loading Phase 8 candidate dataset: %s", features_path)
    df = pd.read_parquet(features_path)
    dataset_sha = _sha256_file(features_path)

    train_all = df.loc[df["split"] == "train"].reset_index(drop=True)
    val_all = df.loc[df["split"] == "val"].reset_index(drop=True)
    test_all = df.loc[df["split"] == "test"].reset_index(drop=True)

    assert len(set(train_all["storm_id"]) & set(val_all["storm_id"])) == 0
    assert len(set(train_all["storm_id"]) & set(test_all["storm_id"])) == 0
    assert len(set(val_all["storm_id"]) & set(test_all["storm_id"])) == 0

    X_train_full = train_all[CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)
    X_val_full = val_all[CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)
    X_test_full = test_all[CANDIDATE_FEATURE_NAMES].to_numpy(dtype=np.float32)

    X_test_prod = test_all[PROD_211_FEATURES].to_numpy(dtype=np.float32)

    track_report: Dict[str, Any] = {}
    intensity_report: Dict[str, Any] = {}
    transition_report: Dict[str, Any] = {}
    pressure_report: Dict[str, Any] = {}
    explainability_report: Dict[str, Any] = {}

    # ════════════════════════════════════════════════════════════════════════
    # MODEL A: CANDIDATE TRACK REGRESSORS (+6h .. +72h)
    # ════════════════════════════════════════════════════════════════════════
    for h_name in TARGET_HORIZONS:
        h_hours = HORIZON_HOURS[h_name]
        logger.info("=== [Track %s] Training & selecting candidate on Val (2013-2018) ===", h_name)

        tr_mask = train_all[f"target_{h_name}_valid"].to_numpy(dtype=bool)
        va_mask = val_all[f"target_{h_name}_valid"].to_numpy(dtype=bool)
        te_mask = test_all[f"target_{h_name}_valid"].to_numpy(dtype=bool)

        X_tr = X_train_full[tr_mask]
        X_va = X_val_full[va_mask]
        X_te = X_test_full[te_mask]
        y_tr_lat = train_all.loc[tr_mask, f"target_{h_name}_dlat"].to_numpy(np.float64)
        y_tr_lon = train_all.loc[tr_mask, f"target_{h_name}_dlon"].to_numpy(np.float64)
        va_df = val_all.loc[va_mask].reset_index(drop=True)
        te_df = test_all.loc[te_mask].reset_index(drop=True)
        te_prod_X = X_test_prod[te_mask]

        va_true_lat = va_df[f"target_{h_name}_lat"].to_numpy(np.float64)
        va_true_lon = va_df[f"target_{h_name}_lon"].to_numpy(np.float64)
        va_t0_lat = va_df["t0h_latitude"].to_numpy(np.float64)
        va_t0_lon = va_df["t0h_longitude"].to_numpy(np.float64)

        configs = [
            (
                "HGB_Tuned_Uniform",
                "uniform",
                dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=63, min_samples_leaf=50, l2_regularization=0.2, random_state=RANDOM_SEED),
            ),
            (
                "HGB_RecencyEnvWeighted",
                "recency_env",
                dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=63, min_samples_leaf=50, l2_regularization=0.2, random_state=RANDOM_SEED),
            ),
        ]

        best_val_mae = float("inf")
        best_bundle: Optional[Dict[str, Any]] = None
        val_candidates_summary: Dict[str, Any] = {}

        for cfg_name, wmode, params in configs:
            sw = _build_sample_weights(train_all.loc[tr_mask], wmode)
            m_lat = _ActiveFeatureEstimator(HistGradientBoostingRegressor(**params))
            m_lon = _ActiveFeatureEstimator(HistGradientBoostingRegressor(**params))
            m_lat.fit(X_tr, y_tr_lat, sample_weight=sw)
            m_lon.fit(X_tr, y_tr_lon, sample_weight=sw)

            p_lat = np.clip(va_t0_lat + m_lat.predict(X_va), -90.0, 90.0)
            p_lon = _wrap_lon(va_t0_lon + m_lon.predict(X_va))
            va_errs = _haversine_vec(va_true_lat, va_true_lon, p_lat, p_lon)
            va_mae = float(np.mean(va_errs))
            val_candidates_summary[cfg_name] = {
                "val_mae_km": round(va_mae, 2),
                "val_median_km": round(float(np.median(va_errs)), 2),
                "val_rmse_km": round(float(np.sqrt(np.mean(va_errs ** 2))), 2),
            }
            logger.info("  [Track %s] %s Val MAE=%.2f km", h_name, cfg_name, va_mae)
            if va_mae < best_val_mae:
                best_val_mae = va_mae
                best_bundle = {
                    "arch": cfg_name,
                    "weight_mode": wmode,
                    "params": params,
                    "model_dlat": m_lat,
                    "model_dlon": m_lon,
                }

        # ExtraTrees baseline comparison on Val (subsampled train <= 60k recent rows for bounded training time)
        et_recent = train_all.loc[tr_mask].tail(60000)
        X_et_tr = et_recent[CANDIDATE_FEATURE_NAMES].to_numpy(np.float32)
        y_et_lat = et_recent[f"target_{h_name}_dlat"].to_numpy(np.float64)
        y_et_lon = et_recent[f"target_{h_name}_dlon"].to_numpy(np.float64)
        et_lat = _ActiveFeatureEstimator(Pipeline([("imp", SimpleImputer(strategy="median")), ("et", ExtraTreesRegressor(n_estimators=50, max_depth=16, min_samples_leaf=20, n_jobs=-1, random_state=RANDOM_SEED))]))
        et_lon = _ActiveFeatureEstimator(Pipeline([("imp", SimpleImputer(strategy="median")), ("et", ExtraTreesRegressor(n_estimators=50, max_depth=16, min_samples_leaf=20, n_jobs=-1, random_state=RANDOM_SEED))]))
        et_lat.fit(X_et_tr, y_et_lat)
        et_lon.fit(X_et_tr, y_et_lon)
        et_va_errs = _haversine_vec(
            va_true_lat,
            va_true_lon,
            np.clip(va_t0_lat + et_lat.predict(X_va), -90.0, 90.0),
            _wrap_lon(va_t0_lon + et_lon.predict(X_va)),
        )
        val_candidates_summary["ExtraTrees_Baseline_Recent60k"] = {
            "val_mae_km": round(float(np.mean(et_va_errs)), 2),
            "val_median_km": round(float(np.median(et_va_errs)), 2),
        }

        # Final untouched TEST evaluation (2019-2026)
        assert best_bundle is not None
        te_true_lat = te_df[f"target_{h_name}_lat"].to_numpy(np.float64)
        te_true_lon = te_df[f"target_{h_name}_lon"].to_numpy(np.float64)
        te_t0_lat = te_df["t0h_latitude"].to_numpy(np.float64)
        te_t0_lon = te_df["t0h_longitude"].to_numpy(np.float64)
        te_sids = te_df["storm_id"].to_numpy()

        cand_p_lat = np.clip(te_t0_lat + best_bundle["model_dlat"].predict(X_te), -90.0, 90.0)
        cand_p_lon = _wrap_lon(te_t0_lon + best_bundle["model_dlon"].predict(X_te))
        cand_errs = _haversine_vec(te_true_lat, te_true_lon, cand_p_lat, cand_p_lon)

        pers_lat, pers_lon = _motion_persistence_coords(te_df, h_hours)
        pers_errs = _haversine_vec(te_true_lat, te_true_lon, pers_lat, pers_lon)

        # Load & run Production 211 model on identical matched Test samples
        prod_errs = None
        prod_path = PROD_MODEL_DIR / f"track_{h_name}.joblib"
        if prod_path.exists():
            prod_bundle = joblib.load(prod_path)
            prod_lat_m = prod_bundle.get("lat_model") or prod_bundle.get("model_dlat")
            prod_lon_m = prod_bundle.get("lon_model") or prod_bundle.get("model_dlon")
            prod_p_lat = np.clip(te_t0_lat + prod_lat_m.predict(te_prod_X), -90.0, 90.0)
            prod_p_lon = _wrap_lon(te_t0_lon + prod_lon_m.predict(te_prod_X))
            prod_errs = _haversine_vec(te_true_lat, te_true_lon, prod_p_lat, prod_p_lon)

        cand_summary = _calc_error_summary(cand_errs, te_sids)
        pers_summary = _calc_error_summary(pers_errs, te_sids)
        prod_summary = _calc_error_summary(prod_errs, te_sids) if prod_errs is not None else None

        # Enriched-only test subset comparison
        env_te_mask = te_df["has_ncep_env_t0"].to_numpy(dtype=bool)
        env_subset = None
        if np.any(env_te_mask):
            env_subset = {
                "samples": int(np.sum(env_te_mask)),
                "candidate_mae_km": round(float(np.mean(cand_errs[env_te_mask])), 2),
                "production_mae_km": round(float(np.mean(prod_errs[env_te_mask])), 2) if prod_errs is not None else None,
                "persistence_mae_km": round(float(np.mean(pers_errs[env_te_mask])), 2),
            }

        track_report[h_name] = {
            "selected_architecture": best_bundle["arch"],
            "val_selection": val_candidates_summary,
            "train_samples": int(np.sum(tr_mask)),
            "val_samples": int(np.sum(va_mask)),
            "test_candidate": cand_summary,
            "test_production": prod_summary,
            "test_motion_persistence": pers_summary,
            "improvement_vs_production_km": round(prod_summary["mae_km"] - cand_summary["mae_km"], 2) if prod_summary else None,
            "improvement_vs_production_pct": round(((prod_summary["mae_km"] - cand_summary["mae_km"]) / prod_summary["mae_km"]) * 100.0, 2) if prod_summary else None,
            "win_rate_vs_production_pct": round(float(np.mean(cand_errs < prod_errs) * 100.0), 2) if prod_errs is not None else None,
            "improvement_vs_persistence_km": round(pers_summary["mae_km"] - cand_summary["mae_km"], 2),
            "win_rate_vs_persistence_pct": round(float(np.mean(cand_errs < pers_errs) * 100.0), 2),
            "enriched_test_subset": env_subset,
            "by_basin": _basin_track_breakdown(te_df, cand_errs, prod_errs, pers_errs),
        }

        if save_artifacts:
            artifact = {
                "horizon": h_name,
                "horizon_hours": h_hours,
                "model_type": "candidate_phase8_track",
                "algorithm": best_bundle["arch"],
                "schema_version": CANDIDATE_SCHEMA_VERSION,
                "feature_names": CANDIDATE_FEATURE_NAMES,
                "model_dlat": best_bundle["model_dlat"],
                "model_dlon": best_bundle["model_dlon"],
                "trained_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            joblib.dump(artifact, P8_TRACK_DIR / f"track_{h_name}.joblib", compress=3)

        if h_name == "24h":
            rng_idx = np.random.RandomState(RANDOM_SEED).choice(len(X_va), size=min(2500, len(X_va)), replace=False)
            pi_lat = permutation_importance(best_bundle["model_dlat"], X_va[rng_idx], (va_true_lat - va_t0_lat)[rng_idx], n_repeats=3, random_state=RANDOM_SEED)
            pi_lon = permutation_importance(best_bundle["model_dlon"], X_va[rng_idx], _unwrap_lon_diff(va_t0_lon, va_true_lon)[rng_idx], n_repeats=3, random_state=RANDOM_SEED)
            imp = 0.5 * (pi_lat.importances_mean + pi_lon.importances_mean)
            top_idx = np.argsort(imp)[::-1][:15]
            explainability_report["track_24h_top15_val"] = [
                {"feature": CANDIDATE_FEATURE_NAMES[i], "importance_mean": round(float(imp[i]), 5)}
                for i in top_idx
            ]

    # ════════════════════════════════════════════════════════════════════════
    # MODEL B: CANDIDATE INTENSITY WIND, CATEGORY, TRANSITION & PRESSURE (+6h..+72h)
    # ════════════════════════════════════════════════════════════════════════
    for h_name in TARGET_HORIZONS:
        h_hours = HORIZON_HOURS[h_name]
        logger.info("=== [Intensity %s] Training & evaluating wind/transition/pressure ===", h_name)

        tr_w_mask = train_all[f"target_{h_name}_wind_valid"].to_numpy(dtype=bool) & train_all["t0_wind_1min_kmh"].notna().to_numpy()
        va_w_mask = val_all[f"target_{h_name}_wind_valid"].to_numpy(dtype=bool) & val_all["t0_wind_1min_kmh"].notna().to_numpy()
        te_w_mask = test_all[f"target_{h_name}_wind_valid"].to_numpy(dtype=bool) & test_all["t0_wind_1min_kmh"].notna().to_numpy()

        X_tr_w = X_train_full[tr_w_mask]
        X_va_w = X_val_full[va_w_mask]
        X_te_w = X_test_full[te_w_mask]
        y_tr_dw = train_all.loc[tr_w_mask, f"target_{h_name}_delta_wind_1min"].to_numpy(np.float64)
        y_tr_w = train_all.loc[tr_w_mask, f"target_{h_name}_wind_1min_kmh"].to_numpy(np.float64)

        va_t0_w = val_all.loc[va_w_mask, "t0_wind_1min_kmh"].to_numpy(np.float64)
        va_true_w = val_all.loc[va_w_mask, f"target_{h_name}_wind_1min_kmh"].to_numpy(np.float64)

        te_w_df = test_all.loc[te_w_mask].reset_index(drop=True)
        te_t0_w = te_w_df["t0_wind_1min_kmh"].to_numpy(np.float64)
        te_true_w = te_w_df[f"target_{h_name}_wind_1min_kmh"].to_numpy(np.float64)
        te_true_dw = te_w_df[f"target_{h_name}_delta_wind_1min"].to_numpy(np.float64)

        w_configs = [
            ("HGB_DeltaWind_Uniform", "uniform", dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=45, min_samples_leaf=40, l2_regularization=0.3, random_state=RANDOM_SEED)),
            ("HGB_DeltaWind_RecencyEnv", "recency_env", dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=45, min_samples_leaf=40, l2_regularization=0.3, random_state=RANDOM_SEED)),
        ]
        best_w_val_mae = float("inf")
        best_w_bundle: Optional[Dict[str, Any]] = None
        for cname, wmode, params in w_configs:
            sw = _build_sample_weights(train_all.loc[tr_w_mask], wmode)
            m_dw = _ActiveFeatureEstimator(HistGradientBoostingRegressor(**params))
            m_dw.fit(X_tr_w, y_tr_dw, sample_weight=sw)
            va_pred_w = np.clip(va_t0_w + m_dw.predict(X_va_w), 18.5, 325.0)
            va_mae = float(np.mean(np.abs(va_true_w - va_pred_w)))
            if va_mae < best_w_val_mae:
                best_w_val_mae = va_mae
                best_w_bundle = {"arch": cname, "weight_mode": wmode, "params": params, "model_dwind": m_dw, "sw": sw}

        assert best_w_bundle is not None
        # Quantile calibration bounds (10th / 90th percentile -> expected ~80% coverage)
        q10_model = _ActiveFeatureEstimator(HistGradientBoostingRegressor(loss="quantile", quantile=0.10, max_iter=200, learning_rate=0.06, max_leaf_nodes=35, min_samples_leaf=50, random_state=RANDOM_SEED))
        q90_model = _ActiveFeatureEstimator(HistGradientBoostingRegressor(loss="quantile", quantile=0.90, max_iter=200, learning_rate=0.06, max_leaf_nodes=35, min_samples_leaf=50, random_state=RANDOM_SEED))
        q10_model.fit(X_tr_w, y_tr_dw, sample_weight=best_w_bundle["sw"])
        q90_model.fit(X_tr_w, y_tr_dw, sample_weight=best_w_bundle["sw"])

        te_pred_w = np.clip(te_t0_w + best_w_bundle["model_dwind"].predict(X_te_w), 18.5, 325.0)
        te_q10_w = np.clip(te_t0_w + q10_model.predict(X_te_w), 18.5, 325.0)
        te_q90_w = np.clip(te_t0_w + q90_model.predict(X_te_w), 18.5, 325.0)
        interval_cov = float(np.mean((te_true_w >= np.minimum(te_q10_w, te_q90_w)) & (te_true_w <= np.maximum(te_q10_w, te_q90_w))) * 100.0)

        # Persistence & Linear Trend baselines
        pers_pred_w = te_t0_w.copy()
        trend_6h = np.nan_to_num(te_w_df["wind_1min_trend_6h"].to_numpy(np.float64), nan=0.0)
        trend_pred_w = np.clip(te_t0_w + (trend_6h / 6.0) * float(h_hours) * 0.5, 18.5, 325.0)

        true_cats = _cat_series(te_true_w)
        pred_cats = _cat_series(te_pred_w)
        pers_cats = _cat_series(pers_pred_w)
        t0_cats = _cat_series(te_t0_w)

        changed_mask = np.array([t0_cats[i] != true_cats[i] for i in range(len(te_w_df))], dtype=bool)
        cat_acc = float(accuracy_score(true_cats, pred_cats))
        pers_cat_acc = float(accuracy_score(true_cats, pers_cats))
        macro_f1 = float(f1_score(true_cats, pred_cats, labels=DISPLAY_CATEGORIES, average="macro", zero_division=0))
        cm = confusion_matrix(true_cats, pred_cats, labels=DISPLAY_CATEGORIES).tolist()
        trans_cat_acc = float(np.mean([pred_cats[i] == true_cats[i] for i in np.where(changed_mask)[0]])) if np.any(changed_mask) else None

        ml_mae_w = float(np.mean(np.abs(te_true_w - te_pred_w)))
        ml_rmse_w = float(np.sqrt(np.mean((te_true_w - te_pred_w) ** 2)))
        pers_mae_w = float(np.mean(np.abs(te_true_w - pers_pred_w)))
        pers_rmse_w = float(np.sqrt(np.mean((te_true_w - pers_pred_w) ** 2)))
        trend_mae_w = float(np.mean(np.abs(te_true_w - trend_pred_w)))

        intensity_report[h_name] = {
            "selected_architecture": best_w_bundle["arch"],
            "train_samples": int(np.sum(tr_w_mask)),
            "val_samples": int(np.sum(va_w_mask)),
            "test_samples": int(np.sum(te_w_mask)),
            "test_storms": int(te_w_df["storm_id"].nunique()),
            "ml_mae_kmh": round(ml_mae_w, 2),
            "ml_rmse_kmh": round(ml_rmse_w, 2),
            "persistence_mae_kmh": round(pers_mae_w, 2),
            "persistence_rmse_kmh": round(pers_rmse_w, 2),
            "trend_baseline_mae_kmh": round(trend_mae_w, 2),
            "improvement_vs_persistence_kmh": round(pers_mae_w - ml_mae_w, 2),
            "improvement_vs_persistence_pct": round(((pers_mae_w - ml_mae_w) / pers_mae_w) * 100.0, 2) if pers_mae_w > 0 else 0.0,
            "category_accuracy": round(cat_acc, 4),
            "persistence_category_accuracy": round(pers_cat_acc, 4),
            "category_macro_f1": round(macro_f1, 4),
            "category_transition_samples": int(np.sum(changed_mask)),
            "category_transition_accuracy": round(trans_cat_acc, 4) if trans_cat_acc is not None else None,
            "confusion_matrix_labels": DISPLAY_CATEGORIES,
            "confusion_matrix": cm,
            "q10_q90_empirical_coverage_pct": round(interval_cov, 2),
        }

        # Intensity Transition Classifier (WEAKENING / STABLE / STRENGTHENING)
        y_tr_cls = _transition_class_array(y_tr_dw)
        y_te_cls = _transition_class_array(te_true_dw)
        cls_model = _ActiveFeatureEstimator(HistGradientBoostingClassifier(max_iter=250, learning_rate=0.05, max_leaf_nodes=45, min_samples_leaf=50, l2_regularization=0.3, random_state=RANDOM_SEED))
        cls_model.fit(X_tr_w, y_tr_cls, sample_weight=best_w_bundle["sw"])
        te_pred_cls = cls_model.predict(X_te_w)
        cls_acc = float(accuracy_score(y_te_cls, te_pred_cls))
        cls_f1 = float(f1_score(y_te_cls, te_pred_cls, labels=[0, 1, 2], average="macro", zero_division=0))
        # Persistence assumes STABLE (class 1)
        pers_cls_acc = float(accuracy_score(y_te_cls, np.ones_like(y_te_cls)))
        transition_report[h_name] = {
            "test_samples": int(len(y_te_cls)),
            "ml_transition_accuracy": round(cls_acc, 4),
            "ml_transition_macro_f1": round(cls_f1, 4),
            "persistence_stable_accuracy": round(pers_cls_acc, 4),
            "labels": TRANSITION_LABELS,
            "confusion_matrix": confusion_matrix(y_te_cls, te_pred_cls, labels=[0, 1, 2]).tolist(),
        }

        # Central Pressure Model (Feasibility & Accuracy)
        tr_p_mask = train_all[f"target_{h_name}_pressure_valid"].to_numpy(dtype=bool) & train_all["t0_pressure_hpa"].notna().to_numpy()
        te_p_mask = test_all[f"target_{h_name}_pressure_valid"].to_numpy(dtype=bool) & test_all["t0_pressure_hpa"].notna().to_numpy()
        X_tr_p = X_train_full[tr_p_mask]
        X_te_p = X_test_full[te_p_mask]
        y_tr_dp = (train_all.loc[tr_p_mask, f"target_{h_name}_pressure_hpa"] - train_all.loc[tr_p_mask, "t0_pressure_hpa"]).to_numpy(np.float64)
        te_t0_p = test_all.loc[te_p_mask, "t0_pressure_hpa"].to_numpy(np.float64)
        te_true_p = test_all.loc[te_p_mask, f"target_{h_name}_pressure_hpa"].to_numpy(np.float64)

        p_model = _ActiveFeatureEstimator(HistGradientBoostingRegressor(max_iter=250, learning_rate=0.05, max_leaf_nodes=45, min_samples_leaf=40, l2_regularization=0.3, random_state=RANDOM_SEED))
        sw_p = _build_sample_weights(train_all.loc[tr_p_mask], "recency_env")
        p_model.fit(X_tr_p, y_tr_dp, sample_weight=sw_p)
        te_pred_p = np.clip(te_t0_p + p_model.predict(X_te_p), 860.0, 1025.0)
        p_mae = float(np.mean(np.abs(te_true_p - te_pred_p)))
        p_pers_mae = float(np.mean(np.abs(te_true_p - te_t0_p)))
        pressure_report[h_name] = {
            "feasible": True,
            "train_samples": int(np.sum(tr_p_mask)),
            "test_samples": int(np.sum(te_p_mask)),
            "ml_mae_hpa": round(p_mae, 2),
            "ml_rmse_hpa": round(float(np.sqrt(np.mean((te_true_p - te_pred_p) ** 2))), 2),
            "persistence_mae_hpa": round(p_pers_mae, 2),
            "improvement_vs_persistence_hpa": round(p_pers_mae - p_mae, 2),
        }

        if save_artifacts:
            joblib.dump(
                {
                    "horizon": h_name,
                    "horizon_hours": h_hours,
                    "model_type": "candidate_phase8_intensity",
                    "algorithm": best_w_bundle["arch"],
                    "schema_version": CANDIDATE_SCHEMA_VERSION,
                    "feature_names": CANDIDATE_FEATURE_NAMES,
                    "model_delta_wind_1min": best_w_bundle["model_dwind"],
                    "model_q10_dwind": q10_model,
                    "model_q90_dwind": q90_model,
                    "model_transition": cls_model,
                    "model_delta_pressure": p_model,
                    "trained_at_utc": datetime.now(timezone.utc).isoformat(),
                },
                P8_INTENSITY_DIR / f"intensity_{h_name}.joblib",
                compress=3,
            )

        if h_name == "24h":
            rng_idx = np.random.RandomState(RANDOM_SEED).choice(len(X_va_w), size=min(2500, len(X_va_w)), replace=False)
            pi_w = permutation_importance(best_w_bundle["model_dwind"], X_va_w[rng_idx], (va_true_w - va_t0_w)[rng_idx], n_repeats=3, random_state=RANDOM_SEED)
            top_idx = np.argsort(pi_w.importances_mean)[::-1][:15]
            explainability_report["intensity_24h_top15_val"] = [
                {"feature": CANDIDATE_FEATURE_NAMES[i], "importance_mean": round(float(pi_w.importances_mean[i]), 5)}
                for i in top_idx
            ]
            # Rapid intensification (delta >= +55.6 km/h = +30 kt/24h) diagnostic audit
            ri_tr_rate = float(np.mean(y_tr_dw >= 55.6) * 100.0)
            ri_te_rate = float(np.mean(te_true_dw >= 55.6) * 100.0)
            ri_pred_mask = (te_pred_w - te_t0_w) >= 40.0
            ri_true_mask = te_true_dw >= 55.6
            tp = int(np.sum(ri_pred_mask & ri_true_mask))
            fp = int(np.sum(ri_pred_mask & (~ri_true_mask)))
            fn = int(np.sum((~ri_pred_mask) & ri_true_mask))
            explainability_report["rapid_intensification_24h_audit"] = {
                "wmo_criterion": ">= +55.6 km/h (+30 kt) in 24h",
                "train_positive_pct": round(ri_tr_rate, 2),
                "test_positive_count": int(np.sum(ri_true_mask)),
                "test_positive_pct": round(ri_te_rate, 2),
                "regression_signal_recall_at_40kmh_pred": round(tp / max(1, tp + fn), 3),
                "regression_signal_precision_at_40kmh_pred": round(tp / max(1, tp + fp), 3),
                "operational_verdict": "Withheld from standalone RI alerting due to ~3-4% class rarity and moderate precision without inner-core microwave/radar fields.",
            }

    full_report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_sec": round(time.time() - t0_all, 2),
        "dataset_path": str(features_path),
        "dataset_sha256": dataset_sha,
        "schema_version": CANDIDATE_SCHEMA_VERSION,
        "feature_count": len(CANDIDATE_FEATURE_NAMES),
        "random_seed": RANDOM_SEED,
        "environment": {
            "python_version": sys.version,
            "platform": platform.platform(),
            "scikit_learn_version": sklearn.__version__,
            "numpy_version": np.__version__,
            "pandas_version": pd.__version__,
            "joblib_version": joblib.__version__,
        },
        "splits": {
            sp: {
                "sequences": int((df["split"] == sp).sum()),
                "storms": int(df.loc[df["split"] == sp, "storm_id"].nunique()),
                "env_sequences": int(df.loc[df["split"] == sp, "has_ncep_env_t0"].sum()),
                "sst_sequences": int(df.loc[df["split"] == sp, "has_sst_t0"].sum()),
            }
            for sp in ("train", "val", "test")
        },
        "track_evaluation": track_report,
        "intensity_wind_evaluation": intensity_report,
        "intensity_transition_evaluation": transition_report,
        "pressure_evaluation": pressure_report,
        "explainability": explainability_report,
    }

    if save_artifacts:
        with open(P8_META_DIR / "candidate_feature_schema_v1.json", "w", encoding="utf-8") as f:
            json.dump(candidate_schema_dict(), f, indent=2)
        with open(P8_META_DIR / "candidate_metadata.json", "w", encoding="utf-8") as f:
            json.dump(
                {
                    "schema_version": CANDIDATE_SCHEMA_VERSION,
                    "feature_count": len(CANDIDATE_FEATURE_NAMES),
                    "dataset_sha256": dataset_sha,
                    "random_seed": RANDOM_SEED,
                    "trained_at_utc": full_report["generated_at_utc"],
                    "track_artifacts": [f"track_{h}.joblib" for h in TARGET_HORIZONS],
                    "intensity_artifacts": [f"intensity_{h}.joblib" for h in TARGET_HORIZONS],
                    "production_models_untouched": True,
                },
                f,
                indent=2,
            )
        with open(P8_EVAL_DIR / "phase8_evaluation_report.json", "w", encoding="utf-8") as f:
            json.dump(full_report, f, indent=2)

    logger.info("Phase 8 candidate training & evaluation completed in %.1fs", full_report["duration_sec"])
    return full_report


if __name__ == "__main__":
    train_and_evaluate_phase8(save_artifacts=True)
