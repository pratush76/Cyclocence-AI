import sys
import httpx
from pathlib import Path

sys.path.insert(0, str(Path("backend").resolve()))
from app.core.config import settings
from app.services.windy_webcams import windy_webcams_service

print("=== TASK 3: Direct Windy API Test ===")
is_conf = "YES" if settings.windy_configured else "NO"
print(f"WINDY KEY CONFIGURED: {is_conf}")

# Host reachable check
try:
    with httpx.Client(timeout=10.0) as client:
        r_host = client.get("https://api.windy.com")
        is_reach = "YES" if r_host.status_code < 500 else "NO"
        print(f"WINDY HOST REACHABLE: {is_reach}")
except Exception as e:
    print("WINDY HOST REACHABLE: NO")
    print(f"WINDY ERROR TYPE: {type(e).__name__}")
    print(f"WINDY ERROR MESSAGE: {e}")

# Endpoint direct test
try:
    headers = {"X-WINDY-API-KEY": settings.windy_webcams_api_key}
    params = {
        "bbox": "25,90,5,65",
        "limit": 10,
        "include": "images,player,location,urls"
    }
    with httpx.Client(timeout=10.0) as client:
        r = client.get("https://api.windy.com/webcams/api/v3/webcams", headers=headers, params=params)
        print(f"WINDY HTTP STATUS: {r.status_code}")
        print(f"WINDY RESPONSE TYPE: {r.headers.get('content-type')}")
        if r.status_code == 200:
            data = r.json()
            raw_total = data.get("total", 0)
            raw_webcams = len(data.get("webcams", []))
            print(f"WINDY RAW TOTAL: {raw_total}")
            print(f"WINDY RAW WEBCAMS: {raw_webcams}")
            
            # Normalization check
            norm_list = []
            for item in data.get("webcams", []):
                cam, _ = windy_webcams_service._normalize(item)
                if cam:
                    norm_list.append(cam)
            print(f"NORMALIZED CAMERAS: {len(norm_list)}")
        else:
            print(f"WINDY ERROR TYPE: HTTP_{r.status_code}")
            print(f"WINDY ERROR MESSAGE: {r.text[:200]}")
except Exception as e:
    print(f"WINDY ERROR TYPE: {type(e).__name__}")
    print(f"WINDY ERROR MESSAGE: {e}")

print("\n=== TASK 4: Backend Endpoint Test ===")
try:
    with httpx.Client(timeout=10.0) as client:
        # GET /api/cameras/providers
        r_prov = client.get("http://127.0.0.1:8000/api/cameras/providers")
        prov_data = r_prov.json()
        prov_conf = "YES" if prov_data.get("windy_configured") else "NO"
        print(f"PROVIDERS WINDY CONFIGURED: {prov_conf}")
        print(f"PROVIDERS RESPONSE: {prov_data}")

        # GET /api/cameras?provider=windy&bbox=25,90,5,65
        url = "http://127.0.0.1:8000/api/cameras?provider=windy&bbox=25,90,5,65"
        r_cam = client.get(url)
        print(f"BACKEND CAMERA HTTP STATUS: {r_cam.status_code}")
        cam_data = r_cam.json()
        print(f"BACKEND CAMERA TOTAL: {cam_data.get('total')}")
        cameras = cam_data.get("cameras", [])
        print(f"BACKEND CAMERA ARRAY LENGTH: {len(cameras)}")
        if cameras:
            first = cameras[0]
            print(f"FIRST CAMERA: id={first.get('id')}, name={first.get('name')}, lat={first.get('latitude')}, lon={first.get('longitude')}, status={first.get('status')}")
            print(f"  image_url: {first.get('image_url')}")
            print(f"  thumbnail_url: {first.get('thumbnail_url')}")
            print(f"  embed_url: {first.get('embed_url')}")
except Exception as e:
    print(f"BACKEND ENDPOINT ERROR: {e}")
