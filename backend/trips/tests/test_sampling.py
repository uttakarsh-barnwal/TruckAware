"""Unit and fixture tests for trips.services.sampling."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from trips.services.routing import RawRoute, _parse_routes
from trips.services.sampling import (
    METERS_PER_MILE,
    cumulative_distance,
    densify_points,
    sample_checkpoints,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "mapbox_directions.json"


def _make_straight_route(total_miles: float, total_duration_s: float) -> RawRoute:
    """Create a 3-point straight-line eastbound route with annotation arrays."""
    half_m = (total_miles / 2.0) * METERS_PER_MILE
    half_s = total_duration_s / 2.0
    return RawRoute(
        label="Route A",
        coordinates=[(-90.0, 40.0), (-89.5, 40.0), (-89.0, 40.0)],
        distance_m=total_miles * METERS_PER_MILE,
        duration_s=total_duration_s,
        segment_distances_m=[half_m, half_m],
        segment_durations_s=[half_s, half_s],
    )


def test_sampling_module_has_no_django_imports() -> None:
    """Verify trips/services/sampling.py imports nothing from Django."""
    sampling_path = Path(__file__).resolve().parents[1] / "services" / "sampling.py"
    tree = ast.parse(sampling_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("django")
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert not node.module.startswith("django")


def test_cumulative_distance_haversine_fallback() -> None:
    """When annotations are absent, cumulative_distance falls back to haversine."""
    route = RawRoute(
        label="Route A",
        coordinates=[(-87.6298, 41.8781), (-87.6298, 42.0229)],  # ~10 miles north
        distance_m=16_093.44,
        duration_s=600.0,
        segment_distances_m=[],
        segment_durations_s=[],
    )
    cum_miles, cum_seconds = cumulative_distance(route)
    assert len(cum_miles) == 2
    assert cum_miles[0] == 0.0
    assert cum_miles[1] == pytest.approx(10.0, rel=0.02)
    assert cum_seconds == [0.0, pytest.approx(600.0)]


@pytest.mark.parametrize(
    ("total_miles", "interval", "expected_distances"),
    [
        # 50.5 miles with interval 25: regular 0, 25, 50 -> 50 is 0.5 <= 1.0 from dest -> drop 50.
        (50.5, 25.0, [0.0, 25.0, 50.5]),
        # 51.0 miles with interval 25: 50 is exactly 1.0 <= 1.0 from dest -> drop 50.
        (51.0, 25.0, [0.0, 25.0, 51.0]),
        # 51.1 miles with interval 25: 50 is 1.1 > 1.0 from dest -> keep 50.
        (51.1, 25.0, [0.0, 25.0, 50.0, 51.1]),
        # Short route shorter than interval (12 miles < 25).
        (12.0, 25.0, [0.0, 12.0]),
        # Very short route (< 1 mile) still preserves origin and destination.
        (0.6, 25.0, [0.0, 0.6]),
    ],
)
def test_interval_boundaries_and_short_routes(
    total_miles: float,
    interval: float,
    expected_distances: list[float],
) -> None:
    """Checkpoints obey interval spacing, 1-mile drop rule, and short route handling."""
    route = _make_straight_route(total_miles=total_miles, total_duration_s=3600.0)
    departure = datetime(2026, 12, 14, 10, 0, tzinfo=timezone(timedelta(hours=-6)))

    checkpoints = sample_checkpoints(route, interval_miles=interval, departure_time=departure)
    assert [cp.index for cp in checkpoints] == list(range(len(expected_distances)))
    assert [cp.distance_miles for cp in checkpoints] == pytest.approx(expected_distances)

    # ETAs must be UTC-aware, monotonic, and match departure + duration at destination.
    for cp in checkpoints:
        assert cp.eta.tzinfo == UTC
    for prev, curr in zip(checkpoints, checkpoints[1:], strict=False):
        assert curr.eta > prev.eta
    assert checkpoints[0].eta == departure.astimezone(UTC)
    assert checkpoints[-1].eta == departure.astimezone(UTC) + timedelta(seconds=3600.0)


def test_interpolated_points_lie_on_line() -> None:
    """Interpolated lat/lon points lie collinearly on the route segments."""
    route = _make_straight_route(total_miles=100.0, total_duration_s=5400.0)
    departure = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)

    checkpoints = sample_checkpoints(route, interval_miles=25.0, departure_time=departure)
    # Segment goes from (-90.0, 40.0) to (-89.5, 40.0) to (-89.0, 40.0)
    assert [cp.lon for cp in checkpoints] == pytest.approx([-90.0, -89.75, -89.5, -89.25, -89.0])
    assert all(cp.lat == pytest.approx(40.0) for cp in checkpoints)


@pytest.mark.parametrize("interval_miles", [10.0, 25.0, 50.0])
def test_real_fixture_route_all_intervals(interval_miles: float) -> None:
    """Sample real Mapbox Directions fixture at 10, 25, and 50 mile intervals."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    route = _parse_routes(payload)[0]
    departure = datetime(2026, 12, 14, 15, 30, tzinfo=UTC)

    checkpoints = sample_checkpoints(route, interval_miles=interval_miles, departure_time=departure)
    assert len(checkpoints) >= 2
    assert checkpoints[0].distance_miles == 0.0
    assert checkpoints[0].eta == departure
    assert checkpoints[-1].eta == departure + timedelta(seconds=route.duration_s)

    for prev, curr in zip(checkpoints, checkpoints[1:], strict=False):
        assert curr.distance_miles > prev.distance_miles
        assert curr.eta > prev.eta

    # Densify helper returns (lat, lon) points from origin to destination.
    dense = densify_points(route, spacing_miles=interval_miles)
    assert len(dense) >= len(checkpoints)
    assert dense[0] == (checkpoints[0].lat, checkpoints[0].lon)
    assert dense[-1] == pytest.approx((checkpoints[-1].lat, checkpoints[-1].lon))
