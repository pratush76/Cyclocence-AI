"""
Official Mapillary Graph API v4 integration service.
Official API Documentation: https://www.mapillary.com/developer/api-documentation
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from typing import List, Optional
import httpx

from app.core.config import settings
from app.schemas.camera import Camera

logger = logging.getLogger(__name__)

MAPILLARY_BASE_URL = "https://graph.mapillary.com/images"


class MapillaryService:
    """Official Mapillary Graph API v4 client with graceful degradation."""

    def __init__(self) -> None:
        self.base_url = MAPILLARY_BASE_URL

    @property
    def is_available(self) -> bool:
        """Returns True only when a valid Mapillary Access Token is configured."""
        return settings.mapillary_available

    def _normalize(self, item: dict) -> Optional[Camera]:
        """Normalize raw Mapillary v4 image item into common Camera model."""
        try:
            image_id = item.get("id")
            if not image_id:
                return None

            geometry = item.get("geometry") or {}
            coords = geometry.get("coordinates") or []
            if len(coords) < 2:
                return None

            lon, lat = coords[0], coords[1]
            captured_at_raw = item.get("captured_at")
            updated_at_str = None
            if captured_at_raw:
                try:
                    # Milliseconds or seconds epoch
                    ts = captured_at_raw / 1000.0 if captured_at_raw > 1e11 else float(captured_at_raw)
                    updated_at_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                except Exception:
                    updated_at_str = str(captured_at_raw)

            thumbnail = item.get("thumb_256_url") or item.get("thumb_1024_url")
            image_url = item.get("thumb_2048_url") or item.get("thumb_1024_url")

            return Camera(
                id=f"mapillary-{image_id}",
                provider="mapillary",
                name=f"Mapillary Street Capture #{image_id}",
                latitude=float(lat),
                longitude=float(lon),
                country="",
                city="",
                status="latest_image",  # STRICT: Mapillary standard imagery is latest_image, never fake 'live'
                thumbnail_url=thumbnail,
                image_url=image_url,
                embed_url=None,
                source_url=f"https://www.mapillary.com/app/?pKey={image_id}",
                updated_at=updated_at_str,
                attribution="Imagery © Mapillary, CC-BY-SA",
            )
        except Exception as err:
            logger.debug("Failed to normalize Mapillary image item: %s", err)
            return None

    def _calc_bbox(self, lat: float, lon: float, radius_km: int) -> str:
        """Calculate bounding box min_lon,min_lat,max_lon,max_lat for radial search."""
        delta_lat = radius_km / 111.0
        cos_lat = max(0.01, math.cos(math.radians(lat)))
        delta_lon = radius_km / (111.0 * cos_lat)

        min_lon = max(-180.0, lon - delta_lon)
        max_lon = min(180.0, lon + delta_lon)
        min_lat = max(-90.0, lat - delta_lat)
        max_lat = min(90.0, lat + delta_lat)

        return f"{min_lon:.5f},{min_lat:.5f},{max_lon:.5f},{max_lat:.5f}"

    async def get_nearby(
        self,
        lat: float,
        lon: float,
        radius_km: int = 100,
        limit: int = 30,
    ) -> List[Camera]:
        """Query Mapillary captures near coordinates."""
        if not self.is_available:
            return []

        bbox = self._calc_bbox(lat, lon, radius_km)
        return await self.get_by_bbox_str(bbox, limit=limit)

    async def get_by_bbox_str(self, bbox: str, limit: int = 30) -> List[Camera]:
        """Query Mapillary captures within min_lon,min_lat,max_lon,max_lat."""
        if not self.is_available:
            return []

        headers = {"Authorization": f"OAuth {settings.mapillary_access_token}"}
        params = {
            "bbox": bbox,
            "fields": "id,geometry,thumb_2048_url,thumb_1024_url,thumb_256_url,captured_at",
            "limit": min(limit, 50),
        }

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(self.base_url, headers=headers, params=params)
                if response.status_code != 200:
                    logger.warning("Mapillary API returned HTTP %s: %s", response.status_code, response.text)
                    return []

                data = response.json()
                raw_list = data.get("data") or []
                cameras = [self._normalize(item) for item in raw_list]
                return [c for c in cameras if c is not None]
        except Exception as err:
            logger.error("Mapillary API request exception: %s", err)
            return []

    async def get_by_id(self, image_id: str) -> Optional[Camera]:
        """Retrieve single Mapillary capture details."""
        if not self.is_available:
            return None

        clean_id = image_id.replace("mapillary-", "")
        headers = {"Authorization": f"OAuth {settings.mapillary_access_token}"}
        url = f"https://graph.mapillary.com/{clean_id}"
        params = {"fields": "id,geometry,thumb_2048_url,thumb_1024_url,thumb_256_url,captured_at"}

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(url, headers=headers, params=params)
                if response.status_code != 200:
                    return None

                data = response.json()
                return self._normalize(data)
        except Exception as err:
            logger.error("Mapillary API detail exception: %s", err)
            return None


mapillary_service = MapillaryService()
