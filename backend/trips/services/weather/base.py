"""Shared weather types, provider interface, grid snapping, and time selection."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol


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


class WeatherProvider(Protocol):
    """Protocol implemented by all weather forecast providers."""

    name: str

    def fetch_cells(
        self,
        cells: list[tuple[float, float]],
        *,
        start_date: str,
        end_date: str,
    ) -> dict[tuple[float, float], HourlySeries]:
        """Fetch hourly forecast series for the given grid cells."""
        ...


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


def extract_point(point: Any) -> tuple[float, float]:
    """Extract (lat, lon) from a tuple, mapping, or object."""
    if isinstance(point, tuple | list):
        return float(point[0]), float(point[1])
    if isinstance(point, Mapping):
        return float(point["lat"]), float(point["lon"])
    return float(point.lat), float(point.lon)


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
