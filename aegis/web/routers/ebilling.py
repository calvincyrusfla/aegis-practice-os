"""JSON API for e-billing submissions to the simulated LEDES portal (see docs/api-invoices.md)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter

from aegis.billing.ebilling import EbillingService
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/invoices")


@router.get("/{invoice_id}/ebilling-submissions")
def list_submissions(invoice_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return {"submissions": EbillingService(session, user).list(invoice_id)}


@router.post("/{invoice_id}/ebilling-submissions")
def submit_invoice(invoice_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return EbillingService(session, user).submit(invoice_id)
