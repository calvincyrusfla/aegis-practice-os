"""A/R service: payments, allocation, returns, credits, write-offs, reminders, disputes, aging, walls."""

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

from aegis.ar.service import ARService
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

ANCHOR = date(2026, 11, 13)
AS_OF = date(2027, 6, 30)

pytestmark = pytest.mark.db


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_ar_service_{secrets.token_hex(4)}"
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
            matters = [
                row.matter_id
                for row in conn.execute(text("SELECT matter_id FROM matters ORDER BY matter_number LIMIT 3"))
            ]
            operating = conn.execute(
                text("SELECT bank_account_id FROM bank_accounts WHERE kind = 'OPERATING' LIMIT 1")
            ).scalar_one()
            trust = conn.execute(
                text("SELECT bank_account_id FROM bank_accounts WHERE kind = 'TRUST' LIMIT 1")
            ).scalar_one()
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "users": users,
            "matters": matters,
            "operating": operating,
            "trust": trust,
        }


def _new_client(world: dict[str, Any], name: str = "AR Test Payer") -> UUID:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'A/R test setup', true)"))
        client_id: UUID = conn.execute(
            text(
                "INSERT INTO clients (firm_id, client_number, client_type, legal_name, status) "
                "VALUES (:f, :n, 'CORPORATE', :name, 'ACTIVE') RETURNING client_id"
            ),
            {"f": world["firm_id"], "n": f"CL-T{secrets.token_hex(4)}", "name": name},
        ).scalar_one()
    return client_id


