"""
GSD Phase 7.5 — Global All-Intensity Tropical Cyclone Detection, Wind Normalization & Continuous Tracking Tests.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.schemas.cyclone import Cyclone, ProviderStatus, TrackPoint  # noqa: E402
from app.services.official_sources import (  # noqa: E402
    _parse_gdacs_rss,
    _parse_jma_specifications,
    _parse_jtwc_abp_bulletin,
    _fetch_single_jtwc_storm,
    classify_cyclone_intensity,
    deduplicate_and_filter_cyclones,
    enrich_cyclone_intensity,
    normalize_wind_to_1min_kmh,
)
from app.services.track_store import SQLiteTrackStore  # noqa: E402


class TestPhase75AllIntensityTracking(unittest.IsolatedAsyncioTestCase):
    def test_1_to_5_all_five_display_intensity_bands(self):
        """1–5. Verify TD, TS, STS, TY, and STY threshold classifications (<=61, 62-88, 89-117, 118-184, >=185 km/h)."""
        self.assertEqual(classify_cyclone_intensity(55.6, "1min")["normalized_category"], "TD")
        self.assertEqual(classify_cyclone_intensity(62.0, "1min")["normalized_category"], "TS")
        self.assertEqual(classify_cyclone_intensity(89.0, "1min")["normalized_category"], "STS")
        self.assertEqual(classify_cyclone_intensity(118.5, "1min")["normalized_category"], "TY")
        self.assertEqual(classify_cyclone_intensity(185.2, "1min")["normalized_category"], "STY")

    def test_6_to_9_agency_normalization_period_and_missing_wind_guard(self):
        """6–9. Preserve averaging period, convert 3-min/10-min via WMO factors, and never map missing wind -> TD."""
        # JMA 10-min wind (105 km/h 10-min -> 119.3 km/h 1-min -> TY)
        self.assertEqual(normalize_wind_to_1min_kmh(105.0, "10min"), 119.3)
        jma_info = classify_cyclone_intensity(105.0, "10min", "Severe Tropical Storm", "JMA RSMC Tokyo")
        self.assertEqual(jma_info["normalized_category"], "TY")
        self.assertEqual(jma_info["wind_normalization_method"], "wmo_factor_10min_to_1min")

        # IMD 3-min wind (112 km/h 3-min -> 120.4 km/h 1-min -> TY)
        self.assertEqual(normalize_wind_to_1min_kmh(112.0, "3min"), 120.4)
        imd_info = classify_cyclone_intensity(112.0, "3min", "Severe Cyclonic Storm", "IMD RSMC New Delhi")
        self.assertEqual(imd_info["normalized_category"], "TY")
        self.assertEqual(imd_info["wind_normalization_method"], "wmo_factor_3min_to_1min")

        # Missing wind + no explicit category -> UNKNOWN (never defaults to TD)
        unk_info = classify_cyclone_intensity(None, "1min", "", "Test Agency")
        self.assertEqual(unk_info["normalized_category"], "UNKNOWN")
        self.assertEqual(unk_info["wind_normalization_method"], "unavailable")

        # Missing wind + explicit Tropical Depression -> TD via agency_classification_only
        dep_info = classify_cyclone_intensity(None, "3min", "Deep Depression", "IMD RSMC New Delhi")
        self.assertEqual(dep_info["normalized_category"], "TD")
        self.assertIsNone(dep_info["wind_speed_1min_kmh"])
        self.assertEqual(dep_info["wind_normalization_method"], "agency_classification_only")

    async def test_jtwc_unnamed_depression_and_tcfa_invest_separation(self):
        """1, 13. Unnamed JTWC Tropical Depression warning (no parens) parses cleanly while TCFA/Invest stays separate."""
        td_text = """WTPN31 PGTW 150900
MSGID/GENADMIN/JOINT TYPHOON WRNCEN PEARL HARBOR HI//
SUBJ/TROPICAL DEPRESSION 08W WARNING NR 001//
WARNING POSITION:
   150600Z --- NEAR 11.4N 135.2E
   MOVEMENT PAST SIX HOURS - 270 DEGREES AT 08 KTS
   MAX SUSTAINED WINDS - 30 KT, GUSTS 40 KT
