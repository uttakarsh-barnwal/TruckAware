"""Tests for provider-agnostic weather fetching, Open-Meteo, NWS fallback, and caching."""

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
    DAILY_LIMIT_CACHE_KEY,
    OPEN_METEO_URL,
    HourlySeries,
    NWSProvider,
    compute_date_range,
    get_hourly_forecasts,
    snap_cell,
    weather_at,
)
from trips.services.weather.nws import KMH_TO_MPH, MM_TO_INCH, NWS_BASE_URL, _parse_griddata

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(autouse=True)
def _reset_cache_and_mocks(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if request.node.get_closest_marker("django_db") is not None:
        cache.clear()
    monkeypatch.setenv("USE_MOCKS", "0")
    monkeypatch.setenv("NWS_USER_AGENT", "TruckAwareTest (qa@truckaware.local)")
    monkeypatch.setattr(weather_svc, "_sleep", lambda _s: None)


def _load_open_meteo_fixture() -> list[dict[str, object]]:
    return json.loads((FIXTURES_DIR / "open_meteo_forecast.json").read_text(encoding="utf-8"))


def _load_nws_points_fixture() -> dict[str, object]:
    return json.loads((FIXTURES_DIR / "nws_points.json").read_text(encoding="utf-8"))


def _load_nws_grid_fixture() -> dict[str, object]:
    return json.loads((FIXTURES_DIR / "nws_griddata.json").read_text(encoding="utf-8"))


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


def test_nws_interval_expansion_and_unit_conversion() -> None:
    """ISO-8601 validTime intervals expand into hourly UTC values with unit conversion."""
    payload = {
        "properties": {
            "windSpeed": {
                "values": [{"validTime": "2026-12-15T12:00:00+00:00/PT3H", "value": 40.0}]
            },
            "quantitativePrecipitation": {
                "values": [{"validTime": "2026-12-15T12:00:00+00:00/PT3H", "value": 15.24}]
            },
            "snowfallAmount": {
                "values": [{"validTime": "2026-12-15T12:00:00+00:00/PT3H", "value": 76.2}]
            },
        }
    }
    series = _parse_griddata(payload)
    assert series.hours == [
        datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 13, 0, tzinfo=UTC),
        datetime(2026, 12, 15, 14, 0, tzinfo=UTC),
    ]
    assert series.wind_mph == pytest.approx([40.0 * KMH_TO_MPH] * 3)
    # 15.24 mm / 3h = 5.08 mm/hr = 0.2 in/hr; 76.2 mm / 3h = 25.4 mm/hr = 1.0 in/hr.
    assert series.rain_in_hr == pytest.approx([(15.24 * MM_TO_INCH) / 3.0] * 3)
    assert series.snow_in_hr == pytest.approx([(76.2 * MM_TO_INCH) / 3.0] * 3)


@pytest.mark.django_db
@respx.mock
def test_nws_non_us_coordinates_returns_clear_error() -> None:
    """Non-US coordinates returning 404 from NWS /points raise a clear UpstreamError."""
    respx.get(f"{NWS_BASE_URL}/points/51.5,-0.1").mock(
        return_value=httpx.Response(404, json={"title": "Data Unavailable For Requested Point"})
    )
    provider = NWSProvider()
    with pytest.raises(UpstreamError, match="only available for US coordinates"):
        provider.fetch_cells([(51.5, -0.1)], start_date="2026-12-15", end_date="2026-12-17")


@pytest.mark.django_db
@respx.mock
def test_open_meteo_daily_limit_429_falls_back_to_nws_and_skips_later_calls() -> None:
    """Daily-limit 429 skips retries, falls back to NWS, and sets daily-limit cache flag."""
    om_route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(
            429,
            json={"error": True, "reason": "Daily API request limit exceeded."},
        )
    )
    nws_pts = _load_nws_points_fixture()
    nws_grid = _load_nws_grid_fixture()
    grid_url = str(nws_pts["properties"]["forecastGridData"])  # type: ignore[index]

    pts_route = respx.get(f"{NWS_BASE_URL}/points/41.9,-87.6").mock(
        return_value=httpx.Response(200, json=nws_pts)
    )
    grid_route = respx.get(grid_url).mock(return_value=httpx.Response(200, json=nws_grid))

    warnings: list[str] = []
    source_out: list[str] = []
    forecasts = get_hourly_forecasts(
        [(41.88, -87.63)],
        start_date="2026-12-15",
        end_date="2026-12-17",
        warnings=warnings,
        source_out=source_out,
    )

    assert (41.9, -87.6) in forecasts
    assert om_route.call_count == 1  # No retries on daily limit.
    assert pts_route.call_count == 1
    assert grid_route.call_count == 1
    expected_ua = "TruckAwareTest (qa@truckaware.local)"
    assert pts_route.calls[0].request.headers["User-Agent"] == expected_ua
    assert source_out == ["nws"]
    assert any("NWS fallback" in w for w in warnings)
    assert cache.get(DAILY_LIMIT_CACHE_KEY) is True

    # Subsequent call for a different cell skips Open-Meteo completely.
    pts_route2 = respx.get(f"{NWS_BASE_URL}/points/39.8,-86.2").mock(
        return_value=httpx.Response(200, json=nws_pts)
    )
    forecasts2 = get_hourly_forecasts(
        [(39.77, -86.16)],
        start_date="2026-12-15",
        end_date="2026-12-17",
    )
    assert (39.8, -86.2) in forecasts2
    assert om_route.call_count == 1  # Still 1!
    assert pts_route2.call_count == 1


