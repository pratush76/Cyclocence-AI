"""
Official Warning-Center Cyclone Ingestion Service.

Provides real-time tropical cyclone telemetry directly from official meteorological agencies:
- NOAA NHC (National Hurricane Center) — Atlantic, Eastern Pacific, Central Pacific
- US Navy JTWC (Joint Typhoon Warning Center) — Western North Pacific, North Indian Ocean, Southern Hemisphere
- IMD (India Meteorological Department / RSMC New Delhi) — North Indian Ocean (Bay of Bengal & Arabian Sea)

STRICT REQUIREMENTS:
- NEVER generate fake coordinates or demo storms.
- If no cyclone is active in a basin, return an honest empty list.
- If a source fails, healthy sources continue unaffected (fail-open per provider).
- Stale records (>24h old) are automatically filtered out.
- Same storm reported across agencies is reliably deduplicated using canonical WMO identifiers.
- Maintain source observation timestamps and proper attribution.
"""

from __future__ import annotations

import asyncio
import calendar
import io
import logging
import math
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Tuple, Any

import httpx

from app.core.config import settings
from app.schemas.cyclone import ConePoint, Cyclone, CycloneTrack, ProviderStatus, TrackPoint

logger = logging.getLogger("cyclone_api.official_sources")

HTTP_TIMEOUT = 12.0
CACHE_TTL_ACTIVE_SECONDS = 300  # 5 minutes cache for successful upstream responses with active storms
CACHE_TTL_EMPTY_SECONDS = 30    # 30 seconds cache for empty responses to quickly recover from transient issues

# Official & Supplementary Endpoints
NHC_CURRENT_STORMS_URL = "https://www.nhc.noaa.gov/CurrentStorms.json"
NHC_GTWO_RSS_URL = "https://www.nhc.noaa.gov/gtwo.xml"
JTWC_RSS_FEED_URL = "https://www.metoc.navy.mil/jtwc/rss/jtwc.rss"
JTWC_ABPW_URL = "https://www.metoc.navy.mil/jtwc/products/abpwweb.txt"
JTWC_ABIO_URL = "https://www.metoc.navy.mil/jtwc/products/abioweb.txt"
IMD_RSMC_URL = "https://rsmcnewdelhi.imd.gov.in/index.php?lang=en"
IMD_GEOJSON_INDEX_URL = "https://dss.imd.gov.in/dwr_img/GIS/marine.php?action=cyclone_geojson_files"
JMA_TARGET_TC_URL = "https://www.jma.go.jp/bosai/typhoon/data/targetTc.json"
JMA_SPEC_URL_TEMPLATE = "https://www.jma.go.jp/bosai/typhoon/data/{tc_code}/specifications.json"
JMA_TYPHOON_INFO_URL = "https://www.jma.go.jp/bosai/information/data/typhoon.json"
GDACS_TC_RSS_URL = "https://www.gdacs.org/xml/rss_tc_7d.xml"
CIRA_RAMMB_INDEX_URL = "https://rammb-data.cira.colostate.edu/tc_realtime/index.asp"
BOM_WARNINGS_API_URL = "https://api.weather.bom.gov.au/v1/warnings"
BOM_CYCLONE_PORTAL_URL = "http://www.bom.gov.au/cyclone/"
MFR_CYCLONE_URL = "https://www.meteofrance.re/cyclone/"
FMS_NADI_URL = "https://www.met.gov.fj/"

USER_AGENT_HEADER = {"User-Agent": "CycloneAI/1.0 (https://cycloneai.org; official ingestion)"}

# In-memory cache
_official_cyclones_cache: Dict[str, dict] = {}
_jtwc_kmz_history_cache: Dict[str, List[TrackPoint]] = {}


def _get_cache(key: str) -> Optional[dict]:
    entry = _official_cyclones_cache.get(key)
    if entry:
        ttl = entry.get("ttl", CACHE_TTL_ACTIVE_SECONDS)
        if (time.time() - entry["timestamp"]) < ttl:
            return entry["data"]
    return None


def _set_cache(key: str, data: dict, ttl: float = CACHE_TTL_ACTIVE_SECONDS):
    _official_cyclones_cache[key] = {
        "data": data,
        "timestamp": time.time(),
        "ttl": ttl,
    }


def _invalidate_official_cache(key: str = "all_active_official_cyclones") -> None:
    """Clear consolidated in-memory cache cleanly so scheduled polls surface fresh data immediately."""
    _official_cyclones_cache.pop(key, None)


def _validate_coords(lat: float, lon: float) -> bool:
    """Validate latitude [-90, 90] and longitude [-180, 180]."""
    if lat is None or lon is None:
        return False
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False
    if math.isnan(lat) or math.isnan(lon) or math.isinf(lat) or math.isinf(lon):
        return False
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance between two coordinates in kilometers."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 6371.0088 * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def normalize_canonical_id(raw_id: str, year: Optional[int] = None) -> str:
    """
    Normalize storm IDs to canonical WMO format: {BasinCode}{Number}{Year}.
    e.g. 27W -> WP272026, 20E -> EP202026, 09L -> AL092026, SH0527 -> SH052027.
    """
    if not raw_id:
        return "UNKNOWN"
    raw = raw_id.strip().upper()
    current_year = year or datetime.now(timezone.utc).year

    # Check for short JTWC code: e.g. 27W, 20E, 15E, 01B, 04S, 93P
    m = re.match(r"^([0-9]{1,2})([A-Z])$", raw)
    if m:
        num, letter = m.groups()
        basin_prefix = {
            "W": "WP",
            "E": "EP",
            "C": "CP",
            "L": "AL",
            "A": "IO",
            "B": "IO",
            "S": "SH",
            "P": "SH",
            "U": "SH",
        }.get(letter, letter)
        return f"{basin_prefix}{int(num):02d}{current_year}"

    # Check for 2-digit year ID like SH0527 -> SH052027 or WP0226 -> WP022026
    m_short = re.match(r"^([A-Z]{2})([0-9]{2})([0-9]{2})$", raw)
    if m_short:
        bprefix, num, yy = m_short.groups()
        return f"{bprefix}{num}{2000 + int(yy)}"

    # Check for standard agency IDs like AL092026, EP202026, SH052027
    m2 = re.match(r"^([A-Z]{2})([0-9]{2})([0-9]{4})$", raw)
    if m2:
        return raw

    return raw


def extract_jtwc_season_year(url_or_stem: str, fallback_year: Optional[int] = None) -> int:
    """
    Infer tropical cyclone season year from JTWC storm file stems such as 'sh0527web.txt' -> 2027.
    Preserves Southern Hemisphere season-year conventions (e.g. Dec 2026 SH storms belong to 2027 season).
    """
    if url_or_stem:
        m = re.search(r"(?:^|/)(?:wp|ep|cp|al|io|sh)[0-9]{2}([0-9]{2})(?:web\.txt|\.kmz|$)", url_or_stem.lower())
        if m:
            return 2000 + int(m.group(1))
    return fallback_year or datetime.now(timezone.utc).year


def parse_utc_timestamp(raw_ts: Optional[str]) -> Optional[datetime]:
    """Parse ISO-8601, RFC-2822, or common agency UTC timestamp strings without falling back to now()."""
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    s = raw_ts.strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M UTC",
        "%Y-%m-%d %H:%M",
        "%d/%m/%Y %H:%M",
        "%I:%M %p %Z %a %b %d %Y",
        "%H:%M UTC %a %b %d %Y",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def normalize_wind_to_1min_kmh(wind_kmh: Optional[float], averaging_period: str) -> Optional[float]:
    """
    Convert 10-min or 3-min sustained winds to approximate 1-min equivalents (WMO operational factors:
    10-min ≈ 0.88 * 1-min; 3-min ≈ 0.93 * 1-min) while leaving provider raw wind_speed untouched.
    """
    if wind_kmh is None:
        return None
    period = (averaging_period or "1min").lower()
    if period == "10min":
        return round(float(wind_kmh) / 0.88, 1)
    if period == "3min":
        return round(float(wind_kmh) / 0.93, 1)
    return round(float(wind_kmh), 1)


DISPLAY_INTENSITY_BANDS: List[Dict[str, Any]] = [
    {
        "code": "STY",
        "label": "Super Typhoon",
        "wind_range_label": "≥185 km/h",
        "min_wind_kmh": 185.0,
        "max_wind_kmh": None,
        "color": "#a855f7",
    },
    {
        "code": "TY",
        "label": "Typhoon",
        "wind_range_label": "118–184 km/h",
        "min_wind_kmh": 118.0,
        "max_wind_kmh": 184.9,
        "color": "#ef4444",
    },
    {
        "code": "STS",
        "label": "Severe Tropical Storm",
        "wind_range_label": "89–117 km/h",
        "min_wind_kmh": 89.0,
        "max_wind_kmh": 117.9,
        "color": "#f97316",
    },
    {
        "code": "TS",
        "label": "Tropical Storm",
        "wind_range_label": "62–88 km/h",
        "min_wind_kmh": 62.0,
        "max_wind_kmh": 88.9,
        "color": "#eab308",
    },
    {
        "code": "TD",
        "label": "Tropical Depression",
        "wind_range_label": "≤61 km/h",
        "min_wind_kmh": 0.0,
        "max_wind_kmh": 61.9,
        "color": "#06b6d4",
    },
]

_BAND_LABEL_BY_CODE: Dict[str, str] = {b["code"]: b["label"] for b in DISPLAY_INTENSITY_BANDS}
_BAND_LABEL_BY_CODE["UNKNOWN"] = "Unknown Intensity"

WIND_NORMALIZATION_POLICY: Dict[str, Any] = {
    "display_scale": "1-minute sustained wind equivalent (km/h)",
    "conversion_factors": {
        "1min": {"factor": 1.0, "method": "direct_1min", "agencies": ["NOAA NHC", "US Navy JTWC"]},
        "3min": {"factor": 0.93, "method": "wmo_factor_3min_to_1min", "formula": "wind_3min / 0.93", "agencies": ["IMD RSMC New Delhi"]},
        "10min": {"factor": 0.88, "method": "wmo_factor_10min_to_1min", "formula": "wind_10min / 0.88", "agencies": ["JMA RSMC Tokyo", "Australian BoM", "Météo-France RSMC La Réunion", "RSMC Nadi / Fiji"]},
    },
    "missing_wind_rule": "Retains null wind; maps official agency classification if explicit, otherwise 'UNKNOWN' (never defaults null wind to TD).",
}


def _map_agency_classification_to_band(agency_classification: Optional[str]) -> Optional[str]:
    """Map explicit official agency classification labels to a normalized 5-tier display code without guessing."""
    raw = (agency_classification or "").strip().upper()
    if not raw:
        return None
    if any(tok in raw for tok in ("SUPER TYPHOON", "SUPER CYCLONIC STORM", "CATEGORY 5", "CAT 5", "CATEGORY 4", "CAT 4")) or re.search(r"\b(STY|SUCS)\b", raw):
        return "STY"
    if (
        any(tok in raw for tok in ("VERY SEVERE CYCLONIC", "EXTREMELY SEVERE CYCLONIC", "INTENSE TROPICAL CYCLONE", "TYPHOON", "HURRICANE", "CATEGORY 1", "CATEGORY 2", "CATEGORY 3", "CAT 1", "CAT 2", "CAT 3"))
        or re.search(r"\b(TY|HU|MH|VSCS|ESCS)\b", raw)
    ):
        return "TY"
    if any(tok in raw for tok in ("SEVERE TROPICAL STORM", "SEVERE CYCLONIC STORM")) or re.search(r"\b(STS|SCS)\b", raw):
        return "STS"
    if any(tok in raw for tok in ("TROPICAL STORM", "CYCLONIC STORM", "MODERATE TROPICAL STORM", "SUBTROPICAL STORM")) or re.search(r"\b(TS|CS|SS)\b", raw):
        return "TS"
    if any(tok in raw for tok in ("TROPICAL DEPRESSION", "DEEP DEPRESSION", "SUBTROPICAL DEPRESSION", "TROPICAL LOW", "POTENTIAL TROPICAL CYCLONE", "DEPRESSION")) or re.search(r"\b(TD|DD|PTC|SD|D)\b", raw):
        return "TD"
    return None


