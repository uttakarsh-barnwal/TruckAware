"""Open-Meteo hourly weather client with 0.1° grid snapping, batching, and caching."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.core.cache import cache

from trips.services.upstream import (
    UpstreamError,
    get_json_with_retry,
    load_fixture,
    use_mocks,
)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_CACHE_TTL_S = 30 * 60
CHUNK_SIZE = 50
MAX_FORECAST_DAYS = 16


@dataclass(frozen=True, slots=True)
class HourlySeries:
    """Hourly weather forecast series for a 0.1° grid cell."""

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


def snap_cell(lat: float, lon: float) -> tuple[float, float]:
    """Snap (lat, lon) to a 0.1° grid cell."""
    snapped_lat = round(float(lat), 1)
    snapped_lon = round(float(lon), 1)
    return (0.0 if snapped_lat == 0.0 else snapped_lat, 0.0 if snapped_lon == 0.0 else snapped_lon)


def _extract_point(point: Any) -> tuple[float, float]:
    """Extract (lat, lon) from a tuple, mapping, or object."""
    if isinstance(point, tuple | list):
        return float(point[0]), float(point[1])
    if isinstance(point, Mapping):
        return float(point["lat"]), float(point["lon"])
    return float(point.lat), float(point.lon)


def _cache_key(cell: tuple[float, float], forecast_days: int) -> str:
    """Build a safe cache key for a 0.1° cell and forecast horizon."""
    return f"weather:om:v1:{forecast_days}:{cell[0]:.1f}:{cell[1]:.1f}"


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
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        else:
            dt = dt.astimezone(UTC)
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


def _fetch_chunk(
    cells: list[tuple[float, float]],
    forecast_days: int,
) -> dict[tuple[float, float], HourlySeries]:
    """Fetch one batch of up to CHUNK_SIZE cells from Open-Meteo (or fixture)."""
    if use_mocks():
        fixture = load_fixture("open_meteo_forecast.json")
        items = fixture if isinstance(fixture, list) else [fixture]
        return {
            cell: _parse_hourly_item(items[idx % len(items)])
            for idx, cell in enumerate(cells)
        }

    lat_param = ",".join(f"{cell[0]:.1f}" for cell in cells)
    lon_param = ",".join(f"{cell[1]:.1f}" for cell in cells)
    payload = get_json_with_retry(
        OPEN_METEO_URL,
        params={
            "latitude": lat_param,
            "longitude": lon_param,
            "hourly": "wind_speed_10m,rain,showers,snowfall",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "UTC",
            "past_days": 1,
            "forecast_days": forecast_days,
        },
        provider_name="Open-Meteo",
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
    forecast_days: int = 7,
) -> dict[tuple[float, float], HourlySeries]:
    """Fetch hourly forecasts for unique 0.1° grid cells, using 30-min cache and batching."""
    days = max(1, min(MAX_FORECAST_DAYS, int(forecast_days)))

    unique_cells: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for pt in points:
        lat, lon = _extract_point(pt)
        cell = snap_cell(lat, lon)
        if cell not in seen:
            seen.add(cell)
            unique_cells.append(cell)

    if not unique_cells:
        return {}

    results: dict[tuple[float, float], HourlySeries] = {}
    missing: list[tuple[float, float]] = []
    for cell in unique_cells:
        cached = cache.get(_cache_key(cell, days))
        if cached is not None:
            results[cell] = cached
        else:
            missing.append(cell)

    if missing:
        chunks = [missing[i : i + CHUNK_SIZE] for i in range(0, len(missing), CHUNK_SIZE)]
        if len(chunks) == 1:
            chunk_results = [_fetch_chunk(chunks[0], days)]
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as executor:
                chunk_results = list(executor.map(lambda c: _fetch_chunk(c, days), chunks))

        for batch in chunk_results:
            for cell, series in batch.items():
                results[cell] = series
                cache.set(_cache_key(cell, days), series, timeout=WEATHER_CACHE_TTL_S)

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
