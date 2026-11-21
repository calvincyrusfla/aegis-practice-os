"""Client portal JSON API under /portal/api (see docs/api-portal.md).

The portal has its own sign-in (``aegis.portal.auth``): the ``aegis_portal`` cookie, never the staff
``aegis_session`` cookie. Every request runs in ``firm_session(engine, firm_id, None)`` through
``aegis.portal.service.ClientPortal``, which only ever shows the account's own client's records.
Anything else answers 404, never 403, so a portal user cannot learn that it exists.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound
from aegis.models.billing import Invoice
from aegis.models.parties import Client
from aegis.models.platform import Firm
from aegis.models.portal import CheckoutPayment, CheckoutPaymentInvoice
from aegis.portal.auth import (
    PortalClient,
    clear_portal_cookie,
    find_firm_for_token,
    find_firms_for_email,
    issue_sign_in_link,
    redeem_sign_in,
    set_portal_cookie,
)
from aegis.portal.checkout import start_checkout
from aegis.portal.service import ClientPortal, activate_account
from aegis.tenancy import firm_session
from aegis.web.session import app_engine, app_settings

router = APIRouter(prefix="/portal/api")

SIGN_IN_LINK_MESSAGE = (
    "If that address belongs to an active portal account, a sign-in link is on its way. "
    "The link can be used once."
)


class TokenBody(BaseModel):
    token: str


class EmailBody(BaseModel):
    email: str


class AllocationIn(BaseModel):
    invoice_id: UUID
    amount: Decimal | str


class CheckoutBody(BaseModel):
    method: str
    allocations: list[AllocationIn]


def _plain(value: Any) -> Any:
    """JSON-ready: ids as strings, money as "123.45", dates as YYYY-MM-DD, instants as ISO 8601 UTC."""
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _obj(value: object) -> dict[str, Any]:
    result: dict[str, Any] = _plain(value)
    return result


def _money(value: Decimal | int | str) -> str:
    return f"{to_money(value):.2f}"


def _me(portal: ClientPortal) -> dict[str, Any]:
    session = portal.session
    client = session.get(Client, portal.client_id)
    firm_name = session.execute(select(Firm.name).where(Firm.firm_id == portal.firm_id)).scalar_one()
    account = portal.account
    return {
        "account_id": str(account.account_id),
        "display_name": account.display_name,
        "email": account.email,
        "client_id": str(portal.client_id),
        "client_name": "" if client is None else (client.display_name or client.legal_name),
        "firm_name": firm_name,
    }


def _signed_in(request: Request, portal: ClientPortal) -> JSONResponse:
    """Record the sign-in and answer with the account, carrying a fresh portal cookie."""
    portal.record_sign_in()
    response = JSONResponse(_me(portal))
    settings = app_settings(request)
    set_portal_cookie(
        response,
        settings.secret_key,
        portal.account_id,
        portal.firm_id,
        secure=settings.environment == "production",
    )
    return response


def _checkout_json(session: Session, checkout: CheckoutPayment) -> dict[str, Any]:
    lines = session.execute(
        select(Invoice.invoice_id, Invoice.invoice_number, CheckoutPaymentInvoice.amount)
        .join(CheckoutPaymentInvoice, CheckoutPaymentInvoice.invoice_id == Invoice.invoice_id)
        .where(CheckoutPaymentInvoice.checkout_id == checkout.checkout_id)
        .order_by(Invoice.invoice_date, Invoice.invoice_number)
    ).tuples().all()
    return {
        "checkout_id": str(checkout.checkout_id),
        "method": checkout.method,
        "amount": _money(checkout.amount),
        "fee": _money(checkout.fee_amount),
        "status": checkout.status,
        "failure_reason": checkout.failure_reason,
        "started_at": _plain(checkout.started_at),
        "checkout_url": f"/portal/#/checkout/{checkout.checkout_id}",
        "invoices": [
            {"invoice_id": str(invoice_id), "invoice_number": number or "", "amount": _money(amount)}
            for invoice_id, number, amount in lines
        ],
    }


def _own_checkout(portal: ClientPortal, checkout_id: UUID) -> CheckoutPayment:
    checkout = portal.session.get(CheckoutPayment, checkout_id)
    if checkout is None or checkout.client_id != portal.client_id or checkout.firm_id != portal.firm_id:
        raise NotFound("CHECKOUT_NOT_FOUND", "That payment does not exist.")
    return checkout


def _allocations(items: list[AllocationIn]) -> dict[UUID, Decimal]:
    result: dict[UUID, Decimal] = {}
    for item in items:
        if item.invoice_id in result:
            raise AegisError("INVALID_ALLOCATION", "An invoice is listed twice. List it once.")
        try:
            result[item.invoice_id] = to_money(item.amount)
        except (ValueError, ArithmeticError, TypeError):
            raise AegisError("INVALID_AMOUNT", "An invoice amount is not a valid amount.") from None
    return result


# --------------------------------------------------------------------------- sign-in


@router.post("/activate")
def activate(body: TokenBody, request: Request) -> JSONResponse:
    """Use the one-time invitation link: the account becomes ACTIVE and is signed in."""
    engine = app_engine(request)
    firm_id = find_firm_for_token(engine, body.token)
    if firm_id is None:
        raise AegisError(
            "INVITE_INVALID",
            "This invitation link is not valid. "
            "It may have been used already; ask the firm for a new one.",
        )
    with firm_session(engine, firm_id, None) as session:
        account_id = activate_account(session, body.token)
        return _signed_in(request, ClientPortal(session, account_id))


@router.post("/sign-in-link", status_code=202)
def sign_in_link(body: EmailBody, request: Request) -> dict[str, Any]:
    """Email a one-time sign-in link. Always 202: the answer never tells if the email is known."""
    engine = app_engine(request)
    for firm_id in find_firms_for_email(engine, body.email):
        with firm_session(engine, firm_id, None) as session:
            issue_sign_in_link(session, body.email)
    return {"accepted": True, "message": SIGN_IN_LINK_MESSAGE}


@router.post("/sign-in")
def sign_in(body: TokenBody, request: Request) -> JSONResponse:
    """Use a one-time sign-in link and receive the portal cookie."""
    engine = app_engine(request)
    firm_id = find_firm_for_token(engine, body.token)
    if firm_id is None:
        raise AegisError(
            "SIGN_IN_INVALID",
            "This sign-in link is not valid. It may have been used already; ask for a new one.",
        )
    with firm_session(engine, firm_id, None) as session:
        account_id = redeem_sign_in(session, body.token)
        return _signed_in(request, ClientPortal(session, account_id))


@router.post("/sign-out")
def sign_out() -> Response:
    response = JSONResponse({"signed_out": True})
    clear_portal_cookie(response)
    return response


@router.get("/me")
def me(portal: PortalClient) -> dict[str, Any]:
    return _me(portal)


# --------------------------------------------------------------------------- invoices and payments


@router.get("/invoices")
def invoices(portal: PortalClient, status: str = "OPEN") -> list[dict[str, Any]]:
    return [_obj(row) for row in portal.invoices(status)]


@router.get("/invoices/{invoice_id}")
def invoice(invoice_id: UUID, portal: PortalClient) -> dict[str, Any]:
    return _obj(portal.invoice(invoice_id))


@router.get("/invoices/{invoice_id}/pdf")
def invoice_pdf(invoice_id: UUID, portal: PortalClient, request: Request) -> Response:
    data = portal.invoice_pdf(invoice_id, app_settings(request).is_demo)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="invoice-{invoice_id}.pdf"'},
    )


@router.get("/payments")
def payments(portal: PortalClient) -> list[dict[str, Any]]:
    return [_obj(row) for row in portal.payments()]


@router.get("/trust-statement")
def trust_statement(
    portal: PortalClient,
    as_of: date | None = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
) -> dict[str, Any]:
    day = as_of or firm_today(portal.session, portal.firm_id)
    statements = portal.trust_statement(day, date_from)
    start = date_from or day.replace(day=1)
    return {
        "as_of": day.isoformat(),
        "from": start.isoformat(),
        "statements": [_obj(s) for s in statements],
    }


# --------------------------------------------------------------------------- checkout


@router.post("/checkout")
def checkout(body: CheckoutBody, portal: PortalClient) -> dict[str, Any]:
    view = start_checkout(
        portal.session, portal.client_id, portal.account_id, body.method, _allocations(body.allocations)
    )
    return _checkout_json(portal.session, _own_checkout(portal, view.checkout_id))


@router.get("/checkout/{checkout_id}")
def get_checkout(checkout_id: UUID, portal: PortalClient) -> dict[str, Any]:
    return _checkout_json(portal.session, _own_checkout(portal, checkout_id))