def classify_cyclone_intensity(
    wind_speed_kmh: Optional[float],
    averaging_period: str = "1min",
    agency_classification: Optional[str] = None,
    classification_source: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Scientifically normalize wind averaging period and determine display intensity category:
    TD (<=61), TS (62-88), STS (89-117), TY (118-184), STY (>=185), or UNKNOWN.
    Never overwrites raw wind speed and never classifies null wind as TD unless explicit agency label says TD.
    """
    period = (averaging_period or "1min").lower()
    norm_1min: Optional[float] = None
    method = "unavailable"

    if wind_speed_kmh is not None and wind_speed_kmh >= 0:
        norm_1min = normalize_wind_to_1min_kmh(wind_speed_kmh, period)
        if period == "3min":
            method = "wmo_factor_3min_to_1min"
        elif period == "10min":
            method = "wmo_factor_10min_to_1min"
        else:
            method = "direct_1min"

        if norm_1min is not None:
            if norm_1min >= 185.0:
                code = "STY"
            elif norm_1min >= 118.0:
                code = "TY"
            elif norm_1min >= 89.0:
                code = "STS"
            elif norm_1min >= 62.0:
                code = "TS"
            else:
                code = "TD"
            return {
                "normalized_category": code,
                "normalized_category_label": _BAND_LABEL_BY_CODE[code],
                "wind_speed_1min_kmh": norm_1min,
                "wind_normalization_method": method,
                "classification_source": classification_source,
            }

    mapped = _map_agency_classification_to_band(agency_classification)
    if mapped:
        return {
            "normalized_category": mapped,
            "normalized_category_label": _BAND_LABEL_BY_CODE[mapped],
            "wind_speed_1min_kmh": None,
            "wind_normalization_method": "agency_classification_only",
            "classification_source": classification_source,
        }

    return {
        "normalized_category": "UNKNOWN",
        "normalized_category_label": _BAND_LABEL_BY_CODE["UNKNOWN"],
        "wind_speed_1min_kmh": None,
        "wind_normalization_method": "unavailable",
        "classification_source": classification_source,
    }


def enrich_cyclone_intensity(cyc: Cyclone) -> Cyclone:
    """Populate normalized intensity metadata on a Cyclone and its TrackPoints while preserving native agency values."""
    period = (cyc.wind_averaging_period or "1min").lower()
    src = cyc.classification_source or cyc.agency or cyc.source
    info = classify_cyclone_intensity(
        wind_speed_kmh=cyc.wind_speed,
        averaging_period=period,
        agency_classification=cyc.category,
        classification_source=src,
    )
    cyc.normalized_category = info["normalized_category"]
    cyc.normalized_category_label = info["normalized_category_label"]
    cyc.wind_speed_1min_kmh = info["wind_speed_1min_kmh"]
    cyc.wind_normalization_method = info["wind_normalization_method"]
    cyc.classification_source = info["classification_source"]

    if cyc.original_wind_value is None and cyc.wind_speed is not None:
        cyc.original_wind_value = round(float(cyc.wind_speed), 1)
        cyc.original_wind_unit = cyc.original_wind_unit or "km/h"

    if not cyc.is_disturbance and not cyc.is_supplementary:
        if cyc.normalized_category == "TD":
            cyc.classification_tier = "tropical_depression"
        elif cyc.name and not re.match(r"^(System|Depression|Invest|JMA|NHC)\b", cyc.name, re.I):
            cyc.classification_tier = "official_named_cyclone"
        else:
            cyc.classification_tier = "tropical_storm_or_cyclone"

    for pt in cyc.past_track or []:
        pt_info = classify_cyclone_intensity(
            wind_speed_kmh=pt.wind_speed,
            averaging_period=period,
            agency_classification=pt.classification or cyc.category,
            classification_source=src,
        )
        pt.normalized_category = pt_info["normalized_category"]
    for pt in cyc.forecast_track or []:
        pt_info = classify_cyclone_intensity(
            wind_speed_kmh=pt.wind_speed,
            averaging_period=period,
            agency_classification=pt.classification,
            classification_source=src,
        )
        pt.normalized_category = pt_info["normalized_category"]
    return cyc


def _strip_storm_year_suffix(name: str) -> str:
    """Strip trailing '-26' / '-27' style aggregator suffixes from cyclone names (e.g. BERTRAND-27 -> BERTRAND)."""
    if not name:
        return ""
    return re.sub(r"-[0-9]{2,4}$", "", name.strip().upper())


def _canonical_id_aliases(cyc: Cyclone) -> List[str]:
    """Return canonical ID aliases for safe cross-agency matching (including SH season-year equivalence)."""
    aliases: List[str] = []
    for raw in (cyc.id, cyc.canonical_id, cyc.original_id):
        if raw:
            norm = normalize_canonical_id(raw)
            if norm not in aliases:
                aliases.append(norm)
            m = re.match(r"^(SH)([0-9]{2})(20[0-9]{2})$", norm)
            if m:
                prefix, num, yr = m.groups()
                alt_prev = f"{prefix}{num}{int(yr) - 1}"
                alt_next = f"{prefix}{num}{int(yr) + 1}"
                aliases.extend([alt_prev, alt_next])
    return aliases


def _resolve_jtwc_month_day(day: int, hour: int, minute: int, ref_dt: datetime) -> datetime:
    """Resolve a DD/HH(MM)Z timestamp to the calendar date closest to ref_dt across month boundaries."""
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    candidates: List[datetime] = []
    for month_offset in (-1, 0, 1):
        month_idx = ref_dt.month - 1 + month_offset
        year = ref_dt.year + month_idx // 12
        month = (month_idx % 12) + 1
        max_day = calendar.monthrange(year, month)[1]
        if 1 <= day <= max_day:
            candidates.append(datetime(year, month, day, hour, minute, 0, tzinfo=timezone.utc))
    if not candidates:
        return ref_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return min(candidates, key=lambda cand: abs((cand - ref_dt).total_seconds()))


def parse_jtwc_z_time(z_time: str, ref_dt: Optional[datetime] = None) -> str:
    """Parse JTWC DDHHMMZ time into ISO 8601 UTC string."""
    if not ref_dt:
        ref_dt = datetime.now(timezone.utc)
    try:
        clean = z_time.strip().upper().replace("Z", "")
        day = int(clean[:2])
        hour = int(clean[2:4])
        minute = int(clean[4:6]) if len(clean) >= 6 else 0
        dt = _resolve_jtwc_month_day(day, hour, minute, ref_dt)
        return dt.isoformat()
    except Exception:
        return ref_dt.isoformat()


def parse_jtwc_kmz_timestamp(name_text: str, ref_dt: datetime) -> Optional[datetime]:
    """
    Parse a JTWC KMZ placemark timestamp strictly into a UTC-aware datetime.
    Supports:
    - Historical Best Track format: YYMMDDHHZ (e.g. '26121506Z')
    - Warning/Forecast format: DD/HHZ (e.g. '15/12Z ... - 65 knots')
    Returns None for invalid dates/times or non-timestamp placemarks; never substitutes now().
    """
    if not name_text:
        return None
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)

    clean = name_text.strip()

    # 1. Exact historical best-track YYMMDDHHZ format (e.g. 26121506Z -> 2026-12-15T06:00:00+00:00)
    m_hist = re.fullmatch(r"([0-9]{2})([0-9]{2})([0-9]{2})([0-9]{2})Z", clean, re.IGNORECASE)
    if m_hist:
        yy, month, day, hour = (int(g) for g in m_hist.groups())
        try:
            return datetime(2000 + yy, month, day, hour, 0, 0, tzinfo=timezone.utc)
        except ValueError:
            return None

    # 2. Warning/Forecast DD/HHZ format (e.g. '15/12Z (... - 65 knots)' or '16/00Z - 45 knots')
    m_ddhh = re.search(r"(?:^|\b)([0-9]{2})/([0-9]{2})Z(?:\b|$)", clean, re.IGNORECASE)
    if m_ddhh:
        day = int(m_ddhh.group(1))
        hour = int(m_ddhh.group(2))
        if not (1 <= day <= 31 and 0 <= hour <= 23):
            return None
        if "knot" not in clean.lower() and not re.search(r"\bkt\b", clean, re.IGNORECASE) and not re.fullmatch(r"[0-9]{2}/[0-9]{2}Z", clean, re.IGNORECASE):
            return None
        resolved = _resolve_jtwc_month_day(day, hour, 0, ref_dt)
        if resolved.day != day:
            return None
        return resolved

    return None


def parse_jtwc_wind_kmh(name_text: str, desc_text: str = "") -> Optional[float]:
    """
    Extract sustained wind intensity in knots from JTWC KMZ placemark description or name
    and convert accurately to km/h (1 knot = 1.852 km/h).
    Returns None if no historical wind intensity is present (never substitutes current wind).
    """
    patterns = (
        r"(?:Intensity\s*:|MAX\s+SUSTAINED\s+WINDS?\s*[-:]?|WINDS?\s*[-:]?)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:knots?|kts?)",
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:knots?|kts?)\b",
    )
    for text in (desc_text or "", name_text or ""):
        if not text:
            continue
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                kts = float(m.group(1))
                if 0.0 <= kts <= 350.0:
                    return round(kts * 1.852, 1)
    return None


def _extract_kmz_point_coords(placemark: ET.Element) -> Optional[Tuple[float, float]]:
    """
    Extract validated (lat, lon) from a <Placemark>'s <Point><coordinates> element.
    Returns None for LineString/Polygon/Swath placemarks or invalid coordinates.
    """
    for child in placemark:
        ctag = child.tag.split("}")[-1]
        if ctag == "Point":
            for pchild in child:
                if pchild.tag.split("}")[-1] == "coordinates" and pchild.text:
                    parts = pchild.text.strip().split(",")
                    if len(parts) >= 2:
                        try:
                            lon = float(parts[0])
                            lat = float(parts[1])
                            if _validate_coords(lat, lon):
                                return lat, lon
                        except ValueError:
                            return None
    return None


def parse_jtwc_kmz_past_track(kml_text: str, warning_dt: datetime) -> List[TrackPoint]:
    """
    Parse genuine historical observation points (<= warning_dt) from JTWC KML content.
    Strictly excludes future forecast coordinates (> warning_dt) and non-Point geometries.
    """
    if not kml_text or not kml_text.strip():
        return []
    if warning_dt.tzinfo is None:
        warning_dt = warning_dt.replace(tzinfo=timezone.utc)

    try:
        root = ET.fromstring(kml_text)
    except ET.ParseError as exc:
        logger.warning(f"Failed parsing JTWC KML XML: {exc}")
        return []

    by_ts: Dict[datetime, TrackPoint] = {}
    for elem in root.iter():
        if elem.tag.split("}")[-1] != "Placemark":
            continue

        p_name = ""
        p_desc = ""
        for child in elem:
            ctag = child.tag.split("}")[-1]
            if ctag == "name" and child.text:
                p_name = child.text.strip()
            elif ctag == "description" and child.text:
                p_desc = child.text

        coords = _extract_kmz_point_coords(elem)
        if coords is None:
            continue

        p_dt = parse_jtwc_kmz_timestamp(p_name, warning_dt)
        if p_dt is None or p_dt > warning_dt:
            continue

        p_lat, p_lon = coords
        p_wind_kmh = parse_jtwc_wind_kmh(p_name, p_desc)
        candidate = TrackPoint(
            latitude=p_lat,
            longitude=p_lon,
            timestamp=p_dt.isoformat(),
            wind_speed=p_wind_kmh,
            classification=p_name or None,
        )

        existing = by_ts.get(p_dt)
        if existing is None:
            by_ts[p_dt] = candidate
        else:
            # Prefer point with extracted wind speed and richer classification label
            existing_score = (1 if existing.wind_speed is not None else 0, len(existing.classification or ""))
            cand_score = (1 if candidate.wind_speed is not None else 0, len(candidate.classification or ""))
            if cand_score > existing_score:
                by_ts[p_dt] = candidate

    return [pt for _, pt in sorted(by_ts.items(), key=lambda item: item[0])]


def _merge_jtwc_past_and_warning(
    kmz_points: List[TrackPoint],
    lat: float,
    lon: float,
    last_updated: str,
    warning_dt: datetime,
    wind_kmh: Optional[float],
    classification: str,
) -> List[TrackPoint]:
    """
    Merge KMZ historical points (<= warning_dt) with the current warning fix,
    preserving chronological order and avoiding duplicates at the same timestamp.
    """
    if warning_dt.tzinfo is None:
        warning_dt = warning_dt.replace(tzinfo=timezone.utc)

    items: List[Tuple[datetime, TrackPoint]] = []
    for pt in kmz_points:
        try:
            dt = datetime.fromisoformat(pt.timestamp.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt <= warning_dt:
                items.append((dt, pt))
        except ValueError:
            continue

    if all(abs((warning_dt - dt).total_seconds()) > 1800 for dt, _ in items):
        items.append((
            warning_dt,
            TrackPoint(
                latitude=lat,
                longitude=lon,
                timestamp=last_updated,
                wind_speed=wind_kmh,
                classification=classification,
            ),
        ))

    items.sort(key=lambda pair: pair[0])
    return [pt for _, pt in items]


async def _fetch_jtwc_kmz_bytes(
    client: httpx.AsyncClient,
    kmz_url: str,
    timeout_seconds: Optional[float] = None,
    max_retries: Optional[int] = None,
    total_budget_seconds: Optional[float] = None,
) -> Optional[bytes]:
    """
    Fetch a JTWC KMZ archive under a strict overall request-time budget.
    Clamps per-attempt timeouts and backoff sleeps so total elapsed time never exceeds budget.
    """
    timeout = float(timeout_seconds if timeout_seconds is not None else settings.jtwc_kmz_timeout_seconds)
    retries = max(0, int(max_retries if max_retries is not None else settings.jtwc_kmz_max_retries))
    budget = float(total_budget_seconds if total_budget_seconds is not None else settings.jtwc_kmz_total_budget_seconds)
    deadline = time.monotonic() + max(0.05, budget)

    for attempt in range(retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            logger.warning(f"JTWC KMZ overall time budget ({budget:.1f}s) exhausted before attempt {attempt + 1} for {kmz_url}")
            break

        attempt_timeout = max(0.05, min(timeout, remaining))
        try:
            kmz_resp = await client.get(kmz_url, timeout=attempt_timeout)
            if kmz_resp.status_code == 200:
                return kmz_resp.content
            if 400 <= kmz_resp.status_code < 500:
                logger.warning(f"JTWC KMZ returned HTTP {kmz_resp.status_code} for {kmz_url}")
                return None
            logger.warning(f"JTWC KMZ returned HTTP {kmz_resp.status_code} (attempt {attempt + 1}/{retries + 1})")
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RequestError) as exc:
            logger.warning(f"JTWC KMZ fetch error for {kmz_url} (attempt {attempt + 1}/{retries + 1}): {exc}")
        except Exception as exc:
            logger.warning(f"Unexpected error fetching JTWC KMZ {kmz_url}: {exc}")
            return None

        if attempt < retries:
            remaining_after = deadline - time.monotonic()
            sleep_dur = min(0.8, remaining_after - 0.05)
            if sleep_dur <= 0.0:
                logger.warning(f"JTWC KMZ time budget ({budget:.1f}s) exhausted; skipping further retries for {kmz_url}")
                break
            await asyncio.sleep(sleep_dur)

    return None


# ─────────────────────────────────────────────────────────────────────────────
# 1. NOAA NHC (NATIONAL HURRICANE CENTER) INGESTION
# ─────────────────────────────────────────────────────────────────────────────

def _extract_kml_text_from_kmz_bytes(kmz_bytes: bytes) -> Optional[str]:
    """Extract primary KML XML document from a KMZ zip archive safely."""
    try:
        with zipfile.ZipFile(io.BytesIO(kmz_bytes)) as z:
            kml_files = [n for n in z.namelist() if n.endswith(".kml")]
            if kml_files:
                return z.read(kml_files[0]).decode("utf-8", errors="ignore")
    except zipfile.BadZipFile:
        return None
    return None


def _parse_kml_placemarks(
    kml_content: str,
    ref_dt: Optional[datetime] = None,
    mode: str = "all",
) -> List[TrackPoint]:
    """
    Parse KML Point placemarks from NHC Best Track or Forecast Track KMZ.
    Strictly parses authentic UTC timestamps without substituting current system time.
    mode: "all" | "past" (<= ref_dt) | "forecast" (> ref_dt).
    """
    track_points: List[TrackPoint] = []
    if not kml_content or not kml_content.strip():
        return track_points
    try:
        root = ET.fromstring(kml_content)
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag != "Placemark":
                continue

            name_text = ""
            desc_text = ""
            when_text = ""
            ext_fields: Dict[str, str] = {}
            coords_text = ""

            for child in elem:
                ctag = child.tag.split("}")[-1]
                if ctag == "name" and child.text:
                    name_text = child.text.strip()
                elif ctag == "description" and child.text:
                    desc_text = child.text
                elif ctag == "TimeStamp":
                    for tchild in child:
                        if tchild.tag.split("}")[-1] == "when" and tchild.text:
                            when_text = tchild.text.strip()
                elif ctag == "ExtendedData":
                    for dnode in child.iter():
                        if dnode.tag.split("}")[-1] in ("Data", "SimpleData"):
                            k = dnode.attrib.get("name", "")
                            val = "".join(dnode.itertext()).strip()
                            if k and val:
                                ext_fields[k.lower()] = val
                elif ctag in ("coordinates", "Point"):
                    if ctag == "coordinates" and child.text:
                        coords_text = child.text.strip()
                    else:
                        for pchild in child:
                            if pchild.tag.split("}")[-1] == "coordinates" and pchild.text:
                                coords_text = pchild.text.strip()

            if not coords_text:
                continue
            parts = coords_text.split(",")
            if len(parts) < 2:
                continue
            try:
                lon = float(parts[0])
                lat = float(parts[1])
            except ValueError:
                continue
            if not _validate_coords(lat, lon):
                continue

            # Resolve genuine UTC timestamp (ExtendedData -> TimeStamp -> name -> skip if missing)
            candidate_dt: Optional[datetime] = None
            for raw_candidate in (
                when_text,
                ext_fields.get("validtime"),
                ext_fields.get("datetime"),
                ext_fields.get("dtg"),
                name_text,
            ):
                if not raw_candidate:
                    continue
                candidate_dt = parse_utc_timestamp(raw_candidate)
                if candidate_dt is None and ref_dt is not None:
                    candidate_dt = parse_jtwc_kmz_timestamp(raw_candidate, ref_dt)
                if candidate_dt is not None:
                    break

            if candidate_dt is None:
                continue
            if ref_dt is not None:
                ref_utc = ref_dt if ref_dt.tzinfo else ref_dt.replace(tzinfo=timezone.utc)
                if mode == "past" and candidate_dt > ref_utc:
                    continue
                if mode == "forecast" and candidate_dt <= ref_utc:
                    continue

            wind_kmh = None
            if ext_fields.get("maxwind"):
                mw_m = re.search(r"(\d+(?:\.\d+)?)", str(ext_fields["maxwind"]))
                if mw_m:
                    wind_kmh = round(float(mw_m.group(1)) * 1.852, 1)
            elif desc_text:
                kt_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:kts?|knots?)\b", desc_text, re.I)
                if kt_m:
                    wind_kmh = round(float(kt_m.group(1)) * 1.852, 1)

            pres_hpa = None
            if desc_text:
                mb_m = re.search(r"(\d{3,4})\s*(?:mb|hpa)\b", desc_text, re.I)
                if mb_m:
                    pres_hpa = float(mb_m.group(1))

            track_points.append(
                TrackPoint(
                    latitude=lat,
                    longitude=lon,
                    timestamp=candidate_dt.isoformat(),
                    wind_speed=wind_kmh,
                    pressure=pres_hpa,
                    classification=name_text or ext_fields.get("stormtype") or None,
                )
            )
    except Exception as e:
        logger.warning(f"Error parsing KML placemarks: {e}")

    track_points.sort(key=lambda pt: pt.timestamp)
    return track_points


def _parse_kml_polygon_cone(kml_content: str) -> List[ConePoint]:
    """Extract validated official uncertainty cone polygon vertices from NHC forecastCone KMZ."""
    cone: List[ConePoint] = []
    if not kml_content or not kml_content.strip():
        return cone
    try:
        root = ET.fromstring(kml_content)
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "Polygon":
                for coord_node in elem.iter():
                    if coord_node.tag.split("}")[-1] == "coordinates" and coord_node.text:
                        for token in coord_node.text.strip().split():
                            parts = token.split(",")
                            if len(parts) >= 2:
                                try:
                                    lon, lat = float(parts[0]), float(parts[1])
                                    if _validate_coords(lat, lon):
                                        cone.append(ConePoint(latitude=lat, longitude=lon))
                                except ValueError:
                                    continue
                        if cone:
                            return cone
    except Exception as e:
        logger.warning(f"Error parsing KML cone polygon: {e}")
    return cone


def _parse_nhc_gtwo_metadata(xml_text: str) -> Tuple[Optional[str], List[Cyclone], Optional[str]]:
    """
    Parse NOAA NHC Graphical Tropical Weather Outlook (gtwo.xml).
    Returns (pub_date_iso, geo_located_disturbances, summary_note).
    """
    disturbances: List[Cyclone] = []
    pub_iso: Optional[str] = None
    if not xml_text or not xml_text.strip():
        return None, [], None
    try:
        root = ET.fromstring(xml_text)
        channel = root.find("channel")
        if channel is not None:
            pub_raw = channel.findtext("lastBuildDate") or channel.findtext("pubDate")
            pub_dt = parse_utc_timestamp(pub_raw)
            if pub_dt:
                pub_iso = pub_dt.isoformat()

        outlooks: List[str] = []
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            desc = (item.findtext("description") or "").strip()
            plain = re.sub(r"<[^>]+>", " ", desc)
            plain = re.sub(r"\s+", " ", plain).strip()
            if title:
                outlooks.append(title)
            # Only create map markers if genuine georss coordinates exist on an outlook item
            georss = None
            for ch in item:
                if ch.tag.split("}")[-1] == "point" and ch.text:
                    georss = ch.text.strip()
                    break
            if georss:
                coords = georss.split()
                if len(coords) >= 2:
                    try:
                        lat, lon = float(coords[0]), float(coords[1])
                        if _validate_coords(lat, lon):
                            obs_iso = pub_iso or datetime.now(timezone.utc).isoformat()
                            link = (item.findtext("link") or "").lower()
                            basin = "Eastern Pacific" if "epac" in link else ("Central Pacific" if "cpac" in link else "North Atlantic")
                            dist_id = f"NHC_GTWO_{basin.split()[0].upper()}_{abs(int(lat*10))}"
                            disturbances.append(
                                Cyclone(
                                    id=dist_id,
                                    canonical_id=dist_id,
                                    original_id=title or dist_id,
                                    name=title or "NHC Tropical Outlook Area",
                                    basin=basin,
                                    status="Developing Disturbance",
                                    agency="NOAA NHC",
                                    classification_tier="developing_disturbance",
                                    is_disturbance=True,
                                    wind_averaging_period="1min",
                                    latitude=lat,
                                    longitude=lon,
                                    wind_speed=None,
                                    last_updated=obs_iso,
                                    observation_time=obs_iso,
                                    advisory_issue_time=pub_iso or obs_iso,
                                    source="NOAA NHC GTWO",
                                    category="Tropical Weather Outlook",
                                )
                            )
                    except ValueError:
                        pass
        note = "; ".join(outlooks[:3]) if outlooks else None
        return pub_iso, disturbances, note
    except Exception as exc:
        logger.warning(f"Error parsing NHC GTWO RSS: {exc}")
        return None, [], None


async def fetch_nhc_bundle() -> Tuple[List[Cyclone], List[Cyclone], ProviderStatus]:
    """
    Fetch active storms and outlooks directly from NOAA NHC official feeds.
    Covers North Atlantic, Eastern Pacific, and Central Pacific.
    """
    retrieved_at = datetime.now(timezone.utc).isoformat()
    cyclones: List[Cyclone] = []
    disturbances: List[Cyclone] = []
    advisory_issue_time: Optional[str] = None
    basins = ["North Atlantic", "Eastern Pacific", "Central Pacific"]

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=USER_AGENT_HEADER, follow_redirects=True) as client:
            storm_task = client.get(NHC_CURRENT_STORMS_URL)
            gtwo_task = client.get(NHC_GTWO_RSS_URL)
            resp, gtwo_resp = await asyncio.gather(storm_task, gtwo_task, return_exceptions=True)

            if isinstance(gtwo_resp, httpx.Response) and gtwo_resp.status_code == 200:
                advisory_issue_time, gtwo_dists, gtwo_note = _parse_nhc_gtwo_metadata(gtwo_resp.text)
                disturbances.extend(gtwo_dists)
            else:
                gtwo_note = None

            if isinstance(resp, Exception):
                status_code = "timed_out" if isinstance(resp, httpx.TimeoutException) else "unavailable"
                return [], disturbances, ProviderStatus(
                    provider="NOAA NHC",
                    status=status_code,
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    endpoint=NHC_CURRENT_STORMS_URL,
                    detail=str(resp),
                )

            if resp.status_code != 200:
                logger.warning(f"NOAA NHC returned status {resp.status_code}")
                return [], disturbances, ProviderStatus(
                    provider="NOAA NHC",
                    status="unavailable",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    endpoint=NHC_CURRENT_STORMS_URL,
                    detail=f"HTTP {resp.status_code}",
                )

            data = resp.json()
            active_storms = data.get("activeStorms", [])
            if not active_storms:
                logger.info("NOAA NHC: No active storms reported in feed")
                st = "operational_disturbances" if disturbances else "operational_no_storms"
                return [], disturbances, ProviderStatus(
                    provider="NOAA NHC",
                    status=st,
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    disturbance_count=len(disturbances),
                    endpoint=NHC_CURRENT_STORMS_URL,
                    detail=gtwo_note or "No active hurricanes or tropical storms in Atlantic/EPAC/CPAC",
                )

            for storm in active_storms:
                storm_id = storm.get("id", "").strip().upper()
                storm_name = storm.get("name", "").strip().title()
                classification = storm.get("classification", "").strip().upper()
                if not storm_id:
                    continue

                basin_code = storm_id[:2].upper()
                if basin_code in ("AL", "AT"):
                    basin = "North Atlantic"
                elif basin_code in ("EP", "CP"):
                    basin = "Eastern Pacific" if basin_code == "EP" else "Central Pacific"
                else:
                    basin = "Global (NHC)"

                lat = storm.get("latitudeNumeric")
                if lat is None:
                    raw_lat = str(storm.get("latitude", "")).strip()
                    m_lat = re.match(r"^([0-9.]+)([NS])$", raw_lat)
                    if m_lat:
                        lat = float(m_lat.group(1)) * (-1 if m_lat.group(2) == "S" else 1)
                    else:
                        try:
                            lat = float(raw_lat)
                        except ValueError:
                            continue

                lon = storm.get("longitudeNumeric")
                if lon is None:
                    raw_lon = str(storm.get("longitude", "")).strip()
                    m_lon = re.match(r"^([0-9.]+)([EW])$", raw_lon)
                    if m_lon:
                        lon = float(m_lon.group(1)) * (-1 if m_lon.group(2) == "W" else 1)
                    else:
                        try:
                            lon = float(raw_lon)
                        except ValueError:
                            continue

                lat, lon = float(lat), float(lon)
                if not _validate_coords(lat, lon):
                    continue

                raw_kts = None
                wind_kmh = None
                if storm.get("intensity") is not None:
                    try:
                        val = float(storm.get("intensity"))
                        if val >= 0:
                            raw_kts = val
                            wind_kmh = round(val * 1.852, 1)
                    except (ValueError, TypeError):
                        pass

                pressure_hpa = None
                if storm.get("pressure") is not None:
                    try:
                        pval = float(storm.get("pressure"))
                        if 800.0 <= pval <= 1080.0:
                            pressure_hpa = pval
                    except (ValueError, TypeError):
                        pass

                mov_dir = storm.get("movementDir")
                mov_speed_kmh = None
                if storm.get("movementSpeed") is not None:
                    try:
                        ms = float(storm.get("movementSpeed"))
                        if ms >= 0:
                            mov_speed_kmh = round(ms * 1.852, 1)
                    except (ValueError, TypeError):
                        pass

                direction_str = f"{mov_dir}°" if mov_dir is not None else None
                obs_dt = parse_utc_timestamp(storm.get("lastUpdate"))
                last_updated = obs_dt.isoformat() if obs_dt else retrieved_at
                obs_dt = obs_dt or datetime.now(timezone.utc)
                advisory_issue_time = advisory_issue_time or last_updated

                category = {
                    "HU": "Hurricane",
                    "MH": "Major Hurricane",
                    "TS": "Tropical Storm",
                    "TD": "Tropical Depression",
                    "PTC": "Potential Tropical Cyclone (PTC)",
                    "SD": "Subtropical Depression",
                    "SS": "Subtropical Storm",
                    "EX": "Extratropical Cyclone",
                    "PC": "Post-Tropical Cyclone",
                    "LO": "Tropical Low",
                    "DB": "Tropical Disturbance",
                    "WV": "Tropical Wave",
                    "IN": "Invest Disturbance",
                }.get(classification, classification or "Tropical Cyclone")
                is_disturbance_item = classification in ("DB", "WV", "IN")
                tier = (
                    "developing_disturbance"
                    if is_disturbance_item
                    else ("tropical_depression" if classification in ("TD", "PTC", "SD") else "official_named_cyclone")
                )

                past_track: List[TrackPoint] = []
                forecast_track: List[TrackPoint] = []
                cone: List[ConePoint] = []

                best_kmz_url = (storm.get("bestTrackGIS") or {}).get("kmzFile")
                fcst_kmz_url = (storm.get("forecastTrack") or {}).get("kmzFile") or (storm.get("forecastGIS") or {}).get("kmzFile")
                cone_kmz_url = (storm.get("forecastCone") or {}).get("kmzFile") or (storm.get("cone") or {}).get("kmzFile")

                gis_coros = []
                gis_kinds = []
                for kind, url in (("best", best_kmz_url), ("forecast", fcst_kmz_url), ("cone", cone_kmz_url)):
                    if url:
                        gis_kinds.append(kind)
                        gis_coros.append(client.get(url, timeout=6.0))
                if gis_coros:
                    gis_results = await asyncio.gather(*gis_coros, return_exceptions=True)
                    for kind, gres in zip(gis_kinds, gis_results):
                        if isinstance(gres, httpx.Response) and gres.status_code == 200:
                            kml_text = _extract_kml_text_from_kmz_bytes(gres.content)
                            if not kml_text:
                                continue
                            if kind == "best":
                                past_track = _parse_kml_placemarks(kml_text, ref_dt=obs_dt, mode="past")
                            elif kind == "forecast":
                                forecast_track = _parse_kml_placemarks(kml_text, ref_dt=obs_dt, mode="forecast")
                            elif kind == "cone":
                                cone = _parse_kml_polygon_cone(kml_text)

                if not past_track:
                    past_track = [
                        TrackPoint(
                            latitude=lat,
                            longitude=lon,
                            timestamp=last_updated,
                            wind_speed=wind_kmh,
                            pressure=pressure_hpa,
                            classification=category,
                        )
                    ]

                canonical = normalize_canonical_id(storm_id)
                nhc_obj = enrich_cyclone_intensity(
                    Cyclone(
                        id=canonical,
                        canonical_id=canonical,
                        original_id=storm_id,
                        name=storm_name or f"System {storm_id}",
                        basin=basin,
                        status="Developing Disturbance" if is_disturbance_item else "Active",
                        agency="NOAA NHC",
                        classification_tier=tier,
                        is_disturbance=is_disturbance_item,
                        is_supplementary=False,
                        latitude=lat,
                        longitude=lon,
                        wind_speed=wind_kmh,
                        wind_averaging_period="1min",
                        wind_speed_1min_kmh=wind_kmh,
                        original_wind_value=raw_kts,
                        original_wind_unit="kt" if raw_kts is not None else None,
                        classification_source="NOAA NHC",
                        pressure=pressure_hpa,
                        movement_direction=direction_str,
                        movement_speed_kmh=mov_speed_kmh,
                        last_updated=last_updated,
                        observation_time=last_updated,
                        advisory_issue_time=last_updated,
                        freshness_status="Fresh",
                        source="NOAA NHC",
                        category=category,
                        forecast_landfall=None,
                        past_track=past_track,
                        forecast_track=forecast_track,
                        cone=cone,
                    )
                )
                if is_disturbance_item:
                    disturbances.append(nhc_obj)
                else:
                    cyclones.append(nhc_obj)

            st = "operational_warnings" if cyclones else ("operational_disturbances" if disturbances else "operational_no_storms")
            return cyclones, disturbances, ProviderStatus(
                provider="NOAA NHC",
                status=st,
                basins=basins,
                retrieved_at=retrieved_at,
                advisory_issue_time=advisory_issue_time,
                active_count=len(cyclones),
                disturbance_count=len(disturbances),
                endpoint=NHC_CURRENT_STORMS_URL,
                detail=f"{len(cyclones)} active warning(s), {len(disturbances)} outlook(s)",
            )

    except httpx.TimeoutException as e:
        logger.error(f"Timeout querying NOAA NHC official feed: {e}")
        return [], disturbances, ProviderStatus(
            provider="NOAA NHC",
            status="timed_out",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=NHC_CURRENT_STORMS_URL,
            detail=f"Timeout: {e}",
        )
    except Exception as e:
        logger.error(f"Error querying NOAA NHC official feed: {e}")
        return [], disturbances, ProviderStatus(
            provider="NOAA NHC",
            status="unavailable",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=NHC_CURRENT_STORMS_URL,
            detail=str(e),
        )


async def fetch_nhc_active_cyclones() -> List[Cyclone]:
    """Backward-compatible wrapper returning active NOAA NHC tropical cyclones."""
    cyclones, _, _ = await fetch_nhc_bundle()
    return cyclones


# ─────────────────────────────────────────────────────────────────────────────
# 2. US NAVY JTWC (JOINT TYPHOON WARNING CENTER) INGESTION
# ─────────────────────────────────────────────────────────────────────────────


def _infer_jtwc_basin(code: str, text: str = "") -> str:
    """Resolve authoritative ocean basin from JTWC storm code or bulletin text."""
    c = (code or "").upper()
    t = (text or "").upper()
    if c.endswith("W") or "NORTHWESTPAC" in t or "WESTERN NORTH PACIFIC" in t:
        return "Western North Pacific"
    if c.endswith("E") or "EASTPAC" in t:
        return "Eastern Pacific"
    if c.endswith("C") or "CENTRALPAC" in t:
        return "Central Pacific"
    if c.endswith(("A", "B")) or "NORTH INDIAN" in t or "ARABIAN SEA" in t or "BAY OF BENGAL" in t:
        return "North Indian Ocean"
    if c.endswith("P") or "SOUTH PACIFIC" in t:
        return "South Pacific"
    if c.endswith(("S", "U")) or "SOUTH INDIAN" in t or "SOUTHERN HEMISPHERE" in t:
        return "South Indian Ocean"
    return "Western North Pacific"


def _parse_jtwc_abp_bulletin(text: str, source_url: str, fallback_year: int) -> Tuple[Optional[str], List[Cyclone]]:
    """
    Parse JTWC Significant Tropical Weather Advisories (abpwweb.txt / abioweb.txt)
    strictly for developing disturbances / Invests (never mixing into confirmed warning list).
    Returns (bulletin_issue_iso, disturbances).
    """
    if not text or not text.strip():
        return None, []

    issue_iso: Optional[str] = None
    ref_dt = datetime.now(timezone.utc)
    hdr_m = re.search(r"AB(?:PW|IO)[0-9]{2}\s+PGTW\s+([0-9]{6})", text)
    if hdr_m:
        issue_iso = parse_jtwc_z_time(hdr_m.group(1), ref_dt=ref_dt)
        parsed_ref = parse_utc_timestamp(issue_iso)
        if parsed_ref:
            ref_dt = parsed_ref

    disturbances: List[Cyclone] = []
    # Match numbered tropical disturbance blocks containing INVEST xx[W|P|S|E|A|B] and coordinates
    block_pattern = re.compile(
        r"\(([0-9]+)\)\s+(.*?)(?=\n\s*\([0-9]+\)\s+|\n\s*[A-C]\.\s+[A-Z]|\n\s*[0-9]\.\s+[A-Z]|NNNN|\Z)",
        re.S | re.I,
    )
    for _, body in block_pattern.findall(text):
        inv_m = re.search(r"\(\s*(?:INVEST\s+)?([0-9]{2}[A-Z])\s*\)|\bINVEST\s+([0-9]{2}[A-Z])\b", body, re.I)
        if not inv_m:
            continue
        invest_code = (inv_m.group(1) or inv_m.group(2)).strip().upper()
        # Exclude systems explicitly reported dissipated or no longer suspect by JTWC
        if re.search(
            r"\bHAS\s+DISSIPATED\b|\bIS\s+NO\s+LONGER\s+SUSPECT\b|\bNO\s+LONGER\s+SUSPECT\s+FOR\b|\bFULLY\s+DISSIPATED\b|\bSYSTEM\s+HAS\s+DISSIPATED\b|\bFINAL\s+WARNING\b",
            body,
            re.I,
        ):
            logger.info(
                "JTWC ABP bulletin explicitly reported Invest %s dissipated/non-suspect (%s); excluding from active disturbances.",
                invest_code,
                issue_iso or "unknown",
            )
            continue
        pos_m = re.search(r"NOW\s+LOCATED\s+NEAR\s+([0-9.]+)([NS])\s+([0-9.]+)([EW])", body, re.I)
        if not pos_m:
            all_pos = re.findall(r"LOCATED\s+NEAR\s+([0-9.]+)([NS])\s+([0-9.]+)([EW])", body, re.I)
            pos_groups = all_pos[-1] if all_pos else None
        else:
            pos_groups = pos_m.groups()
        if not pos_groups:
            continue
        lat = float(pos_groups[0]) * (-1 if pos_groups[1].upper() == "S" else 1)
        lon = float(pos_groups[2]) * (-1 if pos_groups[3].upper() == "W" else 1)
        if not _validate_coords(lat, lon):
            continue

        # Optional observation time inside disturbance summary (e.g. AT 150600Z or 14DEC26 1800Z)
        obs_iso = issue_iso or ref_dt.isoformat()
        obs_m = re.search(r"(?:AT\s+[0-9]{2}[A-Z]{3}[0-9]{2}\s+|AT\s+)([0-9]{6}Z)", body, re.I)
        if obs_m:
            obs_iso = parse_jtwc_z_time(obs_m.group(1), ref_dt=ref_dt)

        # Wind range or single sustained knots (never fabricated if absent)
        raw_kts: Optional[float] = None
        wind_kmh: Optional[float] = None
        w_range = re.search(r"WINDS?\s+(?:AT\s+)?([0-9]+)\s*(?:TO|-)\s*([0-9]+)\s*KNOTS?", body, re.I)
        w_single = re.search(r"WINDS?\s+(?:AT\s+)?([0-9]+)\s*(?:KT|KNOTS?)", body, re.I)
        if w_range:
            # Record conservative midpoint of JTWC's stated surface wind range
            raw_kts = (float(w_range.group(1)) + float(w_range.group(2))) / 2.0
            wind_kmh = round(raw_kts * 1.852, 1)
        elif w_single:
            raw_kts = float(w_single.group(1))
            wind_kmh = round(raw_kts * 1.852, 1)

        pres_hpa: Optional[float] = None
        p_m = re.search(r"PRESSURE\s+IS\s+ESTIMATED\s+TO\s+BE\s+([0-9]{3,4})\s*(?:MILLIBARS|MB|HPA)", body, re.I)
        if p_m:
            pres_hpa = float(p_m.group(1))

        # Southern Hemisphere Invests in Dec use next season year (same as JTWC convention)
        season_year = fallback_year + 1 if invest_code.endswith(("S", "P", "U")) and ref_dt.month >= 7 else fallback_year
        canonical_id = normalize_canonical_id(invest_code, year=season_year)
        basin = _infer_jtwc_basin(invest_code, body)

        has_tcfa = bool(re.search(r"TROPICAL\s+CYCLONE\s+FORMATION\s+ALERT|TCFA", body, re.I))
        pot_m = re.search(r"POTENTIAL\s+FOR\s+THE\s+DEVELOPMENT[^.]+IS\s+(LOW|MEDIUM|HIGH)", body, re.I)
        pot_label = f" ({pot_m.group(1).title()} Potential)" if pot_m else (" (TCFA)" if has_tcfa else "")
        status_label = f"Developing Disturbance / TCFA{pot_label if 'TCFA' not in pot_label else ''}" if has_tcfa else f"Developing Disturbance{pot_label}"

        disturbances.append(
            enrich_cyclone_intensity(
                Cyclone(
                    id=canonical_id,
                    canonical_id=canonical_id,
                    original_id=f"INVEST {invest_code}",
                    name=f"Invest {invest_code}",
                    basin=basin,
                    status=status_label,
                    agency="US Navy JTWC",
                    classification_tier="developing_disturbance",
                    is_disturbance=True,
                    is_supplementary=False,
                    latitude=lat,
                    longitude=lon,
                    wind_speed=wind_kmh,
                    wind_averaging_period="1min",
                    wind_speed_1min_kmh=wind_kmh,
                    original_wind_value=raw_kts,
                    original_wind_unit="kt" if raw_kts is not None else None,
                    classification_source="US Navy JTWC (Outlook/Invest)",
                    pressure=pres_hpa,
                    last_updated=obs_iso,
                    observation_time=obs_iso,
                    advisory_issue_time=issue_iso or obs_iso,
                    freshness_status="Fresh",
                    source=f"US Navy JTWC ({source_url.rsplit('/', 1)[-1]})",
                    category=status_label,
                    past_track=[
                        TrackPoint(
                            latitude=lat,
                            longitude=lon,
                            timestamp=obs_iso,
                            wind_speed=wind_kmh,
                            pressure=pres_hpa,
                            classification=f"Invest {invest_code}",
                        )
                    ],
                    forecast_track=[],
                    cone=[],
                )
            )
        )

    return issue_iso, disturbances


async def _fetch_single_jtwc_storm(
    client: httpx.AsyncClient,
    txt_url: str,
    kmz_links: List[str],
    current_year: int,
    feed_deadline: float,
) -> Optional[Cyclone]:
    """Fetch and parse a single JTWC storm warning and its historical KMZ within the overall feed deadline."""
    remaining_for_txt = feed_deadline - time.monotonic()
    if remaining_for_txt <= 0.5:
        logger.warning(f"JTWC feed time budget exhausted before fetching {txt_url}")
        return None

    w_resp = await client.get(txt_url, timeout=min(HTTP_TIMEOUT, remaining_for_txt))
    if w_resp.status_code != 200:
        return None
    text = w_resp.text

    header_m = re.search(r"SUBJ/([A-Z\s-]+?)\s+([0-9]{1,2}[A-Z])(?:\s*\(([A-Z0-9\s'/-]+)\))?\s*WARNING", text)
    if not header_m:
        return None
    classification, storm_code, raw_name = header_m.groups()
    classification = classification.strip().title()
    storm_code = storm_code.strip().upper()
    clean_name = (raw_name or "").strip()
    if clean_name.upper() in ("", "UNNAMED", "UNNUMBERED", "NONE"):
        storm_name = f"Depression {storm_code}" if "DEPRESSION" in classification.upper() else f"System {storm_code}"
    else:
        storm_name = clean_name.title()
    season_year = extract_jtwc_season_year(txt_url, fallback_year=current_year)
    canonical_id = normalize_canonical_id(storm_code, season_year)

    pos_m = re.search(r"WARNING POSITION:\s*\n\s*([0-9]{6}Z)\s*---\s*NEAR\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])", text)
    if not pos_m:
        return None
    time_str, lat_v, lat_hemi, lon_v, lon_hemi = pos_m.groups()
    lat = float(lat_v) * (-1 if lat_hemi == "S" else 1)
    lon = float(lon_v) * (-1 if lon_hemi == "W" else 1)
    if not _validate_coords(lat, lon):
        return None
    last_updated = parse_jtwc_z_time(time_str)
    warning_dt = datetime.fromisoformat(last_updated.replace("Z", "+00:00"))
    if warning_dt.tzinfo is None:
        warning_dt = warning_dt.replace(tzinfo=timezone.utc)

    # Extract advisory issue DTG (e.g. WTPS31 PGTW 151500) if present
    issue_iso = last_updated
    msg_m = re.search(r"WT[A-Z]{2}[0-9]{2}\s+PGTW\s+([0-9]{6})", text)
    if msg_m:
        issue_iso = parse_jtwc_z_time(msg_m.group(1), ref_dt=warning_dt)

    mov_m = re.search(r"MOVEMENT PAST SIX HOURS\s*-\s*([0-9]+)\s*DEGREES\s*AT\s*([0-9]+)\s*KTS", text)
    mov_dir = f"{mov_m.group(1)}°" if mov_m else None
    mov_speed = round(float(mov_m.group(2)) * 1.852, 1) if mov_m else None

    wind_m = re.search(r"MAX SUSTAINED WINDS\s*-\s*([0-9]+)\s*KT", text)
    wind_kts = float(wind_m.group(1)) if wind_m else None
    wind_kmh = round(wind_kts * 1.852, 1) if wind_kts is not None else None

    basin = _infer_jtwc_basin(storm_code, text)

    # Extract Official Forecast Track Points (strictly > warning_dt)
    forecast_points: List[TrackPoint] = []
    f_matches = re.findall(
        r"([0-9]+)\s*HRS,\s*VALID AT:\s*\n\s*([0-9]{6}Z)\s*---\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])\s*\n\s*MAX SUSTAINED WINDS\s*-\s*([0-9]+)\s*KT",
        text,
    )
    for h_val, f_time, f_lat, f_hlat, f_lon, f_hlon, f_wind in f_matches:
        flat_num = float(f_lat) * (-1 if f_hlat == "S" else 1)
        flon_num = float(f_lon) * (-1 if f_hlon == "W" else 1)
        f_iso = parse_jtwc_z_time(f_time, ref_dt=warning_dt)
        f_dt = datetime.fromisoformat(f_iso.replace("Z", "+00:00"))
        if f_dt.tzinfo is None:
            f_dt = f_dt.replace(tzinfo=timezone.utc)
        if _validate_coords(flat_num, flon_num) and f_dt > warning_dt:
            f_kmh = round(float(f_wind) * 1.852, 1)
            forecast_points.append(
                TrackPoint(
                    latitude=flat_num,
                    longitude=flon_num,
                    timestamp=f_iso,
                    wind_speed=f_kmh,
                    classification=f"+{h_val}h Official Forecast",
                )
            )

    # Extract Past Track from KMZ placemarks within strict remaining budget (<= warning_dt, zero future leakage)
    kmz_past_points: List[TrackPoint] = []
    txt_stem = re.sub(r"web\.txt$", "", txt_url.rsplit("/", 1)[-1], flags=re.IGNORECASE).lower()
    matching_kmz = [
        k for k in kmz_links
        if (txt_stem and txt_stem in k.lower()) or (storm_code.lower() in k.lower())
    ]
    if matching_kmz:
        kmz_budget = min(
            float(settings.jtwc_kmz_total_budget_seconds),
            max(0.5, feed_deadline - time.monotonic()),
        )
        kmz_bytes = await _fetch_jtwc_kmz_bytes(client, matching_kmz[0], total_budget_seconds=kmz_budget)
        if kmz_bytes:
            kml = _extract_kml_text_from_kmz_bytes(kmz_bytes)
            if kml:
                kmz_past_points = parse_jtwc_kmz_past_track(kml, warning_dt)

    if kmz_past_points:
        _jtwc_kmz_history_cache[canonical_id] = kmz_past_points
    elif canonical_id in _jtwc_kmz_history_cache:
        logger.info(f"Using cached JTWC KMZ historical observations for {canonical_id}")
        kmz_past_points = _jtwc_kmz_history_cache[canonical_id]

    past_points = _merge_jtwc_past_and_warning(
        kmz_points=kmz_past_points,
        lat=lat,
        lon=lon,
        last_updated=last_updated,
        warning_dt=warning_dt,
        wind_kmh=wind_kmh,
        classification=classification,
    )

    tier = "tropical_depression" if "DEPRESSION" in classification.upper() else "official_named_cyclone"

    return enrich_cyclone_intensity(
        Cyclone(
            id=canonical_id,
            canonical_id=canonical_id,
            original_id=storm_code,
            name=storm_name or f"System {storm_code}",
            basin=basin,
            status="Active",
            agency="US Navy JTWC",
            classification_tier=tier,
            is_disturbance=False,
            is_supplementary=False,
            latitude=lat,
            longitude=lon,
            wind_speed=wind_kmh,
            wind_averaging_period="1min",
            wind_speed_1min_kmh=wind_kmh,
            original_wind_value=wind_kts,
            original_wind_unit="kt" if wind_kts is not None else None,
            classification_source="US Navy JTWC",
            pressure=None,
            movement_direction=mov_dir,
            movement_speed_kmh=mov_speed,
            last_updated=last_updated,
            observation_time=last_updated,
            advisory_issue_time=issue_iso,
            freshness_status="Fresh",
            source="US Navy JTWC",
            category=classification,
            forecast_landfall=None,
            past_track=past_points,
            forecast_track=forecast_points,
            cone=[],
        )
    )


async def fetch_jtwc_bundle() -> Tuple[List[Cyclone], List[Cyclone], ProviderStatus]:
    """
    Fetch active storms and developing Invests from US Navy JTWC operational feeds
    under a strict overall request-time budget.
    """
    retrieved_at = datetime.now(timezone.utc).isoformat()
    cyclones: List[Cyclone] = []
    disturbances: List[Cyclone] = []
    basins = ["Western North Pacific", "North Indian Ocean", "South Indian Ocean", "South Pacific"]
    current_year = datetime.now(timezone.utc).year
    feed_deadline = time.monotonic() + float(settings.jtwc_total_request_budget_seconds)
    advisory_issue_time: Optional[str] = None

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=USER_AGENT_HEADER, verify=False, follow_redirects=True) as client:
            rss_timeout = min(HTTP_TIMEOUT, max(1.0, feed_deadline - time.monotonic()))
            abp_timeout = min(8.0, rss_timeout)
            rss_res, abpw_res, abio_res = await asyncio.gather(
                client.get(JTWC_RSS_FEED_URL, timeout=rss_timeout),
                client.get(JTWC_ABPW_URL, timeout=abp_timeout),
                client.get(JTWC_ABIO_URL, timeout=abp_timeout),
                return_exceptions=True,
            )

            if isinstance(abpw_res, httpx.Response) and abpw_res.status_code == 200:
                t_iso, w_dists = _parse_jtwc_abp_bulletin(abpw_res.text, JTWC_ABPW_URL, current_year)
                advisory_issue_time = advisory_issue_time or t_iso
                disturbances.extend(w_dists)
            if isinstance(abio_res, httpx.Response) and abio_res.status_code == 200:
                t_iso, i_dists = _parse_jtwc_abp_bulletin(abio_res.text, JTWC_ABIO_URL, current_year)
                advisory_issue_time = advisory_issue_time or t_iso
                disturbances.extend(i_dists)

            if isinstance(rss_res, Exception):
                st = "timed_out" if isinstance(rss_res, httpx.TimeoutException) else "unavailable"
                return [], disturbances, ProviderStatus(
                    provider="US Navy JTWC",
                    status=st,
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    disturbance_count=len(disturbances),
                    endpoint=JTWC_RSS_FEED_URL,
                    detail=str(rss_res),
                )

            if rss_res.status_code != 200:
                logger.warning(f"JTWC RSS returned status {rss_res.status_code}")
                return [], disturbances, ProviderStatus(
                    provider="US Navy JTWC",
                    status="unavailable",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    disturbance_count=len(disturbances),
                    endpoint=JTWC_RSS_FEED_URL,
                    detail=f"HTTP {rss_res.status_code}",
                )

            root = ET.fromstring(rss_res.text)
            rss_pub = parse_utc_timestamp(root.findtext(".//channel/pubDate"))
            if rss_pub:
                advisory_issue_time = rss_pub.isoformat()

            storm_tasks = []
            for item in root.findall(".//item"):
                desc = item.findtext("description", "")
                txt_links = re.findall(r"href=['\"]([^'\"]+web\.txt)['\"]", desc)
                kmz_links = re.findall(r"href=['\"]([^'\"]+\.kmz)['\"]", desc)
                for txt_url in txt_links:
                    storm_tasks.append((txt_url, kmz_links))

            if storm_tasks:
                results = await asyncio.gather(
                    *[
                        _fetch_single_jtwc_storm(client, txt_url, kmz_links, current_year, feed_deadline)
                        for txt_url, kmz_links in storm_tasks
                    ],
                    return_exceptions=True,
                )
                for (txt_url, _), res in zip(storm_tasks, results):
                    if isinstance(res, Exception):
                        logger.warning(f"Error parsing JTWC storm link {txt_url}: {res}")
                    elif res is not None:
                        cyclones.append(res)

            st = (
                "operational_warnings"
                if cyclones
                else ("operational_disturbances" if disturbances else "operational_no_storms")
            )
            return cyclones, disturbances, ProviderStatus(
                provider="US Navy JTWC",
                status=st,
                basins=basins,
                retrieved_at=retrieved_at,
                advisory_issue_time=advisory_issue_time,
                active_count=len(cyclones),
                disturbance_count=len(disturbances),
                endpoint=JTWC_RSS_FEED_URL,
                detail=f"{len(cyclones)} warning(s), {len(disturbances)} developing Invest(s)",
            )

    except httpx.TimeoutException as e:
        logger.error(f"Timeout querying US Navy JTWC official feed: {e}")
        return [], disturbances, ProviderStatus(
            provider="US Navy JTWC",
            status="timed_out",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=JTWC_RSS_FEED_URL,
            detail=f"Timeout: {e}",
        )
    except Exception as e:
        logger.error(f"Error querying US Navy JTWC official feed: {e}")
        return [], disturbances, ProviderStatus(
            provider="US Navy JTWC",
            status="unavailable",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=JTWC_RSS_FEED_URL,
            detail=str(e),
        )


async def fetch_jtwc_active_cyclones() -> List[Cyclone]:
    """Backward-compatible wrapper returning active US Navy JTWC tropical cyclones."""
    cyclones, _, _ = await fetch_jtwc_bundle()
    return cyclones


# ─────────────────────────────────────────────────────────────────────────────
# 3. IMD (INDIA METEOROLOGICAL DEPARTMENT / RSMC NEW DELHI) INGESTION
# ─────────────────────────────────────────────────────────────────────────────


def _parse_imd_geojson_base_time(files_dict: Dict[str, Any]) -> Optional[datetime]:
    """Extract IMD GeoJSON UTC base time from filename pattern ..._DD_MM_YY_HHMM_..."""
    for key in ("fpoint", "point", "fline", "line"):
        val = files_dict.get(key)
        if not val or not isinstance(val, str):
            continue
        m = re.search(r"_(\d{2})_(\d{2})_(\d{2})_(\d{4})_", val)
        if m:
            dd, mm, yy, hhmm = m.groups()
            try:
                return datetime(2000 + int(yy), int(mm), int(dd), int(hhmm[:2]), int(hhmm[2:]), tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


def _parse_imd_geojson_features(geojson: Dict[str, Any], base_dt: datetime, is_forecast: bool) -> List[TrackPoint]:
    """Convert IMD GeoJSON point/feature collection into validated TrackPoint objects."""
    points: List[TrackPoint] = []
    for feat in geojson.get("features", []) or []:
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        try:
            lon, lat = float(coords[0]), float(coords[1])
        except (TypeError, ValueError):
            continue
        if not _validate_coords(lat, lon):
            continue

        props = feat.get("properties") or {}
        hour_offset = 0.0
        for hk in ("Hour", "hour", "lead_hr"):
            if props.get(hk) is not None:
                try:
                    hour_offset = float(props[hk])
                except (TypeError, ValueError):
                    pass
                break

        pt_dt = base_dt + timedelta(hours=hour_offset)
        if is_forecast and pt_dt <= base_dt:
            continue
        if (not is_forecast) and pt_dt > base_dt:
            continue

        wind_kmh: Optional[float] = None
        for wk in ("wind_kmh", "wind", "max_wind", "Wind", "MSW"):
            if props.get(wk) is not None:
                try:
                    val = float(props[wk])
                    # IMD reports knots or km/h depending on product; preserve explicit unit if specified
                    unit = str(props.get("wind_unit", "")).lower()
                    wind_kmh = round(val * 1.852, 1) if "kt" in unit or "knot" in unit else round(val, 1)
                    break
                except (TypeError, ValueError):
                    pass

        pres_hpa: Optional[float] = None
        for pk in ("pressure", "Pressure", "ECP", "central_pressure"):
            if props.get(pk) is not None:
                try:
                    pres_hpa = float(props[pk])
                    break
                except (TypeError, ValueError):
                    pass

        points.append(
            TrackPoint(
                latitude=lat,
                longitude=lon,
                timestamp=pt_dt.isoformat(),
                wind_speed=wind_kmh,
                pressure=pres_hpa,
                classification=str(props.get("Category") or props.get("category") or props.get("status") or "") or None,
            )
        )
    points.sort(key=lambda p: p.timestamp)
    return points


async def fetch_imd_bundle() -> Tuple[List[Cyclone], List[Cyclone], ProviderStatus]:
    """
    Query IMD RSMC New Delhi and IMD Marine GIS GeoJSON endpoint for active North Indian Ocean cyclones.
    Explicitly separates verified 'No Cyclone' bulletins from network/timeout failures.
    """
    retrieved_at = datetime.now(timezone.utc).isoformat()
    basins = ["North Indian Ocean"]
    cyclones: List[Cyclone] = []
    disturbances: List[Cyclone] = []
    advisory_issue_time: Optional[str] = None

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=USER_AGENT_HEADER, verify=False, follow_redirects=True) as client:
            gis_res, html_res = await asyncio.gather(
                client.get(IMD_GEOJSON_INDEX_URL),
                client.get(IMD_RSMC_URL),
                return_exceptions=True,
            )

            if isinstance(html_res, httpx.Response) and html_res.status_code == 200:
                outlook_m = re.search(
                    r"Tropical Weather Outlook based on\s+([0-9]{4})\s*UTC\s+of\s+([0-9]{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+([0-9]{4})",
                    html_res.text,
                    re.I,
                )
                if outlook_m:
                    hhmm, day_s, mon_s, yr_s = outlook_m.groups()
                    try:
                        parsed_out = datetime.strptime(f"{day_s} {mon_s} {yr_s} {hhmm}", "%d %B %Y %H%M").replace(tzinfo=timezone.utc)
                        advisory_issue_time = parsed_out.isoformat()
                    except ValueError:
                        pass

            # 1. Inspect machine-readable IMD Marine GIS GeoJSON feed when active
            if isinstance(gis_res, httpx.Response) and gis_res.status_code == 200:
                gis_payload = gis_res.json()
                if isinstance(gis_payload, dict) and (gis_payload.get("point") or gis_payload.get("fpoint")):
                    base_dt = _parse_imd_geojson_base_time(gis_payload) or datetime.now(timezone.utc)
                    advisory_issue_time = base_dt.isoformat()

                    past_track: List[TrackPoint] = []
                    forecast_track: List[TrackPoint] = []

                    pt_url = gis_payload.get("point")
                    fpt_url = gis_payload.get("fpoint")
                    sub_tasks = []
                    sub_kinds = []
                    for kind, u in (("past", pt_url), ("forecast", fpt_url)):
                        if u and isinstance(u, str):
                            full_u = u if u.startswith("http") else f"https://dss.imd.gov.in{u if u.startswith('/') else '/dwr_img/GIS/' + u}"
                            sub_kinds.append(kind)
                            sub_tasks.append(client.get(full_u, timeout=8.0))
                    if sub_tasks:
                        sub_res = await asyncio.gather(*sub_tasks, return_exceptions=True)
                        for kind, r in zip(sub_kinds, sub_res):
                            if isinstance(r, httpx.Response) and r.status_code == 200:
                                gj = r.json()
                                if kind == "past":
                                    past_track = _parse_imd_geojson_features(gj, base_dt, is_forecast=False)
                                else:
                                    forecast_track = _parse_imd_geojson_features(gj, base_dt, is_forecast=True)

                    if past_track:
                        latest = past_track[-1]
                        raw_wind = latest.wind_speed
                        conv_1min = normalize_wind_to_1min_kmh(raw_wind, "3min")
                        storm_name = str(gis_payload.get("name") or "NIO System").strip().title()
                        raw_id = str(gis_payload.get("id") or f"IO_{base_dt.strftime('%Y%m%d')}").upper()
                        raw_cat = (latest.classification or "Cyclonic Storm").strip()
                        imd_cat_map = {
                            "D": "Depression",
                            "DD": "Deep Depression",
                            "CS": "Cyclonic Storm",
                            "SCS": "Severe Cyclonic Storm",
                            "VSCS": "Very Severe Cyclonic Storm",
                            "ESCS": "Extremely Severe Cyclonic Storm",
                            "SUCS": "Super Cyclonic Storm",
                        }
                        expanded_cat = imd_cat_map.get(raw_cat.upper(), raw_cat)
                        cyclones.append(
                            enrich_cyclone_intensity(
                                Cyclone(
                                    id=raw_id,
                                    canonical_id=normalize_canonical_id(raw_id),
                                    original_id=raw_id,
                                    name=storm_name,
                                    basin="North Indian Ocean",
                                    status="Active",
                                    agency="IMD RSMC New Delhi",
                                    classification_tier="tropical_depression" if expanded_cat.upper() in ("DEPRESSION", "DEEP DEPRESSION", "TROPICAL DEPRESSION") else "official_named_cyclone",
                                    is_disturbance=False,
                                    is_supplementary=False,
                                    latitude=latest.latitude,
                                    longitude=latest.longitude,
                                    wind_speed=raw_wind,
                                    wind_averaging_period="3min",
                                    wind_speed_1min_kmh=conv_1min,
                                    original_wind_value=raw_wind,
                                    original_wind_unit="km/h" if raw_wind is not None else None,
                                    classification_source="IMD RSMC New Delhi",
                                    pressure=latest.pressure,
                                    last_updated=latest.timestamp,
                                    observation_time=latest.timestamp,
                                    advisory_issue_time=base_dt.isoformat(),
                                    freshness_status="Fresh",
                                    source="IMD RSMC New Delhi",
                                    category=expanded_cat,
                                    past_track=past_track,
                                    forecast_track=forecast_track,
                                    cone=[],
                                )
                            )
                        )

            if cyclones:
                return cyclones, disturbances, ProviderStatus(
                    provider="IMD RSMC New Delhi",
                    status="operational_warnings",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    active_count=len(cyclones),
                    endpoint=IMD_GEOJSON_INDEX_URL,
                    detail=f"{len(cyclones)} active NIO system(s) via IMD GIS GeoJSON",
                )

            # 2. Check availability vs verified 'No Cyclone' when GIS index is empty
            gis_ok = isinstance(gis_res, httpx.Response) and gis_res.status_code == 200
            html_ok = isinstance(html_res, httpx.Response) and html_res.status_code == 200
            if not gis_ok and not html_ok:
                err_obj = html_res if isinstance(html_res, Exception) else gis_res
                st = "timed_out" if isinstance(err_obj, httpx.TimeoutException) else "unavailable"
                detail = str(err_obj) if isinstance(err_obj, Exception) else f"HTTP {getattr(html_res, 'status_code', 'ERR')}"
                return [], [], ProviderStatus(
                    provider="IMD RSMC New Delhi",
                    status=st,
                    basins=basins,
                    retrieved_at=retrieved_at,
                    endpoint=IMD_RSMC_URL,
                    detail=detail,
                )

            text = html_res.text if html_ok else ""
            has_no_cyclone = any(
                marker in text for marker in ("TCAC Bulletin", "Hourly Bulletin", "No Cyclone.pdf", "No_Cyclone.pdf")
            ) and ("uploads/No Cyclone.pdf" in text or "No_Cyclone.pdf" in text or gis_ok)

            if has_no_cyclone or gis_ok:
                logger.info("IMD RSMC New Delhi verified: No active cyclonic storm in North Indian Ocean")
                return [], [], ProviderStatus(
                    provider="IMD RSMC New Delhi",
                    status="operational_no_storms",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    advisory_issue_time=advisory_issue_time,
                    endpoint=IMD_GEOJSON_INDEX_URL if gis_ok else IMD_RSMC_URL,
                    detail="Verified no active cyclonic storm over North Indian Ocean (Bay of Bengal & Arabian Sea)",
                )

            return [], [], ProviderStatus(
                provider="IMD RSMC New Delhi",
                status="unavailable",
                basins=basins,
                retrieved_at=retrieved_at,
                endpoint=IMD_RSMC_URL,
                detail="Unexpected IMD response format",
            )

    except httpx.TimeoutException as e:
        logger.error(f"Timeout querying IMD RSMC official feed: {e}")
        return [], [], ProviderStatus(
            provider="IMD RSMC New Delhi",
            status="timed_out",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=IMD_RSMC_URL,
            detail=f"Timeout: {e}",
        )
    except Exception as e:
        logger.error(f"Error querying IMD RSMC official feed: {e}")
        return [], [], ProviderStatus(
            provider="IMD RSMC New Delhi",
            status="unavailable",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=IMD_RSMC_URL,
            detail=str(e),
        )


async def fetch_imd_active_cyclones() -> Tuple[List[Cyclone], Optional[str]]:
    """Backward-compatible wrapper returning (imd_cyclones, status_detail)."""
    cyclones, _, status = await fetch_imd_bundle()
    return cyclones, status.detail


# ─────────────────────────────────────────────────────────────────────────────
# 4. JMA RSMC TOKYO (WESTERN NORTH PACIFIC) INGESTION
# ─────────────────────────────────────────────────────────────────────────────


def _parse_jma_lat_lon(entry: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Parse JMA coordinates from [lat, lon], dict, or ISO6709 center strings like '+24.5+132.1/'."""
    center = entry.get("center") or entry.get("coordinate") or entry.get("latlon")
    if isinstance(center, (list, tuple)) and len(center) >= 2:
        try:
            lat, lon = float(center[0]), float(center[1])
            return (lat, lon) if _validate_coords(lat, lon) else None
        except (TypeError, ValueError):
            return None
    if isinstance(entry.get("latitude"), (int, float)) and isinstance(entry.get("longitude"), (int, float)):
        lat, lon = float(entry["latitude"]), float(entry["longitude"])
        return (lat, lon) if _validate_coords(lat, lon) else None
    if isinstance(center, str):
        m = re.match(r"^([+-][0-9.]+)([+-][0-9.]+)/?$", center.strip())
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            return (lat, lon) if _validate_coords(lat, lon) else None
    return None


def _parse_jma_specifications(tc_entry: Dict[str, Any], specs: Any) -> Optional[Cyclone]:
    """Normalize JMA targetTc + specifications.json into Cyclone with explicit 10-min wind attribution."""
    if not isinstance(specs, list):
        specs = specs.get("forecasts") or specs.get("track") or ([specs] if isinstance(specs, dict) else [])
    if not specs:
        return None

    tc_code = str(tc_entry.get("tcCode") or tc_entry.get("typhoonNumber") or "").strip().upper()
    name_en = str(tc_entry.get("name") or tc_entry.get("internationalName") or f"JMA {tc_code}").strip().title()

    past_track: List[TrackPoint] = []
    forecast_track: List[TrackPoint] = []
    latest_obs: Optional[TrackPoint] = None
    latest_obs_dt: Optional[datetime] = None
    advisory_issue_iso: Optional[str] = None
    latest_pressure: Optional[float] = None
    latest_wind_10m: Optional[float] = None
    latest_class: Optional[str] = None
    mov_dir: Optional[str] = None
    mov_speed_kmh: Optional[float] = None

    for item in specs:
        if not isinstance(item, dict):
            continue
        coords = _parse_jma_lat_lon(item)
        if not coords:
            continue
        lat, lon = coords
        ts_raw = item.get("validtime") or item.get("targetDatetime") or item.get("datetime") or item.get("time")
        ts_dt = parse_utc_timestamp(ts_raw)
        if not ts_dt:
            continue

        pres = None
        if item.get("pressure") is not None:
            try:
                pres = float(item["pressure"])
            except (TypeError, ValueError):
                pass

        wind_10m_kmh = None
        max_w = item.get("maximumWind")
        raw_kt = max_w.get("value") if isinstance(max_w, dict) else item.get("wind")
        if raw_kt is not None:
            try:
                wind_10m_kmh = round(float(raw_kt) * 1.852, 1)
            except (TypeError, ValueError):
                pass

        kind = str(item.get("part") or item.get("type") or "").lower()
        pt_class = str(item.get("class") or item.get("category") or "") or None
        tp = TrackPoint(
            latitude=lat,
            longitude=lon,
            timestamp=ts_dt.isoformat(),
            wind_speed=wind_10m_kmh,
            pressure=pres,
            classification=pt_class,
        )

        is_fcst = "forecast" in kind or "推定" not in kind and "実況" not in kind and bool(item.get("circle"))
        if is_fcst:
            forecast_track.append(tp)
        else:
            past_track.append(tp)
            if latest_obs_dt is None or ts_dt > latest_obs_dt:
                latest_obs_dt = ts_dt
                latest_obs = tp
                latest_pressure = pres
                latest_wind_10m = wind_10m_kmh
                latest_class = pt_class
                issue_dt = parse_utc_timestamp(item.get("issueDatetime") or item.get("datetime"))
                if issue_dt:
                    advisory_issue_iso = issue_dt.isoformat()
                if item.get("direction"):
                    mov_dir = str(item.get("direction"))
                if item.get("speed") is not None:
                    try:
                        mov_speed_kmh = float(item["speed"])
                    except (TypeError, ValueError):
                        pass

    if not latest_obs:
        return None

    # Enforce strict temporal separation (> latest_obs_dt)
    forecast_track = [
        pt for pt in forecast_track
        if (parse_utc_timestamp(pt.timestamp) or latest_obs_dt) > latest_obs_dt
    ]
    past_track.sort(key=lambda p: p.timestamp)
    forecast_track.sort(key=lambda p: p.timestamp)

    canonical_id = f"JMA_{tc_code}" if tc_code else normalize_canonical_id(name_en)
    raw_kt_val = round(latest_wind_10m / 1.852, 1) if latest_wind_10m is not None else None
    return enrich_cyclone_intensity(
        Cyclone(
            id=canonical_id,
            canonical_id=canonical_id,
            original_id=tc_code or canonical_id,
            name=name_en,
            basin="Western North Pacific",
            status="Active",
            agency="JMA RSMC Tokyo",
            classification_tier="tropical_depression" if latest_class and "DEPRESSION" in latest_class.upper() else "official_named_cyclone",
            is_disturbance=False,
            is_supplementary=False,
            latitude=latest_obs.latitude,
            longitude=latest_obs.longitude,
            wind_speed=latest_wind_10m,
            wind_averaging_period="10min",
            wind_speed_1min_kmh=normalize_wind_to_1min_kmh(latest_wind_10m, "10min"),
            original_wind_value=raw_kt_val,
            original_wind_unit="kt" if raw_kt_val is not None else None,
            classification_source="JMA RSMC Tokyo",
            pressure=latest_pressure,
            movement_direction=mov_dir,
            movement_speed_kmh=mov_speed_kmh,
            last_updated=latest_obs.timestamp,
            observation_time=latest_obs.timestamp,
            advisory_issue_time=advisory_issue_iso or latest_obs.timestamp,
            freshness_status="Fresh",
            source="JMA RSMC Tokyo",
            category=latest_class or "Tropical Cyclone",
            past_track=past_track,
            forecast_track=forecast_track,
            cone=[],
        )
    )


async def fetch_jma_bundle() -> Tuple[List[Cyclone], List[Cyclone], ProviderStatus]:
    """Fetch active Western North Pacific tropical cyclones from JMA RSMC Tokyo JSON endpoints."""
    retrieved_at = datetime.now(timezone.utc).isoformat()
    basins = ["Western North Pacific"]
    cyclones: List[Cyclone] = []
    advisory_issue_time: Optional[str] = None

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=USER_AGENT_HEADER, follow_redirects=True) as client:
            resp = await client.get(JMA_TARGET_TC_URL)
            if resp.status_code != 200:
                return [], [], ProviderStatus(
                    provider="JMA RSMC Tokyo",
                    status="unavailable",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    endpoint=JMA_TARGET_TC_URL,
                    detail=f"HTTP {resp.status_code}",
                )

            targets = resp.json()
            if not isinstance(targets, list) or len(targets) == 0:
                return [], [], ProviderStatus(
                    provider="JMA RSMC Tokyo",
                    status="operational_no_storms",
                    basins=basins,
                    retrieved_at=retrieved_at,
                    endpoint=JMA_TARGET_TC_URL,
                    detail="No active typhoons or tropical storms in Western North Pacific",
                )

            spec_tasks = []
            valid_entries = []
            for entry in targets:
                tc_code = entry.get("tcCode") or entry.get("typhoonNumber")
                if tc_code:
                    valid_entries.append(entry)
                    spec_tasks.append(client.get(JMA_SPEC_URL_TEMPLATE.format(tc_code=tc_code), timeout=8.0))

            if spec_tasks:
                spec_results = await asyncio.gather(*spec_tasks, return_exceptions=True)
                for entry, s_res in zip(valid_entries, spec_results):
                    if isinstance(s_res, httpx.Response) and s_res.status_code == 200:
                        cyc = _parse_jma_specifications(entry, s_res.json())
                        if cyc:
                            advisory_issue_time = advisory_issue_time or cyc.advisory_issue_time
                            cyclones.append(cyc)

            st = "operational_warnings" if cyclones else "operational_no_storms"
            return cyclones, [], ProviderStatus(
                provider="JMA RSMC Tokyo",
                status=st,
                basins=basins,
                retrieved_at=retrieved_at,
                advisory_issue_time=advisory_issue_time,
                active_count=len(cyclones),
                endpoint=JMA_TARGET_TC_URL,
                detail=f"{len(cyclones)} active WNPAC system(s) (10-min wind convention)",
            )
    except httpx.TimeoutException as e:
        return [], [], ProviderStatus(
            provider="JMA RSMC Tokyo",
            status="timed_out",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=JMA_TARGET_TC_URL,
            detail=f"Timeout: {e}",
        )
    except Exception as e:
        return [], [], ProviderStatus(
            provider="JMA RSMC Tokyo",
            status="unavailable",
            basins=basins,
            retrieved_at=retrieved_at,
            endpoint=JMA_TARGET_TC_URL,
            detail=str(e),
        )


