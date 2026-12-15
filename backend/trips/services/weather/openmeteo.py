"""Open-Meteo WeatherProvider implementation with rate-limit and backoff handling."""

from __future__ import annotations

import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import httpx

from trips.services.upstream import (
    UpstreamError,
    WeatherRateLimitError,
    load_fixture,
    use_mocks,
)
from trips.services.weather.base import HourlySeries

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
CHUNK_SIZE = 50
MAX_RETRIES = 3
OPEN_METEO_SEMAPHORE = threading.Semaphore(2)


class OpenMeteoDailyLimitError(WeatherRateLimitError):
    """Raised when Open-Meteo reports a daily API quota limit (skip retries)."""


class OpenMeteoTransientFailure(UpstreamError):
    """Raised on 5xx or timeout from Open-Meteo to trigger immediate fallback."""


def sleep_seconds(seconds: float) -> None:
    """Sleep wrapper to allow deterministic mocking in tests."""
    time.sleep(seconds)


def _extract_reason(response: httpx.Response) -> str:
    """Extract and truncate Open-Meteo JSON 'reason' field to 300 chars."""
    try:
        body = response.json()
        if isinstance(body, dict) and "reason" in body:
            return str(body["reason"])[:300]
    except ValueError:
        pass
    return (response.text or response.reason_phrase or "")[:300]


def _parse_retry_after(response: httpx.Response) -> int | None:
    """Parse integer Retry-After header seconds if present and valid."""
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(1, int(float(raw.strip())))
    except ValueError:
        return None


def _parse_hourly_item(item: dict[str, Any]) -> HourlySeries:
    """Parse one Open-Meteo location payload into an HourlySeries."""
    hourly = item.get("hourly")
    if not isinstance(hourly, dict):
        raise UpstreamError("Open-Meteo response missing 'hourly' object.")

    times_raw = hourly.get("time") or []
    winds_raw = hourly.get("wind_speed_10m") or []
    rain_raw = hourly.get("rain") or []
    showers_raw = hourly.get("showers") or []
    snow_raw = hourly.get("snowfall") or []

    count = len(times_raw)
    if count == 0:
        raise UpstreamError("Open-Meteo returned empty hourly time series.")

    hours: list[datetime] = []
    wind_mph: list[float] = []
    rain_in_hr: list[float] = []
    snow_in_hr: list[float] = []

    for idx in range(count):
        dt = datetime.fromisoformat(str(times_raw[idx]))
        dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        hours.append(dt)

        w = float(winds_raw[idx]) if idx < len(winds_raw) and winds_raw[idx] is not None else 0.0
        r = float(rain_raw[idx]) if idx < len(rain_raw) and rain_raw[idx] is not None else 0.0
        sh = (
            float(showers_raw[idx])
            if idx < len(showers_raw) and showers_raw[idx] is not None
            else 0.0
        )
        sn = float(snow_raw[idx]) if idx < len(snow_raw) and snow_raw[idx] is not None else 0.0

        wind_mph.append(w)
        rain_in_hr.append(r + sh)
        snow_in_hr.append(sn)

    return HourlySeries(
        hours=hours,
        wind_mph=wind_mph,
        rain_in_hr=rain_in_hr,
        snow_in_hr=snow_in_hr,
    )


