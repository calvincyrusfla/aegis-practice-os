"""Trust payments of invoices: apply trust to an invoice and record the TRUST payment.
All data here is synthetic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Connection, Engine, text

from aegis.ar.trust_payments import apply_trust_to_invoice, settle_pending, settle_trust_application
from aegis.auth.permissions import Permission
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.trust import TrustService
from aegis.web.session import SessionUser
from tests.test_trust_posting import TrustWorld, make_trust_world

pytestmark = pytest.mark.db

ON = date(2026, 11, 2)
APPLIED = date(2026, 11, 5)


@contextmanager
def engine_owner(engine: Engine) -> Iterator[Connection]:
    """An owner transaction that sets an audit reason first."""
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Synthetic test data', true)"))
        yield connection


def _user(w: TrustWorld, user_id: uuid.UUID) -> SessionUser:
    return SessionUser(
        user_id, w.firm, "Synthetic User", "Synthetic Firm", ("MANAGING_PARTNER",), frozenset(Permission)
    )


def _world(
    engine: Engine, name: str, consent: str = "YES", total: str = "9000.00"
) -> tuple[TrustWorld, uuid.UUID]:
    """A trust world with an issued invoice and the matter's consent setting."""
    w = make_trust_world(engine, name)
    with engine_owner(engine) as connection:
        connection.execute(
            text(
                "INSERT INTO matter_billing_terms (matter_id, firm_id, trust_apply_consent) "
                "VALUES (:m, :f, :c)"
            ),
            {"m": w.matter, "f": w.firm, "c": consent},
        )
        invoice = connection.execute(
            text(
                "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
                "due_date, status, fees_total, total, issued_at) "
                "VALUES (:f, 'INV-T-1', :m, :c, '2026-11-02', '2026-12-02', 'ISSUED', :t, :t, now()) "
                "RETURNING invoice_id"
            ),
            {"f": w.firm, "m": w.matter, "c": w.client, "t": total},
        ).scalar_one()
    assert isinstance(invoice, uuid.UUID)
    return w, invoice


def _fund(engine: Engine, w: TrustWorld, amount: str = "20000.00") -> None:
    with firm_session(engine, w.firm, w.requester) as session:
        entry = TrustService(session).deposit(
            w.matter, w.bank, amount, ON, "WIRE", "REF-1", "Synthetic Payor Inc.", "Synthetic retainer"
        )
    with firm_session(engine, w.firm, w.approver) as session:
        TrustService(session).clear_deposit(entry)


def _balance(engine: Engine, w: TrustWorld, invoice: uuid.UUID) -> Decimal:
    with firm_session(engine, w.firm, w.requester) as session:
        value = session.execute(text("SELECT aegis_invoice_balance(:i)"), {"i": invoice}).scalar_one()
    assert isinstance(value, Decimal)
    return value


def _payments(engine: Engine, w: TrustWorld) -> list[tuple[str, Decimal, uuid.UUID | None]]:
    with firm_session(engine, w.firm, w.requester) as session:
        rows = session.execute(text("SELECT method, amount, trust_entry_id FROM payments")).all()
    return [(r.method, r.amount, r.trust_entry_id) for r in rows]


