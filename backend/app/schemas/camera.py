"""
Normalized camera schemas for Windy Webcams, Mapillary, and YouTube Live sources.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

CameraProvider = Literal["windy", "mapillary", "youtube"]
CameraStatus = Literal["live", "latest_image", "offline", "unavailable"]


class Camera(BaseModel):
    """
    Normalized camera model representing a live stream or latest captured image.
    Supports Windy Webcams, Mapillary, and YouTube Live embeds.
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(..., description="Unique provider-scoped camera identifier")
    provider: CameraProvider = Field(..., description="Provider source: windy, mapillary, or youtube")
    name: str = Field(..., description="Camera title or location description")
    latitude: float = Field(..., ge=-90.0, le=90.0, description="Geographic latitude coordinate")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="Geographic longitude coordinate")
    country: str = Field("", description="Country name or ISO code if available")
    city: str = Field("", description="City or regional locality if available")
    status: CameraStatus = Field(..., description="live, latest_image, offline, or unavailable")

    thumbnail_url: Optional[str] = Field(None, description="Small preview/thumbnail image URL")
    image_url: Optional[str] = Field(None, description="High-resolution current image snapshot URL")
    embed_url: Optional[str] = Field(None, description="Direct HTML embed player URL (if live stream/player supported)")
    source_url: Optional[str] = Field(None, description="Official provider landing page / attribution URL")
    updated_at: Optional[str] = Field(None, description="ISO-8601 or formatted capture/sync timestamp")
    attribution: Optional[str] = Field(None, description="Legal provider attribution notice")
    distance_km: Optional[float] = Field(None, description="Calculated distance in kilometers for proximity queries")


class CameraListResponse(BaseModel):
    """Normalized response payload for camera queries."""

    total: int = Field(..., description="Total count of cameras matching query")
    cameras: List[Camera] = Field(default_factory=list, description="List of normalized camera entities")
    providers_status: Dict[str, Any] = Field(
        default_factory=dict,
        description="Availability and diagnostic status of each camera provider",
    )


class ProvidersResponse(BaseModel):
    """Provider configuration and operational availability with safe diagnostics."""

    windy: bool = Field(..., description="Whether Windy Webcams is operational")
    mapillary: bool = Field(..., description="Whether Mapillary API is operational")
    youtube: bool = Field(..., description="Whether YouTube Data API is operational")
    windy_configured: bool = Field(..., description="Safe boolean check: whether WINDY_WEBCAMS_API_KEY exists")
    windy_status_code: Optional[int] = Field(None, description="Last HTTP status code from Windy upstream")
    windy_message: Optional[str] = Field(None, description="Safe diagnostic message without secrets")
