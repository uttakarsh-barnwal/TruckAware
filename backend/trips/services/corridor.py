"""Corridor grid generation and 0-48h weather risk heatmap builder."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from trips.services.risk import classify_checkpoint
from trips.services.routing import RawRoute
from trips.services.sampling import METERS_PER_MILE, densify_points
from trips.services.weather import compute_date_range, get_hourly_forecasts, snap_cell, weather_at

INITIAL_SPACING_MILES = 10.0
CORRIDOR_OFFSET_MILES = 15.0
MAX_CORRIDOR_CELLS = 150
CORRIDOR_HOURS = 49
MILES_PER_DEG_LAT = 69.0934
LONG_ROUTE_THRESHOLD_MILES = 500.0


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
    *,
    grid_step: float = 0.1,
) -> list[tuple[float, float]]:
    """Densify all routes at spacing_miles, add ±15 mi offsets, snap to grid, and dedupe."""
    unique_cells: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()

    for route in routes:
        dense = densify_points(route, spacing_miles=spacing_miles)
        with_offsets = perpendicular_offsets(dense, offset_miles=CORRIDOR_OFFSET_MILES)
        for lat, lon in with_offsets:
            cell = snap_cell(lat, lon, grid_step=grid_step)
            if cell not in seen:
                seen.add(cell)
                unique_cells.append(cell)

    return unique_cells


def build_corridor_cells(
    routes: Sequence[RawRoute],
    *,
    initial_spacing_miles: float = INITIAL_SPACING_MILES,
    max_cells: int = MAX_CORRIDOR_CELLS,
    grid_step: float = 0.1,
) -> list[tuple[float, float]]:
    """Build capped corridor grid cells (<= max_cells) by increasing spacing as needed."""
    spacing = float(initial_spacing_miles)
    cells = _collect_cells_for_spacing(routes, spacing, grid_step=grid_step)

    for _ in range(25):
        if len(cells) <= max_cells:
            break
        spacing *= 1.5
        cells = _collect_cells_for_spacing(routes, spacing, grid_step=grid_step)

    return cells[:max_cells]


def build_corridor_payload(
    routes: Sequence[RawRoute],
    departure_time: datetime,
    load_weight_lb: int,
    *,
    grid_step: float | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Build the 0-48h corridor heatmap payload for a cached trip plan."""
    departure_utc = (
        departure_time.replace(tzinfo=UTC)
        if departure_time.tzinfo is None
        else departure_time.astimezone(UTC)
    )

    if grid_step is None:
        max_miles = max((r.distance_m / METERS_PER_MILE for r in routes), default=0.0)
        grid_step = 0.25 if max_miles > LONG_ROUTE_THRESHOLD_MILES else 0.1

    if start_date is None or end_date is None:
        default_start, default_end = compute_date_range(departure_utc)
        start_date = start_date or default_start
        end_date = end_date or default_end

    cells = build_corridor_cells(routes, grid_step=grid_step)
    forecasts = get_hourly_forecasts(
        cells,
        start_date=start_date,
        end_date=end_date,
        grid_step=grid_step,
    )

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
