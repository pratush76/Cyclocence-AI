"""
Test script for Cyclone AI — Step 3: NOAA GFS Numerical Meteorological Data Foundation
"""

import asyncio
import sys
import os

# Add backend directory to sys.path
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.services.meteorological_service import (
    find_latest_gfs_run,
    get_meteorological_status,
    get_meteorological_field,
    get_meteorological_point,
    get_available_parameters,
)


async def main():
    print("=" * 60)
    print("CYCLONE AI — NOAA GFS METEOROLOGICAL DATA TEST")
    print("=" * 60)

    # 1. Probe latest GFS run
    print("\n[1] Probing NOMADS for latest operational GFS run...")
    latest_run = await find_latest_gfs_run()
    if not latest_run:
        print("FAIL: Could not locate operational GFS run on NOMADS.")
        return False

    print(f"PASS: Latest GFS run identified: Date={latest_run['run_date']}, Cycle={latest_run['cycle']}z, InitTime={latest_run['run_dt'].isoformat()}")

    # 2. Test status endpoint fetch (small test region: e.g. North Indian Ocean / Tropical Bay of Bengal / Arabian Sea)
    test_region = {
        "north": 30.0,
        "south": 0.0,
        "east": 100.0,
        "west": 60.0,
    }
    print(f"\n[2] Downloading and parsing GFS subset for test region: {test_region}...")
    status = await get_meteorological_status(region=test_region, forecast_hour=0)
    print(f"Status Available: {status.get('available')}")
    print(f"Source: {status.get('source')} {status.get('model')} (Resolution: {status.get('resolution')}°)")
    print(f"Run Time: {status.get('run_time')}")
    print(f"Valid Time: {status.get('latest_valid_time')}")
    print("Fields Available:")
    for f_name, f_avail in status.get("fields", {}).items():
        print(f"  - {f_name:15s}: {'AVAILABLE' if f_avail else 'UNAVAILABLE'}")

    if not status.get("available"):
        print(f"FAIL: Status returned unavailable: {status.get('error')}")
        return False

    # 3. Test individual required fields
    required_fields = [
        "prmsl",
        "ugrd_10m",
        "vgrd_10m",
        "ugrd_850",
        "vgrd_850",
        "ugrd_500",
        "vgrd_500",
        "tmp_2m",
        "rh_2m",
        "hgt_500",
        "apcp_surface",
    ]

    print("\n[3] Verifying specific meteorological field values...")
    field_data = {}
    for param in required_fields:
        f_res = await get_meteorological_field(parameter=param, region=test_region, forecast_hour=0)
        if f_res.get("available") and f_res.get("field"):
            fd = f_res["field"]
            field_data[param] = fd
            print(f"  [OK] {param:15s} | Level: {fd['level']:20s} | Range: [{fd['min_value']:.2f}, {fd['max_value']:.2f}] {fd['unit']} | Mean: {fd['mean_value']:.2f} | Shape: {fd['shape']}")
        else:
            print(f"  [FAIL] {param:15s} | Error: {f_res.get('error')}")

    # 4. Point lookup verification
    test_lat, test_lon = 18.5, 85.5 # Bay of Bengal point
    print(f"\n[4] Point Lookup Test for coordinate ({test_lat}°N, {test_lon}°E):")
    for param in ["prmsl", "ugrd_10m", "vgrd_10m", "tmp_2m", "rh_2m"]:
        pt = await get_meteorological_point(parameter=param, latitude=test_lat, longitude=test_lon, region=test_region, forecast_hour=0)
        if pt.get("available"):
            print(f"  - Nearest grid ({pt['grid_latitude']}°, {pt['grid_longitude']}°) {param}: {pt['value']} {pt['unit']}")
        else:
            print(f"  - Point lookup failed for {param}: {pt.get('error')}")

    # 5. Summary Report
    prmsl = field_data.get("prmsl", {})
    u10 = field_data.get("ugrd_10m", {})
    v10 = field_data.get("vgrd_10m", {})
    u850 = field_data.get("ugrd_850", {})
    v850 = field_data.get("vgrd_850", {})
    u500 = field_data.get("ugrd_500", {})
    v500 = field_data.get("v500", {})
    t2m = field_data.get("tmp_2m", {})
    rh2m = field_data.get("rh_2m", {})

    print("\n" + "=" * 60)
    print("REAL DATA VERIFICATION REPORT")
    print("=" * 60)
    print(f"SOURCE: NOAA GFS")
    print(f"RUN: {latest_run['run_date']} {latest_run['cycle']}z")
    print(f"VALID TIME: {status.get('latest_valid_time')}")
    print(f"GRID: {prmsl.get('shape', 'N/A')} ({prmsl.get('total_points', 0)} grid points)")
    print(f"RESOLUTION: 0.25° (~27 km)")
    print(f"PRMSL SAMPLE: {prmsl.get('sample_value', 'N/A')} Pa ({prmsl.get('sample_value', 0)/100:.2f} hPa)")
    print(f"10M WIND SAMPLE: U={u10.get('sample_value', 'N/A')} m/s, V={v10.get('sample_value', 'N/A')} m/s")
    print(f"850H WIND SAMPLE: U={u850.get('sample_value', 'N/A')} m/s, V={v850.get('sample_value', 'N/A')} m/s")
    print(f"500H WIND SAMPLE: U={u500.get('sample_value', 'N/A')} m/s, V={v500.get('sample_value', 'N/A')} m/s")
    print(f"TEMPERATURE SAMPLE: {t2m.get('sample_value', 'N/A')} K ({t2m.get('sample_value', 273.15)-273.15:.2f} °C)")
    print(f"RH SAMPLE: {rh2m.get('sample_value', 'N/A')} %")
    print("=" * 60)
    return True


if __name__ == "__main__":
    asyncio.run(main())