# ─────────────────────────────────────────────────────────────────────────────
# 5. REGIONAL GAPS & GDACS / CIRA SUPPLEMENTARY CONSENSUS
# ─────────────────────────────────────────────────────────────────────────────


async def probe_regional_rsmc_statuses() -> Dict[str, ProviderStatus]:
    """
    Accurately check regional RSMC availability without bypassing anti-automation blocks:
    - Australian BoM (HTTP 403 WAF / API timeout)
    - Météo-France RSMC La Réunion (SPA 404 / no public JSON/RSS API)
    - RSMC Nadi / Fiji (DNS unreachable / HTML portal)
    """
    retrieved_at = datetime.now(timezone.utc).isoformat()
    statuses: Dict[str, ProviderStatus] = {}

    async with httpx.AsyncClient(timeout=4.0, headers=USER_AGENT_HEADER, follow_redirects=True) as client:
        bom_res, mfr_res, fms_res = await asyncio.gather(
            client.get(BOM_CYCLONE_PORTAL_URL),
            client.get(MFR_CYCLONE_URL),
            client.get(FMS_NADI_URL),
            return_exceptions=True,
        )

    # Australian BoM
    if isinstance(bom_res, httpx.TimeoutException):
        statuses["Australian BoM"] = ProviderStatus(
            provider="Australian BoM",
            status="timed_out",
            basins=["Australian Region"],
            retrieved_at=retrieved_at,
            endpoint=BOM_CYCLONE_PORTAL_URL,
            detail="Request timed out; covered via JTWC & GDACS supplementary feeds",
        )
    elif isinstance(bom_res, httpx.Response) and bom_res.status_code == 403:
        statuses["Australian BoM"] = ProviderStatus(
            provider="Australian BoM",
            status="blocked",
            basins=["Australian Region"],
            retrieved_at=retrieved_at,
            endpoint=BOM_CYCLONE_PORTAL_URL,
            detail="HTTP 403 automated access block on BoM portal; basin monitored via JTWC & GDACS",
        )
    else:
        statuses["Australian BoM"] = ProviderStatus(
            provider="Australian BoM",
            status="unavailable",
            basins=["Australian Region"],
            retrieved_at=retrieved_at,
            endpoint=BOM_CYCLONE_PORTAL_URL,
            detail=f"Direct structured feed unavailable ({getattr(bom_res, 'status_code', bom_res)}); covered via JTWC & GDACS",
        )

    # Météo-France RSMC La Réunion
    mfr_code = getattr(mfr_res, "status_code", None)
    statuses["Météo-France RSMC La Réunion"] = ProviderStatus(
        provider="Météo-France RSMC La Réunion",
        status="unavailable",
        basins=["South Indian Ocean"],
        retrieved_at=retrieved_at,
        endpoint=MFR_CYCLONE_URL,
        detail=f"No public native JSON/RSS cyclone feed (HTTP {mfr_code or 'Error'}); SWIO tracked via JTWC & GDACS",
    )

    # RSMC Nadi / Fiji Meteorological Service
    fms_detail = "DNS resolution failed" if isinstance(fms_res, Exception) else f"HTML-only portal (HTTP {fms_res.status_code})"
    statuses["RSMC Nadi / Fiji"] = ProviderStatus(
        provider="RSMC Nadi / Fiji",
        status="unavailable",
        basins=["South Pacific"],
        retrieved_at=retrieved_at,
        endpoint=FMS_NADI_URL,
        detail=f"No structured automated feed ({fms_detail}); South Pacific tracked via JTWC & GDACS",
    )

    return statuses


