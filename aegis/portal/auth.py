"""Client portal sign-in: its own signed cookie, one-time sign-in links and the request dependencies.

The cookie ``aegis_portal`` holds the portal account id, firm id and the time it was issued, signed with
HMAC-SHA256 under ``Settings.secret_key`` (the same scheme as the staff cookie in ``aegis.web.session``,
with a different payload, so neither cookie is accepted in place of the other). It expires 12 hours
after it was issued and is only sent to ``/portal``. Portal requests run in
``firm_session(engine, firm_id, None)``: no staff user is involved (docs/api-portal.md).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable, Iterator
from typing import Annotated, Any, NamedTuple, TypeVar
from uuid import UUID

from fastapi import Depends, Request, Response
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.errors import AegisError, from_db_message
from aegis.intake.outbox import record_message
from aegis.models.platform import Firm
from aegis.models.portal import PortalAccount
from aegis.portal.service import MIN_TOKEN_LENGTH, ClientPortal, hash_token
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, app_settings

__all__ = [
    "PORTAL_COOKIE_NAME",
    "PORTAL_SESSION_LIFETIME_SECONDS",
    "CurrentPortalAccount",
    "PortalAccountToken",
    "PortalClient",
    "clear_portal_cookie",
    "current_portal_account",
    "find_firm_for_token",
    "find_firms_for_email",
    "issue_sign_in_link",
    "portal_client",
    "redeem_sign_in",
    "set_portal_cookie",
    "sign_portal_session",
    "verify_portal_session",
]

T = TypeVar("T")

PORTAL_COOKIE_NAME = "aegis_portal"
PORTAL_COOKIE_PATH = "/portal"
PORTAL_SESSION_LIFETIME_SECONDS = 12 * 60 * 60
_CLOCK_SKEW_SECONDS = 60

PORTAL_NOT_SIGNED_IN_MESSAGE = "You are not signed in to the client portal, or your session has ended."
SIGN_IN_SUBJECT_PREFIX = "Your sign-in link"


class PortalAccountToken(NamedTuple):
    """The contents of a valid portal cookie."""

    account_id: UUID
    firm_id: UUID
    issued_at: int


def portal_not_signed_in() -> ApiError:
    return ApiError(401, "PORTAL_NOT_SIGNED_IN", PORTAL_NOT_SIGNED_IN_MESSAGE)


# --------------------------------------------------------------------------- cookie


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _signature(secret_key: str, payload: str) -> str:
    digest = hmac.new(secret_key.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def sign_portal_session(
    secret_key: str, account_id: UUID, firm_id: UUID, issued_at: int | None = None
) -> str:
    """Build the portal cookie value ``<payload>.<signature>``."""
    issued = int(time.time()) if issued_at is None else issued_at
    body = json.dumps(
        {"account_id": str(account_id), "firm_id": str(firm_id), "issued_at": issued},
        separators=(",", ":"),
        sort_keys=True,
    )
    payload = _b64encode(body.encode("utf-8"))
    return f"{payload}.{_signature(secret_key, payload)}"


def verify_portal_session(
    secret_key: str, token: str, now: float | None = None
) -> PortalAccountToken | None:
    """The cookie's contents, or None when it is malformed, tampered with, expired or a staff cookie."""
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
        account_id = UUID(str(data["account_id"]))
        firm_id = UUID(str(data["firm_id"]))
        issued_at = data["issued_at"]
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
    if not isinstance(issued_at, int) or isinstance(issued_at, bool):
        return None
    current = time.time() if now is None else now
    if issued_at > current + _CLOCK_SKEW_SECONDS or current - issued_at >= PORTAL_SESSION_LIFETIME_SECONDS:
        return None
    return PortalAccountToken(account_id=account_id, firm_id=firm_id, issued_at=issued_at)


def set_portal_cookie(
    response: Response, secret_key: str, account_id: UUID, firm_id: UUID, secure: bool
) -> None:
    """Put a fresh portal cookie on ``response`` (HttpOnly, SameSite=Lax, path /portal)."""
    response.set_cookie(
        PORTAL_COOKIE_NAME,
        sign_portal_session(secret_key, account_id, firm_id),
        max_age=PORTAL_SESSION_LIFETIME_SECONDS,
        path=PORTAL_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=secure,
    )


def clear_portal_cookie(response: Response) -> None:
    response.delete_cookie(PORTAL_COOKIE_NAME, path=PORTAL_COOKIE_PATH, httponly=True, samesite="lax")


# --------------------------------------------------------------------------- tokens


def find_firm_for_token(engine: Engine, token: str) -> UUID | None:
    """The firm of the portal account holding this one-time token, or None.

    Like ``SigningService._firm_of``: nobody is signed in yet, so a plain connection reads
    ``portal_accounts`` by the token's hash to learn which firm's session to open.
    """
    if len(token) < MIN_TOKEN_LENGTH:
        return None
    with engine.connect() as connection:
        firm_id = connection.execute(
            text("SELECT firm_id FROM portal_accounts WHERE invite_token_hash = :hash"),
            {"hash": hash_token(token)},
        ).scalar_one_or_none()
    return None if firm_id is None else UUID(str(firm_id))


