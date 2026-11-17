"""One-time first-run setup under /api/setup (docs/installer.md, "First start").

The desktop launcher puts a one-time token in ``AEGIS_SETUP_TOKEN`` and opens ``/setup/#<token>``. Every
route answers 404 ``SETUP_NOT_AVAILABLE`` unless the token matches, the request comes from this computer
and no ACTIVE technician account exists yet. The token is read from the environment on each request and is
never logged or echoed.
"""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine, text

from aegis.branding.service import (
    DEFAULT_APP_NAME,
    LIMITS,
    SCALAR_FIELDS,
    get_branding,
    set_logo,
    update_branding,
)
from aegis.errors import AegisError
from aegis.technician.accounts import create_account, single_firm
from aegis.technician.session import set_technician_cookie
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, app_engine, app_settings

router = APIRouter(prefix="/api/setup")

TOKEN_ENV = "AEGIS_SETUP_TOKEN"
BRANDING_FILE_ENV = "AEGIS_BRANDING_FILE"
DATA_DIR_ENV = "AEGIS_DESKTOP_DATA_DIR"
SETUP_DONE_FILE = "setup_done"
LOCAL_ADDRESSES = ("127.0.0.1", "::1")
DEFAULT_TIMEZONE = "America/New_York"
MAX_FIRM_NAME_LENGTH = 200
MAX_LOGO_BYTES = 2 * 1024 * 1024
LOGO_MIMES = {".png": "image/png", ".svg": "image/svg+xml"}
NOT_AVAILABLE_MESSAGE = "Setup is not available."


class FirmBody(BaseModel):
    name: str
    timezone: str | None = None


class TechnicianBody(BaseModel):
    username: str
    display_name: str
    passphrase: str


class CompleteBody(BaseModel):
    token: str = ""
    firm: FirmBody | None = None
    technician: TechnicianBody


def _not_available() -> ApiError:
    return ApiError(404, "SETUP_NOT_AVAILABLE", NOT_AVAILABLE_MESSAGE)


def _active_technician_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        found = connection.execute(
            text("SELECT 1 FROM technician_accounts WHERE status = 'ACTIVE' LIMIT 1")
        ).first()
    return found is not None


def _guard(request: Request, token: str | None) -> None:
    """Refuse unless the caller is local, the token is right and setup is not done."""
    host = request.client.host if request.client is not None else ""
    expected = os.environ.get(TOKEN_ENV, "")
    given = token or ""
    if host not in LOCAL_ADDRESSES or not expected or not given:
        raise _not_available()
    if not hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        raise _not_available()
    if _active_technician_exists(app_engine(request)):
        raise _not_available()


def _request_token(request: Request, token: str | None) -> str | None:
    return token or request.headers.get("x-setup-token")


def _load_branding_file() -> tuple[dict[str, Any], Path] | None:
    """The branding file named by the environment and the folder it is in, or None."""
    name = os.environ.get(BRANDING_FILE_ENV, "")
    if not name:
        return None
    path = Path(name)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data, path.parent


def _existing_firm(engine: Engine) -> tuple[Any, str] | None:
    with engine.connect() as connection:
        row = connection.execute(text("SELECT firm_id, name FROM firms ORDER BY firm_id LIMIT 1")).first()
    return None if row is None else (row[0], str(row[1]))


def _suggested_name(branding: dict[str, Any] | None) -> str:
    letterhead = (branding or {}).get("letterhead")
    name = letterhead.get("firm_name") if isinstance(letterhead, dict) else None
    return name.strip() if isinstance(name, str) else ""


@router.get("/state")
def setup_state(request: Request, token: str | None = None) -> dict[str, Any]:
    """What the setup page needs to show. 404 SETUP_NOT_AVAILABLE when setup is closed."""
    _guard(request, _request_token(request, token))
    settings = app_settings(request)
    loaded = _load_branding_file()
    branding = loaded[0] if loaded else None
    firm = _existing_firm(app_engine(request))
    live = settings.edition != "demo"
    app_name = DEFAULT_APP_NAME
    summary: dict[str, str] | None = None
    if branding is not None:
        raw_app = branding.get("app_name")
        app_name = raw_app.strip() if isinstance(raw_app, str) and raw_app.strip() else DEFAULT_APP_NAME
        raw_short = branding.get("short_name")
        short = raw_short.strip() if isinstance(raw_short, str) and raw_short.strip() else ""
        summary = {"app_name": app_name, "short_name": short or app_name[: LIMITS["short_name"]]}
    return {
        "edition": "live" if live else "demo",
        "needs_firm": live and firm is None,
        "firm_name": firm[1] if firm is not None else _suggested_name(branding),
        "branding_file": summary,
    }


