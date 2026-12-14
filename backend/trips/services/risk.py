"""Pure risk classification and route-level aggregation logic.

This module contains no I/O and no Django imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Any


class RiskLevel(IntEnum):
    """Discrete weather-and-load risk levels."""

    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        """Return the API string identifier for this risk level."""
        return _API_LABELS[self]

    @property
    def display_name(self) -> str:
        """Return the human-readable name for this risk level."""
        return _DISPLAY_NAMES[self]


_API_LABELS: dict[RiskLevel, str] = {
    RiskLevel.LOW: "low",
    RiskLevel.MODERATE: "moderate",
    RiskLevel.HIGH: "high",
    RiskLevel.SEVERE: "severe",
    RiskLevel.NO_TRAVEL: "no_travel",
}

_DISPLAY_NAMES: dict[RiskLevel, str] = {
    RiskLevel.LOW: "Low",
    RiskLevel.MODERATE: "Moderate",
    RiskLevel.HIGH: "High",
    RiskLevel.SEVERE: "Severe",
    RiskLevel.NO_TRAVEL: "No Travel",
}

_LABEL_TO_LEVEL: dict[str, RiskLevel] = {label: level for level, label in _API_LABELS.items()}


@dataclass(frozen=True, slots=True)
class Classification:
    """Risk classification result for a single checkpoint."""

    level: RiskLevel
    score: int
    reasons: list[str]


def _classify_wind(wind_mph: float) -> RiskLevel:
    """Classify wind speed (mph) into a base RiskLevel."""
    if wind_mph >= 55.0:
        return RiskLevel.NO_TRAVEL
    if wind_mph >= 45.0:
        return RiskLevel.SEVERE
    if wind_mph >= 35.0:
        return RiskLevel.HIGH
    if wind_mph >= 25.0:
        return RiskLevel.MODERATE
    return RiskLevel.LOW


def _classify_rain(rain_in_hr: float) -> RiskLevel:
    """Classify rainfall rate (in/hr) into a RiskLevel."""
    if rain_in_hr > 1.00:
        return RiskLevel.NO_TRAVEL
    if rain_in_hr >= 0.50:
        return RiskLevel.SEVERE
    if rain_in_hr >= 0.25:
        return RiskLevel.HIGH
    if rain_in_hr >= 0.10:
        return RiskLevel.MODERATE
    return RiskLevel.LOW


def _classify_snow(snow_in_hr: float) -> RiskLevel:
    """Classify snowfall rate (in/hr) into a RiskLevel."""
    if snow_in_hr > 3.0:
        return RiskLevel.NO_TRAVEL
    if snow_in_hr >= 2.0:
        return RiskLevel.SEVERE
    if snow_in_hr >= 1.0:
        return RiskLevel.HIGH
    if snow_in_hr >= 0.5:
        return RiskLevel.MODERATE
    return RiskLevel.LOW


def _apply_load_rules(
    wind_mph: float,
    load_lb: int,
    base_level: RiskLevel,
) -> tuple[RiskLevel, str | None]:
    """Escalate risk based on wind speed and load weight; never lowers base_level."""
    if wind_mph >= 55.0:
        return max(base_level, RiskLevel.NO_TRAVEL), None
    if 45.0 <= wind_mph < 55.0 and load_lb > 30_000:
        reason = f"Wind {wind_mph:g} mph + {load_lb:,} lb load → No Travel"
        return max(base_level, RiskLevel.NO_TRAVEL), reason
    if 35.0 <= wind_mph < 45.0 and load_lb > 40_000:
        reason = f"Wind {wind_mph:g} mph + {load_lb:,} lb load → Severe"
        return max(base_level, RiskLevel.SEVERE), reason
    return base_level, None


def classify_checkpoint(
    wind_mph: float,
    rain_in_hr: float,
    snow_in_hr: float,
    load_lb: int,
) -> Classification:
    """Classify checkpoint weather and load weight into a RiskLevel, score, and reasons."""
    wind_level = _classify_wind(wind_mph)
    rain_level = _classify_rain(rain_in_hr)
    snow_level = _classify_snow(snow_in_hr)

    base_level = max(wind_level, rain_level, snow_level)
    final_level, load_reason = _apply_load_rules(wind_mph, load_lb, base_level)

    reasons: list[str] = []
    if load_reason is not None:
        reasons.append(load_reason)
    elif wind_level > RiskLevel.LOW:
        reasons.append(f"Wind {wind_mph:g} mph → {wind_level.display_name}")

    if rain_level > RiskLevel.LOW:
        reasons.append(f"Rain {rain_in_hr:.2f} in/hr → {rain_level.display_name}")

    if snow_level > RiskLevel.LOW:
        reasons.append(f"Snow {snow_in_hr:.2f} in/hr → {snow_level.display_name}")

    return Classification(level=final_level, score=int(final_level), reasons=reasons)


def _extract_distance_and_level(checkpoint: Any) -> tuple[float, RiskLevel]:
    """Extract distance_miles and RiskLevel from a checkpoint mapping or object."""
    if isinstance(checkpoint, Mapping):
        distance = float(checkpoint["distance_miles"])
        raw_level = checkpoint.get("risk_level")
        raw_score = checkpoint.get("risk_score")
    else:
        distance = float(checkpoint.distance_miles)
        raw_level = getattr(checkpoint, "risk_level", None)
        raw_score = getattr(checkpoint, "risk_score", None)

    if isinstance(raw_level, RiskLevel):
        level = raw_level
    elif isinstance(raw_level, str) and raw_level in _LABEL_TO_LEVEL:
        level = _LABEL_TO_LEVEL[raw_level]
    elif raw_score is not None:
        level = RiskLevel(int(raw_score))
    else:
        raise ValueError("Checkpoint must provide risk_level or risk_score")

    return distance, level


def _checkpoint_owned_miles(checkpoints: Sequence[Any]) -> list[tuple[float, RiskLevel]]:
    """Compute owned miles and RiskLevel for each checkpoint along a route."""
    count = len(checkpoints)
    if count == 0:
        return []
    if count == 1:
        _, level = _extract_distance_and_level(checkpoints[0])
        return [(0.0, level)]

    extracted = [_extract_distance_and_level(cp) for cp in checkpoints]
    owned: list[tuple[float, RiskLevel]] = []
    for idx, (dist, level) in enumerate(extracted):
        if idx == 0:
            miles = (extracted[1][0] - dist) / 2.0
        elif idx == count - 1:
            miles = (dist - extracted[idx - 1][0]) / 2.0
        else:
            miles = (extracted[idx + 1][0] - extracted[idx - 1][0]) / 2.0
        owned.append((max(0.0, miles), level))
    return owned


def miles_by_level(checkpoints: Sequence[Any]) -> dict[str, float]:
    """Sum owned route miles for each risk level label."""
    totals: dict[str, float] = {level.label: 0.0 for level in RiskLevel}
    for miles, level in _checkpoint_owned_miles(checkpoints):
        totals[level.label] += miles
    return totals


def average_risk(checkpoints: Sequence[Any]) -> float:
    """Compute the distance-weighted mean risk score across checkpoints."""
    owned = _checkpoint_owned_miles(checkpoints)
    if not owned:
        return 0.0

    total_miles = sum(miles for miles, _ in owned)
    if total_miles <= 0.0:
        return sum(int(level) for _, level in owned) / len(owned)

    weighted_sum = sum(miles * int(level) for miles, level in owned)
    return weighted_sum / total_miles
