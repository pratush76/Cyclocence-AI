"""
Common schemas for API responses, health checks, and error payloads.
"""

from __future__ import annotations

from typing import Any, Optional
from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response schema for GET /api/health."""

    status: str = "ok"
    version: str = "1.0.0"
    environment: str
    windy_configured: bool
    ml_service_status: str


class ErrorResponse(BaseModel):
    """Standardized error response schema."""

    status: str = "error"
    message: str
    detail: Optional[Any] = None