"""

        class _FakeResp:
            status_code = 200
            text = td_text

        class _FakeClient:
            async def get(self, url, timeout=None):
                return _FakeResp()

        cyc = await _fetch_single_jtwc_storm(
            _FakeClient(),
            "https://www.metoc.navy.mil/jtwc/products/wp0826web.txt",
            [],
            2026,
            10**12,
        )
        self.assertIsNotNone(cyc)
        self.assertEqual(cyc.normalized_category, "TD")
        self.assertEqual(cyc.classification_tier, "tropical_depression")
        self.assertAlmostEqual(cyc.wind_speed, 55.6, places=1)
        self.assertEqual(cyc.original_wind_value, 30.0)
        self.assertEqual(cyc.original_wind_unit, "kt")

        # Invest + TCFA remains strictly developing_disturbance
        abp = """ABPW10 PGTW 150600
2. SOUTH PACIFIC AREA:
   B. TROPICAL DISTURBANCE SUMMARY:
      (1) THE AREA OF CONVECTION (INVEST 93P) IS NOW LOCATED NEAR 9.8S 169.8E.
      AT 150000Z WINDS AT 25 TO 30 KNOTS. TROPICAL CYCLONE FORMATION ALERT ISSUED.
"""
        _, dists = _parse_jtwc_abp_bulletin(abp, "https://example.test/abpwweb.txt", 2026)
        self.assertEqual(len(dists), 1)
        self.assertTrue(dists[0].is_disturbance)
        self.assertEqual(dists[0].classification_tier, "developing_disturbance")
        self.assertIn("TCFA", dists[0].status)

    def test_jma_weak_td_preserves_10min_and_tier(self):
        """6, 7. JMA unnamed Tropical Depression preserves 10-min period and tropical_depression tier."""
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        specs = [
            {
                "part": "実況",
                "center": [15.2, 132.4],
                "datetime": (now - timedelta(hours=3)).isoformat(),
                "pressure": 1004,
                "maximumWind": {"value": 25},
                "class": "Tropical Depression (TD)",
            }
        ]
        cyc = _parse_jma_specifications({"tcCode": "TD2601"}, specs)
        self.assertIsNotNone(cyc)
        self.assertEqual(cyc.wind_averaging_period, "10min")
        self.assertEqual(cyc.normalized_category, "TD")
        self.assertEqual(cyc.classification_tier, "tropical_depression")
        self.assertEqual(cyc.wind_normalization_method, "wmo_factor_10min_to_1min")

    def test_10_to_12_sqlite_intensity_transitions_and_demotion_preserved(self):
        """10–12. Verify TD -> TS -> STS -> TY -> STY intensification and STY -> TY -> TD demotion persist intact."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test_phase75.db"
            store = SQLiteTrackStore(db_path=db_path)
            store.initialize_sync()
            t0 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=36)

            stages = [
                (0, 50.0, "Tropical Depression", "TD"),
                (6, 74.0, "Tropical Storm", "TS"),
                (12, 102.0, "Severe Tropical Storm", "STS"),
                (18, 148.0, "Typhoon", "TY"),
                (24, 195.0, "Super Typhoon", "STY"),
                (30, 140.0, "Typhoon", "TY"),
                (36, 55.0, "Tropical Depression", "TD"),
            ]
            pts = [
                TrackPoint(
                    latitude=15.0 + i * 0.4,
                    longitude=135.0 - i * 0.5,
                    timestamp=(t0 + timedelta(hours=h)).isoformat(),
                    wind_speed=w,
                    classification=cat,
                )
                for i, (h, w, cat, _) in enumerate(stages)
            ]
            storm = enrich_cyclone_intensity(
                Cyclone(
                    id="WP012026",
                    canonical_id="WP012026",
                    original_id="01W",
                    name="Alpha",
                    basin="Western North Pacific",
                    agency="US Navy JTWC",
                    latitude=pts[-1].latitude,
                    longitude=pts[-1].longitude,
                    wind_speed=pts[-1].wind_speed,
                    wind_averaging_period="1min",
                    last_updated=pts[-1].timestamp,
                    observation_time=pts[-1].timestamp,
                    source="US Navy JTWC",
                    category="Tropical Depression",
                    past_track=pts,
                )
            )
            store.upsert_cyclone_inventory_sync([storm], [], retrieved_at=datetime.now(timezone.utc).isoformat())
            hist = store.get_cyclone_history_sync("WP012026")
            self.assertIsNotNone(hist)
            self.assertEqual(len(hist["fixes"]), 7)
            prog = [item["normalizedCategory"] for item in hist["intensityHistory"]]
            self.assertEqual(prog, ["TD", "TS", "STS", "TY", "STY", "TY", "TD"])
            self.assertIn("INTENSIFIED", [item["transitionType"] for item in hist["intensityHistory"]])
            self.assertIn("WEAKENED", [item["transitionType"] for item in hist["intensityHistory"]])

    def test_14_and_15_cross_provider_dedup_and_global_basins(self):
        """14–15. Cross-provider deduplication merges close detections and preserves all global basins."""
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        official = enrich_cyclone_intensity(
            Cyclone(
                id="SH052027",
                canonical_id="SH052027",
                name="Bertrand",
                basin="South Indian Ocean",
                agency="US Navy JTWC",
                latitude=-20.4,
                longitude=67.7,
                wind_speed=120.4,
                wind_averaging_period="1min",
                last_updated=now_iso,
                observation_time=now_iso,
                source="US Navy JTWC",
                category="Tropical Cyclone",
            )
        )
        supp = enrich_cyclone_intensity(
            Cyclone(
                id="GDACS_1001",
                canonical_id="GDACS_1001",
                name="Bertrand",
                basin="South Indian Ocean",
                agency="GDACS",
                is_supplementary=True,
                latitude=-20.5,
                longitude=67.8,
                wind_speed=137.0,
                wind_averaging_period="1min",
                last_updated=now_iso,
                observation_time=now_iso,
                source="GDACS",
                category="Tropical Cyclone",
            )
        )
        atl_td = enrich_cyclone_intensity(
            Cyclone(
                id="AL012026",
                canonical_id="AL012026",
                name="One",
                basin="North Atlantic",
                agency="NOAA NHC",
                latitude=14.2,
                longitude=-48.5,
                wind_speed=55.6,
                wind_averaging_period="1min",
                last_updated=now_iso,
                observation_time=now_iso,
                source="NOAA NHC",
                category="Tropical Depression",
            )
        )
        deduped = deduplicate_and_filter_cyclones([official, supp, atl_td])
        self.assertEqual(len(deduped), 2)
        self.assertEqual({c.basin for c in deduped}, {"South Indian Ocean", "North Atlantic"})
        bertrand = next(c for c in deduped if c.id == "SH052027")
        self.assertEqual(bertrand.agency, "US Navy JTWC")

    def test_16_and_17_api_intensity_summary_and_filtering(self):
        """16–17. Verify GET /api/cyclone/intensity-summary and GET /api/cyclone/active?intensity=... filtering."""
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        storms = [
            enrich_cyclone_intensity(
                Cyclone(
                    id="AL012026", name="TdOne", basin="North Atlantic", agency="NOAA NHC",
                    latitude=14.0, longitude=-40.0, wind_speed=55.0, last_updated=now_iso,
                    observation_time=now_iso, source="NOAA NHC", category="Tropical Depression",
                )
            ),
            enrich_cyclone_intensity(
                Cyclone(
                    id="WP022026", name="TsTwo", basin="Western North Pacific", agency="JMA RSMC Tokyo",
                    latitude=18.0, longitude=130.0, wind_speed=74.0, last_updated=now_iso,
                    observation_time=now_iso, source="JMA RSMC Tokyo", category="Tropical Storm",
                )
            ),
            enrich_cyclone_intensity(
                Cyclone(
                    id="IO032026", name="StsThree", basin="North Indian Ocean", agency="IMD RSMC New Delhi",
                    latitude=15.0, longitude=86.0, wind_speed=102.0, last_updated=now_iso,
                    observation_time=now_iso, source="IMD RSMC New Delhi", category="Severe Cyclonic Storm",
                )
            ),
            enrich_cyclone_intensity(
                Cyclone(
                    id="SH052027", name="TyFour", basin="South Indian Ocean", agency="US Navy JTWC",
                    latitude=-20.4, longitude=67.7, wind_speed=129.6, last_updated=now_iso,
                    observation_time=now_iso, source="US Navy JTWC", category="Typhoon",
                )
            ),
            enrich_cyclone_intensity(
                Cyclone(
                    id="WP092026", name="StyFive", basin="Western North Pacific", agency="US Navy JTWC",
                    latitude=21.0, longitude=126.0, wind_speed=210.0, last_updated=now_iso,
                    observation_time=now_iso, source="US Navy JTWC", category="Super Typhoon",
                )
            ),
        ]
        disturbance = enrich_cyclone_intensity(
            Cyclone(
                id="SH932027", name="Invest 93P", basin="South Pacific", is_disturbance=True,
                classification_tier="developing_disturbance", latitude=-9.8, longitude=169.8,
                wind_speed=46.3, last_updated=now_iso, observation_time=now_iso,
                source="US Navy JTWC", category="Developing Disturbance",
            )
        )
        mock_payload = {
            "available": True,
            "source": "NOAA NHC, US Navy JTWC, IMD RSMC New Delhi, JMA RSMC Tokyo",
            "updated_at": now_iso,
            "retrieved_at": now_iso,
            "count": 5,
            "disturbance_count": 1,
            "cyclones": storms,
            "disturbances": [disturbance],
            "provider_statuses": {
                "US Navy JTWC": ProviderStatus(
                    provider="US Navy JTWC", status="operational_warnings",
                    basins=["Western North Pacific", "South Indian Ocean", "South Pacific"],
                    retrieved_at=now_iso, advisory_issue_time=now_iso, active_count=2, disturbance_count=1,
                )
            },
            "error": None,
        }

        prev_poll = os.environ.get("POLLING_ENABLED")
        os.environ["POLLING_ENABLED"] = "false"
        try:
            with (
                patch("app.services.cyclone_service.get_all_active_official_cyclones", AsyncMock(return_value=mock_payload)),
                TestClient(app) as client,
            ):
                # Unfiltered active returns all 5 + separate disturbance
                r_all = client.get("/api/cyclone/active")
                self.assertEqual(r_all.status_code, 200)
                body_all = r_all.json()
                self.assertEqual(body_all["count"], 5)
                self.assertEqual(body_all["totalActiveCount"], 5)
                self.assertEqual(body_all["disturbanceCount"], 1)

                # Category filters
                for tier_code in ("TD", "TS", "STS", "TY", "STY"):
                    r_f = client.get(f"/api/cyclone/active?intensity={tier_code}")
                    self.assertEqual(r_f.status_code, 200)
                    bf = r_f.json()
                    self.assertEqual(bf["count"], 1)
                    self.assertEqual(bf["totalActiveCount"], 5)
                    self.assertEqual(bf["cyclones"][0]["normalizedCategory"], tier_code)

                # Invalid intensity rejects cleanly
                r_bad = client.get("/api/cyclone/active?intensity=INVALID")
                self.assertEqual(r_bad.status_code, 422)

                # Summary endpoint
                r_sum = client.get("/api/cyclone/intensity-summary")
                self.assertEqual(r_sum.status_code, 200)
                bsum = r_sum.json()
                self.assertEqual(bsum["totalActiveCyclones"], 5)
                self.assertEqual(bsum["disturbanceCount"], 1)
                self.assertEqual([c["code"] for c in bsum["categories"]], ["STY", "TY", "STS", "TS", "TD"])
                for cat in bsum["categories"]:
                    self.assertEqual(cat["count"], 1)
        finally:
            if prev_poll is None:
                os.environ.pop("POLLING_ENABLED", None)
            else:
                os.environ["POLLING_ENABLED"] = prev_poll


if __name__ == "__main__":
    unittest.main()
