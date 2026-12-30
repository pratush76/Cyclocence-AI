"""
Production security controls: Admin authentication guard, sliding-window rate limiter,
and security response headers for CycloSence AI.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Deque, Dict, Optional

from fastapi import Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings

logger = logging.getLogger("cyclone_api.security")


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


async def require_admin_access(
    request: Request,
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> None:
    """
    Protect privileged operational endpoints (/api/model/promotion/*, /api/system/backup*).
    - If ADMIN_API_KEY is configured, always requires exact X-Admin-Token or Bearer match.
    - If APP_ENV is production and ADMIN_API_KEY is unset, fails closed (503).
    - In local development/test without ADMIN_API_KEY configured, permits loopback clients only.
    """
    configured_key = (settings.admin_api_key or "").strip()
    supplied = (x_admin_token or _extract_bearer_token(authorization) or "").strip()

    if configured_key:
        if not supplied or not hmac.compare_digest(supplied, configured_key):
            logger.warning("Unauthorized admin API attempt on %s", request.url.path)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin authentication required (valid X-Admin-Token or Bearer token).",
            )
        return

    if settings.is_production:
        logger.error("Blocked privileged endpoint %s in production: ADMIN_API_KEY is not configured.", request.url.path)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin operations disabled until ADMIN_API_KEY is configured.",
        )

    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient", ""):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin endpoints require ADMIN_API_KEY from non-loopback addresses.",
        )


class SecurityAndRateLimitMiddleware(BaseHTTPMiddleware):
    """
    Applies HTTP security headers to all responses and enforces bounded per-IP
    sliding-window rate limiting on /api/* endpoints.
    """

    def __init__(self, app, rpm_limit: Optional[int] = None) -> None:
        super().__init__(app)
        self._rpm_limit_override = rpm_limit
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _get_limit(self) -> int:
        if self._rpm_limit_override is not None:
            return max(0, int(self._rpm_limit_override))
        return max(0, int(settings.rate_limit_rpm))

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        limit = self._get_limit()

        # Apply sliding-window RPM rate limit on API paths except liveness probe /api/health
        if limit > 0 and path.startswith("/api") and path != "/api/health":
            forwarded = request.headers.get("X-Forwarded-For", "")
            client_ip = (
                forwarded.split(",")[0].strip()
                if forwarded
                else (request.client.host if request.client else "unknown")
            )
            now = time.monotonic()
            cutoff = now - 60.0
            with self._lock:
                dq = self._buckets[client_ip]
                while dq and dq[0] < cutoff:
                    dq.popleft()
                if len(dq) >= limit:
                    retry_after = max(1, int(60.0 - (now - dq[0]))) if dq else 60
                    return JSONResponse(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        headers={"Retry-After": str(retry_after)},
                        content={
                            "status": "error",
                            "message": "Rate limit exceeded. Please retry shortly.",
                            "path": path,
                        },
                    )
                dq.append(now)

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(self), camera=(), microphone=()")
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response
