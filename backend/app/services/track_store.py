"""
SQLite WAL Persistent Cyclone Track Repository (Phase 6.2).

Stores:
- Canonical cyclone identities and cross-provider aliases
- Historical observed track fixes (strictly separated from forecasts)
- Official agency forecast snapshots (keyed by advisory_issue_time & valid_time)
- Provider polling status & last attempt/success timestamps
- Resumable/idempotent historical backfill audit records

Uses Python stdlib sqlite3 in WAL mode with asyncio.to_thread and a threading RLock
so FastAPI's async event loop never blocks while preserving safe concurrent writes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import socket
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.schemas.cyclone import Cyclone, ProviderStatus, TrackPoint

logger = logging.getLogger("cyclone_api.track_store")

SCHEMA_VERSION = 4

CORE_POLL_PROVIDERS: Tuple[str, ...] = (
    "NOAA NHC",
    "US Navy JTWC",
    "IMD RSMC New Delhi",
    "JMA RSMC Tokyo",
)

_INTENSITY_RANK: Dict[str, int] = {
    "TD": 1,
    "TS": 2,
    "STS": 3,
    "TY": 4,
    "STY": 5,
}

_DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cyclones (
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
    """,
    """
    CREATE TABLE IF NOT EXISTS cyclone_aliases (
        alias_id TEXT PRIMARY KEY,
        canonical_id TEXT NOT NULL,
        source_agency TEXT,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (canonical_id) REFERENCES cyclones(canonical_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS observed_track_fixes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_id TEXT NOT NULL,
        observation_time TEXT NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        wind_speed REAL,
        wind_averaging_period TEXT NOT NULL DEFAULT '1min',
        wind_speed_1min_kmh REAL,
        pressure REAL,
        classification TEXT,
        normalized_category TEXT,
        wind_normalization_method TEXT,
        source_agency TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        UNIQUE (canonical_id, observation_time, source_agency),
        FOREIGN KEY (canonical_id) REFERENCES cyclones(canonical_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS official_forecast_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_id TEXT NOT NULL,
        advisory_issue_time TEXT NOT NULL,
        valid_time TEXT NOT NULL,
        lead_hours REAL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        wind_speed REAL,
        wind_averaging_period TEXT NOT NULL DEFAULT '1min',
        wind_speed_1min_kmh REAL,
        pressure REAL,
        classification TEXT,
        normalized_category TEXT,
        wind_normalization_method TEXT,
        source_agency TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        UNIQUE (canonical_id, advisory_issue_time, valid_time, source_agency),
        FOREIGN KEY (canonical_id) REFERENCES cyclones(canonical_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS provider_poll_state (
        provider TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        basins_json TEXT NOT NULL DEFAULT '[]',
        endpoint TEXT,
        last_attempt_at TEXT,
        last_success_at TEXT,
        advisory_issue_time TEXT,
        active_count INTEGER NOT NULL DEFAULT 0,
        disturbance_count INTEGER NOT NULL DEFAULT 0,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        detail TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS backfill_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        canonical_id TEXT,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        status TEXT NOT NULL,
        recovered_fixes INTEGER NOT NULL DEFAULT 0,
        detail TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cyclone_classification_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_id TEXT NOT NULL,
        observation_time TEXT NOT NULL,
        official_classification TEXT,
        normalized_category TEXT NOT NULL,
        wind_speed REAL,
        wind_averaging_period TEXT NOT NULL DEFAULT '1min',
        wind_speed_1min_kmh REAL,
        wind_normalization_method TEXT,
        classification_source TEXT,
        previous_normalized_category TEXT,
        transition_type TEXT NOT NULL DEFAULT 'OBSERVED',
        recorded_at TEXT NOT NULL,
        UNIQUE (canonical_id, observation_time, classification_source, normalized_category),
        FOREIGN KEY (canonical_id) REFERENCES cyclones(canonical_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shadow_predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cyclone_id TEXT NOT NULL,
        cyclone_name TEXT,
        basin TEXT,
        forecast_origin TEXT NOT NULL,
        horizon TEXT NOT NULL,
        horizon_hours INTEGER NOT NULL,
        valid_time TEXT NOT NULL,
        model_version TEXT NOT NULL,
        schema_version TEXT NOT NULL,
        prod_model_version TEXT,
        prod_lat REAL,
        prod_lon REAL,
        cand_lat REAL NOT NULL,
        cand_lon REAL NOT NULL,
        cand_wind_1min_kmh REAL,
        cand_wind_q10_kmh REAL,
        cand_wind_q90_kmh REAL,
        cand_wind_q10_cal_kmh REAL,
        cand_wind_q90_cal_kmh REAL,
        cand_category TEXT,
        cand_transition TEXT,
        cand_pressure_hpa REAL,
        env_status TEXT NOT NULL,
        env_source TEXT,
        env_missing_count INTEGER NOT NULL DEFAULT 0,
        env_ood_flags_json TEXT NOT NULL DEFAULT '[]',
        obs_provenance TEXT,
        latency_ms REAL,
        created_at TEXT NOT NULL,
        UNIQUE (cyclone_id, forecast_origin, horizon, model_version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS shadow_verifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shadow_prediction_id INTEGER NOT NULL UNIQUE,
        cyclone_id TEXT NOT NULL,
        basin TEXT,
        forecast_origin TEXT NOT NULL,
        horizon TEXT NOT NULL,
        valid_time TEXT NOT NULL,
        obs_timestamp TEXT NOT NULL,
        obs_lat REAL NOT NULL,
        obs_lon REAL NOT NULL,
        obs_wind_1min_kmh REAL,
        obs_pressure_hpa REAL,
        obs_category TEXT,
        prod_track_error_km REAL,
        cand_track_error_km REAL,
        cand_wind_error_kmh REAL,
        cand_pressure_error_hpa REAL,
        cand_category_match INTEGER,
        in_q10_q90 INTEGER,
        in_calibrated_interval INTEGER,
        verified_at TEXT NOT NULL,
        FOREIGN KEY (shadow_prediction_id) REFERENCES shadow_predictions(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS env_distribution_telemetry (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cyclone_id TEXT NOT NULL,
        observation_time TEXT NOT NULL,
        source TEXT NOT NULL,
        spatial_resolution TEXT,
        env_status TEXT NOT NULL,
        missing_count INTEGER NOT NULL DEFAULT 0,
        ood_count INTEGER NOT NULL DEFAULT 0,
        ood_flags_json TEXT NOT NULL DEFAULT '[]',
        snapshot_json TEXT NOT NULL DEFAULT '{}',
        recorded_at TEXT NOT NULL,
        UNIQUE (cyclone_id, observation_time, source)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS alert_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dedup_key TEXT NOT NULL UNIQUE,
        cyclone_id TEXT,
        basin TEXT,
        severity TEXT NOT NULL,
        severity_color TEXT NOT NULL DEFAULT 'orange',
        intensity_code TEXT,
        alert_category TEXT NOT NULL DEFAULT 'OFFICIAL_CYCLONE_WARNING',
        region TEXT NOT NULL,
        message_type TEXT NOT NULL,
        message_text TEXT NOT NULL,
        affected_districts_json TEXT NOT NULL DEFAULT '[]',
        safety_directives_json TEXT NOT NULL DEFAULT '[]',
        source TEXT,
        issue_time TEXT,
        valid_time TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        expired_at TEXT,
        is_active INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_vortex_candidates (
        candidate_id TEXT PRIMARY KEY,
        first_detected_at TEXT NOT NULL,
        last_observed_at TEXT NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        basin TEXT NOT NULL,
        estimated_wind_kmh REAL,
        estimated_pressure_hpa REAL,
        vorticity_850_s1 REAL,
        vertical_wind_shear_kts REAL,
        rh850_pct REAL,
        sst_c REAL,
        precipitation_mm REAL,
        physical_score REAL NOT NULL DEFAULT 0.0,
        ml_probability REAL NOT NULL DEFAULT 0.0,
        detection_confidence REAL NOT NULL DEFAULT 0.0,
        persistence_hours REAL NOT NULL DEFAULT 0.0,
        consecutive_hits INTEGER NOT NULL DEFAULT 1,
        movement_speed_kmh REAL,
        movement_direction_deg REAL,
        lifecycle_status TEXT NOT NULL DEFAULT 'NEW_CANDIDATE',
        matched_official_id TEXT,
        data_sources_json TEXT NOT NULL DEFAULT '[]',
        environmental_evidence_json TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ai_vortex_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        candidate_id TEXT NOT NULL,
        observation_time TEXT NOT NULL,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        mslp_hpa REAL,
        vorticity_850_s1 REAL,
        wind_850_kmh REAL,
        vertical_wind_shear_kts REAL,
        rh850_pct REAL,
        sst_c REAL,
        circulation_closed INTEGER NOT NULL DEFAULT 0,
        physical_score REAL NOT NULL DEFAULT 0.0,
        ml_probability REAL NOT NULL DEFAULT 0.0,
        confidence REAL NOT NULL DEFAULT 0.0,
        source TEXT,
        UNIQUE (candidate_id, observation_time),
        FOREIGN KEY (candidate_id) REFERENCES ai_vortex_candidates(candidate_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_obs_canonical_time ON observed_track_fixes (canonical_id, observation_time)",
    "CREATE INDEX IF NOT EXISTS idx_fcst_canonical_issue ON official_forecast_snapshots (canonical_id, advisory_issue_time, valid_time)",
    "CREATE INDEX IF NOT EXISTS idx_aliases_canonical ON cyclone_aliases (canonical_id)",
    "CREATE INDEX IF NOT EXISTS idx_cyclones_last_updated ON cyclones (last_updated)",
    "CREATE INDEX IF NOT EXISTS idx_class_hist_canonical_time ON cyclone_classification_history (canonical_id, observation_time)",
    "CREATE INDEX IF NOT EXISTS idx_shadow_pred_storm_time ON shadow_predictions (cyclone_id, forecast_origin, horizon)",
    "CREATE INDEX IF NOT EXISTS idx_shadow_pred_valid ON shadow_predictions (valid_time)",
    "CREATE INDEX IF NOT EXISTS idx_shadow_verif_horizon ON shadow_verifications (horizon, basin)",
    "CREATE INDEX IF NOT EXISTS idx_env_dist_time ON env_distribution_telemetry (recorded_at)",
    "CREATE INDEX IF NOT EXISTS idx_alert_history_active_seen ON alert_history (is_active, last_seen_at)",
    "CREATE INDEX IF NOT EXISTS idx_alert_history_basin_sev ON alert_history (basin, severity)",
    "CREATE INDEX IF NOT EXISTS idx_ai_vortex_status ON ai_vortex_candidates (lifecycle_status, last_observed_at)",
    "CREATE INDEX IF NOT EXISTS idx_ai_vortex_obs_cand ON ai_vortex_observations (candidate_id, observation_time)",
    """
    CREATE TABLE IF NOT EXISTS worker_heartbeat (
        worker_name TEXT PRIMARY KEY,
        pid INTEGER NOT NULL,
        host TEXT,
        started_at TEXT NOT NULL,
        last_heartbeat_at TEXT NOT NULL,
        status TEXT NOT NULL,
        active_jobs_json TEXT NOT NULL DEFAULT '{}',
        poll_cycle_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """,
]


def _normalize_iso_utc(ts_str: Optional[str]) -> Optional[str]:
    """Normalize valid timestamp strings to canonical ISO UTC format; returns None if invalid."""
    if not ts_str or not isinstance(ts_str, str):
        return None
    s = ts_str.strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.replace(microsecond=0).isoformat()
    except ValueError:
        return None


def _parse_dt_utc(ts_str: Optional[str]) -> Optional[datetime]:
    iso = _normalize_iso_utc(ts_str)
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None


def _valid_lat_lon(lat: Any, lon: Any) -> bool:
    try:
        fla, flo = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return -90.0 <= fla <= 90.0 and -180.0 <= flo <= 180.0


def _derive_aliases(cyc: Cyclone) -> List[str]:
    """Build safe cross-agency alias identifiers for historical lookup compatibility."""
    aliases: List[str] = []
    cid = (cyc.canonical_id or cyc.id or "").strip().upper()
    for candidate in (cid, cyc.id, cyc.original_id):
        if candidate and str(candidate).strip().upper() not in aliases:
            aliases.append(str(candidate).strip().upper())
    # Southern Hemisphere season-year alias (e.g. SH052027 <-> SH052026)
    m = re.match(r"^(SH)([0-9]{2})(20[0-9]{2})$", cid)
    if m:
        p, num, yr = m.groups()
        for alt in (f"{p}{num}{int(yr) - 1}", f"{p}{num}{int(yr) + 1}"):
            if alt not in aliases:
                aliases.append(alt)
    if cyc.name:
        nm = cyc.name.strip().upper()
        if nm and nm not in aliases:
            aliases.append(nm)
    return aliases


class SQLiteTrackStore:
    """Thread-safe SQLite WAL repository for persistent cyclone telemetry & tracks."""

    def __init__(self, db_path: Optional[Path] = None):
        self._explicit_db_path = Path(db_path) if db_path else None
        self._write_lock = threading.RLock()
        self._initialized_path: Optional[Path] = None

    @property
    def db_path(self) -> Path:
        return self._explicit_db_path or settings.resolved_track_db_path

    def _connect(self) -> sqlite3.Connection:
        db_file = self.db_path
        db_file.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_file), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _migrate_schema_v2_sync(self, conn: sqlite3.Connection) -> None:
        """Safely add Phase 7.5 intensity & classification columns to existing v1 SQLite databases."""
        existing_cyclone_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(cyclones)").fetchall()
        }
        cyclone_additions = [
            ("normalized_category", "TEXT"),
            ("normalized_category_label", "TEXT"),
            ("original_wind_value", "REAL"),
            ("original_wind_unit", "TEXT"),
            ("wind_normalization_method", "TEXT"),
            ("classification_source", "TEXT"),
        ]
        for col, ctype in cyclone_additions:
            if col not in existing_cyclone_cols:
                conn.execute(f"ALTER TABLE cyclones ADD COLUMN {col} {ctype}")

        existing_obs_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(observed_track_fixes)").fetchall()
        }
        for col, ctype in (("normalized_category", "TEXT"), ("wind_normalization_method", "TEXT")):
            if col not in existing_obs_cols:
                conn.execute(f"ALTER TABLE observed_track_fixes ADD COLUMN {col} {ctype}")

    def _backup_before_migration_if_needed_sync(self, target: Path) -> None:
        """Take a verified SQLite Online Backup snapshot before upgrading an existing <v4 database."""
        if not target.exists() or target.stat().st_size == 0:
            return
        chk = sqlite3.connect(f"file:{target}?mode=ro", uri=True, timeout=15.0)
        try:
            has_sm = chk.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if not has_sm:
                return
            row = chk.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            cur_ver = int(row[0]) if row and row[0] is not None else 0
            has_hb = chk.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_heartbeat'"
            ).fetchone()
            if cur_ver >= SCHEMA_VERSION and has_hb is not None:
                return
        finally:
            chk.close()

        from app.services.backup_manager import SQLiteBackupManager

        # Use configured backup_dir for the primary DB, and target-local backups dir for test DBs
        is_primary = target.resolve() == settings.resolved_track_db_path
        bdir = settings.resolved_backup_dir if is_primary else (target.parent / "backups")
        mgr = SQLiteBackupManager(db_path=target, backup_dir=bdir)
        meta = mgr.create_backup_sync(reason=f"pre_schema_v{SCHEMA_VERSION}_migration")
        logger.info(
            "Created pre-migration SQLite backup %s (%s bytes, sha256=%s)",
            meta.get("filename"),
            meta.get("bytes"),
            meta.get("sha256"),
        )

    def initialize_sync(self) -> None:
        """Create schema & record initial or upgraded migration idempotently."""
        with self._write_lock:
            target = self.db_path
            if self._initialized_path == target and target.exists():
                return
            self._backup_before_migration_if_needed_sync(target)
            conn = self._connect()
            try:
                with conn:
                    for stmt in _DDL_STATEMENTS:
                        conn.execute(stmt)
                    self._migrate_schema_v2_sync(conn)
                    row = conn.execute(
                        "SELECT version FROM schema_migrations WHERE version = ?",
                        (SCHEMA_VERSION,),
                    ).fetchone()
                    if row is None:
                        conn.execute(
                            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                            (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat()),
                        )
                self._initialized_path = target
                logger.info("SQLiteTrackStore initialized at %s (WAL mode, schema v%d)", target, SCHEMA_VERSION)
            finally:
                conn.close()

    async def initialize(self) -> None:
        await asyncio.to_thread(self.initialize_sync)

    def _upsert_cyclone_sync(self, conn: sqlite3.Connection, cyc: Cyclone, retrieved_at: str) -> Tuple[int, int]:
        """Upsert one Cyclone, its aliases, observed fixes, and official forecast snapshot inside a transaction."""
        cid = (cyc.canonical_id or cyc.id).strip().upper()
        obs_iso = _normalize_iso_utc(cyc.observation_time or cyc.last_updated) or _normalize_iso_utc(retrieved_at)
        issue_iso = _normalize_iso_utc(cyc.advisory_issue_time) or obs_iso
        last_upd_iso = _normalize_iso_utc(cyc.last_updated) or obs_iso
        ret_iso = _normalize_iso_utc(retrieved_at) or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        agency = (cyc.agency or cyc.source or "Official Warning Center").strip()
        period = (cyc.wind_averaging_period or "1min").strip()

        if not _valid_lat_lon(cyc.latitude, cyc.longitude):
            return 0, 0

        existing = conn.execute(
            "SELECT observation_time, first_seen_at FROM cyclones WHERE canonical_id = ?",
            (cid,),
        ).fetchone()
        first_seen = existing["first_seen_at"] if existing else ret_iso

        # Only advance headline position when incoming observation is at least as recent as stored observation
        should_update_head = True
        if existing is not None:
            old_dt = _parse_dt_utc(existing["observation_time"])
            new_dt = _parse_dt_utc(obs_iso)
            if old_dt and new_dt and new_dt < old_dt:
                should_update_head = False

        if should_update_head:
            conn.execute(
                """
                INSERT INTO cyclones (
                    canonical_id, original_id, name, basin, status, agency,
                    classification_tier, is_disturbance, is_supplementary,
                    latitude, longitude, wind_speed, wind_averaging_period, wind_speed_1min_kmh,
                    original_wind_value, original_wind_unit, wind_normalization_method,
                    normalized_category, normalized_category_label, classification_source,
                    pressure, movement_direction, movement_speed_kmh, category, source,
                    observation_time, advisory_issue_time, last_updated, freshness_status,
                    first_seen_at, retrieved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id) DO UPDATE SET
                    original_id = COALESCE(excluded.original_id, cyclones.original_id),
                    name = excluded.name,
                    basin = excluded.basin,
                    status = excluded.status,
                    agency = COALESCE(excluded.agency, cyclones.agency),
                    classification_tier = excluded.classification_tier,
                    is_disturbance = excluded.is_disturbance,
                    is_supplementary = excluded.is_supplementary,
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    wind_speed = COALESCE(excluded.wind_speed, cyclones.wind_speed),
                    wind_averaging_period = excluded.wind_averaging_period,
                    wind_speed_1min_kmh = COALESCE(excluded.wind_speed_1min_kmh, cyclones.wind_speed_1min_kmh),
                    original_wind_value = COALESCE(excluded.original_wind_value, cyclones.original_wind_value),
                    original_wind_unit = COALESCE(excluded.original_wind_unit, cyclones.original_wind_unit),
                    wind_normalization_method = COALESCE(excluded.wind_normalization_method, cyclones.wind_normalization_method),
                    normalized_category = COALESCE(excluded.normalized_category, cyclones.normalized_category),
                    normalized_category_label = COALESCE(excluded.normalized_category_label, cyclones.normalized_category_label),
                    classification_source = COALESCE(excluded.classification_source, cyclones.classification_source),
                    pressure = COALESCE(excluded.pressure, cyclones.pressure),
                    movement_direction = COALESCE(excluded.movement_direction, cyclones.movement_direction),
                    movement_speed_kmh = COALESCE(excluded.movement_speed_kmh, cyclones.movement_speed_kmh),
                    category = COALESCE(excluded.category, cyclones.category),
                    source = excluded.source,
                    observation_time = excluded.observation_time,
                    advisory_issue_time = COALESCE(excluded.advisory_issue_time, cyclones.advisory_issue_time),
                    last_updated = excluded.last_updated,
                    freshness_status = excluded.freshness_status,
                    retrieved_at = excluded.retrieved_at
                """,
                (
                    cid,
                    cyc.original_id,
                    cyc.name,
                    cyc.basin,
                    cyc.status,
                    agency,
                    cyc.classification_tier,
                    1 if cyc.is_disturbance else 0,
                    1 if cyc.is_supplementary else 0,
                    float(cyc.latitude),
                    float(cyc.longitude),
                    float(cyc.wind_speed) if cyc.wind_speed is not None else None,
                    period,
                    float(cyc.wind_speed_1min_kmh) if cyc.wind_speed_1min_kmh is not None else None,
                    float(cyc.original_wind_value) if cyc.original_wind_value is not None else None,
                    cyc.original_wind_unit,
                    cyc.wind_normalization_method,
                    cyc.normalized_category,
                    cyc.normalized_category_label,
                    cyc.classification_source or agency,
                    float(cyc.pressure) if cyc.pressure is not None else None,
                    cyc.movement_direction,
                    float(cyc.movement_speed_kmh) if cyc.movement_speed_kmh is not None else None,
                    cyc.category,
                    cyc.source,
                    obs_iso,
                    issue_iso,
                    last_upd_iso,
                    cyc.freshness_status,
                    first_seen,
                    ret_iso,
                ),
            )

        for alias in _derive_aliases(cyc):
            conn.execute(
                """
                INSERT INTO cyclone_aliases (alias_id, canonical_id, source_agency, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(alias_id) DO UPDATE SET
                    canonical_id = excluded.canonical_id,
                    source_agency = excluded.source_agency,
                    updated_at = excluded.updated_at
                """,
                (alias, cid, agency, ret_iso),
            )

        # Upsert observed fixes (strictly <= headline observation_time when headline exists)
        obs_dt_limit = _parse_dt_utc(obs_iso)
        obs_candidates: List[TrackPoint] = list(cyc.past_track or [])
        if not obs_candidates:
            obs_candidates = [
                TrackPoint(
                    latitude=float(cyc.latitude),
                    longitude=float(cyc.longitude),
                    timestamp=obs_iso,
                    wind_speed=cyc.wind_speed,
                    pressure=cyc.pressure,
                    classification=cyc.category,
                )
            ]

        from app.services.official_sources import classify_cyclone_intensity

        obs_saved = 0
        for pt in sorted(obs_candidates, key=lambda item: _normalize_iso_utc(item.timestamp) or ""):
            if not _valid_lat_lon(pt.latitude, pt.longitude):
                continue
            pt_iso = _normalize_iso_utc(pt.timestamp)
            if not pt_iso:
                continue
            pt_dt = _parse_dt_utc(pt_iso)
            if obs_dt_limit and pt_dt and pt_dt > obs_dt_limit + timedelta(minutes=15):
                # Reject accidental future coordinates from entering observed_track_fixes
                continue

            cinfo = classify_cyclone_intensity(
                wind_speed_kmh=pt.wind_speed,
                averaging_period=period,
                agency_classification=pt.classification or cyc.category,
                classification_source=cyc.classification_source or agency,
            )
            pt_wind_1min = cinfo["wind_speed_1min_kmh"]
            pt_norm_cat = pt.normalized_category or cinfo["normalized_category"]
            pt_method = cinfo["wind_normalization_method"]
            conn.execute(
                """
                INSERT INTO observed_track_fixes (
                    canonical_id, observation_time, latitude, longitude,
                    wind_speed, wind_averaging_period, wind_speed_1min_kmh,
                    pressure, classification, normalized_category, wind_normalization_method,
                    source_agency, retrieved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id, observation_time, source_agency) DO UPDATE SET
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    wind_speed = COALESCE(excluded.wind_speed, observed_track_fixes.wind_speed),
                    wind_speed_1min_kmh = COALESCE(excluded.wind_speed_1min_kmh, observed_track_fixes.wind_speed_1min_kmh),
                    pressure = COALESCE(excluded.pressure, observed_track_fixes.pressure),
                    classification = COALESCE(excluded.classification, observed_track_fixes.classification),
                    normalized_category = COALESCE(excluded.normalized_category, observed_track_fixes.normalized_category),
                    wind_normalization_method = COALESCE(excluded.wind_normalization_method, observed_track_fixes.wind_normalization_method),
                    retrieved_at = excluded.retrieved_at
                """,
                (
                    cid,
                    pt_iso,
                    float(pt.latitude),
                    float(pt.longitude),
                    float(pt.wind_speed) if pt.wind_speed is not None else None,
                    period,
                    pt_wind_1min,
                    float(pt.pressure) if pt.pressure is not None else None,
                    pt.classification,
                    pt_norm_cat,
                    pt_method,
                    agency,
                    ret_iso,
                ),
            )
            obs_saved += 1

            # Append chronological intensity classification history when intensity tier is known and changed (or initial)
            if pt_norm_cat and pt_norm_cat != "UNKNOWN":
                prev_hist = conn.execute(
                    """
                    SELECT normalized_category, observation_time
                    FROM cyclone_classification_history
                    WHERE canonical_id = ? AND observation_time <= ?
                    ORDER BY observation_time DESC, id DESC
                    LIMIT 1
                    """,
                    (cid, pt_iso),
                ).fetchone()
                prev_cat = prev_hist["normalized_category"] if prev_hist else None
                if prev_hist is None or prev_cat != pt_norm_cat:
                    if prev_cat is None:
                        t_type = "INITIAL"
                    else:
                        new_r = _INTENSITY_RANK.get(pt_norm_cat, 0)
                        old_r = _INTENSITY_RANK.get(prev_cat, 0)
                        t_type = "INTENSIFIED" if new_r > old_r else ("WEAKENED" if new_r < old_r else "RECLASSIFIED")
                    conn.execute(
                        """
                        INSERT INTO cyclone_classification_history (
                            canonical_id, observation_time, official_classification, normalized_category,
                            wind_speed, wind_averaging_period, wind_speed_1min_kmh, wind_normalization_method,
                            classification_source, previous_normalized_category, transition_type, recorded_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(canonical_id, observation_time, classification_source, normalized_category) DO NOTHING
                        """,
                        (
                            cid,
                            pt_iso,
                            pt.classification or cyc.category,
                            pt_norm_cat,
                            float(pt.wind_speed) if pt.wind_speed is not None else None,
                            period,
                            pt_wind_1min,
                            pt_method,
                            cyc.classification_source or agency,
                            prev_cat,
                            t_type,
                            ret_iso,
                        ),
                    )

        # Upsert official forecast fixes separately (strictly > obs_dt_limit)
        fcst_saved = 0
        issue_dt = _parse_dt_utc(issue_iso) or obs_dt_limit
        for pt in (cyc.forecast_track or []):
            if not _valid_lat_lon(pt.latitude, pt.longitude):
                continue
            v_iso = _normalize_iso_utc(pt.timestamp)
            v_dt = _parse_dt_utc(v_iso)
            if not v_iso or not v_dt:
                continue
            if obs_dt_limit and v_dt <= obs_dt_limit:
                continue
            lead_hrs = round((v_dt - issue_dt).total_seconds() / 3600.0, 1) if issue_dt else None
            pt_wind_1min = (
                round(float(pt.wind_speed) / 0.88, 1)
                if pt.wind_speed is not None and period == "10min"
                else (
                    round(float(pt.wind_speed) / 0.93, 1)
                    if pt.wind_speed is not None and period == "3min"
                    else (float(pt.wind_speed) if pt.wind_speed is not None else None)
                )
            )
            conn.execute(
                """
                INSERT INTO official_forecast_snapshots (
                    canonical_id, advisory_issue_time, valid_time, lead_hours,
                    latitude, longitude, wind_speed, wind_averaging_period, wind_speed_1min_kmh,
                    pressure, classification, source_agency, retrieved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_id, advisory_issue_time, valid_time, source_agency) DO UPDATE SET
                    lead_hours = COALESCE(excluded.lead_hours, official_forecast_snapshots.lead_hours),
                    latitude = excluded.latitude,
                    longitude = excluded.longitude,
                    wind_speed = COALESCE(excluded.wind_speed, official_forecast_snapshots.wind_speed),
                    wind_speed_1min_kmh = COALESCE(excluded.wind_speed_1min_kmh, official_forecast_snapshots.wind_speed_1min_kmh),
                    pressure = COALESCE(excluded.pressure, official_forecast_snapshots.pressure),
                    classification = COALESCE(excluded.classification, official_forecast_snapshots.classification),
                    retrieved_at = excluded.retrieved_at
                """,
                (
                    cid,
                    issue_iso,
                    v_iso,
                    lead_hrs,
                    float(pt.latitude),
                    float(pt.longitude),
                    float(pt.wind_speed) if pt.wind_speed is not None else None,
                    period,
                    pt_wind_1min,
                    float(pt.pressure) if pt.pressure is not None else None,
                    pt.classification,
                    agency,
                    ret_iso,
                ),
            )
            fcst_saved += 1

        return obs_saved, fcst_saved

    def upsert_cyclone_inventory_sync(
        self,
        cyclones: List[Cyclone],
        disturbances: Optional[List[Cyclone]] = None,
        retrieved_at: Optional[str] = None,
    ) -> Dict[str, int]:
        """Persist active cyclones, disturbances, tracks, and forecasts atomically."""
        self.initialize_sync()
        ret_iso = retrieved_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        obs_total = 0
        fcst_total = 0
        storms_saved = 0

        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    for cyc in [*(cyclones or []), *(disturbances or [])]:
                        o_cnt, f_cnt = self._upsert_cyclone_sync(conn, cyc, ret_iso)
                        obs_total += o_cnt
                        fcst_total += f_cnt
                        storms_saved += 1
            finally:
                conn.close()

        return {"storms_saved": storms_saved, "observed_fixes_upserted": obs_total, "forecast_fixes_upserted": fcst_total}

    async def upsert_cyclone_inventory(
        self,
        cyclones: List[Cyclone],
        disturbances: Optional[List[Cyclone]] = None,
        retrieved_at: Optional[str] = None,
    ) -> Dict[str, int]:
        return await asyncio.to_thread(self.upsert_cyclone_inventory_sync, cyclones, disturbances, retrieved_at)

    def expire_provider_disturbances_sync(
        self,
        agency: str,
        active_canonical_ids: List[str],
        observed_at: Optional[str] = None,
    ) -> int:
        """
        Mark stale/dissipated disturbances belonging ONLY to `agency` as status='Dissipated'
        when `agency` returned an operational feed without them (preserving all historical rows).
        Never removes another provider's cyclones or disturbances.
        """
        self.initialize_sync()
        now_iso = _normalize_iso_utc(observed_at) or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        keep = [cid.strip().upper() for cid in (active_canonical_ids or []) if cid and cid.strip()]
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    if keep:
                        placeholders = ",".join("?" for _ in keep)
                        cur = conn.execute(
                            f"""
                            UPDATE cyclones
                            SET status = 'Dissipated', last_updated = COALESCE(last_updated, ?)
                            WHERE is_disturbance = 1
                              AND agency = ?
                              AND status != 'Dissipated'
                              AND UPPER(canonical_id) NOT IN ({placeholders})
                            """,
                            [now_iso, agency, *keep],
                        )
                    else:
                        cur = conn.execute(
                            """
                            UPDATE cyclones
                            SET status = 'Dissipated', last_updated = COALESCE(last_updated, ?)
                            WHERE is_disturbance = 1
                              AND agency = ?
                              AND status != 'Dissipated'
                            """,
                            (now_iso, agency),
                        )
                    return int(cur.rowcount or 0)
            finally:
                conn.close()

    async def expire_provider_disturbances(
        self,
        agency: str,
        active_canonical_ids: List[str],
        observed_at: Optional[str] = None,
    ) -> int:
        return await asyncio.to_thread(
            self.expire_provider_disturbances_sync, agency, active_canonical_ids, observed_at
        )

    def _resolve_canonical_id_sync(self, conn: sqlite3.Connection, query_id: str) -> Optional[str]:
        if not query_id:
            return None
        key = query_id.strip().upper()
        row = conn.execute("SELECT canonical_id FROM cyclones WHERE UPPER(canonical_id) = ?", (key,)).fetchone()
        if row:
            return row["canonical_id"]
        arow = conn.execute("SELECT canonical_id FROM cyclone_aliases WHERE UPPER(alias_id) = ?", (key,)).fetchone()
        if arow:
            return arow["canonical_id"]
        return None

    def merge_persisted_past_track_sync(self, cyclones: List[Cyclone]) -> List[Cyclone]:
        """
        Restore stored historical observed fixes (<= headline observation_time) into each live Cyclone's
        past_track chronologically when live feeds only supply partial history after restarts or KMZ timeouts.
        """
        if not cyclones:
            return cyclones
        self.initialize_sync()
        conn = self._connect()
        try:
            for cyc in cyclones:
                cid = self._resolve_canonical_id_sync(conn, cyc.canonical_id or cyc.id)
                if not cid:
                    continue
                head_dt = _parse_dt_utc(cyc.observation_time or cyc.last_updated)
                rows = conn.execute(
                    """
                    SELECT observation_time, latitude, longitude, wind_speed, pressure, classification
                    FROM observed_track_fixes
                    WHERE canonical_id = ?
                    ORDER BY observation_time ASC
                    """,
                    (cid,),
                ).fetchall()
                if not rows:
                    continue

                merged: List[Tuple[datetime, TrackPoint]] = []
                for pt in (cyc.past_track or []):
                    dt = _parse_dt_utc(pt.timestamp)
                    if dt and (head_dt is None or dt <= head_dt + timedelta(minutes=15)):
                        merged.append((dt, pt))

                for r in rows:
                    rdt = _parse_dt_utc(r["observation_time"])
                    if not rdt:
                        continue
                    if head_dt and rdt > head_dt + timedelta(minutes=15):
                        continue
                    # Avoid duplicating points already within 30 minutes
                    if all(abs((rdt - mdt).total_seconds()) > 1800 for mdt, _ in merged):
                        merged.append((
                            rdt,
                            TrackPoint(
                                latitude=float(r["latitude"]),
                                longitude=float(r["longitude"]),
                                timestamp=r["observation_time"],
                                wind_speed=float(r["wind_speed"]) if r["wind_speed"] is not None else None,
                                pressure=float(r["pressure"]) if r["pressure"] is not None else None,
                                classification=r["classification"],
                            ),
                        ))

                merged.sort(key=lambda pair: pair[0])
                cyc.past_track = [pt for _, pt in merged]
        finally:
            conn.close()
        return cyclones

    async def merge_persisted_past_track(self, cyclones: List[Cyclone]) -> List[Cyclone]:
        return await asyncio.to_thread(self.merge_persisted_past_track_sync, cyclones)

    def get_cyclone_history_sync(
        self,
        cyclone_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        limit: int = 500,
        offset: int = 0,
    ) -> Optional[Dict[str, Any]]:
        """Retrieve stored metadata, aliases, and paginated historical observations for a cyclone."""
        self.initialize_sync()
        conn = self._connect()
        try:
            cid = self._resolve_canonical_id_sync(conn, cyclone_id)
            if not cid:
                return None

            storm_row = conn.execute("SELECT * FROM cyclones WHERE canonical_id = ?", (cid,)).fetchone()
            if not storm_row:
                return None

            alias_rows = conn.execute(
                "SELECT alias_id FROM cyclone_aliases WHERE canonical_id = ? ORDER BY alias_id ASC",
                (cid,),
            ).fetchall()

            clauses = ["canonical_id = ?"]
            params: List[Any] = [cid]
            if start_time:
                s_iso = _normalize_iso_utc(start_time)
                if s_iso:
                    clauses.append("observation_time >= ?")
                    params.append(s_iso)
            if end_time:
                e_iso = _normalize_iso_utc(end_time)
                if e_iso:
                    clauses.append("observation_time <= ?")
                    params.append(e_iso)

            where_sql = " AND ".join(clauses)
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM observed_track_fixes WHERE {where_sql}",
                params,
            ).fetchone()
            total_count = int(total_row["cnt"]) if total_row else 0

            fix_rows = conn.execute(
                f"""
                SELECT observation_time, latitude, longitude, wind_speed, wind_averaging_period,
                       wind_speed_1min_kmh, pressure, classification, normalized_category,
                       wind_normalization_method, source_agency, retrieved_at
                FROM observed_track_fixes
                WHERE {where_sql}
                ORDER BY observation_time ASC
                LIMIT ? OFFSET ?
                """,
                [*params, int(limit), int(offset)],
            ).fetchall()

            fixes = [
                {
                    "timestamp": r["observation_time"],
                    "latitude": r["latitude"],
                    "longitude": r["longitude"],
                    "windSpeed": r["wind_speed"],
                    "windAveragingPeriod": r["wind_averaging_period"],
                    "windSpeed1minKmh": r["wind_speed_1min_kmh"],
                    "pressure": r["pressure"],
                    "classification": r["classification"],
                    "normalizedCategory": r["normalized_category"],
                    "windNormalizationMethod": r["wind_normalization_method"],
                    "sourceAgency": r["source_agency"],
                    "retrievedAt": r["retrieved_at"],
                }
                for r in fix_rows
            ]

            hist_rows = conn.execute(
                """
                SELECT observation_time, official_classification, normalized_category,
                       wind_speed, wind_averaging_period, wind_speed_1min_kmh,
                       wind_normalization_method, classification_source,
                       previous_normalized_category, transition_type, recorded_at
                FROM cyclone_classification_history
                WHERE canonical_id = ?
                ORDER BY observation_time ASC, id ASC
                """,
                (cid,),
            ).fetchall()

            intensity_history = [
                {
                    "timestamp": h["observation_time"],
                    "officialClassification": h["official_classification"],
                    "normalizedCategory": h["normalized_category"],
                    "windSpeed": h["wind_speed"],
                    "windAveragingPeriod": h["wind_averaging_period"],
                    "windSpeed1minKmh": h["wind_speed_1min_kmh"],
                    "windNormalizationMethod": h["wind_normalization_method"],
                    "classificationSource": h["classification_source"],
                    "previousCategory": h["previous_normalized_category"],
                    "transitionType": h["transition_type"],
                    "recordedAt": h["recorded_at"],
                }
                for h in hist_rows
            ]

            return {
                "cycloneId": cid,
                "originalId": storm_row["original_id"],
                "name": storm_row["name"],
                "basin": storm_row["basin"],
                "agency": storm_row["agency"],
                "source": storm_row["source"],
                "classificationTier": storm_row["classification_tier"],
                "normalizedCategory": storm_row["normalized_category"],
                "normalizedCategoryLabel": storm_row["normalized_category_label"],
                "windNormalizationMethod": storm_row["wind_normalization_method"],
                "isDisturbance": bool(storm_row["is_disturbance"]),
                "aliases": [r["alias_id"] for r in alias_rows],
                "latestObservationTime": storm_row["observation_time"],
                "advisoryIssueTime": storm_row["advisory_issue_time"],
                "totalFixes": total_count,
                "limit": int(limit),
                "offset": int(offset),
                "fixes": fixes,
                "intensityHistory": intensity_history,
            }
        finally:
            conn.close()

    def get_cyclone_intensity_history_sync(self, cyclone_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve chronological stored intensity classification transitions for a cyclone."""
        hist = self.get_cyclone_history_sync(cyclone_id, limit=1, offset=0)
        if hist is None:
            return None
        return {
            "cycloneId": hist["cycloneId"],
            "name": hist["name"],
            "basin": hist["basin"],
            "normalizedCategory": hist.get("normalizedCategory"),
            "normalizedCategoryLabel": hist.get("normalizedCategoryLabel"),
            "transitions": hist.get("intensityHistory", []),
        }

    async def get_cyclone_intensity_history(self, cyclone_id: str) -> Optional[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_cyclone_intensity_history_sync, cyclone_id)

    async def get_cyclone_history(
        self,
        cyclone_id: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        limit: int = 500,
        offset: int = 0,
    ) -> Optional[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_cyclone_history_sync, cyclone_id, start_time, end_time, limit, offset)

    def get_latest_observation_sync(self, cyclone_id: str) -> Optional[Dict[str, Any]]:
        self.initialize_sync()
        conn = self._connect()
        try:
            cid = self._resolve_canonical_id_sync(conn, cyclone_id)
            if not cid:
                return None
            storm_row = conn.execute("SELECT * FROM cyclones WHERE canonical_id = ?", (cid,)).fetchone()
            fix_row = conn.execute(
                """
                SELECT observation_time, latitude, longitude, wind_speed, wind_averaging_period,
                       wind_speed_1min_kmh, pressure, classification, source_agency, retrieved_at
                FROM observed_track_fixes
                WHERE canonical_id = ?
                ORDER BY observation_time DESC
                LIMIT 1
                """,
                (cid,),
            ).fetchone()
            if not storm_row:
                return None
            return {
                "cycloneId": cid,
                "name": storm_row["name"],
                "basin": storm_row["basin"],
                "status": storm_row["status"],
                "source": storm_row["source"],
                "observationTime": (fix_row["observation_time"] if fix_row else storm_row["observation_time"]),
                "advisoryIssueTime": storm_row["advisory_issue_time"],
                "retrievedAt": (fix_row["retrieved_at"] if fix_row else storm_row["retrieved_at"]),
                "latitude": (fix_row["latitude"] if fix_row else storm_row["latitude"]),
                "longitude": (fix_row["longitude"] if fix_row else storm_row["longitude"]),
                "windSpeed": (fix_row["wind_speed"] if fix_row else storm_row["wind_speed"]),
                "windAveragingPeriod": (fix_row["wind_averaging_period"] if fix_row else storm_row["wind_averaging_period"]),
                "windSpeed1minKmh": (fix_row["wind_speed_1min_kmh"] if fix_row else storm_row["wind_speed_1min_kmh"]),
                "pressure": (fix_row["pressure"] if fix_row else storm_row["pressure"]),
                "classification": (fix_row["classification"] if fix_row else storm_row["category"]),
            }
        finally:
            conn.close()

    async def get_latest_observation(self, cyclone_id: str) -> Optional[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_latest_observation_sync, cyclone_id)

    def get_forecast_snapshots_sync(self, cyclone_id: str, limit: int = 50) -> Optional[Dict[str, Any]]:
        self.initialize_sync()
        conn = self._connect()
        try:
            cid = self._resolve_canonical_id_sync(conn, cyclone_id)
            if not cid:
                return None
            issue_rows = conn.execute(
                """
                SELECT DISTINCT advisory_issue_time, source_agency
                FROM official_forecast_snapshots
                WHERE canonical_id = ?
                ORDER BY advisory_issue_time DESC
                LIMIT ?
                """,
                (cid, int(limit)),
            ).fetchall()

            snapshots: List[Dict[str, Any]] = []
            for ir in issue_rows:
                pts = conn.execute(
                    """
                    SELECT valid_time, lead_hours, latitude, longitude, wind_speed,
                           wind_averaging_period, wind_speed_1min_kmh, pressure, classification, retrieved_at
                    FROM official_forecast_snapshots
                    WHERE canonical_id = ? AND advisory_issue_time = ? AND source_agency = ?
                    ORDER BY valid_time ASC
                    """,
                    (cid, ir["advisory_issue_time"], ir["source_agency"]),
                ).fetchall()
                snapshots.append({
                    "advisoryIssueTime": ir["advisory_issue_time"],
                    "sourceAgency": ir["source_agency"],
                    "points": [
                        {
                            "timestamp": p["valid_time"],
                            "leadHours": p["lead_hours"],
                            "latitude": p["latitude"],
                            "longitude": p["longitude"],
                            "windSpeed": p["wind_speed"],
                            "windAveragingPeriod": p["wind_averaging_period"],
                            "windSpeed1minKmh": p["wind_speed_1min_kmh"],
                            "pressure": p["pressure"],
                            "classification": p["classification"],
                            "retrievedAt": p["retrieved_at"],
                        }
                        for p in pts
                    ],
                })

            return {
                "cycloneId": cid,
                "snapshotCount": len(snapshots),
                "snapshots": snapshots,
            }
        finally:
            conn.close()

    async def get_forecast_snapshots(self, cyclone_id: str, limit: int = 50) -> Optional[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_forecast_snapshots_sync, cyclone_id, limit)

    def record_provider_poll_sync(
        self,
        pstatus: ProviderStatus,
        attempted_at: str,
        succeeded: bool,
        error_msg: Optional[str] = None,
    ) -> None:
        self.initialize_sync()
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    existing = conn.execute(
                        "SELECT last_success_at, consecutive_failures FROM provider_poll_state WHERE provider = ?",
                        (pstatus.provider,),
                    ).fetchone()
                    prev_success = existing["last_success_at"] if existing else None
                    prev_failures = int(existing["consecutive_failures"]) if existing else 0
                    new_success = attempted_at if succeeded else prev_success
                    new_failures = 0 if succeeded else (prev_failures + 1)

                    conn.execute(
                        """
                        INSERT INTO provider_poll_state (
                            provider, status, basins_json, endpoint, last_attempt_at,
                            last_success_at, advisory_issue_time, active_count, disturbance_count,
                            consecutive_failures, last_error, detail, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(provider) DO UPDATE SET
                            status = excluded.status,
                            basins_json = excluded.basins_json,
                            endpoint = excluded.endpoint,
                            last_attempt_at = excluded.last_attempt_at,
                            last_success_at = excluded.last_success_at,
                            advisory_issue_time = COALESCE(excluded.advisory_issue_time, provider_poll_state.advisory_issue_time),
                            active_count = excluded.active_count,
                            disturbance_count = excluded.disturbance_count,
                            consecutive_failures = excluded.consecutive_failures,
                            last_error = excluded.last_error,
                            detail = excluded.detail,
                            updated_at = excluded.updated_at
                        """,
                        (
                            pstatus.provider,
                            pstatus.status,
                            json.dumps(pstatus.basins),
                            pstatus.endpoint,
                            attempted_at,
                            new_success,
                            pstatus.advisory_issue_time,
                            int(pstatus.active_count or 0),
                            int(pstatus.disturbance_count or 0),
                            new_failures,
                            error_msg if not succeeded else None,
                            pstatus.detail,
                            attempted_at,
                        ),
                    )
            finally:
                conn.close()

    async def record_provider_poll(
        self,
        pstatus: ProviderStatus,
        attempted_at: str,
        succeeded: bool,
        error_msg: Optional[str] = None,
    ) -> None:
        await asyncio.to_thread(self.record_provider_poll_sync, pstatus, attempted_at, succeeded, error_msg)

    def upsert_worker_heartbeat_sync(
        self,
        *,
        worker_name: str = "cyclosence_poller",
        pid: Optional[int] = None,
        started_at: Optional[str] = None,
        status: str = "running",
        active_jobs: Optional[Dict[str, bool]] = None,
        poll_cycle_count: int = 0,
        heartbeat_at: Optional[str] = None,
    ) -> None:
        self.initialize_sync()
        now_iso = _normalize_iso_utc(heartbeat_at) or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        start_iso = _normalize_iso_utc(started_at) or now_iso
        eff_pid = int(pid if pid is not None else os.getpid())
        eff_host = socket.gethostname()
        jobs_json = json.dumps(active_jobs or {})
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT INTO worker_heartbeat (
                            worker_name, pid, host, started_at, last_heartbeat_at,
                            status, active_jobs_json, poll_cycle_count, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(worker_name) DO UPDATE SET
                            pid = excluded.pid,
                            host = excluded.host,
                            started_at = CASE
                                WHEN excluded.started_at IS NOT NULL THEN excluded.started_at
                                ELSE worker_heartbeat.started_at
                            END,
                            last_heartbeat_at = excluded.last_heartbeat_at,
                            status = excluded.status,
                            active_jobs_json = excluded.active_jobs_json,
                            poll_cycle_count = excluded.poll_cycle_count,
                            updated_at = excluded.updated_at
                        """,
                        (
                            worker_name,
                            eff_pid,
                            eff_host,
                            start_iso,
                            now_iso,
                            status,
                            jobs_json,
                            int(poll_cycle_count),
                            now_iso,
                        ),
                    )
            finally:
                conn.close()

    async def upsert_worker_heartbeat(self, **kwargs: Any) -> None:
        await asyncio.to_thread(self.upsert_worker_heartbeat_sync, **kwargs)

    def record_backfill_run_sync(
        self,
        provider: str,
        canonical_id: Optional[str],
        started_at: str,
        completed_at: str,
        status: str,
        recovered_fixes: int,
        detail: Optional[str] = None,
    ) -> int:
        self.initialize_sync()
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        """
                        INSERT INTO backfill_runs (
                            provider, canonical_id, started_at, completed_at, status, recovered_fixes, detail
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (provider, canonical_id, started_at, completed_at, status, int(recovered_fixes), detail),
                    )
                    return int(cur.lastrowid)
            finally:
                conn.close()

    async def record_backfill_run(
        self,
        provider: str,
        canonical_id: Optional[str],
        started_at: str,
        completed_at: str,
        status: str,
        recovered_fixes: int,
        detail: Optional[str] = None,
    ) -> int:
        return await asyncio.to_thread(
            self.record_backfill_run_sync,
            provider,
            canonical_id,
            started_at,
            completed_at,
            status,
            recovered_fixes,
            detail,
        )

    def get_storage_status_sync(self) -> Dict[str, Any]:
        self.initialize_sync()
        db_file = self.db_path
        conn = self._connect()
        try:
            now_dt = datetime.now(timezone.utc).replace(microsecond=0)
            cyc_cnt = conn.execute("SELECT COUNT(*) FROM cyclones WHERE is_disturbance = 0").fetchone()[0]
            dist_cnt = conn.execute("SELECT COUNT(*) FROM cyclones WHERE is_disturbance = 1").fetchone()[0]
            obs_cnt = conn.execute("SELECT COUNT(*) FROM observed_track_fixes").fetchone()[0]
            fcst_cnt = conn.execute("SELECT COUNT(*) FROM official_forecast_snapshots").fetchone()[0]
            alias_cnt = conn.execute("SELECT COUNT(*) FROM cyclone_aliases").fetchone()[0]
            poll_rows = conn.execute("SELECT * FROM provider_poll_state ORDER BY provider ASC").fetchall()
            backfill_rows = conn.execute(
                "SELECT provider, canonical_id, started_at, completed_at, status, recovered_fixes, detail FROM backfill_runs ORDER BY id DESC LIMIT 10"
            ).fetchall()
            hb_row = conn.execute(
                "SELECT * FROM worker_heartbeat ORDER BY last_heartbeat_at DESC LIMIT 1"
            ).fetchone()

            providers_list: List[Dict[str, Any]] = []
            core_success_dts: List[datetime] = []
            for r in poll_rows:
                last_ok_iso = r["last_success_at"]
                last_ok_dt = _parse_dt_utc(last_ok_iso)
                ok_age = max(0, int((now_dt - last_ok_dt).total_seconds())) if last_ok_dt else None
                if r["provider"] in CORE_POLL_PROVIDERS and last_ok_dt is not None:
                    core_success_dts.append(last_ok_dt)
                providers_list.append(
                    {
                        "provider": r["provider"],
                        "status": r["status"],
                        "basins": json.loads(r["basins_json"] or "[]"),
                        "endpoint": r["endpoint"],
                        "lastAttemptAt": r["last_attempt_at"],
                        "lastSuccessAt": last_ok_iso,
                        "lastSuccessAgeSeconds": ok_age,
                        "advisoryIssueTime": r["advisory_issue_time"],
                        "activeCount": r["active_count"],
                        "disturbanceCount": r["disturbance_count"],
                        "consecutiveFailures": r["consecutive_failures"],
                        "lastError": r["last_error"],
                        "detail": r["detail"],
                    }
                )

            latest_core_dt = max(core_success_dts) if core_success_dts else None
            last_successful_poll_at = latest_core_dt.isoformat() if latest_core_dt else None
            poll_age_seconds = (
                max(0, int((now_dt - latest_core_dt).total_seconds())) if latest_core_dt else None
            )

            worker_meta: Optional[Dict[str, Any]] = None
            worker_alive = False
            in_startup_grace = False
            if hb_row is not None:
                hb_dt = _parse_dt_utc(hb_row["last_heartbeat_at"])
                start_dt = _parse_dt_utc(hb_row["started_at"])
                hb_age = max(0, int((now_dt - hb_dt).total_seconds())) if hb_dt else None
                uptime_sec = max(0, int((now_dt - start_dt).total_seconds())) if start_dt else None
                status_str = str(hb_row["status"] or "unknown").lower()
                worker_alive = bool(
                    status_str != "stopped"
                    and hb_age is not None
                    and hb_age <= max(1, int(settings.worker_heartbeat_stale_seconds))
                )
                in_startup_grace = bool(
                    worker_alive
                    and uptime_sec is not None
                    and uptime_sec <= max(0, int(settings.startup_grace_seconds))
                )
                try:
                    active_jobs = json.loads(hb_row["active_jobs_json"] or "{}")
                except Exception:
                    active_jobs = {}
                worker_meta = {
                    "workerName": hb_row["worker_name"],
                    "pid": int(hb_row["pid"]),
                    "host": hb_row["host"],
                    "startedAt": hb_row["started_at"],
                    "lastHeartbeatAt": hb_row["last_heartbeat_at"],
                    "heartbeatAgeSeconds": hb_age,
                    "uptimeSeconds": uptime_sec,
                    "status": status_str,
                    "activeJobs": active_jobs,
                    "pollCycleCount": int(hb_row["poll_cycle_count"] or 0),
                }

            core_stale_limit = max(60, int(settings.core_poll_stale_seconds))
            poll_fresh = poll_age_seconds is not None and poll_age_seconds <= core_stale_limit
            cyclone_feed_health = (
                "LIVE" if (worker_alive and (poll_fresh or in_startup_grace)) else "STALE"
            )

            return {
                "available": True,
                "dbPath": str(db_file),
                "dbSizeBytes": db_file.stat().st_size if db_file.exists() else 0,
                "schemaVersion": SCHEMA_VERSION,
                "worker_alive": worker_alive,
                "cyclone_feed_health": cyclone_feed_health,
                "last_successful_poll_at": last_successful_poll_at,
                "poll_age_seconds": poll_age_seconds,
                "in_startup_grace": in_startup_grace,
                "core_poll_stale_seconds": core_stale_limit,
                "core_providers": list(CORE_POLL_PROVIDERS),
                "worker": worker_meta,
                "counts": {
                    "cyclones": int(cyc_cnt),
                    "disturbances": int(dist_cnt),
                    "observedFixes": int(obs_cnt),
                    "forecastFixes": int(fcst_cnt),
                    "aliases": int(alias_cnt),
                },
                "providers": providers_list,
                "recentBackfills": [
                    {
                        "provider": b["provider"],
                        "canonicalId": b["canonical_id"],
                        "startedAt": b["started_at"],
                        "completedAt": b["completed_at"],
                        "status": b["status"],
                        "recoveredFixes": b["recovered_fixes"],
                        "detail": b["detail"],
                    }
                    for b in backfill_rows
                ],
            }
        finally:
            conn.close()

    async def get_storage_status(self) -> Dict[str, Any]:
        return await asyncio.to_thread(self.get_storage_status_sync)

    # ═══════════════════════════════════════════════════════════════
    # PHASE 9: SHADOW PREDICTION TELEMETRY, VERIFICATION & ENV OOD
    # ═══════════════════════════════════════════════════════════════

    @staticmethod
    def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        r = 6371.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(((lon2 - lon1 + 180.0) % 360.0) - 180.0)
        a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * (math.sin(dl / 2.0) ** 2)
        return float(2.0 * r * math.asin(min(1.0, math.sqrt(a))))

    def record_shadow_batch_sync(
        self,
        records: List[Dict[str, Any]],
        env_telemetry: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Persist shadow horizon predictions & env distribution telemetry without overwriting history."""
        self.initialize_sync()
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        inserted = 0
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    for rec in records:
                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO shadow_predictions (
                                cyclone_id, cyclone_name, basin, forecast_origin, horizon, horizon_hours,
                                valid_time, model_version, schema_version, prod_model_version,
                                prod_lat, prod_lon, cand_lat, cand_lon,
                                cand_wind_1min_kmh, cand_wind_q10_kmh, cand_wind_q90_kmh,
                                cand_wind_q10_cal_kmh, cand_wind_q90_cal_kmh,
                                cand_category, cand_transition, cand_pressure_hpa,
                                env_status, env_source, env_missing_count, env_ood_flags_json,
                                obs_provenance, latency_ms, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(rec["cyclone_id"]).strip().upper(),
                                rec.get("cyclone_name"),
                                rec.get("basin"),
                                _normalize_iso_utc(rec["forecast_origin"]) or rec["forecast_origin"],
                                str(rec["horizon"]),
                                int(rec["horizon_hours"]),
                                _normalize_iso_utc(rec["valid_time"]) or rec["valid_time"],
                                str(rec["model_version"]),
                                str(rec["schema_version"]),
                                rec.get("prod_model_version"),
                                rec.get("prod_lat"),
                                rec.get("prod_lon"),
                                float(rec["cand_lat"]),
                                float(rec["cand_lon"]),
                                rec.get("cand_wind_1min_kmh"),
                                rec.get("cand_wind_q10_kmh"),
                                rec.get("cand_wind_q90_kmh"),
                                rec.get("cand_wind_q10_cal_kmh"),
                                rec.get("cand_wind_q90_cal_kmh"),
                                rec.get("cand_category"),
                                rec.get("cand_transition"),
                                rec.get("cand_pressure_hpa"),
                                str(rec.get("env_status") or "unavailable"),
                                rec.get("env_source"),
                                int(rec.get("env_missing_count", 0)),
                                json.dumps(rec.get("env_ood_flags") or []),
                                rec.get("obs_provenance"),
                                rec.get("latency_ms"),
                                now_iso,
                            ),
                        )
                        if cur.rowcount > 0:
                            inserted += 1

                    if env_telemetry:
                        obs_ts = _normalize_iso_utc(env_telemetry.get("observation_time")) or now_iso
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO env_distribution_telemetry (
                                cyclone_id, observation_time, source, spatial_resolution,
                                env_status, missing_count, ood_count, ood_flags_json,
                                snapshot_json, recorded_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(env_telemetry["cyclone_id"]).strip().upper(),
                                obs_ts,
                                str(env_telemetry.get("source") or "Open-Meteo GFS/IFS"),
                                env_telemetry.get("spatial_resolution") or "~0.25deg (~25km)",
                                str(env_telemetry.get("env_status") or "unavailable"),
                                int(env_telemetry.get("missing_count", 0)),
                                int(len(env_telemetry.get("ood_flags") or [])),
                                json.dumps(env_telemetry.get("ood_flags") or []),
                                json.dumps(env_telemetry.get("snapshot") or {}),
                                now_iso,
                            ),
                        )
                return inserted
            finally:
                conn.close()

    async def record_shadow_batch(
        self,
        records: List[Dict[str, Any]],
        env_telemetry: Optional[Dict[str, Any]] = None,
    ) -> int:
        return await asyncio.to_thread(self.record_shadow_batch_sync, records, env_telemetry)

    def verify_pending_shadow_predictions_sync(self, now_iso: Optional[str] = None) -> int:
        """
        Verify matured shadow predictions ONLY when genuine observed_track_fixes exist within +-2h
        of target valid_time and strictly after forecast_origin. Never invents verification scores.
        """
        self.initialize_sync()
        ref_dt = _parse_dt_utc(now_iso) if now_iso else datetime.now(timezone.utc)
        assert ref_dt is not None
        verified_now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        verified_count = 0

        with self._write_lock:
            conn = self._connect()
            try:
                pending = conn.execute(
                    """
                    SELECT sp.*
                    FROM shadow_predictions sp
                    LEFT JOIN shadow_verifications sv ON sv.shadow_prediction_id = sp.id
                    WHERE sv.id IS NULL
                    ORDER BY sp.valid_time ASC
                    """
                ).fetchall()

                if not pending:
                    return 0

                with conn:
                    for sp in pending:
                        valid_dt = _parse_dt_utc(sp["valid_time"])
                        origin_dt = _parse_dt_utc(sp["forecast_origin"])
                        if valid_dt is None or origin_dt is None:
                            continue
                        if valid_dt > ref_dt:
                            continue

                        canonical_id = self._resolve_canonical_id_sync(conn, sp["cyclone_id"])
                        if not canonical_id:
                            continue

                        fixes = conn.execute(
                            """
                            SELECT observation_time, latitude, longitude, wind_speed_1min_kmh, wind_speed, pressure, normalized_category
                            FROM observed_track_fixes
                            WHERE canonical_id = ?
                            ORDER BY observation_time ASC
                            """,
                            (canonical_id,),
                        ).fetchall()

                        best_fix = None
                        best_diff_sec = 7200.1  # strict +-2h matching tolerance
                        for fx in fixes:
                            fx_dt = _parse_dt_utc(fx["observation_time"])
                            if fx_dt is None or fx_dt <= origin_dt:
                                continue
                            diff_s = abs((fx_dt - valid_dt).total_seconds())
                            if diff_s <= 7200.0 and diff_s < best_diff_sec:
                                best_diff_sec = diff_s
                                best_fix = fx

                        if best_fix is None:
                            continue

                        o_lat = float(best_fix["latitude"])
                        o_lon = float(best_fix["longitude"])
                        cand_err = self._haversine_km(o_lat, o_lon, float(sp["cand_lat"]), float(sp["cand_lon"]))
                        prod_err = (
                            self._haversine_km(o_lat, o_lon, float(sp["prod_lat"]), float(sp["prod_lon"]))
                            if sp["prod_lat"] is not None and sp["prod_lon"] is not None
                            else None
                        )

                        o_w1 = best_fix["wind_speed_1min_kmh"]
                        if o_w1 is None and best_fix["wind_speed"] is not None:
                            o_w1 = best_fix["wind_speed"]
                        w_err = (
                            abs(float(o_w1) - float(sp["cand_wind_1min_kmh"]))
                            if o_w1 is not None and sp["cand_wind_1min_kmh"] is not None
                            else None
                        )

                        o_pres = best_fix["pressure"]
                        p_err = (
                            abs(float(o_pres) - float(sp["cand_pressure_hpa"]))
                            if o_pres is not None and sp["cand_pressure_hpa"] is not None
                            else None
                        )

                        o_cat = best_fix["normalized_category"]
                        cat_match = None
                        if o_cat and sp["cand_category"]:
                            cat_match = 1 if str(o_cat).upper() == str(sp["cand_category"]).upper() else 0

                        in_raw = None
                        if o_w1 is not None and sp["cand_wind_q10_kmh"] is not None and sp["cand_wind_q90_kmh"] is not None:
                            lo = min(float(sp["cand_wind_q10_kmh"]), float(sp["cand_wind_q90_kmh"]))
                            hi = max(float(sp["cand_wind_q10_kmh"]), float(sp["cand_wind_q90_kmh"]))
                            in_raw = 1 if lo <= float(o_w1) <= hi else 0

                        in_cal = None
                        if o_w1 is not None and sp["cand_wind_q10_cal_kmh"] is not None and sp["cand_wind_q90_cal_kmh"] is not None:
                            lo_c = min(float(sp["cand_wind_q10_cal_kmh"]), float(sp["cand_wind_q90_cal_kmh"]))
                            hi_c = max(float(sp["cand_wind_q10_cal_kmh"]), float(sp["cand_wind_q90_cal_kmh"]))
                            in_cal = 1 if lo_c <= float(o_w1) <= hi_c else 0

                        cur = conn.execute(
                            """
                            INSERT OR IGNORE INTO shadow_verifications (
                                shadow_prediction_id, cyclone_id, basin, forecast_origin, horizon,
                                valid_time, obs_timestamp, obs_lat, obs_lon,
                                obs_wind_1min_kmh, obs_pressure_hpa, obs_category,
                                prod_track_error_km, cand_track_error_km, cand_wind_error_kmh,
                                cand_pressure_error_hpa, cand_category_match, in_q10_q90,
                                in_calibrated_interval, verified_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                int(sp["id"]),
                                sp["cyclone_id"],
                                sp["basin"],
                                sp["forecast_origin"],
                                sp["horizon"],
                                sp["valid_time"],
                                best_fix["observation_time"],
                                o_lat,
                                o_lon,
                                o_w1,
                                o_pres,
                                o_cat,
                                round(prod_err, 3) if prod_err is not None else None,
                                round(cand_err, 3),
                                round(w_err, 3) if w_err is not None else None,
                                round(p_err, 3) if p_err is not None else None,
                                cat_match,
                                in_raw,
                                in_cal,
                                verified_now,
                            ),
                        )
                        if cur.rowcount > 0:
                            verified_count += 1
                return verified_count
            finally:
                conn.close()

    async def verify_pending_shadow_predictions(self, now_iso: Optional[str] = None) -> int:
        return await asyncio.to_thread(self.verify_pending_shadow_predictions_sync, now_iso)

    def get_shadow_monitoring_summary_sync(self, limit_recent: int = 20) -> Dict[str, Any]:
        """Return strictly separated live shadow telemetry counts, matured verifications, and env OOD stats."""
        self.initialize_sync()
        conn = self._connect()
        try:
            total_sp = int(conn.execute("SELECT COUNT(*) FROM shadow_predictions").fetchone()[0])
            total_ver = int(conn.execute("SELECT COUNT(*) FROM shadow_verifications").fetchone()[0])
            pending_cnt = max(0, total_sp - total_ver)
            env_cnt = int(conn.execute("SELECT COUNT(*) FROM env_distribution_telemetry").fetchone()[0])
            ood_snap_cnt = int(conn.execute("SELECT COUNT(*) FROM env_distribution_telemetry WHERE ood_count > 0").fetchone()[0])
            miss_snap_cnt = int(conn.execute("SELECT COUNT(*) FROM env_distribution_telemetry WHERE missing_count > 0").fetchone()[0])

            ver_rows = conn.execute("SELECT * FROM shadow_verifications ORDER BY verified_at DESC").fetchall()
            by_horizon: Dict[str, Any] = {}
            by_basin: Dict[str, Any] = {}
            if ver_rows:
                for grp_col, target in (("horizon", by_horizon), ("basin", by_basin)):
                    buckets: Dict[str, List[sqlite3.Row]] = {}
                    for r in ver_rows:
                        k = str(r[grp_col] or "Global")
                        buckets.setdefault(k, []).append(r)
                    for k, rows in buckets.items():
                        c_errs = [float(x["cand_track_error_km"]) for x in rows if x["cand_track_error_km"] is not None]
                        p_errs = [float(x["prod_track_error_km"]) for x in rows if x["prod_track_error_km"] is not None]
                        w_errs = [float(x["cand_wind_error_kmh"]) for x in rows if x["cand_wind_error_kmh"] is not None]
                        p_h_errs = [float(x["cand_pressure_error_hpa"]) for x in rows if x["cand_pressure_error_hpa"] is not None]
                        c_matches = [int(x["cand_category_match"]) for x in rows if x["cand_category_match"] is not None]
                        in_cal = [int(x["in_calibrated_interval"]) for x in rows if x["in_calibrated_interval"] is not None]
                        target[k] = {
                            "verifiedCount": len(rows),
                            "candTrackMaeKm": round(sum(c_errs) / len(c_errs), 2) if c_errs else None,
                            "prodTrackMaeKm": round(sum(p_errs) / len(p_errs), 2) if p_errs else None,
                            "candWindMaeKmh": round(sum(w_errs) / len(w_errs), 2) if w_errs else None,
                            "candPressureMaeHpa": round(sum(p_h_errs) / len(p_h_errs), 2) if p_h_errs else None,
                            "categoryAccuracy": round(sum(c_matches) / len(c_matches), 4) if c_matches else None,
                            "calibratedIntervalCoveragePct": round(100.0 * sum(in_cal) / len(in_cal), 1) if in_cal else None,
                        }

            recent_sp = conn.execute(
                """
                SELECT cyclone_id, cyclone_name, basin, forecast_origin, horizon, valid_time,
                       model_version, prod_model_version, prod_lat, prod_lon, cand_lat, cand_lon,
                       cand_wind_1min_kmh, cand_wind_q10_cal_kmh, cand_wind_q90_cal_kmh,
                       cand_category, cand_transition, cand_pressure_hpa, env_status,
                       env_missing_count, env_ood_flags_json, latency_ms, created_at
                FROM shadow_predictions
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit_recent),),
            ).fetchall()

            recent_env = conn.execute(
                """
                SELECT cyclone_id, observation_time, source, spatial_resolution,
                       env_status, missing_count, ood_count, ood_flags_json, recorded_at
                FROM env_distribution_telemetry
                ORDER BY id DESC
                LIMIT ?
                """,
                (int(limit_recent),),
            ).fetchall()

            agg_lat = conn.execute("SELECT AVG(latency_ms), AVG(env_missing_count) FROM shadow_predictions").fetchone()

            return {
                "counts": {
                    "totalShadowPredictions": total_sp,
                    "verifiedPredictions": total_ver,
                    "pendingVerification": pending_cnt,
                    "envTelemetrySnapshots": env_cnt,
                    "envSnapshotsWithOod": ood_snap_cnt,
                    "envSnapshotsWithMissingVars": miss_snap_cnt,
                },
                "operationalHealth": {
                    "avgLatencyMs": round(float(agg_lat[0]), 2) if agg_lat and agg_lat[0] is not None else None,
                    "avgEnvMissingVars": round(float(agg_lat[1]), 2) if agg_lat and agg_lat[1] is not None else None,
                },
                "liveVerificationSummary": {
                    "status": "LIVE_VERIFIED" if total_ver > 0 else "AWAITING_MATURED_OBSERVATIONS",
                    "byHorizon": by_horizon,
                    "byBasin": by_basin,
                },
                "recentShadowPredictions": [
                    {
                        "cycloneId": r["cyclone_id"],
                        "cycloneName": r["cyclone_name"],
                        "basin": r["basin"],
                        "forecastOrigin": r["forecast_origin"],
                        "horizon": r["horizon"],
                        "validTime": r["valid_time"],
                        "modelVersion": r["model_version"],
                        "prodModelVersion": r["prod_model_version"],
                        "prodLat": r["prod_lat"],
                        "prodLon": r["prod_lon"],
                        "candLat": r["cand_lat"],
                        "candLon": r["cand_lon"],
                        "candWind1minKmh": r["cand_wind_1min_kmh"],
                        "candWindQ10CalKmh": r["cand_wind_q10_cal_kmh"],
                        "candWindQ90CalKmh": r["cand_wind_q90_cal_kmh"],
                        "candCategory": r["cand_category"],
                        "candTransition": r["cand_transition"],
                        "candPressureHpa": r["cand_pressure_hpa"],
                        "envStatus": r["env_status"],
                        "envMissingCount": r["env_missing_count"],
                        "envOodFlags": json.loads(r["env_ood_flags_json"] or "[]"),
                        "latencyMs": r["latency_ms"],
                        "createdAt": r["created_at"],
                    }
                    for r in recent_sp
                ],
                "recentEnvTelemetry": [
                    {
                        "cycloneId": r["cyclone_id"],
                        "observationTime": r["observation_time"],
                        "source": r["source"],
                        "spatialResolution": r["spatial_resolution"],
                        "envStatus": r["env_status"],
                        "missingCount": r["missing_count"],
                        "oodCount": r["ood_count"],
                        "oodFlags": json.loads(r["ood_flags_json"] or "[]"),
                        "recordedAt": r["recorded_at"],
                    }
                    for r in recent_env
                ],
            }
        finally:
            conn.close()

    async def get_shadow_monitoring_summary(self, limit_recent: int = 20) -> Dict[str, Any]:
        return await asyncio.to_thread(self.get_shadow_monitoring_summary_sync, limit_recent)

    def upsert_alerts_sync(
        self,
        alerts: List[Dict[str, Any]],
        feed_available: bool = True,
        observed_at: Optional[str] = None,
    ) -> Dict[str, int]:
        """
        Persist deduplicated official alerts into alert_history and expire stale active rows
        only when upstream feeds succeeded (never expiring blindly on outage).
        Returns {"inserted": n, "updated": n, "expired": n}.
        """
        self.initialize_sync()
        now_iso = _normalize_iso_utc(observed_at) or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        now_dt = _parse_dt_utc(now_iso) or datetime.now(timezone.utc)
        inserted = 0
        updated = 0
        expired = 0
        active_keys: List[str] = []

        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    for al in alerts:
                        dkey = str(al.get("dedup_key") or "").strip()
                        if not dkey:
                            continue
                        active_keys.append(dkey)
                        existing = conn.execute(
                            "SELECT id FROM alert_history WHERE dedup_key = ?",
                            (dkey,),
                        ).fetchone()
                        aff_json = json.dumps(al.get("affected_districts") or [])
                        dir_json = json.dumps(al.get("safety_directives") or [])
                        if existing is None:
                            conn.execute(
                                """
                                INSERT INTO alert_history (
                                    dedup_key, cyclone_id, basin, severity, severity_color,
                                    intensity_code, alert_category, region, message_type, message_text,
                                    affected_districts_json, safety_directives_json, source,
                                    issue_time, valid_time, first_seen_at, last_seen_at, expired_at, is_active
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1)
                                """,
                                (
                                    dkey,
                                    al.get("cyclone_id"),
                                    al.get("basin"),
                                    al.get("severity") or "Advisory",
                                    al.get("severity_color") or "orange",
                                    al.get("intensity_code"),
                                    al.get("alert_category") or "OFFICIAL_CYCLONE_WARNING",
                                    al.get("region") or "Unknown Basin",
                                    al.get("message_type") or "Advisory Bulletin",
                                    al.get("message_text") or "",
                                    aff_json,
                                    dir_json,
                                    al.get("source"),
                                    _normalize_iso_utc(al.get("issue_time")) or al.get("issue_time"),
                                    _normalize_iso_utc(al.get("valid_time")) or al.get("valid_time"),
                                    now_iso,
                                    now_iso,
                                ),
                            )
                            inserted += 1
                        else:
                            conn.execute(
                                """
                                UPDATE alert_history SET
                                    severity = ?, severity_color = ?, intensity_code = ?,
                                    alert_category = ?, region = ?, message_type = ?, message_text = ?,
                                    affected_districts_json = ?, safety_directives_json = ?, source = ?,
                                    issue_time = COALESCE(?, issue_time),
                                    valid_time = COALESCE(?, valid_time),
                                    last_seen_at = ?, expired_at = NULL, is_active = 1
                                WHERE dedup_key = ?
                                """,
                                (
                                    al.get("severity") or "Advisory",
                                    al.get("severity_color") or "orange",
                                    al.get("intensity_code"),
                                    al.get("alert_category") or "OFFICIAL_CYCLONE_WARNING",
                                    al.get("region") or "Unknown Basin",
                                    al.get("message_type") or "Advisory Bulletin",
                                    al.get("message_text") or "",
                                    aff_json,
                                    dir_json,
                                    al.get("source"),
                                    _normalize_iso_utc(al.get("issue_time")) or al.get("issue_time"),
                                    _normalize_iso_utc(al.get("valid_time")) or al.get("valid_time"),
                                    now_iso,
                                    dkey,
                                ),
                            )
                            updated += 1

                    # Expire alerts absent from live verified inventory OR past valid_time
                    if feed_available:
                        if active_keys:
                            placeholders = ",".join("?" for _ in active_keys)
                            cur = conn.execute(
                                f"""
                                UPDATE alert_history
                                SET is_active = 0, expired_at = ?
                                WHERE is_active = 1 AND dedup_key NOT IN ({placeholders})
                                """,
                                [now_iso, *active_keys],
                            )
                        else:
                            cur = conn.execute(
                                "UPDATE alert_history SET is_active = 0, expired_at = ? WHERE is_active = 1",
                                (now_iso,),
                            )
                        expired += int(cur.rowcount or 0)

                    # Also expire any alert whose valid_time is older than now_dt
                    active_rows = conn.execute(
                        "SELECT id, valid_time FROM alert_history WHERE is_active = 1 AND valid_time IS NOT NULL"
                    ).fetchall()
                    for r in active_rows:
                        vdt = _parse_dt_utc(r["valid_time"])
                        if vdt is not None and vdt < now_dt and r["id"]:
                            # Only auto-expire by valid_time if also absent from active_keys or stale > 24h past valid_time
                            if (now_dt - vdt) > timedelta(hours=24):
                                conn.execute(
                                    "UPDATE alert_history SET is_active = 0, expired_at = ? WHERE id = ?",
                                    (now_iso, r["id"]),
                                )
                                expired += 1
            finally:
                conn.close()
        return {"inserted": inserted, "updated": updated, "expired": expired}

    async def upsert_alerts(
        self,
        alerts: List[Dict[str, Any]],
        feed_available: bool = True,
        observed_at: Optional[str] = None,
    ) -> Dict[str, int]:
        return await asyncio.to_thread(self.upsert_alerts_sync, alerts, feed_available, observed_at)

    def get_alert_history_sync(
        self,
        basin: Optional[str] = None,
        severity: Optional[str] = None,
        intensity: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        self.initialize_sync()
        conn = self._connect()
        try:
            clauses: List[str] = []
            params: List[Any] = []
            if basin and basin.strip().upper() not in ("ALL", "GLOBAL"):
                clauses.append("LOWER(COALESCE(basin, region)) LIKE ?")
                params.append(f"%{basin.strip().lower()}%")
            if severity and severity.strip().upper() != "ALL":
                clauses.append("LOWER(severity) = ?")
                params.append(severity.strip().lower())
            if intensity and intensity.strip().upper() != "ALL":
                clauses.append("UPPER(COALESCE(intensity_code, '')) = ?")
                params.append(intensity.strip().upper())

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT * FROM alert_history
                {where_sql}
                ORDER BY is_active DESC, last_seen_at DESC
                LIMIT ?
                """,
                [*params, max(1, min(int(limit), 200))],
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "dedup_key": r["dedup_key"],
                        "cyclone_id": r["cyclone_id"],
                        "basin": r["basin"],
                        "severity": r["severity"],
                        "severity_color": r["severity_color"],
                        "intensity_code": r["intensity_code"],
                        "alert_category": r["alert_category"],
                        "region": r["region"],
                        "message_type": r["message_type"],
                        "message_text": r["message_text"],
                        "affected_districts": json.loads(r["affected_districts_json"] or "[]"),
                        "safety_directives": json.loads(r["safety_directives_json"] or "[]"),
                        "source": r["source"],
                        "issue_time": r["issue_time"],
                        "valid_time": r["valid_time"],
                        "first_seen_at": r["first_seen_at"],
                        "last_seen_at": r["last_seen_at"],
                        "is_active": bool(r["is_active"]),
                        "expired": not bool(r["is_active"]),
                    }
                )
            return out
        finally:
            conn.close()

    async def get_alert_history(
        self,
        basin: Optional[str] = None,
        severity: Optional[str] = None,
        intensity: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_alert_history_sync, basin, severity, intensity, limit)

    def upsert_ai_candidates_sync(
        self,
        candidates: List[Dict[str, Any]],
        observations: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, int]:
        """Persist isolated AI candidate vortices and tracking observations (never modifies official cyclones)."""
        self.initialize_sync()
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        cand_saved = 0
        obs_saved = 0
        with self._write_lock:
            conn = self._connect()
            try:
                with conn:
                    for c in candidates:
                        cid = str(c["candidate_id"]).strip()
                        conn.execute(
                            """
                            INSERT INTO ai_vortex_candidates (
                                candidate_id, first_detected_at, last_observed_at, latitude, longitude, basin,
                                estimated_wind_kmh, estimated_pressure_hpa, vorticity_850_s1,
                                vertical_wind_shear_kts, rh850_pct, sst_c, precipitation_mm,
                                physical_score, ml_probability, detection_confidence,
                                persistence_hours, consecutive_hits, movement_speed_kmh, movement_direction_deg,
                                lifecycle_status, matched_official_id, data_sources_json,
                                environmental_evidence_json, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(candidate_id) DO UPDATE SET
                                last_observed_at = excluded.last_observed_at,
                                latitude = excluded.latitude,
                                longitude = excluded.longitude,
                                basin = excluded.basin,
                                estimated_wind_kmh = COALESCE(excluded.estimated_wind_kmh, ai_vortex_candidates.estimated_wind_kmh),
                                estimated_pressure_hpa = COALESCE(excluded.estimated_pressure_hpa, ai_vortex_candidates.estimated_pressure_hpa),
                                vorticity_850_s1 = excluded.vorticity_850_s1,
                                vertical_wind_shear_kts = excluded.vertical_wind_shear_kts,
                                rh850_pct = excluded.rh850_pct,
                                sst_c = excluded.sst_c,
                                precipitation_mm = excluded.precipitation_mm,
                                physical_score = excluded.physical_score,
                                ml_probability = excluded.ml_probability,
                                detection_confidence = excluded.detection_confidence,
                                persistence_hours = excluded.persistence_hours,
                                consecutive_hits = excluded.consecutive_hits,
                                movement_speed_kmh = excluded.movement_speed_kmh,
                                movement_direction_deg = excluded.movement_direction_deg,
                                lifecycle_status = excluded.lifecycle_status,
                                matched_official_id = excluded.matched_official_id,
                                data_sources_json = excluded.data_sources_json,
                                environmental_evidence_json = excluded.environmental_evidence_json,
                                updated_at = excluded.updated_at
                            """,
                            (
                                cid,
                                _normalize_iso_utc(c.get("first_detected_at")) or now_iso,
                                _normalize_iso_utc(c.get("last_observed_at")) or now_iso,
                                float(c["latitude"]),
                                float(c["longitude"]),
                                str(c.get("basin") or "Global"),
                                c.get("estimated_wind_kmh"),
                                c.get("estimated_pressure_hpa"),
                                c.get("vorticity_850_s1"),
                                c.get("vertical_wind_shear_kts"),
                                c.get("rh850_pct"),
                                c.get("sst_c"),
                                c.get("precipitation_mm"),
                                float(c.get("physical_score") or 0.0),
                                float(c.get("ml_probability") or 0.0),
                                float(c.get("detection_confidence") or 0.0),
                                float(c.get("persistence_hours") or 0.0),
                                int(c.get("consecutive_hits") or 1),
                                c.get("movement_speed_kmh"),
                                c.get("movement_direction_deg"),
                                str(c.get("lifecycle_status") or "NEW_CANDIDATE"),
                                c.get("matched_official_id"),
                                json.dumps(c.get("data_sources") or []),
                                json.dumps(c.get("environmental_evidence") or {}),
                                now_iso,
                            ),
                        )
                        cand_saved += 1

                    for obs in observations or []:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO ai_vortex_observations (
                                candidate_id, observation_time, latitude, longitude, mslp_hpa,
                                vorticity_850_s1, wind_850_kmh, vertical_wind_shear_kts,
                                rh850_pct, sst_c, circulation_closed, physical_score,
                                ml_probability, confidence, source
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(obs["candidate_id"]),
                                _normalize_iso_utc(obs.get("observation_time")) or now_iso,
                                float(obs["latitude"]),
                                float(obs["longitude"]),
                                obs.get("mslp_hpa"),
                                obs.get("vorticity_850_s1"),
                                obs.get("wind_850_kmh"),
                                obs.get("vertical_wind_shear_kts"),
                                obs.get("rh850_pct"),
                                obs.get("sst_c"),
                                1 if obs.get("circulation_closed") else 0,
                                float(obs.get("physical_score") or 0.0),
                                float(obs.get("ml_probability") or 0.0),
                                float(obs.get("confidence") or 0.0),
                                obs.get("source"),
                            ),
                        )
                        obs_saved += 1
            finally:
                conn.close()
        return {"candidatesSaved": cand_saved, "observationsSaved": obs_saved}

    async def upsert_ai_candidates(
        self,
        candidates: List[Dict[str, Any]],
        observations: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, int]:
        return await asyncio.to_thread(self.upsert_ai_candidates_sync, candidates, observations)

    def get_ai_candidates_sync(
        self,
        include_closed: bool = False,
        basin: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        self.initialize_sync()
        conn = self._connect()
        try:
            clauses: List[str] = []
            params: List[Any] = []
            if not include_closed and not status:
                clauses.append("lifecycle_status IN ('NEW_CANDIDATE', 'UNDER_OBSERVATION', 'DEVELOPING', 'MATCHED_TO_OFFICIAL_SYSTEM')")
            if status and status.strip().upper() != "ALL":
                clauses.append("UPPER(lifecycle_status) = ?")
                params.append(status.strip().upper())
            if basin and basin.strip().upper() not in ("ALL", "GLOBAL"):
                clauses.append("LOWER(basin) LIKE ?")
                params.append(f"%{basin.strip().lower()}%")
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT * FROM ai_vortex_candidates
                {where_sql}
                ORDER BY detection_confidence DESC, last_observed_at DESC
                LIMIT ?
                """,
                [*params, max(1, min(int(limit), 200))],
            ).fetchall()

            results: List[Dict[str, Any]] = []
            for r in rows:
                cid = r["candidate_id"]
                obs_rows = conn.execute(
                    """
                    SELECT observation_time, latitude, longitude, mslp_hpa, vorticity_850_s1,
                           wind_850_kmh, vertical_wind_shear_kts, rh850_pct, sst_c,
                           circulation_closed, physical_score, ml_probability, confidence, source
                    FROM ai_vortex_observations
                    WHERE candidate_id = ?
                    ORDER BY observation_time ASC
                    """,
                    (cid,),
                ).fetchall()
                results.append(
                    {
                        "candidateId": cid,
                        "isOfficialCyclone": False,
                        "isAiCandidate": True,
                        "classificationLabel": "AI-Detected Potential Circulation (Unconfirmed)",
                        "firstDetectedAt": r["first_detected_at"],
                        "lastObservedAt": r["last_observed_at"],
                        "latitude": r["latitude"],
                        "longitude": r["longitude"],
                        "basin": r["basin"],
                        "estimatedWindKmh": r["estimated_wind_kmh"],
                        "estimatedPressureHpa": r["estimated_pressure_hpa"],
                        "vorticity850S1": r["vorticity_850_s1"],
                        "verticalWindShearKts": r["vertical_wind_shear_kts"],
                        "rh850Pct": r["rh850_pct"],
                        "sstC": r["sst_c"],
                        "precipitationMm": r["precipitation_mm"],
                        "physicalScore": r["physical_score"],
                        "mlProbability": r["ml_probability"],
                        "detectionConfidence": r["detection_confidence"],
                        "persistenceHours": r["persistence_hours"],
                        "consecutiveHits": r["consecutive_hits"],
                        "movementSpeedKmh": r["movement_speed_kmh"],
                        "movementDirectionDeg": r["movement_direction_deg"],
                        "lifecycleStatus": r["lifecycle_status"],
                        "matchedOfficialId": r["matched_official_id"],
                        "dataSources": json.loads(r["data_sources_json"] or "[]"),
                        "environmentalEvidence": json.loads(r["environmental_evidence_json"] or "{}"),
                        "updatedAt": r["updated_at"],
                        "trackingHistory": [
                            {
                                "timestamp": o["observation_time"],
                                "latitude": o["latitude"],
                                "longitude": o["longitude"],
                                "mslpHpa": o["mslp_hpa"],
                                "vorticity850S1": o["vorticity_850_s1"],
                                "wind850Kmh": o["wind_850_kmh"],
                                "verticalWindShearKts": o["vertical_wind_shear_kts"],
                                "rh850Pct": o["rh850_pct"],
                                "sstC": o["sst_c"],
                                "circulationClosed": bool(o["circulation_closed"]),
                                "physicalScore": o["physical_score"],
                                "mlProbability": o["ml_probability"],
                                "confidence": o["confidence"],
                                "source": o["source"],
                            }
                            for o in obs_rows
                        ],
                    }
                )
            return results
        finally:
            conn.close()

    async def get_ai_candidates(
        self,
        include_closed: bool = False,
        basin: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        return await asyncio.to_thread(self.get_ai_candidates_sync, include_closed, basin, status, limit)


# Global singleton instance
track_store = SQLiteTrackStore()
