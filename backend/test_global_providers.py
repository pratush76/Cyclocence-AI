"""
Deterministic test suite for GSD Phase 5.9: Global Cyclone Coverage & Multi-Agency Ingestion.

Covers:
1. NOAA NHC GIS KMZ timestamp/forecast/cone parsing + GTWO metadata
2. US Navy JTWC season-year ID normalization + abpwweb/abioweb Invest disturbance parsing
3. IMD RSMC New Delhi GIS GeoJSON base-time/Hour parsing + No Cyclone vs Error separation
4. JMA RSMC Tokyo specifications parsing with explicit 10-min wind convention
5. Regional gap status handling (BoM 403 blocked, MFR/FMS unavailable)
6. GDACS RSS & CIRA RAMMB supplementary consensus classification & cross-verification
7. Cross-agency deduplication (canonical aliases, >350 km separation, >24h stale filter)
8. AlertService live derivation + unavailability vs All Clear safety
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import unittest
from unittest.mock import AsyncMock, patch
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.schemas.cyclone import Cyclone, ProviderStatus, TrackPoint
from app.services.alert_service import derive_alerts_from_inventory
from app.services.official_sources import (
    _parse_cira_index,
    _parse_gdacs_rss,
    _parse_imd_geojson_base_time,
    _parse_imd_geojson_features,
    _parse_jma_specifications,
    _parse_jtwc_abp_bulletin,
    _parse_kml_placemarks,
    _parse_kml_polygon_cone,
    _parse_nhc_gtwo_metadata,
    deduplicate_and_filter_cyclones,
    extract_jtwc_season_year,
    fetch_imd_bundle,
    fetch_jma_bundle,
    normalize_canonical_id,
    normalize_wind_to_1min_kmh,
    probe_regional_rsmc_statuses,
)


def _recent_iso(hours_offset: float = 0.0) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours_offset)).replace(microsecond=0).isoformat()


class TestGlobalProviders(unittest.TestCase):
    def test_nhc_kml_track_and_cone_separation(self):
        ref_dt = datetime(2026, 9, 12, 12, 0, tzinfo=timezone.utc)
        kml = """<?xml version="1.0" encoding="UTF-8"?>
        <kml xmlns="http://www.opengis.net/kml/2.2">
          <Document>
            <Placemark>
              <name>2026-09-12 06:00 UTC</name>
              <description>Max Winds: 55 knots Pressure: 992 mb</description>
              <Point><coordinates>-60.5,18.2,0</coordinates></Point>
            </Placemark>
            <Placemark>
              <name>2026-09-13 12:00 UTC</name>
              <description>Max Winds: 75 kt Pressure: 975 mb</description>
              <Point><coordinates>-63.1,19.8,0</coordinates></Point>
            </Placemark>
            <Placemark>
              <name>Invalid Point</name>
              <Point><coordinates>999.0,15.0,0</coordinates></Point>
            </Placemark>
            <Placemark>
              <name>Cone</name>
              <Polygon><outerBoundaryIs><LinearRing><coordinates>
                -60.0,18.0,0 -62.0,19.0,0 -63.0,21.0,0 -60.0,18.0,0
              </coordinates></LinearRing></outerBoundaryIs></Polygon>
            </Placemark>
          </Document>
        </kml>"""
        past = _parse_kml_placemarks(kml, ref_dt=ref_dt, mode="past")
        fcst = _parse_kml_placemarks(kml, ref_dt=ref_dt, mode="forecast")
        cone = _parse_kml_polygon_cone(kml)

        self.assertEqual(len(past), 1)
        self.assertAlmostEqual(past[0].wind_speed, round(55 * 1.852, 1))
        self.assertEqual(past[0].pressure, 992.0)

        self.assertEqual(len(fcst), 1)
        self.assertAlmostEqual(fcst[0].latitude, 19.8)
        self.assertAlmostEqual(fcst[0].wind_speed, round(75 * 1.852, 1))

        self.assertEqual(len(cone), 4)

    def test_nhc_gtwo_metadata_parsing(self):
        gtwo = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:georss="http://www.georss.org/georss">
          <channel>
            <pubDate>Tue, 15 Dec 2026 16:30:24 UTC</pubDate>
            <item><title>Atlantic Graphical Outlook</title><link>https://www.nhc.noaa.gov/gtwo.php?basin=atlc</link><description>No tropical cyclone development expected.</description></item>
          </channel>
        </rss>"""
        pub_iso, dists, note = _parse_nhc_gtwo_metadata(gtwo)
        self.assertIsNotNone(pub_iso)
        self.assertEqual(dists, [])
        self.assertIn("Atlantic", note)

    def test_jtwc_season_year_and_abpw_invest_parsing(self):
        self.assertEqual(extract_jtwc_season_year("https://www.metoc.navy.mil/jtwc/products/sh0527web.txt", 2026), 2027)
        self.assertEqual(normalize_canonical_id("05S", extract_jtwc_season_year("sh0527web.txt", 2026)), "SH052027")
        self.assertEqual(normalize_canonical_id("SH0527"), "SH052027")

        abpw_sample = """ABPW10 PGTW 150600
SUBJ/SIGNIFICANT TROPICAL WEATHER ADVISORY//
2. SOUTH PACIFIC AREA:
   B. TROPICAL DISTURBANCE SUMMARY:
      (1) THE AREA OF CONVECTION (INVEST 93P) PREVIOUSLY LOCATED NEAR 8.4S 166.6E IS NOW LOCATED NEAR 9.8S 169.8E, APPROXIMATELY 482 NM NORTH-NORTHEAST OF PORT VILA. ESTIMATED SURFACE WINDS AT 23 TO 28 KNOTS. MINIMUM SEA LEVEL PRESSURE IS ESTIMATED TO BE 1004 MILLIBARS. POTENTIAL FOR THE DEVELOPMENT OF A SIGNIFICANT TROPICAL CYCLONE WITHIN THE NEXT 24 HOURS IS LOW.
      (2) MALFORMED NO COORDS (INVEST 94P)
NNNN"""
        issue_iso, dists = _parse_jtwc_abp_bulletin(abpw_sample, "https://www.metoc.navy.mil/jtwc/products/abpwweb.txt", 2026)
        self.assertIsNotNone(issue_iso)
        self.assertEqual(len(dists), 1)
        inv = dists[0]
        self.assertEqual(inv.name, "Invest 93P")
        self.assertTrue(inv.is_disturbance)
        self.assertEqual(inv.classification_tier, "developing_disturbance")
        self.assertEqual(inv.basin, "South Pacific")
        self.assertAlmostEqual(inv.latitude, -9.8)
        self.assertAlmostEqual(inv.longitude, 169.8)
        self.assertAlmostEqual(inv.wind_speed, round(25.5 * 1.852, 1))
        self.assertEqual(inv.pressure, 1004.0)

    def test_imd_geojson_base_time_and_3min_winds(self):
        files = {
            "point": "https://dss.imd.gov.in/dwr_img/GIS/cyclone_15_12_26_0600_obs.geojson",
            "fpoint": "https://dss.imd.gov.in/dwr_img/GIS/cyclone_15_12_26_0600_fcst.geojson",
        }
        base_dt = _parse_imd_geojson_base_time(files)
        self.assertEqual(base_dt, datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc))

        obs_gj = {
            "type": "FeatureCollection",
            "features": [
                {"geometry": {"type": "Point", "coordinates": [85.2, 14.5]}, "properties": {"Hour": -6, "wind": 45, "wind_unit": "kt", "pressure": 996, "Category": "CS"}},
                {"geometry": {"type": "Point", "coordinates": [84.8, 15.1]}, "properties": {"Hour": 0, "wind": 50, "wind_unit": "kt", "pressure": 992, "Category": "CS"}},
            ],
        }
        fcst_gj = {
            "type": "FeatureCollection",
            "features": [
                {"geometry": {"type": "Point", "coordinates": [84.0, 16.2]}, "properties": {"Hour": 12, "wind": 55, "wind_unit": "kt"}},
            ],
        }
        obs_pts = _parse_imd_geojson_features(obs_gj, base_dt, is_forecast=False)
        fcst_pts = _parse_imd_geojson_features(fcst_gj, base_dt, is_forecast=True)
        self.assertEqual(len(obs_pts), 2)
        self.assertEqual(len(fcst_pts), 1)
        self.assertGreater(fcst_pts[0].timestamp, obs_pts[-1].timestamp)
        self.assertEqual(normalize_wind_to_1min_kmh(93.0, "3min"), 100.0)

    def test_jma_specifications_10min_wind_conversion(self):
        tc_entry = {"tcCode": "TC2609", "name": "KROSA"}
        specs = [
            {
                "part": "実況",
                "center": "+22.4+136.8/",
                "validtime": "2026-08-10T00:00:00Z",
                "issueDatetime": "2026-08-10T01:00:00Z",
                "pressure": 965,
                "maximumWind": {"value": 70},
                "class": "Typhoon",
            },
            {
                "part": "予報",
                "center": "+24.1+135.4/",
                "validtime": "2026-08-11T00:00:00Z",
                "pressure": 955,
                "maximumWind": {"value": 80},
                "circle": {"radius": 120},
            },
        ]
        cyc = _parse_jma_specifications(tc_entry, specs)
        self.assertIsNotNone(cyc)
        self.assertEqual(cyc.id, "JMA_TC2609")
        self.assertEqual(cyc.agency, "JMA RSMC Tokyo")
        self.assertEqual(cyc.wind_averaging_period, "10min")
        expected_10m = round(70 * 1.852, 1)
        self.assertAlmostEqual(cyc.wind_speed, expected_10m)
        self.assertAlmostEqual(cyc.wind_speed_1min_kmh, round(expected_10m / 0.88, 1))
        self.assertEqual(len(cyc.past_track), 1)
        self.assertEqual(len(cyc.forecast_track), 1)

    def test_gdacs_cira_and_cross_agency_deduplication(self):
        t0_iso = _recent_iso(-2)
        t0_fcst = _recent_iso(12)
        gdacs_xml = f"""<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0" xmlns:geo="http://www.w3.org/2003/01/geo/wgs84_pos#" xmlns:gdacs="http://www.gdacs.org">
          <channel>
            <pubDate>Tue, 15 Dec 2026 16:00:00 GMT</pubDate>
            <item>
              <gdacs:iscurrent>true</gdacs:iscurrent>
              <gdacs:eventid>1001353</gdacs:eventid>
              <gdacs:eventname>BERTRAND-27</gdacs:eventname>
              <gdacs:alertlevel>Green</gdacs:alertlevel>
              <gdacs:todate>{t0_iso}</gdacs:todate>
              <gdacs:datemodified>{t0_iso}</gdacs:datemodified>
              <gdacs:severity unit="km/h" value="148">Tropical Cyclone (maximum wind speed of 148 km/h)</gdacs:severity>
              <geo:Point><geo:lat>-20.5</geo:lat><geo:long>67.8</geo:long></geo:Point>
              <description>SWIndian</description>
            </item>
            <item>
              <gdacs:iscurrent>false</gdacs:iscurrent>
              <gdacs:eventid>1001346</gdacs:eventid>
              <gdacs:eventname>OLDSTORM-26</gdacs:eventname>
              <geo:Point><geo:lat>12.0</geo:lat><geo:long>82.0</geo:long></geo:Point>
            </item>
          </channel>
        </rss>"""
        _, gdacs_list = _parse_gdacs_rss(gdacs_xml)
        self.assertEqual(len(gdacs_list), 1)
        self.assertTrue(gdacs_list[0].is_supplementary)
        self.assertEqual(gdacs_list[0].classification_tier, "supplementary")

        jtwc_bertrand = Cyclone(
            id="SH052027",
            canonical_id="SH052027",
            original_id="05S",
            name="Bertrand",
            basin="South Indian Ocean",
            status="Active",
            agency="US Navy JTWC",
            classification_tier="official_named_cyclone",
            latitude=-20.4,
            longitude=67.7,
            wind_speed=120.4,
            wind_averaging_period="1min",
            wind_speed_1min_kmh=120.4,
            last_updated=t0_iso,
            source="US Navy JTWC",
            category="Tropical Cyclone",
            past_track=[
                TrackPoint(latitude=-19.0, longitude=67.0, timestamp=_recent_iso(-8)),
                TrackPoint(latitude=-20.4, longitude=67.7, timestamp=t0_iso),
            ],
            forecast_track=[TrackPoint(latitude=-21.5, longitude=68.5, timestamp=t0_fcst)],
        )

        # Distant cyclone with same generic check (>350 km) must remain separate; >24h stale must drop
        stale_cyc = jtwc_bertrand.model_copy(update={"id": "STALE01", "name": "Stale", "latitude": -10.0, "longitude": 90.0, "last_updated": _recent_iso(-30)})

        deduped = deduplicate_and_filter_cyclones([gdacs_list[0], jtwc_bertrand, stale_cyc])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].id, "SH052027")
        self.assertEqual(len(deduped[0].past_track), 2)
        self.assertIn("Cross-verified with GDACS", deduped[0].source)

        cira_html = '<a href="storm.asp?storm_identifier=sh052027">SH052027 - BERTRAND</a><a href="storm.asp?storm_identifier=sh932027">SH932027 - INVEST</a>'
        cira = _parse_cira_index(cira_html)
        self.assertEqual(len(cira), 2)
        self.assertEqual(cira[1]["is_invest"], "True")

    def test_alert_service_derivation_and_outage_safety(self):
        # 1. Blackout -> UNAVAILABLE (never All Clear)
        outage_res = derive_alerts_from_inventory({
            "available": False,
            "error": "All providers timed out",
            "retrieved_at": _recent_iso(0),
        })
        self.assertEqual(outage_res.status, "UNAVAILABLE")
        self.assertEqual(outage_res.highest_alert, "Unavailable")

        # 2. Operational clear -> All Clear
        clear_res = derive_alerts_from_inventory({
            "available": True,
            "source": "NOAA NHC, US Navy JTWC, IMD RSMC New Delhi, JMA RSMC Tokyo",
            "retrieved_at": _recent_iso(0),
            "cyclones": [],
            "disturbances": [],
        })
        self.assertEqual(clear_res.status, "ok")
        self.assertEqual(clear_res.highest_alert, "All Clear")

        # 3. Active Typhoon + Invest -> Warning + Advisory, preserving issue/valid times
        t_obs = _recent_iso(-1)
        t_fcst = _recent_iso(24)
        active_res = derive_alerts_from_inventory({
            "available": True,
            "source": "US Navy JTWC",
            "retrieved_at": _recent_iso(0),
            "cyclones": [
                Cyclone(
                    id="SH072027",
                    name="Yani",
                    basin="South Pacific",
                    latitude=-11.2,
                    longitude=-165.8,
                    wind_speed=138.9,
                    wind_averaging_period="1min",
                    wind_speed_1min_kmh=138.9,
                    last_updated=t_obs,
                    observation_time=t_obs,
                    advisory_issue_time=t_obs,
                    source="US Navy JTWC",
                    category="Tropical Cyclone",
                    forecast_track=[TrackPoint(latitude=-12.0, longitude=-166.5, timestamp=t_fcst)],
                )
            ],
            "disturbances": [
                Cyclone(
                    id="SH932027",
                    name="Invest 93P",
                    basin="South Pacific",
                    status="Developing Disturbance (Low Potential)",
                    is_disturbance=True,
                    classification_tier="developing_disturbance",
                    latitude=-9.8,
                    longitude=169.8,
                    wind_speed=47.2,
                    last_updated=t_obs,
                    source="US Navy JTWC (abpwweb.txt)",
                )
            ],
        })
        self.assertEqual(active_res.status, "ok")
        self.assertEqual(active_res.highest_alert, "Warning")
        self.assertEqual(len(active_res.alerts), 2)
        self.assertEqual(active_res.alerts[0].issue_time, t_obs)
        self.assertEqual(active_res.alerts[0].valid_time, t_fcst)
        self.assertIn("11.20°S, 165.80°W", active_res.alerts[0].message_text)

    def test_malformed_inputs_do_not_crash(self):
        self.assertEqual(_parse_kml_placemarks("<broken xml"), [])
        self.assertEqual(_parse_gdacs_rss("<broken rss")[1], [])
        self.assertIsNone(_parse_jma_specifications({"tcCode": "TC2601"}, {}))

    def test_async_imd_no_cyclone_vs_timeout_and_jma_empty_and_bom_blocked(self):
        async def _run():
            # 1. IMD verified No Cyclone
            with patch("httpx.AsyncClient.get", side_effect=[
                httpx.Response(200, text="[]"),
                httpx.Response(200, text='<a href="uploads/No Cyclone.pdf">Hourly Bulletin</a>'),
            ]):
                cycs, _, st = await fetch_imd_bundle()
                self.assertEqual(cycs, [])
                self.assertEqual(st.status, "operational_no_storms")

            # 2. IMD timeout -> timed_out (never 'No active cyclonic storm')
            with patch("httpx.AsyncClient.get", side_effect=[
                httpx.ReadTimeout("IMD GIS timeout"),
                httpx.ReadTimeout("IMD RSMC timeout"),
            ]):
                cycs, _, st = await fetch_imd_bundle()
                self.assertEqual(cycs, [])
                self.assertEqual(st.status, "timed_out")

            # 3. JMA empty -> operational_no_storms
            with patch("httpx.AsyncClient.get", return_value=httpx.Response(200, json=[])):
                cycs, _, st = await fetch_jma_bundle()
                self.assertEqual(cycs, [])
                self.assertEqual(st.status, "operational_no_storms")

            # 4. BoM 403 block, MFR 404, Nadi ConnectError
            with patch("httpx.AsyncClient.get", side_effect=[
                httpx.Response(403, text="Automated access blocked"),
                httpx.Response(404, text="SPA 404"),
                httpx.ConnectError("DNS failed"),
            ]):
                statuses = await probe_regional_rsmc_statuses()
                self.assertEqual(statuses["Australian BoM"].status, "blocked")
                self.assertEqual(statuses["Météo-France RSMC La Réunion"].status, "unavailable")
                self.assertEqual(statuses["RSMC Nadi / Fiji"].status, "unavailable")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