def _infer_basin_from_coords_or_tag(lat: float, lon: float, tag: str = "") -> str:
    t = (tag or "").upper()
    if "SWINDIAN" in t or ("INDIAN" in t and lat < 0):
        return "South Indian Ocean"
    if "SEPACIFIC" in t or "SPACIFIC" in t or ("PACIFIC" in t and lat < 0):
        return "South Pacific"
    if "NORTHINDIAN" in t:
        return "North Indian Ocean"
    if "NWPAC" in t or "WPAC" in t:
        return "Western North Pacific"
    if "EPAC" in t:
        return "Eastern Pacific"
    if "ATL" in t:
        return "North Atlantic"
    if lat < 0:
        if 30.0 <= lon <= 105.0:
            return "South Indian Ocean"
        if 105.0 < lon <= 142.0:
            return "Australian Region"
        return "South Pacific"
    if 40.0 <= lon <= 100.0:
        return "North Indian Ocean"
    if 100.0 < lon <= 180.0:
        return "Western North Pacific"
    if -140.0 <= lon < 0.0:
        return "North Atlantic" if lon > -98.0 else "Eastern Pacific"
    return "Global"


def _parse_gdacs_rss(xml_text: str) -> Tuple[Optional[str], List[Cyclone]]:
    """Parse GDACS Tropical Cyclone 7-day RSS into strictly labeled supplementary Cyclone objects."""
    if not xml_text or not xml_text.strip():
        return None, []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning(f"Failed parsing GDACS RSS XML: {exc}")
        return None, []

    pub_dt = parse_utc_timestamp(root.findtext(".//channel/pubDate"))
    pub_iso = pub_dt.isoformat() if pub_dt else None
    items_out: List[Cyclone] = []

    for item in root.findall(".//item"):
        fields: Dict[str, str] = {}
        for ch in item:
            tag = ch.tag.split("}")[-1].lower()
            if tag == "point":
                for pchild in ch:
                    ptag = pchild.tag.split("}")[-1].lower()
                    if pchild.text:
                        fields[ptag] = pchild.text.strip()
                if not fields.get("lat") and ch.text:
                    parts = ch.text.strip().split()
                    if len(parts) >= 2:
                        fields["lat"], fields["long"] = parts[0], parts[1]
            elif tag == "severity":
                fields["severity_val"] = ch.attrib.get("value", "")
                if ch.text:
                    fields["severity_text"] = ch.text.strip()
            elif ch.text:
                fields[tag] = ch.text.strip()

        if fields.get("iscurrent", "").lower() != "true":
            continue
        try:
            lat = float(fields["lat"])
            lon = float(fields["long"])
        except (KeyError, ValueError):
            continue
        if not _validate_coords(lat, lon):
            continue

        raw_name = fields.get("eventname") or fields.get("title") or "GDACS System"
        clean_name = _strip_storm_year_suffix(raw_name).title()
        event_id = fields.get("eventid") or clean_name
        obs_dt = parse_utc_timestamp(fields.get("todate")) or parse_utc_timestamp(fields.get("datemodified")) or pub_dt
        obs_iso = obs_dt.isoformat() if obs_dt else datetime.now(timezone.utc).isoformat()
        mod_dt = parse_utc_timestamp(fields.get("datemodified")) or obs_dt
        issue_iso = mod_dt.isoformat() if mod_dt else obs_iso

        wind_kmh: Optional[float] = None
        orig_wind_val: Optional[float] = None
        orig_wind_unit: Optional[str] = None
        if fields.get("severity_text"):
            m_w = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*km/h", fields["severity_text"], re.I)
            m_kt = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(?:kt|knots?)", fields["severity_text"], re.I)
            if m_w:
                orig_wind_val = round(float(m_w.group(1)), 1)
                orig_wind_unit = "km/h"
                wind_kmh = orig_wind_val
            elif m_kt:
                orig_wind_val = round(float(m_kt.group(1)), 1)
                orig_wind_unit = "kt"
                wind_kmh = round(orig_wind_val * 1.852, 1)
        if wind_kmh is None and fields.get("severity_val"):
            try:
                orig_wind_val = round(float(fields["severity_val"]), 1)
                orig_wind_unit = "km/h"
                wind_kmh = orig_wind_val
            except ValueError:
                pass

        basin = _infer_basin_from_coords_or_tag(lat, lon, fields.get("description", ""))
        alert_lvl = fields.get("alertlevel", "Green")
        items_out.append(
            enrich_cyclone_intensity(
                Cyclone(
                    id=f"GDACS_{event_id}",
                    canonical_id=f"GDACS_{event_id}",
                    original_id=raw_name,
                    name=clean_name,
                    basin=basin,
                    status=f"Supplementary ({alert_lvl})",
                    agency="GDACS",
                    classification_tier="supplementary",
                    is_disturbance=False,
                    is_supplementary=True,
                    latitude=lat,
                    longitude=lon,
                    wind_speed=wind_kmh,
                    wind_averaging_period="1min",
                    wind_speed_1min_kmh=wind_kmh,
                    original_wind_value=orig_wind_val,
                    original_wind_unit=orig_wind_unit,
                    classification_source="GDACS (Supplementary)",
                    last_updated=obs_iso,
                    observation_time=obs_iso,
                    advisory_issue_time=issue_iso,
                    freshness_status="Fresh",
                    source="GDACS (Supplementary Consensus)",
                    category=fields.get("severity_text") or "Tropical Cyclone (GDACS)",
                    past_track=[
                        TrackPoint(
                            latitude=lat,
                            longitude=lon,
                            timestamp=obs_iso,
                            wind_speed=wind_kmh,
                            classification="GDACS Supplementary Position",
                        )
                    ],
                    forecast_track=[],
                    cone=[],
                )
            )
        )

    return pub_iso, items_out


