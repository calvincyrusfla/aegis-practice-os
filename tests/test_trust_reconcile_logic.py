"""Tests for the pure three-way reconciliation logic."""

from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from decimal import Decimal

from aegis.trust.reconcile import (
    LedgerItem,
    StatementLine,
    match_lines,
    simulate_statement,
    three_way,
)

START = date(2026, 3, 1)
END = date(2026, 3, 31)
CLIENT = uuid.UUID(int=1)


def item(
    n: int,
    amount: str,
    on: date,
    *,
    entry_type: str | None = None,
    ref: str | None = None,
    matter: int = 100,
    who: str | None = "Payee",
) -> LedgerItem:
    amt = Decimal(amount)
    kind = entry_type or ("DEPOSIT" if amt > 0 else "DISBURSEMENT")
    return LedgerItem(
        entry_id=uuid.UUID(int=1000 + n),
        matter_id=uuid.UUID(int=matter),
        client_id=CLIENT,
        entry_type=kind,
        amount=amt,
        transaction_date=on,
        cleared_on=None,
        reference=ref,
        payor_payee=who,
    )


def line(n: int, amount: str, on: date, ref: str | None = None, desc: str = "Bank line") -> StatementLine:
    return StatementLine(uuid.UUID(int=5000 + n), on, Decimal(amount), desc, ref)


def test_outstanding_deposit_and_check_reconcile_to_zero() -> None:
    ledger = [
        item(1, "1000.00", date(2026, 3, 2), ref="WIRE 1"),
        item(2, "-200.00", date(2026, 3, 5), ref="CHECK 11"),
        item(3, "500.00", date(2026, 3, 30), ref="CHECK 12"),  # deposit not yet on statement
        item(4, "-100.00", date(2026, 3, 29), ref="CHECK 13"),  # check not yet cashed
    ]
    lines = [line(1, "1000.00", date(2026, 3, 2), "WIRE 1"), line(2, "-200.00", date(2026, 3, 8), "CHECK 11")]
    matching = match_lines(ledger, lines, END)
    result = three_way(END, Decimal("800.00"), ledger, matching)
    assert result.outstanding_deposits == Decimal("500.00")
    assert result.outstanding_checks == Decimal("100.00")
    assert result.adjusted_bank_balance == Decimal("1200.00")
    assert result.journal_balance == Decimal("1200.00")
    assert result.client_ledger_total == Decimal("1200.00")
    assert result.difference == Decimal("0.00")


def test_missing_ledger_entry_shows_difference_and_names_line() -> None:
    ledger = [item(1, "1000.00", date(2026, 3, 2), ref="WIRE 1")]
    lines = [
        line(1, "1000.00", date(2026, 3, 2), "WIRE 1"),
        line(2, "250.00", date(2026, 3, 9), desc="Mystery deposit"),
    ]
    matching = match_lines(ledger, lines, END)
    result = three_way(END, Decimal("1250.00"), ledger, matching)
    assert result.difference == Decimal("250.00")
    assert any("Mystery deposit" in text for text in result.explanations)


def test_negative_matter_is_reported() -> None:
    ledger = [
        item(1, "300.00", date(2026, 3, 2), matter=100),
        item(2, "-50.00", date(2026, 3, 3), matter=200),
    ]
    lines = [line(1, "300.00", date(2026, 3, 2)), line(2, "-50.00", date(2026, 3, 3))]
    result = three_way(END, Decimal("250.00"), ledger, match_lines(ledger, lines, END))
    assert result.per_matter[uuid.UUID(int=200)] == Decimal("-50.00")
    assert result.difference == Decimal("0.00")
    assert any(str(uuid.UUID(int=200)) in text and "negative" in text for text in result.explanations)


def test_matching_prefers_reference() -> None:
    a = item(1, "100.00", date(2026, 3, 10), ref="CHECK 1")
    b = item(2, "100.00", date(2026, 3, 12), ref="CHECK 2")
    ln = line(1, "100.00", date(2026, 3, 12), "CHECK 1")  # nearest date is b, reference says a
    matching = match_lines([a, b], [ln], END)
    assert matching.matches == [(ln.line_id, a.entry_id)]
    assert matching.unmatched_entries == [b]
    assert matching.unmatched_lines == []


