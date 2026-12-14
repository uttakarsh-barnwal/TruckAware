"""Custom DRF exception handler mapping UpstreamError to HTTP 502."""

from __future__ import annotations

from typing import Any

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from trips.services.upstream import UpstreamError


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Map UpstreamError to 502 Bad Gateway and delegate other errors to DRF."""
    if isinstance(exc, UpstreamError):
        return Response(
            {"detail": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    return exception_handler(exc, context)
