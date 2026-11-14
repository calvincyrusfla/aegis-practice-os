"""Time rounding rules. Time is stored as whole minutes; hours are display only."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal


@dataclass(frozen=True)
class RoundingRule:
    increment_minutes: int = 6
    mode: Literal["up", "nearest", "down"] = "up"
    minimum_minutes: int = 0

    def __post_init__(self) -> None:
        if not 1 <= self.increment_minutes <= 60:
            raise ValueError("The rounding increment must be between 1 and 60 minutes")
        if self.mode not in ("up", "nearest", "down"):
            raise ValueError("The rounding mode must be 'up', 'nearest' or 'down'")
        if self.minimum_minutes < 0:
            raise ValueError("The minimum minutes cannot be negative")


FIRM_DEFAULT_RULE = RoundingRule(6, "up", 0)


def _round_up(minutes: int, increment: int) -> int:
    return -(-minutes // increment) * increment


def billable_minutes(actual_minutes: int, rule: RoundingRule) -> int:
    """Minutes to bill for the minutes actually worked. No work means no charge."""
    if actual_minutes < 0:
        raise ValueError("Minutes cannot be negative")
    if actual_minutes == 0:
        return 0
    inc = rule.increment_minutes
    if rule.mode == "up":
        result = _round_up(actual_minutes, inc)
    elif rule.mode == "down":
        result = actual_minutes // inc * inc
    else:
        result = (2 * actual_minutes + inc) // (2 * inc) * inc
    if result < rule.minimum_minutes:
        result = _round_up(rule.minimum_minutes, inc)
    return result


def hours_display(minutes: int) -> Decimal:
    """Hours for display only (never for amounts)."""
    return (Decimal(minutes) / 60).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def minutes_from_seconds(seconds: int) -> int:
    """Whole minutes, rounded up (for timers)."""
    if seconds < 0:
        raise ValueError("Seconds cannot be negative")
    return -(-seconds // 60)