def test_matching_nearest_date_within_window_and_once_only() -> None:
    near = item(1, "75.00", date(2026, 3, 10))
    far = item(2, "75.00", date(2026, 3, 5))
    first = line(1, "75.00", date(2026, 3, 12))
    second = line(2, "75.00", date(2026, 3, 13))
    matching = match_lines([near, far], [first, second], END)
    assert matching.matches == [(first.line_id, near.entry_id), (second.line_id, far.entry_id)]
    too_far = line(3, "75.00", date(2026, 3, 30))
    again = match_lines([far], [too_far], END)
    assert again.matches == []
    assert again.unmatched_lines == [too_far]


def test_matching_ignores_entries_after_period_end_and_other_amounts() -> None:
    late = item(1, "10.00", date(2026, 4, 1))
    other = item(2, "11.00", date(2026, 3, 30))
    matching = match_lines([late, other], [line(1, "10.00", date(2026, 3, 31))], END)
    assert matching.matches == []
    assert matching.unmatched_entries == [other]


def test_simulate_statement_lags_and_outstanding() -> None:
    ledger = [
        item(1, "100.00", date(2026, 3, 10), ref="CHECK 1"),
        item(2, "100.00", date(2026, 3, 10), ref="ACH 2"),
        item(3, "100.00", date(2026, 3, 10), ref="WIRE 3"),
        item(4, "-40.00", date(2026, 3, 10), ref="CHECK 4"),
        item(5, "-30.00", date(2026, 3, 10), entry_type="TRANSFER_OUT"),
        item(6, "100.00", date(2026, 3, 30), ref="CHECK 5"),  # posts April 1
    ]
    lines, closing = simulate_statement(ledger, START, END, Decimal("0"), {})
    posted = {ln.reference or ln.description: ln.posted_on for ln in lines}
    assert posted["CHECK 1"] == date(2026, 3, 12)
    assert posted["ACH 2"] == date(2026, 3, 11)
    assert posted["WIRE 3"] == date(2026, 3, 10)
    assert posted["CHECK 4"] == date(2026, 3, 13)
    assert len(lines) == 5
    assert closing == Decimal("230.00")
    assert simulate_statement(ledger, START, END, Decimal("0"), {}) == (lines, closing)


def test_reversal_offsets_original() -> None:
    original = item(1, "100.00", date(2026, 3, 10), ref="WIRE 1")
    reversal = item(2, "-100.00", date(2026, 3, 10), entry_type="REVERSAL", ref="WIRE 1")
    lines, closing = simulate_statement([original, reversal], START, END, Decimal("0"), {"WIRE": 0})
    assert len(lines) == 2
    assert closing == Decimal("0.00")


def test_seeded_random_months_reconcile_to_zero() -> None:
    methods = ["CHECK", "ACH", "WIRE", "CASH"]
    for seed in range(1000):
        rng = random.Random(seed)
        ledger: list[LedgerItem] = []
        for n in range(rng.randint(1, 25)):
            on = START + timedelta(days=rng.randint(0, 30))
            cents = Decimal(rng.randint(1, 500_000)) / 100
            matter = rng.randint(1, 4)
            if rng.random() < 0.55:
                ledger.append(item(n, str(cents), on, ref=f"{rng.choice(methods)} {n}", matter=matter))
            elif rng.random() < 0.5:
                ledger.append(item(n, str(-cents), on, ref=f"CHECK {n}", matter=matter))
            else:
                kind = rng.choice(["TRANSFER_OUT", "INVOICE_APPLICATION"])
                ledger.append(item(n, str(-cents), on, entry_type=kind, ref=f"INT {n}", matter=matter))
        lines, closing = simulate_statement(ledger, START, END, Decimal("0.00"), {})
        result = three_way(END, closing, ledger, match_lines(ledger, lines, END))
        assert result.difference == Decimal("0.00"), seed
        assert result.adjusted_bank_balance == result.journal_balance == result.client_ledger_total
