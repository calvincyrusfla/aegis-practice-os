"""Technician sign-in routes under /api/technician (see docs/api-technician.md).

The technician has its own cookie ``aegis_tech`` (``aegis.technician.session``); the staff and portal
cookies never work here. Sign-in attempts are limited to 10 a minute per client address, kept in
memory on the application.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine

from aegis.errors import AegisError
from aegis.models.technician import TechnicianAccount
from aegis.technician.accounts import (
    SIGN_IN_FAILED_MESSAGE,
    find_firms_for_username,
    now_utc,
    record_activity,
    sign_in,
    single_firm,
)
from aegis.technician.session import (
    CurrentTechnician,
    TechnicianPrincipal,
    clear_technician_cookie,
    set_technician_cookie,
    technician_token,
)
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, app_engine, app_settings

router = APIRouter(prefix="/api/technician")

SIGN_IN_LIMIT = 10
SIGN_IN_WINDOW_SECONDS = 60.0
TOO_MANY_ATTEMPTS_MESSAGE = "Too many sign-in attempts from this address. Wait a minute and try again."

_STATUS_BY_CODE = {"SIGN_IN_FAILED": 401, "SIGN_IN_LOCKED": 423, "TECHNICIAN_DISABLED": 403}


class SignInBody(BaseModel):
    username: str
    passphrase: str
    code: str
    firm_id: UUID | None = None


class SignInLimiter:
    """At most ``limit`` attempts per key in any ``window`` seconds (in memory, thread-safe)."""

    def __init__(
        self,
        limit: int = SIGN_IN_LIMIT,
        window: float = SIGN_IN_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Count one attempt for ``key``; False when it is over the limit."""
        now = self.clock()
        with self._lock:
            for stale in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window]:
                del self._hits[stale]
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


def _limiter(request: Request) -> SignInLimiter:
    state = request.app.state
    limiter: SignInLimiter | None = getattr(state, "technician_sign_in_limiter", None)
    if limiter is None:
        limiter = SignInLimiter()
        state.technician_sign_in_limiter = limiter
    return limiter


def _client_address(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def _me(principal: TechnicianPrincipal) -> dict[str, Any]:
    return {
        "technician_id": str(principal.technician_id),
        "firm_id": str(principal.firm_id),
        "username": principal.username,
        "display_name": principal.display_name,
    }


def _firm_for(engine: Engine, body: SignInBody) -> UUID | None:
    """The firm to check the sign-in in, or None when it cannot be told."""
    try:
        if body.firm_id is not None:
            return single_firm(engine, body.firm_id)
        firms = find_firms_for_username(engine, body.username)
        if len(firms) == 1:
            return firms[0]
        if not firms:
            # Unknown username: log the failure in the installation's only firm, if there is one.
            return single_firm(engine)
    except AegisError:
        return None
    return None


def _http_error(error: AegisError) -> Exception:
    status = _STATUS_BY_CODE.get(error.code)
    if status is None:
        return error
    return ApiError(status, error.code, error.message)


@router.post("/sign-in")
def technician_sign_in(body: SignInBody, request: Request) -> JSONResponse:
    """Check username, passphrase and authenticator code; set the ``aegis_tech`` cookie."""
    if not _limiter(request).allow(_client_address(request)):
        raise ApiError(429, "TOO_MANY_ATTEMPTS", TOO_MANY_ATTEMPTS_MESSAGE)
    engine = app_engine(request)
    settings = app_settings(request)
    firm_id = _firm_for(engine, body)
    if firm_id is None:
        raise ApiError(401, "SIGN_IN_FAILED", SIGN_IN_FAILED_MESSAGE)
    error: AegisError | None = None
    principal: TechnicianPrincipal | None = None
    with firm_session(engine, firm_id, None) as session:
        try:
            technician_id = sign_in(
                session,
                firm_id,
                body.username,
                body.passphrase,
                body.code,
                now_utc(),
                secret_key=settings.secret_key,
            )
        except AegisError as exc:
            # Caught inside the block so the failed-attempt count and activity row are kept.
            error = exc
        else:
            account = session.get(TechnicianAccount, technician_id)
            assert account is not None
            principal = TechnicianPrincipal(
                technician_id, firm_id, str(account.username), account.display_name
            )
    if error is not None:
        raise _http_error(error)
    assert principal is not None
    response = JSONResponse(_me(principal))
    set_technician_cookie(
        response,
        settings.secret_key,
        principal.technician_id,
        principal.firm_id,
        secure=settings.environment == "production",
    )
    return response


@router.post("/sign-out")
def technician_sign_out(request: Request) -> JSONResponse:
    """Clear the ``aegis_tech`` cookie; a valid one is recorded as SIGN_OUT in the activity log."""
    parsed = technician_token(request)
    if parsed is not None:
        with firm_session(app_engine(request), parsed.firm_id, None) as session:
            if session.get(TechnicianAccount, parsed.technician_id) is not None:
                record_activity(session, parsed.firm_id, parsed.technician_id, "SIGN_OUT", "Signed out")
    response = JSONResponse({"signed_out": True})
    clear_technician_cookie(response)
    return response


@router.get("/me")
def technician_me(technician: CurrentTechnician) -> dict[str, Any]:
    """The signed-in technician."""
    return _me(technician)
