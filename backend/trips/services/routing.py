"""Mapbox Directions routing client with fallback exclusions and deduplication."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.conf import settings

from trips.services.upstream import (
    UpstreamError,
    get_json_with_retry,
    load_fixture,
    use_mocks,
)

MAPBOX_DIRECTIONS_BASE = "https://api.mapbox.com/directions/v5/mapbox/driving"
ROUTE_LABELS = ("Route A", "Route B", "Route C")
DEDUPE_DISTANCE_M = 200.0
DEDUPE_OVERLAP_RATIO = 0.90
MAX_SAMPLE_POINTS = 80
EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True, slots=True)
class RawRoute:
    """Normalized route returned by Mapbox Directions."""

    label: str
    coordinates: list[tuple[float, float]]
    distance_m: float
    duration_s: float
    segment_distances_m: list[float]
    segment_durations_s: list[float]


def _get_mapbox_token() -> str:
    """Return configured MAPBOX_TOKEN or raise UpstreamError."""
    token = os.environ.get("MAPBOX_TOKEN") or getattr(settings, "MAPBOX_TOKEN", "")
    if not token:
        raise UpstreamError("MAPBOX_TOKEN is not configured.")
    return str(token)


def _extract_lat_lon(point: Any) -> tuple[float, float]:
    """Extract (lat, lon) from a mapping or object."""
    if isinstance(point, Mapping):
        return float(point["lat"]), float(point["lon"])
    return float(point.lat), float(point.lon)


def _sample_coordinates(
    coords: Sequence[tuple[float, float]],
    max_points: int = MAX_SAMPLE_POINTS,
) -> list[tuple[float, float]]:
    """Return evenly spaced coordinates up to max_points."""
    n = len(coords)
    if n <= max_points:
        return list(coords)
    step = (n - 1) / (max_points - 1)
    return [coords[round(i * step)] for i in range(max_points)]


def _point_to_segment_distance_m(
    pt: tuple[float, float],
    seg_a: tuple[float, float],
    seg_b: tuple[float, float],
) -> float:
    """Approximate minimum distance in meters from pt to segment [seg_a, seg_b]."""
    lon_p, lat_p = pt
    lon_a, lat_a = seg_a
    lon_b, lat_b = seg_b

    cos_lat = math.cos(math.radians(lat_p))
    m_per_deg_lat = math.radians(1.0) * EARTH_RADIUS_M
    m_per_deg_lon = m_per_deg_lat * cos_lat

    ax = (lon_a - lon_p) * m_per_deg_lon
    ay = (lat_a - lat_p) * m_per_deg_lat
    bx = (lon_b - lon_p) * m_per_deg_lon
    by = (lat_b - lat_p) * m_per_deg_lat

    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(ax, ay)

    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(proj_x, proj_y)


def _min_distance_to_route_m(
    pt: tuple[float, float],
    route_coords: Sequence[tuple[float, float]],
) -> float:
    """Compute minimum distance in meters from pt to any segment of route_coords."""
    if len(route_coords) == 1:
        return _point_to_segment_distance_m(pt, route_coords[0], route_coords[0])
    return min(
        _point_to_segment_distance_m(pt, route_coords[i], route_coords[i + 1])
        for i in range(len(route_coords) - 1)
    )


def _fraction_within_threshold(
    source_coords: Sequence[tuple[float, float]],
    target_coords: Sequence[tuple[float, float]],
) -> float:
    """Return fraction of sampled points in source_coords within DEDUPE_DISTANCE_M of target."""
    sampled = _sample_coordinates(source_coords)
    if not sampled or not target_coords:
        return 0.0
    within = sum(
        1 for pt in sampled if _min_distance_to_route_m(pt, target_coords) <= DEDUPE_DISTANCE_M
    )
    return within / len(sampled)


def are_routes_duplicate(route_a: RawRoute, route_b: RawRoute) -> bool:
    """Return True if >90% of sampled points of either route lie within 200 m of the other."""
    return (
        _fraction_within_threshold(route_a.coordinates, route_b.coordinates) > DEDUPE_OVERLAP_RATIO
        or _fraction_within_threshold(route_b.coordinates, route_a.coordinates)
        > DEDUPE_OVERLAP_RATIO
    )


def _parse_routes(payload: dict[str, Any]) -> list[RawRoute]:
    """Parse Mapbox Directions JSON into RawRoute objects."""
    code = payload.get("code")
    if code != "Ok":
        message = payload.get("message") or f"Mapbox Directions error: {code}"
        raise UpstreamError(str(message))

    raw_routes = payload.get("routes")
    if not isinstance(raw_routes, list):
        raise UpstreamError("Mapbox Directions returned unexpected response structure.")

    parsed: list[RawRoute] = []
    for item in raw_routes:
        if not isinstance(item, dict):
            continue
        geometry = item.get("geometry") or {}
        raw_coords = geometry.get("coordinates")
        if not isinstance(raw_coords, list) or len(raw_coords) < 2:
            continue

        coords: list[tuple[float, float]] = [(float(c[0]), float(c[1])) for c in raw_coords]
        seg_distances: list[float] = []
        seg_durations: list[float] = []
        for leg in item.get("legs") or []:
            annotation = leg.get("annotation") or {}
            seg_distances.extend(float(d) for d in (annotation.get("distance") or []))
            seg_durations.extend(float(t) for t in (annotation.get("duration") or []))

        parsed.append(
            RawRoute(
                label="",
                coordinates=coords,
                distance_m=float(item["distance"]),
                duration_s=float(item["duration"]),
                segment_distances_m=seg_distances,
                segment_durations_s=seg_durations,
            )
        )
    return parsed


def _fetch_directions(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    *,
    exclude: str | None = None,
) -> list[RawRoute]:
    """Fetch routes from Mapbox Directions (or fixture when USE_MOCKS=1)."""
    if use_mocks():
        fixture_name = (
            "mapbox_directions_exclude_toll.json"
            if exclude == "toll"
            else "mapbox_directions.json"
        )
        return _parse_routes(load_fixture(fixture_name))

    token = _get_mapbox_token()
    url = f"{MAPBOX_DIRECTIONS_BASE}/{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
    params: dict[str, Any] = {
        "alternatives": "true",
        "geometries": "geojson",
        "overview": "full",
        "annotations": "distance,duration",
        "access_token": token,
    }
    if exclude:
        params["exclude"] = exclude

    payload = get_json_with_retry(
        url,
        params=params,
        provider_name="Mapbox Directions",
    )
    return _parse_routes(payload)


def get_routes(origin: Any, destination: Any) -> list[RawRoute]:
    """Return up to 3 distinct driving routes between origin and destination."""
    origin_lat, origin_lon = _extract_lat_lon(origin)
    dest_lat, dest_lon = _extract_lat_lon(destination)

    distinct: list[RawRoute] = []

    def _merge(candidates: list[RawRoute]) -> None:
        for candidate in candidates:
            if len(distinct) >= 3:
                break
            if any(are_routes_duplicate(existing, candidate) for existing in distinct):
                continue
            distinct.append(candidate)

    _merge(_fetch_directions(origin_lat, origin_lon, dest_lat, dest_lon))

    for exclude in ("toll", "motorway"):
        if len(distinct) >= 3:
            break
        _merge(_fetch_directions(origin_lat, origin_lon, dest_lat, dest_lon, exclude=exclude))

    return [
        RawRoute(
            label=ROUTE_LABELS[idx],
            coordinates=route.coordinates,
            distance_m=route.distance_m,
            duration_s=route.duration_s,
            segment_distances_m=route.segment_distances_m,
            segment_durations_s=route.segment_durations_s,
        )
        for idx, route in enumerate(distinct[:3])
    ]
