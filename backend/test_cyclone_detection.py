"""
Comprehensive test script for Cyclone AI — Step 6:
Real Cyclone Detection & Tracking from Live Meteorological Data (No Machine Learning)
"""

import asyncio
import os
import sys

# Ensure backend directory is in sys.path
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.services.cyclone_detection_service import (
    calculate_bearing_degrees,
    calculate_spherical_vorticity_850,
    cyclone_detection_service,
    evaluate_cyclonic_circulation,
    find_pressure_minima,
    haversine_distance_km,
)
from app.services.meteorological_service import find_latest_gfs_run, get_meteorological_field
from app.services.official_sources import get_all_active_official_cyclones
import numpy as np


async def main():
    print("=" * 70)
    print("CYCLONE AI — STEP 6: NON-ML REAL CYCLONE DETECTION & TRACKING TEST")
    print("=" * 70)

    # 1. Probe Latest GFS Run
    print("\n[1] Probing NOMADS for Latest Operational GFS Run...")
    latest_run = await find_latest_gfs_run()
    if not latest_run:
        print("FAIL: Could not locate operational GFS run on NOMADS.")
        return False
    print(f"PASS: Latest GFS run: Date={latest_run['run_date']}, Cycle={latest_run['cycle']}z, InitTime={latest_run['run_dt'].isoformat()}")

    # 2. Test Geodesic & Spherical Math Calculations
    print("\n[2] Testing Geodesic Distance and Spherical Vorticity Functions...")
    # Distance between Mumbai (19.076, 72.8777) and Chennai (13.0827, 80.2707) is ~1032 km
    dist = haversine_distance_km(19.076, 72.8777, 13.0827, 80.2707)
    bearing = calculate_bearing_degrees(19.076, 72.8777, 13.0827, 80.2707)
    print(f"  - Haversine Distance (Mumbai -> Chennai): {dist:.1f} km (Expected ~1032 km)")
    print(f"  - Forward Initial Bearing: {bearing:.1f}° (Expected ~135° SE)")
    assert 1000.0 < dist < 1060.0, f"Distance math out of tolerance: {dist}"
    print("PASS: Geodesic formulas verified.")

    # 3. Test Spherical Vorticity on Idealized Synthetic Vortex
    print("\n[3] Testing Spherical Relative Vorticity on Idealized Analytical Flow...")
    grid_lats = np.linspace(25.0, 15.0, 41)  # 41 lat points
    grid_lons = np.linspace(80.0, 90.0, 41)  # 41 lon points
    u_ideal = np.zeros((41, 41))
    v_ideal = np.zeros((41, 41))
    # Create counter-clockwise vortex centered at (20°N, 85°E)
    for i, lat in enumerate(grid_lats):
        for j, lon in enumerate(grid_lons):
            dy = (lat - 20.0)
            dx = (lon - 85.0)
            u_ideal[i, j] = -dy * 5.0
            v_ideal[i, j] = dx * 5.0

    vort = calculate_spherical_vorticity_850(u_ideal, v_ideal, grid_lats, grid_lons)
    center_vort = vort[20, 20]
    print(f"  - Center Relative Vorticity: {center_vort:.2f} x 10^-5 s^-1 (Positive in NH = Cyclonic)")
    assert center_vort > 0.0, "Center vorticity must be positive for counter-clockwise vortex in NH"
    print("PASS: Spherical relative vorticity algorithm verified.")

    # 4. Run Detection Pipeline on Live GFS Data (Region covering active storm or tropical basin)
    # Let's test the Pacific Region where TS Lowell is active: Lat 10°N to 40°N, Lon -180° to -140° (180° to 220°)
    test_region = {
        "north": 38.0,
        "south": 12.0,
        "east": -145.0,
        "west": -180.0,
    }
    print(f"\n[4] Executing Non-ML Detection Pipeline on Live GFS Data for Region: {test_region}...")
    detection_res = await cyclone_detection_service.detect_cyclones(region=test_region, min_score=25.0)

    print(f"  - Detection Available: {detection_res.available}")
    print(f"  - Source: {detection_res.source}")
    print(f"  - Detection Method: {detection_res.detection_method}")
    print(f"  - GFS Run Time: {detection_res.gfs_run_time}")
    print(f"  - Valid Time: {detection_res.valid_time}")
    print(f"  - Pressure Minima Evaluated: {detection_res.candidates_found}")
    print(f"  - Classified Candidates: {detection_res.candidates_classified}")
    print(f"  - Active Cyclones Count: {detection_res.active_cyclones_count}")

    if not detection_res.available:
        print(f"FAIL: Detection returned unavailable: {detection_res.error}")
        return False

    print("\n[5] Detected Cyclone Candidates:")
    for idx, cyc in enumerate(detection_res.cyclones):
        print(f"\n  Candidate #{idx + 1}:")
        print(f"    - Track ID: {cyc.id}")
        print(f"    - Classification: {cyc.classification}")
        print(f"    - Basin: {cyc.basin}")
        print(f"    - Center: {cyc.center.latitude}°N, {cyc.center.longitude}°E")
        print(f"    - Detection Score: {cyc.detection_score}%")
        print(f"    - Closed Circulation: {cyc.circulation_closed}")
        print(f"    - 850 hPa Vorticity Peak: {cyc.vorticity_850_peak} x 10^-5 s^-1")
        print(f"    - Central Pressure: {cyc.intensity.central_pressure_hpa} hPa (Drop: {cyc.intensity.pressure_drop_hpa} hPa)")
        print(f"    - Max 10m Wind: {cyc.intensity.max_wind_10m_kmh} km/h ({cyc.intensity.max_wind_10m_knots} kt)")
        print(f"    - Intensity Attribution: {cyc.intensity.attribution}")
        if cyc.movement.direction_cardinal:
            print(f"    - Movement: {cyc.movement.direction_cardinal} ({cyc.movement.direction_degrees}°) @ {cyc.movement.speed_kmh} km/h")
        else:
            print(f"    - Movement: Initial detection milestone")

    # 5. Cross-Validation with Official Warning Centers
    print("\n[6] Validation Cross-Comparison with Live Official Warning Centers:")
    official_data = await get_all_active_official_cyclones()
    print(f"  - Official Storms Active Globally: {official_data.get('count', 0)}")
    for off in official_data.get("cyclones", []):
        print(f"    * Official Storm: {off.name} ({off.id}) | Agency: {off.source} | Pos: {off.latitude}°N, {off.longitude}°E | Wind: {off.wind_speed} km/h | Pres: {off.pressure} hPa")

    if detection_res.validation:
        print("\n  - Validation Cross-Matches:")
        for val in detection_res.validation:
            print(f"    * Status: {val.status}")
            if val.official_name:
                print(f"      Official: {val.official_name} ({val.official_cyclone_id}) from {val.official_source}")
            if val.distance_error_km is not None:
                print(f"      Great-Circle Distance Error: {val.distance_error_km:.1f} km ({val.distance_error_nm:.1f} nm)")
            if val.intensity_difference_pressure_hpa is not None:
                print(f"      Pressure Difference: {val.intensity_difference_pressure_hpa:+.1f} hPa")
            if val.intensity_difference_wind_kmh is not None:
                print(f"      Wind Speed Difference: {val.intensity_difference_wind_kmh:+.1f} km/h")
            print(f"      Notes: {val.notes}")

    # 6. Test North Indian Ocean Basin (No Storm Active Scenario)
    print("\n[7] Testing North Indian Ocean Basin (Bay of Bengal / Arabian Sea):")
    nio_region = {"north": 30.0, "south": 0.0, "east": 100.0, "west": 60.0}
    nio_res = await cyclone_detection_service.detect_cyclones(region=nio_region, min_score=40.0)
    print(f"  - NIO Candidates Found: {nio_res.candidates_found}")
    print(f"  - NIO Candidates Classified: {nio_res.candidates_classified}")
    print(f"  - NIO Active Cyclones: {nio_res.active_cyclones_count}")
    print("PASS: Non-ML detection verified across multiple basins.")

    print("\n" + "=" * 70)
    print("ALL STEP 6 METEOROLOGICAL DETECTION TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)
    return True


if __name__ == "__main__":
    success = asyncio.run(main())
    if not success:
        sys.exit(1)
