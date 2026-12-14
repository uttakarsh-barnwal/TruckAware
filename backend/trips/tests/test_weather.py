"""Tests for Open-Meteo weather service."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from django.core.cache import cache

from trips.services.upstream import UpstreamError
from trips.services.weather import (
    OPEN_METEO_URL,
    HourlySeries,
    get_hourly_forecasts,
    snap_cell,
    weather_at,
)

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "open_meteo_forecast.json"


@pytest.fixture(autouse=True)
def _reset_cache_and_mocks(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if request.node.get_closest_marker("django_db") is not None:
        cache.clear()
    monkeypatch.setenv("USE_MOCKS", "0")


def _load_weather_fixture() -> list[dict[str, object]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.django_db
@respx.mock
def test_cell_snapping_dedupe_and_caching() -> None:
    """Nearby points snap to the same 0.1 deg cell, dedupe, and cache for 30 minutes."""
    assert snap_cell(41.881, -87.632) == (41.9, -87.6)
    assert snap_cell(41.860, -87.649) == (41.9, -87.6)

    fixture = _load_weather_fixture()
    route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(200, json=fixture[0])
    )

    forecasts = get_hourly_forecasts([(41.881, -87.632), (41.860, -87.649)], forecast_days=3)
    assert list(forecasts.keys()) == [(41.9, -87.6)]
    assert route.call_count == 1

    # Verify units and query params sent to Open-Meteo.
    params = route.calls[0].request.url.params
    assert params["wind_speed_unit"] == "mph"
    assert params["precipitation_unit"] == "inch"
    assert params["timezone"] == "UTC"
    assert params["past_days"] == "1"
    assert params["forecast_days"] == "3"
    assert params["hourly"] == "wind_speed_10m,rain,showers,snowfall"

    # Second call for same cell uses DatabaseCache.
    forecasts2 = get_hourly_forecasts([(41.878, -87.629)], forecast_days=3)
    assert list(forecasts2.keys()) == [(41.9, -87.6)]
    assert route.call_count == 1


@pytest.mark.django_db
@respx.mock
def test_chunking_batches_of_50() -> None:
    """More than 50 unique cells are split into chunks of 50 and merged."""
    template = _load_weather_fixture()[0]
    points = [(40.0 + i * 0.1, -88.0) for i in range(55)]

    chunk_sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        lats = request.url.params["latitude"].split(",")
        chunk_sizes.append(len(lats))
        return httpx.Response(200, json=[template for _ in lats])

    respx.get(OPEN_METEO_URL).mock(side_effect=handler)

    forecasts = get_hourly_forecasts(points, forecast_days=2)
    assert sorted(chunk_sizes) == [5, 50]
    assert len(forecasts) == 55


def test_weather_at_nearest_hour_and_clamping() -> None:
    """weather_at selects nearest hour around :30 boundary and clamps out-of-range ETAs."""
    base = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    series = HourlySeries(
        hours=[base, base + timedelta(hours=1), base + timedelta(hours=2)],
        wind_mph=[10.0, 20.0, 30.0],
        rain_in_hr=[0.1, 0.2, 0.3],
        snow_in_hr=[0.0, 0.5, 1.0],
    )

    before_half = weather_at(series, base + timedelta(minutes=29, seconds=59))
    assert before_half.forecast_hour_utc == base
    assert before_half.wind_mph == 10.0
    assert before_half.clamped is False

    at_half = weather_at(series, base + timedelta(minutes=30))
    assert at_half.forecast_hour_utc == base + timedelta(hours=1)
    assert at_half.wind_mph == 20.0
    assert at_half.clamped is False

    after_half = weather_at(series, base + timedelta(minutes=30, seconds=1))
    assert after_half.forecast_hour_utc == base + timedelta(hours=1)
    assert after_half.clamped is False

    beyond = weather_at(series, base + timedelta(hours=5))
    assert beyond.forecast_hour_utc == base + timedelta(hours=2)
    assert beyond.wind_mph == 30.0
    assert beyond.clamped is True

    before_start = weather_at(series, base - timedelta(hours=2))
    assert before_start.forecast_hour_utc == base
    assert before_start.clamped is True


@pytest.mark.django_db
@respx.mock
def test_rain_combines_rain_and_showers() -> None:
    """Rain is computed as rain + showers from Open-Meteo hourly arrays."""
    payload = {
        "hourly": {
            "time": ["2026-12-14T12:00"],
            "wind_speed_10m": [18.5],
            "rain": [0.15],
            "showers": [0.10],
            "snowfall": [0.25],
        }
    }
    respx.get(OPEN_METEO_URL).mock(return_value=httpx.Response(200, json=payload))

    forecasts = get_hourly_forecasts([(41.9, -87.6)])
    sample = weather_at(forecasts[(41.9, -87.6)], datetime(2026, 12, 14, 12, 0, tzinfo=UTC))
    assert sample.wind_mph == pytest.approx(18.5)
    assert sample.rain_in_hr == pytest.approx(0.25)
    assert sample.snow_in_hr == pytest.approx(0.25)


@pytest.mark.django_db
@respx.mock
def test_weather_upstream_error_raises() -> None:
    """Open-Meteo 5xx retries once and raises UpstreamError."""
    route = respx.get(OPEN_METEO_URL).mock(return_value=httpx.Response(503))
    with pytest.raises(UpstreamError, match="Open-Meteo"):
        get_hourly_forecasts([(41.9, -87.6)])
    assert route.call_count == 2


@pytest.mark.django_db
def test_weather_use_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """USE_MOCKS=1 serves saved Open-Meteo fixture without network calls."""
    monkeypatch.setenv("USE_MOCKS", "1")
    forecasts = get_hourly_forecasts([(41.9, -87.6), (39.8, -86.2)])
    assert len(forecasts) == 2
    assert len(forecasts[(41.9, -87.6)].hours) > 24
