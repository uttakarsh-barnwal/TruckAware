"""Mapbox Geocoding v6 forward search with 24h DatabaseCache."""

from __future__ import annotations

import hashlib
import os
from typing import Any, TypedDict

from django.conf import settings
from django.core.cache import cache

from trips.services.upstream import (
    UpstreamError,
    get_json_with_retry,
    load_fixture,
    use_mocks,
)

MAPBOX_GEOCODE_URL = "https://api.mapbox.com/search/geocode/v6/forward"
GEOCODE_CACHE_TTL_S = 24 * 60 * 60


class GeocodeResult(TypedDict):
    """Normalized geocoding suggestion."""

    label: str
    lat: float
    lon: float


def _get_mapbox_token() -> str:
    """Return configured MAPBOX_TOKEN or raise UpstreamError."""
    token = os.environ.get("MAPBOX_TOKEN") or getattr(settings, "MAPBOX_TOKEN", "")
    if not token:
        raise UpstreamError("MAPBOX_TOKEN is not configured.")
    return str(token)


def _cache_key(query: str) -> str:
    """Build a safe, normalized cache key for a geocode query."""
    digest = hashlib.sha256(query.strip().lower().encode("utf-8")).hexdigest()
    return f"geocode:v6:us:{digest}"


def _parse_features(payload: dict[str, Any]) -> list[GeocodeResult]:
    """Extract {label, lat, lon} entries from Mapbox Geocoding v6 GeoJSON."""
    features = payload.get("features")
    if not isinstance(features, list):
        raise UpstreamError("Mapbox Geocoding returned unexpected response structure.")

    results: list[GeocodeResult] = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 2:
            continue

        label = (
            props.get("full_address")
            or props.get("name_preferred")
            or props.get("name")
            or ""
        )
        if not label:
            continue

        results.append(
            {
                "label": str(label),
                "lat": float(coords[1]),
                "lon": float(coords[0]),
            }
        )
    return results


def geocode_places(query: str) -> list[GeocodeResult]:
    """Search US places via Mapbox Geocoding v6 with 24-hour caching."""
    normalized = query.strip()
    if len(normalized) < 3:
        raise ValueError("Query 'q' must be at least 3 characters.")

    key = _cache_key(normalized)
    cached = cache.get(key)
    if cached is not None:
        return cached

    if use_mocks():
        payload = load_fixture("mapbox_geocode.json")
    else:
        token = _get_mapbox_token()
        payload = get_json_with_retry(
            MAPBOX_GEOCODE_URL,
            params={
                "q": normalized,
                "autocomplete": "true",
                "country": "us",
                "limit": 5,
                "access_token": token,
            },
            provider_name="Mapbox Geocoding",
        )

    results = _parse_features(payload)
    cache.set(key, results, timeout=GEOCODE_CACHE_TTL_S)
    return results
