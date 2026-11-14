"""The Python trust service over the trust posting functions. All data here is synthetic."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import Engine, text

from aegis.errors import PeriodLocked
from aegis.tenancy import firm_session
from aegis.trust import (
    AlreadyCleared,
    AlreadyReversed,
    FundsNotCleared,
    NotPending,
    ReasonRequired,
    SelfApproval,
    TrustError,
    TrustInputError,
    TrustNotFound,
    TrustOverdraft,
    TrustService,
    translate,
)
from tests.test_trust_posting import TrustWorld, make_trust_world

ON = date(2026, 11, 2)


def _deposit(engine: Engine, w: TrustWorld, amount: str = "10000.00", method: str = "WIRE") -> uuid.UUID:
    with firm_session(engine, w.firm, w.requester) as session:
        return TrustService(session).deposit(
            w.matter, w.bank, amount, ON, method, "REF-1", "Synthetic Payor Inc.", "Synthetic retainer"
        )


def _request(engine: Engine, w: TrustWorld, amount: str) -> tuple[uuid.UUID, str, uuid.UUID | None]:
    with firm_session(engine, w.firm, w.requester) as session:
        result = TrustService(session).request(
            w.matter, w.bank, "DISBURSEMENT", amount, "Synthetic Court Reporters", "Synthetic transcript"
        )
    return result.request_id, result.status, result.posted_entry_id


# -- pure tests ------------------------------------------------------------------------------


def test_translate_maps_codes_to_classes() -> None:
    err = translate(Exception("TRUST_OVERDRAFT: The matter has only $5.00. Lower the amount."))
    assert isinstance(err, TrustOverdraft)
    assert err.code == "TRUST_OVERDRAFT"
    assert str(err) == "The matter has only $5.00. Lower the amount."
    assert isinstance(translate(Exception("INVALID_AMOUNT: Bad.")), TrustInputError)
    assert isinstance(translate(Exception("MATTER_NOT_FOUND: Gone.")), TrustNotFound)
    assert isinstance(translate(Exception("PERIOD_LOCKED: Locked.")), PeriodLocked)


def test_translate_uses_orig_and_leaves_other_errors() -> None:
    class Wrapper(Exception):
        orig = Exception("SELF_APPROVAL: No.")

    assert isinstance(translate(Wrapper("(psycopg) wrapped")), SelfApproval)
    plain = ValueError("nothing to see")
    assert translate(plain) is plain


def test_float_amount_is_refused() -> None:
    service = TrustService(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        service.deposit(uuid.uuid4(), uuid.uuid4(), 1.5, ON, "WIRE", None, "P", "M")  # type: ignore[arg-type]


# -- database tests --------------------------------------------------------------------------

@pytest.mark.db
def test_deposit_and_balance(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Deposit Firm")
    entry = _deposit(db_engine, w)
    assert isinstance(entry, uuid.UUID)
    with firm_session(db_engine, w.firm, w.requester) as session:
        bal = TrustService(session).balance(w.matter)
    assert bal.balance == Decimal("10000.00")
    assert bal.cleared_balance == Decimal("10000.00")
    assert bal.pending_amount == Decimal("0.00")
    assert bal.available == Decimal("10000.00")


@pytest.mark.db
def test_clear_deposit_and_already_cleared(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Clear Firm")
    entry = _deposit(db_engine, w, "500.00", "CHECK")
    with firm_session(db_engine, w.firm, w.approver) as session:
        service = TrustService(session)
        assert service.balance(w.matter).cleared_balance == Decimal("0.00")
        service.clear_deposit(entry)
    with firm_session(db_engine, w.firm, w.approver) as session:
        assert TrustService(session).balance(w.matter).cleared_balance == Decimal("500.00")
    with pytest.raises(AlreadyCleared) as caught:
        with firm_session(db_engine, w.firm, w.approver) as session:
            TrustService(session).clear_deposit(entry)
    assert caught.value.code == "ALREADY_CLEARED"


@pytest.mark.db
def test_request_below_and_above_threshold_then_approve(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Approve Firm")
    _deposit(db_engine, w)
    _, status, posted = _request(db_engine, w, "100.00")
    assert status == "APPROVED"
    assert posted is not None
    request_id, status, posted = _request(db_engine, w, "6000.00")
    assert status == "PENDING"
    assert posted is None
    with firm_session(db_engine, w.firm, w.approver) as session:
        service = TrustService(session)
        pending = service.pending_requests(w.matter)
        assert [r.request_id for r in pending] == [request_id]
        assert service.balance(w.matter).pending_amount == Decimal("6000.00")
    with firm_session(db_engine, w.firm, w.approver) as session:
        entry = TrustService(session).approve(request_id, "Synthetic approval")
    assert isinstance(entry, uuid.UUID)
    with firm_session(db_engine, w.firm, w.approver) as session:
        service = TrustService(session)
        assert service.pending_requests() == []
        bal = service.balance(w.matter)
    assert bal.balance == Decimal("3900.00")
    assert bal.pending_amount == Decimal("0.00")


@pytest.mark.db
def test_reject_and_not_pending(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Reject Firm")
    _deposit(db_engine, w)
    request_id, status, _ = _request(db_engine, w, "6000.00")
    assert status == "PENDING"
    with firm_session(db_engine, w.firm, w.approver) as session:
        TrustService(session).reject(request_id, "Synthetic rejection")
    with firm_session(db_engine, w.firm, w.approver) as session:
        assert TrustService(session).balance(w.matter).pending_amount == Decimal("0.00")
    with pytest.raises(NotPending):
        with firm_session(db_engine, w.firm, w.approver) as session:
            TrustService(session).approve(request_id)


@pytest.mark.db
def test_self_approval(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Self Firm")
    _deposit(db_engine, w)
    request_id, _, _ = _request(db_engine, w, "6000.00")
    with pytest.raises(SelfApproval) as caught:
        with firm_session(db_engine, w.firm, w.requester) as session:
            TrustService(session).approve(request_id)
    assert caught.value.code == "SELF_APPROVAL"


@pytest.mark.db
def test_reverse_and_reverse_twice(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Reverse Firm")
    entry = _deposit(db_engine, w, "800.00")
    with pytest.raises(ReasonRequired):
        with firm_session(db_engine, w.firm, w.requester) as session:
            TrustService(session).reverse(entry, "short")
    with firm_session(db_engine, w.firm, w.requester) as session:
        reversal = TrustService(session).reverse(entry, "Posted in error, synthetic")
    assert isinstance(reversal, uuid.UUID)
    with firm_session(db_engine, w.firm, w.requester) as session:
        assert TrustService(session).balance(w.matter).balance == Decimal("0.00")
    with pytest.raises(AlreadyReversed):
        with firm_session(db_engine, w.firm, w.requester) as session:
            TrustService(session).reverse(entry, "Posted in error, synthetic")


@pytest.mark.db
def test_overdraft_and_uncleared_funds(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Overdraft Firm")
    _deposit(db_engine, w, "1000.00", "CHECK")
    with pytest.raises(TrustOverdraft) as over:
        _request(db_engine, w, "2000.00")
    assert over.value.code == "TRUST_OVERDRAFT"
    with pytest.raises(FundsNotCleared) as held:
        _request(db_engine, w, "100.00")
    assert held.value.code == "FUNDS_NOT_CLEARED"
    assert isinstance(held.value, TrustError)


@pytest.mark.db
def test_input_and_not_found_errors(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Input Firm")
    with pytest.raises(TrustInputError) as bad:
        _deposit(db_engine, w, "10.00", "BARTER")
    assert bad.value.code == "INVALID_METHOD"
    with pytest.raises(TrustNotFound):
        with firm_session(db_engine, w.firm, w.requester) as session:
            TrustService(session).balance(uuid.uuid4())


@pytest.mark.db
def test_expected_cleared_date(db_engine: Engine) -> None:
    w = make_trust_world(db_engine, "Service Hold Firm")
    with firm_session(db_engine, w.firm, w.requester) as session:
        service = TrustService(session)
        assert service.expected_cleared_date("CHECK", ON) == date(2026, 11, 7)
        assert service.expected_cleared_date("ACH", ON) == date(2026, 11, 5)
        assert service.expected_cleared_date("CARD", ON) == date(2026, 11, 4)
        assert service.expected_cleared_date("WIRE", ON) == ON
        assert service.expected_cleared_date("CASH", ON) == ON
    with db_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO trust_hold_periods (firm_id, payment_method, hold_days) VALUES (:f, 'CHECK', 10)"
            ),
            {"f": w.firm},
        )
    with firm_session(db_engine, w.firm, w.requester) as session:
        assert TrustService(session).expected_cleared_date("CHECK", ON) == date(2026, 11, 12)
