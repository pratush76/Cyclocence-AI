"""
GSD Phase 10.13.14 — Live Operational Training-Serving Parity Adapter (Schema v9.0.0).

Strictly separated from the 211-feature production schema and Phase 8 `8.0.0` adapter:
  - Extends `Phase8CandidateAdapter` (leading 244 features) with `V9_UPPER_AND_PHYS_EXTRA_FEATURES`
  - Rejects retrospective research-only fields (ERA5 Research Sample) from live inference
  - Preserves IEEE NaN when optional upper-level (200/700 hPa, omega500) or OISST inputs are unavailable
  - Guarantees 1:1 feature ordering & naming parity with `candidate_feature_schema_v9.json`.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.data_pipeline.phase10_13_dataset import (
    V9_OPERATIONAL_FEATURES,
    V9_RESEARCH_ONLY_COLS,
    V9_UPPER_AND_PHYS_EXTRA_FEATURES,
)
from app.ml.phase8_features import Phase8CandidateAdapter

V9_SCHEMA_VERSION = "9.0.0"


def _sf(v: Any) -> float:
    if v is None:
        return float("nan")
    try:
        f = float(v)
        return f if math.isfinite(f) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


class Phase1013OperationalAdapter:
    """Builds exact v9.0.0 operational feature vector from 6h observations and live meteorological fields."""

    def __init__(self) -> None:
        self._p8 = Phase8CandidateAdapter()

    @property
    def feature_names(self) -> List[str]:
        return list(V9_OPERATIONAL_FEATURES)

    def check_live_availability(self, environmental_t0: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Inspect which v9 feature blocks are genuinely populated at live inference t0."""
        env = environmental_t0 or {}
        has_core = all(env.get(k) is not None for k in ("u850_ms", "v850_ms", "u500_ms", "v500_ms"))
        has_upper = any(env.get(k) is not None for k in ("u200_ms", "v200_ms", "omega500_pas", "rh700_pct"))
        has_oisst = env.get("oisst_sst_c") is not None
        has_research_leak = any(k in env and env[k] is not None for k in V9_RESEARCH_ONLY_COLS)
        return {
            "coreNwpAvailable": has_core,
            "upperLevelAvailable": has_upper,
            "oisstAvailable": has_oisst,
            "researchColumnsRejected": has_research_leak,
            "schemaVersion": V9_SCHEMA_VERSION,
        }

    def build_features(
        self,
        observations: List[Dict[str, Any]],
        environmental_t0: Optional[Dict[str, Any]] = None,
        environmental_history: Optional[List[Optional[Dict[str, Any]]]] = None,
        basin: Optional[str] = None,
    ) -> Tuple[Optional[np.ndarray], Dict[str, Any]]:
        # Build leading 244 features via Phase8CandidateAdapter (zero research leakage)
        p8_res = self._p8.build_features_from_observations(
            observations=observations,
            environmental_t0=environmental_t0,
            environmental_history=environmental_history,
            basin=basin or "Global",
        )
        if p8_res.get("status") != "ready" or p8_res.get("feature_vector") is None:
            return None, {"status": p8_res.get("status", "insufficient_history")}

        vec_p8 = p8_res["feature_vector"]
        p8_names = p8_res["feature_names"]
        fdict: Dict[str, float] = {name: float(vec_p8[0, i]) for i, name in enumerate(p8_names)}

        env0 = environmental_t0 or {}
        u200 = _sf(env0.get("u200_ms"))
        v200 = _sf(env0.get("v200_ms"))
        z200 = _sf(env0.get("z200_m"))
        om500 = _sf(env0.get("omega500_pas"))
        rh700 = _sf(env0.get("rh700_pct"))
        if math.isfinite(rh700):
            rh700 = min(100.0, max(0.0, rh700))

        u850 = fdict["t0h_u850_ms"]
        v850 = fdict["t0h_v850_ms"]
        u500 = fdict["t0h_u500_ms"]
        v500 = fdict["t0h_v500_ms"]

        d_sh = float(math.hypot(u200 - u850, v200 - v850) * 1.943844) if all(math.isfinite(x) for x in (u200, v200, u850, v850)) else float("nan")
        if all(math.isfinite(x) for x in (u850, u500, u200, v850, v500, v200)):
            st3_u = 0.25 * u850 + 0.50 * u500 + 0.25 * u200
            st3_v = 0.25 * v850 + 0.50 * v500 + 0.25 * v200
            st3_spd = math.hypot(st3_u, st3_v)
        else:
            st3_u = float("nan")
            st3_v = float("nan")
            st3_spd = float("nan")

        # 6h upper shear trend if t-6h env history provided
        t6_env: Dict[str, Any] = {}
        if isinstance(environmental_history, (list, tuple)) and len(environmental_history) >= 4:
            t6_env = environmental_history[-2] or {}
        u200_6, v200_6 = _sf(t6_env.get("u200_ms")), _sf(t6_env.get("v200_ms"))
        u850_6, v850_6 = fdict["t-6h_u850_ms"], fdict["t-6h_v850_ms"]
        d_sh_6 = float(math.hypot(u200_6 - u850_6, v200_6 - v850_6) * 1.943844) if all(math.isfinite(x) for x in (u200_6, v200_6, u850_6, v850_6)) else float("nan")

        meta: Dict[str, Any] = {"status": "ready"}

        c_lat = fdict["t0h_latitude"]
        vort0 = fdict["t0h_vorticity850_s1"] * 1e5 * (1.0 if c_lat >= 0 else -1.0) if math.isfinite(fdict["t0h_vorticity850_s1"]) else float("nan")
        vort6 = fdict["t-6h_vorticity850_s1"] * 1e5 * (1.0 if c_lat >= 0 else -1.0) if math.isfinite(fdict["t-6h_vorticity850_s1"]) else float("nan")

        tr_spd_ms = (fdict["t0h_translation_speed_kmh"] if math.isfinite(fdict["t0h_translation_speed_kmh"]) else 0.0) / 3.6
        tr_u = tr_spd_ms * (fdict["t0h_movement_direction_sin"] if math.isfinite(fdict["t0h_movement_direction_sin"]) else 0.0)
        tr_v = tr_spd_ms * (fdict["t0h_movement_direction_cos"] if math.isfinite(fdict["t0h_movement_direction_cos"]) else 0.0)

        use_u = st3_u if math.isfinite(st3_u) else fdict["t0h_deep_steering_u_ms"]
        use_v = st3_v if math.isfinite(st3_v) else fdict["t0h_deep_steering_v_ms"]

        omega_rot = 7.2921e-5
        r_earth = 6_371_000.0
        beta = (2.0 * omega_rot * math.cos(math.radians(max(-65.0, min(65.0, c_lat)))) / r_earth) * 1e11
        lat_sign = 1.0 if c_lat >= 0 else -1.0

        oisst_sst = _sf(env0.get("oisst_sst_c"))
        oisst_anom = _sf(env0.get("oisst_anom_c"))
        oisst_env = _sf(env0.get("oisst_env_mean_c"))
        oisst_grad = _sf(env0.get("oisst_grad_c_100km"))
        best_sst = oisst_sst if math.isfinite(oisst_sst) else fdict["t0h_sst_c"]

        w0 = fdict["t0h_wind_1min_kmh"]
        w0_val = w0 if math.isfinite(w0) else 65.0
        mpi_cap = (40.0 + 36.0 * max(0.0, best_sst - 24.5)) if math.isfinite(best_sst) else float("nan")
        eff_sh = d_sh if math.isfinite(d_sh) else fdict["t0h_vertical_wind_shear_kts"]
        rh0 = fdict["t0h_rh850_pct"]

        v9_extra = {
            "t0h_u200_ms": u200,
            "t0h_v200_ms": v200,
            "t0h_z200_m": z200,
            "t0h_omega500_pas": om500,
            "t0h_rh700_pct": rh700,
            "t0h_upper_env_missing": 1.0 if (not math.isfinite(u200) and not math.isfinite(om500)) else 0.0,
            "t0h_deep_shear_200_850_kts": d_sh,
            "t0h_deep_steering_3lvl_u_ms": st3_u,
            "t0h_deep_steering_3lvl_v_ms": st3_v,
            "t0h_deep_steering_speed_ms": st3_spd,
            "t0h_shear_200_850_trend_6h_kts": (d_sh - d_sh_6) if math.isfinite(d_sh) and math.isfinite(d_sh_6) else float("nan"),
            "t0h_vorticity_trend_6h_1e5": (vort0 - vort6) if math.isfinite(vort0) and math.isfinite(vort6) else float("nan"),
            "t0h_steer_motion_du_ms": (use_u - tr_u) if math.isfinite(use_u) else float("nan"),
            "t0h_steer_motion_dv_ms": (use_v - tr_v) if math.isfinite(use_v) else float("nan"),
            "t0h_steer_cross_motion": ((use_u * tr_v) - (use_v * tr_u)) if math.isfinite(use_u) and math.isfinite(use_v) else float("nan"),
            "t0h_steer_dot_motion": ((use_u * tr_u) + (use_v * tr_v)) if math.isfinite(use_u) and math.isfinite(use_v) else float("nan"),
            "t0h_coriolis_beta_1e11": beta,
            "t0h_beta_steering_coupling": (lat_sign * beta * math.hypot(use_u, use_v)) if math.isfinite(use_u) and math.isfinite(use_v) else float("nan"),
            "t0h_baroclinic_lat_v500": (abs(c_lat) * lat_sign * fdict["t0h_v500_ms"]) if math.isfinite(fdict["t0h_v500_ms"]) else float("nan"),
            "t0h_thickness_anomaly_m": (fdict["t0h_height_gradient_500_850_m"] - 4360.0) if math.isfinite(fdict["t0h_height_gradient_500_850_m"]) else float("nan"),
            "t0h_hemi_cos_doy": (lat_sign * fdict["t0h_cos_doy"]) if math.isfinite(fdict["t0h_cos_doy"]) else float("nan"),
            "t0h_hemi_sin_doy": (lat_sign * fdict["t0h_sin_doy"]) if math.isfinite(fdict["t0h_sin_doy"]) else float("nan"),
            "t0h_oisst_sst_c": oisst_sst,
            "t0h_oisst_anom_c": oisst_anom,
            "t0h_oisst_env_mean_c": oisst_env,
            "t0h_oisst_grad_c_100km": oisst_grad,
            "t0h_oisst_missing": 0.0 if math.isfinite(oisst_sst) else 1.0,
            "t0h_best_sst_c": best_sst,
            "t0h_mpi_headroom_kmh": (mpi_cap - w0_val) if math.isfinite(mpi_cap) else float("nan"),
            "t0h_sst_shear_index": (max(0.0, best_sst - 25.0) / (1.0 + eff_sh / 18.0)) if math.isfinite(best_sst) and math.isfinite(eff_sh) else float("nan"),
            "t0h_moisture_shear_ratio": (min(100.0, max(10.0, rh0)) / max(4.0, eff_sh)) if math.isfinite(rh0) and math.isfinite(eff_sh) else float("nan"),
        }

        fdict.update(v9_extra)
        arr = np.array([[fdict[col] for col in V9_OPERATIONAL_FEATURES]], dtype=np.float32)
        meta["schema_version"] = V9_SCHEMA_VERSION
        meta["feature_count"] = len(V9_OPERATIONAL_FEATURES)
        meta["availability"] = self.check_live_availability(environmental_t0)
        return arr, meta
