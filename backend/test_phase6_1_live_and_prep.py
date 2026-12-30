"""
Tests for Phase 6.1 live readiness fixes & Phase 7/8 idempotent historical dataset pipeline.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.services.historical_dataset_pipeline import (
    export_verified_sqlite_observations,
    ingest_hurdat2_lines,
    ingest_ibtracs_csv_rows,
)


class TestHistoricalDatasetPipeline(unittest.TestCase):
    def test_ibtracs_idempotent_normalization_preserves_periods_and_nulls(self):
        csv_lines = [
            "SID,SEASON,BASIN,NAME,ISO_TIME,LAT,LON,WMO_WIND,USA_WIND,NEWDELHI_WIND,TOKYO_WIND,WMO_PRES,WMO_AGENCY",
            "# unit row should be skipped",
            "2026001S001,2026,SI,BERTRAND,2026-12-14 06:00:00,-18.5,67.2,65,65,,,980,usa",
            # Duplicate same SID + timestamp + agency -> deduplicated cleanly
            "2026001S001,2026-ignore-duplicate",  # invalid skipped
            "2026001S001,2026,SI,BERTRAND,2026-12-14 06:00:00,-18.5,67.2,65,65,,,980,usa",
            # JMA 10-min entry with missing pressure -> must stay None
            "2026002W001,2026,WP,KROSA,2026-08-10 00:00:00,22.4,196.8,,,,,tokyo",
        ]
        # Clean valid JMA row with TOKYO_WIND=70, missing WMO_PRES
        csv_lines[-1] = "2026002W001,2026,WP,KROSA,2026-08-10 00:00:00,22.4,196.8,,,,70,,tokyo"

        records = ingest_ibtracs_csv_rows(csv_lines)
        self.assertEqual(len(records), 2)

        by_sid = {r.storm_id: r for r in records}
        self.assertEqual(by_sid["2026001S001"].wind_averaging_period, "1min")
        self.assertEqual(by_sid["2026001S001"].basin, "South Indian Ocean")
        self.assertEqual(by_sid["2026001S001"].pressure_hpa, 980.0)

        self.assertEqual(by_sid["2026002W001"].wind_averaging_period, "10min")
        self.assertAlmostEqual(by_sid["2026002W001"].longitude, -163.2)  # Wrapped safely to [-180, 180]
        self.assertIsNone(by_sid["2026002W001"].pressure_hpa)
        self.assertFalse(by_sid["2026002W001"].is_forecast)

    def test_hurdat2_parsing_and_missing_value_guard(self):
        hurdat_lines = [
            "AL092024,                ISAAC,     2,",
            "20240926, 1200,  , TS, 36.2N, 52.1W, 50, -999, 0, 0",
            "20240926, 1800,  , HU, 37.0N, 49.5W, 65, 988, 0, 0",
            # Duplicate line
            "20240926, 1800,  , HU, 37.0N, 49.5W, 65, 988, 0, 0",
        ]
        records = ingest_hurdat2_lines(hurdat_lines, basin_name="North Atlantic")
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].wind_averaging_period, "1min")
        self.assertIsNone(records[0].pressure_hpa)
        self.assertAlmostEqual(records[0].longitude, -52.1)
        self.assertEqual(records[1].pressure_hpa, 988.0)

    def test_sqlite_observed_archive_export_excludes_disturbances(self):
        db_file = Path(__file__).resolve().parent / "data" / "cyclosence_tracks.db"
        if db_file.exists():
            exported = export_verified_sqlite_observations(db_file)
            self.assertGreaterEqual(len(exported), 1)
            self.assertTrue(all(r.is_forecast is False for r in exported))
            self.assertTrue(all("INVEST" not in r.name.upper() for r in exported))


if __name__ == "__main__":
    unittest.main(verbosity=2)
