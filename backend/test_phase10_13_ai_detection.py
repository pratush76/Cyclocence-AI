"""
Phase 10.13 Verification Suite:
  1. Dissipated Invest 93P filtering & source-aware disturbance expiration
  2. Physically grounded + ML vortex detection & non-tropical rejection
  3. Cross-step candidate clustering, lifecycle tracking, and official system matching
  4. Separate AI candidate API & isolated SQLite candidate tables
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.ml.ai_vortex_detector import AIVortexDetectorService, compute_stencil_circulation
from app.schemas.cyclone import Cyclone
from app.services.official_sources import _parse_jtwc_abp_bulletin
from app.services.track_store import SCHEMA_VERSION, SQLiteTrackStore


ABPW_DISSIPATED_93P = """ABPW10 PGTW 160900
SUBJ/SIGNIFICANT TROPICAL WEATHER ADVISORY REISSUED/160900Z-170600ZDEC2026//
RMKS/
2. SOUTH PACIFIC AREA:
   B. TROPICAL DISTURBANCE SUMMARY:
      (1) THE AREA OF CONVECTION (INVEST 93P) PREVIOUSLY LOCATED NEAR
8.4S 166.6E HAS DISSIPATED AND IS NO LONGER SUSPECT FOR THE DEVELOPMENT
OF A SIGNIFICANT TROPICAL CYCLONE IN THE NEXT 24 HOURS.
      (2) THE AREA OF CONVECTION (INVEST 94P) NOW LOCATED NEAR 12.0S 172.0E
