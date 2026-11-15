"""JSON API for accounts receivable under /api/ar (see docs/api-ar.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from aegis.ar.aging import BUCKETS, bucket_for, days_overdue
from aegis.ar.service import ARService, PaymentResult
from aegis.ar.trust_payments import apply_trust_to_invoice, settle_pending
from aegis.core.money import to_money
from aegis.errors import AegisError
from aegis.models.ar import InvoiceDispute
from aegis.models.matters import Matter
from aegis.models.platform import Firm
from aegis.models.trust import BankAccount
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/ar")


class AllocationIn(BaseModel):
    invoice_id: UUID
    amount: Decimal | str


class PaymentRequest(BaseModel):
    client_id: UUID
    received_on: date
    method: str
    amount: Decimal | str
    bank_account_id: UUID
    reference: str | None = None
    memo: str | None = None
    allocations: list[AllocationIn] | None = None
    auto_apply: bool = True


class ApplyRequest(BaseModel):
    applied_on: date
    allocations: list[AllocationIn] | None = None


class ReturnRequest(BaseModel):
    returned_on: date
    reason: str = ""


class AdjustmentRequest(BaseModel):
    amount: Decimal | str
    adjusted_on: date
    reason_code: str
    note: str = ""


class ReminderRequest(BaseModel):
    sent_on: date
    level: int | None = None
    channel: str = "EMAIL"


class DisputeRequest(BaseModel):
    opened_on: date
    reason: str = ""


class ResolveRequest(BaseModel):
    resolved_on: date
    resolution: str = ""


class TrustApplicationRequest(BaseModel):
    amount: Decimal | str
    applied_on: date
    client_approved: bool = False


def _money(value: Decimal | int | str) -> str:
    return f"{to_money(value):.2f}"


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _amount(value: Decimal | str, what: str = "amount") -> Decimal:
    try:
        return to_money(value)
    except (ValueError, ArithmeticError):
        raise AegisError("INVALID_AMOUNT", f"The {what} is not a valid amount.") from None


def _allocations(items: list[AllocationIn] | None) -> dict[UUID, Decimal] | None:
    if items is None:
        return None
    result: dict[UUID, Decimal] = {}
    for item in items:
        if item.invoice_id in result:
            raise AegisError("INVALID_ALLOCATION", "An invoice is listed twice in the split. List it once.")
        result[item.invoice_id] = _amount(item.amount)
    return result


def _firm_today(session: Session, user: CurrentUser) -> date:
    tz = session.execute(select(Firm.timezone).where(Firm.firm_id == user.firm_id)).scalar_one_or_none()
    value: date = session.execute(
        text("SELECT (now() AT TIME ZONE :tz)::date"), {"tz": tz or "America/New_York"}
    ).scalar_one()
    return value


def _payment_result(result: PaymentResult) -> dict[str, Any]:
    return {
        "payment_id": str(result.payment_id),
        "applications": [
            {"invoice_id": str(a.invoice_id), "amount": _money(a.amount)} for a in result.applications
        ],
        "unapplied": _money(result.unapplied),
    }


@router.get("/aging")
def aging(session: DbSession, user: CurrentUser, as_of: date | None = None) -> dict[str, Any]:
    day = as_of or _firm_today(session, user)
    report = ARService(session, user).aging(day)
    return {
        "as_of": day.isoformat(),
        "buckets": list(BUCKETS),
        "rows": [
            {
                "client_id": str(r.client_id),
                "client_name": r.client_name,
                "buckets": {b: _money(r.buckets.get(b, 0)) for b in BUCKETS},
                "total": _money(r.total),
                "disputed_invoices": r.disputed_invoices,
            }
            for r in report.rows
        ],
        "bucket_totals": {b: _money(report.bucket_totals.get(b, 0)) for b in BUCKETS},
        "grand_total": _money(report.grand_total),
    }


@router.get("/open-items")
def open_items(
    session: DbSession,
    user: CurrentUser,
    client_id: UUID | None = None,
    matter_id: UUID | None = None,
) -> list[dict[str, Any]]:
    items = ARService(session, user).open_items(client_id, matter_id)
    if not items:
        return []
    today = _firm_today(session, user)
    numbers = dict(
        session.execute(
            select(Matter.matter_id, Matter.matter_number).where(
                Matter.matter_id.in_({i.matter_id for i in items})
            )
        )
        .tuples()
        .all()
    )
    disputed = set(
        session.execute(
            select(InvoiceDispute.invoice_id).where(
                InvoiceDispute.invoice_id.in_([i.invoice_id for i in items]),
                InvoiceDispute.status == "OPEN",
            )
        ).scalars()
    )
    return [
        {
            "invoice_id": str(i.invoice_id),
            "invoice_number": i.invoice_number,
            "client_id": str(i.client_id),
            "matter_id": str(i.matter_id),
            "matter_number": numbers.get(i.matter_id, ""),
            "invoice_date": i.invoice_date.isoformat(),
            "due_date": i.due_date.isoformat(),
            "total": _money(i.total),
            "paid": _money(i.paid),
            "adjusted": _money(i.adjusted),
            "balance": _money(i.balance),
            "bucket": bucket_for(i.invoice_date, today) if i.invoice_date <= today else None,
            "days_overdue": days_overdue(i.due_date, today),
            "disputed": i.invoice_id in disputed,
        }
        for i in items
    ]


@router.get("/bank-accounts")
def bank_accounts(session: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    rows = session.execute(
        select(BankAccount.bank_account_id, BankAccount.display_name)
        .where(
            BankAccount.firm_id == user.firm_id,
            BankAccount.kind == "OPERATING",
            BankAccount.is_active.is_(True),
        )
        .order_by(BankAccount.display_name)
    )
    return [{"bank_account_id": str(i), "name": name} for i, name in rows]


@router.post("/payments")
def record_payment(body: PaymentRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    result = ARService(session, user).record_payment(
        body.client_id,
        body.received_on,
        body.method,
        _amount(body.amount, "payment amount"),
        body.bank_account_id,
        body.reference,
        body.memo,
        _allocations(body.allocations),
        body.auto_apply,
    )
    return _payment_result(result)


@router.get("/payments/unapplied")
def unapplied_payments(
    session: DbSession, user: CurrentUser, client_id: UUID | None = None
) -> list[dict[str, Any]]:
    return [
        {
            "payment_id": str(p.payment_id),
            "client_id": str(p.client_id),
            "client_name": p.client_name,
            "received_on": p.received_on.isoformat(),
            "amount": _money(p.amount),
            "unapplied": _money(p.unapplied),
        }
        for p in ARService(session, user).unapplied_payments(client_id)
    ]


@router.post("/payments/{payment_id}/apply")
def apply_payment(
    payment_id: UUID, body: ApplyRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    result = ARService(session, user).apply_unapplied(
        payment_id, _allocations(body.allocations), body.applied_on
    )
    return _payment_result(result)


@router.post("/payments/{payment_id}/return")
def return_payment(
    payment_id: UUID, body: ReturnRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    ARService(session, user).return_payment(payment_id, body.returned_on, body.reason)
    return {"payment_id": str(payment_id), "status": "RETURNED"}


@router.get("/invoices/{invoice_id}/account")
def invoice_account(
    invoice_id: UUID, session: DbSession, user: CurrentUser, as_of: date | None = None
) -> dict[str, Any]:
    acct = ARService(session, user).invoice_account(invoice_id, as_of)
    return {
        "invoice_id": str(acct.invoice_id),
        "total": _money(acct.total),
        "applications": [
            {
                "application_id": str(a.application_id),
                "payment_id": str(a.payment_id),
                "applied_on": a.applied_on.isoformat(),
                "amount": _money(a.amount),
                "method": a.method,
                "reference_number": a.reference_number,
                "payment_status": a.payment_status,
                "reverses_application_id": (
                    str(a.reverses_application_id) if a.reverses_application_id else None
                ),
            }
            for a in acct.applications
        ],
        "adjustments": [
            {
                "adjustment_id": str(a.adjustment_id),
                "kind": a.kind,
                "amount": _money(a.amount),
                "adjusted_on": a.adjusted_on.isoformat(),
                "reason_code": a.reason_code,
                "note": a.note,
            }
            for a in acct.adjustments
        ],
        "reminders": [
            {
                "reminder_id": str(r.reminder_id),
                "level": r.level,
                "sent_on": r.sent_on.isoformat(),
                "channel": r.channel,
            }
            for r in acct.reminders
        ],
        "disputes": [
            {
                "dispute_id": str(d.dispute_id),
                "status": d.status,
                "opened_on": d.opened_on.isoformat(),
                "reason": d.reason,
                "resolved_on": _day(d.resolved_on),
                "resolution": d.resolution,
            }
            for d in acct.disputes
        ],
        "paid": _money(acct.paid),
        "adjusted": _money(acct.adjusted),
        "balance": _money(acct.balance),
        "as_of": acct.as_of.isoformat(),
        "bucket": acct.bucket,
    }


@router.post("/invoices/{invoice_id}/credit")
def credit_invoice(
    invoice_id: UUID, body: AdjustmentRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    adjustment_id = ARService(session, user).credit(
        invoice_id, _amount(body.amount), body.adjusted_on, body.reason_code, body.note
    )
    return {"adjustment_id": str(adjustment_id)}


@router.post("/invoices/{invoice_id}/write-off")
def write_off_invoice(
    invoice_id: UUID, body: AdjustmentRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    adjustment_id = ARService(session, user).write_off(
        invoice_id, _amount(body.amount), body.adjusted_on, body.reason_code, body.note
    )
    return {"adjustment_id": str(adjustment_id)}


@router.post("/invoices/{invoice_id}/reminders")
def send_reminder(
    invoice_id: UUID, body: ReminderRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    level = ARService(session, user).send_reminder(invoice_id, body.level, body.sent_on, body.channel)
    return {"level": level}


@router.post("/invoices/{invoice_id}/disputes")
def open_dispute(
    invoice_id: UUID, body: DisputeRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    dispute_id = ARService(session, user).open_dispute(invoice_id, body.opened_on, body.reason)
    return {"dispute_id": str(dispute_id)}


@router.post("/disputes/{dispute_id}/resolve")
def resolve_dispute(
    dispute_id: UUID, body: ResolveRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    ARService(session, user).resolve_dispute(dispute_id, body.resolved_on, body.resolution)
    return {"dispute_id": str(dispute_id), "status": "RESOLVED"}


@router.post("/invoices/{invoice_id}/trust-application")
def trust_application(
    invoice_id: UUID, body: TrustApplicationRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    result = apply_trust_to_invoice(
        session, user, invoice_id, _amount(body.amount), body.applied_on, body.client_approved
    )
    return {
        "request_id": str(result.request_id),
        "status": result.status,
        "payment_id": str(result.payment_id) if result.payment_id else None,
    }


@router.post("/trust-requests/{request_id}/settle")
def settle_trust_request(request_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    payment_id = settle_pending(session, user, request_id)
    return {"payment_id": str(payment_id) if payment_id else None}
