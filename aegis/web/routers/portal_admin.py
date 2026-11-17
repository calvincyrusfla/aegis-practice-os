"""Staff JSON API for client portal access and the checkout desk (see docs/api-portal-admin.md).

A thin layer over ``aegis.portal.service.PortalAdmin`` (invitations, disabling, the activity log)
and ``aegis.portal.checkout.CheckoutDesk`` (settle, fail and return online payments). The services
check permissions and raise ``AegisError``, which the app's error handlers turn into
``{"code", "message"}`` JSON. ``open-as-client`` is a demo-edition presenter aid only.
"""

from __future__ import annotations

import secrets
from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.portal import PortalAccount
from aegis.portal.checkout import CheckoutDesk
from aegis.portal.service import PortalAccountView, PortalAdmin, hash_token
from aegis.web.session import ApiError, CurrentUser, DbSession, app_settings

router = APIRouter(prefix="/api")

DEMO_ONLY_MESSAGE = "This is only available in the demo edition."


class InviteBody(BaseModel):
    contact_id: UUID


class ReasonBody(BaseModel):
    reason: str


def _plain(value: Any) -> Any:
    """JSON-ready: ids as strings, money with two decimals, dates YYYY-MM-DD, instants ISO 8601 UTC."""
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return f"{to_money(value):.2f}"
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _obj(value: object) -> dict[str, Any]:
    result: dict[str, Any] = _plain(value)
    return result


def _account(view: PortalAccountView, is_demo: bool = False) -> dict[str, Any]:
    """An account without its token; the invite link is shown only in the demo edition."""
    data = _obj(view)
    data.pop("invite_token", None)
    if is_demo and view.invite_link is not None:
        data["invite_link"] = view.invite_link
    return data


# --- portal accounts ---


@router.get("/portal-accounts")
def list_portal_accounts(
    session: DbSession, user: CurrentUser, client_id: UUID | None = None
) -> list[dict[str, Any]]:
    return [_account(a) for a in PortalAdmin(session, user).list_accounts(client_id)]


@router.post("/portal-accounts")
def invite_portal_account(
    body: InviteBody, request: Request, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    invited = PortalAdmin(session, user).invite(body.contact_id)
    return _account(invited, app_settings(request).is_demo)


@router.post("/portal-accounts/{account_id}/disable")
def disable_portal_account(account_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _account(PortalAdmin(session, user).disable(account_id))


@router.post("/portal-accounts/{account_id}/open-as-client")
def open_as_client(
    account_id: UUID, request: Request, session: DbSession, user: CurrentUser
) -> dict[str, str]:
    """Demo edition only: a fresh one-time sign-in link so the presenter can see the client's view."""
    if not app_settings(request).is_demo:
        raise ApiError(404, "NOT_FOUND", DEMO_ONLY_MESSAGE)
    if Permission.record_payments not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to open the portal as a client. "
            "Ask a managing partner to change your role.",
        )
    account = session.get(PortalAccount, account_id)
    if account is None or account.firm_id != user.firm_id:
        raise NotFound("PORTAL_ACCOUNT_NOT_FOUND", "That portal account does not exist. Reload the list.")
    if account.status != "ACTIVE":
        raise AegisError(
            "PORTAL_ACCOUNT_NOT_ACTIVE", "Only an active portal account can be opened as the client."
        )
    token = secrets.token_urlsafe(32)
    with with_reason(session, "Demo: opened the portal as the client"):
        account.invite_token_hash = hash_token(token)
        session.flush()
    return {"url": f"/portal/#/signin/{token}"}


# --- portal activity ---


@router.get("/portal-activity")
def portal_activity(
    session: DbSession, user: CurrentUser, client_id: UUID | None = None, limit: int = 100
) -> list[dict[str, Any]]:
    return [_obj(a) for a in PortalAdmin(session, user).activity(client_id, limit)]


# --- checkout desk ---


@router.get("/checkouts")
def list_checkouts(
    session: DbSession, user: CurrentUser, status: str | None = None
) -> list[dict[str, Any]]:
    return [_obj(c) for c in CheckoutDesk(session, user).list(status)]


@router.get("/checkouts/{checkout_id}")
def get_checkout(checkout_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(CheckoutDesk(session, user).get(checkout_id))


@router.post("/checkouts/{checkout_id}/settle")
def settle_checkout(checkout_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(CheckoutDesk(session, user).settle(checkout_id))


@router.post("/checkouts/{checkout_id}/fail")
def fail_checkout(
    checkout_id: UUID, body: ReasonBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _obj(CheckoutDesk(session, user).fail(checkout_id, body.reason))


@router.post("/checkouts/{checkout_id}/return")
def return_checkout(
    checkout_id: UUID, body: ReasonBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _obj(CheckoutDesk(session, user).return_payment(checkout_id, body.reason))


__all__ = ["router"]
