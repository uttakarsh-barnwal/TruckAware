"""Provider-agnostic weather fetching with Open-Meteo primary and NWS fallback."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from django.core.cache import cache

from trips.services.upstream import UpstreamError, WeatherRateLimitError
from trips.services.weather import openmeteo as _openmeteo
from trips.services.weather.base import (
    HourlySeries,
    WeatherProvider,
    WeatherSample,
    compute_date_range,
    extract_point,
    snap_cell,
    weather_at,
)
from trips.services.weather.nws import NWSProvider
from trips.services.weather.openmeteo import (
    OPEN_METEO_URL,
    OpenMeteoDailyLimitError,
    OpenMeteoProvider,
    OpenMeteoTransientFailure,
)

logger = logging.getLogger(__name__)

WEATHER_CACHE_TTL_S = 60 * 60
STALE_CACHE_TTL_S = 12 * 60 * 60
DAILY_LIMIT_CACHE_KEY = "weather:om:daily_limited"


def _sleep(seconds: float) -> None:
    """Proxy sleep function for deterministic test mocking."""
    _openmeteo.sleep_seconds(seconds)


def _cache_key(cell: tuple[float, float], start_date: str, end_date: str) -> str:
    """Build a fresh cache key for a cell and (start_date, end_date) range."""
    return f"weather:om:v2:{start_date}:{end_date}:{cell[0]:.2f}:{cell[1]:.2f}"


def _stale_cache_key(cell: tuple[float, float], start_date: str, end_date: str) -> str:
    """Build a 12-hour stale fallback cache key for a cell and date range."""
    return f"weather:om:stale:v2:{start_date}:{end_date}:{cell[0]:.2f}:{cell[1]:.2f}"


def _seconds_until_midnight_utc() -> int:
    """Return seconds remaining until the next 00:00 UTC."""
    now = datetime.now(UTC)
    next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((next_midnight - now).total_seconds()))


def _store_cell_series(
    cell: tuple[float, float],
    start_date: str,
    end_date: str,
    series: HourlySeries,
) -> None:
    """Store fresh (60m) and stale (12h) copies of a cell's HourlySeries."""
    cache.set(_cache_key(cell, start_date, end_date), series, timeout=WEATHER_CACHE_TTL_S)
    cache.set(_stale_cache_key(cell, start_date, end_date), series, timeout=STALE_CACHE_TTL_S)


def get_hourly_forecasts(
    points: Sequence[Any],
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    grid_step: float = 0.1,
    warnings: list[str] | None = None,
    source_out: list[str] | None = None,
) -> dict[tuple[float, float], HourlySeries]:
    """Fetch hourly forecasts for unique grid cells using Open-Meteo with NWS fallback.

    Caches every cell for 60 minutes (plus a 12-hour stale backup). When Open-Meteo
    hits a daily limit, remembers the flag until 00:00 UTC and routes directly to NWS.
    """
    if start_date is None or end_date is None:
        default_start, default_end = compute_date_range(datetime.now(UTC))
        start_date = start_date or default_start
        end_date = end_date or default_end

    unique_cells: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for pt in points:
        lat, lon = extract_point(pt)
        cell = snap_cell(lat, lon, grid_step=grid_step)
        if cell not in seen:
            seen.add(cell)
            unique_cells.append(cell)

    if not unique_cells:
        if source_out is not None:
            source_out.append("open-meteo")
        return {}

    results: dict[tuple[float, float], HourlySeries] = {}
    missing: list[tuple[float, float]] = []
    for cell in unique_cells:
        cached = cache.get(_cache_key(cell, start_date, end_date))
        if cached is not None:
            results[cell] = cached
        else:
            missing.append(cell)

    used_sources: set[str] = set()
    if results and not missing:
        used_sources.add("open-meteo")

    if missing:
        om_provider = OpenMeteoProvider()
        nws_provider = NWSProvider()
        # Allow tests to monkeypatch weather._sleep cleanly.
        _openmeteo.sleep_seconds = _sleep

        fetched: dict[tuple[float, float], HourlySeries] | None = None
        last_rate_limit: WeatherRateLimitError | None = None
        last_upstream_err: UpstreamError | None = None

        daily_limited = bool(cache.get(DAILY_LIMIT_CACHE_KEY))
        if not daily_limited:
            try:
                fetched = om_provider.fetch_cells(missing, start_date=start_date, end_date=end_date)
                used_sources.add("open-meteo")
            except OpenMeteoDailyLimitError as exc:
                last_rate_limit = exc
                cache.set(DAILY_LIMIT_CACHE_KEY, True, timeout=_seconds_until_midnight_utc())
                logger.warning("Open-Meteo daily limit hit; switching to NWS until 00:00 UTC.")
            except (OpenMeteoTransientFailure, WeatherRateLimitError) as exc:
                if isinstance(exc, WeatherRateLimitError):
                    last_rate_limit = exc
                else:
                    last_upstream_err = exc
                logger.warning("Open-Meteo failed (%s); falling back to NWS.", exc)

        if fetched is None:
            try:
                fetched = nws_provider.fetch_cells(
                    missing,
                    start_date=start_date,
                    end_date=end_date,
                )
                used_sources.add("nws")
                if warnings is not None:
                    msg = "Primary weather provider unavailable; using NWS fallback forecast."
                    if msg not in warnings:
                        warnings.append(msg)
            except UpstreamError as nws_exc:
                last_upstream_err = last_upstream_err or nws_exc
                stale_hits: dict[tuple[float, float], HourlySeries] = {}
                for cell in missing:
                    stale_series = cache.get(_stale_cache_key(cell, start_date, end_date))
                    if stale_series is not None:
                        stale_hits[cell] = stale_series

                if len(stale_hits) == len(missing):
                    results.update(stale_hits)
                    if warnings is not None:
                        msg = "All weather providers failed; serving stale cached forecast data."
                        if msg not in warnings:
                            warnings.append(msg)
                    if source_out is not None:
                        source_out.append("mixed" if len(used_sources) > 1 else "open-meteo")
                    return results

                if last_rate_limit is not None:
                    raise last_rate_limit from nws_exc
                raise nws_exc

        for cell, series in fetched.items():
            results[cell] = series
            _store_cell_series(cell, start_date, end_date, series)

    if source_out is not None:
        has_mixed_cache = results and "nws" in used_sources and len(results) > len(missing)
        if len(used_sources) > 1 or has_mixed_cache:
            source_out.append("mixed")
        elif "nws" in used_sources:
            source_out.append("nws")
        else:
            source_out.append("open-meteo")

    return results


__all__ = [
    "DAILY_LIMIT_CACHE_KEY",
    "HourlySeries",
    "NWSProvider",
    "OPEN_METEO_URL",
    "OpenMeteoProvider",
    "STALE_CACHE_TTL_S",
    "WEATHER_CACHE_TTL_S",
    "WeatherProvider",
    "WeatherSample",
    "compute_date_range",
    "get_hourly_forecasts",
    "snap_cell",
    "weather_at",
]
