"""Tests for the pure closing statement calculator and payout check."""

from decimal import Decimal

import pytest

from aegis.errors import AegisError
from aegis.settlements import (
    LineKind,
    Payee,
    PayeeKind,
    build_statement,
    check_payout,
    remaining_for_line,
)

D = Decimal


def _s10_payees() -> list[Payee]:
    return [
        Payee(PayeeKind.LIEN, "Bayview Regional Clinic", "Medical lien", D("6200.00")),
        Payee(PayeeKind.COST, "Case costs", "Filing and expert costs", D("2418.60")),
    ]


def test_s10_numbers() -> None:
    st = build_statement(
        D("150000.00"), fee_percent=D("33.3333"), payees=_s10_payees(), client_name="Client One"
    )
    assert st.fee_basis == "PERCENT"
    assert st.fee_amount == D("49999.95")
    assert st.client_net == D("91381.45")
    kinds = [line.kind for line in st.lines]
    assert kinds == [LineKind.FEE, LineKind.COST, LineKind.LIEN, LineKind.CLIENT_NET]
    assert st.lines[0].description == "Attorney's fee, 33.3333% of the gross settlement"
    assert st.lines[2].payee == "Bayview Regional Clinic"
    assert st.lines[-1].payee == "Client One"
    assert [line.sort_order for line in st.lines] == [1, 2, 3, 4]
    assert sum(line.amount for line in st.lines) == st.gross


def test_fixed_fee() -> None:
    st = build_statement("10000", fee_amount="2500", client_name="Client Two")
    assert st.fee_basis == "FIXED"
    assert st.fee_percent is None
    assert st.lines[0].description == "Attorney's fee (fixed)"
    assert st.client_net == D("7500.00")


def test_percent_text_trims_zeros() -> None:
    st = build_statement(D("1000.00"), fee_percent="30.0000", client_name="C")
    assert st.lines[0].description == "Attorney's fee, 30% of the gross settlement"


def test_rounding_half_up_and_lines_sum() -> None:
    st = build_statement(D("100.05"), fee_percent=D("33.33"), client_name="C")
    assert st.fee_amount == D("33.35")
    assert st.client_net == D("66.70")
    assert sum(line.amount for line in st.lines) == D("100.05")


def test_fee_basis_needs_exactly_one() -> None:
    with pytest.raises(AegisError) as both:
        build_statement(D("100"), fee_percent=D("10"), fee_amount=D("5"), client_name="C")
    assert both.value.code == "FEE_BASIS"
    with pytest.raises(AegisError) as neither:
        build_statement(D("100"), client_name="C")
    assert neither.value.code == "FEE_BASIS"


def test_negative_net() -> None:
    payees = [Payee(PayeeKind.LIEN, "Bayview Regional Clinic", "Lien", D("60.00"))]
    with pytest.raises(AegisError) as err:
        build_statement(D("100.00"), fee_percent=D("50"), payees=payees, client_name="C")
    assert err.value.code == "NEGATIVE_NET"


def test_zero_net_is_allowed() -> None:
    st = build_statement(D("100.00"), fee_percent=D("100"), client_name="C")
    assert st.client_net == D("0.00")


def test_remaining_counts_pending_and_approved_only() -> None:
    existing = [
        ("PENDING", D("1000.00")),
        ("APPROVED", D("500.00")),
        ("REJECTED", D("700.00")),
        ("CANCELLED", D("300.00")),
    ]
    assert remaining_for_line(D("2000.00"), existing) == D("500.00")
    assert remaining_for_line(D("2000.00"), []) == D("2000.00")


def test_check_payout() -> None:
    existing = [("APPROVED", D("1500.00")), ("REJECTED", D("900.00"))]
    assert check_payout(D("2000.00"), existing, D("500.00")) == D("0.00")
    with pytest.raises(AegisError) as err:
        check_payout(D("2000.00"), existing, D("500.01"))
    assert err.value.code == "SETTLEMENT_LINE_EXCEEDED"


def test_rejected_and_cancelled_free_the_line() -> None:
    existing = [("REJECTED", D("2000.00")), ("CANCELLED", D("2000.00"))]
    assert check_payout(D("2000.00"), existing, D("2000.00")) == D("0.00")
