"""
Official YouTube Data API v3 integration service.
Official API Documentation: https://developers.google.com/youtube/v3
"""

from __future__ import annotations

import logging
from typing import List, Optional
import httpx

from app.core.config import settings
from app.schemas.camera import Camera

logger = logging.getLogger(__name__)

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


class YouTubeLiveService:
    """Official YouTube Data API v3 client for verified embeddable live streams."""

    def __init__(self) -> None:
        self.search_url = YOUTUBE_SEARCH_URL
        self.videos_url = YOUTUBE_VIDEOS_URL

    @property
    def is_available(self) -> bool:
        """Returns True only when a valid YouTube API key is configured."""
        return settings.youtube_available

    def _normalize(self, item: dict, default_lat: float = 0.0, default_lon: float = 0.0) -> Optional[Camera]:
        """Normalize raw YouTube video snippet item into common Camera model."""
        try:
            video_id = item.get("id", {}).get("videoId") if isinstance(item.get("id"), dict) else item.get("id")
            if not video_id:
                return None

            snippet = item.get("snippet") or {}
            title = snippet.get("title") or f"Live Stream #{video_id}"
            is_broadcast_live = snippet.get("liveBroadcastContent") == "live"

            # Thumbnails
            thumbs = snippet.get("thumbnails") or {}
            high_thumb = thumbs.get("high", {}).get("url")
            med_thumb = thumbs.get("medium", {}).get("url") or thumbs.get("default", {}).get("url")

            # Privacy-enhanced YouTube embed player
            embed_url = f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1"
            source_url = f"https://www.youtube.com/watch?v={video_id}"

            return Camera(
                id=f"youtube-{video_id}",
                provider="youtube",
                name=title,
                latitude=float(default_lat),
                longitude=float(default_lon),
                country="",
                city="",
                status="live" if is_broadcast_live else "latest_image",
                thumbnail_url=med_thumb,
                image_url=high_thumb or med_thumb,
                embed_url=embed_url,
                source_url=source_url,
                updated_at=snippet.get("publishedAt"),
                attribution="YouTube Live Embed",
            )
        except Exception as err:
            logger.debug("Failed to normalize YouTube item: %s", err)
            return None

    async def get_nearby(
        self,
        lat: float,
        lon: float,
        radius_km: int = 100,
        query: str = "weather live OR coastal cam OR port live",
        limit: int = 10,
    ) -> List[Camera]:
        """
        Query verified YouTube live streams geocoded near coordinates.
        Restricted to legally embeddable videos (videoEmbeddable=true).
        """
        if not self.is_available:
            return []

        params = {
            "part": "snippet",
            "eventType": "live",
            "type": "video",
            "videoEmbeddable": "true",
            "q": query,
            "location": f"{lat},{lon}",
            "locationRadius": f"{radius_km}km",
            "maxResults": min(limit, 25),
            "key": settings.youtube_api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(self.search_url, params=params)
                if response.status_code != 200:
                    logger.warning("YouTube API returned HTTP %s: %s", response.status_code, response.text)
                    return []

                data = response.json()
                items = data.get("items") or []
                cameras = [self._normalize(item, default_lat=lat, default_lon=lon) for item in items]
                return [c for c in cameras if c is not None]
        except Exception as err:
            logger.error("YouTube API nearby search exception: %s", err)
            return []

    async def get_by_id(self, video_id: str) -> Optional[Camera]:
        """Retrieve single YouTube stream details."""
        if not self.is_available:
            return None

        clean_id = video_id.replace("youtube-", "")
        params = {
            "part": "snippet,status",
            "id": clean_id,
            "key": settings.youtube_api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(self.videos_url, params=params)
                if response.status_code != 200:
                    return None

                data = response.json()
                items = data.get("items") or []
                if not items:
                    return None

                item = items[0]
                status_obj = item.get("status") or {}
                if not status_obj.get("embeddable", True):
                    # Not permitted for embedding
                    return None

                return self._normalize(item)
        except Exception as err:
            logger.error("YouTube API detail exception: %s", err)
            return None


youtube_service = YouTubeLiveService()
