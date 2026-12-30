"""
GSD Phase 9 Automated Verification Suite (20 Comprehensive Checks):
1.  Candidate model loading (5 track + 5 intensity bundles)
2.  Candidate schema 8.0.0 loading & 211-prefix parity
3.  Feature adapter compatibility
4.  Track predictions & physical bounds
5.  Intensity wind, 5-tier category, and transition predictions
6.  Pressure prediction availability vs null when missing at t0
7.  Uncertainty interval handling (raw Q10/Q90 & calibrated interval)
8.  Missing environmental features graceful execution
9.  Environmental Out-Of-Distribution (OOD) monitoring vs NCEP/ERSST bounds
10. Shadow telemetry persistence in SQLite WAL (schema v3)
11. Duplicate telemetry protection (INSERT OR IGNORE, never overwrites)
12. Matured prediction verification strictly against future observed fixes
13. API backward compatibility (/api/cyclone/prediction untouched on v3.2.0)
14. Model-version separation & candidate endpoints (/api/cyclone/prediction/candidate, /api/model/*)
15. Model promotion feature flags disabled by default
16. Independent Track vs Intensity horizon promotion checks & approval guard
17. Safe rollback to pure v3.2.0 production state
18. Production model & schema SHA-256 integrity untouched
19. Model monitoring status & operational vs historical metric separation
20. Runtime recovery across persistent store & deployment state reloads
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent
import sys

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.main import app
from app.ml.phase8_features import CANDIDATE_FEATURE_NAMES, CANDIDATE_SCHEMA_VERSION, phase8_candidate_adapter
from app.ml.phase8_shadow_service import CANDIDATE_MODEL_VERSION, Phase8ShadowService
from app.ml.promotion_manager import EXPECTED_PROD_SHA256, PromotionManager
from app.schemas.cyclone import Cyclone, TrackPoint
from app.services.track_store import SCHEMA_VERSION, SQLiteTrackStore


def _make_sample_cyclone(with_pressure: bool = True) -> Cyclone:
    base_dt = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    past = []
    winds = [55.0, 68.0, 82.0, 96.0, 110.0, 118.0]
    for i in range(6):
        dt = base_dt + timedelta(hours=6 * i)
        past.append(
            TrackPoint(
                latitude=-16.0 - 0.35 * i,
                longitude=64.0 + 0.45 * i,
                timestamp=dt.isoformat(),
                wind_speed=winds[i],
                pressure=(1002.0 - i * 4.0) if with_pressure else None,
                classification="TS" if winds[i] < 89 else "STS",
            )
        )
    return Cyclone(
        id="SH992026",
        canonical_id="SH992026",
        name="TESTSTORM",
        basin="South Indian Ocean",
        status="active",
        agency="JTWC",
        latitude=past[-1].latitude,
        longitude=past[-1].longitude,
        wind_speed=past[-1].wind_speed,
        wind_averaging_period="1min",
        pressure=past[-1].pressure,
        last_updated=past[-1].timestamp,
        observation_time=past[-1].timestamp,
        source="US Navy JTWC",
        past_track=past,
        forecast_track=[],
    )


class TestPhase9ControlledAI(unittest.TestCase):
    def test_01_to_09_models_schema_bounds_pressure_calibration_and_ood(self) -> None:
        svc = Phase8ShadowService()
        self.assertTrue(svc.load_candidates())
        self.assertEqual(len(svc.track_models), 5)
        self.assertEqual(len(svc.intensity_models), 5)
        self.assertEqual(len(CANDIDATE_FEATURE_NAMES), 244)
        self.assertEqual(CANDIDATE_SCHEMA_VERSION, "8.0.0")

        cyc_p = _make_sample_cyclone(with_pressure=True)
        obs_p = [p.model_dump() for p in cyc_p.past_track]
        adapted = phase8_candidate_adapter.build_features_from_observations(obs_p, basin=cyc_p.basin)
        self.assertEqual(adapted["status"], "ready")
        self.assertEqual(adapted["feature_vector"].shape, (1, 244))

        # With valid pressure + in-distribution live env
        res_ok = svc.shadow_predict(
            observations=obs_p,
            environmental_t0={
                "env_dict": {
                    "environmental_mslp_hpa": 1006.0,
                    "u850_ms": -4.0,
                    "v850_ms": 1.2,
                    "u500_ms": 2.1,
                    "v500_ms": 1.8,
                    "z850_m": 1470.0,
                    "z500_m": 5845.0,
                    "t850_c": 18.2,
                    "rh850_pct": 85.0,
                    "vertical_wind_shear_kts": 12.5,
                    "sst_c": 28.1,
                }
            },
            basin=cyc_p.basin,
            cyclone_meta={"id": cyc_p.id, "name": cyc_p.name},
        )
        self.assertTrue(res_ok["available"])
        self.assertEqual(len(res_ok["predictions"]), 5)
        self.assertEqual(res_ok["environmentalAssessment"]["oodCount"], 0)
        for p in res_ok["predictions"]:
            self.assertGreaterEqual(p["predictedLat"], -90.0)
            self.assertLessEqual(p["predictedLat"], 90.0)
            self.assertGreaterEqual(p["predictedLon"], -180.0)
            self.assertLessEqual(p["predictedLon"], 180.0)
            self.assertIsNotNone(p["predictedWind1minKmh"])
            self.assertIn(p["predictedCategory"], {"TD", "TS", "STS", "TY", "STY"})
            self.assertIn(p["predictedTransition"], {"WEAKENING", "STABLE", "STRENGTHENING"})
            self.assertLessEqual(p["predictedWindQ10CalKmh"], p["predictedWindQ90CalKmh"])
            self.assertLessEqual(p["predictedWindQ10CalKmh"], p["predictedWindQ10Kmh"])
            self.assertGreaterEqual(p["predictedWindQ90CalKmh"], p["predictedWindQ90Kmh"])
            self.assertIsNotNone(p["predictedPressureHpa"])

        # Missing t0 pressure must strictly return null pressure & explicit reason (never 0 or fake hPa)
        cyc_nop = _make_sample_cyclone(with_pressure=False)
        res_nop = svc.shadow_predict(
            observations=[p.model_dump() for p in cyc_nop.past_track],
            environmental_t0=None,
            basin=cyc_nop.basin,
        )
        self.assertTrue(res_nop["available"])
        self.assertEqual(res_nop["environmentalAssessment"]["status"], "NO_LIVE_ENV_DATA")
        for p in res_nop["predictions"]:
            self.assertIsNone(p["predictedPressureHpa"])
            self.assertIn("missing", p["pressureUnavailableReason"].lower())

        # Out-Of-Distribution environmental input flagging (extreme SST=39.5C, shear=95 kt)
        ood = svc.assess_environmental_ood({"sst_c": 39.5, "vertical_wind_shear_kts": 95.0, "u850_ms": -3.0})
        self.assertGreaterEqual(ood["oodCount"], 2)
        self.assertEqual(ood["status"], "OOD_ALERT")
        flagged_vars = {f["variable"] for f in ood["oodFlags"]}
        self.assertIn("sst_c", flagged_vars)
        self.assertIn("vertical_wind_shear_kts", flagged_vars)

    def test_10_to_12_and_20_sqlite_shadow_dedup_verification_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "p9_shadow_test.db"
            store = SQLiteTrackStore(db_path=db_path)
            store.initialize_sync()
            self.assertGreaterEqual(SCHEMA_VERSION, 4)

            cyc = _make_sample_cyclone(with_pressure=True)
            t0_iso = cyc.observation_time
            origin_dt = datetime.fromisoformat(t0_iso)
            valid_6h_dt = origin_dt + timedelta(hours=6)

            store.upsert_cyclone_inventory_sync([cyc], [], retrieved_at=t0_iso)

            recs = [
                {
                    "cyclone_id": cyc.id,
                    "cyclone_name": cyc.name,
                    "basin": cyc.basin,
                    "forecast_origin": t0_iso,
                    "horizon": "6h",
                    "horizon_hours": 6,
                    "valid_time": valid_6h_dt.isoformat(),
                    "model_version": CANDIDATE_MODEL_VERSION,
                    "schema_version": CANDIDATE_SCHEMA_VERSION,
                    "prod_model_version": "3.2.0",
                    "prod_lat": -18.1,
                    "prod_lon": 66.8,
                    "cand_lat": -18.0,
                    "cand_lon": 66.7,
                    "cand_wind_1min_kmh": 122.0,
                    "cand_wind_q10_kmh": 110.0,
                    "cand_wind_q90_kmh": 135.0,
                    "cand_wind_q10_cal_kmh": 110.0,
                    "cand_wind_q90_cal_kmh": 135.0,
                    "cand_category": "TY",
                    "cand_transition": "STABLE",
                    "cand_pressure_hpa": 978.0,
                    "env_status": "available",
                    "env_source": "Open-Meteo",
                    "env_missing_count": 2,
                    "env_ood_flags": [],
                    "obs_provenance": "JTWC",
                    "latency_ms": 14.5,
                }
            ]
            env_tele = {
                "cyclone_id": cyc.id,
                "observation_time": t0_iso,
                "source": "Open-Meteo",
                "spatial_resolution": "~0.25deg",
                "env_status": "available",
                "missing_count": 2,
                "ood_flags": [],
                "snapshot": {"sst_c": 27.8},
            }
            ins1 = store.record_shadow_batch_sync(recs, env_telemetry=env_tele)
            ins2 = store.record_shadow_batch_sync(recs, env_telemetry=env_tele)
            self.assertEqual(ins1, 1)
            self.assertEqual(ins2, 0)  # duplicate telemetry strictly blocked

            # Before future fix arrives: MUST NOT fabricate verification score
            v_before = store.verify_pending_shadow_predictions_sync(now_iso=valid_6h_dt.isoformat())
            self.assertEqual(v_before, 0)
            mon_before = store.get_shadow_monitoring_summary_sync()
            self.assertEqual(mon_before["counts"]["verifiedPredictions"], 0)
            self.assertEqual(mon_before["liveVerificationSummary"]["status"], "AWAITING_MATURED_OBSERVATIONS")

            # Add genuine observed future fix at t0 + 6h
            future_pt = TrackPoint(
                latitude=-18.05,
                longitude=66.75,
                timestamp=valid_6h_dt.isoformat(),
                wind_speed=125.0,
                pressure=976.0,
                classification="TY",
                normalized_category="TY",
            )
            cyc_future = cyc.model_copy(
                update={
                    "latitude": future_pt.latitude,
                    "longitude": future_pt.longitude,
                    "wind_speed": 125.0,
                    "pressure": 976.0,
                    "normalized_category": "TY",
                    "last_updated": future_pt.timestamp,
                    "observation_time": future_pt.timestamp,
                    "past_track": list(cyc.past_track) + [future_pt],
                }
            )
            store.upsert_cyclone_inventory_sync([cyc_future], [], retrieved_at=valid_6h_dt.isoformat())
            v_after = store.verify_pending_shadow_predictions_sync(now_iso=(valid_6h_dt + timedelta(hours=1)).isoformat())
            self.assertEqual(v_after, 1)

            # Reopen fresh store instance (runtime recovery check)
            store2 = SQLiteTrackStore(db_path=db_path)
            mon_after = store2.get_shadow_monitoring_summary_sync()
            self.assertEqual(mon_after["counts"]["totalShadowPredictions"], 1)
            self.assertEqual(mon_after["counts"]["verifiedPredictions"], 1)
            self.assertEqual(mon_after["liveVerificationSummary"]["status"], "LIVE_VERIFIED")
            self.assertIn("6h", mon_after["liveVerificationSummary"]["byHorizon"])

    def test_15_to_18_promotion_gates_flags_rollback_and_prod_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "deployment_state.json"
            pm = PromotionManager(state_path=state_path)

            # Default state keeps production on v3.2.0 with promotion DISABLED
            st = pm.get_deployment_state()
            self.assertEqual(st["active_production_version"], "3.2.0")
            self.assertFalse(st["promote_track"])
            self.assertFalse(st["promote_intensity"])
            self.assertTrue(st["requires_explicit_approval"])

            gates_eval = pm.evaluate_promotion_gates()
            self.assertTrue(gates_eval["allCoreGatesPassed"])
            self.assertTrue(gates_eval["productionIntegrity"]["all_intact"])
            for fname, exp in EXPECTED_PROD_SHA256.items():
                self.assertEqual(gates_eval["productionIntegrity"]["files"][fname]["sha256_actual"], exp)

            # Without explicit approval -> rejected cleanly
            with self.assertRaises(ValueError):
                pm.configure_promotion(promote_track=True, track_horizons=["6h"], explicit_approval=False)

            # Independent horizon promotion test on isolated state file
            promoted = pm.configure_promotion(
                promote_track=True,
                promote_intensity=False,
                track_horizons=["6h", "12h", "24h"],
                intensity_horizons=[],
                explicit_approval=True,
                operator_note="unit test selective track promotion",
            )
            self.assertTrue(promoted["promote_track"])
            self.assertFalse(promoted["promote_intensity"])
            self.assertEqual(promoted["promoted_track_horizons"], ["6h", "12h", "24h"])

            # Safe reload recovery
            pm_reloaded = PromotionManager(state_path=state_path)
            self.assertEqual(pm_reloaded.get_deployment_state()["promoted_track_horizons"], ["6h", "12h", "24h"])

            # Instant rollback back to pure v3.2.0
            rolled = pm_reloaded.rollback_to_production(reason="test rollback verification")
            self.assertEqual(rolled["active_production_version"], "3.2.0")
            self.assertFalse(rolled["promote_track"])
            self.assertFalse(rolled["promote_intensity"])
            self.assertEqual(rolled["promoted_track_horizons"], [])

    def test_13_14_and_19_api_routes_backward_compat_and_monitoring(self) -> None:
        cyc = _make_sample_cyclone(with_pressure=True)
        with tempfile.TemporaryDirectory() as tmp:
            old_poll = settings.polling_enabled
            old_db = settings.track_db_path
            settings.polling_enabled = False
            settings.track_db_path = str(Path(tmp) / "api_p9_test.db")
            try:
                with patch(
                    "app.services.cyclone_service.cyclone_service.get_current_cyclone",
                    new=AsyncMock(return_value=cyc),
                ), patch(
                    "app.ml.prediction_service.prediction_service.fetch_environmental_t0",
                    new=AsyncMock(return_value=({"sst_c": 27.6, "vertical_wind_shear_kts": 14.0}, "Open-Meteo GFS/IFS Test")),
                ):
                    with TestClient(app) as client:
                        # Existing production route unchanged (v3.2.0, 211 features)
                        r_prod = client.get(f"/api/cyclone/prediction?cyclone_id={cyc.id}")
                        self.assertEqual(r_prod.status_code, 200)
                        dp = r_prod.json()
                        self.assertTrue(dp["available"])
                        self.assertEqual(dp["model"]["version"], "3.2.0")
                        self.assertEqual(dp["model"]["numFeatures"], 211)

                        # Candidate route returns versioned v8.0.0-candidate + intensity + pressure + skill
                        r_cand = client.get(f"/api/cyclone/prediction/candidate?cyclone_id={cyc.id}")
                        self.assertEqual(r_cand.status_code, 200)
                        dc = r_cand.json()
                        self.assertTrue(dc["available"])
                        self.assertTrue(dc["isCandidate"])
                        self.assertFalse(dc["officialEndorsement"])
                        self.assertEqual(dc["candidateModelVersion"], CANDIDATE_MODEL_VERSION)
                        self.assertEqual(dc["featureCount"], 244)
                        self.assertEqual(len(dc["predictions"]), 5)

                        # Model comparison, shadow status, evaluation summary & promotion endpoints
                        r_comp = client.get("/api/model/comparison")
                        self.assertEqual(r_comp.status_code, 200)
                        comp_j = r_comp.json()
                        self.assertIn("historicalHoldoutComparison", comp_j)
                        self.assertIn("liveOperationalVerification", comp_j)
                        self.assertEqual(comp_j["deploymentState"]["active_production_version"], "3.2.0")

                        r_shad = client.get("/api/model/shadow-status")
                        self.assertEqual(r_shad.status_code, 200)
                        self.assertGreaterEqual(r_shad.json()["counts"]["totalShadowPredictions"], 5)

                        r_eval = client.get("/api/model/evaluation-summary")
                        self.assertEqual(r_eval.status_code, 200)
                        self.assertTrue(r_eval.json()["gateEvaluation"]["allCoreGatesPassed"])
            finally:
                settings.polling_enabled = old_poll
                settings.track_db_path = old_db

    def test_21_controlled_promotion_routing_fallback_and_rollback_in_prediction_service(self) -> None:
        import asyncio
        from app.ml.prediction_service import PredictionService

        cyc = _make_sample_cyclone(with_pressure=True)
        obs = [p.model_dump() for p in cyc.past_track]

        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "route_state.json"
            pm = PromotionManager(state_path=state_path)
            ps = PredictionService()
            ps.load_models()
            ps._promotion_manager_override = pm

            async def _run():
                with patch.object(ps, "fetch_environmental_t0", new=AsyncMock(return_value=({"sst_c": 28.0}, "Test Open-Meteo"))):
                    # 1. Default OFF: pure v3.2.0 track, 211 features, no intensity
                    r0 = await ps.get_prediction(cyclone_id=cyc.id, historical_observations=obs)
                    self.assertEqual(r0.model.version, "3.2.0")
                    self.assertEqual(r0.model.num_features, 211)
                    self.assertTrue(all(p.model_version == "3.2.0" for p in r0.predictions))
                    self.assertTrue(all(p.wind_speed is None and p.pressure is None for p in r0.predictions))

                    # 2. Selective horizon Track promotion ONLY (6h, 12h)
                    pm.configure_promotion(
                        promote_track=True,
                        promote_intensity=False,
                        track_horizons=["6h", "12h"],
                        explicit_approval=True,
                        operator_note="route track 6h+12h",
                    )
                    r1 = await ps.get_prediction(cyclone_id=cyc.id, historical_observations=obs)
                    by_h1 = {p.horizon: p for p in r1.predictions}
                    self.assertEqual(by_h1["6h"].model_version, "8.0.0-candidate")
                    self.assertEqual(by_h1["12h"].model_version, "8.0.0-candidate")
                    self.assertEqual(by_h1["24h"].model_version, "3.2.0")
                    self.assertIsNone(by_h1["6h"].wind_speed)

                    # 3. Independent Intensity promotion ONLY at 24h (Track stays 3.2.0!)
                    pm.configure_promotion(
                        promote_track=False,
                        promote_intensity=True,
                        intensity_horizons=["24h"],
                        explicit_approval=True,
                        operator_note="route intensity 24h",
                    )
                    r2 = await ps.get_prediction(cyclone_id=cyc.id, historical_observations=obs)
                    by_h2 = {p.horizon: p for p in r2.predictions}
                    self.assertEqual(by_h2["24h"].latitude, by_h1["24h"].latitude)  # pure v3.2.0 track preserved!
                    self.assertIsNotNone(by_h2["24h"].wind_speed)
                    self.assertIsNotNone(by_h2["24h"].pressure)
                    self.assertIsNone(by_h2["6h"].wind_speed)

                    # 4. Candidate load failure safety -> falls back seamlessly to pure v3.2.0
                    broken_shadow = Phase8ShadowService(cand_root=Path(tmp) / "nonexistent")
                    ps._shadow_service_override = broken_shadow
                    r_fb = await ps.get_prediction(cyclone_id=cyc.id, historical_observations=obs)
                    self.assertTrue(r_fb.available)
                    self.assertEqual(r_fb.model.version, "3.2.0")
                    self.assertTrue(all(p.model_version == "3.2.0" for p in r_fb.predictions))
                    self.assertTrue(all(p.wind_speed is None for p in r_fb.predictions))

                    # 5. Rollback restores clean v3.2.0 & invalidates cache
                    ps._shadow_service_override = None
                    pm.rollback_to_production("test rollback routing")
                    r_rb = await ps.get_prediction(cyclone_id=cyc.id, historical_observations=obs)
                    self.assertEqual(r_rb.model.version, "3.2.0")
                    self.assertEqual(r_rb.model.num_features, 211)
                    self.assertTrue(all(p.model_version == "3.2.0" and p.wind_speed is None for p in r_rb.predictions))

            asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
