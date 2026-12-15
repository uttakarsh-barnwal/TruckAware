"""Tests for corridor grid generation and GET /api/plans/<plan_id>/corridor/."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from django.core.cache import cache
from django.test import Client

from trips.services.corridor import (
    MILES_PER_DEG_LAT,
    build_corridor_cells,
    perpendicular_offsets,
)
from trips.services.routing import MAPBOX_DIRECTIONS_BASE, RawRoute
from trips.services.sampling import METERS_PER_MILE
from trips.services.weather import OPEN_METEO_URL

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def _reset_env_and_cache(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if request.node.get_closest_marker("django_db") is not None:
        cache.clear()
    monkeypatch.setenv("MAPBOX_TOKEN", "pk.test-token")
    monkeypatch.setenv("USE_MOCKS", "0")


def _make_cross_country_routes() -> list[RawRoute]:
    """Create 3 synthetic ~2,800-mile routes across the US for cap & size testing."""
    routes: list[RawRoute] = []
    for idx, lat_offset in enumerate((0.0, 0.5, -0.5)):
        coords = [(-122.0 + i * 0.48, 37.5 + lat_offset) for i in range(100)]
        routes.append(
            RawRoute(
                label=f"Route {chr(65 + idx)}",
                coordinates=coords,
                distance_m=2800.0 * METERS_PER_MILE,
                duration_s=40.0 * 3600.0,
                segment_distances_m=[],
                segment_durations_s=[],
            )
        )
    return routes


def test_offset_geometry_perpendicular_15_miles() -> None:
    """Eastbound path offsets ±15 miles north/south; northbound offsets east/west."""
    eastbound = [(40.0, -90.0), (40.0, -89.0)]
    expanded = perpendicular_offsets(eastbound, offset_miles=15.0)
    # Each point produces center, +offset, -offset -> 6 points.
    assert len(expanded) == 6
    expected_dlat = 15.0 / MILES_PER_DEG_LAT
    assert expanded[1][0] == pytest.approx(40.0 + expected_dlat)
    assert expanded[1][1] == pytest.approx(-90.0)
    assert expanded[2][0] == pytest.approx(40.0 - expected_dlat)
    assert expanded[2][1] == pytest.approx(-90.0)


def test_corridor_cap_logic_cross_country() -> None:
    """Cross-country routes cap unique 0.1° corridor cells at <= 150."""
    routes = _make_cross_country_routes()
    cells = build_corridor_cells(routes)
    assert 0 < len(cells) <= 150
    assert len(cells) == len(set(cells))


@pytest.mark.django_db
@respx.mock
def test_corridor_hour_indexing_and_compact_payload_under_100kb(client: Client) -> None:
    """Corridor returns 49 hourly risk values indexed from departure_time and < 100 KB."""
    routes = _make_cross_country_routes()
    start = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    times = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(49)]
    winds = [10.0] * 49
    winds[0] = 28.0   # moderate -> score 1 at hour 0
    winds[48] = 58.0  # no_travel -> score 4 at hour 48

    template: dict[str, Any] = {
        "hourly": {
            "time": times,
            "wind_speed_10m": winds,
            "rain": [0.0] * 49,
            "showers": [0.0] * 49,
            "snowfall": [0.0] * 49,
        }
    }

    def weather_handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        return httpx.Response(200, json=[template for _ in lats])

    respx.get(OPEN_METEO_URL).mock(side_effect=weather_handler)

    plan_id = "cross-country-test"
    cache.set(
        f"plan:{plan_id}",
        {
            "inputs": {
                "departure_time": start.isoformat(),
                "load_weight_lb": 40000,
            },
            "raw_routes": routes,
        },
        timeout=1800,
    )

    resp = client.get(
        f"/api/plans/{plan_id}/corridor/",
        HTTP_ACCEPT_ENCODING="gzip",
    )
    assert resp.status_code == 200
    assert len(resp.content) < 100 * 1024

    raw_bytes = (
        gzip.decompress(resp.content)
        if resp.get("Content-Encoding") == "gzip"
        else resp.content
    )
    assert len(raw_bytes) < 100 * 1024
    # No whitespace in compact JSON.
    assert b": " not in raw_bytes
    assert b", " not in raw_bytes

    data = json.loads(raw_bytes)
    assert data["start_time"] == start.isoformat()
    assert data["hours"] == 49
    assert 0 < len(data["points"]) <= 150
    first_pt = data["points"][0]
    assert len(first_pt["risk"]) == 49
    assert first_pt["risk"][0] == 1
    assert first_pt["risk"][48] == 4


@pytest.mark.django_db
def test_corridor_expired_plan_returns_404(client: Client) -> None:
    """Missing or expired plan_id returns 404 Not Found."""
    resp = client.get("/api/plans/nonexistent-plan/corridor/")
    assert resp.status_code == 404


@pytest.mark.django_db
@respx.mock
def test_plan_trip_then_corridor_integration(client: Client) -> None:
    """Plan created by POST /api/plan-trip/ can be queried at GET /api/plans/<id>/corridor/."""
    base = json.loads((FIXTURES_DIR / "mapbox_directions.json").read_text(encoding="utf-8"))
    toll = json.loads(
        (FIXTURES_DIR / "mapbox_directions_exclude_toll.json").read_text(encoding="utf-8")
    )
    weather_template = json.loads(
        (FIXTURES_DIR / "open_meteo_forecast.json").read_text(encoding="utf-8")
    )[0]

    directions_url = f"{MAPBOX_DIRECTIONS_BASE}/-87.6298,41.8781;-86.1581,39.7684"

    def dir_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("exclude") == "toll":
            return httpx.Response(200, json=toll)
        return httpx.Response(200, json=base)

    def weather_handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        return httpx.Response(200, json=[weather_template for _ in lats])

    respx.get(directions_url).mock(side_effect=dir_handler)
    respx.get(OPEN_METEO_URL).mock(side_effect=weather_handler)

    departure = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    plan_resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": {"label": "Chicago, IL", "lat": 41.8781, "lon": -87.6298},
                "destination": {"label": "Indianapolis, IN", "lat": 39.7684, "lon": -86.1581},
                "departure_time": departure,
                "load_weight_lb": 35000,
                "sample_interval_miles": 25,
            }
        ),
        content_type="application/json",
    )
    assert plan_resp.status_code == 200
    plan_id = plan_resp.json()["plan_id"]

    corridor_resp = client.get(f"/api/plans/{plan_id}/corridor/")
    assert corridor_resp.status_code == 200
    corridor_data = json.loads(corridor_resp.content)
    assert corridor_data["hours"] == 49
    assert len(corridor_data["points"]) > 0


@pytest.mark.django_db
@respx.mock
def test_corridor_reuses_plan_weather_cache_without_refetching_cells(client: Client) -> None:
    """Corridor endpoint never refetches cells that plan-trip already cached."""
    base = json.loads((FIXTURES_DIR / "mapbox_directions.json").read_text(encoding="utf-8"))
    directions_url = f"{MAPBOX_DIRECTIONS_BASE}/-87.6298,41.8781;-86.1581,39.7684"
    respx.get(directions_url).mock(
        return_value=httpx.Response(200, json={"code": "Ok", "routes": [base["routes"][0]]})
    )

    weather_template = json.loads(
        (FIXTURES_DIR / "open_meteo_forecast.json").read_text(encoding="utf-8")
    )[0]

    plan_cells: set[tuple[str, str]] = set()
    corridor_cells: set[tuple[str, str]] = set()
    phase = "plan"

    def weather_handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        lons = request.url.params["longitude"].split(",")
        target = plan_cells if phase == "plan" else corridor_cells
        target.update(zip(lats, lons, strict=True))
        return httpx.Response(200, json=[weather_template for _ in lats])

    respx.get(OPEN_METEO_URL).mock(side_effect=weather_handler)

    departure = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    plan_resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": {"label": "Chicago, IL", "lat": 41.8781, "lon": -87.6298},
                "destination": {"label": "Indianapolis, IN", "lat": 39.7684, "lon": -86.1581},
                "departure_time": departure,
                "load_weight_lb": 35000,
                "sample_interval_miles": 25,
            }
        ),
        content_type="application/json",
    )
    assert plan_resp.status_code == 200
    assert len(plan_cells) > 0

    phase = "corridor"
    corridor_resp = client.get(f"/api/plans/{plan_resp.json()['plan_id']}/corridor/")
    assert corridor_resp.status_code == 200
    # None of the cells already fetched during plan-trip should be refetched for corridor.
    assert plan_cells.isdisjoint(corridor_cells)
