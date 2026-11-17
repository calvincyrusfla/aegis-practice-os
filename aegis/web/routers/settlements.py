"""JSON API for closing statements and payouts (see docs/api-filing-settlements.md).

A thin layer over ``aegis.settlements.service.SettlementService``. The service checks permissions and
ethical walls and raises ``AegisError``, which the app's error handlers turn into ``{"code", "message"}``
JSON. Money is written as strings with two decimals.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import select

from aegis.core.money import to_money
from aegis.errors import AegisError
from aegis.models.intake import SignatureRequest
from aegis.settlements.calc import Payee, PayeeKind
from aegis.settlements.service import SettlementService, StatementView
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")


class PayeeBody(BaseModel):
    kind: str
    payee: str
    description: str = ""
    amount: str


class StatementChanges(BaseModel):
    gross: str
    fee_percent: str | None = None
    fee_amount: str | None = None
    payees: list[PayeeBody] = []
    deposit_entry_id: UUID | None = None


class StatementBody(StatementChanges):
    matter_id: UUID


class SendBody(BaseModel):
    signer_name: str
    signer_email: str


class VoidBody(BaseModel):
    reason: str


class PayoutBody(BaseModel):
    bank_account_id: UUID
    amount: str
    memo: str = ""


def _decimal(value: str, label: str) -> Decimal:
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite():
        raise AegisError("INVALID_AMOUNT", f"{label} must be a number such as 1500.00.")
    return number


def _optional(value: str | None, label: str) -> Decimal | None:
    return None if value is None else _decimal(value, label)


def _payees(items: list[PayeeBody]) -> list[Payee]:
    found: list[Payee] = []
    for item in items:
        try:
            kind = PayeeKind(item.kind)
        except ValueError:
            raise AegisError(
                "INVALID_PAYEE_KIND", "A payee kind is COST, LIEN or OTHER_PAYEE."
            ) from None
        amount = _decimal(item.amount, "Amount")
        found.append(Payee(kind, item.payee.strip(), item.description.strip(), amount))
    return found


def _money(value: Decimal) -> str:
    return f"{to_money(value):f}"


def _instant(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _id(value: UUID | None) -> str | None:
    return None if value is None else str(value)


def _statement(view: StatementView) -> dict[str, Any]:
    s = view.statement
    return {
        "statement_id": str(s.statement_id),
        "matter_id": str(s.matter_id),
        "status": s.status,
        "gross_amount": _money(s.gross_amount),
        "fee_basis": s.fee_basis,
        "fee_percent": None if s.fee_percent is None else f"{s.fee_percent:f}",
        "fee_amount": _money(s.fee_amount),
        "client_net": _money(s.client_net),
        "deposit_entry_id": _id(s.deposit_entry_id),
        "signature_request_id": _id(s.signature_request_id),
        "prepared_by": str(s.prepared_by),
        "created_at": _instant(s.created_at),
        "sent_at": _instant(s.sent_at),
        "signed_at": _instant(s.signed_at),
        "void_reason": s.void_reason,
        "lines": [
            {
                "line_id": str(v.line.line_id),
                "kind": v.line.kind,
                "payee": v.line.payee,
                "description": v.line.description,
                "amount": _money(v.line.amount),
                "sort_order": v.line.sort_order,
                "paid": _money(v.paid),
                "pending": _money(v.pending),
                "remaining": _money(v.remaining),
            }
            for v in view.lines
        ],
    }


# --- statements ---


@router.get("/settlements")
def list_statements(
    session: DbSession, user: CurrentUser, matter_id: UUID | None = None
) -> list[dict[str, Any]]:
    return [_statement(v) for v in SettlementService(session, user).list(matter_id)]


@router.post("/settlements")
def create_statement(body: StatementBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    service = SettlementService(session, user)
    statement = service.draft(
        body.matter_id,
        _decimal(body.gross, "The gross settlement"),
        fee_percent=_optional(body.fee_percent, "The fee percent"),
        fee_amount=_optional(body.fee_amount, "The fee amount"),
        payees=_payees(body.payees),
        deposit_entry_id=body.deposit_entry_id,
    )
    return _statement(service.get(statement.statement_id))


@router.get("/settlements/{statement_id}")
def get_statement(statement_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _statement(SettlementService(session, user).get(statement_id))


@router.put("/settlements/{statement_id}")
def replace_draft(
    statement_id: UUID, body: StatementChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    service = SettlementService(session, user)
    service.update_draft(
        statement_id,
        _decimal(body.gross, "The gross settlement"),
        fee_percent=_optional(body.fee_percent, "The fee percent"),
        fee_amount=_optional(body.fee_amount, "The fee amount"),
        payees=_payees(body.payees),
        deposit_entry_id=body.deposit_entry_id,
    )
    return _statement(service.get(statement_id))


@router.post("/settlements/{statement_id}/send")
def send_statement(
    statement_id: UUID, body: SendBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    service = SettlementService(session, user)
    sent = service.send(statement_id, body.signer_name, body.signer_email)
    return {"statement": _statement(service.get(statement_id)), "signing_url": f"/sign/{sent.token}"}


@router.post("/settlements/{statement_id}/void")
def void_statement(
    statement_id: UUID, body: VoidBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    service = SettlementService(session, user)
    service.void(statement_id, body.reason)
    return _statement(service.get(statement_id))


@router.get("/settlements/{statement_id}/pdf")
def statement_pdf(statement_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    service = SettlementService(session, user)
    view = service.get(statement_id)
    statement = view.statement
    data: bytes | None = None
    if statement.signature_request_id is not None:
        data = session.execute(
            select(SignatureRequest.document).where(
                SignatureRequest.request_id == statement.signature_request_id
            )
        ).scalar_one_or_none()
    if data is None:
        client = next((v.line.payee for v in view.lines if v.line.kind == "CLIENT_NET"), "")
        data = service._document(statement, client)
    return Response(
        content=bytes(data),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="closing-statement-{statement_id}.pdf"'},
    )


# --- payouts ---


@router.post("/settlement-lines/{line_id}/payout")
def request_payout(
    line_id: UUID, body: PayoutBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    result = SettlementService(session, user).request_payout(
        line_id, body.bank_account_id, _decimal(body.amount, "The payout amount"), body.memo
    )
    return {
        "request_id": str(result.request_id),
        "status": result.status,
        "posted_entry_id": _id(result.posted_entry_id),
    }
