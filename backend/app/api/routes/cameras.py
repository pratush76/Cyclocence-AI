"""
FastAPI route handlers for unified Live Cameras (Windy, Mapillary, YouTube).
"""

from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, HTTPException, Query

from app.schemas.camera import Camera, CameraListResponse, ProvidersResponse
from app.services.camera_service import camera_service

router = APIRouter(prefix="/cameras", tags=["Live Cameras"])


@router.get(
    "/providers",
    response_model=ProvidersResponse,
    summary="Get Camera Provider Availability",
)
async def get_camera_providers() -> ProvidersResponse:
    """
    Check the configuration and operational readiness of upstream camera providers
    (Windy Webcams, Mapillary, and YouTube Live).
    """
    return camera_service.get_providers_status()


@router.get(
    "/nearby",
    response_model=CameraListResponse,
    summary="Get Cameras Near Geographic Coordinates",
)
async def get_nearby_cameras(
    lat: float = Query(..., ge=-90.0, le=90.0, description="Center latitude in degrees"),
    lon: float = Query(..., ge=-180.0, le=180.0, description="Center longitude in degrees"),
    radius: int = Query(100, ge=1, le=500, description="Search radius in kilometers"),
    provider: Optional[str] = Query(None, description="Filter by provider: windy, mapillary, youtube"),
    status: Optional[str] = Query(None, description="Filter by status: live, latest_image, offline"),
    limit: int = Query(60, ge=1, le=100, description="Maximum number of cameras to return"),
) -> CameraListResponse:
    """
    Retrieve real camera feeds within a radius of a geographic coordinate.
    Aggregates all enabled providers and computes proximity distances.
    """
    return await camera_service.get_nearby_cameras(
        lat=lat,
        lon=lon,
        radius_km=radius,
        provider=provider,
        status=status,
        limit=limit,
    )


@router.get(
    "",
    response_model=CameraListResponse,
    summary="Get Cameras Across Viewport or Location",
)
async def get_cameras(
    lat: Optional[float] = Query(None, ge=-90.0, le=90.0, description="Optional center latitude"),
    lon: Optional[float] = Query(None, ge=-180.0, le=180.0, description="Optional center longitude"),
    radius: int = Query(100, ge=1, le=500, description="Search radius in kilometers"),
    bbox: Optional[str] = Query(None, description="Bounding box: north,east,south,west"),
    provider: Optional[str] = Query(None, description="Filter by provider: windy, mapillary, youtube"),
    status: Optional[str] = Query(None, description="Filter by status: live, latest_image, offline"),
    limit: int = Query(60, ge=1, le=100, description="Maximum number of cameras to return"),
) -> CameraListResponse:
    """
    Search available cameras from all enabled providers by coordinates, radius, or bounding box.
    """
    return await camera_service.get_cameras(
        lat=lat,
        lon=lon,
        radius_km=radius,
        bbox=bbox,
        provider=provider,
        status=status,
        limit=limit,
    )


@router.post(
    "/test-normalize",
    response_model=Optional[Camera],
    summary="Development-only Test Normalization",
)
async def test_normalize_camera(raw_webcam: dict) -> Optional[Camera]:
    """
    Internal development route to test _normalize() directly on a raw Windy v3 webcam object.
    """
    from app.services.windy_webcams import windy_webcams_service
    cam, _ = windy_webcams_service._normalize(raw_webcam)
    if not cam:
        raise HTTPException(status_code=422, detail="Webcam normalization failed or invalid coordinates")
    return cam


@router.get(
    "/{provider}/{camera_id}",
    response_model=Camera,
    summary="Get Detailed Camera by Provider and ID",
)
async def get_camera_detail(
    provider: str,
    camera_id: str,
) -> Camera:
    """
    Retrieve full details, latest imagery, and embed player for a specific camera.
    """
    cam = await camera_service.get_camera_by_id(provider=provider, camera_id=camera_id)
    if not cam:
        raise HTTPException(
            status_code=404,
            detail=f"Camera '{camera_id}' from provider '{provider}' not found or unavailable.",
        )
    return cam
