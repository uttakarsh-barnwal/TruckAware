"""Pure route ranking and recommendation logic.

This module contains no I/O and no Django imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class RecommendationResult:
    """Ranked routes, winner recommendation, and optional all-blocked warning."""

    routes: list[dict[str, Any]]
    route_id: str
    explanation: str
    warning: str | None = None


def _rank_key(route: dict[str, Any]) -> tuple[int, int, int, float, int]:
    """Compute lexicographic rank key (lower is better) with noise-resistant rounding."""
    summary = route["summary"]
    miles = summary["miles_by_level"]
    return (
        round(float(miles["no_travel"])),
        round(float(miles["severe"])),
        round(float(miles["high"])),
        round(float(summary["avg_risk"]), 2),
        round(float(route["duration_minutes"])),
    )


def _build_explanation(winner: dict[str, Any], others: Sequence[dict[str, Any]]) -> str:
    """Build a concise comparison explanation for the top-ranked route."""
    label = winner["label"]
    if not others:
        if winner["summary"]["blocked"]:
            return f"{label}: only available route (contains No Travel segments)."
        return f"{label}: only available route."

    w_miles = winner["summary"]["miles_by_level"]
    w_key = _rank_key(winner)
    parts: list[str] = []

    # Compare highest-priority differing risk tier against the runner-up or worst alternative.
    tiers = (
        ("no_travel", "No Travel"),
        ("severe", "Severe"),
        ("high", "High"),
    )
    for field, title in tiers:
        w_val = round(float(w_miles[field]))
        best_other = max(others, key=lambda r: round(float(r["summary"]["miles_by_level"][field])))
        o_val = round(float(best_other["summary"]["miles_by_level"][field]))
        if w_val != o_val:
            parts.append(f"{w_val} {title} miles vs {o_val} on {best_other['label']}")
            break
    else:
        w_avg = float(winner["summary"]["avg_risk"])
        other_avg = max(others, key=lambda r: float(r["summary"]["avg_risk"]))
        o_avg = float(other_avg["summary"]["avg_risk"])
        if round(w_avg, 2) != round(o_avg, 2):
            parts.append(f"avg risk {w_avg:.2f} vs {o_avg:.2f} on {other_avg['label']}")
        elif w_key[4] == round(min(float(r["duration_minutes"]) for r in others)):
            parts.append("tied on weather risk and duration")
        else:
            parts.append("lowest combined weather risk")

    fastest_min = min(
        round(float(r["duration_minutes"])) for r in [winner, *others]
    )
    diff_min = round(float(winner["duration_minutes"])) - fastest_min
    if diff_min > 0:
        parts.append(f"+{diff_min} min vs fastest")
    else:
        parts.append("fastest route")

    return f"{label}: " + "; ".join(parts)


def recommend_routes(routes: Sequence[dict[str, Any]]) -> RecommendationResult:
    """Rank routes lexicographically and return recommendation + optional warning."""
    if not routes:
        raise ValueError("At least one route is required for recommendation.")

    normalized: list[dict[str, Any]] = []
    for route in routes:
        copy = dict(route)
        summary = dict(copy["summary"])
        summary["blocked"] = float(summary["miles_by_level"]["no_travel"]) > 0.0
        copy["summary"] = summary
        normalized.append(copy)

    sorted_routes = sorted(normalized, key=_rank_key)

    ranked: list[dict[str, Any]] = []
    for idx, route in enumerate(sorted_routes, start=1):
        route["rank"] = idx
        route["is_recommended"] = idx == 1
        ranked.append(route)

    winner = ranked[0]
    others = ranked[1:]
    explanation = _build_explanation(winner, others)

    all_blocked = all(r["summary"]["blocked"] for r in ranked)
    warning = (
        "All routes include No Travel segments; consider a different departure time."
        if all_blocked
        else None
    )

    return RecommendationResult(
        routes=ranked,
        route_id=str(winner["id"]),
        explanation=explanation,
        warning=warning,
    )