def _create_firm(engine: Engine, body: FirmBody | None, branding: dict[str, Any] | None) -> None:
    if body is None:
        raise AegisError("FIRM_REQUIRED", "Enter the firm name and time zone.")
    name = body.name.strip()
    if not name or len(name) > MAX_FIRM_NAME_LENGTH:
        raise AegisError(
            "INVALID_FIRM_NAME", f"The firm name must be 1 to {MAX_FIRM_NAME_LENGTH} characters."
        )
    fallback = branding.get("timezone") if branding else None
    zone = (body.timezone or "").strip() or (fallback if isinstance(fallback, str) else DEFAULT_TIMEZONE)
    try:
        ZoneInfo(zone)
    except (KeyError, ValueError, OSError) as exc:
        raise AegisError(
            "INVALID_TIMEZONE", f"{zone!r} is not a time zone name such as America/Chicago."
        ) from exc
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO firms (name, timezone) VALUES (:name, :zone)"), {"name": name, "zone": zone}
        )


def _logo_path(branding: dict[str, Any], folder: Path) -> Path | None:
    raw = branding.get("logo")
    if not isinstance(raw, str) or not raw.strip():
        return None
    path = Path(raw)
    return path if path.is_absolute() else folder / path


def _apply_branding(session: Any, firm_id: Any, branding: dict[str, Any], folder: Path) -> list[str]:
    """Apply the branding file as the installer; problems with the file come back as warnings."""
    warnings: list[str] = []
    fields = {
        key: branding[key]
        for key in (*SCALAR_FIELDS, "letterhead")
        if key in branding and branding[key] is not None
    }
    if fields:
        try:
            update_branding(session, firm_id, None, **fields)
        except AegisError as exc:
            warnings.append(f"The branding file could not be applied: {exc.message}")
    logo = _logo_path(branding, folder)
    if logo is not None:
        mime = LOGO_MIMES.get(logo.suffix.lower())
        try:
            if mime is None or logo.stat().st_size > MAX_LOGO_BYTES:
                raise AegisError("BAD_LOGO", "The logo must be a PNG or SVG file of at most 2 MB.")
            set_logo(session, firm_id, None, logo.read_bytes(), mime)
        except AegisError as exc:
            warnings.append(f"The logo could not be applied: {exc.message}")
        except OSError:
            warnings.append("The logo file could not be read.")
    return warnings


def _write_setup_done() -> None:
    folder = os.environ.get(DATA_DIR_ENV)
    if not folder:
        return
    try:
        (Path(folder) / SETUP_DONE_FILE).write_text("done\n", encoding="utf-8")
    except OSError:
        pass


@router.post("/complete")
def setup_complete(body: CompleteBody, request: Request) -> JSONResponse:
    """Create the firm when needed, the technician and the branding; sign the technician in."""
    _guard(request, _request_token(request, body.token))
    engine = app_engine(request)
    settings = app_settings(request)
    loaded = _load_branding_file()
    branding: dict[str, Any] | None = None
    folder = Path(".")
    if loaded is not None:
        branding, folder = loaded
    if settings.edition != "demo" and _existing_firm(engine) is None:
        _create_firm(engine, body.firm, branding)
    firm_id = single_firm(engine)
    warnings: list[str] = []
    with firm_session(engine, firm_id, None) as session:
        # Branding first so the authenticator entry carries the firm's app name.
        if branding is not None:
            warnings = _apply_branding(session, firm_id, branding, folder)
        technician_id, secret, uri = create_account(
            session,
            firm_id,
            body.technician.username,
            body.technician.display_name,
            body.technician.passphrase,
            secret_key=settings.secret_key,
        )
        app_name = get_branding(session, firm_id).app_name
    _write_setup_done()
    response = JSONResponse(
        {
            "otpauth_uri": uri,
            "secret": secret,
            "app_name": app_name,
            "edition": "demo" if settings.edition == "demo" else "live",
            "warnings": warnings,
        }
    )
    set_technician_cookie(
        response, settings.secret_key, technician_id, firm_id, secure=settings.environment == "production"
    )
    return response