def test_immediate_application_creates_trust_payment(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Immediate Firm")
    _fund(db_engine, w)
    with firm_session(db_engine, w.firm, w.requester) as session:
        result = apply_trust_to_invoice(session, _user(w, w.requester), invoice, "1000.00", APPLIED)
    assert result.status == "POSTED"
    assert result.payment_id is not None
    payments = _payments(db_engine, w)
    assert len(payments) == 1
    assert payments[0][0] == "TRUST"
    assert payments[0][1] == Decimal("1000.00")
    assert payments[0][2] is not None
    assert _balance(db_engine, w, invoice) == Decimal("8000.00")
    with firm_session(db_engine, w.firm, w.requester) as session:
        assert TrustService(session).balance(w.matter).balance == Decimal("19000.00")


def test_above_threshold_waits_then_settles_once(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Pending Firm")
    _fund(db_engine, w)
    with firm_session(db_engine, w.firm, w.requester) as session:
        result = apply_trust_to_invoice(session, _user(w, w.requester), invoice, "6000.00", APPLIED)
    assert result.status == "PENDING"
    assert result.payment_id is None
    assert _payments(db_engine, w) == []
    approver = _user(w, w.approver)
    with firm_session(db_engine, w.firm, w.approver) as session:
        TrustService(session).approve(result.request_id)
        payment = settle_pending(session, approver, result.request_id)
    assert payment is not None
    with firm_session(db_engine, w.firm, w.approver) as session:
        assert settle_pending(session, approver, result.request_id) == payment
    assert len(_payments(db_engine, w)) == 1
    assert _balance(db_engine, w, invoice) == Decimal("3000.00")


@pytest.mark.parametrize("consent", ["NO", "ASK"])
def test_consent_refused(db_engine: Engine, consent: str) -> None:
    w, invoice = _world(db_engine, f"Trust Pay Consent {consent} Firm", consent)
    _fund(db_engine, w)
    with pytest.raises(AegisError) as caught:
        with firm_session(db_engine, w.firm, w.requester) as session:
            apply_trust_to_invoice(session, _user(w, w.requester), invoice, "100.00", APPLIED)
    assert caught.value.code == "TRUST_CONSENT_REQUIRED"
    assert _payments(db_engine, w) == []


def test_ask_with_client_approval_is_allowed(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Ask Approved Firm", "ASK")
    _fund(db_engine, w)
    with firm_session(db_engine, w.firm, w.requester) as session:
        result = apply_trust_to_invoice(
            session, _user(w, w.requester), invoice, "100.00", APPLIED, client_approved=True
        )
    assert result.status == "POSTED"


def test_other_matters_invoice_refused(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Other Matter Firm")
    _fund(db_engine, w)
    with engine_owner(db_engine) as connection:
        other = connection.execute(
            text(
                "INSERT INTO matters (firm_id, client_id, matter_number, title, practice_area, "
                "billing_arrangement, status, responsible_attorney_id) "
                "VALUES (:f, :c, '2026-0001-002', 'Other matter', 'Civil litigation', 'HOURLY', 'OPEN', :u) "
                "RETURNING matter_id"
            ),
            {"f": w.firm, "c": w.client, "u": w.requester},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO matter_billing_terms (matter_id, firm_id, trust_apply_consent) "
                "VALUES (:m, :f, 'YES')"
            ),
            {"m": other, "f": w.firm},
        )
        other_invoice = connection.execute(
            text(
                "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
                "due_date, status, fees_total, total, issued_at) "
                "VALUES (:f, 'INV-T-2', :m, :c, '2026-11-02', '2026-12-02', 'ISSUED', 500, 500, now()) "
                "RETURNING invoice_id"
            ),
            {"f": w.firm, "m": other, "c": w.client},
        ).scalar_one()
    user = _user(w, w.requester)
    # The other matter holds no trust money, so the application is refused.
    with pytest.raises(AegisError):
        with firm_session(db_engine, w.firm, w.requester) as session:
            apply_trust_to_invoice(session, user, other_invoice, "100.00", APPLIED)
    # Settling a trust entry of this matter against the other matter's invoice is refused too.
    with firm_session(db_engine, w.firm, w.requester) as session:
        posted = TrustService(session).request(
            w.matter, w.bank, "INVOICE_APPLICATION", "100.00", "Synthetic Client LLC", "Applied", "INV-T-1"
        )
    assert posted.posted_entry_id is not None
    with pytest.raises(AegisError) as caught:
        with firm_session(db_engine, w.firm, w.requester) as session:
            settle_trust_application(session, user, posted.posted_entry_id, other_invoice)
    assert caught.value.code == "TRUST_MATTER_MISMATCH"


def test_amount_over_trust_balance_refused(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Overdraft Firm")
    _fund(db_engine, w, "300.00")
    with pytest.raises(AegisError) as caught:
        with firm_session(db_engine, w.firm, w.requester) as session:
            apply_trust_to_invoice(session, _user(w, w.requester), invoice, "400.00", APPLIED)
    assert caught.value.code == "TRUST_OVERDRAFT"
    assert _payments(db_engine, w) == []


def test_amount_over_invoice_balance_refused(db_engine: Engine) -> None:
    w, invoice = _world(db_engine, "Trust Pay Over Invoice Firm", total="200.00")
    _fund(db_engine, w)
    with pytest.raises(AegisError) as caught:
        with firm_session(db_engine, w.firm, w.requester) as session:
            apply_trust_to_invoice(session, _user(w, w.requester), invoice, "250.00", APPLIED)
    assert caught.value.code == "OVER_APPLIED_INVOICE"
