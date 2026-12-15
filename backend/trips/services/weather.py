"""Open-Meteo hourly weather client with grid snapping, batching, and rate-limit resilience."""

from __future__ import annotations

import logging
import random
import threading
import time
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from django.core.cache import cache

from trips.services.upstream import (
    UpstreamError,
    WeatherRateLimitError,
    load_fixture,
    use_mocks,
)

logger = logging.getLogger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CACHE_TTL_S = 60 * 60
STALE_CACHE_TTL_S = 24 * 60 * 60
CHUNK_SIZE = 50
MAX_RETRIES = 3
OPEN_METEO_SEMAPHORE = threading.Semaphore(2)


@dataclass(frozen=True, slots=True)
class HourlySeries:
    """Hourly weather forecast series for a grid cell."""

    hours: list[datetime]
    wind_mph: list[float]
    rain_in_hr: list[float]
    snow_in_hr: list[float]


@dataclass(frozen=True, slots=True)
class WeatherSample:
    """Nearest-hour weather values for a checkpoint ETA."""

    wind_mph: float
    rain_in_hr: float
    snow_in_hr: float
    forecast_hour_utc: datetime
    clamped: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize weather fields to the API contract dictionary."""
        return {
            "wind_mph": self.wind_mph,
            "rain_in_hr": self.rain_in_hr,
            "snow_in_hr": self.snow_in_hr,
            "forecast_hour_utc": self.forecast_hour_utc.isoformat(),
        }


def _sleep(seconds: float) -> None:
    """Sleep wrapper to allow deterministic mocking in tests."""
    time.sleep(seconds)


def snap_cell(lat: float, lon: float, *, grid_step: float = 0.1) -> tuple[float, float]:
    """Snap (lat, lon) to a grid cell of size grid_step degrees (e.g. 0.1 or 0.25)."""
    snapped_lat = round(round(float(lat) / grid_step) * grid_step, 4)
    snapped_lon = round(round(float(lon) / grid_step) * grid_step, 4)
    return (0.0 if snapped_lat == 0.0 else snapped_lat, 0.0 if snapped_lon == 0.0 else snapped_lon)


def compute_date_range(
    departure_time: datetime,
    max_arrival_time: datetime | None = None,
) -> tuple[str, str]:
    """Return UTC (start_date, end_date) covering departure through max(arrival, +48h) + 1h."""
    dep_utc = (
        departure_time.replace(tzinfo=UTC)
        if departure_time.tzinfo is None
        else departure_time.astimezone(UTC)
    )
    horizon_end = dep_utc + timedelta(hours=48)
    if max_arrival_time is not None:
        arr_utc = (
            max_arrival_time.replace(tzinfo=UTC)
            if max_arrival_time.tzinfo is None
            else max_arrival_time.astimezone(UTC)
        )
        if arr_utc > horizon_end:
            horizon_end = arr_utc
    end_utc = horizon_end + timedelta(hours=1)
    return dep_utc.date().isoformat(), end_utc.date().isoformat()


def _extract_point(point: Any) -> tuple[float, float]:
    """Extract (lat, lon) from a tuple, mapping, or object."""
    if isinstance(point, tuple | list):
        return float(point[0]), float(point[1])
    if isinstance(point, Mapping):
        return float(point["lat"]), float(point["lon"])
    return float(point.lat), float(point.lon)


def _cache_key(cell: tuple[float, float], start_date: str, end_date: str) -> str:
    """Build a fresh cache key for a cell and (start_date, end_date) range."""
    return f"weather:om:v2:{start_date}:{end_date}:{cell[0]:.2f}:{cell[1]:.2f}"


def _stale_cache_key(cell: tuple[float, float], start_date: str, end_date: str) -> str:
    """Build a stale fallback cache key for a cell and date range."""
    return f"weather:om:stale:v2:{start_date}:{end_date}:{cell[0]:.2f}:{cell[1]:.2f}"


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


def _request_open_meteo_with_retry(params: dict[str, Any]) -> Any:
    """Call Open-Meteo guarded by Semaphore(2), retrying 429 and 5xx up to 3 times."""
    last_retry_after = 60
    with OPEN_METEO_SEMAPHORE, httpx.Client(timeout=10.0) as client:
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = client.get(OPEN_METEO_URL, params=params)
            except httpx.TimeoutException as exc:
                if attempt < MAX_RETRIES:
                    delay = min(8.0, 0.5 * (2**attempt)) + random.uniform(0.0, 0.25)
                    _sleep(delay)
                    continue
                raise UpstreamError("Open-Meteo request timed out.") from exc
            except httpx.RequestError as exc:
                raise UpstreamError(f"Open-Meteo request failed: {exc}") from exc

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

            if response.status_code == 429 or response.status_code >= 500:
                retry_after = _parse_retry_after(response)
                if retry_after is not None:
                    last_retry_after = retry_after
                if attempt < MAX_RETRIES:
                    delay = (
                        float(retry_after)
                        if retry_after is not None
                        else min(8.0, 0.5 * (2**attempt)) + random.uniform(0.0, 0.25)
                    )
                    _sleep(delay)
                    continue
                if response.status_code == 429:
                    raise WeatherRateLimitError(
                        "Open-Meteo rate limit exceeded.",
                        retry_after_seconds=last_retry_after,
                    )
                raise UpstreamError(f"Open-Meteo returned HTTP {response.status_code}.")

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
    payload = _request_open_meteo_with_retry(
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


def get_hourly_forecasts(
    points: Sequence[Any],
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    grid_step: float = 0.1,
    warnings: list[str] | None = None,
) -> dict[tuple[float, float], HourlySeries]:
    """Fetch hourly forecasts for unique grid cells, caching for 60m with stale fallback."""
    if start_date is None or end_date is None:
        default_start, default_end = compute_date_range(datetime.now(UTC))
        start_date = start_date or default_start
        end_date = end_date or default_end

    unique_cells: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for pt in points:
        lat, lon = _extract_point(pt)
        cell = snap_cell(lat, lon, grid_step=grid_step)
        if cell not in seen:
            seen.add(cell)
            unique_cells.append(cell)

    if not unique_cells:
        return {}

    results: dict[tuple[float, float], HourlySeries] = {}
    missing: list[tuple[float, float]] = []
    for cell in unique_cells:
        cached = cache.get(_cache_key(cell, start_date, end_date))
        if cached is not None:
            results[cell] = cached
        else:
            missing.append(cell)

    if missing:
        chunks = [missing[i : i + CHUNK_SIZE] for i in range(0, len(missing), CHUNK_SIZE)]
        try:
            if len(chunks) == 1:
                chunk_results = [_fetch_chunk(chunks[0], start_date, end_date)]
            else:
                with ThreadPoolExecutor(max_workers=min(2, len(chunks))) as executor:
                    chunk_results = list(
                        executor.map(lambda c: _fetch_chunk(c, start_date, end_date), chunks)
                    )
        except WeatherRateLimitError:
            stale_hits: dict[tuple[float, float], HourlySeries] = {}
            for cell in missing:
                stale_series = cache.get(_stale_cache_key(cell, start_date, end_date))
                if stale_series is not None:
                    stale_hits[cell] = stale_series
            if len(stale_hits) == len(missing):
                results.update(stale_hits)
                if warnings is not None:
                    msg = "Weather service is rate-limited; serving cached forecast data."
                    if msg not in warnings:
                        warnings.append(msg)
                return results
            raise

        for batch in chunk_results:
            for cell, series in batch.items():
                results[cell] = series
                cache.set(
                    _cache_key(cell, start_date, end_date),
                    series,
                    timeout=WEATHER_CACHE_TTL_S,
                )
                cache.set(
                    _stale_cache_key(cell, start_date, end_date),
                    series,
                    timeout=STALE_CACHE_TTL_S,
                )

    return results


def weather_at(series: HourlySeries, eta: datetime) -> WeatherSample:
    """Select the nearest hourly forecast to eta, clamping if outside forecast bounds."""
    if not series.hours:
        raise ValueError("HourlySeries contains no hours.")

    eta_utc = eta.replace(tzinfo=UTC) if eta.tzinfo is None else eta.astimezone(UTC)
    hours = series.hours

    if eta_utc < hours[0]:
        idx = 0
        clamped = True
    elif eta_utc > hours[-1]:
        idx = len(hours) - 1
        clamped = True
    else:
        clamped = False
        pos = bisect_right(hours, eta_utc)
        if pos == 0:
            idx = 0
        elif pos >= len(hours):
            idx = len(hours) - 1
        else:
            prev_diff = abs((eta_utc - hours[pos - 1]).total_seconds())
            next_diff = abs((hours[pos] - eta_utc).total_seconds())
            idx = pos - 1 if prev_diff < next_diff else pos

    return WeatherSample(
        wind_mph=series.wind_mph[idx],
        rain_in_hr=series.rain_in_hr[idx],
        snow_in_hr=series.snow_in_hr[idx],
        forecast_hour_utc=hours[idx],
        clamped=clamped,
    )
