"""TrustReconciliationService: statements, matching, three-way results, sign-off and supersede.

All data here is synthetic.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from aegis.auth.permissions import Permission
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.trust import TrustService
from aegis.trust.reconciliation_service import ReconciliationResult, TrustReconciliationService
from aegis.web.session import SessionUser
from tests.test_trust_posting import TrustWorld, make_trust_world

pytestmark = pytest.mark.db

RECONCILER = frozenset({Permission.trust_reconcile, Permission.view_trust})
READER = frozenset({Permission.view_trust})


def _user(w: TrustWorld, permissions: frozenset[Permission] = RECONCILER) -> SessionUser:
    return SessionUser(
        user_id=w.approver,
        firm_id=w.firm,
        full_name="A. Approver",
        firm_name="Synthetic Firm",
        role_keys=(),
        permissions=permissions,
    )


def _today(engine: Engine, w: TrustWorld) -> date:
    with firm_session(engine, w.firm, w.requester) as session:
        value = session.execute(text("SELECT (now() AT TIME ZONE 'America/New_York')::date")).scalar_one()
    assert isinstance(value, date)
    return value


def _month(day: date) -> tuple[date, date]:
    return day.replace(day=1), day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _wire(engine: Engine, w: TrustWorld, first: date, amount: str = "1000.00") -> None:
    with firm_session(engine, w.firm, w.requester) as session:
        TrustService(session).deposit(
            w.matter, w.bank, amount, first, "WIRE", "WIRE-1", "Synthetic Payor", "Retainer"
        )


def _statement(
    engine: Engine,
    w: TrustWorld,
    first: date,
    last: date,
    lines: list[tuple[date, str, str, str | None]],
    closing: str,
) -> None:
    with firm_session(engine, w.firm, w.approver) as session:
        service = TrustReconciliationService(session, _user(w))
        service.add_statement(
            w.bank, first, last, "0.00", closing, [(d, Decimal(a), desc, ref) for d, a, desc, ref in lines]
        )


def _reconcile(engine: Engine, w: TrustWorld, last: date) -> ReconciliationResult:
    with firm_session(engine, w.firm, w.approver) as session:
        return TrustReconciliationService(session, _user(w)).reconcile(w.bank, last)


def _sign(engine: Engine, w: TrustWorld, reconciliation_id: UUID) -> None:
    with firm_session(engine, w.firm, w.approver) as session:
        TrustReconciliationService(session, _user(w)).sign_off(reconciliation_id)


def test_clean_month_is_signed_off(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon Clean Firm")
    first, last = _month(_today(db_engine, w))
    _wire(db_engine, w, first)
    _statement(db_engine, w, first, last, [(first, "1000.00", "Wire in", "WIRE-1")], "1000.00")

    result = _reconcile(db_engine, w, last)
    assert result.status == "DRAFT"
    assert result.difference == Decimal("0.00")
    assert result.bank_balance == Decimal("1000.00")
    assert result.journal_balance == Decimal("1000.00")
    assert result.client_ledger_total == Decimal("1000.00")
    assert result.outstanding == []
    assert [b.balance for b in result.per_matter] == [Decimal("1000.00")]
    assert result.per_matter[0].matter_number == "2026-0001-001"

    _sign(db_engine, w, result.reconciliation_id)
    with firm_session(db_engine, w.firm, w.approver) as session:
        service = TrustReconciliationService(session, _user(w))
        rows = service.list_reconciliations(w.bank, last.year)
        assert [r.status for r in rows] == ["SIGNED_OFF"]
        assert rows[0].signed_off_by == w.approver
        months = service.status_by_month(last)
        assert [(m.month, m.status) for m in months] == [(first, "reconciled")]
        matched = session.execute(
            text("SELECT count(*) FROM bank_statement_lines WHERE matched_entry_id IS NOT NULL")
        ).scalar_one()
        assert matched == 1


def test_outstanding_deposit_and_check(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon Outstanding Firm")
    first, last = _month(_today(db_engine, w))
    _wire(db_engine, w, first)
    with firm_session(db_engine, w.firm, w.requester) as session:
        TrustService(session).deposit(
            w.matter, w.bank, "500.00", first, "CHECK", "CHK-77", "Synthetic Payor", "Second payment"
        )
        TrustService(session).request(w.matter, w.bank, "DISBURSEMENT", "200.00", "Synthetic Payee", "Costs")
    _statement(db_engine, w, first, last, [(first, "1000.00", "Wire in", "WIRE-1")], "1000.00")

    result = _reconcile(db_engine, w, last)
    assert result.outstanding_deposits == Decimal("500.00")
    assert result.outstanding_checks == Decimal("200.00")
    assert result.adjusted_bank_balance == Decimal("1300.00")
    assert result.journal_balance == Decimal("1300.00")
    assert result.difference == Decimal("0.00")
    kinds = sorted((o.kind, o.amount) for o in result.outstanding)
    assert kinds == [("CHECK", Decimal("-200.00")), ("DEPOSIT", Decimal("500.00"))]
    assert all(o.matter_number == "2026-0001-001" for o in result.outstanding)
    assert any(o.reference == "CHK-77" for o in result.outstanding)
    assert len(result.explanations) == 2

    _sign(db_engine, w, result.reconciliation_id)


def test_missing_ledger_entry_shows_difference_and_refuses_sign_off(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon Missing Firm")
    first, last = _month(_today(db_engine, w))
    _wire(db_engine, w, first)
    _statement(
        db_engine,
        w,
        first,
        last,
        [(first, "1000.00", "Wire in", "WIRE-1"), (first, "300.00", "Unrecorded deposit", None)],
        "1300.00",
    )

    result = _reconcile(db_engine, w, last)
    assert result.difference == Decimal("300.00")
    assert any(
        "Unrecorded deposit" in line and "no matching ledger entry" in line for line in result.explanations
    )

    with pytest.raises(AegisError) as caught:
        _sign(db_engine, w, result.reconciliation_id)
    assert caught.value.code == "RECONCILIATION_DIFFERENCE"
    with firm_session(db_engine, w.firm, w.approver) as session:
        rows = TrustReconciliationService(session, _user(w)).list_reconciliations(w.bank)
        assert [r.status for r in rows] == ["DRAFT"]
        months = TrustReconciliationService(session, _user(w)).status_by_month(last)
        assert [m.status for m in months] == ["draft"]


def test_supersede_replaces_signed_off_reconciliation(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon Supersede Firm")
    first, last = _month(_today(db_engine, w))
    _wire(db_engine, w, first)
    _statement(db_engine, w, first, last, [(first, "1000.00", "Wire in", "WIRE-1")], "1000.00")
    original = _reconcile(db_engine, w, last)

    with pytest.raises(AegisError) as caught:
        with firm_session(db_engine, w.firm, w.approver) as session:
            TrustReconciliationService(session, _user(w)).supersede(original.reconciliation_id)
    assert caught.value.code == "RECONCILIATION_NOT_SIGNED_OFF"

    _sign(db_engine, w, original.reconciliation_id)
    with pytest.raises(AegisError) as caught:
        _reconcile(db_engine, w, last)
    assert caught.value.code == "RECONCILIATION_EXISTS"

    with firm_session(db_engine, w.firm, w.approver) as session:
        newer = TrustReconciliationService(session, _user(w)).supersede(original.reconciliation_id)
    assert newer.reconciliation_id != original.reconciliation_id
    assert newer.status == "DRAFT"
    assert newer.difference == Decimal("0.00")
    assert newer.outstanding == []

    _sign(db_engine, w, newer.reconciliation_id)
    with firm_session(db_engine, w.firm, w.approver) as session:
        service = TrustReconciliationService(session, _user(w))
        rows = service.list_reconciliations(w.bank, None)
        assert len(rows) == 2
        by_id = {r.reconciliation_id: r for r in rows}
        assert by_id[newer.reconciliation_id].supersedes_id == original.reconciliation_id
        assert by_id[original.reconciliation_id].status == "SIGNED_OFF"
        assert [m.status for m in service.status_by_month(last)] == ["reconciled"]


def test_missing_statement_and_missing_month(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon No Statement Firm")
    first, last = _month(_today(db_engine, w))
    _wire(db_engine, w, first)
    with pytest.raises(AegisError) as caught:
        _reconcile(db_engine, w, last)
    assert caught.value.code == "STATEMENT_MISSING"
    with firm_session(db_engine, w.firm, w.approver) as session:
        months = TrustReconciliationService(session, _user(w)).status_by_month(last)
    assert [(m.month, m.status, m.reconciliation_id) for m in months] == [(first, "missing", None)]


def test_permissions(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Recon Permission Firm")
    first, last = _month(_today(db_engine, w))
    with firm_session(db_engine, w.firm, w.approver) as session:
        reader = TrustReconciliationService(session, _user(w, READER))
        with pytest.raises(AegisError) as caught:
            reader.add_statement(w.bank, first, last, "0", "0", [])
        assert caught.value.code == "PERMISSION_DENIED"
        with pytest.raises(AegisError) as caught:
            reader.reconcile(w.bank, last)
        assert caught.value.code == "PERMISSION_DENIED"
        with pytest.raises(AegisError) as caught:
            reader.sign_off(w.bank)
        assert caught.value.code == "PERMISSION_DENIED"
        assert reader.list_reconciliations() == []

        nobody = TrustReconciliationService(session, _user(w, frozenset()))
        with pytest.raises(AegisError) as caught:
            nobody.list_reconciliations()
        assert caught.value.code == "PERMISSION_DENIED"
        with pytest.raises(AegisError) as caught:
            nobody.status_by_month(last)
        assert caught.value.code == "PERMISSION_DENIED"
