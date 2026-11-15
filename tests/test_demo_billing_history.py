"""Demo billing history: 17 completed monthly bill runs (docs/demo-edition.md sections 7.1 and 7.2)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.demo.billing_history import NumberingKey, assign_invoice_numbers, build_billing_history
from aegis.demo.billing_setup_data import build_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.people import build_people
from aegis.demo.time_data import build_time
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
LATE_ANCHOR = date(2026, 11, 30)


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


def _key(day: date, matter: str, primary: bool, name: str) -> NumberingKey:
    return NumberingKey(uuid.uuid4(), day, matter, primary, name)


# ------------------------------------------------------------ pure numbering


def test_numbering_order_and_years() -> None:
    a = _key(date(2025, 12, 31), "M-2", True, "B")
    b = _key(date(2025, 12, 31), "M-1", False, "Z")
    c = _key(date(2025, 12, 31), "M-1", True, "Y")
    d = _key(date(2026, 1, 31), "M-1", True, "A")
    e = _key(date(2025, 11, 30), "M-9", True, "A")
    numbers, last = assign_invoice_numbers([a, b, c, d, e])
    assert [numbers[k.invoice_id] for k in (e, c, b, a, d)] == [
        "INV-25-1001",
        "INV-25-1002",
        "INV-25-1003",
        "INV-25-1004",
        "INV-26-1001",
    ]
    assert last == {2025: 1004, 2026: 1001}


def test_numbering_ties_by_client_name_and_empty() -> None:
    a = _key(date(2026, 3, 31), "M-1", True, "Beta")
    b = _key(date(2026, 3, 31), "M-1", True, "Alpha")
    numbers, last = assign_invoice_numbers([a, b])
    assert numbers[b.invoice_id] == "INV-26-1001"
    assert numbers[a.invoice_id] == "INV-26-1002"
    assert last == {2026: 1002}
    assert assign_invoice_numbers([]) == ({}, {})


# ------------------------------------------------------------ generated data


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


@pytest.fixture(scope="module")
def generated_late(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=LATE_ANCHOR)
        yield engine


def _check_history(engine: Engine, anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    m2_end = calendar.M1  # first day after M2

    runs = _rows(
        engine,
        "SELECT status, period_start, cut_off FROM bill_runs WHERE status = 'CLOSED' ORDER BY cut_off",
    )
    assert len(runs) == 17
    assert runs[0][1] == calendar.H
    assert runs[-1][1] == calendar.M2
    assert runs[-1][2] == calendar.M1 - timedelta(days=1)
    others = _rows(engine, "SELECT status, period_start FROM bill_runs WHERE status <> 'CLOSED'")
    assert others == [("OPEN", calendar.M1)]
    assert (
        _rows(
            engine,
            "SELECT count(*) FROM prebills p JOIN bill_runs r USING (bill_run_id)"
            " WHERE r.status = 'CLOSED' AND p.state <> 'FINALIZED'",
        )[0][0]
        == 0
    )

    bad_dates = _rows(
        engine,
        "SELECT 1 FROM invoices i JOIN bill_runs r USING (bill_run_id)"
        " WHERE i.status <> 'SENT' OR i.invoice_date <> r.cut_off"
        " OR i.sent_at IS NULL OR i.sent_via IS NULL"
        " OR (i.sent_at AT TIME ZONE 'America/New_York')::date"
        "    <> (r.cut_off + 8)"
        " OR i.period_end <> r.cut_off",
    )
    assert bad_dates == []
    assert _rows(engine, "SELECT count(*) FROM invoices")[0][0] > 0

    assert (
        _rows(
            engine,
            "SELECT count(*) FROM invoices i JOIN invoice_lines l USING (invoice_id)"
            " GROUP BY i.invoice_id, i.fees_total, i.expenses_total, i.adjustments_total, i.total"
            " HAVING sum(CASE WHEN l.source IN ('TIME','FLAT_FEE','HYBRID_FEE') THEN l.amount ELSE 0 END)"
            " <> i.fees_total"
            " OR sum(CASE WHEN l.source = 'EXPENSE' THEN l.amount ELSE 0 END) <> i.expenses_total"
            " OR sum(l.writedown_amount) <> i.adjustments_total"
            " OR i.fees_total + i.expenses_total - i.adjustments_total <> i.total",
        )
        == []
    )
    assert (
        _rows(
            engine,
            "SELECT 1 FROM invoices i LEFT JOIN invoice_lines l USING (invoice_id)"
            " WHERE l.invoice_id IS NULL",
        )
        == []
    )
    mismatched = _rows(
        engine,
        "SELECT p.prebill_id FROM prebills p JOIN invoices i"
        " ON i.bill_run_id = p.bill_run_id AND i.matter_id = p.matter_id"
        " GROUP BY p.prebill_id, p.fees_total, p.expenses_total, p.adjustments_total, p.total"
        " HAVING sum(i.fees_total) <> p.fees_total OR sum(i.expenses_total) <> p.expenses_total"
        " OR sum(i.adjustments_total) <> p.adjustments_total OR sum(i.total) <> p.total",
    )
    assert mismatched == []
    assert (
        _rows(
            engine,
            "SELECT 1 FROM prebills p JOIN bill_runs r ON r.bill_run_id = p.bill_run_id"
            " LEFT JOIN invoices i"
            " ON i.bill_run_id = p.bill_run_id AND i.matter_id = p.matter_id"
            " WHERE r.status = 'CLOSED' AND i.invoice_id IS NULL",
        )
        == []
    )

    for table, column, line_column in (
        ("time_entries", "entry_id", "time_entry_id"),
        ("expenses", "expense_id", "expense_id"),
    ):
        wrong = _rows(
            engine,
            f"SELECT t.{column} FROM {table} t"
            f" LEFT JOIN invoice_lines l ON l.{line_column} = t.{column}"
            f" LEFT JOIN (SELECT matter_id, count(*) AS n FROM matter_split_payers GROUP BY matter_id) s"
            f" ON s.matter_id = t.matter_id"
            f" GROUP BY t.{column}, t.status, s.n HAVING"
            f" (t.status = 'BILLED' AND (count(l.invoice_line_id) <> coalesce(s.n, 1)"
            f" OR count(DISTINCT l.invoice_id) <> coalesce(s.n, 1)))"
            f" OR (t.status <> 'BILLED' AND count(l.invoice_line_id) > 0)",
        )
        assert wrong == [], table
        assert _rows(engine, f"SELECT count(*) FROM {table} WHERE status = 'BILLED'")[0][0] > 0

    after = f"DATE '{m2_end}'"
    late_billed = _rows(
        engine,
        "SELECT 1 FROM time_entries t JOIN invoice_lines l ON l.time_entry_id = t.entry_id"
        " JOIN invoices i USING (invoice_id)"
        f" WHERE i.bill_run_id IS NOT NULL AND t.entry_date >= {after}"
        " UNION ALL SELECT 1 FROM expenses e JOIN invoice_lines l ON l.expense_id = e.expense_id"
        " JOIN invoices i USING (invoice_id)"
        f" WHERE i.bill_run_id IS NOT NULL AND e.expense_date >= {after}",
    )
    assert late_billed == []
    assert _rows(
        engine,
        f"SELECT 1 FROM time_entries WHERE status = 'RELEASED' AND entry_date >= {after} LIMIT 1",
    )
    assert (
        _rows(engine, f"SELECT 1 FROM invoices WHERE bill_run_id IS NOT NULL AND invoice_date >= {after}")
        == []
    )

    invoices = _rows(
        engine,
        "SELECT i.invoice_number, i.invoice_date, m.matter_number, i.split_percent, i.bill_to_client_id"
        " FROM invoices i JOIN matters m USING (matter_id)"
        " ORDER BY i.invoice_date, m.matter_number, i.split_percent DESC, i.bill_to_client_id",
    )
    per_year: dict[int, int] = {}
    for number, invoice_date, _matter, _percent, _client in invoices:
        per_year[invoice_date.year] = per_year.get(invoice_date.year, 1000) + 1
        assert number == f"INV-{invoice_date.year % 100:02d}-{per_year[invoice_date.year]:04d}"
    counters = _rows(engine, "SELECT year, last_number FROM invoice_number_counters ORDER BY year")
    assert counters == sorted(per_year.items())


def test_history_for_default_anchor(generated: Engine) -> None:
    _check_history(generated, ANCHOR)


def test_history_for_month_end_anchor(generated_late: Engine) -> None:
    _check_history(generated_late, LATE_ANCHOR)


def test_split_invoices_and_milestones(generated: Engine) -> None:
    splits = _rows(
        generated,
        "SELECT count(*) FROM invoices i JOIN matter_split_payers s ON s.matter_id = i.matter_id"
        " AND s.client_id = i.bill_to_client_id",
    )
    assert splits[0][0] > 0
    orphan = _rows(
        generated,
        "SELECT 1 FROM matter_fee_milestones WHERE billed_invoice_id IS NOT NULL AND billed_invoice_id"
        " NOT IN (SELECT invoice_id FROM invoices)",
    )
    assert orphan == []


OFF_CYCLE = (
    (-12, 4000, 6000, 0, 30),
    (-40, 6000, 9000, 31, 60),
    (-75, 9000, 13000, 61, 90),
    (-105, 2000, 4000, 91, 120),
    (-150, 1000, 2500, 121, 10_000),
)


def _check_off_cycle(engine: Engine, anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    rows = _rows(
        engine,
        "SELECT invoice_id, invoice_date, total, status, sent_via FROM invoices"
        " WHERE bill_run_id IS NULL ORDER BY invoice_date",
    )
    assert len(rows) == 5
    for (invoice_id, invoice_date, total, status, sent_via), (offset, low, high, near, far) in zip(
        rows, reversed(OFF_CYCLE), strict=True
    ):
        assert invoice_date == calendar.offset(offset)
        assert low <= total <= high
        assert (status, sent_via) == ("SENT", "EMAIL")
        assert near <= (anchor - invoice_date).days <= far
        assert (
            _rows(
                engine,
                "SELECT 1 FROM invoice_lines l LEFT JOIN time_entries t ON t.entry_id = l.time_entry_id"
                " WHERE l.invoice_id = :i AND l.source = 'TIME'"
                " AND (t.status <> 'BILLED' OR t.entry_date >= :d)",
                {"i": invoice_id, "d": invoice_date},
            )
            == []
        )
    shared = _rows(
        engine,
        "SELECT l.time_entry_id FROM invoice_lines l JOIN invoices i USING (invoice_id)"
        " WHERE l.time_entry_id IS NOT NULL GROUP BY l.time_entry_id HAVING count(*) > 1"
        " AND bool_or(i.bill_run_id IS NULL)",
    )
    assert shared == []


def test_off_cycle_invoices(generated: Engine, generated_late: Engine, pg_admin_url: str) -> None:
    _check_off_cycle(generated, ANCHOR)
    _check_off_cycle(generated_late, LATE_ANCHOR)
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=date(2026, 12, 1))
        _check_off_cycle(engine, date(2026, 12, 1))


@pytest.mark.parametrize(
    "anchor",
    [
        date(2026, 11, 1),
        date(2026, 11, 14),
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2027, 1, 4),
        date(2027, 3, 31),
    ],
)
def test_off_cycle_selection_for_anchors(anchor: date) -> None:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    time_data = build_time(SEED, calendar, people, clients)
    setup = build_billing_setup(SEED, calendar, people, clients)
    history = build_billing_history(SEED, calendar, people, clients, time_data, setup)
    off_cycle = sorted(
        (i for i in history.invoices if i["bill_run_id"] is None), key=lambda i: i["invoice_date"]
    )
    assert len(off_cycle) == 5
    for invoice, (offset, low, high, _near, _far) in zip(off_cycle, reversed(OFF_CYCLE), strict=True):
        assert invoice["invoice_date"] == calendar.offset(offset)
        assert low <= invoice["total"] <= high


def test_determinism(pg_admin_url: str) -> None:
    sql = (
        "SELECT i.invoice_number, i.total, i.fees_total, i.expenses_total, i.bill_to_client_id"
        " FROM invoices i ORDER BY i.invoice_number, i.bill_to_client_id"
    )
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        assert _rows(first, sql) == _rows(second, sql)
        sql_ids = "SELECT invoice_id, bill_run_id FROM invoices ORDER BY invoice_id"
        assert _rows(first, sql_ids) == _rows(second, sql_ids)
