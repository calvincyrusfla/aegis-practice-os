"""JSON API for trust accounting under /api/trust (see docs/api-trust.md).

``TrustService`` has no permission checks of its own, so every endpoint checks the user's
permission and the matter's ethical wall here before it calls the service. Each write runs in a
savepoint inside ``with_reason`` so a database guard error leaves the transaction usable for the
audit reason's cleanup; the guard error itself reaches the client as ``{"code", "message"}``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.billing import MatterBillingTerms
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.models.trust import BankAccount, MatterTrustBalance, TrustLedgerEntry
from aegis.models.trust_ops import REQUEST_STATUS, TrustDepositClearance, TrustDisbursementRequest
from aegis.trust.service import DEFAULT_HOLD_DAYS, TrustService
from aegis.web.session import CurrentUser, DbSession, SessionUser

router = APIRouter(prefix="/api/trust")

T = TypeVar("T")

EVERGREEN_MINIMUM = Decimal("5000.00")
REQUEST_TYPES = ("DISBURSEMENT", "REFUND", "TRANSFER_OUT")
_INCOMING = ("DEPOSIT", "TRANSFER_IN")


class DepositRequest(BaseModel):
    matter_id: UUID
    bank_account_id: UUID
    amount: Decimal | str
    received_on: date
    method: str
    reference: str | None = None
    payor: str
    memo: str = ""


class ClearRequest(BaseModel):
    cleared_at: datetime | None = None


class DisbursementRequestIn(BaseModel):
    matter_id: UUID
    bank_account_id: UUID
    entry_type: str
    amount: Decimal | str
    payee: str
    memo: str
    reference: str | None = None


class ApproveRequest(BaseModel):
    note: str | None = None


class RejectRequest(BaseModel):
    note: str


class ReverseRequest(BaseModel):
    reason: str


# --- helpers ---


def _money(value: Decimal | int | str) -> str:
    return f"{to_money(value):.2f}"


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _moment(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _id(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


def _amount(value: Decimal | str) -> Decimal:
    try:
        return to_money(value)
    except (ValueError, ArithmeticError):
        raise AegisError("INVALID_AMOUNT", "The amount is not a valid amount. Correct the amount.") from None


def _need(user: SessionUser, permission: Permission, action: str) -> None:
    if permission not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            f"You don't have permission to {action}. Ask a managing partner to change your role.",
        )


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run a TrustService write in a savepoint with the audit reason set.

    A guard error rolls back the savepoint only, so the reason cleanup in ``with_reason`` can still
    run; ``TrustService`` has already turned the database error into its typed AegisError.
    """
    with with_reason(session, reason):
        with session.begin_nested():
            result = action()
            session.flush()
    return result


def _matter(session: Session, user: SessionUser, matter_id: UUID) -> Matter:
    matter = session.execute(
        select(Matter).where(Matter.matter_id == matter_id, Matter.firm_id == user.firm_id)
    ).scalar_one_or_none()
    if matter is None:
        raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload the list and try again.")
    require_matter_access(session, user.user_id, matter.matter_id)
    return matter


def _entry(session: Session, user: SessionUser, entry_id: UUID) -> TrustLedgerEntry:
    entry = session.execute(
        select(TrustLedgerEntry).where(
            TrustLedgerEntry.entry_id == entry_id, TrustLedgerEntry.firm_id == user.firm_id
        )
    ).scalar_one_or_none()
    if entry is None:
        raise NotFound(
            "ENTRY_NOT_FOUND", "That trust entry does not exist. Reload the ledger and try again."
        )
    require_matter_access(session, user.user_id, entry.matter_id)
    return entry


def _request(session: Session, user: SessionUser, request_id: UUID) -> TrustDisbursementRequest:
    request = session.execute(
        select(TrustDisbursementRequest).where(
            TrustDisbursementRequest.request_id == request_id,
            TrustDisbursementRequest.firm_id == user.firm_id,
        )
    ).scalar_one_or_none()
    if request is None:
        raise NotFound("REQUEST_NOT_FOUND", "The trust request was not found. Choose an existing request.")
    require_matter_access(session, user.user_id, request.matter_id)
    return request


def _firm_zone(session: Session, user: SessionUser) -> ZoneInfo:
    name = session.execute(select(Firm.timezone).where(Firm.firm_id == user.firm_id)).scalar_one_or_none()
    try:
        return ZoneInfo(name or "America/New_York")
    except (ValueError, KeyError):
        return ZoneInfo("America/New_York")


