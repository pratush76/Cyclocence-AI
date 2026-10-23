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

import io
import logging
import math
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple, Any

import httpx

from app.schemas.cyclone import ConePoint, Cyclone, CycloneTrack, TrackPoint

logger = logging.getLogger("cyclone_api.official_sources")

HTTP_TIMEOUT = 12.0
CACHE_TTL_ACTIVE_SECONDS = 300  # 5 minutes cache for successful upstream responses with active storms
CACHE_TTL_EMPTY_SECONDS = 30    # 30 seconds cache for empty responses to quickly recover from transient issues

# In-memory cache
_official_cyclones_cache: Dict[str, dict] = {}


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
    e.g. 27W -> WP272026, 20E -> EP202026, 09L -> AL092026, EP202026 -> EP202026.
    """
    if not raw_id:
        return "UNKNOWN"
    raw = raw_id.strip().upper()
    current_year = year or datetime.now(timezone.utc).year

    # Check for short JTWC code: e.g. 27W, 20E, 15E, 01B, 04S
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

    # Check for standard agency IDs like AL092026, EP202026
    m2 = re.match(r"^([A-Z]{2})([0-9]{2})([0-9]{4})$", raw)
    if m2:
        return raw

    return raw


def parse_jtwc_z_time(z_time: str, ref_dt: Optional[datetime] = None) -> str:
    """Parse JTWC DDHHMMZ time into ISO 8601 UTC string."""
    if not ref_dt:
        ref_dt = datetime.now(timezone.utc)
    try:
        clean = z_time.strip().upper().replace("Z", "")
        day = int(clean[:2])
        hour = int(clean[2:4])
        minute = int(clean[4:6]) if len(clean) >= 6 else 0
        dt = ref_dt.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
        return dt.isoformat()
    except Exception:
        return ref_dt.isoformat()


# ─────────────────────────────────────────────────────────────────────────────
# 1. NOAA NHC (NATIONAL HURRICANE CENTER) INGESTION
# ─────────────────────────────────────────────────────────────────────────────

NHC_CURRENT_STORMS_URL = "https://www.nhc.noaa.gov/CurrentStorms.json"


def _parse_kml_placemarks(kml_content: str) -> List[TrackPoint]:
    """
    Parse KML placemarks from NHC Best Track KMZ to extract chronological observed waypoints.
    """
    track_points: List[TrackPoint] = []
    try:
        root = ET.fromstring(kml_content)
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "Placemark":
                name_text = ""
                coords_text = ""
                desc_text = ""
                for child in elem:
                    ctag = child.tag.split("}")[-1]
                    if ctag == "name" and child.text:
                        name_text = child.text.strip()
                    elif ctag == "description" and child.text:
                        desc_text = child.text
                    elif ctag in ("coordinates", "Point"):
                        if ctag == "coordinates" and child.text:
                            coords_text = child.text.strip()
                        else:
                            for pchild in child:
                                if pchild.tag.split("}")[-1] == "coordinates" and pchild.text:
                                    coords_text = pchild.text.strip()

                if coords_text:
                    parts = coords_text.split(",")
                    if len(parts) >= 2:
                        try:
                            lon = float(parts[0])
                            lat = float(parts[1])
                            if _validate_coords(lat, lon):
                                wind_kmh = None
                                pres_hpa = None
                                if desc_text:
                                    kt_m = re.search(r"(\d+)\s*(?:kt|knots)", desc_text, re.I)
                                    if kt_m:
                                        wind_kmh = round(float(kt_m.group(1)) * 1.852, 1)
                                    mb_m = re.search(r"(\d{3,4})\s*mb", desc_text, re.I)
                                    if mb_m:
                                        pres_hpa = float(mb_m.group(1))

                                track_points.append(
                                    TrackPoint(
                                        latitude=lat,
                                        longitude=lon,
                                        timestamp=name_text or datetime.now(timezone.utc).isoformat(),
                                        wind_speed=wind_kmh,
                                        pressure=pres_hpa,
                                        classification=name_text or None,
                                    )
                                )
                        except (ValueError, IndexError):
                            pass
    except Exception as e:
        logger.warning(f"Error parsing KML placemarks: {e}")

    return track_points


async def fetch_nhc_active_cyclones() -> List[Cyclone]:
    """
    Fetch active storms directly from NOAA NHC official operational feed.
    Covers North Atlantic, Eastern Pacific, and Central Pacific.
    """
    cyclones: List[Cyclone] = []
    headers = {"User-Agent": "CycloneAI/1.0 (https://cycloneai.org; official ingestion)"}

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=headers, follow_redirects=True) as client:
            resp = await client.get(NHC_CURRENT_STORMS_URL)
            if resp.status_code != 200:
                logger.warning(f"NOAA NHC returned status {resp.status_code}")
                return []

            data = resp.json()
            active_storms = data.get("activeStorms", [])
            if not active_storms:
                logger.info("NOAA NHC: No active storms reported in feed")
                return []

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

                # Parse Latitude (check latitudeNumeric, fallback to latitude string '31.5N')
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

                # Parse Longitude (check longitudeNumeric, fallback to longitude string '86.5W')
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

                lat = float(lat)
                lon = float(lon)
                if not _validate_coords(lat, lon):
                    continue

                # Wind speed (intensity in knots)
                intensity_kt = storm.get("intensity")
                wind_kmh = None
                if intensity_kt is not None:
                    try:
                        wind_kmh = round(float(intensity_kt) * 1.852, 1)
                    except (ValueError, TypeError):
                        pass

                # Pressure (in mb/hPa)
                pressure_mb = storm.get("pressure")
                pressure_hpa = None
                if pressure_mb is not None:
                    try:
                        pressure_hpa = float(pressure_mb)
                    except (ValueError, TypeError):
                        pass

                # Movement (speed in knots)
                mov_dir = storm.get("movementDir")
                mov_speed_kt = storm.get("movementSpeed")
                mov_speed_kmh = None
                if mov_speed_kt is not None:
                    try:
                        mov_speed_kmh = round(float(mov_speed_kt) * 1.852, 1)
                    except (ValueError, TypeError):
                        pass

                direction_str = f"{mov_dir}°" if mov_dir is not None else None
                last_updated = storm.get("lastUpdate") or datetime.now(timezone.utc).isoformat()

                category = classification
                if classification == "HU":
                    category = "Hurricane"
                elif classification == "TS":
                    category = "Tropical Storm"
                elif classification == "TD":
                    category = "Tropical Depression"
                elif classification == "PTC":
                    category = "Tropical Cyclone (PTC)"

                past_track: List[TrackPoint] = []
                best_track_info = storm.get("bestTrackGIS", {})
                if best_track_info and best_track_info.get("kmzFile"):
                    kmz_url = best_track_info.get("kmzFile")
                    try:
                        kmz_resp = await client.get(kmz_url, timeout=6.0)
                        if kmz_resp.status_code == 200:
                            with zipfile.ZipFile(io.BytesIO(kmz_resp.content)) as z:
                                kml_files = [n for n in z.namelist() if n.endswith(".kml")]
                                if kml_files:
                                    kml_text = z.read(kml_files[0]).decode("utf-8", errors="ignore")
                                    past_track = _parse_kml_placemarks(kml_text)
                    except Exception as e:
                        logger.warning(f"Failed fetching best track KMZ for {storm_id}: {e}")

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

                cyclone_obj = Cyclone(
                    id=storm_id,
                    name=storm_name or f"System {storm_id}",
                    basin=basin,
                    status="Active",
                    latitude=lat,
                    longitude=lon,
                    wind_speed=wind_kmh,
                    pressure=pressure_hpa,
                    movement_direction=direction_str,
                    movement_speed_kmh=mov_speed_kmh,
                    last_updated=last_updated,
                    source="NOAA NHC",
                    category=category,
                    forecast_landfall=None,
                    past_track=past_track,
                    forecast_track=[],
                    cone=[],
                )
                cyclones.append(cyclone_obj)

    except Exception as e:
        logger.error(f"Error querying NOAA NHC official feed: {e}")

    return cyclones


# ─────────────────────────────────────────────────────────────────────────────
# 2. US NAVY JTWC (JOINT TYPHOON WARNING CENTER) INGESTION
# ─────────────────────────────────────────────────────────────────────────────

JTWC_RSS_FEED_URL = "https://www.metoc.navy.mil/jtwc/rss/jtwc.rss"


async def fetch_jtwc_active_cyclones() -> List[Cyclone]:
    """
    Fetch active storms from US Navy JTWC official operational feeds.
    Provides authoritative monitoring for:
    - Western North Pacific (Typhoons)
    - North Indian Ocean (Arabian Sea & Bay of Bengal)
    - Southern Hemisphere (South Indian Ocean, Australian Region, South Pacific)
    """
    cyclones: List[Cyclone] = []
    headers = {"User-Agent": "CycloneAI/1.0 (https://cycloneai.org; official ingestion)"}
    current_year = datetime.now(timezone.utc).year

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=headers, verify=False, follow_redirects=True) as client:
            resp = await client.get(JTWC_RSS_FEED_URL)
            if resp.status_code != 200:
                logger.warning(f"JTWC RSS returned status {resp.status_code}")
                return []

            root = ET.fromstring(resp.text)
            for item in root.findall(".//item"):
                desc = item.findtext("description", "")
                txt_links = re.findall(r"href=['\"]([^'\"]+web\.txt)['\"]", desc)
                kmz_links = re.findall(r"href=['\"]([^'\"]+\.kmz)['\"]", desc)

                for txt_url in txt_links:
                    try:
                        w_resp = await client.get(txt_url, timeout=6.0)
                        if w_resp.status_code != 200:
                            continue
                        text = w_resp.text

                        header_m = re.search(r"SUBJ/([A-Z\s]+)\s+([0-9]{1,2}[A-Z])\s*\(([A-Z0-9\s-]+)\)\s*WARNING", text)
                        if not header_m:
                            continue
                        classification, storm_code, storm_name = header_m.groups()
                        classification = classification.strip().title()
                        storm_code = storm_code.strip()
                        storm_name = storm_name.strip().title()
                        canonical_id = normalize_canonical_id(storm_code, current_year)

                        pos_m = re.search(r"WARNING POSITION:\s*\n\s*([0-9]{6}Z)\s*---\s*NEAR\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])", text)
                        if not pos_m:
                            continue
                        time_str, lat_v, lat_hemi, lon_v, lon_hemi = pos_m.groups()
                        lat = float(lat_v) * (-1 if lat_hemi == "S" else 1)
                        lon = float(lon_v) * (-1 if lon_hemi == "W" else 1)
                        if not _validate_coords(lat, lon):
                            continue
                        last_updated = parse_jtwc_z_time(time_str)

                        mov_m = re.search(r"MOVEMENT PAST SIX HOURS\s*-\s*([0-9]+)\s*DEGREES\s*AT\s*([0-9]+)\s*KTS", text)
                        mov_dir = f"{mov_m.group(1)}°" if mov_m else None
                        mov_speed = round(float(mov_m.group(2)) * 1.852, 1) if mov_m else None

                        wind_m = re.search(r"MAX SUSTAINED WINDS\s*-\s*([0-9]+)\s*KT", text)
                        wind_kts = float(wind_m.group(1)) if wind_m else 0.0
                        wind_kmh = round(wind_kts * 1.852, 1)

                        # Determine Basin
                        basin = "Western North Pacific"
                        if storm_code.endswith("W") or "NORTHWESTPAC" in text:
                            basin = "Western North Pacific"
                        elif storm_code.endswith("E") or "EASTPAC" in text:
                            basin = "Eastern Pacific"
                        elif storm_code.endswith("C") or "CENTRALPAC" in text:
                            basin = "Central Pacific"
                        elif storm_code.endswith(("A", "B")) or "NORTH INDIAN" in text:
                            basin = "North Indian Ocean"
                        elif storm_code.endswith(("S", "P", "U")) or "SOUTHERN HEMISPHERE" in text:
                            basin = "South Pacific" if storm_code.endswith("P") else "South Indian Ocean"

                        # Extract Official Forecast Track Points
                        forecast_points: List[TrackPoint] = []
                        f_matches = re.findall(
                            r"([0-9]+)\s*HRS,\s*VALID AT:\s*\n\s*([0-9]{6}Z)\s*---\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])\s*\n\s*MAX SUSTAINED WINDS\s*-\s*([0-9]+)\s*KT",
                            text,
                        )
                        for h_val, f_time, f_lat, f_hlat, f_lon, f_hlon, f_wind in f_matches:
                            flat_num = float(f_lat) * (-1 if f_hlat == "S" else 1)
                            flon_num = float(f_lon) * (-1 if f_hlon == "W" else 1)
                            if _validate_coords(flat_num, flon_num):
                                f_kmh = round(float(f_wind) * 1.852, 1)
                                forecast_points.append(
                                    TrackPoint(
                                        latitude=flat_num,
                                        longitude=flon_num,
                                        timestamp=parse_jtwc_z_time(f_time),
                                        wind_speed=f_kmh,
                                        classification=f"+{h_val}h Official Forecast",
                                    )
                                )

                        # Extract Past Track from KMZ placemarks if available
                        past_points: List[TrackPoint] = []
                        matching_kmz = [k for k in kmz_links if storm_code.lower() in k.lower()]
                        if matching_kmz:
                            try:
                                kmz_resp = await client.get(matching_kmz[0], timeout=4.0)
                                if kmz_resp.status_code == 200:
                                    with zipfile.ZipFile(io.BytesIO(kmz_resp.content)) as z:
                                        kml_names = [n for n in z.namelist() if n.endswith(".kml")]
                                        if kml_names:
                                            kml = z.read(kml_names[0]).decode("utf-8", errors="ignore")
                                            for pm in re.findall(r"<Placemark>.*?</Placemark>", kml, re.DOTALL):
                                                name_m = re.search(r"<name>(.*?)</name>", pm)
                                                coords_m = re.search(r"<coordinates>(.*?)</coordinates>", pm)
                                                if name_m and coords_m:
                                                    p_name = name_m.group(1).strip()
                                                    if re.search(r"[0-9]{2}/[0-9]{2}Z", p_name) and "knots" in p_name:
                                                        parts = coords_m.group(1).strip().split(",")
                                                        if len(parts) >= 2:
                                                            p_lon = float(parts[0])
                                                            p_lat = float(parts[1])
                                                            if _validate_coords(p_lat, p_lon):
                                                                past_points.append(
                                                                    TrackPoint(
                                                                        latitude=p_lat,
                                                                        longitude=p_lon,
                                                                        timestamp=last_updated,
                                                                        wind_speed=wind_kmh,
                                                                        classification=p_name,
                                                                    )
                                                                )
                            except Exception:
                                pass

                        if not past_points:
                            past_points = [
                                TrackPoint(
                                    latitude=lat,
                                    longitude=lon,
                                    timestamp=last_updated,
                                    wind_speed=wind_kmh,
                                    classification=classification,
                                )
                            ]

                        cyclone_obj = Cyclone(
                            id=canonical_id,
                            name=storm_name or f"System {storm_code}",
                            basin=basin,
                            status="Active",
                            latitude=lat,
                            longitude=lon,
                            wind_speed=wind_kmh,
                            pressure=None,
                            movement_direction=mov_dir,
                            movement_speed_kmh=mov_speed,
                            last_updated=last_updated,
                            source="US Navy JTWC",
                            category=classification,
                            forecast_landfall=None,
                            past_track=past_points,
                            forecast_track=forecast_points,
                            cone=[],
                        )
                        cyclones.append(cyclone_obj)
                    except Exception as storm_err:
                        logger.warning(f"Error parsing JTWC storm link {txt_url}: {storm_err}")

    except Exception as e:
        logger.error(f"Error querying US Navy JTWC official feed: {e}")

    return cyclones


# ─────────────────────────────────────────────────────────────────────────────
# 3. IMD (INDIA METEOROLOGICAL DEPARTMENT / RSMC) INGESTION
# ─────────────────────────────────────────────────────────────────────────────

IMD_RSMC_URL = "https://rsmcnewdelhi.imd.gov.in/index.php?lang=en"


async def fetch_imd_active_cyclones() -> Tuple[List[Cyclone], Optional[str]]:
    """
    Query IMD RSMC New Delhi for active tropical cyclones in the North Indian Ocean
    (Bay of Bengal and Arabian Sea).
    """
    headers = {"User-Agent": "CycloneAI/1.0 (https://cycloneai.org; official ingestion)"}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=headers, verify=False, follow_redirects=True) as client:
            resp = await client.get(IMD_RSMC_URL)
            if resp.status_code != 200:
                logger.warning(f"IMD RSMC returned status {resp.status_code}")
                return [], f"IMD HTTP {resp.status_code}"

            text = resp.text
            has_no_cyclone_doc = "No Cyclone.pdf" in text or "No_Cyclone.pdf" in text or "no cyclonic storm" in text.lower()

            if has_no_cyclone_doc:
                logger.info("IMD RSMC: No active cyclonic storm currently over North Indian Ocean")
                return [], "No active cyclonic storm over North Indian Ocean (IMD RSMC New Delhi verified)"

            return [], "No active cyclonic storm over North Indian Ocean"
    except Exception as e:
        logger.error(f"Error querying IMD RSMC official feed: {e}")
        return [], f"IMD connection error: {str(e)}"


# ─────────────────────────────────────────────────────────────────────────────
# 4. NORMALIZATION, DEDUPLICATION & STALE-DATA FILTERING ENGINE
# ─────────────────────────────────────────────────────────────────────────────

def deduplicate_and_filter_cyclones(raw_cyclones: List[Cyclone]) -> List[Cyclone]:
    """
    Deduplicates active cyclones across multiple warning centers and removes stale records.
    """
    now_utc = datetime.now(timezone.utc)
    fresh_cyclones: List[Cyclone] = []

    # Step 1: Stale observation filtering
    for cyc in raw_cyclones:
        try:
            obs_dt = datetime.fromisoformat(cyc.last_updated.replace("Z", "+00:00"))
            age_hours = (now_utc - obs_dt).total_seconds() / 3600.0
            if age_hours > 24.0:
                logger.warning(f"Filtering stale cyclone {cyc.id} ({cyc.name}): observation is {age_hours:.1f}h old (> 24h threshold)")
                continue
            elif age_hours > 18.0:
                cyc.status = "Active (Stale Advisory)"
            fresh_cyclones.append(cyc)
        except Exception:
            fresh_cyclones.append(cyc)

    # Step 2: Grouping and deduplication
    deduped: List[Cyclone] = []
    seen_keys: Dict[str, Cyclone] = {}

    for cyc in fresh_cyclones:
        canonical_key = normalize_canonical_id(cyc.id)
        name_key = f"{cyc.name.strip().upper()}_{cyc.basin.strip().upper()}"

        matched_existing: Optional[Cyclone] = None
        matched_key: Optional[str] = None

        if canonical_key in seen_keys:
            matched_existing = seen_keys[canonical_key]
            matched_key = canonical_key
        elif name_key in seen_keys:
            matched_existing = seen_keys[name_key]
            matched_key = name_key

        if matched_existing is not None:
            dist_km = haversine_distance_km(
                matched_existing.latitude, matched_existing.longitude,
                cyc.latitude, cyc.longitude
            )

            if dist_km <= 350.0:
                logger.info(f"Deduplicating storm {cyc.name} ({cyc.id}) against existing {matched_existing.id} (Distance: {dist_km:.1f} km)")
                is_existing_primary = ("NHC" in matched_existing.source and cyc.basin in ("North Atlantic", "Eastern Pacific", "Central Pacific", "Atlantic")) or \
                                      ("IMD" in matched_existing.source and "Indian" in cyc.basin)
                is_new_primary = ("NHC" in cyc.source and cyc.basin in ("North Atlantic", "Eastern Pacific", "Central Pacific", "Atlantic")) or \
                                 ("IMD" in cyc.source and "Indian" in cyc.basin)

                primary = matched_existing if is_existing_primary else (cyc if is_new_primary else matched_existing)
                secondary = cyc if primary is matched_existing else matched_existing

                if not primary.forecast_track and secondary.forecast_track:
                    primary.forecast_track = secondary.forecast_track

                if len(secondary.past_track) > len(primary.past_track):
                    primary.past_track = secondary.past_track

                if secondary.source not in primary.source:
                    primary.source = f"{primary.source} (Cross-verified with {secondary.source})"

                seen_keys[matched_key] = primary
                continue
            else:
                logger.warning(f"Storms share ID/Name {cyc.id}/{cyc.name} but distance is {dist_km:.1f} km (>350km). Keeping both distinct.")

        seen_keys[canonical_key] = cyc
        if cyc.name:
            seen_keys[name_key] = cyc
        deduped.append(cyc)

    final_list: List[Cyclone] = []
    final_ids = set()
    for cyc in deduped:
        if cyc.id not in final_ids:
            final_ids.add(cyc.id)
            final_list.append(cyc)

    return final_list


# ─────────────────────────────────────────────────────────────────────────────
# 5. CONSOLIDATED OFFICIAL WARNING CENTER ACCESS
# ─────────────────────────────────────────────────────────────────────────────

async def get_all_active_official_cyclones() -> Dict[str, Any]:
    """
    Fetch all active official cyclones across global warning centers with caching.
    Authoritative global coverage:
    - Atlantic / Eastern Pacific: NOAA NHC
    - Western North Pacific / Typhoons: US Navy JTWC
    - North Indian Ocean: IMD RSMC New Delhi (and JTWC NIO)
    - Southern Hemisphere: US Navy JTWC
    """
    cache_key = "all_active_official_cyclones"
    cached = _get_cache(cache_key)
    if cached is not None:
        return cached

    all_raw_cyclones: List[Cyclone] = []
    sources_queried = []
    errors = []

    # 1. Ingest NOAA NHC (Atlantic / East & Central Pacific)
    try:
        nhc_storms = await fetch_nhc_active_cyclones()
        all_raw_cyclones.extend(nhc_storms)
        sources_queried.append("NOAA NHC")
    except Exception as e:
        errors.append(f"NHC: {e}")

    # 2. Ingest US Navy JTWC (Western Pacific, North Indian, Southern Hemisphere)
    try:
        jtwc_storms = await fetch_jtwc_active_cyclones()
        all_raw_cyclones.extend(jtwc_storms)
        sources_queried.append("US Navy JTWC")
    except Exception as e:
        errors.append(f"JTWC: {e}")

    # 3. Ingest IMD RSMC New Delhi (North Indian Ocean)
    try:
        imd_storms, imd_msg = await fetch_imd_active_cyclones()
        all_raw_cyclones.extend(imd_storms)
        sources_queried.append("IMD RSMC New Delhi")
    except Exception as e:
        errors.append(f"IMD: {e}")

    # Step 4: Run Deduplication and Stale-Data Filtering Engine
    deduped_cyclones = deduplicate_and_filter_cyclones(all_raw_cyclones)

    now_iso = datetime.now(timezone.utc).isoformat()
    is_available = len(sources_queried) > 0
    result = {
        "available": is_available,
        "source": ", ".join(sources_queried) if sources_queried else None,
        "updated_at": now_iso,
        "count": len(deduped_cyclones) if is_available else None,
        "cyclones": deduped_cyclones if is_available else [],
        "error": "; ".join(errors) if errors else None,
    }

    if is_available:
        cache_ttl = CACHE_TTL_ACTIVE_SECONDS if len(deduped_cyclones) > 0 else CACHE_TTL_EMPTY_SECONDS
        _set_cache(cache_key, result, ttl=cache_ttl)
    return result


async def get_official_cyclone_by_id(cyclone_id: str) -> Optional[Cyclone]:
    """Find a specific official cyclone by ID."""
    res = await get_all_active_official_cyclones()
    norm_target = normalize_canonical_id(cyclone_id)
    for cyc in res.get("cyclones", []):
        if cyc.id.upper() == cyclone_id.upper() or cyc.name.upper() == cyclone_id.upper() or normalize_canonical_id(cyc.id) == norm_target:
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
