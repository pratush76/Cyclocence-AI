import asyncio
import httpx

locations = [
    ("Mumbai", 19.0760, 72.8777),
    ("Pune", 18.5204, 73.8567),
    ("Odisha coast", 19.8135, 85.8312),
    ("Bay of Bengal", 15.0000, 88.0000),
    ("Arabian Sea", 16.0000, 68.0000),
    ("Tokyo", 35.6762, 139.6503),
    ("Miami", 25.7617, -80.1918),
]

async def main():
    async with httpx.AsyncClient(timeout=15.0) as client:
        print("=== 1. Testing Required Locations ===")
        for name, lat, lon in locations:
            res = await client.get(f"http://127.0.0.1:8000/api/weather/forecast?latitude={lat}&longitude={lon}")
            print(f"[{name}] HTTP {res.status_code}")
            if res.status_code == 200:
                data = res.json()
                loc = data.get("location", {})
                cur = data.get("current", {})
                src = data.get("source", {})
                marine = data.get("marine", {})
                print(f"  -> Coords: {loc.get('latitude')}, {loc.get('longitude')} ({loc.get('timezone')})")
                print(f"  -> Temp: {cur.get('temperature')} °C (Feels: {cur.get('apparent_temperature')} °C)")
                print(f"  -> Wind: {cur.get('wind_speed')} km/h ({cur.get('wind_direction')}°), Gusts: {cur.get('wind_gust')} km/h")
                print(f"  -> Pressure: MSL={cur.get('pressure_msl')} hPa, Surface={cur.get('surface_pressure')} hPa")
                print(f"  -> Rain: {cur.get('rain')} mm, Precip: {cur.get('precipitation')} mm, Clouds: {cur.get('cloud_cover')} %")
                print(f"  -> Marine: SST={marine.get('sea_surface_temperature')} °C, Wave Height={marine.get('wave_height')} m, Wave Period={marine.get('wave_period')} s")
                print(f"  -> Provenance: Provider={src.get('provider')}, Model={src.get('model')}, Valid={src.get('valid_time')}, Status={src.get('cache_status')}")
                print(f"  -> Hourly count: {len(data.get('hourly', []))}, Daily count: {len(data.get('daily', []))}")
            else:
                print(f"  -> Failed: {res.text}")

        print("\n=== 2. Testing Invalid Coordinates (latitude=999, longitude=999) ===")
        res_invalid = await client.get("http://127.0.0.1:8000/api/weather/forecast?latitude=999&longitude=999")
        print(f"Invalid coords status: {res_invalid.status_code} (Expected 422)")

        print("\n=== 3. Testing Frontend Route ===")
        res_fe = await client.get("http://localhost:5174/live-map")
        print(f"Frontend /live-map status: {res_fe.status_code} (Expected 200)")

if __name__ == "__main__":
    asyncio.run(main())
