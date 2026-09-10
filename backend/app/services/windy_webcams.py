"""
Official Windy Webcams API integration service.
Official API Documentation: https://api.windy.com/webcams
"""

from __future__ import annotations

import logging
import math
from typing import List, Optional, Tuple
import httpx

from app.core.config import settings
from app.schemas.camera import Camera

logger = logging.getLogger(__name__)

WINDY_WEBCAMS_BASE_URL = "https://api.windy.com/webcams/api/v3/webcams"


class WindyWebcamsService:
    """Official Windy Webcams API client with graceful degradation and safe diagnostics."""

    def __init__(self) -> None:
        self.base_url = WINDY_WEBCAMS_BASE_URL
        self.last_http_status: Optional[int] = None
        self.last_diagnostic_message: Optional[str] = None

    @property
    def is_available(self) -> bool:
        """Returns True only when a valid Windy Webcams API key is configured."""
        return settings.windy_configured

    def _normalize(self, item: dict) -> Tuple[Optional[Camera], bool]:
        """
        Normalize raw Windy Webcam v3 JSON item into common Camera model.
        Returns tuple: (Camera or None, is_invalid_coordinates: bool)
        A camera with valid webcamId, latitude, longitude, and title MUST become a Camera object
        even if it has no image or player.
        """
        if not isinstance(item, dict):
            return None, False

        try:
            webcam_id = item.get("webcamId")
            if not webcam_id:
                return None, False

            location = item.get("location") if isinstance(item.get("location"), dict) else {}
            lat_raw = location.get("latitude")
            lon_raw = location.get("longitude")

            if lat_raw is None or lon_raw is None:
                return None, True

            try:
                lat = float(lat_raw)
                lon = float(lon_raw)
            except (ValueError, TypeError):
                return None, True

            # Validate coordinate ranges (-90..90 and -180..180)
            if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                return None, True

            images = item.get("images") if isinstance(item.get("images"), dict) else {}
            current_img = images.get("current") if isinstance(images.get("current"), dict) else {}
            player = item.get("player") if isinstance(item.get("player"), dict) else {}
            urls = item.get("urls") if isinstance(item.get("urls"), dict) else {}

            # Extract player embed URL
            live_val = player.get("live")
            day_val = player.get("day")

            embed_url = None
            is_live = False

            if isinstance(live_val, str) and live_val.strip():
                embed_url = live_val.strip()
                is_live = True
            elif isinstance(live_val, dict):
                embed_url = live_val.get("embed")
                is_live = bool(live_val.get("available") or embed_url)

            if not embed_url:
                if isinstance(day_val, str) and day_val.strip():
                    embed_url = day_val.strip()
                elif isinstance(day_val, dict):
                    embed_url = day_val.get("embed")

            # Extract image URLs (support preview, thumbnail, icon, checking dict or str)
            thumbnail = None
            image_url = None
            if isinstance(current_img, dict) and current_img:
                raw_thumb = current_img.get("thumbnail") or current_img.get("preview") or current_img.get("icon")
                raw_img = current_img.get("preview") or current_img.get("thumbnail") or current_img.get("icon")

                if isinstance(raw_thumb, str) and raw_thumb.strip():
                    thumbnail = raw_thumb.strip()
                elif isinstance(raw_thumb, dict):
                    thumbnail = raw_thumb.get("url")

                if isinstance(raw_img, str) and raw_img.strip():
                    image_url = raw_img.strip()
                elif isinstance(raw_img, dict):
                    image_url = raw_img.get("url")

            # Determine status based on Windy v3 contract
            raw_status = str(item.get("status", "")).lower()
            has_snapshot = bool(thumbnail or image_url)

            if is_live:
                status = "live"
            elif raw_status in ["offline", "inactive"]:
                status = "offline"
            elif has_snapshot or raw_status == "active":
                status = "latest_image"
            else:
                status = "unavailable"

            source_url = urls.get("detail") or f"https://windy.com/webcams/{webcam_id}"
            updated_at = item.get("lastUpdatedOn")

            cam = Camera(
                id=f"windy-{webcam_id}",
                provider="windy",
                name=item.get("title") or f"Webcam #{webcam_id}",
                latitude=lat,
                longitude=lon,
                country=location.get("country") or "",
                city=location.get("city") or "",
                status=status,
                thumbnail_url=thumbnail,
                image_url=image_url,
                embed_url=embed_url,
                source_url=source_url,
                updated_at=str(updated_at) if updated_at else None,
                attribution="Webcam data provided by Windy.com",
            )
            return cam, False
        except Exception as err:
            logger.warning("Failed to normalize Windy webcam item: %s", err)
            return None, False

    def _handle_error_response(self, status_code: int, response_text: str = "") -> None:
        """Map HTTP status codes to clear diagnostic messages."""
        self.last_http_status = status_code
        if status_code == 401:
            self.last_diagnostic_message = "Windy Webcams API returned HTTP 401 (invalid/unauthorized API key)"
        elif status_code == 403:
            self.last_diagnostic_message = "Windy Webcams API returned HTTP 403 (forbidden/not authorized)"
        elif status_code == 400:
            self.last_diagnostic_message = "Windy Webcams API returned HTTP 400 (invalid request parameters)"
        elif status_code == 429:
            self.last_diagnostic_message = "Windy Webcams API returned HTTP 429 (rate limit exceeded)"
        elif 500 <= status_code < 600:
            self.last_diagnostic_message = f"Windy Webcams API returned HTTP {status_code} (upstream server error)"
        else:
            self.last_diagnostic_message = f"Windy Webcams API returned HTTP {status_code}"

        print(f"[WINDY DEBUG] HTTP STATUS: {status_code}")
        print(f"[WINDY DEBUG] ERROR MESSAGE: {self.last_diagnostic_message}")

    def _handle_exception(self, err: Exception) -> None:
        """Map network/timeout exceptions to clear diagnostic messages."""
        self.last_http_status = None
        if isinstance(err, httpx.TimeoutException):
            self.last_diagnostic_message = "Windy Webcams API timeout"
        elif isinstance(err, (httpx.ConnectError, httpx.NetworkError)):
            self.last_diagnostic_message = f"Windy DNS/network connection failed: {type(err).__name__}"
        else:
            self.last_diagnostic_message = f"Windy API connection error: {type(err).__name__}"

        print(f"[WINDY DEBUG] CONNECTION ERROR: {type(err).__name__}")
        print(f"[WINDY DEBUG] MESSAGE: {err}")

    async def get_nearby(
        self,
        lat: float,
        lon: float,
        radius_km: int = 100,
        limit: int = 50,
    ) -> List[Camera]:
        """Query webcams near geographic coordinates with smart radius clamping and diagnostics."""
        print(f"[WINDY DEBUG] API KEY CONFIGURED: {self.is_available}")

        if not self.is_available:
            self.last_http_status = None
            self.last_diagnostic_message = "WINDY_WEBCAMS_API_KEY not configured"
            return []

        safe_radius = max(1, min(int(radius_km), 250))
        headers = {"X-WINDY-API-KEY": settings.windy_webcams_api_key}
        params = {
            "nearby": f"{lat},{lon},{safe_radius}",
            "include": "images,player,location,urls",
            "limit": min(limit, 50),
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(self.base_url, headers=headers, params=params)
                self.last_http_status = response.status_code

                print(f"[WINDY DEBUG] URL: /webcams/api/v3/webcams (nearby={lat},{lon},{safe_radius})")
                print(f"[WINDY DEBUG] HTTP STATUS: {response.status_code}")
                print(f"[WINDY DEBUG] RESPONSE TYPE: {response.headers.get('content-type')}")

                if response.status_code == 200:
                    self.last_diagnostic_message = "Windy Webcams API reachable"
                    data = response.json()
                    raw_list = data.get("webcams", []) if isinstance(data, dict) else []

                    print(f"[WINDY DEBUG] RESPONSE KEYS: {list(data.keys()) if isinstance(data, dict) else []}")
                    print(f"[WINDY DEBUG] RAW TOTAL: {data.get('total') if isinstance(data, dict) else None}")
                    print(f"[WINDY DEBUG] RAW WEBCAMS: {len(raw_list)}")

                    results: List[Camera] = []
                    invalid_coords = 0
                    norm_failures = 0

                    for item in raw_list:
                        cam, is_inv_coord = self._normalize(item)
                        if cam is not None:
                            results.append(cam)
                        elif is_inv_coord:
                            invalid_coords += 1
                        else:
                            norm_failures += 1

                    print(f"[WINDY DEBUG] NORMALIZED CAMERAS: {len(results)}")
                    return results
                else:
                    self._handle_error_response(response.status_code, response.text)
                    return []
        except Exception as err:
            self._handle_exception(err)
            return []

    async def get_by_bbox(
        self,
        north: float,
        east: float,
        south: float,
        west: float,
        limit: int = 50,
    ) -> List[Camera]:
        """Query webcams within bounding box using Windy v3 format (north,east,south,west)."""
        print(f"[WINDY DEBUG] API KEY CONFIGURED: {self.is_available}")

        if not self.is_available:
            self.last_http_status = None
            self.last_diagnostic_message = "WINDY_WEBCAMS_API_KEY not configured"
            return []

        headers = {"X-WINDY-API-KEY": settings.windy_webcams_api_key}
        bbox_str = f"{north},{east},{south},{west}"
        params = {
            "bbox": bbox_str,
            "include": "images,player,location,urls",
            "limit": min(limit, 50),
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(self.base_url, headers=headers, params=params)
                self.last_http_status = response.status_code

                print(f"[WINDY DEBUG] URL: /webcams/api/v3/webcams (bbox={bbox_str})")
                print(f"[WINDY DEBUG] HTTP STATUS: {response.status_code}")
                print(f"[WINDY DEBUG] RESPONSE TYPE: {response.headers.get('content-type')}")

                if response.status_code == 200:
                    self.last_diagnostic_message = "Windy Webcams API reachable"
                    data = response.json()
                    raw_list = data.get("webcams", []) if isinstance(data, dict) else []

                    print(f"[WINDY DEBUG] RESPONSE KEYS: {list(data.keys()) if isinstance(data, dict) else []}")
                    print(f"[WINDY DEBUG] RAW TOTAL: {data.get('total') if isinstance(data, dict) else None}")
                    print(f"[WINDY DEBUG] RAW WEBCAMS: {len(raw_list)}")

                    results: List[Camera] = []
                    invalid_coords = 0
                    norm_failures = 0

                    for item in raw_list:
                        cam, is_inv_coord = self._normalize(item)
                        if cam is not None:
                            results.append(cam)
                        elif is_inv_coord:
                            invalid_coords += 1
                        else:
                            norm_failures += 1

                    print(f"[WINDY DEBUG] NORMALIZED CAMERAS: {len(results)}")
                    return results
                else:
                    self._handle_error_response(response.status_code, response.text)
                    return []
        except Exception as err:
            self._handle_exception(err)
            return []

    async def get_by_id(self, webcam_id: str) -> Optional[Camera]:
        """Retrieve full details for a single Windy webcam."""
        if not self.is_available:
            return None

        clean_id = webcam_id.replace("windy-", "")
        headers = {"X-WINDY-API-KEY": settings.windy_webcams_api_key}
        params = {"include": "images,player,location,urls"}
        url = f"{self.base_url}/{clean_id}"

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(url, headers=headers, params=params)
                self.last_http_status = response.status_code
                if response.status_code == 200:
                    data = response.json()
                    cam, _ = self._normalize(data)
                    return cam
                else:
                    self._handle_error_response(response.status_code, response.text)
                    return None
        except Exception as err:
            self._handle_exception(err)
            return None


windy_webcams_service = WindyWebcamsService()

