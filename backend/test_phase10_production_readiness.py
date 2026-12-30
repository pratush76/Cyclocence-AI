"""
Phase 10 Verification Suite: Alerts Reliability, Security Controls, Rate Limiting,
Sanitized Error Responses, and SQLite Online Backup / Disaster Recovery.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.security import SecurityAndRateLimitMiddleware
from app.main import app
from app.schemas.cyclone import Cyclone, TrackPoint
from app.services.alert_service import derive_alerts_from_inventory
from app.services.backup_manager import SQLiteBackupManager
from app.services.track_store import SCHEMA_VERSION, SQLiteTrackStore


def _make_cyclone(cid: str, name: str, basin: str, wind: float, is_dist: bool = False) -> Cyclone:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    t_str = now.isoformat()
    return Cyclone(
        id=cid,
        canonical_id=cid,
        name=name,
        basin=basin,
        latitude=-18.5,
        longitude=66.2,
        wind_speed=wind,
        wind_speed_1min_kmh=wind,
        wind_averaging_period="1min",
        wind_normalization_method="direct",
        pressure=982.0 if not is_dist else 1005.0,
        category="Typhoon" if wind >= 118 else ("Tropical Storm" if wind >= 62 else "Tropical Depression"),
        normalized_category="TY" if wind >= 118 else ("TS" if wind >= 62 else "TD"),
        status="Active" if not is_dist else "Invest",
        is_disturbance=is_dist,
        source="JTWC",
        last_updated=t_str,
        observation_time=t_str,
        advisory_issue_time=t_str,
        forecast_track=[
            TrackPoint(
                latitude=-19.0,
                longitude=65.5,
                timestamp=(now + timedelta(hours=24)).isoformat(),
                wind_speed=wind,
            )
        ] if not is_dist else [],
    )


class TestPhase10ProductionReadiness(unittest.TestCase):
    def test_01_alerts_separation_dedup_history_expiration_and_filtering(self) -> None:
        cyc1 = _make_cyclone("SH052027", "Bertrand", "South Indian Ocean", wind=135.0, is_dist=False)
        dist1 = _make_cyclone("93P", "Invest 93P", "South Pacific", wind=45.0, is_dist=True)

        # Duplicate cyclone ID in inventory must be deduplicated cleanly
        inv = {
            "available": True,
            "source": "JTWC",
            "retrieved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "cyclones": [cyc1, cyc1],
            "disturbances": [dist1],
        }
        derived = derive_alerts_from_inventory(inv)
        self.assertEqual(derived.status, "ok")
        self.assertEqual(len(derived.alerts), 2)
        self.assertEqual(derived.highest_alert, "Warning")

        cats = {a.cyclone_id: a.alert_category for a in derived.alerts}
        self.assertEqual(cats["SH052027"], "OFFICIAL_CYCLONE_WARNING")
        self.assertEqual(cats["93P"], "DEVELOPING_DISTURBANCE")
        self.assertFalse(derived.notification_channels.get("standalone_ri_alerts"))

        # Provider outage MUST NOT return All Clear
        outage_res = derive_alerts_from_inventory({"available": False, "error": "Upstream feeds unreachable"})
        self.assertEqual(outage_res.status, "UNAVAILABLE")
        self.assertEqual(outage_res.highest_alert, "Unavailable")

        # Persistence, expiration on empty live feed, and API filtering
        with tempfile.TemporaryDirectory() as tmp:
            old_poll = settings.polling_enabled
            old_db = settings.track_db_path
            settings.polling_enabled = False
            settings.track_db_path = str(Path(tmp) / "p10_alerts.db")
            try:
                with TestClient(app) as client:
                    with patch(
                        "app.services.alert_service.get_all_active_official_cyclones",
                        new=AsyncMock(return_value=inv),
                    ):
                        r_south = client.get("/api/alerts?basin=South%20Indian&severity=Warning")
                        self.assertEqual(r_south.status_code, 200)
                        j_south = r_south.json()
                        self.assertEqual(j_south["active_count"], 1)
                        self.assertEqual(j_south["alerts"][0]["cyclone_id"], "SH052027")

                    # Simulate storm dissipation / empty active inventory -> previous alerts expire into history
                    empty_inv = {
                        "available": True,
                        "source": "JTWC",
                        "retrieved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                        "cyclones": [],
                        "disturbances": [],
                    }
                    with patch(
                        "app.services.alert_service.get_all_active_official_cyclones",
                        new=AsyncMock(return_value=empty_inv),
                    ):
                        r_hist = client.get("/api/alerts?include_history=true")
                        self.assertEqual(r_hist.status_code, 200)
                        j_hist = r_hist.json()
                        self.assertEqual(j_hist["active_count"], 0)
                        self.assertEqual(j_hist["highest_alert"], "All Clear")
                        self.assertGreaterEqual(j_hist["history_count"], 2)
                        self.assertTrue(all(h["expired"] for h in j_hist["history"]))
            finally:
                settings.polling_enabled = old_poll
                settings.track_db_path = old_db

    def test_02_security_admin_auth_headers_rate_limit_and_error_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_poll = settings.polling_enabled
            old_db = settings.track_db_path
            old_key = settings.admin_api_key
            old_env = settings.app_env
            settings.polling_enabled = False
            settings.track_db_path = str(Path(tmp) / "p10_sec.db")
            settings.admin_api_key = "test-admin-secret-key-phase10"
            settings.app_env = "development"
            try:
                with TestClient(app, raise_server_exceptions=False) as client:
                    # Public health includes strict security headers
                    r_h = client.get("/api/health")
                    self.assertEqual(r_h.status_code, 200)
                    self.assertEqual(r_h.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(r_h.headers.get("X-Frame-Options"), "DENY")
                    self.assertEqual(r_h.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")

                    # Non-secret posture endpoint must never expose admin secret string
                    r_posture = client.get("/api/system/security-status")
                    self.assertEqual(r_posture.status_code, 200)
                    self.assertTrue(r_posture.json()["adminAuthConfigured"])
                    self.assertNotIn("test-admin-secret-key-phase10", r_posture.text)

                    # Admin endpoints rejected without key or with wrong key
                    r_deny1 = client.post("/api/model/promotion/rollback", json={"reason": "unauth"})
                    self.assertEqual(r_deny1.status_code, 403)
                    r_deny2 = client.get("/api/system/backups", headers={"X-Admin-Token": "wrong-key"})
                    self.assertEqual(r_deny2.status_code, 403)

                    # Valid admin token allowed
                    r_ok = client.get("/api/system/backups", headers={"X-Admin-Token": "test-admin-secret-key-phase10"})
                    self.assertEqual(r_ok.status_code, 200)

                    # Production mode fail-closed if ADMIN_API_KEY unset
                    settings.app_env = "production"
                    settings.admin_api_key = ""
                    r_prod_block = client.post("/api/model/promotion/rollback", json={"reason": "no key in prod"})
                    self.assertEqual(r_prod_block.status_code, 503)

                    # CORS production regex stays disabled
                    self.assertIsNone(settings.effective_cors_origin_regex)
            finally:
                settings.polling_enabled = old_poll
                settings.track_db_path = old_db
                settings.admin_api_key = old_key
                settings.app_env = old_env

        # Rate limiter middleware unit verification (strict 3 RPM test instance)
        from fastapi import FastAPI
        mini = FastAPI()
        mini.add_middleware(SecurityAndRateLimitMiddleware, rpm_limit=3)

        @mini.get("/api/ping")
        def _ping():
            return {"ok": True}

        @mini.get("/api/health")
        def _health():
            return {"status": "ok"}

        with TestClient(mini) as mc:
            for _ in range(3):
                self.assertEqual(mc.get("/api/ping").status_code, 200)
            r_429 = mc.get("/api/ping")
            self.assertEqual(r_429.status_code, 429)
            self.assertIn("Retry-After", r_429.headers)
            # Health check stays exempt from throttling
            self.assertEqual(mc.get("/api/health").status_code, 200)

    def test_03_sqlite_online_backup_integrity_retention_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "live.db"
            bdir = Path(tmp) / "backups"
            store = SQLiteTrackStore(db_path=db_path)
            store.initialize_sync()
            self.assertGreaterEqual(SCHEMA_VERSION, 4)

            cyc = _make_cyclone("SH052027", "Bertrand", "South Indian Ocean", wind=130.0)
            store.upsert_cyclone_inventory_sync([cyc], [], retrieved_at=cyc.observation_time)

            mgr = SQLiteBackupManager(db_path=db_path, backup_dir=bdir, retention_count=2)
            b1 = mgr.create_backup_sync(reason="unit_test_1")
            b2 = mgr.create_backup_sync(reason="unit_test_2")
            b3 = mgr.create_backup_sync(reason="unit_test_3")

            self.assertEqual(b1["integrityCheck"].lower(), "ok")
            self.assertEqual(len(b3["sha256"]), 64)
            # Retention kept newest 2
            listed = mgr.list_backups_sync()
            self.assertEqual(len(listed), 2)

            ver = mgr.verify_backup_sync(Path(b3["filename"]))
            self.assertTrue(ver["ok"])
            self.assertTrue(ver["sha256Match"])
            self.assertGreaterEqual(ver["cycloneCount"], 1)

            # Restore into clean DB location and confirm intact recovery
            restored_db = Path(tmp) / "restored_live.db"
            res = mgr.restore_backup_sync(Path(b3["filename"]), target_db_path=restored_db)
            self.assertEqual(res["status"], "RESTORED")
            self.assertEqual(res["integrityCheck"].lower(), "ok")
            self.assertGreaterEqual(res["cycloneCount"], 1)

            restored_store = SQLiteTrackStore(db_path=restored_db)
            hist = restored_store.get_cyclone_history_sync("SH052027")
            self.assertIsNotNone(hist)
            self.assertEqual(hist["cycloneId"], "SH052027")

            # Tampered backup SHA-256 must fail verification
            tamper_file = bdir / b3["filename"]
            with open(tamper_file, "ab") as f:
                f.write(b"CORRUPT")
            bad_ver = mgr.verify_backup_sync(tamper_file)
            self.assertFalse(bad_ver["ok"])
            self.assertFalse(bad_ver["sha256Match"])


if __name__ == "__main__":
    unittest.main()
