"""
Idempotent Historical Cyclone Dataset Ingestion Bridge (Phase 7/8 Preparation).

Harmonizes NOAA IBTrACS CSV archives, NOAA HURDAT2 best-track text blocks, and verified
SQLite `observed_track_fixes` into leakage-free, chronological best-track observations.

Design Guarantees:
- Never mixes official forecast positions into historical training targets.
- Never fabricates missing coordinates or treats missing winds/pressure as 0.0.
- Preserves original agency attribution, averaging period (1min / 3min / 10min), and units.
- Deduplicates deterministically by (storm_id, observation_time, source_agency).
- Does NOT download datasets or modify any existing .joblib production models.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.data_pipeline.normalize_global_cyclones import (
    AGENCY_WIND_PERIOD,
    BASIN_MAP,
    normalize_longitude,
    parse_float_or_none,
)


@dataclass(frozen=True)
class HistoricalObservationRecord:
    """Normalized single historical observation for evaluation and dataset expansion."""

    storm_id: str
    season_year: int
    name: str
    basin: str
    observation_time: str
    latitude: float
    longitude: float
    wind_kts: Optional[float]
    wind_kmh: Optional[float]
    wind_averaging_period: str
    pressure_hpa: Optional[float]
    source_agency: str
    source_dataset: str
    is_forecast: bool = False  # Strictly False for training/evaluation ground-truth


def _parse_iso_utc(raw: str) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s[:19], fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat()
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    except ValueError:
        return None


def _resolve_agency_and_wind(row: Dict[str, str]) -> Tuple[Optional[float], str, str]:
    """Select authoritative wind and averaging period from an IBTrACS row without unit distortion."""
    usa_w = parse_float_or_none(row.get("USA_WIND"), min_val=0.0, max_val=250.0)
    imd_w = parse_float_or_none(row.get("NEWDELHI_WIND"), min_val=0.0, max_val=250.0)
    jma_w = parse_float_or_none(row.get("TOKYO_WIND"), min_val=0.0, max_val=250.0)
    wmo_w = parse_float_or_none(row.get("WMO_WIND"), min_val=0.0, max_val=250.0)
    wmo_agency = (row.get("WMO_AGENCY") or "").strip().lower()

    if wmo_w is not None and wmo_agency:
        period = AGENCY_WIND_PERIOD.get(wmo_agency, "10min")
        return wmo_w, period, wmo_agency.upper()
    if usa_w is not None:
        return usa_w, "1min", "USA/JTWC/NHC"
    if imd_w is not None:
        return imd_w, "3min", "IMD"
    if jma_w is not None:
        return jma_w, "10min", "JMA"
    return wmo_w, (AGENCY_WIND_PERIOD.get(wmo_agency, "10min") if wmo_agency else "1min"), (wmo_agency.upper() or "IBTRACS")


def ingest_ibtracs_csv_rows(csv_stream: Iterable[str]) -> List[HistoricalObservationRecord]:
    """
    Parse IBTrACS CSV lines into deduplicated, validated HistoricalObservationRecord items.
    Skips header units row ('#') and invalid coordinates cleanly.
    """
    reader = csv.DictReader(csv_stream)
    seen_keys = set()
    records: List[HistoricalObservationRecord] = []

    for row in reader:
        sid = (row.get("SID") or "").strip().upper()
        if not sid or sid.startswith("#") or sid == "UNIT":
            continue
        obs_iso = _parse_iso_utc(row.get("ISO_TIME") or "")
        lat = parse_float_or_none(row.get("LAT"), min_val=-90.0, max_val=90.0)
        lon_raw = parse_float_or_none(row.get("LON"), min_val=-360.0, max_val=360.0)
        if not obs_iso or lat is None or lon_raw is None:
            continue
        lon = normalize_longitude(lon_raw)

        wind_kts, period, agency = _resolve_agency_and_wind(row)
        wind_kmh = round(wind_kts * 1.852, 1) if wind_kts is not None else None
        pres = parse_float_or_none(row.get("WMO_PRES") or row.get("USA_PRES"), min_val=800.0, max_val=1060.0)

        dedup_key = (sid, obs_iso, agency)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        season_str = (row.get("SEASON") or obs_iso[:4]).strip()
        season = int(season_str) if season_str.isdigit() else int(obs_iso[:4])
        raw_basin = (row.get("BASIN") or "Global").strip()
        basin = BASIN_MAP.get(raw_basin, raw_basin)
        name = (row.get("NAME") or "UNNAMED").strip().title()

        records.append(
            HistoricalObservationRecord(
                storm_id=sid,
                season_year=season,
                name=name,
                basin=basin,
                observation_time=obs_iso,
                latitude=round(lat, 4),
                longitude=lon,
                wind_kts=wind_kts,
                wind_kmh=wind_kmh,
                wind_averaging_period=period,
                pressure_hpa=pres,
                source_agency=agency,
                source_dataset="IBTrACS_v04r01",
            )
        )

    records.sort(key=lambda r: (r.storm_id, r.observation_time))
    return records


def ingest_hurdat2_lines(lines: Iterable[str], basin_name: str = "North Atlantic") -> List[HistoricalObservationRecord]:
    """
    Parse NHC HURDAT2 best-track format (header line + 6-hourly fix lines) deterministically.
    Uses official 1-min wind averaging period and treats -999/-99 as missing (None).
    """
    records: List[HistoricalObservationRecord] = []
    seen_keys = set()
    curr_id = ""
    curr_name = ""

    for raw_line in lines:
        parts = [p.strip() for p in raw_line.strip().split(",")]
        if len(parts) < 3:
            continue
        # Header format: AL092023, HAROLD, 25,
        if len(parts) <= 5 and len(parts[0]) >= 8 and parts[0][:2].isalpha():
            curr_id = parts[0].upper()
            curr_name = (parts[1] or "UNNAMED").title()
            continue

        if not curr_id or len(parts) < 8:
            continue
        date_s, time_s = parts[0], parts[1]
        if len(date_s) != 8 or len(time_s) != 4:
            continue
        try:
            dt = datetime.strptime(f"{date_s}{time_s}", "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue

        lat_s, lon_s = parts[4], parts[5]
        try:
            lat = float(lat_s[:-1]) * (-1.0 if lat_s.endswith("S") else 1.0)
            lon = float(lon_s[:-1]) * (-1.0 if lon_s.endswith("W") else 1.0)
        except ValueError:
            continue
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        wind_kts = parse_float_or_none(parts[6], min_val=0.0, max_val=250.0)
        pres = parse_float_or_none(parts[7], min_val=800.0, max_val=1060.0)
        obs_iso = dt.isoformat()
        dedup_key = (curr_id, obs_iso, "NOAA NHC HURDAT2")
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        records.append(
            HistoricalObservationRecord(
                storm_id=curr_id,
                season_year=dt.year,
                name=curr_name,
                basin=basin_name,
                observation_time=obs_iso,
                latitude=round(lat, 4),
                longitude=normalize_longitude(lon),
                wind_kts=wind_kts,
                wind_kmh=round(wind_kts * 1.852, 1) if wind_kts is not None else None,
                wind_averaging_period="1min",
                pressure_hpa=pres,
                source_agency="NOAA NHC HURDAT2",
                source_dataset="HURDAT2",
            )
        )

    records.sort(key=lambda r: (r.storm_id, r.observation_time))
    return records


def export_verified_sqlite_observations(db_path: Path) -> List[HistoricalObservationRecord]:
    """
    Export verified observed fixes from SQLite `observed_track_fixes` (strictly excluding forecasts
    and unverified disturbances) for offline Phase 7 skill evaluation.
    """
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT o.canonical_id, c.name, c.basin, o.observation_time, o.latitude, o.longitude,
                   o.wind_speed, o.wind_averaging_period, o.pressure, o.source_agency
            FROM observed_track_fixes o
            JOIN cyclones c ON c.canonical_id = o.canonical_id
            WHERE c.is_disturbance = 0
            ORDER BY o.canonical_id ASC, o.observation_time ASC
            """
        ).fetchall()
        out: List[HistoricalObservationRecord] = []
        for r in rows:
            obs_iso = _parse_iso_utc(r["observation_time"])
            if not obs_iso:
                continue
            w_kmh = float(r["wind_speed"]) if r["wind_speed"] is not None else None
            w_kts = round(w_kmh / 1.852, 1) if w_kmh is not None else None
            out.append(
                HistoricalObservationRecord(
                    storm_id=r["canonical_id"],
                    season_year=int(obs_iso[:4]),
                    name=r["name"],
                    basin=r["basin"],
                    observation_time=obs_iso,
                    latitude=float(r["latitude"]),
                    longitude=float(r["longitude"]),
                    wind_kts=w_kts,
                    wind_kmh=w_kmh,
                    wind_averaging_period=r["wind_averaging_period"] or "1min",
                    pressure_hpa=float(r["pressure"]) if r["pressure"] is not None else None,
                    source_agency=r["source_agency"],
                    source_dataset="SQLite_Observed_Archive",
                )
            )
        return out
    finally:
        conn.close()