def _parse_cira_index(html_text: str) -> List[Dict[str, str]]:
    """Extract active storm identifiers and labels from CIRA RAMMB real-time index."""
    if not html_text:
        return []
    entries: List[Dict[str, str]] = []
    seen = set()
    for storm_id, label in re.findall(
        r"storm\.asp\?storm_identifier=([A-Za-z0-9]+)['\"]?[^>]*>([^<]+)<",
        html_text,
        re.I,
    ):
        sid = storm_id.strip().upper()
        if sid in seen:
            continue
        seen.add(sid)
        clean_lbl = re.sub(r"\s+", " ", label).strip()
        is_invest = "INVEST" in clean_lbl.upper() or (len(sid) >= 4 and sid[2:4].isdigit() and int(sid[2:4]) >= 90)
        entries.append({"id": sid, "label": clean_lbl, "is_invest": str(is_invest)})
    return entries


async def fetch_supplementary_consensus_bundle() -> Tuple[List[Cyclone], List[Dict[str, str]], Dict[str, ProviderStatus]]:
    """Fetch GDACS TC RSS & CIRA RAMMB index cleanly as supplementary consensus feeds."""
    retrieved_at = datetime.now(timezone.utc).isoformat()
    statuses: Dict[str, ProviderStatus] = {}
    gdacs_cyclones: List[Cyclone] = []
    cira_entries: List[Dict[str, str]] = []

    try:
        async with httpx.AsyncClient(timeout=8.0, headers=USER_AGENT_HEADER, follow_redirects=True) as client:
            gdacs_res, cira_res = await asyncio.gather(
                client.get(GDACS_TC_RSS_URL),
                client.get(CIRA_RAMMB_INDEX_URL),
                return_exceptions=True,
            )

        if isinstance(gdacs_res, httpx.Response) and gdacs_res.status_code == 200:
            pub_iso, gdacs_cyclones = _parse_gdacs_rss(gdacs_res.text)
            statuses["GDACS (Supplementary)"] = ProviderStatus(
                provider="GDACS (Supplementary)",
                status="operational_warnings" if gdacs_cyclones else "operational_no_storms",
                basins=["Global"],
                retrieved_at=retrieved_at,
                advisory_issue_time=pub_iso,
                active_count=len(gdacs_cyclones),
                endpoint=GDACS_TC_RSS_URL,
                detail=f"{len(gdacs_cyclones)} current TC event(s) for consensus cross-verification",
            )
        else:
            st = "timed_out" if isinstance(gdacs_res, httpx.TimeoutException) else "unavailable"
            statuses["GDACS (Supplementary)"] = ProviderStatus(
                provider="GDACS (Supplementary)",
                status=st,
                basins=["Global"],
                retrieved_at=retrieved_at,
                endpoint=GDACS_TC_RSS_URL,
                detail=str(gdacs_res),
            )

        if isinstance(cira_res, httpx.Response) and cira_res.status_code == 200:
            cira_entries = _parse_cira_index(cira_res.text)
            statuses["CIRA RAMMB (Supplementary)"] = ProviderStatus(
                provider="CIRA RAMMB (Supplementary)",
                status="operational_warnings" if cira_entries else "operational_no_storms",
                basins=["Global"],
                retrieved_at=retrieved_at,
                active_count=len(cira_entries),
                endpoint=CIRA_RAMMB_INDEX_URL,
                detail=f"{len(cira_entries)} active system(s) indexed for verification",
            )
        else:
            st = "timed_out" if isinstance(cira_res, httpx.TimeoutException) else "unavailable"
            statuses["CIRA RAMMB (Supplementary)"] = ProviderStatus(
                provider="CIRA RAMMB (Supplementary)",
                status=st,
                basins=["Global"],
                retrieved_at=retrieved_at,
                endpoint=CIRA_RAMMB_INDEX_URL,
                detail=str(cira_res),
            )
    except Exception as exc:
        logger.warning(f"Supplementary feed fetch error: {exc}")

    return gdacs_cyclones, cira_entries, statuses


