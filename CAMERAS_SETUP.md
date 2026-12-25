# Cyclone AI — Unified Live Cameras Setup & Integration Guide

This document describes the unified Live Cameras system integrated into the Cyclone AI Live Map. It normalizes **Windy Webcams**, **Mapillary Street Imagery**, and **YouTube Live Streams** into a single cohesive interface with zero client-side secret exposure.

---

## 1. Overview & Architecture

```
Frontend (React + Leaflet + Windy Map)
       ↓
Backend (FastAPI on http://127.0.0.1:8000)
       ↓
Camera Aggregation Service (backend/app/services/camera_service.py)
       ├── Windy Webcams API (v3)
       ├── Mapillary Graph API (v4)
       └── YouTube Data API (v3)
```

* **Zero Secret Leakage:** All upstream API keys and tokens reside strictly in `backend/.env` and are never bundled into client JavaScript.
* **Graceful Degradation:** If any provider key is missing, that provider turns off cleanly (`unavailable`) while the remaining providers and the Windy weather map remain 100% operational.
* **Strict Authenticity:** No mock streams, fake coordinates, or invented camera data.

---

## 2. Required API Keys & Where to Obtain Them

| Provider | Environment Variable | Key Purpose | Where to Obtain |
| :--- | :--- | :--- | :--- |
| **Windy Webcams** | `WINDY_WEBCAMS_API_KEY` | Real-time weather and coastal webcams | [Windy.com API Portal](https://api.windy.com/) |
| **Mapillary** | `MAPILLARY_ACCESS_TOKEN` | Street-level and coastal photographic imagery | [Mapillary Developer Dashboard](https://www.mapillary.com/dashboard/developers) |
| **YouTube Live** | `YOUTUBE_API_KEY` | Public geocoded live broadcasts & port cameras | [Google Cloud Console](https://console.cloud.google.com/) (Enable *YouTube Data API v3*) |

---

## 3. Environment Configuration

In `backend/.env`:

```env
# ── Live Cameras API Keys (Backend-only secrets) ──
WINDY_WEBCAMS_API_KEY=your_windy_webcams_key_here
MAPILLARY_ACCESS_TOKEN=your_mapillary_client_token_here
YOUTUBE_API_KEY=your_google_cloud_youtube_api_key_here
```

A template with empty placeholders is maintained in version control as [`backend/.env.example`](file:///c:/Users/DELL/Desktop/cycone%20AI%20souce%20code/backend/.env.example). **Never commit the real `.env` file.**

---

## 4. Starting the Services

### Backend (FastAPI + Uvicorn)
```bash
# Navigate to backend directory
cd backend

# Activate Python virtual environment
.\venv\Scripts\Activate.ps1   # (Windows PowerShell)

# Start Uvicorn development server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### Frontend (Vite + React)
```bash
# In the project root:
npm run dev
```
Open [http://localhost:5173/live-map](http://localhost:5173/live-map) in your browser.

---

## 5. API Endpoints

### `GET /api/cameras`
Query available cameras across a geographic viewport or radius.

* **Parameters**:
  * `lat` (float, optional): Center latitude
  * `lon` (float, optional): Center longitude
  * `radius` (int, default `100`): Radial distance in kilometers
  * `bbox` (string, optional): Bounding box `north,east,south,west`
  * `provider` (string, optional): `windy`, `mapillary`, `youtube`, or `all`
  * `status` (string, optional): `live`, `latest_image`, or `all`
  * `limit` (int, default `60`): Maximum results to return

* **Sample Response**:
  ```json
  {
    "total": 1,
    "cameras": [
      {
        "id": "windy-123456",
        "provider": "windy",
        "name": "Gateway of India Coastal Cam",
        "latitude": 18.922,
        "longitude": 72.834,
        "country": "India",
        "city": "Mumbai",
        "status": "live",
        "thumbnail_url": "https://images-webcams.windy.com/...",
        "image_url": "https://images-webcams.windy.com/...",
        "embed_url": "https://webcams.windy.com/webcams/public/embed/player/123456/live",
        "source_url": "https://www.windy.com/-Webcams/...",
        "updated_at": "2026-09-02T19:00:00Z",
        "attribution": "Webcam data provided by Windy.com",
        "distance_km": 14.2
      }
    ],
    "providers_status": {
      "windy": true,
      "mapillary": false,
      "youtube": false
    }
  }
  ```

### `GET /api/cameras/nearby`
Find cameras in proximity to specific coordinates (e.g. current storm center).
* **Example**: `/api/cameras/nearby?lat=18.5&lon=84.2&radius=100`

### `GET /api/cameras/{provider}/{camera_id}`
Returns complete details, latest image preview, or embeddable player for a single camera.

### `GET /api/cameras/providers`
Returns provider configuration and availability:
```json
{
  "windy": true,
  "mapillary": false,
  "youtube": false
}
```

---

## 6. How to Test Without an API Key

If no API keys are configured:
1. `GET /api/cameras/providers` returns `{"windy": false, "mapillary": false, "youtube": false}` with HTTP 200.
2. `GET /api/cameras` returns `{"total": 0, "cameras": [], ...}` without crashing.
3. On the **Live Map** frontend, clicking **📹 Live Cameras** displays the message:
   *"Camera providers unavailable. Configure API keys in backend/.env."*
4. All other website features, including the interactive Windy weather map (wind, rain, temperature, pressure, waves), pan/zoom controls, and cyclone telemetry monitoring continue to function normally.

---

## 7. Provider Limitations & Attribution Requirements

| Provider | Operational Limitations | Mandatory Attribution |
| :--- | :--- | :--- |
| **Windy Webcams** | Standard tier limits query volume. Not all cameras support 24/7 video; cameras without live players are marked `latest_image`. | Must link to source with text: *"Webcam data provided by Windy.com"*. Provided in `CameraPanel`. |
| **Mapillary** | Street-level captures are still photos taken at discrete times; strictly labeled `latest_image`. | Must include: *"Imagery © Mapillary, CC-BY-SA"*. Provided in `CameraPanel`. |
| **YouTube Live** | Only streams with `videoEmbeddable=true` are surfaced. Streams that end are categorized as offline. | Player retained in standard privacy-enhanced iframe with direct YouTube source link. |

---

## 8. Cyclone Proximity Integration

The system includes a dedicated hook for cyclone path monitoring:
* `camera_service.get_cameras_along_cyclone_track(track_points, radius_km)` accepts trajectory coordinates from IMD or future ML models, querying nearby cameras along the storm's path.
* In the frontend toolbar, when an active cyclone exists, clicking **Near Cyclone ({radius}km)** centers the map on the storm eye and queries nearby coastal cameras.
* When no active storm exists, the toolbar displays: *"Select a cyclone to view nearby cameras."*
