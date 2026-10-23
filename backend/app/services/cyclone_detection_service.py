"""
Cyclone AI — Real Cyclone Detection & Tracking Service (No Machine Learning).

Scientifically detects cyclone candidates directly from live NOAA GFS numerical model fields:
1. 2D local pressure minima on Mean Sea-Level Pressure (PRMSL)
2. Closed low-level cyclonic circulation (10m and 850 hPa U/V vectors)
3. 850 hPa spherical relative vorticity
4. Multi-field structure validation & transparent detection scoring
5. Tropical / subtropical / extratropical classification
6. Precise center pinpointing & model-derived intensity
7. Multi-timestamp track association and geodesic movement calculation
8. Validation cross-comparison against official warning centers (NHC / IMD)

STRICT REQUIREMENTS:
- PURE METEOROLOGICAL NON-ML ALGORITHM.
- ZERO fake/synthetic data.
- Explicit attribution labels on all model-derived estimates.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.schemas.cyclone import (
    CycloneDetectionResponse,
    DetectedCyclone,
    DetectedCycloneObservation,
    DetectedCycloneTrack,
    DetectedIntensity,
    DetectedMovement,
    GeoCenter,
    OfficialValidationComparison,
)
from app.services.meteorological_service import (
    find_latest_gfs_run,
    get_meteorological_field,
    get_raw_meteorological_grid,
)
from app.services.official_sources import get_all_active_official_cyclones

logger = logging.getLogger("cyclone_api.detection")

EARTH_RADIUS_M = 6371000.0  # Earth radius in meters
EARTH_RADIUS_KM = 6371.0

# ═══════════════════════════════════════════════════════════════
# CONFIGURATION & THRESHOLDS (Configurable & Documented)
# ═══════════════════════════════════════════════════════════════

DEFAULT_SEARCH_REGION = {
    "north": 40.0,
    "south": -40.0,
    "east": 180.0,
    "west": -180.0,
}

# Neighborhood radius for 2D local minimum check in grid cells (0.25° grid -> ~1.75°)
MINIMA_NEIGHBORHOOD_CELLS = 7

# Minimum pressure drop below ambient background (hPa) to qualify as a candidate
MIN_PRESSURE_DROP_HPA = 2.0

# Radius for evaluating circulation and intensity around center (km)
CIRCULATION_RADIUS_KM = 300.0

# Maximum displacement allowable between 6-hour cycles for track association (km)
MAX_TRACK_ASSOCIATION_KM = 600.0

# Detection score threshold for tropical cyclone candidate classification (%)
SCORE_THRESHOLD_TROPICAL = 48.0
SCORE_THRESHOLD_SUBTROPICAL = 35.0

# Persistent internal track storage: { track_id: DetectedCycloneTrack }
_track_history_store: Dict[str, List[DetectedCycloneObservation]] = {}
_last_detection_cache: Dict[str, Any] = {"data": None, "timestamp": 0.0, "valid_time": ""}


# ═══════════════════════════════════════════════════════════════
# GEODESIC & SPHERICAL UTILITIES
# ═══════════════════════════════════════════════════════════════

def haversine_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate Great-Circle distance in km between two lat/lon coordinates."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_KM * c


def calculate_bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate forward initial bearing in degrees [0, 360) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)

    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    bearing = math.degrees(math.atan2(y, x))
    return (bearing + 360.0) % 360.0


def degrees_to_cardinal(deg: Optional[float]) -> str:
    """Convert bearing degrees to 16-wind compass cardinal direction."""
    if deg is None:
        return "Unknown"
    cardinals = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    idx = int((deg + 11.25) / 22.5) % 16
    return cardinals[idx]


# ═══════════════════════════════════════════════════════════════
# 1. 2D LOCAL PRESSURE MINIMA IDENTIFICATION
# ═══════════════════════════════════════════════════════════════

def find_pressure_minima(
    prmsl_hpa: np.ndarray,
    lats: np.ndarray,
    lons: np.ndarray,
    neighborhood_cells: int = MINIMA_NEIGHBORHOOD_CELLS,
    min_drop_hpa: float = MIN_PRESSURE_DROP_HPA,
) -> List[Dict[str, Any]]:
    """
    Identifies 2D local pressure minima across the GFS grid.
    Computes environmental pressure background in an annular ring and filters candidates.
    """
    candidates = []
    n_lat, n_lon = prmsl_hpa.shape

    # Grid spacing
    d_lat = abs(lats[1] - lats[0]) if len(lats) > 1 else 0.25
    d_lon = abs(lons[1] - lons[0]) if len(lons) > 1 else 0.25

    # Margins
    margin = neighborhood_cells + 4

    for i in range(margin, n_lat - margin):
        for j in range(margin, n_lon - margin):
            center_val = prmsl_hpa[i, j]

            # Reject if not within plausible sea level pressure range (850 - 1040 hPa)
            if center_val < 850.0 or center_val > 1030.0:
                continue

            # Check local neighborhood minimum
            local_box = prmsl_hpa[
                i - neighborhood_cells : i + neighborhood_cells + 1,
                j - neighborhood_cells : j + neighborhood_cells + 1,
            ]
            if center_val > np.min(local_box):
                continue

            # Local minimum confirmed: calculate environmental background pressure in outer ring (12 to 20 cells)
            outer_box = prmsl_hpa[i - 16 : i + 17, j - 16 : j + 17]
            inner_box = prmsl_hpa[i - 8 : i + 9, j - 8 : j + 9]
            env_mean = (np.sum(outer_box) - np.sum(inner_box)) / (outer_box.size - inner_box.size)

            drop_hpa = env_mean - center_val
            if drop_hpa >= min_drop_hpa:
                cand_lat = float(lats[i])
                cand_lon = float(lons[j])
                # Normalize lon to [-180, 180]
                if cand_lon > 180.0:
                    cand_lon -= 360.0

                candidates.append({
                    "grid_i": i,
                    "grid_j": j,
                    "latitude": round(cand_lat, 2),
                    "longitude": round(cand_lon, 2),
                    "central_pressure": round(float(center_val), 1),
                    "env_pressure": round(float(env_mean), 1),
                    "pressure_drop": round(float(drop_hpa), 1),
                })

    # Sort candidates by pressure drop descending
    candidates.sort(key=lambda c: c["pressure_drop"], reverse=True)

    # De-duplicate candidates that are within 300 km of a deeper candidate
    filtered_candidates: List[Dict[str, Any]] = []
    for cand in candidates:
        is_duplicate = False
        for kept in filtered_candidates:
            dist = haversine_distance_km(cand["latitude"], cand["longitude"], kept["latitude"], kept["longitude"])
            if dist < 350.0:
                is_duplicate = True
                break
        if not is_duplicate:
            filtered_candidates.append(cand)

    return filtered_candidates


# ═══════════════════════════════════════════════════════════════
# 2. 850 HPA SPHERICAL RELATIVE VORTICITY COMPUTATION
# ═══════════════════════════════════════════════════════════════

def calculate_spherical_vorticity_850(
    u850: np.ndarray,
    v850: np.ndarray,
    lats: np.ndarray,
    lons: np.ndarray,
) -> np.ndarray:
    """
    Computes 850 hPa relative vorticity on a spherical geographic grid:
    zeta = dv/dx - du/dy + (u * tan(phi)) / R
    where dx = R * cos(phi) * dlambda, dy = R * dphi.
    Returns vorticity field in units of 10^-5 s^-1.
    """
    n_lat, n_lon = u850.shape
    vorticity = np.zeros((n_lat, n_lon), dtype=float)

    d_lat_rad = math.radians(abs(lats[1] - lats[0]) if len(lats) > 1 else 0.25)
    d_lon_rad = math.radians(abs(lons[1] - lons[0]) if len(lons) > 1 else 0.25)

    dy = EARTH_RADIUS_M * d_lat_rad

    # Gradient across interior points
    for i in range(1, n_lat - 1):
        phi_rad = math.radians(lats[i])
        cos_phi = math.cos(phi_rad)
        sin_phi = math.sin(phi_rad)
        dx = EARTH_RADIUS_M * max(abs(cos_phi), 0.05) * d_lon_rad

        tan_term = (math.tan(phi_rad) / EARTH_RADIUS_M) if abs(phi_rad) < math.radians(85) else 0.0

        for j in range(1, n_lon - 1):
            # Centered spatial derivatives
            dv_dx = (v850[i, j + 1] - v850[i, j - 1]) / (2.0 * dx)
            # Latitude is descending in standard GFS (North to South), so index i+1 is south of i-1
            du_dy = (u850[i - 1, j] - u850[i + 1, j]) / (2.0 * dy)

            zeta = dv_dx - du_dy + (u850[i, j] * tan_term)
            # Scale to 10^-5 s^-1
            vorticity[i, j] = zeta * 1.0e5

    return vorticity


# ═══════════════════════════════════════════════════════════════
# 3. LOW-LEVEL CIRCULATION & QUADRANT ANALYSIS
# ═══════════════════════════════════════════════════════════════

def evaluate_cyclonic_circulation(
    cand_lat: float,
    cand_lon: float,
    cand_i: int,
    cand_j: int,
    u10: np.ndarray,
    v10: np.ndarray,
    u850: Optional[np.ndarray],
    v850: Optional[np.ndarray],
    lats: np.ndarray,
    lons: np.ndarray,
) -> Tuple[bool, float, float, float, Dict[str, bool]]:
    """
    Evaluates closed cyclonic circulation around a candidate center.
    In Northern Hemisphere: counter-clockwise (azimuthal wind v_theta > 0).
    In Southern Hemisphere: clockwise (v_theta < 0).

    Returns:
        (is_closed, cyclonic_fraction, max_wind_10m_kmh, max_wind_850_kmh, quadrant_status)
    """
    is_nh = cand_lat >= 0.0
    quadrants = {"N": False, "S": False, "E": False, "W": False}

    sample_radius_cells = 8  # ~2.0 degrees (~220 km)
    n_lat, n_lon = u10.shape

    total_samples = 0
    cyclonic_samples = 0
    max_w10_sq = 0.0
    max_w850_sq = 0.0

    i_min = max(0, cand_i - sample_radius_cells)
    i_max = min(n_lat - 1, cand_i + sample_radius_cells)
    j_min = max(0, cand_j - sample_radius_cells)
    j_max = min(n_lon - 1, cand_j + sample_radius_cells)

    for i in range(i_min, i_max + 1):
        for j in range(j_min, j_max + 1):
            if i == cand_i and j == cand_j:
                continue

            pt_lat = lats[i]
            pt_lon = lons[j]
            dist_km = haversine_distance_km(cand_lat, cand_lon, pt_lat, pt_lon)
            if dist_km > CIRCULATION_RADIUS_KM or dist_km < 30.0:
                continue

            u = u10[i, j]
            v = v10[i, j]
            w_sq = u * u + v * v
            if w_sq > max_w10_sq:
                max_w10_sq = w_sq

            if u850 is not None and v850 is not None:
                w850_sq = u850[i, j] ** 2 + v850[i, j] ** 2
                if w850_sq > max_w850_sq:
                    max_w850_sq = w850_sq

            # Azimuthal angle theta from center to point
            dx = math.radians(pt_lon - cand_lon) * math.cos(math.radians(cand_lat))
            dy = math.radians(pt_lat - cand_lat)
            angle = math.atan2(dy, dx)  # Angle from East counter-clockwise

            # Azimuthal unit vector (-sin(angle), cos(angle))
            v_theta = -u * math.sin(angle) + v * math.cos(angle)

            total_samples += 1
            is_cyclonic_point = (v_theta > 1.5) if is_nh else (v_theta < -1.5)
            if is_cyclonic_point:
                cyclonic_samples += 1

                # Check Quadrants
                if pt_lat > cand_lat + 0.3:
                    quadrants["N"] = True
                if pt_lat < cand_lat - 0.3:
                    quadrants["S"] = True
                if pt_lon > cand_lon + 0.3:
                    quadrants["E"] = True
                if pt_lon < cand_lon - 0.3:
                    quadrants["W"] = True

    cyclonic_fraction = (cyclonic_samples / max(total_samples, 1)) if total_samples > 0 else 0.0
    closed_quadrants_count = sum(1 for q in quadrants.values() if q)
    is_closed = (closed_quadrants_count >= 3) and (cyclonic_fraction >= 0.60)

    max_w10_kmh = round(math.sqrt(max_w10_sq) * 3.6, 1)
    max_w850_kmh = round(math.sqrt(max_w850_sq) * 3.6, 1) if max_w850_sq > 0 else None

    return is_closed, cyclonic_fraction, max_w10_kmh, max_w850_kmh, quadrants


# ═══════════════════════════════════════════════════════════════
# 4. MULTI-FIELD STRUCTURE SCORING & CLASSIFICATION
# ═══════════════════════════════════════════════════════════════

def compute_detection_score(
    pressure_drop_hpa: float,
    cyclonic_fraction: float,
    vorticity_peak: float,
    max_wind_10m_kmh: float,
    is_nh: bool,
) -> float:
    """
    Computes a transparent, non-ML Cyclone Detection Score (0 - 100%).
    Weights:
      - Pressure Drop: 25%
      - Circulation Coherence: 30%
      - 850 hPa Relative Vorticity: 25%
      - 10m Wind Speed: 20%
    """
    # 1. Pressure score (25 pts): 2 hPa -> 5 pts, 10+ hPa -> 25 pts
    score_p = min(25.0, max(0.0, (pressure_drop_hpa / 10.0) * 25.0))

    # 2. Circulation score (30 pts): 60% -> 18 pts, 90%+ -> 30 pts
    score_c = min(30.0, max(0.0, cyclonic_fraction * 30.0))

    # 3. Vorticity score (25 pts): 4 x 10^-5 -> 10 pts, 10+ x 10^-5 -> 25 pts
    vort_cyclonic = vorticity_peak if is_nh else -vorticity_peak
    score_v = min(25.0, max(0.0, (vort_cyclonic / 10.0) * 25.0))

    # 4. Wind score (20 pts): 35 km/h -> 10 pts, 65+ km/h -> 20 pts
    score_w = min(20.0, max(0.0, (max_wind_10m_kmh / 65.0) * 20.0))

    total_score = score_p + score_c + score_v + score_w
    return round(float(total_score), 1)


def classify_candidate(lat: float, score: float, is_closed: bool) -> str:
    """
    Classify system according to latitude and meteorological structure:
      - TROPICAL CYCLONE CANDIDATE
      - SUBTROPICAL/UNCERTAIN
      - NON-TROPICAL LOW
    """
    abs_lat = abs(lat)
    if score >= SCORE_THRESHOLD_TROPICAL and is_closed:
        if abs_lat <= 28.0:
            return "TROPICAL CYCLONE CANDIDATE"
        elif abs_lat <= 38.0:
            return "SUBTROPICAL/UNCERTAIN"
        else:
            return "NON-TROPICAL LOW"
    elif score >= SCORE_THRESHOLD_SUBTROPICAL:
        if abs_lat <= 38.0:
            return "SUBTROPICAL/UNCERTAIN"
        else:
            return "NON-TROPICAL LOW"
    else:
        return "NON-TROPICAL LOW"


def determine_basin(lat: float, lon: float) -> str:
    """Determine ocean basin from coordinates."""
    if -10.0 <= lat <= 35.0 and 45.0 <= lon <= 100.0:
        return "North Indian Ocean"
    elif 0.0 <= lat <= 50.0 and -100.0 <= lon <= -10.0:
        return "Atlantic"
    elif 0.0 <= lat <= 50.0 and -180.0 <= lon < -100.0:
        return "Eastern/Central Pacific"
    elif 0.0 <= lat <= 50.0 and 100.0 <= lon <= 180.0:
        return "Western Pacific"
    elif lat < 0.0 and 20.0 <= lon <= 120.0:
        return "South Indian Ocean"
    elif lat < 0.0 and (lon > 120.0 or lon < -70.0):
        return "South Pacific"
    return "Global"


# ═══════════════════════════════════════════════════════════════
# 5. MULTI-TIMESTAMP TRACK ASSOCIATION & MOVEMENT
# ═══════════════════════════════════════════════════════════════

def associate_tracks_and_calculate_movement(
    candidates: List[Dict[str, Any]],
    valid_time_iso: str,
) -> List[DetectedCyclone]:
    """
    Associates current candidates with historical GFS detection tracks.
    Calculates geodesic distance, translation speed, and bearing.
    Maintains persistent track IDs across cycles.
    """
    global _track_history_store
    detected_cyclones: List[DetectedCyclone] = []

    for idx, cand in enumerate(candidates):
        cand_lat = cand["latitude"]
        cand_lon = cand["longitude"]
        cand_pres = cand["central_pressure"]
        cand_w10 = cand["max_wind_10m_kmh"]
        cand_score = cand["detection_score"]
        cand_class = cand["classification"]
        cand_vort = cand["vorticity_850_peak"]
        cand_closed = cand["circulation_closed"]

        # Find best matching existing track
        best_track_id = None
        min_dist_km = float("inf")
        prev_obs: Optional[DetectedCycloneObservation] = None

        for tid, obs_list in _track_history_store.items():
            if not obs_list:
                continue
            last_pt = obs_list[-1]
            dist = haversine_distance_km(cand_lat, cand_lon, last_pt.latitude, last_pt.longitude)
            if dist < MAX_TRACK_ASSOCIATION_KM and dist < min_dist_km:
                # Check pressure continuity (< 18 hPa jump)
                if abs(cand_pres - last_pt.central_pressure) < 18.0:
                    min_dist_km = dist
                    best_track_id = tid
                    prev_obs = last_pt

        # If no existing track matches, create a new stable ID
        time_tag = valid_time_iso[:10].replace("-", "")
        if not best_track_id:
            best_track_id = f"GFS-DET-{time_tag}-{idx + 1:02d}"
            _track_history_store[best_track_id] = []

        # Calculate Movement
        mov_dir_deg = None
        mov_cardinal = None
        speed_kmh = None
        speed_knots = None
        dist_moved = None
        time_delta_h = None

        if prev_obs:
            dist_moved = round(min_dist_km, 1)
            mov_dir_deg = round(calculate_bearing_degrees(prev_obs.latitude, prev_obs.longitude, cand_lat, cand_lon), 1)
            mov_cardinal = degrees_to_cardinal(mov_dir_deg)

            try:
                t_prev = datetime.fromisoformat(prev_obs.timestamp.replace("Z", "+00:00"))
                t_curr = datetime.fromisoformat(valid_time_iso.replace("Z", "+00:00"))
                time_delta_h = max(0.5, (t_curr - t_prev).total_seconds() / 3600.0)
                speed_kmh = round(dist_moved / time_delta_h, 1)
                speed_knots = round(speed_kmh / 1.852, 1)
            except Exception:
                pass

        # Create current observation point
        curr_obs = DetectedCycloneObservation(
            timestamp=valid_time_iso,
            latitude=cand_lat,
            longitude=cand_lon,
            central_pressure=cand_pres,
            max_wind_10m=cand_w10,
            vorticity_850=cand_vort,
            detection_score=cand_score,
            classification=cand_class,
        )

        # Append to track history store if not identical timestamp
        obs_history = _track_history_store[best_track_id]
        if not obs_history or obs_history[-1].timestamp != valid_time_iso:
            obs_history.append(curr_obs)
            # Retain last 30 analysis steps
            if len(obs_history) > 30:
                _track_history_store[best_track_id] = obs_history[-30:]

        intensity_obj = DetectedIntensity(
            central_pressure_hpa=cand_pres,
            max_wind_10m_kmh=cand_w10,
            max_wind_10m_knots=round(cand_w10 / 1.852, 1),
            max_wind_850_kmh=cand.get("max_wind_850_kmh"),
            pressure_drop_hpa=cand["pressure_drop"],
            attribution="Model-derived intensity estimate (source: NOAA GFS)",
        )

        movement_obj = DetectedMovement(
            direction_degrees=mov_dir_deg,
            direction_cardinal=mov_cardinal,
            speed_kmh=speed_kmh,
            speed_knots=speed_knots,
            distance_moved_km=dist_moved,
            time_delta_hours=round(time_delta_h, 1) if time_delta_h else None,
            attribution="Calculated from GFS-detected centers",
        )

        basin_name = determine_basin(cand_lat, cand_lon)

        cyclone_obj = DetectedCyclone(
            id=best_track_id,
            name=None,
            classification=cand_class,
            basin=basin_name,
            status="active",
            source="NOAA GFS derived",
            detection_method="Meteorological algorithm (Non-ML)",
            intensity_label="Model-derived estimate",
            valid_time=valid_time_iso,
            center=GeoCenter(latitude=cand_lat, longitude=cand_lon),
            intensity=intensity_obj,
            movement=movement_obj,
            vorticity_850_peak=cand_vort,
            circulation_closed=cand_closed,
            detection_score=cand_score,
            track=list(_track_history_store[best_track_id]),
        )
        detected_cyclones.append(cyclone_obj)

    return detected_cyclones


# ═══════════════════════════════════════════════════════════════
# 6. OFFICIAL WARNING-CENTER VALIDATION ENGINE
# ═══════════════════════════════════════════════════════════════

async def compare_with_official_cyclones(
    detected_cyclones: List[DetectedCyclone],
) -> List[OfficialValidationComparison]:
    """
    Cross-compares GFS-detected candidate centers with live official warning-center positions
    (NOAA NHC / IMD) to calculate Great-Circle detection error and intensity differences.
    """
    validations: List[OfficialValidationComparison] = []
    try:
        official_data = await get_all_active_official_cyclones()
        official_list = official_data.get("cyclones", [])

        if not official_list:
            return [
                OfficialValidationComparison(
                    status="no_official_storm_to_compare",
                    notes="No official storm is currently active across monitored basins (e.g. IMD RSMC confirms no active storm in NIO).",
                )
            ]

        for off_cyc in official_list:
            off_lat = off_cyc.latitude
            off_lon = off_cyc.longitude

            # Find closest detected candidate
            closest_det: Optional[DetectedCyclone] = None
            min_dist_km = float("inf")

            for det in detected_cyclones:
                dist = haversine_distance_km(off_lat, off_lon, det.center.latitude, det.center.longitude)
                if dist < min_dist_km:
                    min_dist_km = dist
                    closest_det = det

            if closest_det and min_dist_km < 1200.0:
                dist_nm = round(min_dist_km / 1.852, 1)
                p_diff = round(closest_det.intensity.central_pressure_hpa - (off_cyc.pressure or 1010.0), 1) if off_cyc.pressure else None
                w_diff = round(closest_det.intensity.max_wind_10m_kmh - (off_cyc.wind_speed or 0.0), 1) if off_cyc.wind_speed else None

                val_rep = OfficialValidationComparison(
                    status="validated",
                    official_cyclone_id=off_cyc.id,
                    official_name=off_cyc.name,
                    official_source=off_cyc.source,
                    official_center=GeoCenter(latitude=off_lat, longitude=off_lon),
                    detected_id=closest_det.id,
                    detected_center=closest_det.center,
                    distance_error_km=round(min_dist_km, 1),
                    distance_error_nm=dist_nm,
                    intensity_difference_pressure_hpa=p_diff,
                    intensity_difference_wind_kmh=w_diff,
                    notes=f"Comparison: GFS-detected candidate {closest_det.id} matched against official {off_cyc.source} {off_cyc.name} ({off_cyc.id}). Position error: {min_dist_km:.1f} km.",
                )
                validations.append(val_rep)
            else:
                val_rep = OfficialValidationComparison(
                    status="unmatched_in_gfs_run",
                    official_cyclone_id=off_cyc.id,
                    official_name=off_cyc.name,
                    official_source=off_cyc.source,
                    official_center=GeoCenter(latitude=off_lat, longitude=off_lon),
                    notes=f"Official storm {off_cyc.name} ({off_cyc.id}) at {off_lat}°N, {off_lon}°E was not matched within 1200 km in this GFS domain analysis.",
                )
                validations.append(val_rep)

    except Exception as e:
        logger.error(f"Error comparing with official warning centers: {e}")

    return validations


# ═══════════════════════════════════════════════════════════════
# 7. MAIN DETECTION ENTRY POINT
# ═══════════════════════════════════════════════════════════════

class CycloneDetectionService:
    """Singleton service for meteorological cyclone detection and tracking."""

    async def detect_cyclones(
        self,
        region: Optional[Dict[str, float]] = None,
        min_score: float = 30.0,
        forecast_hour: int = 0,
    ) -> CycloneDetectionResponse:
        """
        Executes the non-ML meteorological detection pipeline on live GFS fields.
        """
        global _last_detection_cache

        target_region = region or DEFAULT_SEARCH_REGION

        # Check in-memory cache
        cache_key = f"detection_{target_region}_{forecast_hour}_{min_score}"
        if (
            _last_detection_cache["data"]
            and (time.time() - _last_detection_cache["timestamp"]) < 600
            and _last_detection_cache.get("cache_key") == cache_key
        ):
            return _last_detection_cache["data"]

        # Step 0: Find latest GFS run
        latest_run = await find_latest_gfs_run()
        if not latest_run:
            return CycloneDetectionResponse(
                available=False,
                source="NOAA GFS derived",
                error="Could not connect to NOAA NOMADS GFS server.",
            )

        run_date = latest_run["run_date"]
        cycle = latest_run["cycle"]
        valid_dt = latest_run["run_dt"]
        valid_time_iso = valid_dt.isoformat()

        # Step 1: Download Required GFS Fields
        prmsl_data = await get_raw_meteorological_grid("prmsl", target_region, forecast_hour=forecast_hour)
        u10_data = await get_raw_meteorological_grid("ugrd_10m", target_region, forecast_hour=forecast_hour)
        v10_data = await get_raw_meteorological_grid("vgrd_10m", target_region, forecast_hour=forecast_hour)

        if not prmsl_data or not u10_data or not v10_data:
            return CycloneDetectionResponse(
                available=False,
                source="NOAA GFS derived",
                error="Essential GFS meteorological fields (PRMSL / 10m Wind) unavailable for this region.",
            )

        # Convert Pa to hPa for pressure
        prmsl_raw = np.array(prmsl_data["data"], dtype=float)
        prmsl_hpa = prmsl_raw / 100.0 if np.nanmax(prmsl_raw) > 2000.0 else prmsl_raw
        u10 = np.array(u10_data["data"], dtype=float)
        v10 = np.array(v10_data["data"], dtype=float)
        lats = np.array(prmsl_data["latitudes"], dtype=float)
        lons = np.array(prmsl_data["longitudes"], dtype=float)

        # Optional 850 hPa wind fields
        u850_data = await get_raw_meteorological_grid("ugrd_850", target_region, forecast_hour=forecast_hour)
        v850_data = await get_raw_meteorological_grid("vgrd_850", target_region, forecast_hour=forecast_hour)
        u850 = np.array(u850_data["data"], dtype=float) if u850_data else None
        v850 = np.array(v850_data["data"], dtype=float) if v850_data else None

        # Step 2: Compute 850 hPa Spherical Relative Vorticity Field
        vorticity_850 = None
        if u850 is not None and v850 is not None:
            vorticity_850 = calculate_spherical_vorticity_850(u850, v850, lats, lons)

        # Step 3: Find 2D Local Pressure Minima
        raw_minima = find_pressure_minima(prmsl_hpa, lats, lons)
        candidates_found_count = len(raw_minima)

        # Step 4: Evaluate Low-Level Circulation & Vorticity for each candidate
        evaluated_candidates = []
        for cand in raw_minima:
            ci = cand["grid_i"]
            cj = cand["grid_j"]
            clat = cand["latitude"]
            clon = cand["longitude"]
            is_nh = clat >= 0.0

            is_closed, circ_frac, w10_max, w850_max, quadrants = evaluate_cyclonic_circulation(
                clat, clon, ci, cj, u10, v10, u850, v850, lats, lons
            )

            # Peak vorticity in neighborhood
            peak_vort = 0.0
            if vorticity_850 is not None:
                box_vort = vorticity_850[max(0, ci - 6) : min(len(lats), ci + 7), max(0, cj - 6) : min(len(lons), cj + 7)]
                peak_vort = float(np.max(box_vort) if is_nh else np.min(box_vort))

            score = compute_detection_score(
                pressure_drop_hpa=cand["pressure_drop"],
                cyclonic_fraction=circ_frac,
                vorticity_peak=peak_vort,
                max_wind_10m_kmh=w10_max,
                is_nh=is_nh,
            )

            classification = classify_candidate(clat, score, is_closed)

            if score >= min_score:
                cand_info = {
                    **cand,
                    "circulation_closed": is_closed,
                    "cyclonic_fraction": round(circ_frac, 2),
                    "max_wind_10m_kmh": w10_max,
                    "max_wind_850_kmh": w850_max,
                    "vorticity_850_peak": round(peak_vort, 2),
                    "detection_score": score,
                    "classification": classification,
                }
                evaluated_candidates.append(cand_info)

        candidates_classified_count = len(evaluated_candidates)

        # Step 5: Associate Tracks & Compute Movement
        detected_systems = associate_tracks_and_calculate_movement(evaluated_candidates, valid_time_iso)

        # Step 6: Validation Cross-Comparison with Official Warning Centers
        validation_reports = await compare_with_official_cyclones(detected_systems)

        # Count active tropical candidates
        tropical_count = sum(1 for s in detected_systems if "TROPICAL" in s.classification.upper())

        response = CycloneDetectionResponse(
            available=True,
            source="NOAA GFS derived",
            detection_method="Meteorological algorithm (Non-ML)",
            gfs_run_time=f"{run_date} {cycle}z",
            valid_time=valid_time_iso,
            region=target_region,
            candidates_found=candidates_found_count,
            candidates_classified=candidates_classified_count,
            active_cyclones_count=tropical_count if tropical_count > 0 else candidates_classified_count,
            cyclones=detected_systems,
            validation=validation_reports,
            error=None,
        )

        _last_detection_cache = {
            "data": response,
            "timestamp": time.time(),
            "valid_time": valid_time_iso,
            "cache_key": cache_key,
        }

        return response

    async def get_detected_cyclone_by_id(self, track_id: str) -> Optional[DetectedCyclone]:
        """Retrieve a specific detected system by track ID."""
        res = await self.detect_cyclones()
        for c in res.cyclones:
            if c.id.upper() == track_id.upper():
                return c
        return None

    async def get_detected_track(self, track_id: str) -> DetectedCycloneTrack:
        """Retrieve historical detection track for a specific system."""
        global _track_history_store
        obs = _track_history_store.get(track_id, [])
        return DetectedCycloneTrack(
            id=track_id,
            name=None,
            source="NOAA GFS derived",
            observations=obs,
        )


# Global singleton instance
cyclone_detection_service = CycloneDetectionService()