# ─────────────────────────────────────────────────────────────────────────────
# 6. NORMALIZATION, DEDUPLICATION & STALE-DATA FILTERING ENGINE
# ─────────────────────────────────────────────────────────────────────────────


def _provider_priority_score(cyc: Cyclone) -> int:
    """Rank authoritative RSMC/NHC/JTWC agencies above supplementary aggregators."""
    src = (cyc.source or "").upper()
    if cyc.is_supplementary or "GDACS" in src or "CIRA" in src:
        return 1
    if ("NHC" in src and cyc.basin in ("North Atlantic", "Eastern Pacific", "Central Pacific")) or \
       ("IMD" in src and "Indian" in cyc.basin) or \
       ("JMA" in src and "Western North Pacific" in cyc.basin):
        return 4
    if "JTWC" in src:
        return 3
    return 2


def deduplicate_and_filter_cyclones(raw_cyclones: List[Cyclone]) -> List[Cyclone]:
    """
    Deduplicates active cyclones across multiple warning centers and removes stale records (>24h).
    Preserves official agencies over supplementary sources and prevents merging distant storms (>350 km).
    """
    now_utc = datetime.now(timezone.utc)
    fresh_cyclones: List[Cyclone] = []

    # Step 1: Stale observation filtering & freshness tagging
    for cyc in raw_cyclones:
        obs_dt = parse_utc_timestamp(cyc.last_updated)
        if obs_dt is not None:
            age_hours = (now_utc - obs_dt).total_seconds() / 3600.0
            if age_hours > 24.0:
                logger.warning(f"Filtering stale cyclone {cyc.id} ({cyc.name}): observation is {age_hours:.1f}h old (> 24h)")
                continue
            elif age_hours > 18.0:
                cyc.status = "Active (Stale Advisory)"
                cyc.freshness_status = "Stale Advisory (>18h)"
            elif age_hours > 6.0:
                cyc.freshness_status = "Aging (>6h)"
            else:
                cyc.freshness_status = "Fresh"
        fresh_cyclones.append(cyc)

    # Sort official systems before supplementary systems so official advisories win primary identity
    ordered = sorted(fresh_cyclones, key=lambda c: _provider_priority_score(c), reverse=True)

    deduped: List[Cyclone] = []
    seen_keys: Dict[str, Cyclone] = {}

    for cyc in ordered:
        aliases = _canonical_id_aliases(cyc)
        stripped_name = _strip_storm_year_suffix(cyc.name)
        name_basin_key = f"NAME:{stripped_name}:{cyc.basin.strip().upper()}" if stripped_name else ""
        name_only_key = f"NAMEONLY:{stripped_name}" if stripped_name and len(stripped_name) >= 3 and "SYSTEM" not in stripped_name and "INVEST" not in stripped_name else ""

        matched_existing: Optional[Cyclone] = None
        for key in [*aliases, name_basin_key, name_only_key]:
            if key and key in seen_keys:
                candidate = seen_keys[key]
                dist_km = haversine_distance_km(candidate.latitude, candidate.longitude, cyc.latitude, cyc.longitude)
                if dist_km <= 350.0:
                    matched_existing = candidate
                    break
                else:
                    logger.warning(f"Storms share key {key} ({cyc.id}/{cyc.name}) but are {dist_km:.1f} km apart (>350km). Keeping distinct.")

        if matched_existing is not None:
            # Since `ordered` puts higher priority first, matched_existing is higher or equal priority
            primary = matched_existing
            secondary = cyc
            if _provider_priority_score(cyc) > _provider_priority_score(matched_existing):
                primary, secondary = cyc, matched_existing

            if not primary.forecast_track and secondary.forecast_track:
                primary.forecast_track = secondary.forecast_track
            if len(secondary.past_track) > len(primary.past_track) and not secondary.is_supplementary:
                primary.past_track = secondary.past_track
            if primary.pressure is None and secondary.pressure is not None:
                primary.pressure = secondary.pressure

            sec_label = secondary.agency or secondary.source
            if sec_label and sec_label not in primary.source:
                primary.source = f"{primary.source} (Cross-verified with {sec_label})"

            if primary is not matched_existing:
                idx = deduped.index(matched_existing)
                deduped[idx] = primary
                for k, v in list(seen_keys.items()):
                    if v is matched_existing:
                        seen_keys[k] = primary
            continue

        deduped.append(cyc)
        for key in [*aliases, name_basin_key, name_only_key]:
            if key and key not in seen_keys:
                seen_keys[key] = cyc

    final_list: List[Cyclone] = []
    final_ids = set()
    for cyc in deduped:
        if cyc.id not in final_ids:
            final_ids.add(cyc.id)
            final_list.append(cyc)
    return final_list


