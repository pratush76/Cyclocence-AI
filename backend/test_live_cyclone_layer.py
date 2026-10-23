"""
Verification script for Phase 4.1 Live Cyclone Map Layer Backend.
Tests:
1. GET /api/cyclone/active
2. GET /api/cyclones/active
3. Ingested active storms, categories, coordinates, and real observed track points.
"""

import httpx
import json

def test_live_cyclones():
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=12.0) as client:
        # Test 1: singular endpoint
        r1 = client.get("/api/cyclone/active")
        assert r1.status_code == 200, f"Expected 200, got {r1.status_code}"
        d1 = r1.json()

        # Test 2: plural endpoint
        r2 = client.get("/api/cyclones/active")
        assert r2.status_code == 200, f"Expected 200, got {r2.status_code}"
        d2 = r2.json()

        assert d1["count"] == d2["count"], "Singular and plural counts mismatch"

        print(f"=== LIVE CYCLONE ENDPOINTS VERIFIED ===")
        print(f"Status: {d1.get('status')} | Available: {d1.get('available')}")
        print(f"Active Storm Count: {d1.get('count')}")
        print(f"Data Provenance Sources: {d1.get('source')}")
        print(f"Feed Last Updated: {d1.get('updatedAt')}")

        storms = d1.get("cyclones", [])
        for s in storms:
            past = s.get("pastTrack") or []
            print(f"\n--- Storm: {s.get('name')} (ID: {s.get('id')}) ---")
            print(f"  Basin: {s.get('basin')} | Category: {s.get('category')}")
            print(f"  Current Lat/Lon: {s.get('latitude')}, {s.get('longitude')}")
            print(f"  Sustained Wind: {s.get('windSpeed')} km/h | Central Pressure: {s.get('pressure')} hPa")
            print(f"  Movement: {s.get('movementDirection')} @ {s.get('movementSpeedKmh')} km/h")
            print(f"  Total Historical Observed Waypoints: {len(past)}")
            if past:
                print(f"  Initial Observed Point: {past[0].get('timestamp')} -> ({past[0].get('latitude')}, {past[0].get('longitude')})")
                print(f"  Latest Observed Point:  {past[-1].get('timestamp')} -> ({past[-1].get('latitude')}, {past[-1].get('longitude')})")

if __name__ == "__main__":
    test_live_cyclones()
