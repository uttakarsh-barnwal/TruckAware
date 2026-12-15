"""End-to-end API tests for POST /api/plan-trip/."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from django.core.cache import cache
from django.test import Client

from trips.services import weather as weather_svc
from trips.services.routing import MAPBOX_DIRECTIONS_BASE, RawRoute
from trips.services.sampling import METERS_PER_MILE
from trips.services.weather import OPEN_METEO_URL

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
ORIGIN = {"label": "Chicago, IL", "lat": 41.8781, "lon": -87.6298}
DEST = {"label": "Indianapolis, IN", "lat": 39.7684, "lon": -86.1581}
DIRECTIONS_URL = f"{MAPBOX_DIRECTIONS_BASE}/-87.6298,41.8781;-86.1581,39.7684"


@pytest.fixture(autouse=True)
def _reset_env_and_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    cache.clear()
    monkeypatch.setenv("MAPBOX_TOKEN", "pk.test-token")
    monkeypatch.setenv("USE_MOCKS", "0")
    monkeypatch.setattr(weather_svc, "_sleep", lambda _s: None)


def _load_fixture(name: str) -> Any:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _mock_directions_three_routes() -> None:
    base = _load_fixture("mapbox_directions.json")
    toll = _load_fixture("mapbox_directions_exclude_toll.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("exclude") == "toll":
            return httpx.Response(200, json=toll)
        return httpx.Response(200, json=base)

    respx.get(DIRECTIONS_URL).mock(side_effect=handler)


def _mock_open_meteo_from_fixture() -> None:
    template = _load_fixture("open_meteo_forecast.json")[0]

    def handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        return httpx.Response(200, json=[template for _ in lats])

    respx.get(OPEN_METEO_URL).mock(side_effect=handler)


@pytest.mark.django_db
@respx.mock
def test_plan_trip_e2e_golden_shape_and_caching(client: Client) -> None:
    """POST /api/plan-trip/ returns exact contract shape and caches plan for 30 min."""
    _mock_directions_three_routes()
    _mock_open_meteo_from_fixture()
    golden = _load_fixture("plan_trip_golden.json")

    departure = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": ORIGIN,
                "destination": DEST,
                "departure_time": departure,
                "load_weight_lb": 42000,
                "sample_interval_miles": 25,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()

    assert sorted(body.keys()) == golden["top_level_keys"]
    assert sorted(body["recommendation"].keys()) == golden["recommendation_keys"]
    assert len(body["routes"]) == 3
    assert [r["rank"] for r in body["routes"]] == [1, 2, 3]
    assert sum(1 for r in body["routes"] if r["is_recommended"]) == 1

    for route in body["routes"]:
        assert sorted(route.keys()) == golden["route_keys"]
        assert route["geometry"]["type"] == "LineString"
        assert sorted(route["summary"].keys()) == golden["summary_keys"]
        assert sorted(route["summary"]["miles_by_level"].keys()) == golden["miles_by_level_keys"]
        assert len(route["checkpoints"]) >= 2
        for cp in route["checkpoints"]:
            assert sorted(cp.keys()) == golden["checkpoint_keys"]
            assert sorted(cp["weather"].keys()) == golden["weather_keys"]

    cached = cache.get(f"plan:{body['plan_id']}")
    assert cached is not None
    assert len(cached["raw_routes"]) == 3


@pytest.mark.django_db
@respx.mock
def test_plan_trip_warnings_for_fewer_than_3_routes_and_clamping(client: Client) -> None:
    """Emit warnings when fewer than 3 routes exist and when forecast is clamped."""
    base = _load_fixture("mapbox_directions.json")
    only_two = {"code": "Ok", "routes": base["routes"]}
    respx.get(DIRECTIONS_URL).mock(return_value=httpx.Response(200, json=only_two))
    _mock_open_meteo_from_fixture()

    # Departure 13 days ahead is valid (<= 14 days) but beyond the 3-day fixture -> clamped.
    departure = (datetime.now(UTC) + timedelta(days=13)).isoformat()
    resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": ORIGIN,
                "destination": DEST,
                "departure_time": departure,
                "load_weight_lb": 20000,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    warnings = resp.json()["warnings"]
    assert any("2 distinct route" in w for w in warnings)
    assert any("clamped" in w.lower() for w in warnings)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "overrides",
    [
        {"departure_time": "2026-12-14T18:00:00"},  # naive, no offset
        {"departure_time": (datetime.now(UTC) - timedelta(hours=2)).isoformat()},  # >1h past
        {"departure_time": (datetime.now(UTC) + timedelta(days=15)).isoformat()},  # >14d future
        {"load_weight_lb": -1},
        {"load_weight_lb": 150_001},
        {"sample_interval_miles": 15},
    ],
)
def test_plan_trip_validation_errors(client: Client, overrides: dict[str, Any]) -> None:
    """Invalid departure_time, load_weight_lb, or sample_interval_miles returns 400."""
    payload: dict[str, Any] = {
        "origin": ORIGIN,
        "destination": DEST,
        "departure_time": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "load_weight_lb": 40000,
        "sample_interval_miles": 25,
        **overrides,
    }
    resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(payload),
        content_type="application/json",
    )
    assert resp.status_code == 400


@pytest.mark.django_db
@respx.mock
def test_plan_trip_persistent_429_returns_503(client: Client) -> None:
    """Persistent Open-Meteo 429 + NWS failure returns HTTP 503 weather_rate_limited."""
    _mock_directions_three_routes()
    respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "45"},
            json={"error": True, "reason": "Rate limit exceeded"},
        )
    )
    respx.get(url__startswith="https://api.weather.gov/points/").mock(
        return_value=httpx.Response(503)
    )

    departure = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": ORIGIN,
                "destination": DEST,
                "departure_time": departure,
                "load_weight_lb": 40000,
                "sample_interval_miles": 25,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 503
    assert resp.json() == {"error": "weather_rate_limited", "retry_after_seconds": 45}


@pytest.mark.django_db
@respx.mock
def test_long_route_caps_checkpoints_at_60_and_snaps_to_025_grid(
    client: Client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Routes > 500 mi cap checkpoints at 60 with warning and snap to 0.25° grid."""
    long_routes = [
        RawRoute(
            label="Route A",
            coordinates=[(-122.0 + i * 0.4, 37.5) for i in range(60)],
            distance_m=1200.0 * METERS_PER_MILE,
            duration_s=18.0 * 3600.0,
            segment_distances_m=[],
            segment_durations_s=[],
        )
    ]
    monkeypatch.setattr("trips.views.get_routes", lambda _o, _d: long_routes)

    requested_lats: list[float] = []
    template = _load_fixture("open_meteo_forecast.json")[0]

    def weather_handler(request: httpx.Request) -> httpx.Response:
        lats = [float(x) for x in request.url.params["latitude"].split(",")]
        requested_lats.extend(lats)
        return httpx.Response(200, json=[template for _ in lats])

    respx.get(OPEN_METEO_URL).mock(side_effect=weather_handler)

    departure = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    resp = client.post(
        "/api/plan-trip/",
        data=json.dumps(
            {
                "origin": ORIGIN,
                "destination": DEST,
                "departure_time": departure,
                "load_weight_lb": 40000,
                "sample_interval_miles": 10,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["routes"][0]["checkpoints"]) <= 60
    assert any("60-checkpoint limit" in w for w in body["warnings"])
    assert len(requested_lats) > 0
    assert all((lat * 4).is_integer() for lat in requested_lats)
