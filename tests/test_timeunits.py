from decimal import Decimal

import pytest

from aegis.core.timeunits import (
    FIRM_DEFAULT_RULE,
    RoundingRule,
    billable_minutes,
    hours_display,
    minutes_from_seconds,
)


@pytest.mark.parametrize(
    ("actual", "rule", "expected"),
    [
        (4, RoundingRule(6, "up"), 6),
        (7, RoundingRule(6, "up"), 12),
        (7, RoundingRule(6, "nearest"), 6),
        (9, RoundingRule(6, "nearest"), 12),
        (8, RoundingRule(6, "down"), 6),
        (16, RoundingRule(15, "up"), 30),
        (1, RoundingRule(6, "up", 15), 18),
        (1, RoundingRule(15, "up", 15), 15),
        (0, RoundingRule(6, "up", 15), 0),
        (60, RoundingRule(6, "up"), 60),
    ],
)
def test_billable_minutes(actual, rule, expected):
    assert billable_minutes(actual, rule) == expected


def test_negative_minutes():
    with pytest.raises(ValueError):
        billable_minutes(-1, FIRM_DEFAULT_RULE)


def test_rule_validation():
    with pytest.raises(ValueError):
        RoundingRule(0)
    with pytest.raises(ValueError):
        RoundingRule(61)
    with pytest.raises(ValueError):
        RoundingRule(6, "up", -1)


def test_hours_display():
    assert hours_display(10) == Decimal("0.17")
    assert hours_display(90) == Decimal("1.50")


def test_minutes_from_seconds():
    assert minutes_from_seconds(0) == 0
    assert minutes_from_seconds(60) == 1
    assert minutes_from_seconds(61) == 2