def _request_with_retry(params: dict[str, Any]) -> Any:
    """Call Open-Meteo guarded by Semaphore(2).

    - Daily 429 ("Daily" in reason): skip retries and raise OpenMeteoDailyLimitError.
    - 5xx or timeout: skip retries and raise OpenMeteoTransientFailure for fallback.
    - Minute-limit 429: retry up to 3 times with backoff + jitter (honouring Retry-After).
    """
    last_retry_after = 60
    with OPEN_METEO_SEMAPHORE, httpx.Client(timeout=10.0) as client:
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = client.get(OPEN_METEO_URL, params=params)
            except httpx.TimeoutException as exc:
                logger.warning("Open-Meteo request timed out.")
                raise OpenMeteoTransientFailure("Open-Meteo request timed out.") from exc
            except httpx.RequestError as exc:
                raise OpenMeteoTransientFailure(f"Open-Meteo request failed: {exc}") from exc

            if 200 <= response.status_code < 300:
                try:
                    data = response.json()
                except ValueError as exc:
                    raise UpstreamError("Open-Meteo returned invalid JSON.") from exc
                if not isinstance(data, dict | list):
                    raise UpstreamError("Open-Meteo returned unexpected payload format.")
                return data

            reason = _extract_reason(response)
            logger.warning("Open-Meteo HTTP %s: %s", response.status_code, reason)

            if response.status_code == 429:
                retry_after = _parse_retry_after(response)
                if retry_after is not None:
                    last_retry_after = retry_after

                if "daily" in reason.lower():
                    raise OpenMeteoDailyLimitError(
                        "Open-Meteo daily limit exceeded.",
                        retry_after_seconds=last_retry_after,
                    )

                if attempt < MAX_RETRIES:
                    delay = (
                        float(retry_after)
                        if retry_after is not None
                        else min(8.0, 0.5 * (2**attempt)) + random.uniform(0.0, 0.25)
                    )
                    sleep_seconds(delay)
                    continue

                raise WeatherRateLimitError(
                    "Open-Meteo rate limit exceeded.",
                    retry_after_seconds=last_retry_after,
                )

            if response.status_code >= 500:
                raise OpenMeteoTransientFailure(
                    f"Open-Meteo returned HTTP {response.status_code}."
                )

            raise UpstreamError(f"Open-Meteo rejected request with HTTP {response.status_code}.")

    raise UpstreamError("Open-Meteo request failed.")


def _fetch_chunk(
    cells: list[tuple[float, float]],
    start_date: str,
    end_date: str,
) -> dict[tuple[float, float], HourlySeries]:
    """Fetch one batch of up to CHUNK_SIZE cells from Open-Meteo (or fixture)."""
    if use_mocks():
        fixture = load_fixture("open_meteo_forecast.json")
        items = fixture if isinstance(fixture, list) else [fixture]
        return {
            cell: _parse_hourly_item(items[idx % len(items)])
            for idx, cell in enumerate(cells)
        }

    lat_param = ",".join(f"{cell[0]:.2f}" for cell in cells)
    lon_param = ",".join(f"{cell[1]:.2f}" for cell in cells)
    payload = _request_with_retry(
        {
            "latitude": lat_param,
            "longitude": lon_param,
            "hourly": "wind_speed_10m,rain,showers,snowfall",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "UTC",
            "start_date": start_date,
            "end_date": end_date,
        }
    )

    items = payload if isinstance(payload, list) else [payload]
    if len(items) != len(cells):
        raise UpstreamError(
            f"Open-Meteo returned {len(items)} locations for {len(cells)} requested cells."
        )

    return {cell: _parse_hourly_item(item) for cell, item in zip(cells, items, strict=True)}


class OpenMeteoProvider:
    """WeatherProvider backed by Open-Meteo /v1/forecast."""

    name = "open-meteo"

    def fetch_cells(
        self,
        cells: list[tuple[float, float]],
        *,
        start_date: str,
        end_date: str,
    ) -> dict[tuple[float, float], HourlySeries]:
        """Fetch hourly forecasts for cells in chunks of 50 with concurrency <= 2."""
        if not cells:
            return {}

        chunks = [cells[i : i + CHUNK_SIZE] for i in range(0, len(cells), CHUNK_SIZE)]
        if len(chunks) == 1:
            return _fetch_chunk(chunks[0], start_date, end_date)

        merged: dict[tuple[float, float], HourlySeries] = {}
        with ThreadPoolExecutor(max_workers=min(2, len(chunks))) as executor:
            for batch in executor.map(lambda c: _fetch_chunk(c, start_date, end_date), chunks):
                merged.update(batch)
        return merged