# ─────────────────────────────────────────────────────────────────────────────
# 7. CONSOLIDATED OFFICIAL WARNING CENTER ACCESS
# ─────────────────────────────────────────────────────────────────────────────


def _corroborate_with_cira(cyclones: List[Cyclone], disturbances: List[Cyclone], cira_entries: List[Dict[str, str]]) -> None:
    """Attach non-intrusive CIRA RAMMB corroboration attribution to matching active systems."""
    if not cira_entries:
        return
    cira_ids = {e["id"]: e for e in cira_entries}
    for cyc in [*cyclones, *disturbances]:
        for alias in _canonical_id_aliases(cyc):
            if alias in cira_ids and "CIRA" not in (cyc.source or ""):
                cyc.source = f"{cyc.source} + CIRA RAMMB"
                break


async def backfill_storm_history_from_providers(storms: List[Cyclone]) -> List[Cyclone]:
    """
    Idempotent historical track backfill across active storms.
    When an active JTWC/NHC storm lacks multi-point past history or needs best-track recovery,
    safely attempts bounded KMZ archival retrieval without fabricating points.
    """
    if not storms:
        return []
    recovered: List[Cyclone] = []
    # Re-fetch JTWC KMZs only for storms currently holding <= 2 past points
    needs_jtwc = [s for s in storms if "JTWC" in (s.source or "").upper() and len(s.past_track or []) <= 2]
    if needs_jtwc:
        jtwc_cycs, _, _ = await fetch_jtwc_bundle()
        recovered.extend([c for c in jtwc_cycs if len(c.past_track or []) > 1])

    # Include any active storms that already carry genuine historical tracks for SQLite archival idempotency
    for s in storms:
        if len(s.past_track or []) >= 1 and all((r.canonical_id or r.id) != (s.canonical_id or s.id) for r in recovered):
            recovered.append(s)
    return recovered


