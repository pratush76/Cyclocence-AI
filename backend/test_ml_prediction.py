"""
Comprehensive regression & unit test suite for Cyclosence AI ML Cyclone Prediction System.
Covers metrics, 211-feature parity, real 5-horizon model inference, no future leakage,
honest INSUFFICIENT_HISTORY / UNAVAILABLE handling, and official vs ML separation.
"""

import asyncio
import io
import json
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from app.ml.dataset import FULL_FEATURE_NAMES, NUM_FULL_FEATURES
from app.ml.live_feature_adapter import LiveFeatureAdapter
from app.ml.metrics import evaluate_forecast_horizons, haversine_distance
from app.ml.prediction_service import PredictionService, TARGET_HORIZONS
from app.services.weather_service import weather_service
from app.schemas.cyclone import Cyclone, TrackPoint
from app.services.official_sources import (
    _fetch_jtwc_kmz_bytes,
    _jtwc_kmz_history_cache,
    _resolve_jtwc_month_day,
    fetch_jtwc_active_cyclones,
    parse_jtwc_kmz_past_track,
    parse_jtwc_kmz_timestamp,
    parse_jtwc_wind_kmh,
    parse_jtwc_z_time,
)


class TestMLCyclonePrediction(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.service = PredictionService()
        _jtwc_kmz_history_cache.clear()

    def test_haversine_distance_accuracy(self):
        """Test great-circle distance calculation between known geographic milestones."""
        # Distance between BAKKHALI (21.57°N, 88.26°E) and PURI (19.81°N, 85.83°E) ~ 320 km
        dist = haversine_distance(21.57, 88.26, 19.81, 85.83)
        self.assertGreater(dist, 300.0)
        self.assertLess(dist, 350.0)
        self.assertEqual(haversine_distance(16.5, 88.0, 16.5, 88.0), 0.0)

    def test_evaluate_forecast_horizons(self):
        """Verify multi-horizon evaluation calculates mean, median, and RMSE great-circle distance in km."""
        true_traj = [
            {
                "6h": (16.0, 87.5),
                "12h": (16.8, 87.0),
                "24h": (18.2, 86.2),
                "48h": (20.5, 85.5),
                "72h": (22.8, 86.0),
            }
        ]
        pred_traj = [
            {
                "6h": (16.1, 87.6),
                "12h": (17.0, 87.2),
                "24h": (18.6, 86.5),
                "48h": (21.2, 85.9),
                "72h": (23.8, 86.6),
            }
        ]

        metrics = evaluate_forecast_horizons(true_traj, pred_traj)
        for h in TARGET_HORIZONS:
            self.assertIn(h, metrics)
            self.assertIn("mean_error_km", metrics[h])
            self.assertIn("rmse_km", metrics[h])
            self.assertGreater(metrics[h]["mean_error_km"], 0.0)

        self.assertLess(metrics["6h"]["mean_error_km"], metrics["12h"]["mean_error_km"])
        self.assertLess(metrics["12h"]["mean_error_km"], metrics["24h"]["mean_error_km"])
        self.assertLess(metrics["24h"]["mean_error_km"], metrics["48h"]["mean_error_km"])
        self.assertLess(metrics["48h"]["mean_error_km"], metrics["72h"]["mean_error_km"])

    def test_all_five_models_load_and_match_211_schema(self):
        """Verify all 5 trained .joblib models load and committed feature schema has exact 211 features."""
        schema_path = Path(__file__).resolve().parent / "ml_models" / "track" / "feature_schema_used.json"
        self.assertTrue(schema_path.exists(), f"Missing schema file: {schema_path}")
        with open(schema_path, "r", encoding="utf-8") as f:
            schema = json.load(f)

        self.assertEqual(NUM_FULL_FEATURES, 211)
        self.assertEqual(schema["feature_count"], 211)
        self.assertEqual(schema["feature_order"], FULL_FEATURE_NAMES)

        self.assertTrue(self.service.load_models(), msg=f"Load failed: {self.service._load_error}")
        self.assertEqual(list(self.service.models.keys()), TARGET_HORIZONS)

    def test_live_adapter_sorts_timestamps_and_computes_real_deltas(self):
        """Verify unordered ISO observations are sorted chronologically and real delta_hours are computed."""
        adapter = LiveFeatureAdapter()
        base = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)
        # Deliberately reversed order with 6h and 3h spacing on the final step
        obs_reversed = [
            {"latitude": -16.8, "longitude": 117.0, "wind_speed": 110.0, "pressure": 982.0, "timestamp": (base + timedelta(hours=21)).isoformat()},
            {"latitude": -16.4, "longitude": 117.5, "wind_speed": 100.0, "pressure": 986.0, "timestamp": (base + timedelta(hours=18)).isoformat()},
            {"latitude": -16.0, "longitude": 118.0, "wind_speed": 90.0, "pressure": 990.0, "timestamp": (base + timedelta(hours=12)).isoformat()},
            {"latitude": -15.6, "longitude": 118.5, "wind_speed": 80.0, "pressure": 994.0, "timestamp": (base + timedelta(hours=6)).isoformat()},
            {"latitude": -15.2, "longitude": 119.0, "wind_speed": 70.0, "pressure": 998.0, "timestamp": base.isoformat()},
        ]

        res = adapter.prepare_inference_features(obs_reversed)
        self.assertEqual(res["status"], "ready")
        self.assertEqual(res["feature_vector"].shape, (1, 211))
        # Latest timestamp must become t0 origin
        self.assertEqual(res["t0_observation"]["latitude"], -16.8)
        df = res["feature_df"]
        self.assertAlmostEqual(float(df["t0h_delta_hours"].iloc[0]), 3.0, places=2)
        self.assertAlmostEqual(float(df["t-6h_delta_hours"].iloc[0]), 6.0, places=2)

    async def test_no_trained_model_returns_honest_unavailable_state(self):
        """Verify that when no model checkpoint exists, an honest UNAVAILABLE response is returned."""
        with patch.object(PredictionService, "is_model_available", False):
            resp = await self.service.get_prediction(cyclone_id="sh052026")
            self.assertFalse(resp.available)
            self.assertEqual(resp.status, "UNAVAILABLE")
            self.assertEqual(resp.predictions, [])

    async def test_insufficient_history_returns_honest_status(self):
        """Verify fewer than 5 past track fixes returns INSUFFICIENT_HISTORY without fabricating points."""
        storm = Cyclone(
            id="sh072026",
            name="Yani",
            basin="South Pacific",
            category="Tropical Storm",
            latitude=-18.0,
            longitude=172.0,
            wind_speed=65.0,
            pressure=998.0,
            last_updated="2026-12-13T06:00:00+00:00",
            source="JTWC",
            past_track=[
                TrackPoint(latitude=-17.5, longitude=172.5, timestamp="2026-12-13T00:00:00+00:00", wind_speed=55.0),
                TrackPoint(latitude=-18.0, longitude=172.0, timestamp="2026-12-13T06:00:00+00:00", wind_speed=65.0),
            ],
            forecast_track=[
                TrackPoint(latitude=-18.8, longitude=171.2, timestamp="2026-12-13T18:00:00+00:00", wind_speed=75.0, classification="+12h Official Forecast"),
            ],
        )

        with patch("app.services.cyclone_service.cyclone_service.get_current_cyclone", new=AsyncMock(return_value=storm)):
            resp = await self.service.get_prediction(cyclone_id="sh072026")
            self.assertFalse(resp.available)
            self.assertEqual(resp.status, "INSUFFICIENT_HISTORY")
            self.assertEqual(resp.predictions, [])

    async def test_real_multi_horizon_inference_and_labels(self):
        """Verify live 5-horizon inference against actual .joblib models returns labeled 6h-72h forecasts."""
        base = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)
        sample_history = [
            {"latitude": -14.2 - i * 0.4, "longitude": 118.5 - i * 0.4, "wind_speed": 65.0 + i * 10, "pressure": 998.0 - i * 4, "timestamp": (base + timedelta(hours=6 * i)).isoformat()}
            for i in range(5)
        ]

        with patch.object(PredictionService, "fetch_environmental_t0", new=AsyncMock(return_value=(None, "Mocked Env"))):
            resp = await self.service.get_prediction(cyclone_id="sh052026", historical_observations=sample_history)

        self.assertTrue(resp.available, msg=f"Inference failed: {resp.reason}")
        self.assertEqual(resp.status, "OK")
        self.assertEqual(resp.horizons, TARGET_HORIZONS)
        self.assertEqual([p.horizon for p in resp.predictions], TARGET_HORIZONS)
        self.assertEqual([p.horizon_hours for p in resp.predictions], [6, 12, 24, 48, 72])
        for pt in resp.predictions:
            self.assertTrue(pt.timestamp.startswith(f"+{pt.horizon_hours}h ("))
            self.assertGreaterEqual(pt.latitude, -90.0)
            self.assertLessEqual(pt.latitude, 90.0)
            self.assertGreaterEqual(pt.longitude, -180.0)
            self.assertLessEqual(pt.longitude, 180.0)

    def test_jtwc_month_rollover_resolution(self):
        """Verify DDHHMMZ resolves across month boundaries without ValueError."""
        ref = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
        resolved = _resolve_jtwc_month_day(30, 18, 0, ref)
        self.assertEqual(resolved, datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc))
        iso = parse_jtwc_z_time("301800Z", ref_dt=ref)
        self.assertTrue(iso.startswith("2026-11-30T18:00:00"))

    async def test_jtwc_kmz_filters_future_forecast_placemarks_no_leakage(self):
        """Verify JTWC KMZ past_track strictly excludes forecast placemarks > warning_dt and separates official track."""
        now_warn = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        past_t1 = now_warn - timedelta(hours=12)
        past_t2 = now_warn - timedelta(hours=6)
        future_t1 = now_warn + timedelta(hours=12)

        warn_z = now_warn.strftime("%d%H%MZ")
        f1_z = future_t1.strftime("%d%H%MZ")

        rss_xml = f"""<?xml version="1.0"?><rss><channel><item><description><![CDATA[
            <a href="https://example.test/sh0527web.txt">Warning</a>
            <a href="https://example.test/sh0527.kmz">KMZ</a>
        ]]></description></item></channel></rss>"""

        web_txt = (
            "SUBJ/TROPICAL CYCLONE 05S (BERTRAND) WARNING NR 028\n"
            f"WARNING POSITION:\n {warn_z} --- NEAR 16.0S 116.5E\n"
            "MOVEMENT PAST SIX HOURS - 245 DEGREES AT 09 KTS\n"
            "MAX SUSTAINED WINDS - 055 KT\n"
            f"12 HRS, VALID AT:\n {f1_z} --- 16.8S 115.2E\n"
            "MAX SUSTAINED WINDS - 060 KT\n"
        )

        kml_str = (
            "<kml><Document>"
            f"<Placemark><name>{past_t1.strftime('%d/%HZ')} - 40 knots</name><Point><coordinates>118.0,-15.0,0</coordinates></Point></Placemark>"
            f"<Placemark><name>{past_t2.strftime('%d/%HZ')} - 50 knots</name><Point><coordinates>117.2,-15.5,0</coordinates></Point></Placemark>"
            f"<Placemark><name>{now_warn.strftime('%d/%HZ')} - 55 knots</name><Point><coordinates>116.5,-16.0,0</coordinates></Point></Placemark>"
            f"<Placemark><name>{future_t1.strftime('%d/%HZ')} - 60 knots</name><Point><coordinates>115.2,-16.8,0</coordinates></Point></Placemark>"
            "</Document></kml>"
        )
        kmz_buf = io.BytesIO()
        with zipfile.ZipFile(kmz_buf, "w") as zf:
            zf.writestr("doc.kml", kml_str)
        kmz_bytes = kmz_buf.getvalue()

        async def mock_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("jtwc.rss"):
                resp.text = rss_xml
            elif url.endswith("web.txt"):
                resp.text = web_txt
            elif url.endswith(".kmz"):
                resp.content = kmz_bytes
            return resp

        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=mock_get)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.official_sources.httpx.AsyncClient", return_value=mock_cm):
            storms = await fetch_jtwc_active_cyclones()

        self.assertEqual(len(storms), 1)
        storm = storms[0]
        # Must contain ONLY the 3 points <= now_warn (no future 12h forecast point!)
        self.assertEqual(len(storm.past_track), 3)
        past_times = [datetime.fromisoformat(pt.timestamp) for pt in storm.past_track]
        self.assertEqual(past_times, sorted(past_times))
        for pt_dt in past_times:
            self.assertLessEqual(pt_dt, now_warn)
        # Official forecast must remain strictly separate
        self.assertEqual(len(storm.forecast_track), 1)
        self.assertEqual(storm.forecast_track[0].classification, "+12h Official Forecast")

    def test_jtwc_yymmddhhz_parsing_and_invalid_rejection(self):
        """Verify YYMMDDHHZ parses cleanly in UTC and invalid dates never fall back to system clock."""
        ref = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        parsed = parse_jtwc_kmz_timestamp("26121506Z", ref)
        self.assertEqual(parsed, datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc))
        self.assertEqual(parsed.tzinfo, timezone.utc)

        # Month/year transition
        self.assertEqual(
            parse_jtwc_kmz_timestamp("27010100Z", datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc)),
            datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc),
        )

        # Invalid calendar dates, hours, or non-fix placemarks MUST return None
        for bad in ("26023012Z", "26130100Z", "26121525Z", "99/99Z - 50 knots", "Best Track", ""):
            self.assertIsNone(parse_jtwc_kmz_timestamp(bad, ref), msg=f"Expected None for {bad!r}")

    def test_jtwc_historical_wind_extraction_and_unit_conversion(self):
        """Verify description wind extraction converts 1 kt = 1.852 km/h and never copies current wind."""
        self.assertEqual(parse_jtwc_wind_kmh("26121506Z", "Intensity: 80 knots"), 148.2)
        self.assertEqual(parse_jtwc_wind_kmh("15/12Z (BERTRAND - 65 knots)", ""), 120.4)
        self.assertIsNone(parse_jtwc_wind_kmh("26121400Z", "No wind metadata present"))

    def test_jtwc_kml_sorting_dedup_and_non_point_exclusion(self):
        """Verify unordered YYMMDDHHZ placemarks sort chronologically, deduplicate, and skip polygons."""
        warn_dt = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        kml = """<kml><Document>
            <Placemark><name>Best Track</name><LineString><coordinates>67.5,-19.0,0 67.6,-19.9,0</coordinates></LineString></Placemark>
            <Placemark><name>26121506Z</name><description>Intensity: 80 knots</description><Point><coordinates>67.6,-19.9,0</coordinates></Point></Placemark>
            <Placemark><name>26121418Z</name><description>Intensity: 95 knots</description><Point><coordinates>67.4,-18.0,0</coordinates></Point></Placemark>
            <Placemark><name>26121418Z</name><Point><coordinates>67.4,-18.0,0</coordinates></Point></Placemark>
            <Placemark><name>16/00Z - 45 knots</name><Point><coordinates>67.9,-21.1,0</coordinates></Point></Placemark>
            <Placemark><name>26121412Z</name><description>Intensity: 100 knots</description><Point><coordinates>67.4,-17.1,0</coordinates></Point></Placemark>
            <Placemark><name>26023012Z</name><description>Intensity: 50 knots</description><Point><coordinates>67.0,-16.0,0</coordinates></Point></Placemark>
        </Document></kml>"""

        pts = parse_jtwc_kmz_past_track(kml, warn_dt)
        self.assertEqual(len(pts), 3)
        self.assertEqual(
            [p.timestamp for p in pts],
            [
                "2026-12-14T12:00:00+00:00",
                "2026-12-14T18:00:00+00:00",
                "2026-12-15T06:00:00+00:00",
            ],
        )
        self.assertEqual([p.wind_speed for p in pts], [185.2, 175.9, 148.2])

    async def test_jtwc_kmz_timeout_falls_back_without_fabricating_history(self):
        """Verify KMZ timeout retries cleanly and falls back honestly to warning fix only."""
        now_warn = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        warn_z = now_warn.strftime("%d%H%MZ")
        fut_z = (now_warn + timedelta(hours=12)).strftime("%d%H%MZ")

        rss_xml = """<?xml version="1.0"?><rss><channel><item><description><![CDATA[
            <a href="https://example.test/sh0527web.txt">Warning</a>
            <a href="https://example.test/sh0527.kmz">KMZ</a>
        ]]></description></item></channel></rss>"""
        web_txt = (
            "SUBJ/TROPICAL CYCLONE 05S (BERTRAND) WARNING NR 032\n"
            f"WARNING POSITION:\n {warn_z} --- NEAR 20.4S 067.7E\n"
            "MOVEMENT PAST SIX HOURS - 170 DEGREES AT 05 KTS\n"
            "MAX SUSTAINED WINDS - 065 KT\n"
            f"12 HRS, VALID AT:\n {fut_z} --- 21.1S 067.9E\n"
            "MAX SUSTAINED WINDS - 045 KT\n"
        )

        kmz_calls = 0

        async def mock_get(url, **kwargs):
            nonlocal kmz_calls
            if url.endswith(".kmz"):
                kmz_calls += 1
                raise httpx.ReadTimeout("Simulated KMZ timeout")
            resp = MagicMock()
            resp.status_code = 200
            resp.text = rss_xml if url.endswith("jtwc.rss") else web_txt
            return resp

        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=mock_get)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.official_sources.httpx.AsyncClient", return_value=mock_cm), patch(
            "app.services.official_sources.asyncio.sleep", new=AsyncMock()
        ):
            storms = await fetch_jtwc_active_cyclones()

        self.assertEqual(len(storms), 1)
        self.assertGreaterEqual(kmz_calls, 2)
        self.assertEqual(len(storms[0].past_track), 1)
        self.assertEqual(storms[0].past_track[0].wind_speed, 120.4)
        self.assertEqual(len(storms[0].forecast_track), 1)

    async def test_jtwc_bertrand_and_yani_fixture_restoration_and_ml_readiness(self):
        """Verify Bertrand and Yani YYMMDDHHZ historical fixtures restore past tracks and unlock ML inference."""
        now_warn = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        base_6h = now_warn - timedelta(hours=6)

        bertrand_hist_dts = [base_6h - timedelta(hours=6 * k) for k in range(5, -1, -1)]
        yani_hist_dts = [base_6h - timedelta(hours=6 * k) for k in range(4, -1, -1)]

        def make_kmz(hist_entries, future_entries, warn_entry):
            pms = []
            for dt_obj, lat, lon, kts in hist_entries:
                pms.append(
                    f"<Placemark><name>{dt_obj.strftime('%y%m%d%HZ')}</name>"
                    f"<description>Intensity: {kts} knots</description>"
                    f"<Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>"
                )
            w_dt, w_lat, w_lon, w_kts = warn_entry
            pms.append(
                f"<Placemark><name>{w_dt.strftime('%d/%HZ')} (WARNING - {w_kts} knots)</name>"
                f"<Point><coordinates>{w_lon},{w_lat},0</coordinates></Point></Placemark>"
            )
            for f_dt, f_lat, f_lon, f_kts in future_entries:
                pms.append(
                    f"<Placemark><name>{f_dt.strftime('%d/%HZ')} - {f_kts} knots</name>"
                    f"<Point><coordinates>{f_lon},{f_lat},0</coordinates></Point></Placemark>"
                )
            pms.append("<Placemark><name>Best Track</name><LineString><coordinates>67,-18,0 68,-20,0</coordinates></LineString></Placemark>")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("doc.kml", f"<kml><Document>{''.join(pms)}</Document></kml>")
            return buf.getvalue()

        bertrand_kmz = make_kmz(
            [(dt, -16.2 - 0.6 * i, 67.4 + 0.04 * i, 95 - 3 * i) for i, dt in enumerate(bertrand_hist_dts)],
            [(now_warn + timedelta(hours=12), -21.1, 67.9, 45), (now_warn + timedelta(hours=24), -21.6, 68.5, 35)],
            (now_warn, -20.4, 67.7, 65),
        )
        yani_kmz = make_kmz(
            [(dt, -10.3 - 0.2 * i, -165.7 - 0.02 * i, 55 + 3 * i) for i, dt in enumerate(yani_hist_dts)],
            [(now_warn + timedelta(hours=12), -11.6, -165.7, 60)],
            (now_warn, -11.3, -165.8, 70),
        )

        rss_xml = """<?xml version="1.0"?><rss><channel><item><description><![CDATA[
            <a href="https://example.test/sh0527web.txt">B</a>
            <a href="https://example.test/sh0527.kmz">BK</a>
            <a href="https://example.test/sh0727web.txt">Y</a>
            <a href="https://example.test/sh0727.kmz">YK</a>
        ]]></description></item></channel></rss>"""

        b_txt = (
            "SUBJ/TROPICAL CYCLONE 05S (BERTRAND) WARNING NR 032\n"
            f"WARNING POSITION:\n {now_warn.strftime('%d%H%MZ')} --- NEAR 20.4S 067.7E\n"
            "MOVEMENT PAST SIX HOURS - 170 DEGREES AT 05 KTS\n"
            "MAX SUSTAINED WINDS - 065 KT\n"
            f"12 HRS, VALID AT:\n {(now_warn + timedelta(hours=12)).strftime('%d%H%MZ')} --- 21.1S 067.9E\n"
            "MAX SUSTAINED WINDS - 045 KT\n"
            f"24 HRS, VALID AT:\n {(now_warn + timedelta(hours=24)).strftime('%d%H%MZ')} --- 21.6S 068.5E\n"
            "MAX SUSTAINED WINDS - 035 KT\n"
        )
        y_txt = (
            "SUBJ/TROPICAL CYCLONE 07P (YANI) WARNING NR 008\n"
            f"WARNING POSITION:\n {now_warn.strftime('%d%H%MZ')} --- NEAR 11.3S 165.8W\n"
            "MOVEMENT PAST SIX HOURS - 180 DEGREES AT 02 KTS\n"
            "MAX SUSTAINED WINDS - 070 KT\n"
            f"12 HRS, VALID AT:\n {(now_warn + timedelta(hours=12)).strftime('%d%H%MZ')} --- 11.6S 165.7W\n"
            "MAX SUSTAINED WINDS - 060 KT\n"
        )

        async def mock_get(url, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if url.endswith("jtwc.rss"):
                resp.text = rss_xml
            elif url.endswith("sh0527web.txt"):
                resp.text = b_txt
            elif url.endswith("sh0727web.txt"):
                resp.text = y_txt
            elif url.endswith("sh0527.kmz"):
                resp.content = bertrand_kmz
            elif url.endswith("sh0727.kmz"):
                resp.content = yani_kmz
            return resp

        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=mock_get)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=False)

        with patch("app.services.official_sources.httpx.AsyncClient", return_value=mock_cm):
            storms = await fetch_jtwc_active_cyclones()

        by_name = {s.name: s for s in storms}
        self.assertIn("Bertrand", by_name)
        self.assertIn("Yani", by_name)

        bertrand = by_name["Bertrand"]
        yani = by_name["Yani"]
        self.assertEqual(len(bertrand.past_track), 7)
        self.assertEqual(len(bertrand.forecast_track), 2)
        self.assertNotEqual(bertrand.past_track[0].wind_speed, bertrand.past_track[-1].wind_speed)

        self.assertEqual(len(yani.past_track), 6)
        self.assertEqual(len(yani.forecast_track), 1)
        self.assertEqual([datetime.fromisoformat(p.timestamp) for p in yani.past_track], sorted(datetime.fromisoformat(p.timestamp) for p in yani.past_track))

        # Feed restored Bertrand and Yani histories independently -> verify all 5 ML horizons for both
        for storm in (bertrand, yani):
            obs_payload = [p.model_dump() for p in storm.past_track]
            with patch.object(PredictionService, "fetch_environmental_t0", new=AsyncMock(return_value=(None, "Environmental Fetch Mocked"))):
                pred = await self.service.get_prediction(cyclone_id=storm.id, historical_observations=obs_payload)
            self.assertTrue(pred.available, msg=f"{storm.name} expected ML ready, got {pred.status}: {pred.reason}")
            self.assertEqual(pred.status, "OK")
            self.assertEqual([p.horizon for p in pred.predictions], TARGET_HORIZONS)
            self.assertEqual([p.horizon_hours for p in pred.predictions], [6, 12, 24, 48, 72])
            for pt in pred.predictions:
                self.assertGreaterEqual(pt.latitude, -90.0)
                self.assertLessEqual(pt.latitude, 90.0)
                self.assertGreaterEqual(pt.longitude, -180.0)
                self.assertLessEqual(pt.longitude, 180.0)
                self.assertIsNotNone(pt.target_timestamp)
                self.assertIsNotNone(pt.displacement_lat)
                self.assertIsNotNone(pt.displacement_lon)

    async def test_jtwc_kmz_overall_time_budget_enforced(self):
        """Verify strict overall request-time budget caps attempt timeouts and halts retries."""
        recorded_timeouts = []
        clock_ticks = iter([100.0, 100.0, 101.6, 102.2])  # deadline=102.0 (budget=2.0s)

        async def mock_get(url, **kwargs):
            recorded_timeouts.append(kwargs.get("timeout"))
            raise httpx.ReadTimeout("Simulated slow KMZ")

        mock_client = MagicMock()
        mock_client.get = AsyncMock(side_effect=mock_get)

        with patch("app.services.official_sources.time.monotonic", side_effect=lambda: next(clock_ticks, 105.0)), patch(
            "app.services.official_sources.asyncio.sleep", new=AsyncMock()
        ):
            data = await _fetch_jtwc_kmz_bytes(
                mock_client,
                "https://example.test/sh0527.kmz",
                timeout_seconds=15.0,
                max_retries=2,
                total_budget_seconds=2.0,
            )

        self.assertIsNone(data)
        self.assertEqual(len(recorded_timeouts), 1)
        self.assertLessEqual(recorded_timeouts[0], 2.0)

    def _sample_five_step_history(self, start_hour_offset: int = 0, lat_shift: float = 0.0):
        base = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc) + timedelta(hours=start_hour_offset)
        return [
            {
                "latitude": -14.2 - i * 0.4 + lat_shift,
                "longitude": 118.5 - i * 0.4,
                "wind_speed": 65.0 + i * 10,
                "pressure": 998.0 - i * 4,
                "timestamp": (base + timedelta(hours=6 * i)).isoformat(),
            }
            for i in range(5)
        ]

    async def test_env_snapshot_concurrent_success_and_partial_and_timeout(self):
        """Verify concurrent surface/pressure/marine fetch succeeds cleanly, handles partial failure, and reports timeouts."""
        def make_resp(status_code, payload):
            r = MagicMock()
            r.status_code = status_code
            r.json = MagicMock(return_value=payload)
            return r

        async def mock_get_success(url, params=None, timeout=None):
            if "marine-api" in url:
                return make_resp(200, {"current": {"time": "2026-12-15T12:00", "sea_surface_temperature": 26.8}})
            if "hourly" in (params or {}):
                return make_resp(200, {
                    "hourly": {
                        "time": ["2026-12-15T12:00"],
                        "temperature_850hPa": [18.2],
                        "relative_humidity_850hPa": [94.0],
                        "wind_speed_850hPa": [72.0],
                        "wind_direction_850hPa": [90.0],
                        "geopotential_height_850hPa": [1460.0],
                        "wind_speed_500hPa": [36.0],
                        "wind_direction_500hPa": [180.0],
                        "geopotential_height_500hPa": [5820.0],
                    }
                })
            return make_resp(200, {"current": {"time": "2026-12-15T12:00", "pressure_msl": 996.0, "surface_pressure": 995.5, "precipitation": 1.2}})

        mock_client = MagicMock()
        mock_client.is_closed = False
        mock_client.get = AsyncMock(side_effect=mock_get_success)

        with patch.object(weather_service, "_get_http_client", return_value=mock_client):
            snap = await weather_service.get_cyclone_env_snapshot(-20.4, 67.7, timeout_budget_seconds=5.0)

        self.assertEqual(snap["status"], "available")
        self.assertEqual(snap["sources"], {"surface": "ok", "pressure_levels": "ok", "marine": "ok"})
        env = snap["env_dict"]
        self.assertEqual(env["sst_c"], 26.8)
        self.assertEqual(env["environmental_mslp_hpa"], 996.0)
        self.assertIn("vertical_wind_shear_kts", env)
        self.assertGreater(env["vertical_wind_shear_kts"], 0.0)

        # Partial failure: marine fails HTTP 503 while surface & pressure succeed -> no fake SST
        async def mock_get_partial(url, params=None, timeout=None):
            if "marine-api" in url:
                return make_resp(503, {})
            return await mock_get_success(url, params=params, timeout=timeout)

        mock_client.get = AsyncMock(side_effect=mock_get_partial)
        with patch.object(weather_service, "_get_http_client", return_value=mock_client), patch(
            "app.services.weather_service.asyncio.sleep", new=AsyncMock()
        ):
            snap_partial = await weather_service.get_cyclone_env_snapshot(-20.4, 67.7, timeout_budget_seconds=5.0)

        self.assertEqual(snap_partial["status"], "partial")
        self.assertEqual(snap_partial["sources"]["marine"], "unavailable")
        self.assertNotIn("sst_c", snap_partial["env_dict"])
        self.assertIn("u850_ms", snap_partial["env_dict"])

        # Complete timeout -> timed_out reported clearly while 5-horizon inference still succeeds
        async def mock_get_timeout(url, params=None, timeout=None):
            raise httpx.ReadTimeout("Simulated Open-Meteo timeout")

        mock_client.get = AsyncMock(side_effect=mock_get_timeout)
        with patch.object(weather_service, "_get_http_client", return_value=mock_client), patch(
            "app.services.weather_service.asyncio.sleep", new=AsyncMock()
        ):
            pred = await self.service.get_prediction(
                cyclone_id="SH052026",
                historical_observations=self._sample_five_step_history(),
            )

        self.assertTrue(pred.available)
        self.assertEqual(pred.status, "OK")
        self.assertEqual(pred.environmental_status, "timed_out")
        self.assertIn("Timed Out", pred.environmental_source)
        self.assertEqual(len(pred.predictions), 5)

    async def test_env_cache_reuse_expiry_and_location_sensitivity(self):
        """Verify environmental cache reuses fresh snapshots with age, evicts expired, and keys by location."""
        calls = []

        async def mock_snapshot(lat, lon, timeout_budget_seconds=None):
            calls.append((lat, lon))
            return {
                "status": "available",
                "env_dict": {"environmental_mslp_hpa": 1001.0 + len(calls), "sst_c": 27.5},
                "sources": {"surface": "ok", "pressure_levels": "ok", "marine": "ok"},
                "valid_time": "2026-12-15T15:00",
                "retrieved_at": "2026-12-15T15:05:00+00:00",
            }

        with patch("app.services.weather_service.weather_service.get_cyclone_env_snapshot", side_effect=mock_snapshot):
            env1, src1 = await self.service.fetch_environmental_t0(-20.4, 67.7)
            env2, src2 = await self.service.fetch_environmental_t0(-20.4, 67.7)
            # Moved storm coordinate must trigger a distinct location cache miss
            env3, src3 = await self.service.fetch_environmental_t0(-20.8, 68.1)

            self.assertEqual(len(calls), 2)
            self.assertEqual(env1["environmental_mslp_hpa"], env2["environmental_mslp_hpa"])
            self.assertIn("cached, age", src2)
            self.assertNotIn("cached", src3)
            self.assertNotEqual(env3["environmental_mslp_hpa"], env1["environmental_mslp_hpa"])

            # Simulate expired cache entry for (-20.4, 67.7) -> triggers upstream refresh
            k = self.service._env_cache_key(-20.4, 67.7)
            self.service._env_cache[k]["fetched_at_mono"] = time.monotonic() - (self.service._env_cache_ttl_seconds + 10.0)
            env4, src4 = await self.service.fetch_environmental_t0(-20.4, 67.7)
            self.assertEqual(len(calls), 3)
            self.assertNotIn("cached", src4)
            self.assertNotEqual(env4["environmental_mslp_hpa"], env1["environmental_mslp_hpa"])

    async def test_prediction_cache_invalidates_on_new_observation_and_reuses_identical_state(self):
        """Verify fixed-length sliding windows with newer t0 or updated position bypass stale prediction cache."""
        env_calls = 0

        async def mock_env(lat, lon, timeout_seconds=None, allow_cache=True):
            nonlocal env_calls
            env_calls += 1
            return {"environmental_mslp_hpa": 1002.0, "sst_c": 27.0}, "Open-Meteo GFS/IFS Numerical Fields"

        hist_t0 = self._sample_five_step_history(start_hour_offset=0, lat_shift=0.0)
        hist_newer_t0 = self._sample_five_step_history(start_hour_offset=6, lat_shift=-0.2)

        with patch.object(self.service, "fetch_environmental_t0", side_effect=mock_env):
            p1 = await self.service.get_prediction(cyclone_id="SH052026", historical_observations=hist_t0)
            p2 = await self.service.get_prediction(cyclone_id="SH052026", historical_observations=hist_t0)
            # Identical 5-step window must hit prediction cache without calling env or recomputing
            self.assertEqual(env_calls, 1)
            self.assertEqual(p1.prediction_generated_at, p2.prediction_generated_at)

            # New 5-step sliding window (still length 5!) must invalidate cache & generate fresh forecast
            p3 = await self.service.get_prediction(cyclone_id="SH052026", historical_observations=hist_newer_t0)
            self.assertEqual(env_calls, 2)
            self.assertNotEqual(p3.forecast_origin, p1.forecast_origin)
            self.assertNotEqual(p3.forecast_origin_coords, p1.forecast_origin_coords)
            self.assertEqual(len(p3.predictions), 5)


if __name__ == "__main__":
    unittest.main()
