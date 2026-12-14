"""API views for the trips app."""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC, datetime
from typing import Any

from django.core.cache import cache
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from trips.serializers import GeocodeQuerySerializer, PlanTripSerializer
from trips.services.corridor import build_corridor_payload
from trips.services.geocoding import geocode_places
from trips.services.recommendation import recommend_routes
from trips.services.risk import average_risk, classify_checkpoint, miles_by_level
from trips.services.routing import RawRoute, get_routes
from trips.services.sampling import METERS_PER_MILE, Checkpoint, sample_checkpoints
from trips.services.upstream import UpstreamError
from trips.services.weather import get_hourly_forecasts, snap_cell, weather_at

PLAN_CACHE_TTL_S = 30 * 60


def _compute_forecast_days(all_checkpoints: list[list[Checkpoint]]) -> int:
    """Determine Open-Meteo forecast_days (1..16) needed to cover all ETAs."""
    now_utc = datetime.now(UTC)
    max_eta = max(cp.eta for cps in all_checkpoints for cp in cps)
    delta_days = (max_eta - now_utc).total_seconds() / 86_400.0
    return max(1, min(16, math.ceil(delta_days) + 1))


def _build_route_payload(
    raw_route: RawRoute,
    checkpoints_raw: list[Checkpoint],
    forecasts: dict[tuple[float, float], Any],
    load_weight_lb: int,
) -> tuple[dict[str, Any], bool]:
    """Assemble one route response object and report whether any forecast was clamped."""
    any_clamped = False
    checkpoints_out: list[dict[str, Any]] = []

    for cp in checkpoints_raw:
        cell = snap_cell(cp.lat, cp.lon)
        sample = weather_at(forecasts[cell], cp.eta)
        any_clamped = any_clamped or sample.clamped
        classification = classify_checkpoint(
            wind_mph=sample.wind_mph,
            rain_in_hr=sample.rain_in_hr,
            snow_in_hr=sample.snow_in_hr,
            load_lb=load_weight_lb,
        )
        checkpoints_out.append(
            {
                "index": cp.index,
                "lat": cp.lat,
                "lon": cp.lon,
                "distance_miles": round(cp.distance_miles, 2),
                "eta": cp.eta.isoformat(),
                "weather": sample.to_dict(),
                "risk_level": classification.level.label,
                "risk_score": classification.score,
                "reasons": classification.reasons,
            }
        )

    mbl = miles_by_level(checkpoints_out)
    avg = round(average_risk(checkpoints_out), 4)
    max_risk = max((cp["risk_score"] for cp in checkpoints_out), default=0)
    route_id = raw_route.label.lower().replace(" ", "-")

    route_dict: dict[str, Any] = {
        "id": route_id,
        "label": raw_route.label,
        "rank": 1,
        "is_recommended": False,
        "distance_miles": round(raw_route.distance_m / METERS_PER_MILE, 2),
        "duration_minutes": round(raw_route.duration_s / 60.0, 1),
        "arrival_time": checkpoints_out[-1]["eta"],
        "geometry": {
            "type": "LineString",
            "coordinates": [[lon, lat] for lon, lat in raw_route.coordinates],
        },
        "summary": {
            "miles_by_level": {k: round(v, 2) for k, v in mbl.items()},
            "avg_risk": avg,
            "max_risk": max_risk,
            "blocked": mbl["no_travel"] > 0.0,
        },
        "checkpoints": checkpoints_out,
    }
    return route_dict, any_clamped


@api_view(["GET"])
def health(request: Request) -> Response:
    """Return service health status."""
    return Response({"status": "ok"})


@api_view(["GET"])
def geocode(request: Request) -> Response:
    """Search US locations via Mapbox Geocoding v6."""
    serializer = GeocodeQuerySerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    results = geocode_places(serializer.validated_data["q"])
    return Response(results)


@api_view(["POST"])
def plan_trip(request: Request) -> Response:
    """Plan routes, sample ETA weather, classify risk, recommend best route, and cache plan."""
    serializer = PlanTripSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data

    origin = data["origin"]
    destination = data["destination"]
    departure_time: datetime = data["departure_time"]
    load_weight_lb: int = data["load_weight_lb"]
    interval_miles: int = int(data["sample_interval_miles"])

    raw_routes = get_routes(origin, destination)
    if not raw_routes:
        raise UpstreamError("No drivable routes found between origin and destination.")

    warnings: list[str] = []
    if len(raw_routes) < 3:
        warnings.append(
            f"Only {len(raw_routes)} distinct route(s) available between origin and destination."
        )

    sampled_per_route = [
        sample_checkpoints(route, interval_miles, departure_time) for route in raw_routes
    ]
    all_points = [(cp.lat, cp.lon) for cps in sampled_per_route for cp in cps]
    forecast_days = _compute_forecast_days(sampled_per_route)
    forecasts = get_hourly_forecasts(all_points, forecast_days=forecast_days)

    built_routes: list[dict[str, Any]] = []
    any_clamped = False
    for raw_route, cps in zip(raw_routes, sampled_per_route, strict=True):
        route_payload, clamped = _build_route_payload(
            raw_route, cps, forecasts, load_weight_lb
        )
        built_routes.append(route_payload)
        any_clamped = any_clamped or clamped

    if any_clamped:
        warnings.append(
            "One or more checkpoint ETAs extended beyond the available weather forecast "
            "and were clamped to the final forecast hour."
        )

    rec = recommend_routes(built_routes)
    if rec.warning:
        warnings.append(rec.warning)

    plan_id = uuid.uuid4().hex[:12]
    response_payload = {
        "plan_id": plan_id,
        "routes": rec.routes,
        "recommendation": {
            "route_id": rec.route_id,
            "explanation": rec.explanation,
        },
        "warnings": warnings,
    }

    cache.set(
        f"plan:{plan_id}",
        {
            "inputs": {
                "origin": origin,
                "destination": destination,
                "departure_time": departure_time.isoformat(),
                "load_weight_lb": load_weight_lb,
                "sample_interval_miles": interval_miles,
            },
            "raw_routes": raw_routes,
            "response": response_payload,
        },
        timeout=PLAN_CACHE_TTL_S,
    )

    return Response(response_payload)


@api_view(["GET"])
def corridor(request: Request, plan_id: str) -> HttpResponse | Response:
    """Return compact 0-48h corridor weather risk grid for a cached trip plan."""
    cached = cache.get(f"plan:{plan_id}")
    if cached is None:
        return Response(
            {"detail": "Trip plan not found or expired."},
            status=status.HTTP_404_NOT_FOUND,
        )

    inputs = cached["inputs"]
    departure_time = datetime.fromisoformat(inputs["departure_time"])
    load_weight_lb = int(inputs["load_weight_lb"])
    payload = build_corridor_payload(cached["raw_routes"], departure_time, load_weight_lb)
    compact_json = json.dumps(payload, separators=(",", ":"))
    return HttpResponse(compact_json, content_type="application/json")
