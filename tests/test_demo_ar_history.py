"""Demo A/R history: payments, off-cycle states, late and returned payments, the courtesy credit.

docs/demo-edition.md sections 7.2 (last paragraph) and 7.4.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.ar.aging import BUCKETS, bucket_for
from aegis.demo.ar_history import (
    COURTESY_NOTE,
    DISPUTE_REASON,
    RETURN_REASON,
    build_ar_history,
)
from aegis.demo.billing_history import build_billing_history
from aegis.demo.billing_setup_data import build_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.people import build_people
from aegis.demo.time_data import build_time
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
FIRST_ANCHOR = date(2026, 11, 14)
LATE_ANCHOR = date(2026, 11, 30)
LOCAL_SENT = "(i.sent_at AT TIME ZONE 'America/New_York')::date"


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=FIRST_ANCHOR)
        yield engine


@pytest.fixture(scope="module")
def generated_late(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=LATE_ANCHOR)
        yield engine


# ------------------------------------------------------------ pure build


def test_build_is_deterministic() -> None:
    calendar = DemoCalendar(ANCHOR)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    time_data = build_time(SEED, calendar, people, clients)
    setup = build_billing_setup(SEED, calendar, people, clients)
    history = build_billing_history(SEED, calendar, people, clients, time_data, setup)
    first = build_ar_history(SEED, calendar, people, clients, history)
    second = build_ar_history(SEED, calendar, people, clients, history)
    assert first == second
    assert first.payments and first.payment_applications
    assert len(first.returns) == 1
    ids = [p["payment_id"] for p in first.payments]
    ids += [a["application_id"] for a in first.payment_applications]
    assert len(ids) == len(set(ids))
    paid = {p["payment_id"]: p["amount"] for p in first.payments}
    applied: dict[Any, Decimal] = {}
    for application in first.payment_applications:
        applied[application["payment_id"]] = applied.get(application["payment_id"], Decimal(0)) + (
            application["amount"]
        )
    assert applied == paid


# ------------------------------------------------------------ generated data


def _check_run_payments(engine: Engine, calendar: DemoCalendar) -> None:
    # Received money per invoice (client payments, not trust) and the date of the last application;
    # evergreen invoices are paid wholly or partly from trust.
    paid = {
        row[0]: (row[1], row[2])
        for row in _rows(
            engine,
            "SELECT a.invoice_id, sum(a.amount), max(a.applied_on) FROM payment_applications a"
            " JOIN payments p USING (payment_id) WHERE p.status = 'RECEIVED' AND p.method <> 'TRUST'"
            " GROUP BY a.invoice_id",
        )
    }
    from_trust = {
        row[0]: row[1]
        for row in _rows(
            engine,
            "SELECT a.invoice_id, sum(a.amount) FROM payment_applications a"
            " JOIN payments p USING (payment_id) WHERE p.method = 'TRUST' GROUP BY a.invoice_id",
        )
    }
    earlier = _rows(
        engine,
        f"SELECT i.invoice_id, i.total, i.invoice_date, {LOCAL_SENT} FROM invoices i"
        " WHERE i.bill_run_id IS NOT NULL AND i.invoice_date < :m2",
        {"m2": calendar.M2},
    )
    assert earlier
    late = []
    for invoice_id, total, invoice_date, sent_on in earlier:
        if total <= 0:
            continue
        trust = from_trust.get(invoice_id, Decimal("0.00"))
        if invoice_id not in paid:
            assert trust == total
            continue
        amount, last = paid[invoice_id]
        assert amount + trust == total
        if last - invoice_date == timedelta(days=95):
            late.append(invoice_id)
        else:
            assert 10 <= (last - sent_on).days <= 45, invoice_id
    assert len(late) == 1
    late_row = _rows(
        engine,
        "SELECT i.split_percent, c.legal_name FROM invoices i"
        " JOIN clients c ON c.client_id = i.bill_to_client_id WHERE i.invoice_id = :id",
        {"id": late[0]},
    )[0]
    assert late_row[0] == Decimal("100.00")
    assert "Harborline" not in late_row[1]

    m2_run = _rows(
        engine,
        f"SELECT i.invoice_id, i.total, {LOCAL_SENT} FROM invoices i"
        " WHERE i.bill_run_id IS NOT NULL AND i.invoice_date >= :m2 ORDER BY i.invoice_number",
        {"m2": calendar.M2},
    )
    assert m2_run
    cut = int(len(m2_run) * Decimal("0.6"))
    for invoice_id, total, sent_on in m2_run[:cut]:
        if total <= 0:
            continue
        trust = from_trust.get(invoice_id, Decimal("0.00"))
        if invoice_id not in paid:
            assert trust == total
            continue
        amount, last = paid[invoice_id]
        assert amount + trust == total
        assert 10 <= (last - sent_on).days <= 30 or last == calendar.offset(-1)
        assert last <= calendar.offset(-1)
    for invoice_id, _, _ in m2_run[cut:]:
        assert invoice_id not in paid


def _check_off_cycle(engine: Engine, calendar: DemoCalendar) -> None:
    rows = _rows(
        engine,
        "SELECT invoice_date, invoice_id, total, aegis_invoice_balance(invoice_id) FROM invoices"
        " WHERE bill_run_id IS NULL ORDER BY invoice_date",
    )
    by_offset = {(row[0] - calendar.A).days: row for row in rows}
    assert sorted(by_offset) == [-150, -105, -75, -40, -12]

    def invoice_rows(table: str, columns: str, offset: int) -> list[Any]:
        return _rows(
            engine,
            f"SELECT {columns} FROM {table} WHERE invoice_id = :id ORDER BY 1",
            {"id": by_offset[offset][1]},
        )

    for offset in (-150, -105, -75, -12):
        _, _, total, balance = by_offset[offset]
        assert balance == total
        assert invoice_rows("payment_applications", "applied_on", offset) == []
    _, _, total, balance = by_offset[-40]
    assert balance == total - Decimal("3000.00")
    applied = _rows(
        engine,
        "SELECT p.received_on, p.method, p.amount, p.status, a.amount, a.applied_on"
        " FROM payment_applications a JOIN payments p USING (payment_id) WHERE a.invoice_id = :id",
        {"id": by_offset[-40][1]},
    )
    day = calendar.offset(-20)
    assert applied == [(day, "CHECK", Decimal("3000.00"), "RECEIVED", Decimal("3000.00"), day)]

    for offset in (-150, -105, -40, -12):
        assert invoice_rows("invoice_disputes", "opened_on", offset) == []
    assert invoice_rows("invoice_disputes", "opened_on, reason, status, resolved_on", -75) == [
        (calendar.offset(-60), DISPUTE_REASON, "OPEN", None)
    ]

    for offset, expected in (
        (-150, [(1, calendar.offset(-120)), (2, calendar.offset(-90)), (3, calendar.offset(-60))]),
        (-105, [(1, calendar.offset(-75)), (2, calendar.offset(-45))]),
        (-75, []),
        (-40, []),
        (-12, []),
    ):
        assert invoice_rows("invoice_reminders", "level, sent_on", offset) == expected
    assert _rows(engine, "SELECT DISTINCT channel FROM invoice_reminders") == [("EMAIL",)]
    assert _rows(engine, "SELECT count(*) FROM invoice_reminders")[0][0] == 5
    assert _rows(engine, "SELECT count(*) FROM invoice_disputes")[0][0] == 1


def _check_returned_and_credit(engine: Engine, calendar: DemoCalendar) -> None:
    returned = _rows(
        engine,
        "SELECT payment_id, method, received_on, returned_on, return_reason FROM payments"
        " WHERE status = 'RETURNED'",
    )
    assert len(returned) == 1
    payment_id, method, received_on, returned_on, reason = returned[0]
    assert (method, received_on, returned_on, reason) == (
        "ACH",
        calendar.offset(-52),
        calendar.offset(-48),
        RETURN_REASON,
    )
    applications = _rows(
        engine,
        "SELECT invoice_id, amount, applied_on, reverses_application_id IS NOT NULL"
        " FROM payment_applications WHERE payment_id = :id ORDER BY amount DESC",
        {"id": payment_id},
    )
    assert len(applications) == 2
    (invoice_id, amount, applied_on, is_reversal), reversal = applications
    assert not is_reversal and applied_on == calendar.offset(-52)
    assert reversal == (invoice_id, -amount, calendar.offset(-48), True)
    total = _rows(engine, "SELECT total FROM invoices WHERE invoice_id = :id", {"id": invoice_id})[0][0]
    assert amount == total
    # Open again after the return: no other money on it by then.
    others = _rows(
        engine,
        "SELECT 1 FROM payment_applications a JOIN payments p USING (payment_id)"
        " WHERE a.invoice_id = :id AND p.status = 'RECEIVED' AND a.applied_on <= :day",
        {"id": invoice_id, "day": calendar.offset(-48)},
    )
    assert others == []

    credits = _rows(
        engine,
        "SELECT d.kind, d.reason_code, d.amount, d.note, d.adjusted_on, i.invoice_date, m.practice_area,"
        " u.full_name, i.bill_run_id IS NOT NULL FROM invoice_adjustments d"
        " JOIN invoices i USING (invoice_id) JOIN matters m ON m.matter_id = i.matter_id"
        " JOIN users u ON u.user_id = d.created_by",
    )
    assert len(credits) == 1
    kind, code, amount, note, adjusted_on, invoice_date, area, creator, from_run = credits[0]
    assert (kind, code, amount, note) == ("CREDIT", "COURTESY", Decimal("250.00"), COURTESY_NOTE)
    assert calendar.M2 <= invoice_date < calendar.M1
    assert adjusted_on == invoice_date + timedelta(days=9)
    assert area == "General civil litigation"
    assert creator == "Eleanor Vance"
    assert from_run


def _check_common(engine: Engine, calendar: DemoCalendar) -> None:
    assert (
        _rows(engine, "SELECT invoice_number FROM invoices WHERE aegis_invoice_balance(invoice_id) < 0")
        == []
    )
    payments = _rows(
        engine,
        "SELECT DISTINCT b.kind, u.full_name FROM payments p"
        " JOIN bank_accounts b USING (bank_account_id) JOIN users u ON u.user_id = p.created_by",
    )
    assert sorted(payments) == [("OPERATING", "Victor Lund"), ("TRUST", "Victor Lund")]
    assert _rows(engine, "SELECT max(received_on) FROM payments")[0][0] <= calendar.offset(-1)
    methods = {row[0] for row in _rows(engine, "SELECT DISTINCT method FROM payments")}
    assert methods == {"CHECK", "ACH", "WIRE", "TRUST"}
    assert (
        _rows(
            engine,
            "SELECT 1 FROM payments p WHERE p.amount <> (SELECT sum(a.amount) FROM payment_applications a"
            " WHERE a.payment_id = p.payment_id AND a.amount > 0)",
        )
        == []
    )
    assert (
        _rows(
            engine,
            "SELECT 1 FROM payment_applications a JOIN payments p USING (payment_id)"
            " WHERE a.reverses_application_id IS NULL AND a.applied_on <> p.received_on",
        )
        == []
    )
    assert (
        _rows(
            engine,
            "SELECT 1 FROM payments p JOIN payment_applications a USING (payment_id)"
            " JOIN invoices i USING (invoice_id) WHERE i.bill_to_client_id <> p.client_id",
        )
        == []
    )

    open_dates = [
        row[0]
        for row in _rows(
            engine,
            "SELECT invoice_date FROM invoices"
            " WHERE status = 'SENT' AND aegis_invoice_balance(invoice_id) > 0",
        )
    ]
    assert {bucket_for(day, calendar.A) for day in open_dates} == set(BUCKETS)


@pytest.mark.parametrize("which", ["generated", "generated_late"])
def test_ar_history(which: str, request: pytest.FixtureRequest) -> None:
    engine: Engine = request.getfixturevalue(which)
    calendar = DemoCalendar(FIRST_ANCHOR if which == "generated" else LATE_ANCHOR)
    _check_run_payments(engine, calendar)
    _check_off_cycle(engine, calendar)
    _check_returned_and_credit(engine, calendar)
    _check_common(engine, calendar)


# ------------------------------------------------------------ determinism


def _table(engine: Engine, table: str, where: str = "", skip: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    columns = [
        name
        for (name,) in _rows(
            engine,
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = :table AND column_name <> 'updated_at' ORDER BY column_name",
            {"table": table},
        )
        if name not in skip
    ]
    rows = _rows(engine, f"SELECT {', '.join(columns)} FROM {table} {where}")
    return sorted(tuple(str(value) for value in row) for row in rows)


def test_determinism(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        for table in ("payments", "invoice_adjustments", "invoice_reminders", "invoice_disputes"):
            assert _table(first, table) == _table(second, table), table
            assert _table(first, table), table
        written = "WHERE reverses_application_id IS NULL"
        assert _table(first, "payment_applications", written) == _table(
            second, "payment_applications", written
        )
        # The reversal of the returned payment is written by aegis_ar_return_payment, which picks
        # its own id and creation time.
        reversal = "WHERE reverses_application_id IS NOT NULL"
        skip = ("application_id", "reverses_application_id", "created_at")
        assert _table(first, "payment_applications", reversal, skip) == _table(
            second, "payment_applications", reversal, skip
        )
