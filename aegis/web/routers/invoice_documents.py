"""Invoice downloads under /api/billing: the PDF and LEDES 1998B text of stored invoices."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from aegis.billing.invoice_documents import ledes_text, pdf_bytes, pdf_filename, require_view
from aegis.web.session import CurrentUser, DbSession, app_settings

router = APIRouter(prefix="/api/billing")

LEDES_MEDIA_TYPE = "text/plain; charset=utf-8"


class LedesRequest(BaseModel):
    invoice_ids: list[UUID]


@router.get("/invoices/{invoice_id}/pdf")
def invoice_pdf(invoice_id: UUID, request: Request, session: DbSession, user: CurrentUser) -> Response:
    require_view(session, user, [invoice_id])
    data = pdf_bytes(session, invoice_id, app_settings(request).is_demo)
    filename = pdf_filename(session, invoice_id)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.get("/invoices/{invoice_id}/ledes")
def invoice_ledes(invoice_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    require_view(session, user, [invoice_id])
    return Response(content=ledes_text(session, [invoice_id]), media_type=LEDES_MEDIA_TYPE)


@router.post("/ledes")
def ledes_export(body: LedesRequest, session: DbSession, user: CurrentUser) -> Response:
    require_view(session, user, body.invoice_ids)
    return Response(content=ledes_text(session, body.invoice_ids), media_type=LEDES_MEDIA_TYPE)
