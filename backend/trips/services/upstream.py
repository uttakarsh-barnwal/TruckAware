"""Shared upstream HTTP client, retry logic, and typed error."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


class UpstreamError(Exception):
    """Raised when an upstream provider fails or returns an invalid response."""


class WeatherRateLimitError(UpstreamError):
    """Raised when Open-Meteo rate limits persist after retries."""

    def __init__(self, message: str, *, retry_after_seconds: int = 60) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


def use_mocks() -> bool:
    """Return True if USE_MOCKS env var is enabled."""
    return os.environ.get("USE_MOCKS", "").strip().lower() in {"1", "true", "yes"}


def load_fixture(filename: str) -> Any:
    """Load a JSON fixture from trips/tests/fixtures/."""
    path = FIXTURES_DIR / filename
    return json.loads(path.read_text(encoding="utf-8"))


def get_json_with_retry(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout_s: float = 10.0,
    provider_name: str = "Upstream",
) -> Any:
    """Perform an HTTP GET returning JSON, retrying once on 5xx or timeout."""
    last_error: Exception | None = None

    with httpx.Client(timeout=timeout_s) as client:
        for attempt in range(2):
            try:
                response = client.get(url, params=params)
            except httpx.TimeoutException as exc:
                last_error = exc
                if attempt == 0:
                    continue
                raise UpstreamError(f"{provider_name} request timed out.") from exc
            except httpx.RequestError as exc:
                raise UpstreamError(f"{provider_name} request failed: {exc}") from exc

            if response.status_code >= 500:
                last_error = httpx.HTTPStatusError(
                    f"HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
                if attempt == 0:
                    continue
                raise UpstreamError(
                    f"{provider_name} returned HTTP {response.status_code}."
                ) from last_error

            if response.status_code >= 400:
                raise UpstreamError(
                    f"{provider_name} rejected request with HTTP {response.status_code}."
                )

            try:
                data = response.json()
            except ValueError as exc:
                raise UpstreamError(f"{provider_name} returned invalid JSON.") from exc

            if not isinstance(data, (dict, list)):
                raise UpstreamError(f"{provider_name} returned unexpected payload format.")
            return data

    raise UpstreamError(f"{provider_name} request failed.") from last_error