@pytest.mark.django_db
@respx.mock
def test_minute_limit_429_retries_then_succeeds(caplog: pytest.LogCaptureFixture) -> None:
    """A minute-limit 429 retries with backoff and succeeds when Open-Meteo returns 200."""
    fixture = _load_open_meteo_fixture()
    route = respx.get(OPEN_METEO_URL).mock(
        side_effect=[
            httpx.Response(
                429,
                headers={"Retry-After": "2"},
                json={"error": True, "reason": "Minutely API request limit exceeded."},
            ),
            httpx.Response(200, json=fixture[0]),
        ]
    )

    with caplog.at_level(logging.WARNING, logger="trips.services.weather.openmeteo"):
        source_out: list[str] = []
        forecasts = get_hourly_forecasts(
            [(41.9, -87.6)],
            start_date="2026-12-14",
            end_date="2026-12-16",
            source_out=source_out,
        )

    assert len(forecasts) == 1
    assert route.call_count == 2
    assert source_out == ["open-meteo"]


@pytest.mark.django_db
@respx.mock
def test_all_providers_fail_serves_stale_cache_with_warning() -> None:
    """When fresh cache expires and both Open-Meteo & NWS fail, 12h stale cache is served."""
    fixture = _load_open_meteo_fixture()
    respx.get(OPEN_METEO_URL).mock(return_value=httpx.Response(200, json=fixture[0]))
    get_hourly_forecasts([(41.9, -87.6)], start_date="2026-12-14", end_date="2026-12-16")

    # Expire only fresh cache, keeping 12h stale copy intact.
    cache.delete(weather_svc._cache_key((41.9, -87.6), "2026-12-14", "2026-12-16"))

    respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(503, json={"reason": "Open-Meteo down"})
    )
    respx.get(f"{NWS_BASE_URL}/points/41.9,-87.6").mock(return_value=httpx.Response(503))

    warnings: list[str] = []
    forecasts = get_hourly_forecasts(
        [(41.9, -87.6)],
        start_date="2026-12-14",
        end_date="2026-12-16",
        warnings=warnings,
    )
    assert (41.9, -87.6) in forecasts
    assert any("stale cached" in w.lower() for w in warnings)


@pytest.mark.django_db
@respx.mock
def test_all_providers_fail_without_stale_cache_raises_rate_limit_error() -> None:
    """Persistent Open-Meteo 429 + NWS failure raises WeatherRateLimitError."""
    om_route = respx.get(OPEN_METEO_URL).mock(
        return_value=httpx.Response(
            429,
            headers={"Retry-After": "45"},
            json={"error": True, "reason": "Minutely limit exceeded"},
        )
    )
    respx.get(f"{NWS_BASE_URL}/points/41.9,-87.6").mock(return_value=httpx.Response(503))

    with pytest.raises(WeatherRateLimitError) as exc_info:
        get_hourly_forecasts([(41.9, -87.6)], start_date="2026-12-14", end_date="2026-12-16")
    assert exc_info.value.retry_after_seconds == 45
    assert om_route.call_count == 4


def test_weather_at_nearest_hour_and_clamping() -> None:
    """weather_at selects nearest hour around :30 boundary and clamps out-of-range ETAs."""
    base = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    series = HourlySeries(
        hours=[base, base + timedelta(hours=1), base + timedelta(hours=2)],
        wind_mph=[10.0, 20.0, 30.0],
        rain_in_hr=[0.1, 0.2, 0.3],
        snow_in_hr=[0.0, 0.5, 1.0],
    )
    assert weather_at(series, base + timedelta(minutes=29, seconds=59)).forecast_hour_utc == base
    assert (
        weather_at(series, base + timedelta(minutes=30)).forecast_hour_utc
        == base + timedelta(hours=1)
    )
    beyond = weather_at(series, base + timedelta(hours=5))
    assert beyond.clamped is True
    assert beyond.wind_mph == 30.0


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