async def get_all_active_official_cyclones(force_refresh: bool = False) -> Dict[str, Any]:
    """
    Fetch all active tropical cyclones, developing disturbances, and regional provider statuses
    across global warning centers (NOAA NHC, US Navy JTWC, IMD RSMC New Delhi, JMA RSMC Tokyo)
    plus honest BoM/MFR/FMS availability and GDACS/CIRA supplementary consensus.
    Integrates SQLite WAL persistence so stored historical observations survive restarts.
    """
    from app.services.track_store import track_store

    cache_key = "all_active_official_cyclones"
    if not force_refresh:
        cached = _get_cache(cache_key)
        if cached is not None:
            return cached

    nhc_res, jtwc_res, imd_res, jma_res, regional_res, supp_res = await asyncio.gather(
        fetch_nhc_bundle(),
        fetch_jtwc_bundle(),
        fetch_imd_bundle(),
        fetch_jma_bundle(),
        probe_regional_rsmc_statuses(),
        fetch_supplementary_consensus_bundle(),
        return_exceptions=True,
    )

    all_official_cyclones: List[Cyclone] = []
    all_disturbances: List[Cyclone] = []
    gdacs_cyclones: List[Cyclone] = []
    cira_entries: List[Dict[str, str]] = []
    provider_statuses: Dict[str, ProviderStatus] = {}
    sources_queried: List[str] = []
    errors: List[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for label, res in (
        ("NOAA NHC", nhc_res),
        ("US Navy JTWC", jtwc_res),
        ("IMD RSMC New Delhi", imd_res),
        ("JMA RSMC Tokyo", jma_res),
    ):
        if isinstance(res, Exception):
            errors.append(f"{label}: {res}")
            provider_statuses[label] = ProviderStatus(
                provider=label,
                status="unavailable",
                retrieved_at=now_iso,
                detail=str(res),
            )
            continue

        cycs, dists, pstatus = res
        provider_statuses[label] = pstatus
        if pstatus.status.startswith("operational"):
            sources_queried.append(label)
        elif pstatus.detail:
            errors.append(f"{label}: {pstatus.detail}")
        all_official_cyclones.extend(cycs)
        all_disturbances.extend(dists)

    if isinstance(regional_res, dict):
        provider_statuses.update(regional_res)

    if not isinstance(supp_res, Exception):
        gdacs_cyclones, cira_entries, supp_statuses = supp_res
        provider_statuses.update(supp_statuses)

    # Deduplicate official systems and cross-verify against GDACS (supplementary never replaces direct RSMC when present)
    combined_for_dedup = [*all_official_cyclones, *gdacs_cyclones]
    deduped_all = deduplicate_and_filter_cyclones(combined_for_dedup)
    deduped_disturbances = deduplicate_and_filter_cyclones(all_disturbances)
    _corroborate_with_cira(deduped_all, deduped_disturbances, cira_entries)

    is_available = len(sources_queried) > 0

    # Fail-open SQLite persistence: restore stored past fixes (e.g. across restarts/KMZ hiccups) and upsert fresh records
    if is_available:
        try:
            await track_store.merge_persisted_past_track(deduped_all)
            await track_store.upsert_cyclone_inventory(deduped_all, deduped_disturbances, retrieved_at=now_iso)
            # Source-aware disturbance expiration: only mark an agency's missing disturbances Dissipated
            # when that specific agency responded operationally (never touching other agencies' basins).
            for agency_label, pkey in (("US Navy JTWC", "US Navy JTWC"), ("NOAA NHC", "NOAA NHC")):
                pst = provider_statuses.get(pkey)
                if pst and pst.status.startswith("operational"):
                    active_ids = [
                        (d.canonical_id or d.id).upper()
                        for d in deduped_disturbances
                        if (d.agency or "").strip() == agency_label or agency_label.split()[-1].upper() in (d.source or "").upper()
                    ]
                    await track_store.expire_provider_disturbances(agency_label, active_ids, observed_at=now_iso)
            for pstatus in provider_statuses.values():
                ok = pstatus.status.startswith("operational")
                await track_store.record_provider_poll(
                    pstatus,
                    attempted_at=now_iso,
                    succeeded=ok,
                    error_msg=None if ok else pstatus.detail,
                )
        except Exception as db_exc:
            logger.warning("SQLite persistence hook warning (fail-open): %s", db_exc)

    intensity_counts: Dict[str, int] = {"STY": 0, "TY": 0, "STS": 0, "TS": 0, "TD": 0, "UNKNOWN": 0}
    if is_available:
        for cyc in deduped_all:
            enrich_cyclone_intensity(cyc)
            code = (cyc.normalized_category or "UNKNOWN").upper()
            intensity_counts[code if code in intensity_counts else "UNKNOWN"] += 1

    result = {
        "available": is_available,
        "source": ", ".join(sources_queried) if sources_queried else None,
        "updated_at": now_iso,
        "retrieved_at": now_iso,
        "count": len(deduped_all) if is_available else None,
        "total_active_count": len(deduped_all) if is_available else None,
        "disturbance_count": len(deduped_disturbances),
        "intensity_counts": intensity_counts,
        "cyclones": deduped_all if is_available else [],
        "disturbances": deduped_disturbances,
        "provider_statuses": provider_statuses,
        "error": "; ".join(errors) if errors else None,
    }

    if is_available:
        cache_ttl = CACHE_TTL_ACTIVE_SECONDS if len(deduped_all) > 0 else CACHE_TTL_EMPTY_SECONDS
        _set_cache(cache_key, result, ttl=cache_ttl)
    return result


async def get_official_cyclone_by_id(cyclone_id: str) -> Optional[Cyclone]:
    """Find a specific official cyclone or developing disturbance by canonical ID, alias, or name."""
    res = await get_all_active_official_cyclones()
    norm_target = normalize_canonical_id(cyclone_id)
    target_upper = cyclone_id.strip().upper()
    for cyc in [*res.get("cyclones", []), *res.get("disturbances", [])]:
        aliases = _canonical_id_aliases(cyc)
        if (
            cyc.id.upper() == target_upper
            or cyc.name.upper() == target_upper
            or (cyc.original_id and cyc.original_id.upper() == target_upper)
            or norm_target in aliases
        ):
            return cyc
    return None


async def get_official_cyclone_track(cyclone_id: str) -> CycloneTrack:
    """Get the official observed past track and forecast track for a specific system."""
    cyc = await get_official_cyclone_by_id(cyclone_id)
    if not cyc:
        return CycloneTrack(
            cyclone_id=cyclone_id,
            past_track=[],
            forecast_track=[],
            cone=[],
            source="Official Warning Center (No active storm)",
        )

    return CycloneTrack(
        cyclone_id=cyc.id,
        past_track=cyc.past_track,
        forecast_track=cyc.forecast_track,
        cone=cyc.cone,
        source=cyc.source,
    )
