"""Pure route distance accumulation, checkpoint sampling, and ETA interpolation.

This module contains no I/O and no Django imports.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

METERS_PER_MILE = 1609.344
EARTH_RADIUS_M = 6_371_000.0
DESTINATION_DROP_THRESHOLD_MILES = 1.0


class RouteLike(Protocol):
    """Structural protocol for a route accepted by sampling functions."""

    coordinates: Sequence[tuple[float, float]]
    distance_m: float
    duration_s: float
    segment_distances_m: Sequence[float]
    segment_durations_s: Sequence[float]


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """Sampled checkpoint along a route with interpolated location and ETA."""

    index: int
    lat: float
    lon: float
    distance_miles: float
    eta: datetime


def _haversine_m(pt_a: tuple[float, float], pt_b: tuple[float, float]) -> float:
    """Compute great-circle distance in meters between two (lon, lat) points."""
    lon1, lat1 = math.radians(pt_a[0]), math.radians(pt_a[1])
    lon2, lat2 = math.radians(pt_b[0]), math.radians(pt_b[1])

    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2.0) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _get_field(route: Any, name: str, default: Any = None) -> Any:
    """Read an attribute or mapping key from a route object."""
    if isinstance(route, dict):
        return route.get(name, default)
    return getattr(route, name, default)


def cumulative_distance(route: RouteLike | dict[str, Any]) -> tuple[list[float], list[float]]:
    """Return cumulative (miles, seconds) lists aligned to route coordinates.

    Uses Mapbox annotation arrays when available and matching coordinate count;
    otherwise falls back to haversine distances and distance-proportional durations.
    """
    coords: Sequence[tuple[float, float]] = _get_field(route, "coordinates", ())
    n = len(coords)
    if n == 0:
        return [], []
    if n == 1:
        return [0.0], [0.0]

    seg_dists_m: Sequence[float] = _get_field(route, "segment_distances_m", ()) or ()
    seg_durs_s: Sequence[float] = _get_field(route, "segment_durations_s", ()) or ()
    total_duration_s = float(_get_field(route, "duration_s", 0.0) or 0.0)

    if len(seg_dists_m) == n - 1:
        dists_m = [max(0.0, float(d)) for d in seg_dists_m]
    else:
        dists_m = [_haversine_m(coords[i], coords[i + 1]) for i in range(n - 1)]

    total_dist_m = sum(dists_m)

    if len(seg_durs_s) == n - 1:
        durs_s = [max(0.0, float(t)) for t in seg_durs_s]
        raw_dur_sum = sum(durs_s)
        if total_duration_s > 0.0 and raw_dur_sum > 0.0:
            scale = total_duration_s / raw_dur_sum
            durs_s = [t * scale for t in durs_s]
    elif total_dist_m > 0.0 and total_duration_s > 0.0:
        durs_s = [d / total_dist_m * total_duration_s for d in dists_m]
    else:
        durs_s = [0.0] * (n - 1)

    cum_miles = [0.0]
    cum_seconds = [0.0]
    acc_m = 0.0
    acc_s = 0.0
    for d_m, t_s in zip(dists_m, durs_s, strict=True):
        acc_m += d_m
        acc_s += t_s
        cum_miles.append(acc_m / METERS_PER_MILE)
        cum_seconds.append(acc_s)

    return cum_miles, cum_seconds


def _interpolate_at_distance(
    coords: Sequence[tuple[float, float]],
    cum_miles: Sequence[float],
    cum_seconds: Sequence[float],
    target_miles: float,
) -> tuple[float, float, float]:
    """Interpolate (lat, lon, elapsed_seconds) at target_miles along the route."""
    if target_miles <= 0.0 or len(coords) == 1:
        lon0, lat0 = coords[0]
        return float(lat0), float(lon0), float(cum_seconds[0])

    total_miles = cum_miles[-1]
    if target_miles >= total_miles:
        lon_end, lat_end = coords[-1]
        return float(lat_end), float(lon_end), float(cum_seconds[-1])

    # Find segment [idx, idx + 1] containing target_miles.
    idx = bisect_right(cum_miles, target_miles) - 1
    idx = max(0, min(idx, len(coords) - 2))

    seg_start = cum_miles[idx]
    seg_end = cum_miles[idx + 1]
    span = seg_end - seg_start
    t = 0.0 if span <= 0.0 else (target_miles - seg_start) / span

    lon_a, lat_a = coords[idx]
    lon_b, lat_b = coords[idx + 1]
    lon = lon_a + t * (lon_b - lon_a)
    lat = lat_a + t * (lat_b - lat_a)
    elapsed_s = cum_seconds[idx] + t * (cum_seconds[idx + 1] - cum_seconds[idx])
    return float(lat), float(lon), float(elapsed_s)


def _to_utc(dt: datetime) -> datetime:
    """Normalize a datetime to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def sample_checkpoints(
    route: RouteLike | dict[str, Any],
    interval_miles: float,
    departure_time: datetime,
) -> list[Checkpoint]:
    """Sample checkpoints every interval_miles along route, always ending at destination.

    If the final regular checkpoint (excluding origin) is within 1 mile of the
    destination, it is dropped in favour of the destination.
    """
    if interval_miles <= 0:
        raise ValueError("interval_miles must be positive.")

    coords: Sequence[tuple[float, float]] = _get_field(route, "coordinates", ())
    if not coords:
        return []

    cum_miles, cum_seconds = cumulative_distance(route)
    total_miles = cum_miles[-1]
    departure_utc = _to_utc(departure_time)

    distances: list[float] = [0.0]
    next_dist = float(interval_miles)
    while next_dist < total_miles:
        distances.append(next_dist)
        next_dist += float(interval_miles)

    if (
        len(distances) > 1
        and (total_miles - distances[-1]) <= DESTINATION_DROP_THRESHOLD_MILES + 1e-9
    ):
        distances.pop()

    if total_miles > 0.0:
        distances.append(total_miles)

    checkpoints: list[Checkpoint] = []
    for index, dist in enumerate(distances):
        lat, lon, elapsed_s = _interpolate_at_distance(coords, cum_miles, cum_seconds, dist)
        checkpoints.append(
            Checkpoint(
                index=index,
                lat=lat,
                lon=lon,
                distance_miles=dist,
                eta=departure_utc + timedelta(seconds=elapsed_s),
            )
        )
    return checkpoints


def densify_points(
    route: RouteLike | dict[str, Any],
    spacing_miles: float,
) -> list[tuple[float, float]]:
    """Sample (lat, lon) points along a route at roughly spacing_miles intervals."""
    if spacing_miles <= 0:
        raise ValueError("spacing_miles must be positive.")

    coords: Sequence[tuple[float, float]] = _get_field(route, "coordinates", ())
    if not coords:
        return []

    cum_miles, cum_seconds = cumulative_distance(route)
    total_miles = cum_miles[-1]

    distances: list[float] = [0.0]
    next_dist = float(spacing_miles)
    while next_dist < total_miles:
        distances.append(next_dist)
        next_dist += float(spacing_miles)
    if total_miles > 0.0:
        distances.append(total_miles)

    points: list[tuple[float, float]] = []
    for dist in distances:
        lat, lon, _ = _interpolate_at_distance(coords, cum_miles, cum_seconds, dist)
        points.append((lat, lon))
    return points
