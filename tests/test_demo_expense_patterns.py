"""Pure tests for the demo expense plans (docs/demo-edition.md section 5.3)."""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import aegis.demo.time_patterns as tp
from aegis.demo.dates import DemoCalendar, is_work_day
from aegis.demo.expense_patterns import LITIGATION_CODES, plan_expenses
from aegis.demo.time_patterns import MatterInfo

CAL = DemoCalendar(date(2026, 11, 13))
SEED = 2026

MATTERS = [
    MatterInfo("M-001", tp.CIVIL, "HOURLY", date(2024, 1, 10), None, ("EV",)),
    MatterInfo("M-002", tp.COMMERCIAL, "FLAT_FEE", date(2025, 3, 3), None, ("TW",)),
    MatterInfo("M-003", tp.ESTATE, "HOURLY", date(2025, 5, 14), date(2026, 6, 30), ("RH",)),
    MatterInfo("M-004", tp.EMPLOYMENT, "HOURLY", date(2025, 8, 20), None, ("TW",)),
    MatterInfo("M-005", tp.INSURANCE, "HOURLY", date(2025, 1, 6), None, ("RH",)),
    MatterInfo("M-006", tp.INJURY, "CONTINGENCY", date(2026, 2, 2), None, ("EV",)),
    MatterInfo("M-007", tp.PRO_BONO, "PRO_BONO", date(2025, 10, 1), None, ("GA",)),
]
AREA = {m.key: m.practice_area for m in MATTERS}
OPENED = {m.key: m for m in MATTERS}


def test_counts_per_matter_month() -> None:
    plans = plan_expenses(SEED, CAL, MATTERS)
    counts = Counter((p.matter, p.expense_date.year, p.expense_date.month) for p in plans)
    assert counts
    assert all(2 <= n <= 6 for n in counts.values())


def test_codes_by_practice_area() -> None:
    plans = plan_expenses(SEED, CAL, MATTERS)
    for p in plans:
        if AREA[p.matter] not in tp.CODED_AREAS:
            assert p.expense_code not in LITIGATION_CODES
        if p.expense_code == "E119":
            assert AREA[p.matter] in {tp.CIVIL, tp.INJURY}
        if p.expense_code == "E124":
            assert AREA[p.matter] == tp.ESTATE
    assert {"E101", "E107", "E112"} <= {p.expense_code for p in plans}


def test_amounts_kinds_and_descriptions() -> None:
    for p in plan_expenses(SEED, CAL, MATTERS):
        assert p.kind in {"HARD", "SOFT"}
        assert p.expense_code.startswith("E")
        assert p.description
        assert p.amount == (p.quantity * p.unit_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        assert p.amount.as_tuple().exponent == -2


def test_dates_within_matter_and_work_days() -> None:
    last = CAL.offset(-2)
    for p in plan_expenses(SEED, CAL, MATTERS):
        m = OPENED[p.matter]
        assert m.opened <= p.expense_date <= last
        assert m.closed is None or p.expense_date <= m.closed
        assert p.expense_date >= CAL.H
        assert is_work_day(p.expense_date)


def test_flat_fee_copying_not_billable() -> None:
    plans = plan_expenses(SEED, CAL, MATTERS)
    for p in plans:
        if p.matter == "M-002" and p.expense_code == "E101":
            assert not p.is_billable
    assert any(not p.is_billable for p in plans)


def test_determinism_and_seed_difference() -> None:
    assert plan_expenses(SEED, CAL, MATTERS) == plan_expenses(SEED, CAL, MATTERS)
    assert plan_expenses(SEED, CAL, MATTERS) != plan_expenses(SEED + 1, CAL, MATTERS)
