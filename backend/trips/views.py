"""API views for the trips app."""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime
from typing import Any

from django.core.cache import cache
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from trips.serializers import GeocodeQuerySerializer, PlanTripSerializer
from trips.services.corridor import LONG_ROUTE_THRESHOLD_MILES, build_corridor_payload
from trips.services.geocoding import geocode_places
from trips.services.recommendation import recommend_routes
from trips.services.risk import average_risk, classify_checkpoint, miles_by_level
from trips.services.routing import RawRoute, get_routes
from trips.services.sampling import METERS_PER_MILE, Checkpoint, sample_checkpoints
from trips.services.upstream import UpstreamError
from trips.services.weather import compute_date_range, get_hourly_forecasts, snap_cell, weather_at

PLAN_CACHE_TTL_S = 30 * 60
MAX_CHECKPOINTS_PER_ROUTE = 60


def _sample_route_capped(
    route: RawRoute,
    requested_interval: int,
    departure_time: datetime,
    warnings: list[str],
) -> list[Checkpoint]:
    """Sample checkpoints while capping count at MAX_CHECKPOINTS_PER_ROUTE."""
    cps = sample_checkpoints(route, requested_interval, departure_time)
    if len(cps) <= MAX_CHECKPOINTS_PER_ROUTE:
        return cps

    route_miles = route.distance_m / METERS_PER_MILE
    effective_interval = max(
        requested_interval + 1,
        math.ceil(route_miles / (MAX_CHECKPOINTS_PER_ROUTE - 1)),
    )
    cps = sample_checkpoints(route, effective_interval, departure_time)
    while len(cps) > MAX_CHECKPOINTS_PER_ROUTE:
        effective_interval += 1
        cps = sample_checkpoints(route, effective_interval, departure_time)

    warnings.append(
        f"Sampling interval for {route.label} adjusted from {requested_interval} mi "
        f"to {effective_interval} mi to stay within the {MAX_CHECKPOINTS_PER_ROUTE}-checkpoint "
        "limit."
    )
    return cps


def _build_route_payload(
    raw_route: RawRoute,
    checkpoints_raw: list[Checkpoint],
    forecasts: dict[tuple[float, float], Any],
    load_weight_lb: int,
    *,
    grid_step: float,
) -> tuple[dict[str, Any], bool]:
    """Assemble one route response object and report whether any forecast was clamped."""
    any_clamped = False
    checkpoints_out: list[dict[str, Any]] = []

    for cp in checkpoints_raw:
        cell = snap_cell(cp.lat, cp.lon, grid_step=grid_step)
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

    max_route_miles = max(r.distance_m / METERS_PER_MILE for r in raw_routes)
    grid_step = 0.25 if max_route_miles > LONG_ROUTE_THRESHOLD_MILES else 0.1

    sampled_per_route = [
        _sample_route_capped(route, interval_miles, departure_time, warnings)
        for route in raw_routes
    ]
    all_points = [(cp.lat, cp.lon) for cps in sampled_per_route for cp in cps]
    max_arrival = max(cps[-1].eta for cps in sampled_per_route)
    start_date, end_date = compute_date_range(departure_time, max_arrival)

    source_out: list[str] = []
    forecasts = get_hourly_forecasts(
        all_points,
        start_date=start_date,
        end_date=end_date,
        grid_step=grid_step,
        warnings=warnings,
        source_out=source_out,
    )

    built_routes: list[dict[str, Any]] = []
    any_clamped = False
    for raw_route, cps in zip(raw_routes, sampled_per_route, strict=True):
        route_payload, clamped = _build_route_payload(
            raw_route,
            cps,
            forecasts,
            load_weight_lb,
            grid_step=grid_step,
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
        "weather_source": source_out[0] if source_out else "open-meteo",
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
                "grid_step": grid_step,
                "start_date": start_date,
                "end_date": end_date,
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
    payload = build_corridor_payload(
        cached["raw_routes"],
        departure_time,
        load_weight_lb,
        grid_step=inputs.get("grid_step"),
        start_date=inputs.get("start_date"),
        end_date=inputs.get("end_date"),
    )
    compact_json = json.dumps(payload, separators=(",", ":"))
    return HttpResponse(compact_json, content_type="application/json")