WINDS 20 TO 25 KNOTS. POTENTIAL FOR DEVELOPMENT IS MEDIUM.
"""


class TestPhase1013AiDetection(unittest.TestCase):
    def test_01_dissipated_invest_excluded_and_source_aware_expiration(self) -> None:
        issue_iso, dists = _parse_jtwc_abp_bulletin(ABPW_DISSIPATED_93P, "https://www.metoc.navy.mil/jtwc/products/abpwweb.txt", 2026)
        self.assertIsNotNone(issue_iso)
        ids = {d.original_id for d in dists}
        self.assertNotIn("INVEST 93P", ids)
        self.assertIn("INVEST 94P", ids)

        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteTrackStore(db_path=Path(tmp) / "exp_test.db")
            store.initialize_sync()
            self.assertGreaterEqual(SCHEMA_VERSION, 4)
            now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            d_jtwc = Cyclone(
                id="SH932027", canonical_id="SH932027", original_id="INVEST 93P",
                name="Invest 93P", basin="South Pacific", status="Developing Disturbance",
                agency="US Navy JTWC", is_disturbance=True, latitude=-8.4, longitude=166.6,
                last_updated=now, observation_time=now, source="US Navy JTWC (abpwweb.txt)",
            )
            d_nhc = Cyclone(
                id="NHC_GTWO_1", canonical_id="NHC_GTWO_1", original_id="AL90",
                name="Outlook Area 1", basin="North Atlantic", status="Developing Disturbance",
                agency="NOAA NHC", is_disturbance=True, latitude=14.0, longitude=-50.0,
                last_updated=now, observation_time=now, source="NOAA NHC GTWO",
            )
            store.upsert_cyclone_inventory_sync([], [d_jtwc, d_nhc], retrieved_at=now)
            # JTWC reports active Invests excluding SH932027 -> SH932027 marked Dissipated, NOAA NHC untouched!
            expired = store.expire_provider_disturbances_sync("US Navy JTWC", ["SH942027"], observed_at=now)
            self.assertEqual(expired, 1)
            conn = store._connect()
            try:
                st_93 = conn.execute("SELECT status FROM cyclones WHERE canonical_id='SH932027'").fetchone()["status"]
                st_nhc = conn.execute("SELECT status FROM cyclones WHERE canonical_id='NHC_GTWO_1'").fetchone()["status"]
                self.assertEqual(st_93, "Dissipated")
                self.assertEqual(st_nhc, "Developing Disturbance")
            finally:
                conn.close()

    def test_02_stencil_vorticity_scoring_and_non_tropical_rejection(self) -> None:
        # NH cyclonic tangential stencil: East +v, West -v, North -u, South +u
        vort_nh, closed_nh = compute_stencil_circulation(
            14.0,
            north={"u850": -8.0, "v850": 0.0},
            south={"u850": 8.0, "v850": 0.0},
            east={"u850": 0.0, "v850": 8.0},
            west={"u850": 0.0, "v850": -8.0},
        )
        self.assertGreater(vort_nh, 1e-5)
        self.assertTrue(closed_nh)

        det = AIVortexDetectorService()
        self.assertTrue(det.load_model())
        scored = det.score_atmospheric_candidates([
            {
                "latitude": 14.0,
                "longitude": 86.0,
                "mslp_hpa": 1002.0,
                "u850_ms": -6.0,
                "v850_ms": 5.0,
                "u500_ms": -4.0,
                "v500_ms": 3.0,
                "vorticity_850_s1": 4.2e-5,
                "vertical_wind_shear_kts": 9.0,
                "rh850_pct": 85.0,
                "sst_c": 29.0,
                "t850_c": 19.0,
                "z850_m": 1450.0,
                "z500_m": 5840.0,
                "circulation_closed": True,
            },
            {
                "latitude": 44.0,
                "longitude": -42.0,
                "mslp_hpa": 996.0,
                "u850_ms": 14.0,
                "v850_ms": 6.0,
                "u500_ms": 34.0,
                "v500_ms": 12.0,
                "vorticity_850_s1": 4.5e-5,
                "vertical_wind_shear_kts": 44.0,
                "rh850_pct": 62.0,
                "sst_c": 13.5,
                "circulation_closed": True,
            },
        ])
        self.assertGreater(scored[0]["ml_probability"], 0.5)
        self.assertFalse(scored[0]["non_tropical_flag"])
        self.assertTrue(scored[1]["non_tropical_flag"])

    def test_03_candidate_clustering_lifecycle_tracking_matching_and_api(self) -> None:
        det = AIVortexDetectorService()
        t0 = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            old_poll = settings.polling_enabled
            old_db = settings.track_db_path
            settings.polling_enabled = False
            db_path = Path(tmp) / "p1013_cand.db"
            settings.track_db_path = str(db_path)
            try:
                store = SQLiteTrackStore(db_path=db_path)
                store.initialize_sync()

                # Scan 1: Two adjacent detections (<= 200 km apart) MUST cluster into 1 NEW_CANDIDATE
                raw1 = [
                    {
                        "latitude": 11.0, "longitude": 85.0, "observation_time": t0.isoformat(),
                        "mslp_hpa": 1005.0, "vorticity_850_s1": 3.0e-5, "vertical_wind_shear_kts": 11.0,
                        "rh850_pct": 82.0, "sst_c": 28.8, "physical_score": 0.72, "ml_probability": 0.80,
                        "detection_confidence": 0.77, "circulation_closed": True, "non_tropical_flag": False,
                    },
                    {
                        "latitude": 11.8, "longitude": 85.6, "observation_time": t0.isoformat(),
                        "mslp_hpa": 1006.0, "vorticity_850_s1": 2.4e-5, "vertical_wind_shear_kts": 12.0,
                        "rh850_pct": 79.0, "sst_c": 28.7, "physical_score": 0.65, "ml_probability": 0.71,
                        "detection_confidence": 0.69, "circulation_closed": True, "non_tropical_flag": False,
                    },
                ]
                c1, o1 = det.reconcile_and_track_candidates(raw1, [], [], scan_time_iso=t0.isoformat())
                self.assertEqual(len(c1), 1)
                self.assertEqual(c1[0]["lifecycle_status"], "NEW_CANDIDATE")
                store.upsert_ai_candidates_sync(c1, o1)

                # Scan 2 (+6h moving WNW): UNDER_OBSERVATION with estimated movement vector
                t1 = t0 + timedelta(hours=6)
                existing1 = store.get_ai_candidates_sync()
                c2, o2 = det.reconcile_and_track_candidates(
                    [{**raw1[0], "latitude": 11.5, "longitude": 83.8, "observation_time": t1.isoformat(), "detection_confidence": 0.81}],
                    existing1, [], scan_time_iso=t1.isoformat(),
                )
                self.assertEqual(c2[0]["candidate_id"], c1[0]["candidate_id"])
                self.assertEqual(c2[0]["lifecycle_status"], "UNDER_OBSERVATION")
                self.assertIsNotNone(c2[0]["movement_speed_kmh"])
                self.assertEqual(c2[0]["consecutive_hits"], 2)
                store.upsert_ai_candidates_sync(c2, o2)

                # Scan 3 (+12h): DEVELOPING
                t2 = t0 + timedelta(hours=12)
                existing2 = store.get_ai_candidates_sync()
                c3, o3 = det.reconcile_and_track_candidates(
                    [{**raw1[0], "latitude": 12.1, "longitude": 82.6, "observation_time": t2.isoformat(), "detection_confidence": 0.86}],
                    existing2, [], scan_time_iso=t2.isoformat(),
                )
                self.assertEqual(c3[0]["lifecycle_status"], "DEVELOPING")
                self.assertEqual(c3[0]["persistence_hours"], 12.0)
                store.upsert_ai_candidates_sync(c3, o3)

                # Verify isolated API endpoints & 3 tracking history points
                with TestClient(app) as client:
                    r = client.get("/api/cyclone/ai-candidates")
                    self.assertEqual(r.status_code, 200)
                    j = r.json()
                    self.assertFalse(j["isOfficialInventory"])
                    self.assertEqual(j["count"], 1)
                    self.assertEqual(j["candidates"][0]["lifecycleStatus"], "DEVELOPING")
                    self.assertEqual(len(j["candidates"][0]["trackingHistory"]), 3)

                    r_ev = client.get("/api/cyclone/ai-detector/evaluation")
                    self.assertEqual(r_ev.status_code, 200)
                    self.assertIn("ml_detector_test", r_ev.json())

                # Scan 4 (+18h): Official cyclone confirmed nearby -> MATCHED_TO_OFFICIAL_SYSTEM
                t3 = t0 + timedelta(hours=18)
                existing3 = store.get_ai_candidates_sync()
                c4, o4 = det.reconcile_and_track_candidates(
                    [{**raw1[0], "latitude": 12.4, "longitude": 82.0, "observation_time": t3.isoformat()}],
                    existing3,
                    [{"canonical_id": "IO012026", "latitude": 12.5, "longitude": 82.1}],
                    scan_time_iso=t3.isoformat(),
                )
                self.assertEqual(c4[0]["lifecycle_status"], "MATCHED_TO_OFFICIAL_SYSTEM")
                self.assertEqual(c4[0]["matched_official_id"], "IO012026")
            finally:
                settings.polling_enabled = old_poll
                settings.track_db_path = old_db


if __name__ == "__main__":
    unittest.main()