def _invoice(
    world: dict[str, Any],
    client_id: UUID,
    day: str,
    amount: str,
    *,
    matter: int = 0,
    due: str = "2026-12-31",
) -> UUID:
    """Insert an ISSUED invoice of one line as the owner."""
    invoice_day = date.fromisoformat(day)
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'A/R test setup', true)"))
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
                "m": world["matters"][matter],
                "c": client_id,
                "d": invoice_day,
                "due": date.fromisoformat(due),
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
def _as(world: dict[str, Any], name: str) -> Iterator[ARService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield ARService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _d(value: str) -> date:
    return date.fromisoformat(value)


def _pay(world: dict[str, Any], client_id: UUID, amount: str, day: str = "2026-12-15", **kwargs: Any) -> Any:
    with _as(world, "Hannah Kerr") as svc:
        return svc.record_payment(
            client_id, _d(day), "CHECK", Decimal(amount), world["operating"], reference="1001", **kwargs
        )


def test_auto_allocation_oldest_first_and_apply_remainder(world: dict[str, Any]) -> None:
    client = _new_client(world)
    newer = _invoice(world, client, "2026-12-05", "200.00")
    older = _invoice(world, client, "2026-12-01", "300.00")

    result = _pay(world, client, "650.00")
    assert [(a.invoice_id, a.amount) for a in result.applications] == [
        (older, Decimal("300.00")),
        (newer, Decimal("200.00")),
    ]
    assert result.unapplied == Decimal("150.00")
    with _as(world, "Hannah Kerr") as svc:
        assert svc.open_items(client_id=client) == []
        unapplied = svc.unapplied_payments(client)
        assert [(u.payment_id, u.unapplied, u.amount) for u in unapplied] == [
            (result.payment_id, Decimal("150.00"), Decimal("650.00"))
        ]
        assert unapplied[0].client_name == "AR Test Payer"

    third = _invoice(world, client, "2026-12-10", "300.00")
    with _as(world, "Hannah Kerr") as svc:
        later = svc.apply_unapplied(result.payment_id, None, _d("2026-12-20"))
        assert [(a.invoice_id, a.amount) for a in later.applications] == [(third, Decimal("150.00"))]
        assert later.unapplied == Decimal("0.00")
        items = svc.open_items(client_id=client)
        assert [(i.invoice_id, i.balance) for i in items] == [(third, Decimal("150.00"))]
        assert svc.unapplied_payments(client) == []
        assert _code(lambda: svc.apply_unapplied(result.payment_id, None, _d("2026-12-20"))) == (
            "NOTHING_TO_APPLY"
        )


def test_explicit_allocation_and_payment_rules(world: dict[str, Any]) -> None:
    client = _new_client(world)
    other = _new_client(world, "Someone Else")
    a = _invoice(world, client, "2026-12-01", "300.00")
    b = _invoice(world, client, "2026-12-02", "200.00")
    foreign = _invoice(world, other, "2026-12-01", "50.00")

    with _as(world, "Hannah Kerr") as svc:

        def pay(amount: str, **kwargs: Any) -> Any:
            return svc.record_payment(
                client, _d("2026-12-15"), "ACH", Decimal(amount), world["operating"], **kwargs
            )

        assert _code(lambda: pay("100.00", allocations={foreign: Decimal("10.00")})) == "INVALID_ALLOCATION"
        assert _code(lambda: pay("500.00", allocations={a: Decimal("400.00")})) == "INVALID_ALLOCATION"
        assert _code(
            lambda: pay("300.00", allocations={a: Decimal("200.00"), b: Decimal("200.00")})
        ) == "INVALID_ALLOCATION"
        assert _code(lambda: pay("0.00")) == "INVALID_AMOUNT"
        assert _code(
            lambda: svc.record_payment(
                client, _d("2026-12-15"), "TRUST", Decimal("10.00"), world["trust"]
            )
        ) == "TRUST_PAYMENT_HERE"
        assert _code(
            lambda: svc.record_payment(client, _d("2026-12-15"), "CHECK", Decimal("10.00"), world["trust"])
        ) == "NOT_OPERATING_ACCOUNT"
        assert _code(
            lambda: svc.record_payment(
                client, _d("2026-12-15"), "BARTER", Decimal("10.00"), world["operating"]
            )
        ) == "INVALID_METHOD"
        # Nothing above changed a balance.
        assert [i.balance for i in svc.open_items(client_id=client)] == [Decimal("300.00"), Decimal("200.00")]

        chosen = pay("200.00", allocations={b: Decimal("150.00")})
        assert [(x.invoice_id, x.amount) for x in chosen.applications] == [(b, Decimal("150.00"))]
        assert chosen.unapplied == Decimal("50.00")
        held = pay("120.00", auto_apply=False)
        assert held.applications == [] and held.unapplied == Decimal("120.00")
        assert [i.balance for i in svc.open_items(client_id=client)] == [Decimal("300.00"), Decimal("50.00")]
        # The 120.00 held payment can then go to the oldest invoice.
        again = svc.apply_unapplied(held.payment_id, None, _d("2026-12-16"))
        assert [(x.invoice_id, x.amount) for x in again.applications] == [(a, Decimal("120.00"))]
        assert _code(
            lambda: svc.apply_unapplied(chosen.payment_id, {a: Decimal("100.00")}, _d("2026-12-16"))
        ) == "INVALID_ALLOCATION"

    with _as(world, "Daniel Okafor") as svc:
        assert _code(
            lambda: svc.record_payment(client, _d("2026-12-15"), "CHECK", Decimal("1.00"), world["operating"])
        ) == "PERMISSION_DENIED"


def test_return_payment_reopens_invoices(world: dict[str, Any]) -> None:
    client = _new_client(world)
    invoice = _invoice(world, client, "2026-12-01", "300.00")
    paid = _pay(world, client, "300.00", "2026-12-10")

    with _as(world, "Hannah Kerr") as svc:
        assert svc.open_items(client_id=client) == []
        assert _code(lambda: svc.return_payment(paid.payment_id, _d("2026-12-12"), "  ")) == "REASON_REQUIRED"
    with _as(world, "Daniel Okafor") as svc:
        assert _code(
            lambda: svc.return_payment(paid.payment_id, _d("2026-12-12"), "Bounced")
        ) == "PERMISSION_DENIED"
    with _as(world, "Victor Lund") as svc:
        svc.return_payment(paid.payment_id, _d("2026-12-12"), "Check bounced")
    with _as(world, "Hannah Kerr") as svc:
        items = svc.open_items(client_id=client)
        assert [(i.invoice_id, i.balance) for i in items] == [(invoice, Decimal("300.00"))]
        account = svc.invoice_account(invoice, _d("2026-12-31"))
        assert len(account.applications) == 2
        assert [a.amount for a in account.applications] == [Decimal("300.00"), Decimal("-300.00")]
        assert {a.payment_status for a in account.applications} == {"RETURNED"}
        assert account.paid == Decimal("0.00") and account.balance == Decimal("300.00")
        assert account.bucket == "0-30"  # the original bucket by invoice date
        assert _code(lambda: svc.return_payment(paid.payment_id, _d("2026-12-13"), "Again")) == (
            "PAYMENT_RETURNED"
        )
        assert _code(lambda: svc.apply_unapplied(paid.payment_id, None, _d("2026-12-13"))) == (
            "PAYMENT_RETURNED"
        )
        assert svc.unapplied_payments(client) == []


def test_credit_and_write_off_limits_and_permissions(world: dict[str, Any]) -> None:
    client = _new_client(world)
    invoice = _invoice(world, client, "2026-12-01", "300.00")
    day = _d("2026-12-20")

    with _as(world, "Daniel Okafor") as svc:
        assert _code(lambda: svc.credit(invoice, "10.00", day, "COURTESY", "n")) == "PERMISSION_DENIED"
        assert _code(lambda: svc.write_off(invoice, "10.00", day, "SETTLEMENT", "n")) == "PERMISSION_DENIED"
    with _as(world, "Victor Lund") as svc:  # may record payments but not write off
        assert _code(lambda: svc.write_off(invoice, "10.00", day, "SETTLEMENT", "n")) == "PERMISSION_DENIED"
        assert _code(lambda: svc.credit(invoice, "10.00", day, "SMALL_BALANCE", "n")) == "WRONG_REASON_CODE"
        assert _code(lambda: svc.credit(invoice, "10.00", day, "COURTESY", " ")) == "NOTE_REQUIRED"
        assert _code(lambda: svc.credit(invoice, "400.00", day, "COURTESY", "Too much")) == "OVER_ADJUSTED"
        assert _code(lambda: svc.credit(invoice, "0.00", day, "COURTESY", "Zero")) == "INVALID_AMOUNT"
        svc.credit(invoice, "100.00", day, "COURTESY", "Goodwill")
    with _as(world, "Hannah Kerr") as svc:
        assert _code(lambda: svc.write_off(invoice, "10.00", day, "COURTESY", "n")) == "WRONG_REASON_CODE"
        assert _code(lambda: svc.write_off(invoice, "250.00", day, "UNCOLLECTIBLE", "Too much")) == (
            "OVER_ADJUSTED"
        )
        assert [i.balance for i in svc.open_items(client_id=client)] == [Decimal("200.00")]
        svc.write_off(invoice, "200.00", day, "SETTLEMENT", "Settled for less")
        assert svc.open_items(client_id=client) == []
        assert _code(lambda: svc.write_off(invoice, "1.00", day, "OTHER", "More")) == "OVER_ADJUSTED"
        account = svc.invoice_account(invoice, _d("2026-12-31"))
        assert [(a.kind, a.amount) for a in account.adjustments] == [
            ("CREDIT", Decimal("100.00")),
            ("WRITE_OFF", Decimal("200.00")),
        ]
        assert account.balance == Decimal("0.00") and account.bucket is None


def test_reminders_by_level_and_paused_by_dispute(world: dict[str, Any]) -> None:
    client = _new_client(world, "Slow Payer")
    invoice = _invoice(world, client, "2026-12-01", "300.00", due="2026-12-10")

    with _as(world, "Daniel Okafor") as svc:
        assert _code(lambda: svc.send_reminder(invoice, None, _d("2026-12-25"))) == "PERMISSION_DENIED"
    with _as(world, "Hannah Kerr") as svc:
        assert _code(lambda: svc.send_reminder(invoice, None, _d("2026-12-15"))) == "NO_REMINDER_DUE"
        assert _code(lambda: svc.send_reminder(invoice, 4, _d("2026-12-25"))) == "INVALID_LEVEL"
        assert _code(lambda: svc.send_reminder(invoice, 1, _d("2026-12-25"), "SMOKE")) == "INVALID_CHANNEL"
        assert svc.send_reminder(invoice, None, _d("2026-12-25")) == 1
        assert _code(lambda: svc.send_reminder(invoice, None, _d("2026-12-26"))) == "NO_REMINDER_DUE"
        assert _code(lambda: svc.send_reminder(invoice, 1, _d("2026-12-26"))) == "REMINDER_ALREADY_SENT"
        assert svc.send_reminder(invoice, None, _d("2027-01-30"), "PRINT") == 2

        dispute = svc.open_dispute(invoice, _d("2027-02-01"), "Client says the hours are wrong")
        assert _code(lambda: svc.open_dispute(invoice, _d("2027-02-02"), "Again")) == "DISPUTE_ALREADY_OPEN"
        assert _code(lambda: svc.send_reminder(invoice, None, _d("2027-03-10"))) == "NO_REMINDER_DUE"
        assert _code(lambda: svc.send_reminder(invoice, 3, _d("2027-03-10"))) == "INVOICE_DISPUTED"
        report = svc.aging(AS_OF)
        row = next(r for r in report.rows if r.client_id == client)
        assert row.disputed_invoices == 1 and row.client_name == "Slow Payer"

        assert _code(lambda: svc.resolve_dispute(dispute, _d("2027-02-10"), " ")) == "RESOLUTION_REQUIRED"
        assert _code(lambda: svc.resolve_dispute(dispute, _d("2027-01-31"), "Fixed")) == "RESOLVED_TOO_EARLY"
        svc.resolve_dispute(dispute, _d("2027-02-10"), "Hours corrected, client agreed")
        assert _code(lambda: svc.resolve_dispute(dispute, _d("2027-02-11"), "Again")) == "DISPUTE_NOT_OPEN"
        assert svc.send_reminder(invoice, None, _d("2027-03-10")) == 3

        account = svc.invoice_account(invoice, _d("2027-03-10"))
        assert [(r.level, r.channel) for r in account.reminders] == [(1, "EMAIL"), (2, "PRINT"), (3, "EMAIL")]
        assert [(d.status, d.resolution) for d in account.disputes] == [
            ("RESOLVED", "Hours corrected, client agreed")
        ]
        assert account.bucket == "91-120"
        report = svc.aging(AS_OF)
        assert next(r for r in report.rows if r.client_id == client).disputed_invoices == 0


def test_aging_totals_equal_open_balances(world: dict[str, Any]) -> None:
    client = _new_client(world, "Aging Payer")
    older = _invoice(world, client, "2026-12-01", "100.00")
    _invoice(world, client, "2026-12-20", "50.00")
    with _as(world, "Hannah Kerr") as svc:
        svc.credit(older, "30.00", _d("2026-12-22"), "BILLING_ERROR", "Wrong rate")

    with _as(world, "Victor Lund") as svc:
        report = svc.aging(_d("2027-02-15"))
        row = next(r for r in report.rows if r.client_id == client)
        assert row.buckets["61-90"] == Decimal("70.00")
        assert row.buckets["31-60"] == Decimal("50.00")
        assert row.total == Decimal("120.00")
        items = svc.open_items()
        total = sum((i.balance for i in items), Decimal("0.00"))
        assert report.grand_total == total > 0
        assert sum(report.bucket_totals.values(), Decimal("0.00")) == total
        assert sum((r.total for r in report.rows), Decimal("0.00")) == total
        by_matter = svc.open_items(client_id=client, matter_id=world["matters"][0])
        assert len(by_matter) == 2
        assert svc.open_items(client_id=client, matter_id=world["matters"][1]) == []


def test_aging_leaves_out_invoices_dated_after_as_of(world: dict[str, Any]) -> None:
    client = _new_client(world, "Future Payer")
    future = _invoice(world, client, "2026-12-20", "75.00")
    with _as(world, "Victor Lund") as svc:
        early = svc.aging(_d("2026-12-10"))
        assert all(r.client_id != client for r in early.rows)
        assert svc.invoice_account(future, _d("2026-12-10")).bucket is None
        on_day = svc.aging(_d("2026-12-20"))
        row = next(r for r in on_day.rows if r.client_id == client)
        assert row.buckets["0-30"] == Decimal("75.00")
        assert svc.invoice_account(future, _d("2026-12-20")).bucket == "0-30"


def test_walls_hide_invoices(world: dict[str, Any]) -> None:
    client = _new_client(world, "Walled Payer")
    visible = _invoice(world, client, "2026-12-01", "100.00", matter=0)
    walled = _invoice(world, client, "2026-12-02", "200.00", matter=2)
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'A/R test setup', true)"))
        conn.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:f, :m, :u, 'Test wall', :by)"
            ),
            {
                "f": world["firm_id"],
                "m": world["matters"][2],
                "u": world["users"]["Victor Lund"],
                "by": world["users"]["Hannah Kerr"],
            },
        )

    with _as(world, "Hannah Kerr") as svc:
        assert {i.invoice_id for i in svc.open_items(client_id=client)} == {visible, walled}
    with _as(world, "Victor Lund") as svc:
        assert [i.invoice_id for i in svc.open_items(client_id=client)] == [visible]
        assert _code(lambda: svc.credit(walled, "10.00", _d("2026-12-20"), "COURTESY", "n")) == (
            "INVOICE_NOT_FOUND"
        )
        assert _code(lambda: svc.invoice_account(walled)) == "INVOICE_NOT_FOUND"
        assert _code(lambda: svc.open_dispute(walled, _d("2026-12-20"), "No")) == "INVOICE_NOT_FOUND"
        assert _code(lambda: svc.send_reminder(walled, 1, _d("2026-12-31"))) == "INVOICE_NOT_FOUND"
        paid = svc.record_payment(client, _d("2026-12-15"), "WIRE", Decimal("500.00"), world["operating"])
        # Only the visible invoice is paid; the walled one is left alone.
        assert [(a.invoice_id, a.amount) for a in paid.applications] == [(visible, Decimal("100.00"))]
        assert paid.unapplied == Decimal("400.00")
    with _as(world, "Hannah Kerr") as svc:
        assert [(i.invoice_id, i.balance) for i in svc.open_items(client_id=client)] == [
            (walled, Decimal("200.00"))
        ]
