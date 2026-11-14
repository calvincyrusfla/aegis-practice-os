"""Money helpers: Decimal only, cents, ROUND_HALF_UP. Floats are never accepted."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
RATE_QUANTUM = Decimal("0.0001")

_FLOAT_MESSAGE = "Use Decimal or str for money, never float"


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, float):
        raise TypeError(_FLOAT_MESSAGE)
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            result = Decimal(value.strip() if isinstance(value, str) else value)
        except InvalidOperation:
            raise ValueError(f"Not a valid number: {value!r}") from None
    else:
        raise TypeError(f"Use Decimal, int or str for money, not {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"Not a valid number: {value!r}")
    return result


def to_money(value: Decimal | int | str) -> Decimal:
    """Quantize to whole cents, halves rounding away from zero."""
    return _to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def to_rate(value: Decimal | int | str) -> Decimal:
    """Quantize to 4 decimal places (hourly rates); must not be negative."""
    result = _to_decimal(value).quantize(RATE_QUANTUM, rounding=ROUND_HALF_UP)
    if result < 0:
        raise ValueError(f"A rate cannot be negative: {value!r}")
    return result


def amount_for_minutes(minutes: int, rate: Decimal) -> Decimal:
    """Amount for whole minutes at an hourly rate. Minutes are the source of truth."""
    if isinstance(minutes, bool) or not isinstance(minutes, int):
        raise TypeError("Minutes must be a whole number")
    if minutes < 0:
        raise ValueError("Minutes cannot be negative")
    return to_money(_to_decimal(rate) * minutes / 60)


def line_amount(quantity: Decimal | int | str, unit_price: Decimal | str) -> Decimal:
    """Amount for an expense line: quantity times unit price."""
    return to_money(_to_decimal(quantity) * _to_decimal(unit_price))


def percent_of(amount: Decimal | int | str, percent: Decimal | str) -> Decimal:
    """A percentage of an amount, in cents."""
    return to_money(_to_decimal(amount) * _to_decimal(percent) / 100)


def allocate(amount: Decimal, weights: Sequence[Decimal | int]) -> list[Decimal]:
    """Split an amount by weights; the parts always add up to the amount exactly.

    Uses the largest-remainder method; ties go to the earlier weight.
    """
    total_cents = int(to_money(amount).scaleb(2))
    values = [_to_decimal(w) for w in weights]
    total_weight = sum(values, Decimal(0))
    if total_weight <= 0:
        raise ValueError("The weights must add up to more than zero")

    sign = -1 if total_cents < 0 else 1
    cents = abs(total_cents)
    shares: list[int] = []
    remainders: list[Decimal] = []
    for w in values:
        exact = w * cents / total_weight
        floor = int(exact // 1)
        shares.append(floor)
        remainders.append(exact - floor)

    leftover = cents - sum(shares)
    order = sorted(range(len(values)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        shares[i] += 1
    return [Decimal(sign * s).scaleb(-2).quantize(CENT) for s in shares]


def format_usd(amount: Decimal | int | str) -> str:
    """Format as $1,234.50; negatives as -$1,234.50."""
    value = to_money(amount)
    text = f"${abs(value):,.2f}"
    return f"-{text}" if value < 0 else text
