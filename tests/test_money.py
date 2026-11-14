from decimal import Decimal

import pytest

from aegis.core.money import (
    allocate,
    amount_for_minutes,
    format_usd,
    line_amount,
    percent_of,
    to_money,
    to_rate,
)

D = Decimal


def test_to_money_half_up_away_from_zero():
    assert to_money("2.345") == D("2.35")
    assert to_money("-2.345") == D("-2.35")
    assert to_money(3) == D("3.00")


def test_float_raises():
    with pytest.raises(TypeError, match="never float"):
        to_money(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        to_rate(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        amount_for_minutes(10, 300.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        line_amount(1.0, "2")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        percent_of(1.0, "50")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        allocate(D("1.00"), [1.0, 1])  # type: ignore[list-item]


def test_invalid_string():
    with pytest.raises(ValueError, match="abc"):
        to_money("abc")


def test_to_rate():
    assert to_rate("300") == D("300.0000")
    with pytest.raises(ValueError):
        to_rate("-1")


def test_amount_for_minutes():
    assert amount_for_minutes(10, D("300.0000")) == D("50.00")
    assert amount_for_minutes(0, D("300")) == D("0.00")
    with pytest.raises(ValueError):
        amount_for_minutes(-1, D("300"))


def test_line_and_percent():
    assert line_amount("3", "1.115") == D("3.35")
    assert percent_of(D("100.00"), "50") == D("50.00")


def test_allocate_example():
    assert allocate(D("100.00"), [1, 1, 1]) == [D("33.34"), D("33.33"), D("33.33")]


def test_allocate_negative_and_errors():
    parts = allocate(D("-100.00"), [1, 1, 1])
    assert parts == [D("-33.34"), D("-33.33"), D("-33.33")]
    with pytest.raises(ValueError):
        allocate(D("10.00"), [0, 0])
    with pytest.raises(ValueError):
        allocate(D("10.00"), [])


@pytest.mark.parametrize("amount", ["0.01", "99.99", "-12.34", "1000.00"])
@pytest.mark.parametrize("weights", [[1, 1, 1], [3, 7], [D("0.5"), D("1.5"), 2], [1] * 7])
def test_allocate_sums_exactly(amount, weights):
    parts = allocate(D(amount), weights)
    assert sum(parts) == D(amount)
    assert len(parts) == len(weights)


def test_format_usd():
    assert format_usd(D("1234.5")) == "$1,234.50"
    assert format_usd(D("-1234.5")) == "-$1,234.50"
    assert format_usd(D("0")) == "$0.00"
