"""Corridor grid generation and 0-48h weather risk heatmap builder."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from trips.services.risk import classify_checkpoint
from trips.services.routing import RawRoute
from trips.services.sampling import densify_points
from trips.services.weather import get_hourly_forecasts, snap_cell, weather_at

INITIAL_SPACING_MILES = 10.0
CORRIDOR_OFFSET_MILES = 15.0
MAX_CORRIDOR_CELLS = 150
CORRIDOR_HOURS = 49
MILES_PER_DEG_LAT = 69.0934


def perpendicular_offsets(
    points: Sequence[tuple[float, float]],
    offset_miles: float = CORRIDOR_OFFSET_MILES,
) -> list[tuple[float, float]]:
    """Expand (lat, lon) points with ±offset_miles perpendicular to the local path."""
    n = len(points)
    if n == 0:
        return []
    if n == 1:
        lat, lon = points[0]
        dlat = offset_miles / MILES_PER_DEG_LAT
        return [(lat, lon), (lat + dlat, lon), (lat - dlat, lon)]

    expanded: list[tuple[float, float]] = []
    for idx, (lat, lon) in enumerate(points):
        expanded.append((lat, lon))
        prev_pt = points[max(0, idx - 1)]
        next_pt = points[min(n - 1, idx + 1)]

        cos_lat = max(0.01, math.cos(math.radians(lat)))
        dx_mi = (next_pt[1] - prev_pt[1]) * MILES_PER_DEG_LAT * cos_lat
        dy_mi = (next_pt[0] - prev_pt[0]) * MILES_PER_DEG_LAT
        length = math.hypot(dx_mi, dy_mi)
        if length == 0.0:
            continue

        # Perpendicular unit vector in (east_miles, north_miles): (-dy, dx) / length.
        perp_east = -dy_mi / length
        perp_north = dx_mi / length

        dlat = (perp_north * offset_miles) / MILES_PER_DEG_LAT
        dlon = (perp_east * offset_miles) / (MILES_PER_DEG_LAT * cos_lat)

        expanded.append((lat + dlat, lon + dlon))
        expanded.append((lat - dlat, lon - dlon))

    return expanded


def _collect_cells_for_spacing(
    routes: Sequence[RawRoute],
    spacing_miles: float,
) -> list[tuple[float, float]]:
    """Densify all routes at spacing_miles, add ±15 mi offsets, snap to 0.1°, and dedupe."""
    unique_cells: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()

    for route in routes:
        dense = densify_points(route, spacing_miles=spacing_miles)
        with_offsets = perpendicular_offsets(dense, offset_miles=CORRIDOR_OFFSET_MILES)
        for lat, lon in with_offsets:
            cell = snap_cell(lat, lon)
            if cell not in seen:
                seen.add(cell)
                unique_cells.append(cell)

    return unique_cells


def build_corridor_cells(
    routes: Sequence[RawRoute],
    *,
    initial_spacing_miles: float = INITIAL_SPACING_MILES,
    max_cells: int = MAX_CORRIDOR_CELLS,
) -> list[tuple[float, float]]:
    """Build capped corridor grid cells (<= max_cells) by increasing spacing as needed."""
    spacing = float(initial_spacing_miles)
    cells = _collect_cells_for_spacing(routes, spacing)

    for _ in range(25):
        if len(cells) <= max_cells:
            break
        spacing *= 1.5
        cells = _collect_cells_for_spacing(routes, spacing)

    return cells[:max_cells]


def build_corridor_payload(
    routes: Sequence[RawRoute],
    departure_time: datetime,
    load_weight_lb: int,
) -> dict[str, Any]:
    """Build the 0-48h corridor heatmap payload for a cached trip plan."""
    departure_utc = (
        departure_time.replace(tzinfo=UTC)
        if departure_time.tzinfo is None
        else departure_time.astimezone(UTC)
    )

    cells = build_corridor_cells(routes)

    now_utc = datetime.now(UTC)
    end_utc = departure_utc + timedelta(hours=CORRIDOR_HOURS - 1)
    forecast_days = max(1, min(16, math.ceil((end_utc - now_utc).total_seconds() / 86_400.0) + 1))

    forecasts = get_hourly_forecasts(cells, forecast_days=forecast_days)

    points: list[dict[str, Any]] = []
    for cell_lat, cell_lon in cells:
        series = forecasts[(cell_lat, cell_lon)]
        risks: list[int] = []
        for hour_offset in range(CORRIDOR_HOURS):
            eta = departure_utc + timedelta(hours=hour_offset)
            sample = weather_at(series, eta)
            classification = classify_checkpoint(
                wind_mph=sample.wind_mph,
                rain_in_hr=sample.rain_in_hr,
                snow_in_hr=sample.snow_in_hr,
                load_lb=load_weight_lb,
            )
            risks.append(classification.score)

        points.append(
            {
                "lat": round(cell_lat, 3),
                "lon": round(cell_lon, 3),
                "risk": risks,
            }
        )

    return {
        "start_time": departure_utc.isoformat(),
        "hours": CORRIDOR_HOURS,
        "points": points,
    }
