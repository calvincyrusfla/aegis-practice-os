"""Demo M1 bill run in progress and period locks (docs/demo-edition.md section 7.2)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from aegis.demo.dates import DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.time_data import S4_OVERRIDE_REASON
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
LATE_ANCHOR = date(2026, 11, 30)
OPEN_RUN = "SELECT bill_run_id FROM bill_runs WHERE status = 'OPEN'"


def _rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql)).all())


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


@pytest.fixture(scope="module")
def late(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=LATE_ANCHOR)
        yield engine


def _check_run(engine: Engine, anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    runs = _rows(
        engine,
        "SELECT r.period_start, r.cut_off, r.name, r.closed_at, u.full_name, "
        "(r.created_at AT TIME ZONE 'America/New_York'), "
        "(SELECT count(*) FROM invoices i WHERE i.bill_run_id = r.bill_run_id) "
        "FROM bill_runs r JOIN users u ON u.user_id = r.created_by WHERE r.status = 'OPEN'",
    )
    assert len(runs) == 1
    start, cut_off, name, closed_at, creator, created, invoice_count = runs[0]
    assert start == calendar.M1
    assert cut_off == calendar.M0 - timedelta(days=1)
    assert name == f"{calendar.M1:%B %Y} run"
    assert closed_at is None
    assert creator == "Hannah Kerr"
    assert created.date() == calendar.M0 and (created.hour, created.minute) == (9, 0)
    assert invoice_count == 0

    # One pre-bill per matter, states by position in matter-number order.
    prebills = _rows(
        engine,
        "SELECT m.matter_number, p.state, p.matter_id FROM prebills p "
        "JOIN matters m ON m.matter_id = p.matter_id "
        f"WHERE p.bill_run_id IN ({OPEN_RUN}) ORDER BY m.matter_number",
    )
    assert prebills
    assert len({p[0] for p in prebills}) == len(prebills)
    s4 = {
        row[0]
        for row in _rows(
            engine,
            "SELECT DISTINCT matter_id FROM time_entries "
            f"WHERE override_reason = '{S4_OVERRIDE_REASON}'",
        )
    }
    assert len(s4) == 1
    for position, (_number, state, matter_id) in enumerate(prebills):
        slot = position % 10
        expected = "ATTORNEY_REVIEW" if slot <= 3 else "READY" if slot <= 6 else "BUILT"
        if matter_id in s4:
            expected = "ATTORNEY_REVIEW"
        assert state == expected
    assert any(p[2] in s4 for p in prebills)

    periods = _rows(
        engine,
        "SELECT period_start, period_end, locked_at IS NOT NULL, locked_by IS NOT NULL "
        "FROM accounting_periods ORDER BY period_start",
    )
    assert len(periods) == 19
    assert periods[0][0] == calendar.H
    assert periods[-1][0] == calendar.M0
    assert all(p[2] and p[3] for p in periods[:17])
    assert not any(p[2] or p[3] for p in periods[17:])
    assert periods[16][0] == calendar.M2 and periods[17][0] == calendar.M1


def test_run_and_locks(generated: Engine) -> None:
    _check_run(generated, ANCHOR)


def test_run_and_locks_late_anchor(late: Engine) -> None:
    _check_run(late, LATE_ANCHOR)


def test_locked_by_managing_partner(generated: Engine) -> None:
    names = _rows(
        generated,
        "SELECT DISTINCT u.full_name FROM accounting_periods a JOIN users u ON u.user_id = a.locked_by",
    )
    assert names == [("Eleanor Vance",)]


def test_no_billed_or_draft_time_in_prebills(generated: Engine) -> None:
    bad = _rows(
        generated,
        "SELECT count(*) FROM prebill_lines l JOIN prebills p ON p.prebill_id = l.prebill_id "
        "JOIN time_entries t ON t.entry_id = l.time_entry_id "
        f"WHERE p.bill_run_id IN ({OPEN_RUN}) AND t.status <> 'RELEASED'",
    )
    assert bad == [(0,)]
    bad_expenses = _rows(
        generated,
        "SELECT count(*) FROM prebill_lines l JOIN prebills p ON p.prebill_id = l.prebill_id "
        "JOIN expenses e ON e.expense_id = l.expense_id "
        f"WHERE p.bill_run_id IN ({OPEN_RUN}) AND e.status <> 'RELEASED'",
    )
    assert bad_expenses == [(0,)]


def test_prebill_totals_add_up(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT p.fees_total, p.expenses_total, p.adjustments_total, p.total, "
        "coalesce(sum(l.amount) FILTER (WHERE l.included AND l.source <> 'EXPENSE'), 0), "
        "coalesce(sum(l.amount) FILTER (WHERE l.included AND l.source = 'EXPENSE'), 0), "
        "coalesce(sum(l.writedown_amount) FILTER (WHERE l.included), 0) "
        "FROM prebills p LEFT JOIN prebill_lines l ON l.prebill_id = p.prebill_id "
        f"WHERE p.bill_run_id IN ({OPEN_RUN}) GROUP BY p.prebill_id",
    )
    assert rows
    for fees, expenses, adjustments, total, line_fees, line_expenses, line_adjustments in rows:
        assert fees == line_fees
        assert expenses == line_expenses
        assert adjustments == line_adjustments
        assert total == fees + expenses - adjustments


def _insert_time_entry(engine: Engine, entry_date: date) -> None:
    columns = [
        name
        for (name,) in _rows(
            engine,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'time_entries' ORDER BY ordinal_position",
        )
    ]
    select_list = ", ".join(
        "gen_random_uuid()" if c == "entry_id" else ":d" if c == "entry_date" else c for c in columns
    )
    with engine.connect() as connection:
        try:
            connection.execute(
                text(
                    f"INSERT INTO time_entries ({', '.join(columns)}) SELECT {select_list} "
                    "FROM time_entries WHERE status = 'RELEASED' ORDER BY entry_id LIMIT 1"
                ),
                {"d": entry_date},
            )
        finally:
            connection.rollback()


def test_locked_period_refuses_time(generated: Engine) -> None:
    calendar = DemoCalendar(ANCHOR)
    with pytest.raises(DBAPIError, match="PERIOD_LOCKED"):
        _insert_time_entry(generated, calendar.M2.replace(day=15))
    _insert_time_entry(generated, calendar.M1.replace(day=15))


def _table(engine: Engine, table: str) -> list[tuple[str, ...]]:
    columns = [
        name
        for (name,) in _rows(
            engine,
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
            f"AND table_name = '{table}' AND column_name NOT IN ('created_at', 'updated_at') "
            "ORDER BY column_name",
        )
    ]
    rows = _rows(engine, f"SELECT {', '.join(columns)} FROM {table}")
    return sorted(tuple(str(value) for value in row) for row in rows)


def test_determinism(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        for table in ("accounting_periods", "bill_runs", "prebills", "prebill_lines"):
            assert _table(first, table) == _table(second, table)
            assert _table(first, table)
