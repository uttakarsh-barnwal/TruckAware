"""Tests for Mapbox Geocoding service and GET /api/geocode/ endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from django.core.cache import cache
from django.test import Client

from trips.services.geocoding import MAPBOX_GEOCODE_URL

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "mapbox_geocode.json"


@pytest.fixture(autouse=True)
def _clear_cache_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reset cache and Mapbox/mock env vars for each test."""
    cache.clear()
    monkeypatch.setenv("MAPBOX_TOKEN", "pk.test-token")
    monkeypatch.setenv("USE_MOCKS", "0")


def _load_geocode_fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.django_db
@respx.mock
def test_geocode_happy_path_and_caching(client: Client) -> None:
    """GET /api/geocode/?q=Chicago returns normalized results and caches for 24h."""
    route = respx.get(MAPBOX_GEOCODE_URL).mock(
        return_value=httpx.Response(200, json=_load_geocode_fixture())
    )

    resp = client.get("/api/geocode/", {"q": "Chicago"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 5
    assert data[0] == {
        "label": "Chicago, Illinois, United States",
        "lat": pytest.approx(41.881953),
        "lon": pytest.approx(-87.632362),
    }
    assert route.call_count == 1

    # Case-insensitive / whitespace-trimmed hit should come from cache.
    resp2 = client.get("/api/geocode/", {"q": "  chicago "})
    assert resp2.status_code == 200
    assert resp2.json() == data
    assert route.call_count == 1


@pytest.mark.django_db
@pytest.mark.parametrize("query_params", [{}, {"q": ""}, {"q": "ch"}, {"q": "  a "}])
def test_geocode_bad_input_returns_400(client: Client, query_params: dict[str, str]) -> None:
    """Queries shorter than 3 characters or missing q return 400 Bad Request."""
    resp = client.get("/api/geocode/", query_params)
    assert resp.status_code == 400


@pytest.mark.django_db
@respx.mock
def test_geocode_retries_once_on_5xx_then_succeeds(client: Client) -> None:
    """A single 5xx response is retried once and succeeds if the retry returns 200."""
    route = respx.get(MAPBOX_GEOCODE_URL).mock(
        side_effect=[
            httpx.Response(503, json={"message": "busy"}),
            httpx.Response(200, json=_load_geocode_fixture()),
        ]
    )

    resp = client.get("/api/geocode/", {"q": "Chicago"})
    assert resp.status_code == 200
    assert len(resp.json()) == 5
    assert route.call_count == 2


@pytest.mark.django_db
@respx.mock
def test_geocode_upstream_5xx_maps_to_502(client: Client) -> None:
    """Repeated upstream 5xx errors return 502 Bad Gateway with a detail message."""
    route = respx.get(MAPBOX_GEOCODE_URL).mock(
        return_value=httpx.Response(502, json={"message": "bad gateway"})
    )

    resp = client.get("/api/geocode/", {"q": "Chicago"})
    assert resp.status_code == 502
    assert "Mapbox Geocoding" in resp.json()["detail"]
    assert route.call_count == 2


@pytest.mark.django_db
@respx.mock
def test_geocode_timeout_maps_to_502(client: Client) -> None:
    """Repeated upstream timeouts retry once and return 502 Bad Gateway."""
    route = respx.get(MAPBOX_GEOCODE_URL).mock(
        side_effect=httpx.ReadTimeout("timed out")
    )

    resp = client.get("/api/geocode/", {"q": "Chicago"})
    assert resp.status_code == 502
    assert "timed out" in resp.json()["detail"]
    assert route.call_count == 2


@pytest.mark.django_db
def test_geocode_use_mocks_serves_fixture(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    """USE_MOCKS=1 returns saved fixture data without external HTTP calls."""
    monkeypatch.setenv("USE_MOCKS", "1")
    monkeypatch.delenv("MAPBOX_TOKEN", raising=False)

    resp = client.get("/api/geocode/", {"q": "Chicago"})
    assert resp.status_code == 200
    assert len(resp.json()) == 5
