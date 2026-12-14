"""Tests for Mapbox Directions routing service."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from trips.services.routing import (
    MAPBOX_DIRECTIONS_BASE,
    RawRoute,
    are_routes_duplicate,
    get_routes,
)
from trips.services.upstream import UpstreamError

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
ORIGIN = {"label": "Chicago, IL", "lat": 41.8781, "lon": -87.6298}
DEST = {"label": "Indianapolis, IN", "lat": 39.7684, "lon": -86.1581}
DIRECTIONS_URL = f"{MAPBOX_DIRECTIONS_BASE}/-87.6298,41.8781;-86.1581,39.7684"


@pytest.fixture(autouse=True)
def _reset_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAPBOX_TOKEN", "pk.test-token")
    monkeypatch.setenv("USE_MOCKS", "0")


def _load_fixture(name: str) -> dict[str, object]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _make_synthetic_route(coords: list[tuple[float, float]]) -> RawRoute:
    return RawRoute(
        label="",
        coordinates=coords,
        distance_m=10_000.0,
        duration_s=600.0,
        segment_distances_m=[5_000.0, 5_000.0],
        segment_durations_s=[300.0, 300.0],
    )


@respx.mock
def test_get_routes_happy_path_three_routes() -> None:
    """When Mapbox returns 3 distinct routes initially, no fallback exclusions are called."""
    base = _load_fixture("mapbox_directions.json")
    toll = _load_fixture("mapbox_directions_exclude_toll.json")
    # Combine 2 distinct routes from base + 1 distinct route from toll fixture.
    three_routes_payload = {
        "code": "Ok",
        "routes": [base["routes"][0], base["routes"][1], toll["routes"][0]],  # type: ignore[index]
    }
    route = respx.get(DIRECTIONS_URL).mock(
        return_value=httpx.Response(200, json=three_routes_payload)
    )

    routes = get_routes(ORIGIN, DEST)
    assert len(routes) == 3
    assert [r.label for r in routes] == ["Route A", "Route B", "Route C"]
    assert all(r.distance_m > 0 and r.duration_s > 0 for r in routes)
    assert all(len(r.segment_distances_m) > 0 for r in routes)
    assert route.call_count == 1


@respx.mock
def test_get_routes_fewer_than_3_fallback_and_partial_return() -> None:
    """Fallback tries exclude=toll then exclude=motorway, returning <3 if still short."""
    base = _load_fixture("mapbox_directions.json")  # has 2 distinct routes
    only_first = {"code": "Ok", "routes": [base["routes"][0]]}  # type: ignore[index]

    calls: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        exclude = request.url.params.get("exclude")
        calls.append(exclude)
        if exclude is None:
            return httpx.Response(200, json=base)
        return httpx.Response(200, json=only_first)

    respx.get(DIRECTIONS_URL).mock(side_effect=handler)

    routes = get_routes(ORIGIN, DEST)
    assert calls == [None, "toll", "motorway"]
    assert len(routes) == 2
    assert [r.label for r in routes] == ["Route A", "Route B"]


@respx.mock
def test_get_routes_fallback_stops_at_3() -> None:
    """Fallback stops as soon as 3 distinct routes are collected."""
    base = _load_fixture("mapbox_directions.json")
    toll = _load_fixture("mapbox_directions_exclude_toll.json")

    calls: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        exclude = request.url.params.get("exclude")
        calls.append(exclude)
        if exclude is None:
            return httpx.Response(200, json=base)
        return httpx.Response(200, json=toll)

    respx.get(DIRECTIONS_URL).mock(side_effect=handler)

    routes = get_routes(ORIGIN, DEST)
    assert calls == [None, "toll"]
    assert len(routes) == 3
    assert [r.label for r in routes] == ["Route A", "Route B", "Route C"]


def test_are_routes_duplicate_threshold() -> None:
    """Routes with >90% points within 200 m are duplicates; diverged routes are distinct."""
    base_coords = [(-87.60 + i * 0.01, 41.80) for i in range(20)]
    # 0.0005 deg lat is ~55 m (< 200 m) -> 100% within 200 m -> duplicate.
    near_coords = [(-87.60 + i * 0.01, 41.8005) for i in range(20)]
    # Shift middle 4 points by 0.01 deg lat (~1.1 km > 200 m): 16/20 = 80% <= 90% -> distinct.
    diverged_coords = [
        (-87.60 + i * 0.01, 41.81 if 8 <= i <= 11 else 41.80)
        for i in range(20)
    ]

    r_base = _make_synthetic_route(base_coords)
    r_near = _make_synthetic_route(near_coords)
    r_div = _make_synthetic_route(diverged_coords)

    assert are_routes_duplicate(r_base, r_near) is True
    assert are_routes_duplicate(r_base, r_div) is False


@respx.mock
def test_get_routes_upstream_error_raises_typed_error() -> None:
    """Upstream 5xx retries once and raises UpstreamError."""
    route = respx.get(DIRECTIONS_URL).mock(
        return_value=httpx.Response(500, json={"message": "internal error"})
    )

    with pytest.raises(UpstreamError, match="Mapbox Directions"):
        get_routes(ORIGIN, DEST)
    assert route.call_count == 2


def test_get_routes_use_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """USE_MOCKS=1 loads saved Mapbox Directions fixtures without network."""
    monkeypatch.setenv("USE_MOCKS", "1")
    monkeypatch.delenv("MAPBOX_TOKEN", raising=False)

    routes = get_routes(ORIGIN, DEST)
    assert len(routes) == 3
    assert [r.label for r in routes] == ["Route A", "Route B", "Route C"]
