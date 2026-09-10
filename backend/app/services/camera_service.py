"""
Unified camera aggregation service for Windy Webcams, Mapillary, and YouTube Live.
Provides in-memory caching, provider aggregation, and cyclone track proximity matching.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import math
import time
from typing import Dict, List, Optional, Tuple

from app.schemas.camera import Camera, CameraListResponse, ProvidersResponse
from app.services.mapillary import mapillary_service
from app.services.windy_webcams import windy_webcams_service
from app.services.youtube import youtube_service

logger = logging.getLogger(__name__)

# Cache TTL: Set to 0 to disable stale caching during camera pipeline debugging
CACHE_TTL_SECONDS = 0


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance between two points in kilometers."""
    r = 6371.0  # Earth's mean radius in km
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(r * c, 2)


class CameraService:
    """Unified camera service coordinating multiple live feeds and street-level imagery."""

    def __init__(self) -> None:
        self._cache: Dict[str, Tuple[float, List[Camera]]] = {}

    def _get_from_cache(self, key: str) -> Optional[List[Camera]]:
        """Retrieve cached cameras if TTL is still valid."""
        if CACHE_TTL_SECONDS <= 0:
            return None
        if key in self._cache:
            created_at, items = self._cache[key]
            if time.time() - created_at < CACHE_TTL_SECONDS:
                return items
            del self._cache[key]
        return None

    def _set_cache(self, key: str, items: List[Camera]) -> None:
        """Store cameras in memory cache."""
        if CACHE_TTL_SECONDS > 0:
            self._cache[key] = (time.time(), items)

    def clear_cache(self) -> None:
        """Invalidate all cached camera responses."""
        self._cache.clear()

    def get_providers_status(self) -> ProvidersResponse:
        """Return operational availability of each upstream camera provider with safe diagnostics."""
        from app.core.config import settings

        windy_msg = windy_webcams_service.last_diagnostic_message
        if not windy_msg:
            if settings.windy_configured:
                windy_msg = "WINDY_WEBCAMS_API_KEY configured"
            else:
                windy_msg = "WINDY_WEBCAMS_API_KEY missing in backend/.env"

        return ProvidersResponse(
            windy=windy_webcams_service.is_available,
            mapillary=mapillary_service.is_available,
            youtube=youtube_service.is_available,
            windy_configured=settings.windy_configured,
            windy_status_code=windy_webcams_service.last_http_status,
            windy_message=windy_msg,
        )

    async def get_nearby_cameras(
        self,
        lat: float,
        lon: float,
        radius_km: int = 100,
        provider: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 60,
    ) -> CameraListResponse:
        """
        Query cameras within radius around given latitude and longitude.
        Aggregates enabled providers concurrently.
        """
        cache_key = f"nearby:{round(lat, 2)}:{round(lon, 2)}:{radius_km}:{provider}:{status}:{limit}"
        cached = self._get_from_cache(cache_key)
        if cached is not None:
            return CameraListResponse(
                total=len(cached),
                cameras=cached,
                providers_status=self.get_providers_status().model_dump(),
            )

        tasks = []
        prov_clean = provider.strip().lower() if provider else None
        providers_to_query = [prov_clean] if prov_clean else ["windy", "mapillary", "youtube"]

        if "windy" in providers_to_query and windy_webcams_service.is_available:
            tasks.append(windy_webcams_service.get_nearby(lat=lat, lon=lon, radius_km=radius_km, limit=limit))
        if "mapillary" in providers_to_query and mapillary_service.is_available:
            tasks.append(mapillary_service.get_nearby(lat=lat, lon=lon, radius_km=radius_km, limit=limit))
        if "youtube" in providers_to_query and youtube_service.is_available:
            tasks.append(youtube_service.get_nearby(lat=lat, lon=lon, radius_km=radius_km, limit=10))

        results = await asyncio.gather(*tasks, return_exceptions=True)

        merged: List[Camera] = []
        for res in results:
            if isinstance(res, list):
                merged.extend(res)
            elif isinstance(res, Exception):
                logger.warning("Camera provider query error: %s", res)

        # Annotate distance and filter by status if requested
        valid_cameras: List[Camera] = []
        for cam in merged:
            if status and cam.status != status:
                continue
            dist = haversine_distance(lat, lon, cam.latitude, cam.longitude)
            cam.distance_km = dist
            valid_cameras.append(cam)

        # Sort by distance (closest first)
        valid_cameras.sort(key=lambda c: c.distance_km if c.distance_km is not None else 99999)
        final_list = valid_cameras[:limit]

        self._set_cache(cache_key, final_list)

        return CameraListResponse(
            total=len(final_list),
            cameras=final_list,
            providers_status=self.get_providers_status().model_dump(),
        )

    async def get_cameras(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        radius_km: int = 100,
        bbox: Optional[str] = None,
        provider: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 60,
    ) -> CameraListResponse:
        """
        General camera search supporting either (lat, lon, radius) or bounding box (north,east,south,west).
        """
        if lat is not None and lon is not None:
            return await self.get_nearby_cameras(
                lat=lat,
                lon=lon,
                radius_km=radius_km,
                provider=provider,
                status=status,
                limit=limit,
            )

        # If no bbox or coordinates provided, default to global Earth bounds
        target_bbox = bbox or "90,180,-90,-180"

        if target_bbox:
            cache_key = f"bbox:{target_bbox}:{provider}:{status}:{limit}"
            cached = self._get_from_cache(cache_key)
            if cached is not None:
                return CameraListResponse(
                    total=len(cached),
                    cameras=cached,
                    providers_status=self.get_providers_status().model_dump(),
                )

            # bbox format: north,east,south,west
            try:
                parts = [float(p.strip()) for p in target_bbox.split(",")]
                if len(parts) == 4:
                    north, east, south, west = parts
                    tasks = []
                    prov_clean = provider.strip().lower() if provider else None
                    providers_to_query = [prov_clean] if prov_clean else ["windy", "mapillary", "youtube"]

                    if "windy" in providers_to_query and windy_webcams_service.is_available:
                        tasks.append(windy_webcams_service.get_by_bbox(north, east, south, west, limit=limit))
                    if "mapillary" in providers_to_query and mapillary_service.is_available:
                        # mapillary requires min_lon,min_lat,max_lon,max_lat (west,south,east,north)
                        map_bbox = f"{west},{south},{east},{north}"
                        tasks.append(mapillary_service.get_by_bbox_str(map_bbox, limit=limit))

                    results = await asyncio.gather(*tasks, return_exceptions=True)
                    merged: List[Camera] = []
                    for res in results:
                        if isinstance(res, list):
                            merged.extend(res)

                    if status:
                        merged = [c for c in merged if c.status == status]

                    final_list = merged[:limit]
                    self._set_cache(cache_key, final_list)
                    return CameraListResponse(
                        total=len(final_list),
                        cameras=final_list,
                        providers_status=self.get_providers_status().model_dump(),
                    )
            except Exception as err:
                logger.warning("Failed to parse bbox %s: %s", target_bbox, err)

        # Default fallback: return empty with providers status
        return CameraListResponse(
            total=0,
            cameras=[],
            providers_status=self.get_providers_status().model_dump(),
        )

    async def get_camera_by_id(self, provider: str, camera_id: str) -> Optional[Camera]:
        """Retrieve detailed information for a single camera by provider and ID."""
        prov = provider.lower()
        if prov == "windy":
            return await windy_webcams_service.get_by_id(camera_id)
        if prov == "mapillary":
            return await mapillary_service.get_by_id(camera_id)
        if prov == "youtube":
            return await youtube_service.get_by_id(camera_id)
        return None

    async def get_cameras_along_cyclone_track(
        self,
        track_points: List[Tuple[float, float]],
        radius_km: int = 100,
        limit_per_waypoint: int = 10,
    ) -> List[Camera]:
        """
        Query cameras located along or near a cyclone's trajectory waypoints.
        Forward-compatible with ML prediction trajectories.
        Deduplicates cameras and calculates distance to nearest track waypoint.
        """
        if not track_points:
            return []

        seen_ids = set()
        along_track_cameras: List[Camera] = []

        # Limit waypoints sampled to avoid rate-limiting
        sampled_points = track_points[:8]

        for pt_lat, pt_lon in sampled_points:
            resp = await self.get_nearby_cameras(
                lat=pt_lat,
                lon=pt_lon,
                radius_km=radius_km,
                limit=limit_per_waypoint,
            )
            for cam in resp.cameras:
                if cam.id not in seen_ids:
                    seen_ids.add(cam.id)
                    along_track_cameras.append(cam)

        return along_track_cameras


camera_service = CameraService()