def find_firms_for_email(engine: Engine, email: str) -> list[UUID]:
    """The firms with an ACTIVE portal account for this email (a plain connection, like the token)."""
    cleaned = (email or "").strip()
    if not cleaned:
        return []
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT DISTINCT firm_id FROM portal_accounts "
                "WHERE email = CAST(:email AS citext) AND status = 'ACTIVE' ORDER BY firm_id"
            ),
            {"email": cleaned},
        ).scalars().all()
    return [UUID(str(row)) for row in rows]


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run ``action`` and flush inside a savepoint, with the audit reason set."""
    with with_reason(session, reason):
        try:
            with session.begin_nested():
                result = action()
                session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise
    return result


def issue_sign_in_link(session: Session, email: str) -> str | None:
    """Email a fresh one-time sign-in link to the ACTIVE account with this address.

    Stores only the token's sha256 and records the email in the outbox (kind ``PORTAL_INVITE``,
    subject starting "Your sign-in link"). Returns the token, or None when no ACTIVE account of the
    session's firm has this email; callers answer the same either way.
    """
    cleaned = (email or "").strip()
    if not cleaned:
        return None
    account = session.execute(
        select(PortalAccount)
        .where(PortalAccount.email == cleaned, PortalAccount.status == "ACTIVE")
        .order_by(PortalAccount.account_id)
        .limit(1)
    ).scalar_one_or_none()
    if account is None:
        return None
    firm_name = session.execute(select(Firm.name).where(Firm.firm_id == account.firm_id)).scalar_one()
    token = secrets.token_urlsafe(32)

    def action() -> None:
        account.invite_token_hash = hash_token(token)
        session.flush()
        record_message(
            session,
            firm_id=account.firm_id,
            created_by=account.invited_by,
            kind="PORTAL_INVITE",
            to=[account.email],
            subject=f"{SIGN_IN_SUBJECT_PREFIX} for the {firm_name} client portal",
            body=(
                f"Dear {account.display_name},\n\n"
                f"Use this link to sign in to the {firm_name} client portal: "
                f"/portal/#/signin/{token}\n\n"
                "This link can be used once. If you did not ask for it, you can ignore this email.\n\n"
                f"{firm_name}"
            ),
            related_kind="PORTAL_ACCOUNT",
            related_id=account.account_id,
        )

    _write(session, "Portal sign-in link sent", action)
    return token


def redeem_sign_in(session: Session, token: str) -> UUID:
    """Use a one-time sign-in link of an ACTIVE account: the link stops working.

    Raises ``SIGN_IN_INVALID`` when the token is unknown, already used or the account is not active.
    """
    invalid = AegisError(
        "SIGN_IN_INVALID",
        "This sign-in link is not valid. It may have been used already; ask for a new one.",
    )
    if len(token) < MIN_TOKEN_LENGTH:
        raise invalid
    account = session.execute(
        select(PortalAccount).where(PortalAccount.invite_token_hash == hash_token(token))
    ).scalar_one_or_none()
    if account is None or account.status != "ACTIVE":
        raise invalid

    def action() -> UUID:
        account.invite_token_hash = None
        return account.account_id

    return _write(session, "Portal sign-in link used", action)


# --------------------------------------------------------------------------- dependencies


def _engine(request: Request) -> Engine:
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise ApiError(
            503,
            "DATABASE_UNAVAILABLE",
            "Aegis has no database configured. Set AEGIS_DATABASE_URL and restart Aegis.",
        )
    return engine


def current_portal_account(request: Request) -> PortalAccountToken:
    """The signed-in portal account. Raises 401 PORTAL_NOT_SIGNED_IN without a valid portal cookie.

    The staff cookie is never read here.
    """
    token = request.cookies.get(PORTAL_COOKIE_NAME)
    if not token:
        raise portal_not_signed_in()
    parsed = verify_portal_session(app_settings(request).secret_key, token)
    if parsed is None:
        raise portal_not_signed_in()
    return parsed


CurrentPortalAccount = Annotated[PortalAccountToken, Depends(current_portal_account)]


def portal_client(request: Request, account: CurrentPortalAccount) -> Iterator[ClientPortal]:
    """The signed-in account's ``ClientPortal`` in ``firm_session(engine, firm_id, None)``.

    A disabled account is refused with 403 ACCOUNT_DISABLED; an account of another firm is not found.
    """
    with firm_session(_engine(request), account.firm_id, None) as session:
        portal = ClientPortal(session, account.account_id)
        if portal.firm_id != account.firm_id:
            raise portal_not_signed_in()
        yield portal


PortalClient = Annotated[ClientPortal, Depends(portal_client)]
