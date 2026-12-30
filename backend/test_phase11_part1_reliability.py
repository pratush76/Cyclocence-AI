"""
GSD Phase 11 (Part 1) Verification Tests:
1. Rotating file logging (`LOG_DIR`, `LOG_TO_FILE`, separate API & worker files, tiny `maxBytes` rollover, uvicorn loggers).
2. Schema v4 migration with automatic pre-migration Online Backup API snapshot.
3. Worker heartbeat, 90s startup grace window, core-only (`NHC/JTWC/IMD/JMA`) poll age & staleness threshold,
   real weather/camera health checks, and `/api/health` + `/api/cyclone/storage/status` backdated timestamp scenarios.
"""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.logging_config import configure_logging
from app.main import app
from app.schemas.cyclone import ProviderStatus
from app.services.track_store import SCHEMA_VERSION, SQLiteTrackStore


class TestPhase11Part1Reliability(unittest.TestCase):
    def tearDown(self) -> None:
        # Reset loggers cleanly back to console-only so temp handlers never hold file locks
        configure_logging(service_name="api", log_to_file=False)

    def test_01_rotating_file_logging_api_worker_and_uvicorn_loggers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_api = configure_logging(
                service_name="api",
                log_dir=tmp_dir,
                log_to_file=True,
                max_bytes=256,
                backup_count=2,
                debug=False,
            )
            self.assertTrue(cfg_api["logFile"].endswith("cyclosence_api.log"))
            self.assertIn("uvicorn.error", cfg_api["uvicornLoggersIncluded"])
            self.assertIn("uvicorn.access", cfg_api["uvicornLoggersIncluded"])

            app_log = logging.getLogger("cyclone_api.phase11_test")
            uv_err = logging.getLogger("uvicorn.error")
            uv_acc = logging.getLogger("uvicorn.access")

            for i in range(12):
                app_log.info("phase11 rotating log line number=%d payload=0123456789abcdef", i)
            uv_err.info("uvicorn.error startup check line verified")
            uv_acc.info('127.0.0.1 - "GET /api/health HTTP/1.1" 200')

            for h in logging.getLogger().handlers:
                h.flush()

            api_log = tmp_dir / "cyclosence_api.log"
            rot_1 = tmp_dir / "cyclosence_api.log.1"
            rot_2 = tmp_dir / "cyclosence_api.log.2"
            self.assertTrue(api_log.exists())
            self.assertTrue(rot_1.exists(), "Expected primary log rotation .1 with maxBytes=256")
            self.assertTrue(rot_2.exists(), "Expected secondary log rotation .2 with backupCount=2")
            self.assertFalse((tmp_dir / "cyclosence_api.log.3").exists(), "backupCount=2 must cap rotated backups")

            combined = "\n".join(p.read_text(encoding="utf-8") for p in (api_log, rot_1, rot_2))
            self.assertIn("uvicorn.error startup check line verified", combined)
            self.assertIn('GET /api/health HTTP/1.1', combined)

            # Separate worker log file verification
            cfg_worker = configure_logging(
                service_name="worker",
                log_dir=tmp_dir,
                log_to_file=True,
                max_bytes=256,
                backup_count=2,
            )
            self.assertTrue(cfg_worker["logFile"].endswith("cyclosence_worker.log"))
            logging.getLogger("cyclone_api.worker_test").info("worker isolated log line verified")
            for h in logging.getLogger().handlers:
                h.flush()
            self.assertTrue((tmp_dir / "cyclosence_worker.log").exists())

            # LOG_TO_FILE=false creates no new files
            no_file_dir = tmp_dir / "disabled_logs"
            cfg_off = configure_logging(service_name="api", log_dir=no_file_dir, log_to_file=False)
            self.assertIsNone(cfg_off["logFile"])
            self.assertFalse(no_file_dir.exists())

    def test_02_schema_v4_migration_creates_backup_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy_v3.db"
            # Seed a legacy v3 schema DB cleanly without worker_heartbeat
            con = sqlite3.connect(str(db_path))
            with con:
                con.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
                con.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (3, '2026-12-16T00:00:00+00:00')")
                con.execute(
                    """
                    CREATE TABLE cyclones (
                        canonical_id TEXT PRIMARY KEY,
                        original_id TEXT,
                        name TEXT NOT NULL,
                        basin TEXT NOT NULL,
                        status TEXT NOT NULL,
                        agency TEXT,
                        classification_tier TEXT NOT NULL DEFAULT 'tropical_storm_or_cyclone',
                        is_disturbance INTEGER NOT NULL DEFAULT 0,
                        is_supplementary INTEGER NOT NULL DEFAULT 0,
                        latitude REAL NOT NULL,
                        longitude REAL NOT NULL,
                        wind_speed REAL,
                        wind_averaging_period TEXT NOT NULL DEFAULT '1min',
                        wind_speed_1min_kmh REAL,
                        pressure REAL,
                        movement_direction TEXT,
                        movement_speed_kmh REAL,
                        category TEXT,
                        source TEXT NOT NULL,
                        classification_source TEXT,
                        observation_time TEXT NOT NULL,
                        advisory_issue_time TEXT,
                        last_updated TEXT NOT NULL,
                        freshness_status TEXT,
                        first_seen_at TEXT NOT NULL,
                        retrieved_at TEXT NOT NULL,
                        normalized_category TEXT,
                        normalized_category_label TEXT,
                        original_wind_value REAL,
                        original_wind_unit TEXT,
                        wind_normalization_method TEXT
                    )
                    """
                )
                con.execute(
                    """
                    INSERT INTO cyclones (canonical_id, name, basin, status, latitude, longitude, source, observation_time, last_updated, first_seen_at, retrieved_at)
                    VALUES ('SH052027', 'Bertrand', 'South Indian Ocean', 'Active', -20.4, 67.7, 'JTWC', '2026-12-16T00:00:00+00:00', '2026-12-16T00:00:00+00:00', '2026-12-16T00:00:00+00:00', '2026-12-16T00:00:00+00:00')
                    """
                )
                con.execute("CREATE TABLE observed_track_fixes (id INTEGER PRIMARY KEY AUTOINCREMENT, canonical_id TEXT NOT NULL, observation_time TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL)")
            con.close()

            store = SQLiteTrackStore(db_path=db_path)
            store.initialize_sync()

            backups = list((Path(tmp) / "backups").glob("cyclosence_tracks_*.db"))
            self.assertEqual(len(backups), 1, "Expected automatic pre-migration Online Backup before v3->v4 upgrade")

            chk = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                self.assertEqual(chk.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                max_ver = chk.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
                self.assertEqual(max_ver, SCHEMA_VERSION)
                hb_exists = chk.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_heartbeat'").fetchone()
                self.assertIsNotNone(hb_exists)
                row = chk.execute("SELECT name FROM cyclones WHERE canonical_id = 'SH052027'").fetchone()
                self.assertEqual(row[0], "Bertrand")
            finally:
                chk.close()

    def test_03_heartbeat_core_poll_age_grace_and_health_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "phase11_health.db"
            store = SQLiteTrackStore(db_path=db_path)
            store.initialize_sync()

            now = datetime.now(timezone.utc).replace(microsecond=0)
            fresh_ts = (now - timedelta(seconds=60)).isoformat()
            old_ts = (now - timedelta(seconds=2600)).isoformat()  # > 2100s threshold
            grace_start = (now - timedelta(seconds=20)).isoformat()  # within 90s startup grace
            past_grace_start = (now - timedelta(seconds=180)).isoformat()
            dead_hb = (now - timedelta(seconds=300)).isoformat()

            # 1. During 90s startup grace window with alive worker & zero polls -> LIVE (no false STALE at boot)
            store.upsert_worker_heartbeat_sync(
                worker_name="cyclosence_poller",
                pid=9999,
                started_at=grace_start,
                heartbeat_at=(now - timedelta(seconds=5)).isoformat(),
                status="running",
            )
            st_grace = store.get_storage_status_sync()
            self.assertTrue(st_grace["worker_alive"])
            self.assertTrue(st_grace["in_startup_grace"])
            self.assertEqual(st_grace["cyclone_feed_health"], "LIVE")

            # 2. Supplementary GDACS fresh while Core (NHC/JTWC) missing & past grace -> MUST be STALE
            store.upsert_worker_heartbeat_sync(
                worker_name="cyclosence_poller",
                pid=9999,
                started_at=past_grace_start,
                heartbeat_at=(now - timedelta(seconds=5)).isoformat(),
                status="running",
            )
            store.record_provider_poll_sync(
                ProviderStatus(provider="GDACS (Supplementary)", status="operational_warnings", retrieved_at=fresh_ts),
                attempted_at=fresh_ts,
                succeeded=True,
            )
            st_supp_only = store.get_storage_status_sync()
            self.assertEqual(st_supp_only["cyclone_feed_health"], "STALE")
            self.assertIsNone(st_supp_only["last_successful_poll_at"])

            # 3. Core NOAA NHC fresh + Supplementary stale -> LIVE (feedHealth driven by 4 core agencies)
            store.record_provider_poll_sync(
                ProviderStatus(provider="GDACS (Supplementary)", status="unavailable", retrieved_at=fresh_ts),
                attempted_at=fresh_ts,
                succeeded=False,
                error_msg="supp timeout",
            )
            con = sqlite3.connect(str(db_path))
            with con:
                con.execute("UPDATE provider_poll_state SET last_success_at = ? WHERE provider = 'GDACS (Supplementary)'", (old_ts,))
            con.close()

            store.record_provider_poll_sync(
                ProviderStatus(provider="NOAA NHC", status="operational_no_storms", retrieved_at=fresh_ts),
                attempted_at=fresh_ts,
                succeeded=True,
            )
            st_live = store.get_storage_status_sync()
            self.assertEqual(st_live["cyclone_feed_health"], "LIVE")
            self.assertIsNotNone(st_live["poll_age_seconds"])
            self.assertLessEqual(st_live["poll_age_seconds"], 120)

            with patch("app.api.routes.health.track_store", store), \
                 patch("app.api.routes.cyclone.track_store", store), \
                 patch("app.services.polling_scheduler.settings.polling_enabled", False), \
                 patch("app.api.routes.health.weather_service.get_runtime_health", return_value="not_monitored"), \
                 patch("app.api.routes.health._derive_camera_health", return_value="not_monitored"):
                with TestClient(app) as client:
                    rh_live = client.get("/api/health").json()
                    self.assertEqual(rh_live["status"], "ok")
                    self.assertTrue(rh_live["worker_alive"])
                    self.assertEqual(rh_live["cyclone_feed_health"], "LIVE")
                    self.assertEqual(rh_live["cyclone_service_status"], "available")
                    self.assertEqual(rh_live["weather_service_status"], "not_monitored")
                    self.assertEqual(rh_live["camera_service_status"], "not_monitored")

                    # 4. Backdate core NHC poll past CORE_POLL_STALE_SECONDS (2600s > 2100s) -> STALE
                    con = sqlite3.connect(str(db_path))
                    with con:
                        con.execute("UPDATE provider_poll_state SET last_success_at = ? WHERE provider = 'NOAA NHC'", (old_ts,))
                    con.close()

                    rh_stale_poll = client.get("/api/health").json()
                    self.assertTrue(rh_stale_poll["worker_alive"])
                    self.assertEqual(rh_stale_poll["cyclone_feed_health"], "STALE")
                    self.assertEqual(rh_stale_poll["cyclone_service_status"], "stale")
                    self.assertGreaterEqual(rh_stale_poll["poll_age_seconds"], 2500)

                    # 5. Backdate worker_heartbeat past 120s even with fresh NHC -> worker_alive=False & STALE
                    con = sqlite3.connect(str(db_path))
                    with con:
                        con.execute("UPDATE provider_poll_state SET last_success_at = ? WHERE provider = 'NOAA NHC'", (fresh_ts,))
                        con.execute("UPDATE worker_heartbeat SET last_heartbeat_at = ? WHERE worker_name = 'cyclosence_poller'", (dead_hb,))
                    con.close()

                    rh_dead_hb = client.get("/api/health").json()
                    self.assertFalse(rh_dead_hb["worker_alive"])
                    self.assertEqual(rh_dead_hb["cyclone_feed_health"], "STALE")
                    self.assertEqual(rh_dead_hb["cyclone_service_status"], "stale")

                    rs = client.get("/api/cyclone/storage/status").json()
                    self.assertFalse(rs["worker_alive"])
                    self.assertFalse(rs["scheduler"]["running"])
                    self.assertEqual(rs["scheduler"]["feedHealth"], "STALE")
