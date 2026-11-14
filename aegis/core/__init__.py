"""Dependency-free core library: money, time rounding and IDs."""

from aegis.core.ids import is_uuid7, uuid7, uuid7_datetime
from aegis.core.money import (
    CENT,
    RATE_QUANTUM,
    allocate,
    amount_for_minutes,
    format_usd,
    line_amount,
    percent_of,
    to_money,
    to_rate,
)
from aegis.core.timeunits import (
    FIRM_DEFAULT_RULE,
    RoundingRule,
    billable_minutes,
    hours_display,
    minutes_from_seconds,
)

__all__ = [
    "CENT",
    "FIRM_DEFAULT_RULE",
    "RATE_QUANTUM",
    "RoundingRule",
    "allocate",
    "amount_for_minutes",
    "billable_minutes",
    "format_usd",
    "hours_display",
    "is_uuid7",
    "line_amount",
    "minutes_from_seconds",
    "percent_of",
    "to_money",
    "to_rate",
    "uuid7",
    "uuid7_datetime",
]
