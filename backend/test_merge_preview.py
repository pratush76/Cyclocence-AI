import asyncio
from datetime import datetime, timezone, timedelta
from app.services.official_sources import fetch_nhc_active_cyclones
from test_official_sources_enhanced import fetch_jtwc_active_cyclones

def haversine_km(lat1, lon1, lat2, lon2):
    import math
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi/2.0)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlambda/2.0)**2
    return 6371.0088 * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

async def test_full_pipeline():
    nhc_storms = await fetch_nhc_active_cyclones()
    jtwc_raw = await fetch_jtwc_active_cyclones()

    print(f"NOAA NHC returned {len(nhc_storms)} storms:")
    for s in nhc_storms:
        print(f"  NOAA: [{s.id}] {s.name} ({s.category}) @ ({s.latitude}, {s.longitude})")

    print(f"\nJTWC returned {len(jtwc_raw)} storms:")
    for j in jtwc_raw:
        print(f"  JTWC: [{j['id']}] {j['name']} ({j['category']}) in {j['basin']} @ ({j['latitude']}, {j['longitude']})")

asyncio.run(test_full_pipeline())
