"""The technician's own signed cookie and the request dependency for the signed-in technician.

The cookie ``aegis_tech`` holds the technician id, firm id and the time it was issued, signed with
HMAC-SHA256 under ``Settings.secret_key`` (the same scheme as the staff cookie in ``aegis.web.session``
and the portal cookie in ``aegis.portal.auth``, with its own payload). It expires 2 hours after it was
issued and is ``HttpOnly`` and ``SameSite=Strict``. A staff or portal cookie is never accepted here, and
this cookie is never accepted by the staff or portal dependencies: each checks its own cookie name and
payload keys (docs/technician-and-branding.md, Rule 4).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Annotated, Any, NamedTuple
from uuid import UUID

from fastapi import Depends, Request, Response
from sqlalchemy import select

from aegis.models.technician import TechnicianAccount
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, app_engine, app_settings

__all__ = [
    "TECHNICIAN_COOKIE_NAME",
    "TECHNICIAN_SESSION_LIFETIME_SECONDS",
    "CurrentTechnician",
    "TechnicianPrincipal",
    "TechnicianToken",
    "clear_technician_cookie",
    "current_technician",
    "set_technician_cookie",
    "sign_technician_session",
    "technician_not_signed_in",
    "technician_token",
    "verify_technician_session",
]

TECHNICIAN_COOKIE_NAME = "aegis_tech"
TECHNICIAN_COOKIE_PATH = "/"
TECHNICIAN_SESSION_LIFETIME_SECONDS = 2 * 60 * 60
_CLOCK_SKEW_SECONDS = 60
_KIND = "technician"

TECHNICIAN_NOT_SIGNED_IN_MESSAGE = (
    "You are not signed in as a technician, or your technician session has ended. Sign in again."
)


class TechnicianToken(NamedTuple):
    """The contents of a valid technician cookie."""

    technician_id: UUID
    firm_id: UUID
    issued_at: int


class TechnicianPrincipal(NamedTuple):
    """The signed-in technician."""

    technician_id: UUID
    firm_id: UUID
    username: str
    display_name: str


def technician_not_signed_in() -> ApiError:
    return ApiError(401, "TECHNICIAN_NOT_SIGNED_IN", TECHNICIAN_NOT_SIGNED_IN_MESSAGE)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _signature(secret_key: str, payload: str) -> str:
    digest = hmac.new(secret_key.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def sign_technician_session(
    secret_key: str, technician_id: UUID, firm_id: UUID, issued_at: int | None = None
) -> str:
    """Build the technician cookie value ``<payload>.<signature>``."""
    issued = int(time.time()) if issued_at is None else issued_at
    body = json.dumps(
        {
            "kind": _KIND,
            "technician_id": str(technician_id),
            "firm_id": str(firm_id),
            "issued_at": issued,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    payload = _b64encode(body.encode("utf-8"))
    return f"{payload}.{_signature(secret_key, payload)}"


def verify_technician_session(
    secret_key: str, token: str, now: float | None = None
) -> TechnicianToken | None:
    """The cookie's contents, or None when malformed, tampered with, expired, or a staff/portal cookie."""
    payload, dot, signature = token.partition(".")
    if not dot or not payload or not signature:
        return None
    try:
        expected = _signature(secret_key, payload)
    except UnicodeEncodeError:
        return None
    if not hmac.compare_digest(expected.encode("ascii"), signature.encode("utf-8", "replace")):
        return None
    try:
        data: Any = json.loads(_b64decode(payload))
        if data["kind"] != _KIND:
            return None
        technician_id = UUID(str(data["technician_id"]))
        firm_id = UUID(str(data["firm_id"]))
        issued_at = data["issued_at"]
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
    if not isinstance(issued_at, int) or isinstance(issued_at, bool):
        return None
    current = time.time() if now is None else now
    if (
        issued_at > current + _CLOCK_SKEW_SECONDS
        or current - issued_at >= TECHNICIAN_SESSION_LIFETIME_SECONDS
    ):
        return None
    return TechnicianToken(technician_id=technician_id, firm_id=firm_id, issued_at=issued_at)


def set_technician_cookie(
    response: Response, secret_key: str, technician_id: UUID, firm_id: UUID, secure: bool
) -> None:
    """Put a fresh technician cookie on ``response`` (HttpOnly, SameSite=Strict, 2 hours)."""
    response.set_cookie(
        TECHNICIAN_COOKIE_NAME,
        sign_technician_session(secret_key, technician_id, firm_id),
        max_age=TECHNICIAN_SESSION_LIFETIME_SECONDS,
        path=TECHNICIAN_COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=secure,
    )


def clear_technician_cookie(response: Response) -> None:
    response.delete_cookie(
        TECHNICIAN_COOKIE_NAME, path=TECHNICIAN_COOKIE_PATH, httponly=True, samesite="strict"
    )


def technician_token(request: Request) -> TechnicianToken | None:
    """The valid technician cookie of the request, or None. Only ``aegis_tech`` is read."""
    token = request.cookies.get(TECHNICIAN_COOKIE_NAME)
    if not token:
        return None
    return verify_technician_session(app_settings(request).secret_key, token)


def current_technician(request: Request) -> TechnicianPrincipal:
    """The signed-in, ACTIVE technician. Raises 401 TECHNICIAN_NOT_SIGNED_IN otherwise."""
    parsed = technician_token(request)
    if parsed is None:
        raise technician_not_signed_in()
    with firm_session(app_engine(request), parsed.firm_id, None) as session:
        row = session.execute(
            select(TechnicianAccount.username, TechnicianAccount.display_name, TechnicianAccount.status)
            .where(
                TechnicianAccount.technician_id == parsed.technician_id,
                TechnicianAccount.firm_id == parsed.firm_id,
            )
        ).one_or_none()
    if row is None or row.status != "ACTIVE":
        raise technician_not_signed_in()
    return TechnicianPrincipal(
        technician_id=parsed.technician_id,
        firm_id=parsed.firm_id,
        username=str(row.username),
        display_name=str(row.display_name),
    )


CurrentTechnician = Annotated[TechnicianPrincipal, Depends(current_technician)]
