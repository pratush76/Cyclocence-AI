"""Custom exception classes for clean error handling."""

from __future__ import annotations


class CycloneAPIError(Exception):
    """Base exception for all backend errors."""

    def __init__(self, message: str = "An unexpected error occurred", status_code: int = 500):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)


class ExternalServiceError(CycloneAPIError):
    """Raised when an external API (e.g. Windy) fails."""

    def __init__(self, service: str, detail: str = ""):
        msg = f"External service '{service}' is unavailable"
        if detail:
            msg += f": {detail}"
        super().__init__(message=msg, status_code=502)


class NotConfiguredError(CycloneAPIError):
    """Raised when a required configuration (e.g. API key) is missing."""

    def __init__(self, what: str):
        super().__init__(
            message=f"'{what}' is not configured. Check your .env file.",
            status_code=503,
        )


class ValidationError(CycloneAPIError):
    """Raised for invalid request parameters."""

    def __init__(self, detail: str):
        super().__init__(message=detail, status_code=422)
