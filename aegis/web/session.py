"""The signed session cookie and the FastAPI dependencies for the signed-in user.

The cookie ``aegis_session`` holds the user id, firm id and the time it was issued, signed with
HMAC-SHA256 under ``Settings.secret_key``. It expires 12 hours after it was issued.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, permissions_for, user_role_keys
from aegis.config import Settings
from aegis.models.platform import Firm, User
from aegis.tenancy import firm_session

COOKIE_NAME = "aegis_session"
SESSION_LIFETIME_SECONDS = 12 * 60 * 60
# Allow a little clock drift for cookies issued "in the future".
_CLOCK_SKEW_SECONDS = 60

NOT_SIGNED_IN_MESSAGE = "You are not signed in, or your session has ended. Sign in again."


class ApiError(Exception):
    """An error the API returns as ``{"code", "message"}`` JSON with an HTTP status."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def not_signed_in() -> ApiError:
    return ApiError(401, "NOT_SIGNED_IN", NOT_SIGNED_IN_MESSAGE)


@dataclass(frozen=True)
class SessionToken:
    user_id: UUID
    firm_id: UUID
    issued_at: int


@dataclass(frozen=True)
class SupportInfo:
    """Set on the user of a technician's read-only support session."""

    expires_at: datetime
    approved_by: str


@dataclass(frozen=True)
class SessionUser:
    user_id: UUID
    firm_id: UUID
    full_name: str
    firm_name: str
    role_keys: tuple[str, ...]
    permissions: frozenset[Permission]
    support: SupportInfo | None = None

    @property
    def permission_names(self) -> list[str]:
        return sorted(p.value for p in self.permissions)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _signature(secret_key: str, payload: str) -> str:
    digest = hmac.new(secret_key.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest()
    return _b64encode(digest)


def sign_session(secret_key: str, user_id: UUID, firm_id: UUID, issued_at: int | None = None) -> str:
    """Build the cookie value ``<payload>.<signature>`` for the user."""
    issued = int(time.time()) if issued_at is None else issued_at
    body = json.dumps(
        {"user_id": str(user_id), "firm_id": str(firm_id), "issued_at": issued},
        separators=(",", ":"),
        sort_keys=True,
    )
    payload = _b64encode(body.encode("utf-8"))
    return f"{payload}.{_signature(secret_key, payload)}"


def verify_session(secret_key: str, token: str, now: float | None = None) -> SessionToken | None:
    """The token's contents, or None when it is malformed, tampered with or expired."""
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
        user_id = UUID(str(data["user_id"]))
        firm_id = UUID(str(data["firm_id"]))
        issued_at = data["issued_at"]
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
    if not isinstance(issued_at, int) or isinstance(issued_at, bool):
        return None
    current = time.time() if now is None else now
    if issued_at > current + _CLOCK_SKEW_SECONDS or current - issued_at >= SESSION_LIFETIME_SECONDS:
        return None
    return SessionToken(user_id=user_id, firm_id=firm_id, issued_at=issued_at)


def app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def app_engine(request: Request) -> Engine:
    engine: Engine | None = request.app.state.engine
    if engine is None:
        raise ApiError(
            503,
            "DATABASE_UNAVAILABLE",
            "Aegis has no database configured. Set AEGIS_DATABASE_URL and restart Aegis.",
        )
    return engine


def load_session_user(session: Session, user_id: UUID, firm_id: UUID, is_demo: bool) -> SessionUser | None:
    """The active user with their firm, roles and permissions, or None if not found or inactive."""
    row = session.execute(
        select(User.full_name, User.status, Firm.name)
        .join(Firm, Firm.firm_id == User.firm_id)
        .where(User.user_id == user_id, User.firm_id == firm_id)
    ).one_or_none()
    if row is None or row.status != "ACTIVE":
        return None
    keys = user_role_keys(session, user_id)
    return SessionUser(
        user_id=user_id,
        firm_id=firm_id,
        full_name=row.full_name,
        firm_name=row.name,
        role_keys=tuple(sorted(keys)),
        permissions=permissions_for(keys, is_demo),
    )


def support_viewer_user(request: Request) -> SessionUser:
    """The support user for a technician cookie with an approved session; 401 otherwise.

    Anything but GET or HEAD is refused with 403 SUPPORT_READ_ONLY. The imports are local because the
    technician modules import this one.
    """
    from aegis.technician.session import technician_token
    from aegis.technician.viewer import viewer_for_request

    parsed = technician_token(request)
    if parsed is None:
        raise not_signed_in()
    engine = app_engine(request)
    with firm_session(engine, parsed.firm_id, None) as session:
        user = viewer_for_request(
            session,
            parsed.firm_id,
            parsed.technician_id,
            request.method,
            request.url.path,
            datetime.now(UTC),
        )
    if user is None:
        raise not_signed_in()
    if request.method.upper() not in ("GET", "HEAD"):
        raise ApiError(
            403,
            "SUPPORT_READ_ONLY",
            "A support session is read-only. Nothing can be changed while you are viewing as support.",
        )
    return user


def current_user(request: Request) -> SessionUser:
    """The signed-in user. Raises 401 NOT_SIGNED_IN when the cookie is missing, expired or tampered."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return support_viewer_user(request)
    settings = app_settings(request)
    parsed = verify_session(settings.secret_key, token)
    if parsed is None:
        raise not_signed_in()
    engine = app_engine(request)
    with firm_session(engine, parsed.firm_id, parsed.user_id) as session:
        user = load_session_user(session, parsed.user_id, parsed.firm_id, settings.is_demo)
    if user is None:
        raise not_signed_in()
    return user


CurrentUser = Annotated[SessionUser, Depends(current_user)]


def db_session(request: Request, user: CurrentUser) -> Iterator[Session]:
    """A session limited to the signed-in user's firm, acting as that user (row-level security)."""
    engine = app_engine(request)
    with firm_session(engine, user.firm_id, user.user_id) as session:
        yield session


DbSession = Annotated[Session, Depends(db_session)]
