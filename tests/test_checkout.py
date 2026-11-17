"""Simulated checkout: fees, start, settle, fail and return."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.ar.service import ARService
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.portal.checkout import CheckoutDesk, checkout_fee, start_checkout
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

ANCHOR = date(2026, 11, 13)

pytestmark = pytest.mark.db


def _d(value: str) -> Decimal:
    return Decimal(value)


@pytest.mark.parametrize(
    ("method", "amount", "fee"),
    [
        ("CARD", "0.01", "0.30"),
        ("CARD", "100.00", "3.20"),
        ("CARD", "1000.00", "29.30"),
        ("ACH", "0.01", "0.00"),
        ("ACH", "100.00", "0.80"),
        ("ACH", "625.00", "5.00"),
        ("ACH", "624.99", "5.00"),
        ("ACH", "624.00", "4.99"),
        ("ACH", "10000.00", "5.00"),
    ],
)
def test_checkout_fee_boundaries(method: str, amount: str, fee: str) -> None:
    assert checkout_fee(method, _d(amount)) == _d(fee)


def test_checkout_fee_rejects_bad_input() -> None:
    for method, amount in (("WIRE", "10.00"), ("CARD", "0.00"), ("ACH", "-1.00")):
        with pytest.raises(AegisError):
            checkout_fee(method, _d(amount))


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_checkout_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        engine: Engine | None = None
        try:
            upgrade_head(url)
            engine = make_engine(url)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
            matter = conn.execute(
                text("SELECT matter_id FROM matters ORDER BY matter_number LIMIT 1")
            ).scalar_one()
        yield {"engine": engine, "firm_id": firm_id, "users": users, "matter": matter}


def _new_client(world: dict[str, Any]) -> UUID:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Checkout test setup', true)"))
        client_id: UUID = conn.execute(
            text(
                "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
                "VALUES (:f, :n, 'CORPORATE', 'Checkout Test Payer', 'ACTIVE') RETURNING client_id"
            ),
            {"f": world["firm_id"], "n": f"CL-T{secrets.token_hex(4)}"},
        ).scalar_one()
    return client_id


def _invoice(world: dict[str, Any], client_id: UUID, day: str, amount: str) -> UUID:
    invoice_day = date.fromisoformat(day)
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Checkout test setup', true)"))
        number = conn.execute(
            text("SELECT aegis_next_invoice_number(:f, :d)"), {"f": world["firm_id"], "d": invoice_day}
        ).scalar_one()
        invoice_id: UUID = conn.execute(
            text(
                "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
                "due_date, status, fees_total, expenses_total, total) "
                "VALUES (:f, :n, :m, :c, :d, :due, 'DRAFT', :amt, 0, :amt) RETURNING invoice_id"
            ),
            {
                "f": world["firm_id"],
                "n": number,
                "m": world["matter"],
                "c": client_id,
                "d": invoice_day,
                "due": date(2026, 12, 31),
                "amt": Decimal(amount),
            },
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO invoice_lines (firm_id, invoice_id, source, line_date, description, "
                "quantity, amount, sort_order) VALUES (:f, :i, 'TIME', :d, 'Work', 1, :a, 0)"
            ),
            {"f": world["firm_id"], "i": invoice_id, "d": invoice_day, "a": Decimal(amount)},
        )
        conn.execute(text("UPDATE invoices SET status = 'ISSUED' WHERE invoice_id = :i"), {"i": invoice_id})
    return invoice_id


@contextmanager
def _portal(world: dict[str, Any]) -> Iterator[Session]:
    with firm_session(world["engine"], world["firm_id"], None) as session:
        yield session


@contextmanager
def _desk(world: dict[str, Any], name: str = "Hannah Kerr") -> Iterator[tuple[CheckoutDesk, ARService]]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield CheckoutDesk(session, user, today=date(2026, 11, 20)), ARService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _start(world: dict[str, Any], client: UUID, method: str, allocations: dict[UUID, Decimal]) -> UUID:
    with _portal(world) as session:
        return start_checkout(session, client, None, method, allocations).checkout_id


def _balances(ar: ARService, client: UUID) -> dict[UUID, Decimal]:
    return {i.invoice_id: i.balance for i in ar.open_items(client_id=client)}


def test_start_with_one_and_two_invoices(world: dict[str, Any]) -> None:
    client = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "300.00")
    b = _invoice(world, client, "2026-11-13", "200.00")

    with _portal(world) as session:
        one = start_checkout(session, client, None, "card", {a: _d("100.00")})
        two = start_checkout(session, client, None, "ACH", {a: _d("300.00"), b: _d("200.00")})
    assert (one.status, one.method, one.amount, one.fee_amount) == (
        "PENDING",
        "CARD",
        _d("100.00"),
        _d("3.20"),
    )
    assert [(x.invoice_id, x.amount) for x in one.invoices] == [(a, _d("100.00"))]
    assert one.client_name == "Checkout Test Payer" and one.payment_id is None
    assert (two.amount, two.fee_amount) == (_d("500.00"), _d("4.00"))
    assert sorted(x.amount for x in two.invoices) == [_d("200.00"), _d("300.00")]

    with _desk(world) as (desk, ar):
        assert {v.checkout_id for v in desk.list(status="PENDING")} >= {one.checkout_id, two.checkout_id}
        assert desk.get(one.checkout_id).invoices[0].invoice_number
        assert _balances(ar, client) == {a: _d("300.00"), b: _d("200.00")}


def test_start_with_a_portal_account_logs_activity(world: dict[str, Any]) -> None:
    client = _new_client(world)
    invoice = _invoice(world, client, "2026-11-13", "100.00")
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Checkout test setup', true)"))
        contact = conn.execute(
            text(
                "INSERT INTO client_contacts (firm_id, client_id, full_name, email) "
                "VALUES (:f, :c, 'Pat Portal', 'pat@example.test') RETURNING contact_id"
            ),
            {"f": world["firm_id"], "c": client},
        ).scalar_one()
        account = conn.execute(
            text(
                "INSERT INTO portal_accounts "
                "(firm_id, client_id, contact_id, email, display_name, invited_by) "
                "VALUES (:f, :c, :k, 'pat@example.test', 'Pat Portal', :u) RETURNING account_id"
            ),
            {"f": world["firm_id"], "c": client, "k": contact, "u": world["users"]["Hannah Kerr"]},
        ).scalar_one()
    with _portal(world) as session:
        view = start_checkout(session, client, account, "CARD", {invoice: _d("100.00")})
    with world["engine"].connect() as conn:
        rows = conn.execute(
            text("SELECT kind, object_id FROM portal_activity WHERE account_id = :a"), {"a": account}
        ).all()
    assert [(r.kind, r.object_id) for r in rows] == [("START_PAYMENT", view.checkout_id)]


def test_start_rejects_bad_amounts_and_invoices(world: dict[str, Any]) -> None:
    client = _new_client(world)
    other = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "300.00")
    foreign = _invoice(world, other, "2026-11-13", "50.00")

    with _portal(world) as session:
        assert _code(lambda: start_checkout(session, client, None, "CARD", {a: _d("300.01")})) == (
            "AMOUNT_TOO_HIGH"
        )
        assert _code(lambda: start_checkout(session, client, None, "CARD", {a: _d("0.00")})) == (
            "INVALID_AMOUNT"
        )
        assert _code(lambda: start_checkout(session, client, None, "CARD", {})) == "INVALID_AMOUNT"
        assert _code(lambda: start_checkout(session, client, None, "CARD", {foreign: _d("10.00")})) == (
            "INVOICE_NOT_PAYABLE"
        )
        assert _code(lambda: start_checkout(session, client, None, "WIRE", {a: _d("10.00")})) == (
            "INVALID_METHOD"
        )


def test_settle_posts_the_payment(world: dict[str, Any]) -> None:
    client = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "300.00")
    b = _invoice(world, client, "2026-11-13", "200.00")
    checkout = _start(world, client, "CARD", {a: _d("300.00"), b: _d("50.00")})

    with _desk(world) as (desk, ar):
        view = desk.settle(checkout)
        assert view.status == "SETTLED" and view.payment_id is not None
        assert view.decided_by == world["users"]["Hannah Kerr"] and view.decided_at is not None
        assert view.decided_by_name == "Hannah Kerr"
        # The client is credited the full amount; the fee is not taken from any invoice.
        assert _balances(ar, client) == {b: _d("150.00")}
        assert _code(lambda: desk.settle(checkout)) == "CHECKOUT_STATUS"
        assert _code(lambda: desk.fail(checkout, "Declined")) == "CHECKOUT_STATUS"
    with world["engine"].connect() as conn:
        row = conn.execute(
            text("SELECT method, amount, reference_number, kind FROM payments p "
                 "JOIN bank_accounts b USING (bank_account_id) WHERE p.payment_id = :p"),
            {"p": view.payment_id},
        ).one()
    assert (row.method, row.amount, row.kind) == ("CARD", _d("350.00"), "OPERATING")
    assert row.reference_number == f"Online checkout {str(checkout)[:8]}"


def test_fail_posts_nothing(world: dict[str, Any]) -> None:
    client = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "300.00")
    checkout = _start(world, client, "ACH", {a: _d("300.00")})

    with _desk(world) as (desk, ar):
        assert _code(lambda: desk.fail(checkout, "  ")) == "REASON_REQUIRED"
        view = desk.fail(checkout, "Card declined")
        assert (view.status, view.failure_reason, view.payment_id) == ("FAILED", "Card declined", None)
        assert _balances(ar, client) == {a: _d("300.00")}
        assert _code(lambda: desk.settle(checkout)) == "CHECKOUT_STATUS"
        assert _code(lambda: desk.return_payment(checkout, "Nope")) == "CHECKOUT_STATUS"
        assert [v.checkout_id for v in desk.list(status="FAILED") if v.client_id == client] == [checkout]


def test_return_after_settle_restores_balances(world: dict[str, Any]) -> None:
    client = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "300.00")
    checkout = _start(world, client, "CARD", {a: _d("300.00")})

    with _desk(world) as (desk, ar):
        assert _code(lambda: desk.return_payment(checkout, "Chargeback")) == "CHECKOUT_STATUS"
        desk.settle(checkout)
        assert _balances(ar, client) == {}
        view = desk.return_payment(checkout, "Chargeback")
        assert view.status == "RETURNED" and view.payment_id is not None
        assert _balances(ar, client) == {a: _d("300.00")}
        assert _code(lambda: desk.return_payment(checkout, "Again")) == "CHECKOUT_STATUS"


def test_permission_needed(world: dict[str, Any]) -> None:
    client = _new_client(world)
    a = _invoice(world, client, "2026-11-13", "100.00")
    checkout = _start(world, client, "CARD", {a: _d("100.00")})

    with _desk(world, "Daniel Okafor") as (desk, _ar):
        assert _code(lambda: desk.settle(checkout)) == "PERMISSION_DENIED"
        assert _code(lambda: desk.fail(checkout, "No")) == "PERMISSION_DENIED"
        assert _code(lambda: desk.return_payment(checkout, "No")) == "PERMISSION_DENIED"
        assert _code(lambda: desk.list()) == "PERMISSION_DENIED"
