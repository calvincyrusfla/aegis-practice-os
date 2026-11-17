"""Portal services: invitations, activation, the client's own invoices, payments and trust statements.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.portal.service import ClientPortal, PortalAdmin, activate_account
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)

# A client with an issued invoice and a contact with an email address.
CONTACT_WITH_INVOICES = """
SELECT c.contact_id FROM client_contacts c
WHERE c.email IS NOT NULL AND EXISTS (
    SELECT 1 FROM invoices i WHERE i.bill_to_client_id = c.client_id
    AND i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL)
ORDER BY c.client_id, c.contact_id LIMIT 1
"""

CONTACT_WITH_TRUST = """
SELECT c.contact_id FROM client_contacts c
WHERE c.email IS NOT NULL AND EXISTS (
    SELECT 1 FROM trust_ledger_entries t JOIN matters m ON m.matter_id = t.matter_id
    WHERE m.client_id = c.client_id)
ORDER BY c.client_id, c.contact_id LIMIT 1
"""


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_portal_service_{secrets.token_hex(4)}"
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
        yield {"engine": engine, "firm_id": firm_id, "users": users}


@contextmanager
def _admin(world: dict[str, Any], name: str = "Hannah Kerr") -> Iterator[PortalAdmin]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield PortalAdmin(session, user)


@contextmanager
def _portal(world: dict[str, Any], account_id: UUID) -> Iterator[ClientPortal]:
    with firm_session(world["engine"], world["firm_id"], None) as session:
        yield ClientPortal(session, account_id)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _owner(world: dict[str, Any], sql: str, **params: Any) -> Any:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Portal test setup', true)"))
        result = conn.execute(text(sql), params)
        return result.scalars().all() if result.returns_rows else []


def _one(world: dict[str, Any], sql: str, **params: Any) -> Any:
    rows = _owner(world, sql, **params)
    assert rows, f"The demo data has no row for: {sql}"
    return rows[0]


def _activate(world: dict[str, Any], token: str) -> UUID:
    with firm_session(world["engine"], world["firm_id"], None) as session:
        return activate_account(session, token)


def _signed_in(world: dict[str, Any], contact_id: UUID) -> UUID:
    with _admin(world) as admin:
        view = admin.invite(contact_id)
    assert view.invite_token is not None
    return _activate(world, view.invite_token)


def _client_of(world: dict[str, Any], contact_id: UUID) -> UUID:
    return UUID(
        str(_one(world, "SELECT client_id FROM client_contacts WHERE contact_id = :c", c=contact_id))
    )


# --------------------------------------------------------------------------- firm side


def test_invite_needs_record_payments(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_INVOICES)
    with _admin(world, "Priya Raman") as admin:
        with pytest.raises(PermissionDenied) as caught:
            admin.invite(contact_id)
        assert caught.value.code == "PERMISSION_DENIED"
        assert _code(lambda: admin.list_accounts()) == "PERMISSION_DENIED"
        assert _code(lambda: admin.activity()) == "PERMISSION_DENIED"


def test_invite_needs_an_email(world: dict[str, Any]) -> None:
    contact_id = _one(world, "SELECT contact_id FROM client_contacts ORDER BY contact_id DESC LIMIT 1")
    email = _one(world, "SELECT email::text FROM client_contacts WHERE contact_id = :c", c=contact_id)
    _owner(world, "UPDATE client_contacts SET email = NULL WHERE contact_id = :c", c=contact_id)
    try:
        with _admin(world) as admin:
            assert _code(lambda: admin.invite(contact_id)) == "CONTACT_EMAIL_REQUIRED"
    finally:
        restore = "UPDATE client_contacts SET email = :e WHERE contact_id = :c"
        _owner(world, restore, e=email, c=contact_id)


def test_invite_and_activate(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_INVOICES)
    with _admin(world) as admin:
        view = admin.invite(contact_id)
    assert view.status == "INVITED"
    assert view.invite_token is not None and len(view.invite_token) >= 40
    assert view.invite_link == f"/portal/activate/{view.invite_token}"
    stored = _one(
        world, "SELECT invite_token_hash FROM portal_accounts WHERE account_id = :a", a=view.account_id
    )
    assert stored == hashlib.sha256(view.invite_token.encode()).hexdigest()

    message = _owner(
        world,
        "SELECT body FROM outbox_messages WHERE kind = 'PORTAL_INVITE' AND related_id = :a",
        a=view.account_id,
    )
    assert len(message) == 1
    assert f"/portal/activate/{view.invite_token}" in message[0]

    assert _code(lambda: _activate(world, "not-a-real-token-" + "x" * 30)) == "INVITE_INVALID"
    assert _activate(world, view.invite_token) == view.account_id
    state = _one(
        world,
        "SELECT status || ':' || (invite_token_hash IS NULL)::text || ':' "
        "|| (activated_at IS NOT NULL)::text FROM portal_accounts WHERE account_id = :a",
        a=view.account_id,
    )
    assert state == "ACTIVE:true:true"
    # The link works once.
    assert _code(lambda: _activate(world, view.invite_token or "")) == "INVITE_INVALID"

    # Inviting again issues a fresh token and a second outbox message.
    with _admin(world) as admin:
        again = admin.invite(contact_id)
        assert again.account_id == view.account_id
        assert again.status == "INVITED" and again.invite_token != view.invite_token
        listed = admin.list_accounts(client_id=view.client_id)
    assert [a.account_id for a in listed] == [view.account_id]
    assert all(a.invite_token is None for a in listed)
    assert again.invite_token is not None
    _activate(world, again.invite_token)


def test_disabled_account_refused(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_TRUST)
    with _admin(world) as admin:
        view = admin.invite(contact_id)
        assert view.invite_token is not None
        token = view.invite_token
        disabled = admin.disable(view.account_id)
    assert disabled.status == "DISABLED"
    assert _code(lambda: _activate(world, token)) == "INVITE_INVALID"
    with pytest.raises(PermissionDenied) as caught:
        with _portal(world, view.account_id):
            pass
    assert caught.value.code == "ACCOUNT_DISABLED"
    # An invited account that is not yet active cannot be used either.
    with _admin(world) as admin:
        reinvited = admin.invite(contact_id)
    assert _code(lambda: _open(world, reinvited.account_id)) == "ACCOUNT_NOT_ACTIVE"
    assert reinvited.invite_token is not None
    _activate(world, reinvited.invite_token)


def _open(world: dict[str, Any], account_id: UUID) -> None:
    with _portal(world, account_id):
        pass


# --------------------------------------------------------------------------- client side


def test_client_side_lists(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_INVOICES)
    account_id = _signed_in(world, contact_id)
    client_id = _client_of(world, contact_id)
    with _portal(world, account_id) as portal:
        every = portal.invoices("ALL", as_of=ANCHOR)
        open_rows = portal.invoices("OPEN", as_of=ANCHOR)
        paid_rows = portal.invoices("PAID", as_of=ANCHOR)
        payments = portal.payments()
        assert _code(lambda: portal.invoices("DRAFT")) == "INVALID_FILTER"
    assert every
    assert len(open_rows) + len(paid_rows) == len(every)
    assert all(r.balance > 0 and r.status == "OPEN" for r in open_rows)
    assert all(r.balance <= 0 and r.days_past_due == 0 for r in paid_rows)
    for row in every:
        assert row.balance <= row.total - row.paid
        assert row.invoice_number

    visible = {r.invoice_id for r in every}
    expected = set(
        _owner(
            world,
            "SELECT invoice_id FROM invoices WHERE bill_to_client_id = :c "
            "AND status IN ('ISSUED', 'SENT') AND credit_of_invoice_id IS NULL",
            c=client_id,
        )
    )
    assert visible == expected
    payment_ids = set(_owner(world, "SELECT payment_id FROM payments WHERE client_id = :c", c=client_id))
    assert {p.payment_id for p in payments} == payment_ids
    for payment in payments:
        assert all(a.invoice_number for a in payment.applied)


def test_trust_statement(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_TRUST)
    account_id = _signed_in(world, contact_id)
    client_id = _client_of(world, contact_id)
    with _portal(world, account_id) as portal:
        statements = portal.trust_statement(ANCHOR, date(2020, 1, 1))
        assert _code(lambda: portal.trust_statement(date(2026, 1, 1), ANCHOR)) == "INVALID_DATE_RANGE"
    assert statements
    own = set(_owner(world, "SELECT matter_id FROM matters WHERE client_id = :c", c=client_id))
    for statement in statements:
        assert statement.matter_id in own
        balance = statement.opening_balance
        for entry in statement.entries:
            balance += (entry.deposit or 0) - (entry.withdrawal or 0)
            assert entry.balance == balance
        assert statement.closing_balance == balance
        ledger = _one(
            world,
            "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries "
            "WHERE matter_id = :m AND transaction_date <= :d",
            m=statement.matter_id,
            d=ANCHOR,
        )
        assert statement.closing_balance == ledger


def test_other_clients_and_drafts_not_found(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_INVOICES)
    account_id = _signed_in(world, contact_id)
    client_id = _client_of(world, contact_id)
    other_invoice = _one(
        world,
        "SELECT invoice_id FROM invoices WHERE bill_to_client_id <> :c AND status IN ('ISSUED', 'SENT') "
        "ORDER BY invoice_id LIMIT 1",
        c=client_id,
    )
    hidden_own = _owner(
        world,
        "SELECT invoice_id FROM invoices WHERE bill_to_client_id = :c AND status IN ('DRAFT', 'VOID')",
        c=client_id,
    )
    with _portal(world, account_id) as portal:
        with pytest.raises(NotFound):
            portal.invoice(other_invoice)
        with pytest.raises(NotFound):
            portal.invoice_pdf(other_invoice, True)
        for invoice_id in hidden_own:
            with pytest.raises(NotFound):
                portal.invoice(invoice_id)
        with pytest.raises(NotFound):
            portal.invoice(UUID(int=0))
        listed = {r.invoice_id for r in portal.invoices("ALL", as_of=ANCHOR)}
    assert other_invoice not in listed
    assert not listed & set(hidden_own)
    count = _one(
        world,
        "SELECT count(*) FROM portal_activity WHERE account_id = :a AND object_id = :i",
        a=account_id,
        i=other_invoice,
    )
    assert count == 0


def test_activity_rows_for_each_kind(world: dict[str, Any]) -> None:
    contact_id = _one(world, CONTACT_WITH_INVOICES)
    account_id = _signed_in(world, contact_id)
    client_id = _client_of(world, contact_id)
    checkout_id = _one(
        world,
        "INSERT INTO checkout_payments (firm_id, client_id, account_id, method, amount) "
        "VALUES (:f, :c, :a, 'CARD', 125.50) RETURNING checkout_id",
        f=world["firm_id"],
        c=client_id,
        a=account_id,
    )
    with _portal(world, account_id) as portal:
        portal.record_sign_in()
        invoice = portal.invoices("ALL", as_of=ANCHOR)[0]
        detail = portal.invoice(invoice.invoice_id)
        pdf = portal.invoice_pdf(invoice.invoice_id, True)
        portal.trust_statement(ANCHOR)
        portal.record_payment_start(checkout_id)
    assert detail.invoice.invoice_id == invoice.invoice_id
    assert pdf.startswith(b"%PDF")
    signed_in = _one(
        world,
        "SELECT last_sign_in_at IS NOT NULL FROM portal_accounts WHERE account_id = :a",
        a=account_id,
    )
    assert signed_in is True

    with _admin(world) as admin:
        rows = admin.activity(client_id=client_id)
        everyone = admin.activity(limit=5)
    mine = [r for r in rows if r.account_id == account_id]
    kinds = {r.kind for r in mine}
    assert kinds >= {
        "SIGN_IN",
        "VIEW_INVOICE",
        "DOWNLOAD_INVOICE",
        "VIEW_TRUST_STATEMENT",
        "START_PAYMENT",
    }
    own = {r.kind: r.label for r in mine if r.object_id in (None, invoice.invoice_id, checkout_id)}
    assert own["VIEW_INVOICE"] == f"Viewed invoice {invoice.invoice_number}"
    assert own["DOWNLOAD_INVOICE"] == f"Downloaded invoice {invoice.invoice_number}"
    assert own["SIGN_IN"] == "Signed in"
    assert own["VIEW_TRUST_STATEMENT"] == "Viewed trust statement"
    assert own["START_PAYMENT"] == "Started a payment of $125.50"
    assert all(r.account_name for r in mine)
    assert [r.occurred_at for r in rows] == sorted((r.occurred_at for r in rows), reverse=True)
    assert len(everyone) <= 5
