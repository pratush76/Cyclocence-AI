import httpx
import json
import asyncio
from app.main import app

async def test_routes():
    from starlette.testclient import TestClient
    client = TestClient(app)

    # 1. Health check
    r = client.get("/api/health")
    print("Health check status:", r.status_code, r.json().get("status"))

    # 2. Active official cyclones
    r = client.get("/api/cyclone/active")
    print("Official active cyclones status:", r.status_code)
    data = r.json()
    print("Official active count:", data.get("count"))
    for c in data.get("cyclones", []):
        print(f"  - Official Storm: {c.get('name')} ({c.get('id')}) | Source: {c.get('source')} | Lat: {c.get('latitude')} Lon: {c.get('longitude')}")

    # 3. Non-ML Detected cyclones
    r = client.get("/api/cyclone/detected?min_score=30")
    print("Detected cyclones status:", r.status_code)
    det_data = r.json()
    print("Detected available:", det_data.get("available"))
    print("Detected candidates classified:", det_data.get("candidatesClassified"))
    for c in det_data.get("cyclones", [])[:3]:
        print(f"  - Detected: {c.get('id')} | Class: {c.get('classification')} | Score: {c.get('detectionScore')}% | Center: {c.get('center', {}).get('latitude')}N, {c.get('center', {}).get('longitude')}E | Pres: {c.get('intensity', {}).get('centralPressureHpa')} hPa | Wind: {c.get('intensity', {}).get('maxWind10mKmh')} km/h")

    # 4. Validation endpoint
    r = client.get("/api/cyclone/detected/validation")
    print("Validation endpoint status:", r.status_code)
    val_data = r.json()
    print("Validation records:", len(val_data))
    for v in val_data:
        print("  - Val:", v.get("status"), v.get("notes"))

if __name__ == "__main__":
    asyncio.run(test_routes())
