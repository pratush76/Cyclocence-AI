"""
Validation utilities for geographic coordinates and input bounds.
"""

from __future__ import annotations

from typing import Optional, Tuple
from app.core.exceptions import ValidationError


def validate_coordinates(
    lat: Optional[float],
    lon: Optional[float],
) -> Tuple[Optional[float], Optional[float]]:
    """
    Validate latitude (-90 to 90) and longitude (-180 to 180).
    
    Raises:
        ValidationError: If either coordinate lies outside acceptable boundaries.
    """
    if lat is not None:
        if not (-90.0 <= lat <= 90.0):
            raise ValidationError(f"Latitude must be between -90.0 and 90.0 degrees. Received: {lat}")

    if lon is not None:
        if not (-180.0 <= lon <= 180.0):
            raise ValidationError(f"Longitude must be between -180.0 and 180.0 degrees. Received: {lon}")

    return lat, lon
