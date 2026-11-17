"""Sign-in, sign-out and "who am I" endpoints, and the JSON error handlers for the API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from aegis.config import Settings
from aegis.demo.names import FIRM_NAME
from aegis.demo.people import PEOPLE
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.platform import Firm, Role, User, UserRole
from aegis.tenancy import firm_session
from aegis.web.session import (
    COOKIE_NAME,
    SESSION_LIFETIME_SECONDS,
    ApiError,
    CurrentUser,
    DbSession,
    SessionUser,
    app_engine,
    app_settings,
    load_session_user,
    sign_session,
)

# docs/demo-edition.md section 5.1: one "Sign in as" button per role key, in this order.
DEMO_ROLE_ORDER: tuple[str, ...] = (
    "MANAGING_PARTNER",
    "PARTNER",
    "OF_COUNSEL",
    "ASSOCIATE",
    "PARALEGAL",
    "LAW_CLERK",
    "BILLING_ADMIN",
    "BOOKKEEPER",
)

_TITLES: dict[str, str] = {person.name: person.title for person in PEOPLE}
_CAST_ORDER: dict[str, int] = {person.name: index for index, person in enumerate(PEOPLE)}

DEMO_ONLY_MESSAGE = "This page is only available in the demo edition."

router = APIRouter(prefix="/api")


class SignInRequest(BaseModel):
    user_id: UUID


def _require_demo(settings: Settings) -> None:
    if not settings.is_demo:
        raise ApiError(404, "NOT_FOUND", DEMO_ONLY_MESSAGE)


def _demo_firm_id(session: Session) -> UUID:
    """The single demo firm. Other firms in the database are never offered for sign-in."""
    firm_id: UUID | None = session.execute(
        select(Firm.firm_id).where(Firm.name == FIRM_NAME).order_by(Firm.created_at, Firm.firm_id).limit(1)
    ).scalar_one_or_none()
    if firm_id is None:
        raise ApiError(
            404,
            "DEMO_DATA_MISSING",
            "The demo data has not been generated yet. Run 'python -m aegis demo reset' and reload.",
        )
    return firm_id


def firm_today(timezone: str, fallback: str, now: datetime | None = None) -> str:
    """Today as YYYY-MM-DD in the IANA zone (the fallback zone when the name is unknown)."""
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo(fallback)
    moment = datetime.now(UTC) if now is None else now
    return moment.astimezone(zone).date().isoformat()


def me_payload(user: SessionUser, settings: Settings, session: Session) -> dict[str, Any]:
    stored: str | None = session.execute(
        select(Firm.timezone).where(Firm.firm_id == user.firm_id)
    ).scalar_one_or_none()
    timezone = stored or settings.default_firm_timezone
    payload: dict[str, Any] = {
        "user_id": str(user.user_id),
        "full_name": user.full_name,
        "firm_name": user.firm_name,
        "role_keys": list(user.role_keys),
        "permissions": user.permission_names,
        "edition": settings.edition,
        "is_demo": settings.is_demo,
        "firm_timezone": timezone,
        "firm_today": firm_today(timezone, settings.default_firm_timezone),
    }
    if user.support is not None:
        payload["support_session"] = {
            "expires_at": user.support.expires_at.isoformat(),
            "approved_by": user.support.approved_by,
        }
    return payload


@router.get("/demo/sign-in-options")
def sign_in_options(request: Request) -> dict[str, Any]:
    """Runs as the database owner (nobody is signed in yet), reading only the demo firm's people."""
    settings = app_settings(request)
    _require_demo(settings)
    engine: Engine = app_engine(request)
    options: list[dict[str, Any]] = []
    with Session(engine) as session:
        firm_id = _demo_firm_id(session)
        rows = session.execute(
            select(Role.role_key, Role.name, User.user_id, User.full_name)
            .join(UserRole, UserRole.role_id == Role.role_id)
            .join(User, User.user_id == UserRole.user_id)
            .where(
                Role.firm_id == firm_id,
                UserRole.firm_id == firm_id,
                User.firm_id == firm_id,
                User.status == "ACTIVE",
                User.is_support.is_(False),
            )
            .order_by(User.created_at, User.user_id)
        ).all()
    # "First user listed" follows the demo cast order (created_at is one timestamp for all of them).
    unlisted = len(_CAST_ORDER)
    ordered = sorted(rows, key=lambda r: (_CAST_ORDER.get(r.full_name, unlisted), str(r.user_id)))
    first_by_role: dict[str, Any] = {}
    for row in ordered:
        first_by_role.setdefault(row.role_key, row)
    for role_key in DEMO_ROLE_ORDER:
        chosen = first_by_role.get(role_key)
        if chosen is None:
            continue
        options.append(
            {
                "role_key": role_key,
                "role_label": chosen.name,
                "user_id": str(chosen.user_id),
                "full_name": chosen.full_name,
                "title": _TITLES.get(chosen.full_name, chosen.name),
            }
        )
    return {"options": options}


@router.post("/session")
def sign_in(body: SignInRequest, request: Request) -> JSONResponse:
    """Demo sign-in without a password, as any active user of the demo firm."""
    settings = app_settings(request)
    _require_demo(settings)
    engine = app_engine(request)
    with Session(engine) as session:
        firm_id = _demo_firm_id(session)
        found = session.execute(
            select(User.user_id).where(
                User.user_id == body.user_id,
                User.firm_id == firm_id,
                User.status == "ACTIVE",
                User.is_support.is_(False),
            )
        ).scalar_one_or_none()
    if found is None:
        raise ApiError(404, "USER_NOT_FOUND", "That person is not an active user of the demo firm.")
    with firm_session(engine, firm_id, body.user_id) as session:
        user = load_session_user(session, body.user_id, firm_id, settings.is_demo)
        if user is None:
            raise ApiError(404, "USER_NOT_FOUND", "That person is not an active user of the demo firm.")
        payload = me_payload(user, settings, session)
    response = JSONResponse(payload)
    response.set_cookie(
        COOKIE_NAME,
        sign_session(settings.secret_key, user.user_id, firm_id),
        max_age=SESSION_LIFETIME_SECONDS,
        path="/",
        httponly=True,
        samesite="strict",
        secure=settings.environment == "production",
    )
    return response


@router.delete("/session")
def sign_out() -> JSONResponse:
    response = JSONResponse({"signed_out": True})
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return response


@router.get("/me")
def me(user: CurrentUser, request: Request, session: DbSession) -> dict[str, Any]:
    return me_payload(user, app_settings(request), session)


def _error_json(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status_code=status_code)


def install_error_handlers(app: FastAPI) -> None:
    """Turn ApiError and AegisError into ``{"code", "message"}`` JSON responses."""

    async def api_error(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)
        return _error_json(exc.status_code, exc.code, exc.message)

    async def aegis_error(_request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, AegisError)
        if isinstance(exc, PermissionDenied):
            status = 403
        elif isinstance(exc, NotFound):
            status = 404
        else:
            status = 400
        return _error_json(status, exc.code, exc.message)

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(AegisError, aegis_error)
