"""Unit tests for trips.services.recommendation."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from trips.services.recommendation import recommend_routes


def _make_route(
    route_id: str,
    label: str,
    *,
    no_travel: float = 0.0,
    severe: float = 0.0,
    high: float = 0.0,
    moderate: float = 0.0,
    low: float = 100.0,
    avg_risk: float = 0.0,
    duration_minutes: float = 120.0,
) -> dict[str, Any]:
    return {
        "id": route_id,
        "label": label,
        "rank": 0,
        "is_recommended": False,
        "duration_minutes": duration_minutes,
        "summary": {
            "miles_by_level": {
                "low": low,
                "moderate": moderate,
                "high": high,
                "severe": severe,
                "no_travel": no_travel,
            },
            "avg_risk": avg_risk,
            "max_risk": 4 if no_travel > 0 else (3 if severe > 0 else (2 if high > 0 else 0)),
            "blocked": False,
        },
    }


def test_recommendation_module_has_no_django_imports() -> None:
    """Verify trips/services/recommendation.py imports nothing from Django."""
    rec_path = Path(__file__).resolve().parents[1] / "services" / "recommendation.py"
    tree = ast.parse(rec_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("django")
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert not node.module.startswith("django")


def test_no_travel_strictly_worse_than_severe() -> None:
    """A route with No Travel miles always ranks below a Severe-only route."""
    blocked = _make_route("route-a", "Route A", no_travel=5.0, duration_minutes=90.0)
    severe_only = _make_route("route-b", "Route B", severe=40.0, duration_minutes=150.0)

    res = recommend_routes([blocked, severe_only])
    assert res.route_id == "route-b"
    assert [r["id"] for r in res.routes] == ["route-b", "route-a"]
    assert res.routes[0]["is_recommended"] is True
    assert res.routes[0]["summary"]["blocked"] is False
    assert res.routes[1]["summary"]["blocked"] is True
    assert res.warning is None


def test_severe_miles_rule() -> None:
    """With 0 No Travel miles, fewer Severe miles wins."""
    a = _make_route("route-a", "Route A", severe=42.0, duration_minutes=100.0)
    b = _make_route("route-b", "Route B", severe=0.0, duration_minutes=135.0)

    res = recommend_routes([a, b])
    assert res.route_id == "route-b"
    assert "0 Severe miles vs 42 on Route A" in res.explanation
    assert "+35 min vs fastest" in res.explanation


def test_high_miles_tiebreak() -> None:
    """When No Travel and Severe tie, fewer High miles wins."""
    a = _make_route("route-a", "Route A", severe=10.0, high=25.0, duration_minutes=100.0)
    b = _make_route("route-b", "Route B", severe=10.0, high=5.0, duration_minutes=110.0)

    res = recommend_routes([a, b])
    assert res.route_id == "route-b"


def test_avg_risk_and_duration_tiebreaks() -> None:
    """Equal tier miles tie-break on rounded avg_risk, then rounded duration_minutes."""
    a = _make_route("route-a", "Route A", avg_risk=0.454, duration_minutes=100.0)
    b = _make_route("route-b", "Route B", avg_risk=0.201, duration_minutes=120.0)
    res = recommend_routes([a, b])
    assert res.route_id == "route-b"

    # Float noise within 2 decimals ties on avg_risk -> breaks on rounded duration.
    c = _make_route("route-c", "Route C", avg_risk=0.204, duration_minutes=115.2)
    d = _make_route("route-d", "Route D", avg_risk=0.201, duration_minutes=105.4)
    res2 = recommend_routes([c, d])
    assert res2.route_id == "route-d"
    assert [r["rank"] for r in res2.routes] == [1, 2]


def test_all_blocked_still_ranks_and_warns() -> None:
    """When every route is blocked, rank them anyway and emit a departure warning."""
    a = _make_route("route-a", "Route A", no_travel=30.0, duration_minutes=100.0)
    b = _make_route("route-b", "Route B", no_travel=10.0, duration_minutes=120.0)

    res = recommend_routes([a, b])
    assert res.route_id == "route-b"
    assert all(r["summary"]["blocked"] for r in res.routes)
    assert res.warning is not None
    assert "departure time" in res.warning.lower()
