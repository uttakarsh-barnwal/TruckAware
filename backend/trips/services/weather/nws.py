"""National Weather Service (api.weather.gov) WeatherProvider implementation."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from django.core.cache import cache

from trips.services.upstream import UpstreamError, load_fixture, use_mocks
from trips.services.weather.base import HourlySeries, snap_cell

NWS_BASE_URL = "https://api.weather.gov"
NWS_POINTS_CACHE_TTL_S = 24 * 60 * 60
KMH_TO_MPH = 0.621371
MM_TO_INCH = 1.0 / 25.4
_DURATION_RE = re.compile(r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?)?$")


def _nws_headers() -> dict[str, str]:
    """Return required NWS User-Agent and GeoJSON Accept headers."""
    ua = os.environ.get("NWS_USER_AGENT", "").strip() or "TruckAware (contact@truckaware.local)"
    return {
        "User-Agent": ua,
        "Accept": "application/geo+json",
    }


def _parse_iso_duration_hours(duration_str: str) -> int:
    """Parse an ISO-8601 duration like PT3H or P1DT2H into whole hours (>= 1)."""
    match = _DURATION_RE.match(duration_str.strip())
    if not match:
        return 1
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    return max(1, days * 24 + hours)


def _expand_grid_values(
    values: list[dict[str, Any]],
    *,
    converter: Callable[[float], float],
    divide_by_hours: bool,
) -> dict[datetime, float]:
    """Expand NWS validTime interval entries into a per-hour UTC dictionary."""
    hourly: dict[datetime, float] = {}
    for entry in values:
        valid_time = entry.get("validTime")
        if not isinstance(valid_time, str) or "/" not in valid_time:
            continue
        start_str, dur_str = valid_time.split("/", 1)
        start_dt = datetime.fromisoformat(start_str)
        start_dt = (
            start_dt.replace(tzinfo=UTC)
            if start_dt.tzinfo is None
            else start_dt.astimezone(UTC)
        )
        # Align to whole hour.
        start_dt = start_dt.replace(minute=0, second=0, microsecond=0)
        hours = _parse_iso_duration_hours(dur_str)

        raw_val = entry.get("value")
        val = converter(float(raw_val)) if raw_val is not None else 0.0
        per_hour = val / hours if divide_by_hours else val

        for offset in range(hours):
            hourly[start_dt + timedelta(hours=offset)] = per_hour
    return hourly


def _parse_griddata(payload: dict[str, Any]) -> HourlySeries:
    """Parse NWS forecastGridData GeoJSON into an HourlySeries."""
    props = payload.get("properties")
    if not isinstance(props, dict):
        raise UpstreamError("NWS forecastGridData missing 'properties'.")

    wind_raw = (props.get("windSpeed") or {}).get("values") or []
    rain_raw = (props.get("quantitativePrecipitation") or {}).get("values") or []
    snow_raw = (props.get("snowfallAmount") or {}).get("values") or []

    wind_map = _expand_grid_values(
        wind_raw,
        converter=lambda kmh: kmh * KMH_TO_MPH,
        divide_by_hours=False,
    )
    rain_map = _expand_grid_values(
        rain_raw,
        converter=lambda mm: mm * MM_TO_INCH,
        divide_by_hours=True,
    )
    snow_map = _expand_grid_values(
        snow_raw,
        converter=lambda mm: mm * MM_TO_INCH,
        divide_by_hours=True,
    )

    all_hours = sorted(set(wind_map) | set(rain_map) | set(snow_map))
    if not all_hours:
        raise UpstreamError("NWS forecastGridData returned no hourly values.")

    return HourlySeries(
        hours=all_hours,
        wind_mph=[wind_map.get(h, 0.0) for h in all_hours],
        rain_in_hr=[rain_map.get(h, 0.0) for h in all_hours],
        snow_in_hr=[snow_map.get(h, 0.0) for h in all_hours],
    )


def _nws_get(url: str, *, context: str) -> dict[str, Any]:
    """Perform a GET request to api.weather.gov with clear non-US/upstream errors."""
    try:
        with httpx.Client(timeout=12.0, headers=_nws_headers()) as client:
            response = client.get(url)
    except httpx.TimeoutException as exc:
        raise UpstreamError(f"NWS {context} request timed out.") from exc
    except httpx.RequestError as exc:
        raise UpstreamError(f"NWS {context} request failed: {exc}") from exc

    if response.status_code == 404:
        raise UpstreamError("NWS forecast is only available for US coordinates.")
    if response.status_code >= 400:
        raise UpstreamError(f"NWS {context} returned HTTP {response.status_code}.")

    try:
        data = response.json()
    except ValueError as exc:
        raise UpstreamError(f"NWS {context} returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise UpstreamError(f"NWS {context} returned unexpected payload format.")
    return data


def _fetch_point_grid_url(lat: float, lon: float) -> str:
    """Resolve and cache (24h per 0.1° cell) the forecastGridData URL for (lat, lon)."""
    cell_01 = snap_cell(lat, lon, grid_step=0.1)
    cache_key = f"weather:nws:points:{cell_01[0]:.1f}:{cell_01[1]:.1f}"
    cached_url = cache.get(cache_key)
    if isinstance(cached_url, str) and cached_url:
        return cached_url

    if use_mocks():
        points_data = load_fixture("nws_points.json")
    else:
        points_data = _nws_get(
            f"{NWS_BASE_URL}/points/{cell_01[0]:.1f},{cell_01[1]:.1f}",
            context="points",
        )

    props = points_data.get("properties") or {}
    grid_url = props.get("forecastGridData")
    if not isinstance(grid_url, str) or not grid_url:
        raise UpstreamError("NWS points response missing forecastGridData URL.")

    cache.set(cache_key, grid_url, timeout=NWS_POINTS_CACHE_TTL_S)
    return grid_url


def _fetch_single_cell(cell: tuple[float, float]) -> HourlySeries:
    """Fetch HourlySeries for a single grid cell from NWS (or fixture)."""
    grid_url = _fetch_point_grid_url(cell[0], cell[1])
    if use_mocks():
        grid_data = load_fixture("nws_griddata.json")
    else:
        grid_data = _nws_get(grid_url, context="forecastGridData")
    return _parse_griddata(grid_data)


class NWSProvider:
    """WeatherProvider backed by the National Weather Service (api.weather.gov)."""

    name = "nws"

    def fetch_cells(
        self,
        cells: list[tuple[float, float]],
        *,
        start_date: str,
        end_date: str,
    ) -> dict[tuple[float, float], HourlySeries]:
        """Fetch hourly forecasts for cells from NWS."""
        if not cells:
            return {}
        if len(cells) == 1:
            return {cells[0]: _fetch_single_cell(cells[0])}

        with ThreadPoolExecutor(max_workers=min(4, len(cells))) as executor:
            series_list = list(executor.map(_fetch_single_cell, cells))
        return dict(zip(cells, series_list, strict=True))
