"""Demo billing setup (docs/demo-edition.md sections 6.2, 6.3 and 7)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.demo.dates import DemoCalendar
from aegis.demo.generate import generate
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

SEED = 2026


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


def _rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql)).all())


def test_every_matter_has_terms(generated: Engine) -> None:
    assert _rows(generated, "SELECT count(*) FROM matters")[0][0] == 90
    assert _rows(generated, "SELECT count(*) FROM matter_billing_terms")[0][0] == 90
    missing = _rows(
        generated,
        "SELECT 1 FROM matters m LEFT JOIN matter_billing_terms t USING (matter_id)"
        " WHERE t.matter_id IS NULL",
    )
    assert missing == []


def test_flat_fee_terms_and_milestones(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT m.practice_area, t.flat_fee_amount, t.flat_fee_bill_on, t.matter_id"
        " FROM matters m JOIN matter_billing_terms t USING (matter_id)"
        " WHERE m.billing_arrangement = 'FLAT_FEE'",
    )
    assert len(rows) == 6
    estate = [r for r in rows if r[0] == "Estate and probate"]
    formation = [r for r in rows if r[0] == "Commercial transactions"]
    assert len(estate) == 4 and len(formation) == 2
    for _, amount, bill_on, matter_id in estate:
        assert Decimal("3500.00") <= amount <= Decimal("6500.00")
        assert bill_on == "MILESTONES"
        milestones = _rows(
            generated,
            f"SELECT amount, sequence FROM matter_fee_milestones WHERE matter_id = '{matter_id}'"
            " ORDER BY sequence",
        )
        assert len(milestones) in (2, 3)
        assert [m[1] for m in milestones] == list(range(1, len(milestones) + 1))
        assert sum(m[0] for m in milestones) == amount
    for _, amount, bill_on, matter_id in formation:
        assert Decimal("2500.00") <= amount <= Decimal("4000.00")
        assert bill_on == "OPENING"
        sql = f"SELECT count(*) FROM matter_fee_milestones WHERE matter_id = '{matter_id}'"
        assert _rows(generated, sql)[0][0] == 0


def test_hybrid_terms(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT t.hybrid_monthly_amount, t.hybrid_included_minutes"
        " FROM matters m JOIN matter_billing_terms t USING (matter_id)"
        " WHERE m.billing_arrangement = 'HYBRID'",
    )
    assert len(rows) == 4
    for amount, minutes in rows:
        assert Decimal("2500.00") <= amount <= Decimal("6000.00")
        assert 600 <= minutes <= 1200


def test_layout_trust_consent_and_budgets(generated: Engine) -> None:
    layouts = _rows(generated, "SELECT DISTINCT invoice_layout FROM matter_billing_terms")
    assert layouts == [("STANDARD_DETAIL",)]
    insurance = _rows(
        generated,
        "SELECT DISTINCT t.trust_apply_consent FROM matters m JOIN matter_billing_terms t USING (matter_id)"
        " WHERE m.practice_area = 'Insurance defense'",
    )
    assert insurance == [("NO",)]
    evergreen = _rows(
        generated,
        "SELECT m.practice_area, count(*) FROM matters m JOIN matter_billing_terms t USING (matter_id)"
        " WHERE t.trust_apply_consent = 'YES' GROUP BY 1 ORDER BY 1",
    )
    assert evergreen == [
        ("Commercial transactions", 2),
        ("Employment", 3),
        ("General civil litigation", 3),
    ]
    budgets = _rows(
        generated, "SELECT budget_amount FROM matter_billing_terms WHERE budget_amount IS NOT NULL"
    )
    assert len(budgets) == 6
    assert all(Decimal("40000.00") <= b[0] <= Decimal("120000.00") for b in budgets)


def test_split_payers(generated: Engine) -> None:
    totals = _rows(
        generated, "SELECT matter_id, sum(percent), count(*) FROM matter_split_payers GROUP BY matter_id"
    )
    assert len(totals) == 4
    assert all(total == Decimal("100.00") and count == 2 for _, total, count in totals)
    rows = _rows(
        generated,
        "SELECT c.legal_name, s.percent, s.is_primary FROM matter_split_payers s"
        " JOIN clients c USING (client_id) ORDER BY s.matter_id, s.percent DESC",
    )
    assert [r[0] for r in rows[::2]] == ["Harborline Mutual Insurance"] * 4
    assert all(r[1] == Decimal("80.00") and r[2] for r in rows[::2])
    assert all(r[1] == Decimal("20.00") and not r[2] for r in rows[1::2])


def test_fee_cap(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT m.fee_cap_amount FROM matters m JOIN clients c USING (client_id)"
        " WHERE c.legal_name = 'Linden Row Properties' AND m.fee_cap_amount IS NOT NULL",
    )
    assert rows == [(Decimal("25000.00"),)]


def test_expenses(generated: Engine) -> None:
    count = _rows(generated, "SELECT count(*) FROM expenses")[0][0]
    assert count > 0
    statuses = {s for (s,) in _rows(generated, "SELECT DISTINCT status FROM expenses")}
    assert statuses == {"RELEASED", "BILLED"}
    late = _rows(generated, f"SELECT 1 FROM expenses WHERE expense_date >= DATE '{ANCHOR}' - 1")
    assert late == []
    m2_end = DemoCalendar(ANCHOR).M1  # first day after M2
    late_billed = _rows(
        generated, f"SELECT 1 FROM expenses WHERE status = 'BILLED' AND expense_date >= DATE '{m2_end}'"
    )
    assert late_billed == []
    for amount, quantity, unit_cost in _rows(generated, "SELECT amount, quantity, unit_cost FROM expenses"):
        assert amount == (quantity * unit_cost).quantize(Decimal("0.01"), rounding="ROUND_HALF_UP")


def test_determinism_and_reset_time(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        started = time.perf_counter()
        generate(first, seed=SEED, anchor=ANCHOR)
        elapsed = time.perf_counter() - started
        generate(second, seed=SEED, anchor=ANCHOR)
        print(f"demo generate took {elapsed:.1f} seconds")
        assert elapsed < 60
        for table in (
            "matter_billing_terms",
            "matter_fee_milestones",
            "matter_split_payers",
            "expenses",
        ):
            names = [
                name
                for (name,) in _rows(
                    first,
                    "SELECT column_name FROM information_schema.columns"
                    f" WHERE table_schema = 'public' AND table_name = '{table}'"
                    " ORDER BY ordinal_position",
                )
            ]
            columns = [f'"{name}"' for name in names if name != "updated_at"]
            sql = f'SELECT {", ".join(columns)} FROM "{table}" ORDER BY 1, 2'
            assert _rows(first, sql) == _rows(second, sql)
