"""Tests for Open-Meteo weather service, rate limiting, and log hygiene."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from django.core.cache import cache

from trips.services import weather as weather_svc
from trips.services.upstream import UpstreamError, WeatherRateLimitError
from trips.services.weather import (
    OPEN_METEO_URL,
    HourlySeries,
    compute_date_range,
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
    monkeypatch.setattr(weather_svc, "_sleep", lambda _s: None)


def _load_weather_fixture() -> list[dict[str, object]]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_httpx_and_httpcore_loggers_at_warning() -> None:
    """httpx and httpcore loggers are set to WARNING so URLs with tokens are not logged."""
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_snap_cell_01_and_025_grids() -> None:
    """snap_cell supports both 0.1° and 0.25° grids."""
    assert snap_cell(41.881, -87.632, grid_step=0.1) == (41.9, -87.6)
    assert snap_cell(41.881, -87.632, grid_step=0.25) == (42.0, -87.75)
    assert snap_cell(41.62, -87.38, grid_step=0.25) == (41.5, -87.5)


def test_compute_date_range_covers_departure_and_48h() -> None:
    """compute_date_range uses departure through max(arrival, +48h) + 1h without 16d bloat."""
    dep = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    start_d, end_d = compute_date_range(dep, dep + timedelta(hours=4))
    assert start_d == "2026-12-14"
    assert end_d == "2026-12-16"

    # Long trip arriving 72h later extends end_date to cover arrival + 1h.
    start_d2, end_d2 = compute_date_range(dep, dep + timedelta(hours=72))
    assert start_d2 == "2026-12-14"
    assert end_d2 == "2026-12-17"


@pytest.mark.django_db
@respx.mock
def test_cell_snapping_dedupe_and_caching() -> None:
    """Nearby points snap to the same cell, dedupe, and cache by (lat, lon, date_range)."""
    fixture = _load_weather_fixture()
    route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(200, json=fixture[0])
    )

    forecasts = get_hourly_forecasts(
        [(41.881, -87.632), (41.860, -87.649)],
        start_date="2026-12-14",
        end_date="2026-12-16",
    )
    assert list(forecasts.keys()) == [(41.9, -87.6)]
    assert route.call_count == 1

    params = route.calls[0].request.url.params
    assert params["wind_speed_unit"] == "mph"
    assert params["precipitation_unit"] == "inch"
    assert params["timezone"] == "UTC"
    assert params["start_date"] == "2026-12-14"
    assert params["end_date"] == "2026-12-16"
    assert "past_days" not in params
    assert "forecast_days" not in params
    assert params["hourly"] == "wind_speed_10m,rain,showers,snowfall"

    # Second call for same cell & date_range hits cache.
    forecasts2 = get_hourly_forecasts(
        [(41.878, -87.629)],
        start_date="2026-12-14",
        end_date="2026-12-16",
    )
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

    forecasts = get_hourly_forecasts(points, start_date="2026-12-14", end_date="2026-12-16")
    assert sorted(chunk_sizes) == [5, 50]
    assert len(forecasts) == 55


@pytest.mark.django_db
@respx.mock
def test_429_then_200_succeeds_on_retry(caplog: pytest.LogCaptureFixture) -> None:
    """A 429 response logs truncated reason and retries, succeeding when 200 arrives."""
    fixture = _load_weather_fixture()
    long_reason = "Rate limit exceeded: " + ("x" * 400)
    route = respx.get(OPEN_METEO_URL).mock(
        side_effect=[
            httpx.Response(
                429,
                headers={"Retry-After": "2"},
                json={"error": True, "reason": long_reason},
            ),
            httpx.Response(200, json=fixture[0]),
        ]
    )

    with caplog.at_level(logging.WARNING, logger="trips.services.weather"):
        forecasts = get_hourly_forecasts(
            [(41.9, -87.6)],
            start_date="2026-12-14",
            end_date="2026-12-16",
        )

    assert len(forecasts) == 1
    assert route.call_count == 2
    assert any("429" in rec.message for rec in caplog.records)
    # Reason in log message must be truncated to <= 300 chars.
    for rec in caplog.records:
        if "429" in rec.message:
            assert len(rec.message) < 340


@pytest.mark.django_db
@respx.mock
def test_persistent_429_raises_rate_limit_error_without_stale_cache() -> None:
    """Persistent 429 after 3 retries raises WeatherRateLimitError with retry_after_seconds."""
    route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "45"},
            json={"error": True, "reason": "Minutely API request limit exceeded."},
        )
    )

    with pytest.raises(WeatherRateLimitError) as exc_info:
        get_hourly_forecasts([(41.9, -87.6)], start_date="2026-12-14", end_date="2026-12-16")
    assert exc_info.value.retry_after_seconds == 45
    assert route.call_count == 4


@pytest.mark.django_db
@respx.mock
def test_persistent_429_serves_stale_cache_with_warning() -> None:
    """When fresh cache expires and Open-Meteo returns 429, stale cache is served + warning."""
    fixture = _load_weather_fixture()
    respx.get(OPEN_METEO_URL).mock(return_value=httpx.Response(200, json=fixture[0]))
    get_hourly_forecasts([(41.9, -87.6)], start_date="2026-12-14", end_date="2026-12-16")

    # Expire only the fresh cache key while leaving stale backup key intact.
    fresh_key = weather_svc._cache_key((41.9, -87.6), "2026-12-14", "2026-12-16")
    cache.delete(fresh_key)

    respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "30"}, json={"reason": "busy"})
    )
    warnings: list[str] = []
    forecasts = get_hourly_forecasts(
        [(41.9, -87.6)],
        start_date="2026-12-14",
        end_date="2026-12-16",
        warnings=warnings,
    )
    assert (41.9, -87.6) in forecasts
    assert any("rate-limited" in w.lower() for w in warnings)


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

    beyond = weather_at(series, base + timedelta(hours=5))
    assert beyond.forecast_hour_utc == base + timedelta(hours=2)
    assert beyond.wind_mph == 30.0
    assert beyond.clamped is True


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

    forecasts = get_hourly_forecasts(
        [(41.9, -87.6)],
        start_date="2026-12-14",
        end_date="2026-12-16",
    )
    sample = weather_at(forecasts[(41.9, -87.6)], datetime(2026, 12, 14, 12, 0, tzinfo=UTC))
    assert sample.wind_mph == pytest.approx(18.5)
    assert sample.rain_in_hr == pytest.approx(0.25)
    assert sample.snow_in_hr == pytest.approx(0.25)


@pytest.mark.django_db
@respx.mock
def test_weather_5xx_retries_and_raises_upstream_error() -> None:
    """Open-Meteo 5xx retries 3 times (4 total calls) and raises UpstreamError."""
    route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(503, json={"reason": "temporarily unavailable"})
    )
    with pytest.raises(UpstreamError, match="Open-Meteo"):
        get_hourly_forecasts([(41.9, -87.6)], start_date="2026-12-14", end_date="2026-12-16")
    assert route.call_count == 4


@pytest.mark.django_db
def test_weather_use_mocks(monkeypatch: pytest.MonkeyPatch) -> None:
    """USE_MOCKS=1 serves saved Open-Meteo fixture without network calls."""
    monkeypatch.setenv("USE_MOCKS", "1")
    forecasts = get_hourly_forecasts(
        [(41.9, -87.6), (39.8, -86.2)],
        start_date="2026-12-14",
        end_date="2026-12-16",
    )
    assert len(forecasts) == 2
    assert len(forecasts[(41.9, -87.6)].hours) > 24