def _expected_cleared(service: TrustService, method: str | None, received: date) -> date | None:
    if method is None or method not in DEFAULT_HOLD_DAYS:
        return None
    return service.expected_cleared_date(method, received)


def _request_json(request: TrustDisbursementRequest) -> dict[str, Any]:
    return {
        "request_id": str(request.request_id),
        "status": request.status,
        "posted_entry_id": _id(request.posted_entry_id),
    }


# --- reads ---


@router.get("/accounts")
def accounts(session: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    _need(user, Permission.view_trust, "view trust accounts")
    totals = (
        select(
            MatterTrustBalance.bank_account_id.label("bank_account_id"),
            func.coalesce(func.sum(MatterTrustBalance.balance), 0).label("balance"),
            func.coalesce(func.sum(MatterTrustBalance.cleared_balance), 0).label("cleared"),
            func.coalesce(func.sum(MatterTrustBalance.pending_amount), 0).label("pending"),
            func.count().label("matters"),
        )
        .where(MatterTrustBalance.firm_id == user.firm_id)
        .group_by(MatterTrustBalance.bank_account_id)
        .subquery()
    )
    rows = session.execute(
        select(BankAccount, totals.c.balance, totals.c.cleared, totals.c.pending, totals.c.matters)
        .outerjoin(totals, totals.c.bank_account_id == BankAccount.bank_account_id)
        .where(BankAccount.firm_id == user.firm_id, BankAccount.kind == "TRUST")
        .order_by(BankAccount.display_name, BankAccount.bank_account_id)
    ).all()
    return [
        {
            "bank_account_id": str(account.bank_account_id),
            "name": account.display_name,
            "bank_name": account.bank_name,
            "account_last4": account.account_last4,
            "trust_type": account.trust_type,
            "is_active": account.is_active,
            "balance": _money(balance or 0),
            "cleared_balance": _money(cleared or 0),
            "pending_amount": _money(pending or 0),
            "available": _money((cleared or 0) - (pending or 0)),
            "matter_count": int(count or 0),
        }
        for account, balance, cleared, pending, count in rows
    ]


@router.get("/matters")
def matters(
    session: DbSession, user: CurrentUser, bank_account_id: UUID | None = None
) -> list[dict[str, Any]]:
    _need(user, Permission.view_trust, "view trust balances")
    stmt = (
        select(
            MatterTrustBalance,
            Matter.matter_number,
            Matter.title,
            Matter.client_id,
            func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
            BankAccount.display_name.label("account_name"),
            MatterBillingTerms.trust_apply_consent,
        )
        .join(Matter, Matter.matter_id == MatterTrustBalance.matter_id)
        .join(Client, Client.client_id == Matter.client_id)
        .join(BankAccount, BankAccount.bank_account_id == MatterTrustBalance.bank_account_id)
        .outerjoin(MatterBillingTerms, MatterBillingTerms.matter_id == Matter.matter_id)
        .where(
            MatterTrustBalance.firm_id == user.firm_id,
            Matter.firm_id == user.firm_id,
            visible_matters_clause(user.user_id),
        )
        .order_by(Matter.matter_number)
    )
    if bank_account_id is not None:
        stmt = stmt.where(MatterTrustBalance.bank_account_id == bank_account_id)
    result: list[dict[str, Any]] = []
    for bal, number, title, client_id, client_name, account_name, consent in session.execute(stmt):
        evergreen = consent == "YES"
        balance = to_money(bal.balance)
        result.append(
            {
                "matter_id": str(bal.matter_id),
                "matter_number": number,
                "title": title,
                "client_id": str(client_id),
                "client_name": client_name,
                "bank_account_id": str(bal.bank_account_id),
                "account_name": account_name,
                "balance": _money(balance),
                "cleared_balance": _money(bal.cleared_balance),
                "pending_amount": _money(bal.pending_amount),
                "available": _money(to_money(bal.cleared_balance) - to_money(bal.pending_amount)),
                "evergreen": evergreen,
                "minimum": _money(EVERGREEN_MINIMUM) if evergreen else None,
                "below_minimum": (balance < EVERGREEN_MINIMUM) if evergreen else None,
            }
        )
    return result


@router.get("/matters/{matter_id}/ledger")
def ledger(matter_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user, Permission.view_trust, "view trust ledgers")
    matter = _matter(session, user, matter_id)
    reversal = aliased(TrustLedgerEntry)
    reversed_by = (
        select(reversal.entry_id)
        .where(reversal.reverses_entry_id == TrustLedgerEntry.entry_id)
        .correlate(TrustLedgerEntry)
        .limit(1)
        .scalar_subquery()
    )
    rows = session.execute(
        select(TrustLedgerEntry, TrustDepositClearance.cleared_at, reversed_by.label("reversed_by"))
        .outerjoin(TrustDepositClearance, TrustDepositClearance.entry_id == TrustLedgerEntry.entry_id)
        .where(TrustLedgerEntry.matter_id == matter.matter_id, TrustLedgerEntry.firm_id == user.firm_id)
        .order_by(TrustLedgerEntry.created_at, TrustLedgerEntry.entry_id)
    ).all()
    zone = _firm_zone(session, user)
    service = TrustService(session)
    entries: list[dict[str, Any]] = []
    for entry, cleared_at, reversed_by_id in rows:
        cleared_on = cleared_at.astimezone(zone).date() if cleared_at is not None else None
        expected = None
        if entry.entry_type in _INCOMING and cleared_at is None and reversed_by_id is None:
            expected = _expected_cleared(service, entry.payment_method, entry.transaction_date)
        entries.append(
            {
                "entry_id": str(entry.entry_id),
                "entry_type": entry.entry_type,
                "transaction_date": entry.transaction_date.isoformat(),
                "amount": _money(entry.amount),
                "running_balance": _money(entry.running_balance),
                "cleared": _day(cleared_on),
                "cleared_at": _moment(cleared_at),
                "expected_cleared": _day(expected),
                "method": entry.payment_method,
                "reference": entry.reference_number,
                "payor_payee": entry.payor_payee,
                "memo": entry.memo,
                "reverses_entry_id": _id(entry.reverses_entry_id),
                "reversed_by_entry_id": _id(reversed_by_id),
                "created_at": _moment(entry.created_at),
            }
        )
    bal = session.get(MatterTrustBalance, matter.matter_id)
    balance = to_money(bal.balance) if bal is not None else to_money(0)
    cleared = to_money(bal.cleared_balance) if bal is not None else to_money(0)
    pending = to_money(bal.pending_amount) if bal is not None else to_money(0)
    return {
        "matter_id": str(matter.matter_id),
        "matter_number": matter.matter_number,
        "title": matter.title,
        "bank_account_id": _id(bal.bank_account_id) if bal is not None else None,
        "balance": _money(balance),
        "cleared_balance": _money(cleared),
        "pending_amount": _money(pending),
        "available": _money(cleared - pending),
        "entries": entries,
    }


@router.get("/requests")
def requests(
    session: DbSession,
    user: CurrentUser,
    status: str = "PENDING",
    matter_id: UUID | None = None,
) -> list[dict[str, Any]]:
    _need(user, Permission.view_trust, "view trust requests")
    wanted = status.strip().upper()
    if wanted not in REQUEST_STATUS:
        raise AegisError(
            "INVALID_STATUS",
            "The status must be pending, approved, rejected or cancelled. Choose one of these.",
        )
    requester = aliased(User)
    decider = aliased(User)
    stmt = (
        select(
            TrustDisbursementRequest,
            Matter.matter_number,
            requester.full_name.label("requested_by_name"),
            decider.full_name.label("decided_by_name"),
        )
        .join(Matter, Matter.matter_id == TrustDisbursementRequest.matter_id)
        .join(requester, requester.user_id == TrustDisbursementRequest.requested_by)
        .outerjoin(decider, decider.user_id == TrustDisbursementRequest.decided_by)
        .where(
            TrustDisbursementRequest.firm_id == user.firm_id,
            TrustDisbursementRequest.status == wanted,
            visible_matters_clause(user.user_id),
        )
        .order_by(TrustDisbursementRequest.requested_at, TrustDisbursementRequest.request_id)
    )
    if matter_id is not None:
        stmt = stmt.where(TrustDisbursementRequest.matter_id == matter_id)
    return [
        {
            "request_id": str(r.request_id),
            "matter_id": str(r.matter_id),
            "matter_number": number,
            "bank_account_id": str(r.bank_account_id),
            "entry_type": r.entry_type,
            "amount": _money(r.amount),
            "payee": r.payee,
            "memo": r.memo,
            "reference": r.reference_number,
            "status": r.status,
            "requested_by": str(r.requested_by),
            "requested_by_name": requested_by_name,
            "requested_at": _moment(r.requested_at),
            "decided_by": _id(r.decided_by),
            "decided_by_name": decided_by_name,
            "decided_at": _moment(r.decided_at),
            "decision_note": r.decision_note,
            "posted_entry_id": _id(r.posted_entry_id),
        }
        for r, number, requested_by_name, decided_by_name in session.execute(stmt)
    ]


# --- writes ---


@router.post("/deposits")
def deposit(body: DepositRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user, Permission.trust_deposit, "record trust deposits")
    matter = _matter(session, user, body.matter_id)
    amount = _amount(body.amount)
    method = body.method.strip().upper()
    service = TrustService(session)
    entry_id = _write(
        session,
        "Trust deposit recorded",
        lambda: service.deposit(
            matter.matter_id,
            body.bank_account_id,
            amount,
            body.received_on,
            method,
            body.reference,
            body.payor,
            body.memo,
        ),
    )
    cleared = session.scalar(
        select(TrustDepositClearance.cleared_at).where(TrustDepositClearance.entry_id == entry_id)
    )
    expected = None if cleared is not None else _expected_cleared(service, method, body.received_on)
    return {"entry_id": str(entry_id), "cleared": cleared is not None, "expected_cleared": _day(expected)}


@router.post("/entries/{entry_id}/clear")
def clear(
    entry_id: UUID, session: DbSession, user: CurrentUser, body: ClearRequest | None = None
) -> dict[str, Any]:
    _need(user, Permission.trust_deposit, "mark trust deposits cleared")
    entry = _entry(session, user, entry_id)
    when = body.cleared_at if body is not None else None
    service = TrustService(session)
    _write(session, "Trust deposit cleared", lambda: service.clear_deposit(entry.entry_id, when))
    cleared_at = session.scalar(
        select(TrustDepositClearance.cleared_at).where(TrustDepositClearance.entry_id == entry.entry_id)
    )
    return {"entry_id": str(entry.entry_id), "cleared_at": _moment(cleared_at)}


@router.post("/requests")
def create_request(body: DisbursementRequestIn, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user, Permission.trust_request_disbursement, "request trust disbursements")
    entry_type = body.entry_type.strip().upper()
    if entry_type not in REQUEST_TYPES:
        raise AegisError(
            "INVALID_ENTRY_TYPE",
            "Money can leave trust here only as a disbursement, refund or transfer out. Trust applied "
            "to an invoice is recorded from the invoice.",
        )
    matter = _matter(session, user, body.matter_id)
    amount = _amount(body.amount)
    service = TrustService(session)
    result = _write(
        session,
        "Trust disbursement requested",
        lambda: service.request(
            matter.matter_id,
            body.bank_account_id,
            entry_type,
            amount,
            body.payee,
            body.memo,
            reference=body.reference,
        ),
    )
    return {
        "request_id": str(result.request_id),
        "status": result.status,
        "posted_entry_id": _id(result.posted_entry_id),
    }


@router.post("/requests/{request_id}/approve")
def approve(
    request_id: UUID, session: DbSession, user: CurrentUser, body: ApproveRequest | None = None
) -> dict[str, Any]:
    _need(user, Permission.trust_approve_disbursement, "approve trust disbursements")
    request = _request(session, user, request_id)
    note = body.note if body is not None else None
    service = TrustService(session)
    _write(session, "Trust disbursement approved", lambda: service.approve(request.request_id, note))
    session.refresh(request)
    return _request_json(request)


@router.post("/requests/{request_id}/reject")
def reject(request_id: UUID, body: RejectRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user, Permission.trust_approve_disbursement, "reject trust disbursements")
    request = _request(session, user, request_id)
    note = body.note.strip()
    if not note:
        raise AegisError("NOTE_REQUIRED", "Say why the request is rejected. Enter a note.")
    service = TrustService(session)
    _write(session, "Trust disbursement rejected", lambda: service.reject(request.request_id, note))
    session.refresh(request)
    return _request_json(request)


@router.post("/entries/{entry_id}/reverse")
def reverse(entry_id: UUID, body: ReverseRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user, Permission.trust_approve_disbursement, "reverse trust entries")
    entry = _entry(session, user, entry_id)
    service = TrustService(session)
    new_id = _write(session, "Trust entry reversed", lambda: service.reverse(entry.entry_id, body.reason))
    return {"entry_id": str(new_id), "reverses_entry_id": str(entry.entry_id)}
