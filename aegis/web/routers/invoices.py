"""JSON API for invoices under /api/billing (see docs/api-invoices.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel

from aegis.billing.invoices import InvoiceFilters, InvoiceService
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/billing")


class SendRequest(BaseModel):
    via: str


class VoidRequest(BaseModel):
    reason: str = ""


class CreditRequest(BaseModel):
    reason: str = ""
    line_ids: list[UUID] | None = None
    amount: Decimal | str | None = None


def _service(session: DbSession, user: CurrentUser) -> InvoiceService:
    return InvoiceService(session, user)


@router.get("/invoices")
def list_invoices(
    session: DbSession,
    user: CurrentUser,
    status: str | None = None,
    client_id: UUID | None = None,
    matter_id: UUID | None = None,
    from_date: Annotated[date | None, Query(alias="from")] = None,
    to_date: Annotated[date | None, Query(alias="to")] = None,
    q: str | None = None,
    ebilling: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    filters = InvoiceFilters(status, client_id, matter_id, from_date, to_date, q, ebilling)
    return _service(session, user).list_invoices(filters, page, page_size)


@router.get("/invoices/{invoice_id}")
def invoice_detail(invoice_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _service(session, user).invoice_detail(invoice_id)


@router.post("/invoices/{invoice_id}/send")
def send_invoice(
    invoice_id: UUID, body: SendRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _service(session, user).send(invoice_id, body.via)


@router.post("/invoices/{invoice_id}/void")
def void_invoice(
    invoice_id: UUID, body: VoidRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _service(session, user).void(invoice_id, body.reason)


@router.post("/invoices/{invoice_id}/credit")
def credit_invoice(
    invoice_id: UUID, body: CreditRequest, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    service = _service(session, user)
    credit_id = service.credit(invoice_id, body.reason, body.line_ids, body.amount)
    return service.invoice_summary(credit_id)
