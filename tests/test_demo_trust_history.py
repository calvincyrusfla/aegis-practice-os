"""Demo trust history: evergreen retainers paid from trust, estates, closed matters, showcases."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.demo.billing_history import build_billing_history
from aegis.demo.billing_setup_data import build_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.generate import generate
from aegis.demo.people import build_people
from aegis.demo.time_data import build_time
from aegis.demo.trust_history import build_trust_history
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
LATE_ANCHOR = date(2026, 11, 30)


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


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


def _build(anchor: date) -> Any:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    time_data = build_time(SEED, calendar, people, clients)
    setup = build_billing_setup(SEED, calendar, people, clients)
    history = build_billing_history(SEED, calendar, people, clients, time_data, setup)
    return build_trust_history(SEED, calendar, people, clients, setup, history)


def test_build_is_deterministic() -> None:
    first = _build(ANCHOR)
    assert first == _build(ANCHOR)
    assert first.trust_ledger_entries and first.trust_paid
    ids = [e["entry_id"] for e in first.trust_ledger_entries]
    assert len(ids) == len(set(ids))
    running: dict[Any, Decimal] = {}
    for entry in first.trust_ledger_entries:
        running[entry["matter_id"]] = running.get(entry["matter_id"], Decimal(0)) + entry["amount"]
        assert entry["running_balance"] == running[entry["matter_id"]] >= 0


def _check_matters(engine: Engine) -> None:
    open_holding = _rows(
        engine,
        "SELECT m.practice_area, m.billing_arrangement, b.balance, k.trust_type FROM matter_trust_balances b"
        " JOIN matters m USING (matter_id) JOIN bank_accounts k ON k.bank_account_id = b.bank_account_id"
        " WHERE m.status = 'OPEN' AND b.balance > 0",
    )
    assert len(open_holding) == 16
    assert sum(1 for r in open_holding if r[3] == "SEPARATE_INTEREST") == 1
    assert sum(1 for r in open_holding if r[1] == "HYBRID") == 4
    assert sum(1 for r in open_holding if r[0] == "Estate and probate") == 3
    assert sum(1 for r in open_holding if r[0] == "Personal injury") == 1
    closed = _rows(
        engine,
        "SELECT b.balance, b.cleared_balance, m.closed_date,"
        " (SELECT max(transaction_date) FROM trust_ledger_entries e WHERE e.matter_id = b.matter_id)"
        " FROM matter_trust_balances b JOIN matters m USING (matter_id) WHERE m.status = 'CLOSED'",
    )
    assert len(closed) == 3
    for balance, cleared, closed_date, last in closed:
        assert balance == 0 and cleared == 0
        assert last <= closed_date


def _check_ledger(engine: Engine, calendar: DemoCalendar) -> None:
    assert _rows(engine, "SELECT 1 FROM trust_ledger_entries WHERE running_balance < 0") == []
    assert (
        _rows(engine, "SELECT max(transaction_date) FROM trust_ledger_entries")[0][0] <= calendar.anchor
    )
    mismatch = _rows(
        engine,
        "SELECT b.matter_id FROM matter_trust_balances b WHERE"
        " b.balance <> (SELECT coalesce(sum(amount), 0) FROM trust_ledger_entries e"
        "   WHERE e.matter_id = b.matter_id)"
        " OR b.cleared_balance <> (SELECT coalesce(sum(e.amount), 0) FROM trust_ledger_entries e"
        "   WHERE e.matter_id = b.matter_id AND (e.amount < 0"
        "     OR EXISTS (SELECT 1 FROM trust_deposit_clearances c WHERE c.entry_id = e.entry_id)))"
        " OR b.pending_amount <> (SELECT coalesce(sum(r.amount), 0) FROM trust_disbursement_requests r"
        "   WHERE r.matter_id = b.matter_id AND r.status = 'PENDING')",
    )
    assert mismatch == []
    last_running = _rows(
        engine,
        "SELECT DISTINCT ON (e.matter_id) e.running_balance, b.balance FROM trust_ledger_entries e"
        " JOIN matter_trust_balances b USING (matter_id) ORDER BY e.matter_id, e.created_at DESC",
    )
    assert all(running == balance for running, balance in last_running)
    # Disbursements of 5,000.00 or more are approved by someone other than the requester.
    big = _rows(
        engine,
        "SELECT r.requested_by, r.decided_by, r.status FROM trust_disbursement_requests r"
        " WHERE r.amount >= 5000 AND r.status <> 'PENDING'",
    )
    assert big
    assert all(by != decided and status == "APPROVED" for by, decided, status in big)


def _check_showcases(engine: Engine, calendar: DemoCalendar) -> None:
    s2 = _rows(
        engine,
        "SELECT m.practice_area, b.cleared_balance, b.balance, m.matter_id FROM matter_trust_balances b"
        " JOIN matters m USING (matter_id) JOIN matter_billing_terms t USING (matter_id)"
        " WHERE t.trust_apply_consent = 'YES' AND b.cleared_balance IN (3200, 1850, 640)",
    )
    by_area = {row[0]: row for row in s2}
    assert by_area["General civil litigation"][1] == Decimal("1850.00")
    assert by_area["Employment"][1] == Decimal("3200.00")
    assert by_area["Commercial transactions"][1] == Decimal("640.00")
    civil = by_area["General civil litigation"]
    uncleared = _rows(
        engine,
        "SELECT e.amount, e.transaction_date, e.payment_method, e.cleared_at,"
        " EXISTS (SELECT 1 FROM trust_deposit_clearances c WHERE c.entry_id = e.entry_id)"
        " FROM trust_ledger_entries e WHERE e.matter_id = :id AND e.entry_type = 'DEPOSIT'"
        " AND e.cleared_at IS NULL AND NOT EXISTS (SELECT 1 FROM trust_deposit_clearances c"
        " WHERE c.entry_id = e.entry_id)",
        {"id": civil[3]},
    )
    assert uncleared == [
        (Decimal("7500.00"), calendar.offset(-1), "CHECK", None, False),
    ]
    assert civil[2] == civil[1] + Decimal("7500.00")

    s5 = _rows(
        engine,
        "SELECT b.cleared_balance, r.amount, r.status, r.requested_at, u.full_name, r.decided_at,"
        " k.trust_type, m.practice_area FROM trust_disbursement_requests r"
        " JOIN matter_trust_balances b USING (matter_id) JOIN matters m USING (matter_id)"
        " JOIN users u ON u.user_id = r.requested_by"
        " JOIN bank_accounts k ON k.bank_account_id = r.bank_account_id WHERE r.status = 'PENDING'",
    )
    assert len(s5) == 1
    cleared, amount, status, requested_at, requester, decided_at, trust_type, area = s5[0]
    assert (cleared, amount, status, requester) == (
        Decimal("48250.00"),
        Decimal("12000.00"),
        "PENDING",
        "Lucia Ferreira",
    )
    assert decided_at is None and trust_type == "SEPARATE_INTEREST" and area == "Estate and probate"
    assert requested_at == local_instant(calendar.A, 10, 30)

    s10 = _rows(
        engine,
        "SELECT e.amount, e.transaction_date, e.payment_method, e.cleared_at IS NOT NULL, m.practice_area,"
        " (SELECT count(*) FROM trust_ledger_entries x WHERE x.matter_id = e.matter_id)"
        " FROM trust_ledger_entries e JOIN matters m USING (matter_id) WHERE e.amount = 150000",
    )
    assert s10 == [
        (Decimal("150000.00"), calendar.offset(-8), "WIRE", True, "Personal injury", 1),
    ]


def _check_trust_payments(engine: Engine) -> None:
    assert (
        _rows(engine, "SELECT invoice_number FROM invoices WHERE aegis_invoice_balance(invoice_id) < 0")
        == []
    )
    trust_payments = _rows(
        engine,
        "SELECT p.payment_id, p.trust_entry_id, p.amount, e.amount, e.entry_type, e.matter_id, i.matter_id,"
        " e.reference_number, i.invoice_number, p.bank_account_id, e.bank_account_id"
        " FROM payments p JOIN trust_ledger_entries e ON e.entry_id = p.trust_entry_id"
        " JOIN payment_applications a ON a.payment_id = p.payment_id JOIN invoices i USING (invoice_id)"
        " WHERE p.method = 'TRUST'",
    )
    assert trust_payments
    assert (
        _rows(
            engine,
            "SELECT 1 FROM trust_ledger_entries"
            " WHERE payor_payee IS NULL OR btrim(payor_payee) = '' OR payor_payee = 'None'"
            " OR payor_payee LIKE 'None %'",
        )
        == []
    )
    for row in trust_payments:
        assert row[2] == -row[3]
        assert row[4] == "INVOICE_APPLICATION"
        assert row[5] == row[6]
        assert row[7] == row[8]
        assert row[9] == row[10]
    assert (
        _rows(
            engine,
            "SELECT count(*) FROM trust_ledger_entries WHERE entry_type = 'INVOICE_APPLICATION'",
        )[0][0]
        == len(trust_payments)
    )
    # Evergreen invoices are no longer paid in full by check.
    both = _rows(
        engine,
        "SELECT i.invoice_id FROM invoices i JOIN matter_billing_terms t USING (matter_id)"
        " WHERE t.trust_apply_consent = 'YES' AND i.bill_run_id IS NOT NULL AND EXISTS ("
        " SELECT 1 FROM payments p JOIN payment_applications a USING (payment_id)"
        " WHERE a.invoice_id = i.invoice_id AND p.method = 'TRUST') AND EXISTS ("
        " SELECT 1 FROM payments p JOIN payment_applications a USING (payment_id)"
        " WHERE a.invoice_id = i.invoice_id AND p.method <> 'TRUST'"
        "   AND a.amount = i.total)",
    )
    assert both == []


@pytest.mark.parametrize("which", ["generated", "generated_late"])
def test_trust_history(which: str, request: pytest.FixtureRequest) -> None:
    engine: Engine = request.getfixturevalue(which)
    calendar = DemoCalendar(ANCHOR if which == "generated" else LATE_ANCHOR)
    _check_matters(engine)
    _check_ledger(engine, calendar)
    _check_showcases(engine, calendar)
    _check_trust_payments(engine)


def _table(engine: Engine, table: str, skip: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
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
    rows = _rows(engine, f"SELECT {', '.join(columns)} FROM {table}")
    return sorted(tuple(str(value) for value in row) for row in rows)


def test_determinism(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        for table in (
            "trust_ledger_entries",
            "trust_deposit_clearances",
            "matter_trust_balances",
            "trust_disbursement_requests",
        ):
            assert _table(first, table) == _table(second, table), table
            assert _table(first, table), table
