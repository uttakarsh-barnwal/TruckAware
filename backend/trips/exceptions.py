"""Custom DRF exception handler mapping upstream errors to 502/503 responses."""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from trips.services.upstream import UpstreamError, WeatherRateLimitError


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Map WeatherRateLimitError to 503 and UpstreamError to 502."""
    if isinstance(exc, WeatherRateLimitError):
        return Response(
            {
                "error": "weather_rate_limited",
                "retry_after_seconds": exc.retry_after_seconds,
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if isinstance(exc, UpstreamError):
        return Response(
            {"detail": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    return exception_handler(exc, context)
