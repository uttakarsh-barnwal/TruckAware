"""Table-driven unit tests for trips.services.risk."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from trips.services.risk import (
    RiskLevel,
    average_risk,
    classify_checkpoint,
    miles_by_level,
)


def test_risk_module_has_no_django_imports() -> None:
    """Verify trips/services/risk.py imports nothing from Django."""
    risk_path = Path(__file__).resolve().parents[1] / "services" / "risk.py"
    tree = ast.parse(risk_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("django")
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert not node.module.startswith("django")


@pytest.mark.parametrize(
    ("wind_mph", "expected"),
    [
        (24.9, RiskLevel.LOW),
        (25.0, RiskLevel.MODERATE),
        (25.1, RiskLevel.MODERATE),
        (34.9, RiskLevel.MODERATE),
        (35.0, RiskLevel.HIGH),
        (35.1, RiskLevel.HIGH),
        (44.9, RiskLevel.HIGH),
        (45.0, RiskLevel.SEVERE),
        (45.1, RiskLevel.SEVERE),
        (54.9, RiskLevel.SEVERE),
        (55.0, RiskLevel.NO_TRAVEL),
        (55.1, RiskLevel.NO_TRAVEL),
    ],
)
def test_wind_thresholds(wind_mph: float, expected: RiskLevel) -> None:
    """Wind thresholds classify just below, at, and above every boundary."""
    result = classify_checkpoint(wind_mph=wind_mph, rain_in_hr=0.0, snow_in_hr=0.0, load_lb=0)
    assert result.level == expected
    assert result.score == int(expected)


@pytest.mark.parametrize(
    ("rain_in_hr", "expected"),
    [
        (0.09, RiskLevel.LOW),
        (0.10, RiskLevel.MODERATE),
        (0.11, RiskLevel.MODERATE),
        (0.24, RiskLevel.MODERATE),
        (0.25, RiskLevel.HIGH),
        (0.26, RiskLevel.HIGH),
        (0.49, RiskLevel.HIGH),
        (0.50, RiskLevel.SEVERE),
        (0.51, RiskLevel.SEVERE),
        (0.99, RiskLevel.SEVERE),
        (1.00, RiskLevel.SEVERE),
        (1.01, RiskLevel.NO_TRAVEL),
    ],
)
def test_rain_thresholds(rain_in_hr: float, expected: RiskLevel) -> None:
    """Rain thresholds classify just below, at, and above every boundary."""
    result = classify_checkpoint(wind_mph=0.0, rain_in_hr=rain_in_hr, snow_in_hr=0.0, load_lb=0)
    assert result.level == expected
    assert result.score == int(expected)


@pytest.mark.parametrize(
    ("snow_in_hr", "expected"),
    [
        (0.49, RiskLevel.LOW),
        (0.50, RiskLevel.MODERATE),
        (0.51, RiskLevel.MODERATE),
        (0.99, RiskLevel.MODERATE),
        (1.00, RiskLevel.HIGH),
        (1.01, RiskLevel.HIGH),
        (1.99, RiskLevel.HIGH),
        (2.00, RiskLevel.SEVERE),
        (2.01, RiskLevel.SEVERE),
        (2.99, RiskLevel.SEVERE),
        (3.00, RiskLevel.SEVERE),
        (3.01, RiskLevel.NO_TRAVEL),
    ],
)
def test_snow_thresholds(snow_in_hr: float, expected: RiskLevel) -> None:
    """Snow thresholds classify just below, at, and above every boundary."""
    result = classify_checkpoint(wind_mph=0.0, rain_in_hr=0.0, snow_in_hr=snow_in_hr, load_lb=0)
    assert result.level == expected
    assert result.score == int(expected)


@pytest.mark.parametrize(
    ("wind_mph", "load_lb", "expected", "expect_load_reason"),
    [
        # Wind >= 55 -> no_travel for any load
        (55.0, 0, RiskLevel.NO_TRAVEL, False),
        (60.0, 80_000, RiskLevel.NO_TRAVEL, False),
        # Wind 45-54 and load > 30,000 -> no_travel (30,000 does not trigger)
        (45.0, 30_000, RiskLevel.SEVERE, False),
        (45.0, 30_001, RiskLevel.NO_TRAVEL, True),
        (47.0, 34_000, RiskLevel.NO_TRAVEL, True),
        (54.9, 30_000, RiskLevel.SEVERE, False),
        (54.9, 30_001, RiskLevel.NO_TRAVEL, True),
        # Wind 35-44 and load > 40,000 -> at least severe (40,000 does not trigger)
        (35.0, 40_000, RiskLevel.HIGH, False),
        (35.0, 40_001, RiskLevel.SEVERE, True),
        (44.9, 40_000, RiskLevel.HIGH, False),
        (44.9, 45_000, RiskLevel.SEVERE, True),
    ],
)
def test_load_rules(
    wind_mph: float,
    load_lb: int,
    expected: RiskLevel,
    expect_load_reason: bool,
) -> None:
    """Load rules trigger strictly above 30,000 and 40,000 lb and format reasons."""
    result = classify_checkpoint(wind_mph=wind_mph, rain_in_hr=0.0, snow_in_hr=0.0, load_lb=load_lb)
    assert result.level == expected
    assert result.score == int(expected)
    if expect_load_reason:
        assert any("load →" in reason for reason in result.reasons)


def test_combined_condition_takes_max() -> None:
    """Combined conditions return the maximum RiskLevel across all factors."""
    result = classify_checkpoint(wind_mph=26.0, rain_in_hr=0.30, snow_in_hr=2.5, load_lb=20_000)
    assert result.level == RiskLevel.SEVERE
    assert result.score == 3
    assert len(result.reasons) == 3


def test_load_rule_never_lowers_level() -> None:
    """A load rule proposing Severe never lowers an existing No Travel condition."""
    result = classify_checkpoint(wind_mph=38.0, rain_in_hr=1.20, snow_in_hr=0.0, load_lb=45_000)
    assert result.level == RiskLevel.NO_TRAVEL
    assert result.score == 4


def test_miles_by_level_and_average_risk_attribution() -> None:
    """Owned miles use half-intervals to neighbours and sum to total route distance."""
    checkpoints = [
        {"distance_miles": 0.0, "risk_level": "low", "risk_score": 0},       # owns 12.5
        {"distance_miles": 25.0, "risk_level": "moderate", "risk_score": 1}, # owns 25.0
        {"distance_miles": 50.0, "risk_level": "high", "risk_score": 2},     # owns 20.0
        {"distance_miles": 65.0, "risk_level": "severe", "risk_score": 3},   # owns 7.5
    ]
    by_level = miles_by_level(checkpoints)
    assert by_level == {
        "low": pytest.approx(12.5),
        "moderate": pytest.approx(25.0),
        "high": pytest.approx(20.0),
        "severe": pytest.approx(7.5),
        "no_travel": pytest.approx(0.0),
    }
    assert sum(by_level.values()) == pytest.approx(65.0)

    expected_avg = (12.5 * 0 + 25.0 * 1 + 20.0 * 2 + 7.5 * 3) / 65.0
    assert average_risk(checkpoints) == pytest.approx(expected_avg)


def test_single_checkpoint_and_empty_edge_cases() -> None:
    """Empty and single-checkpoint inputs return safe zeroed/exact summaries."""
    assert miles_by_level([]) == {
        "low": 0.0,
        "moderate": 0.0,
        "high": 0.0,
        "severe": 0.0,
        "no_travel": 0.0,
    }
    assert average_risk([]) == 0.0

    single = [{"distance_miles": 0.0, "risk_level": "high", "risk_score": 2}]
    assert miles_by_level(single) == {
        "low": 0.0,
        "moderate": 0.0,
        "high": 0.0,
        "severe": 0.0,
        "no_travel": 0.0,
    }
    assert average_risk(single) == pytest.approx(2.0)
