"""Trust posting functions of migration 0003, called directly in SQL. All data here is synthetic.

Fixture rows (firm, users, client, matter, bank account) are written by the owner connection;
every trust movement goes through the SECURITY DEFINER functions inside ``firm_session``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, Row, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from aegis.tenancy import firm_session

pytestmark = pytest.mark.db

DEPOSIT_SQL = (
    "SELECT aegis_trust_deposit(:m, :b, CAST(:a AS numeric), CAST(:d AS date), CAST(:method AS text), "
    "CAST(:ref AS text), CAST(:payor AS text), CAST(:memo AS text))"
)
REQUEST_SQL = (
    "SELECT aegis_trust_request(:m, :b, CAST(:etype AS text), CAST(:a AS numeric), CAST(:payee AS text), "
    "CAST(:memo AS text), CAST(:ref AS text))"
)
CLEAR_SQL = "SELECT aegis_trust_clear_deposit(:e, now())"
DECIDE_SQL = "SELECT aegis_trust_decide(:r, CAST(:ok AS boolean), CAST(:note AS text))"
REVERSE_SQL = "SELECT aegis_trust_reverse(:e, CAST(:reason AS text))"
AVAILABLE_SQL = "SELECT * FROM aegis_trust_available(:m)"


@dataclass(frozen=True)
class TrustWorld:
    firm: uuid.UUID
    requester: uuid.UUID
    approver: uuid.UUID
    client: uuid.UUID
    matter: uuid.UUID
    bank: uuid.UUID


def make_trust_world(engine: Engine, name: str = "Synthetic Trust Firm") -> TrustWorld:
    """Commit a firm with two users, a client, a matter and a trust account (as the owner)."""
    with engine.begin() as connection:

        def one(sql: str, **params: Any) -> uuid.UUID:
            value = connection.execute(text(sql), params).scalar_one()
            assert isinstance(value, uuid.UUID)
            return value

        firm = one("INSERT INTO firms (name) VALUES (:n) RETURNING firm_id", n=name)
        user_sql = (
            "INSERT INTO users (firm_id, email, full_name) VALUES (:f, :e, :n) RETURNING user_id"
        )
        requester = one(user_sql, f=firm, e="r.requester@example.com", n="R. Requester")
        approver = one(user_sql, f=firm, e="a.approver@example.com", n="A. Approver")
        client = one(
            "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
            "VALUES (:f, 'CL-2026-0001', 'CORPORATE', 'Synthetic Client LLC', 'ACTIVE') RETURNING client_id",
            f=firm,
        )
        matter = one(
            "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
            "billing_arrangement, status, responsible_attorney_id) "
            "VALUES (:f, :c, '2026-0001-001', 'Synthetic matter', 'Civil litigation', 'HOURLY', 'OPEN', :u) "
            "RETURNING matter_id",
            f=firm,
            c=client,
            u=requester,
        )
        bank = one(
            "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
            "VALUES (:f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0001', 'Synthetic IOLTA') "
            "RETURNING bank_account_id",
            f=firm,
        )
    return TrustWorld(firm, requester, approver, client, matter, bank)


def call(engine: Engine, world: TrustWorld, user: uuid.UUID | None, sql: str, **params: Any) -> Any:
    """Run one SQL function call in its own firm transaction and return its value."""
    with firm_session(engine, world.firm, user) as session:
        return session.execute(text(sql), params).scalar_one()


def deposit(
    engine: Engine,
    world: TrustWorld,
    amount: str,
    *,
    method: str = "CHECK",
    on: date = date(2026, 11, 2),
    payor: str = "Synthetic Payor Inc.",
) -> uuid.UUID:
    value = call(
        engine,
        world,
        world.requester,
        DEPOSIT_SQL,
        m=world.matter,
        b=world.bank,
        a=Decimal(amount),
        d=on,
        method=method,
        ref="CHK-1001",
        payor=payor,
        memo="Synthetic retainer",
    )
    assert isinstance(value, uuid.UUID)
    return value


def request(
    engine: Engine, world: TrustWorld, amount: str, *, entry_type: str = "DISBURSEMENT"
) -> uuid.UUID:
    value = call(
        engine,
        world,
        world.requester,
        REQUEST_SQL,
        m=world.matter,
        b=world.bank,
        etype=entry_type,
        a=Decimal(amount),
        payee="Synthetic Court Reporters",
        memo="Synthetic deposition transcript",
        ref=None,
    )
    assert isinstance(value, uuid.UUID)
    return value


def clear(engine: Engine, world: TrustWorld, entry: uuid.UUID) -> None:
    call(engine, world, world.approver, CLEAR_SQL, e=entry)


def decide(
    engine: Engine, world: TrustWorld, request_id: uuid.UUID, approve: bool, user: uuid.UUID
) -> uuid.UUID | None:
    value = call(engine, world, user, DECIDE_SQL, r=request_id, ok=approve, note="Synthetic decision")
    assert value is None or isinstance(value, uuid.UUID)
    return value


def reverse(engine: Engine, world: TrustWorld, entry: uuid.UUID, reason: str) -> uuid.UUID:
    value = call(engine, world, world.approver, REVERSE_SQL, e=entry, reason=reason)
    assert isinstance(value, uuid.UUID)
    return value


def available(engine: Engine, world: TrustWorld) -> Row[Any]:
    with firm_session(engine, world.firm, world.requester) as session:
        return session.execute(text(AVAILABLE_SQL), {"m": world.matter}).one()


def error_code(exc: DBAPIError) -> str:
    """The code at the start of the database error message, e.g. ``TRUST_OVERDRAFT``."""
    diag = getattr(exc.orig, "diag", None)
    message = getattr(diag, "message_primary", None) or str(exc.orig)
    return str(message).split(":", 1)[0]


def fails(code: str, action: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    with pytest.raises(DBAPIError) as caught:
        action(*args, **kwargs)
    assert error_code(caught.value) == code


def owner_rows(engine: Engine, sql: str, **params: Any) -> list[Row[Any]]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params).all())


def entry(engine: Engine, entry_id: uuid.UUID) -> Row[Any]:
    rows = owner_rows(engine, "SELECT * FROM trust_ledger_entries WHERE entry_id = :e", e=entry_id)
    assert len(rows) == 1
    return rows[0]


def request_row(engine: Engine, request_id: uuid.UUID) -> Row[Any]:
    rows = owner_rows(
        engine, "SELECT * FROM trust_disbursement_requests WHERE request_id = :r", r=request_id
    )
    assert len(rows) == 1
    return rows[0]


def assert_ledger_consistent(engine: Engine, world: TrustWorld) -> None:
    """Each running_balance is the sum of the matter's amounts so far and ends at the balance.

    Concurrent transactions can share a ``created_at`` (it is the transaction start), so the
    rows are chained by value: from zero, each next row is one whose running_balance equals
    the running total plus its amount. Every row must fit into that single chain.
    """
    rows = owner_rows(
        engine,
        "SELECT amount, running_balance FROM trust_ledger_entries WHERE matter_id = :m "
        "ORDER BY created_at, entry_id",
        m=world.matter,
    )
    remaining = [(row.amount, row.running_balance) for row in rows]
    running = Decimal("0.00")
    while remaining:
        step = next((pair for pair in remaining if pair[1] == running + pair[0]), None)
        assert step is not None, f"no ledger row continues the running balance {running}: {remaining}"
        remaining.remove(step)
        running = step[1]
    balances = owner_rows(
        engine, "SELECT balance FROM matter_trust_balances WHERE matter_id = :m", m=world.matter
    )
    if balances:
        assert balances[0].balance == running
    else:
        assert running == Decimal("0.00")


def firm_today(engine: Engine, world: TrustWorld) -> date:
    rows = owner_rows(
        engine,
        "SELECT (now() AT TIME ZONE timezone)::date AS today FROM firms WHERE firm_id = :f",
        f=world.firm,
    )
    value = rows[0].today
    assert isinstance(value, date)
    return value


def test_app_role_must_use_the_posting_functions(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    deposit(db_engine, world, "100.00", method="WIRE")
    for statement in (
        "INSERT INTO trust_ledger_entries (firm_id, matter_id, client_id, bank_account_id, entry_type, "
        "amount, running_balance, transaction_date, memo, created_by) "
        "VALUES (:f, :m, :c, :b, 'DEPOSIT', 5, 105, '2026-11-02', 'Direct insert', :u)",
        "INSERT INTO trust_disbursement_requests (firm_id, matter_id, bank_account_id, amount, entry_type, "
        "payee, memo, requested_by) VALUES (:f, :m, :b, 5, 'DISBURSEMENT', 'Payee', 'Memo', :u)",
        "UPDATE matter_trust_balances SET cleared_balance = 0",
        "DELETE FROM trust_deposit_clearances",
    ):
        params = {
            "f": world.firm,
            "m": world.matter,
            "c": world.client,
            "b": world.bank,
            "u": world.requester,
        }
        with pytest.raises(DBAPIError, match="permission denied"):
            with firm_session(db_engine, world.firm, world.requester) as session:
                session.execute(text(statement), params)
    assert_ledger_consistent(db_engine, world)


def test_functions_need_a_user_of_the_firm(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    other = make_trust_world(db_engine, "Other Synthetic Firm")
    params = {
        "m": world.matter,
        "b": world.bank,
        "a": Decimal("10.00"),
        "d": date(2026, 11, 2),
        "method": "CASH",
        "ref": None,
        "payor": "Synthetic Payor",
        "memo": None,
    }
    fails("USER_REQUIRED", call, db_engine, world, None, DEPOSIT_SQL, **params)
    fails("USER_REQUIRED", call, db_engine, world, other.requester, DEPOSIT_SQL, **params)


def test_deposit_posts_ledger_row_and_balance(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    check = deposit(db_engine, world, "1500.00")
    row = entry(db_engine, check)
    assert row.entry_type == "DEPOSIT"
    assert row.amount == Decimal("1500.00")
    assert row.running_balance == Decimal("1500.00")
    assert row.client_id == world.client
    assert row.payment_method == "CHECK"
    assert row.payor_payee == "Synthetic Payor Inc."
    assert row.reference_number == "CHK-1001"
    assert row.cleared_at is None
    assert row.created_by == world.requester
    now = available(db_engine, world)
    assert (now.balance, now.cleared_balance, now.pending_amount, now.available) == (
        Decimal("1500.00"),
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )
    assert owner_rows(db_engine, "SELECT 1 FROM trust_deposit_clearances WHERE entry_id = :e", e=check) == []

    wire = deposit(db_engine, world, "500.00", method="WIRE")
    assert entry(db_engine, wire).cleared_at is not None
    clearances = owner_rows(
        db_engine, "SELECT cleared_by FROM trust_deposit_clearances WHERE entry_id = :e", e=wire
    )
    assert [c.cleared_by for c in clearances] == [world.requester]
    now = available(db_engine, world)
    assert now.balance == Decimal("2000.00")
    assert now.cleared_balance == Decimal("500.00")
    assert now.available == Decimal("500.00")
    assert_ledger_consistent(db_engine, world)


def test_deposit_validation(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    fails("INVALID_AMOUNT", deposit, db_engine, world, "0.00")
    fails("INVALID_AMOUNT", deposit, db_engine, world, "10.005")
    fails("INVALID_METHOD", deposit, db_engine, world, "10.00", method="BARTER")
    fails("PAYOR_REQUIRED", deposit, db_engine, world, "10.00", payor="  ")
    missing = TrustWorld(world.firm, world.requester, world.approver, world.client, uuid.uuid4(), world.bank)
    fails("MATTER_NOT_FOUND", deposit, db_engine, missing, "10.00")
    ledger = owner_rows(db_engine, "SELECT 1 FROM trust_ledger_entries WHERE matter_id = :m", m=world.matter)
    assert ledger == []


def test_uncleared_funds_cannot_be_disbursed_or_applied(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    check = deposit(db_engine, world, "1000.00")
    fails("FUNDS_NOT_CLEARED", request, db_engine, world, "100.00")
    fails("FUNDS_NOT_CLEARED", request, db_engine, world, "100.00", entry_type="INVOICE_APPLICATION")
    fails("TRUST_OVERDRAFT", request, db_engine, world, "1000.01")

    clear(db_engine, world, check)
    fails("ALREADY_CLEARED", clear, db_engine, world, check)
    assert available(db_engine, world).available == Decimal("1000.00")

    paid = request(db_engine, world, "400.00")
    applied = request(db_engine, world, "600.00", entry_type="INVOICE_APPLICATION")
    for request_id, amount in ((paid, "-400.00"), (applied, "-600.00")):
        row = request_row(db_engine, request_id)
        assert row.status == "APPROVED"
        assert row.decided_by is None
        assert entry(db_engine, row.posted_entry_id).amount == Decimal(amount)
    fails("NOT_A_DEPOSIT", clear, db_engine, world, request_row(db_engine, paid).posted_entry_id)
    fails("TRUST_OVERDRAFT", request, db_engine, world, "0.01")
    now = available(db_engine, world)
    assert (now.balance, now.cleared_balance, now.available) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )
    assert_ledger_consistent(db_engine, world)


def test_large_disbursement_waits_for_a_second_approver(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)  # threshold defaults to 5,000.00
    deposit(db_engine, world, "8000.00", method="WIRE")
    held = request(db_engine, world, "5000.00")
    row = request_row(db_engine, held)
    assert row.status == "PENDING"
    assert row.posted_entry_id is None
    count = "SELECT count(*) AS n FROM trust_ledger_entries WHERE matter_id = :m"
    assert owner_rows(db_engine, count, m=world.matter)[0].n == 1
    now = available(db_engine, world)
    assert (now.balance, now.cleared_balance, now.pending_amount, now.available) == (
        Decimal("8000.00"),
        Decimal("8000.00"),
        Decimal("5000.00"),
        Decimal("3000.00"),
    )
    fails("TRUST_OVERDRAFT", request, db_engine, world, "3000.01")
    fails("SELF_APPROVAL", decide, db_engine, world, held, True, world.requester)
    fails("SELF_APPROVAL", decide, db_engine, world, held, False, world.requester)

    posted = decide(db_engine, world, held, True, world.approver)
    assert posted is not None
    assert entry(db_engine, posted).amount == Decimal("-5000.00")
    row = request_row(db_engine, held)
    assert (row.status, row.decided_by, row.posted_entry_id) == ("APPROVED", world.approver, posted)
    now = available(db_engine, world)
    assert (now.balance, now.pending_amount, now.available) == (
        Decimal("3000.00"),
        Decimal("0.00"),
        Decimal("3000.00"),
    )
    fails("NOT_PENDING", decide, db_engine, world, held, True, world.approver)

    deposit(db_engine, world, "6000.00", method="WIRE")
    refused = request(db_engine, world, "6000.00", entry_type="REFUND")
    assert available(db_engine, world).available == Decimal("3000.00")
    assert decide(db_engine, world, refused, False, world.approver) is None
    assert request_row(db_engine, refused).status == "REJECTED"
    now = available(db_engine, world)
    assert (now.balance, now.pending_amount, now.available) == (
        Decimal("9000.00"),
        Decimal("0.00"),
        Decimal("9000.00"),
    )
    assert_ledger_consistent(db_engine, world)

    # The database itself refuses a request decided by its requester.
    with pytest.raises(IntegrityError), db_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO trust_disbursement_requests (firm_id, matter_id, bank_account_id, amount, "
                "entry_type, payee, memo, requested_by, status, decided_by, decided_at) "
                "VALUES (:f, :m, :b, 5, 'DISBURSEMENT', 'Payee', 'Memo', :u, 'REJECTED', :u, now())"
            ),
            {"f": world.firm, "m": world.matter, "b": world.bank, "u": world.requester},
        )


def test_reversal_names_the_original_and_is_refused_twice(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    original = deposit(db_engine, world, "1000.00", method="WIRE")
    paid = request_row(db_engine, request(db_engine, world, "200.00")).posted_entry_id
    fails("REASON_REQUIRED", reverse, db_engine, world, paid, "too short")

    reversal = reverse(db_engine, world, paid, "Paid the wrong vendor by mistake")
    row = entry(db_engine, reversal)
    assert row.entry_type == "REVERSAL"
    assert row.amount == Decimal("200.00")
    assert row.reverses_entry_id == paid
    assert row.running_balance == Decimal("1000.00")
    assert row.memo == "Paid the wrong vendor by mistake"
    fails("ALREADY_REVERSED", reverse, db_engine, world, paid, "Paid the wrong vendor again")
    fails("CANNOT_REVERSE_REVERSAL", reverse, db_engine, world, reversal, "Undo the synthetic reversal")
    assert available(db_engine, world).available == Decimal("1000.00")

    request(db_engine, world, "900.00")
    fails("TRUST_OVERDRAFT", reverse, db_engine, world, original, "The wire was recalled by the bank")

    uncleared = deposit(db_engine, world, "50.00")
    reverse(db_engine, world, uncleared, "Check entered on the wrong matter")
    fails("ALREADY_REVERSED", clear, db_engine, world, uncleared)
    now = available(db_engine, world)
    assert (now.balance, now.cleared_balance) == (Decimal("100.00"), Decimal("100.00"))
    assert_ledger_consistent(db_engine, world)


def test_reversal_of_an_entry_in_a_locked_period_is_dated_today(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    march = deposit(db_engine, world, "300.00", method="WIRE", on=date(2025, 3, 10))
    april = deposit(db_engine, world, "100.00", method="WIRE", on=date(2025, 4, 10))
    with db_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO accounting_periods (firm_id, period_start, period_end, locked_at, locked_by) "
                "VALUES (:f, '2025-03-01', '2025-03-31', now(), :u)"
            ),
            {"f": world.firm, "u": world.approver},
        )
    fails("PERIOD_LOCKED", deposit, db_engine, world, "10.00", on=date(2025, 3, 15))
    locked = entry(db_engine, reverse(db_engine, world, march, "Deposit belonged to another matter"))
    assert locked.transaction_date == firm_today(db_engine, world)
    open_month = entry(db_engine, reverse(db_engine, world, april, "Deposit entered twice by mistake"))
    assert open_month.transaction_date == date(2025, 4, 10)
    assert available(db_engine, world).balance == Decimal("0.00")
    assert_ledger_consistent(db_engine, world)


def test_firm_b_cannot_see_or_touch_firm_a_trust(db_engine: Engine) -> None:
    a = make_trust_world(db_engine, "Synthetic Firm A")
    b = make_trust_world(db_engine, "Synthetic Firm B")
    check = deposit(db_engine, a, "100.00")
    clear(db_engine, a, check)
    deposit(db_engine, a, "6000.00", method="WIRE")
    held = request(db_engine, a, "5500.00")

    with firm_session(db_engine, b.firm, b.requester) as session:
        for table in ("trust_disbursement_requests", "trust_deposit_clearances", "trust_ledger_entries"):
            assert session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0, table
    with firm_session(db_engine, a.firm, a.requester) as session:
        visible = session.execute(text("SELECT request_id FROM trust_disbursement_requests")).scalars().all()
        assert visible == [held]
        assert session.execute(text("SELECT count(*) FROM trust_deposit_clearances")).scalar_one() == 2

    fails("MATTER_NOT_FOUND", call, db_engine, b, b.requester, AVAILABLE_SQL, m=a.matter)
    fails("REQUEST_NOT_FOUND", decide, db_engine, b, held, True, b.approver)
    fails("ENTRY_NOT_FOUND", clear, db_engine, b, check)
    fails("ENTRY_NOT_FOUND", reverse, db_engine, b, check, "Synthetic cross-firm attempt")
    assert request_row(db_engine, held).status == "PENDING"


def test_hold_periods_are_a_firm_setting(db_engine: Engine) -> None:
    world = make_trust_world(db_engine)
    insert = "INSERT INTO trust_hold_periods (firm_id, payment_method, hold_days) VALUES (:f, :method, :days)"
    with firm_session(db_engine, world.firm, world.approver) as session:
        session.execute(text(insert), {"f": world.firm, "method": "CHECK", "days": 7})
    with pytest.raises(DBAPIError), firm_session(db_engine, world.firm, world.approver) as session:
        session.execute(text(insert), {"f": world.firm, "method": "ACH", "days": -1})
    rows = owner_rows(
        db_engine, "SELECT payment_method, hold_days FROM trust_hold_periods WHERE firm_id = :f", f=world.firm
    )
    assert [(r.payment_method, r.hold_days) for r in rows] == [("CHECK", 7)]
