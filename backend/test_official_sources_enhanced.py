import asyncio
import httpx
import re
import math
import zipfile
import io
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple

def parse_jtwc_z_time(z_time: str, ref_dt: Optional[datetime] = None) -> str:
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

def normalize_storm_id(raw_id: str, current_year: int = 2026) -> str:
    raw = raw_id.strip().upper()
    m = re.match(r"^([0-9]{1,2})([A-Z])$", raw)
    if m:
        num, letter = m.groups()
        basin_prefix = {"W": "WP", "E": "EP", "C": "CP", "A": "IO", "B": "IO", "S": "SH", "P": "SH"}.get(letter, letter)
        return f"{basin_prefix}{int(num):02d}{current_year}"
    return raw

async def fetch_jtwc_active_cyclones() -> List[Dict[str, Any]]:
    url = "https://www.metoc.navy.mil/jtwc/rss/jtwc.rss"
    headers = {"User-Agent": "CycloneAI/1.0 (https://cycloneai.org; official ingestion)"}
    cyclones = []
    current_year = datetime.now(timezone.utc).year

    try:
        async with httpx.AsyncClient(timeout=8.0, headers=headers, verify=False) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                print(f"JTWC returned {resp.status_code}")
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
                        
                        # Extract header
                        header_m = re.search(r"SUBJ/([A-Z\s]+)\s+([0-9]{1,2}[A-Z])\s*\(([A-Z0-9\s-]+)\)\s*WARNING", text)
                        if not header_m:
                            continue
                        classification, storm_code, storm_name = header_m.groups()
                        classification = classification.strip().title()
                        storm_code = storm_code.strip()
                        storm_name = storm_name.strip().title()
                        canonical_id = normalize_storm_id(storm_code, current_year)

                        # Extract Warning Position
                        pos_m = re.search(r"WARNING POSITION:\s*\n\s*([0-9]{6}Z)\s*---\s*NEAR\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])", text)
                        if not pos_m:
                            continue
                        time_str, lat_v, lat_hemi, lon_v, lon_hemi = pos_m.groups()
                        lat = float(lat_v) * (-1 if lat_hemi == "S" else 1)
                        lon = float(lon_v) * (-1 if lon_hemi == "W" else 1)
                        last_updated = parse_jtwc_z_time(time_str)

                        # Extract Movement
                        mov_m = re.search(r"MOVEMENT PAST SIX HOURS\s*-\s*([0-9]+)\s*DEGREES\s*AT\s*([0-9]+)\s*KTS", text)
                        mov_dir = f"{mov_m.group(1)}°" if mov_m else None
                        mov_speed = round(float(mov_m.group(2)) * 1.852, 1) if mov_m else None

                        # Extract Wind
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
                        elif storm_code.endswith(("S", "P")) or "SOUTHERN HEMISPHERE" in text:
                            basin = "South Pacific" if storm_code.endswith("P") else "South Indian Ocean"

                        # Extract Forecast Points
                        forecast_points = []
                        f_matches = re.findall(r"([0-9]+)\s*HRS,\s*VALID AT:\s*\n\s*([0-9]{6}Z)\s*---\s*([0-9.]+)([NS])\s+([0-9.]+)([EW])\s*\n\s*MAX SUSTAINED WINDS\s*-\s*([0-9]+)\s*KT", text)
                        for h_val, f_time, f_lat, f_hlat, f_lon, f_hlon, f_wind in f_matches:
                            flat_num = float(f_lat) * (-1 if f_hlat == "S" else 1)
                            flon_num = float(f_lon) * (-1 if f_hlon == "W" else 1)
                            f_kmh = round(float(f_wind) * 1.852, 1)
                            forecast_points.append({
                                "latitude": flat_num,
                                "longitude": flon_num,
                                "timestamp": parse_jtwc_z_time(f_time),
                                "wind_speed": f_kmh,
                                "classification": f"+{h_val}h Forecast",
                            })

                        # Optional KMZ Past Track Fetch
                        past_points = []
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
                                                    # Check if placemark is a historical/current fix (contains date/time)
                                                    if re.search(r"[0-9]{2}/[0-9]{2}Z", p_name) and "knots" in p_name:
                                                        parts = coords_m.group(1).strip().split(",")
                                                        if len(parts) >= 2:
                                                            p_lon = float(parts[0])
                                                            p_lat = float(parts[1])
                                                            past_points.append({
                                                                "latitude": p_lat,
                                                                "longitude": p_lon,
                                                                "timestamp": last_updated,
                                                                "wind_speed": wind_kmh,
                                                                "classification": p_name,
                                                            })
                            except Exception as kmz_err:
                                pass

                        if not past_points:
                            past_points = [{
                                "latitude": lat,
                                "longitude": lon,
                                "timestamp": last_updated,
                                "wind_speed": wind_kmh,
                                "classification": classification,
                            }]

                        cyclones.append({
                            "id": canonical_id,
                            "raw_id": storm_code,
                            "name": storm_name,
                            "basin": basin,
                            "status": "Active",
                            "latitude": lat,
                            "longitude": lon,
                            "wind_speed": wind_kmh,
                            "movement_direction": mov_dir,
                            "movement_speed_kmh": mov_speed,
                            "last_updated": last_updated,
                            "source": "US Navy JTWC",
                            "category": classification,
                            "past_track": past_points,
                            "forecast_track": forecast_points,
                        })
                    except Exception as err:
                        print(f"Error parsing JTWC storm link {txt_url}: {err}")

    except Exception as e:
        print(f"Error in JTWC fetch: {e}")

    return cyclones

async def main():
    print("Testing JTWC active cyclones fetch...")
    cyclones = await fetch_jtwc_active_cyclones()
    print(f"Extracted {len(cyclones)} JTWC cyclones:")
    for c in cyclones:
        print(f" - [{c['id']}] {c['name']} ({c['category']}) in {c['basin']} @ ({c['latitude']}, {c['longitude']}), Winds: {c['wind_speed']} km/h, Forecast points: {len(c['forecast_track'])}, Past points: {len(c['past_track'])}")

asyncio.run(main())
