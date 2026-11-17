"""Technician panel routes under /api/technician (see docs/api-technician.md).

Branding, support session requests, health, firm setup and the technician activity trail. Every route
needs the ``aegis_tech`` cookie (``CurrentTechnician``); the staff and portal cookies never work here.
Requests run in ``firm_session(engine, firm_id, None)``. These routes never answer client data: no
matters, clients, time, invoices, trust or emails.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import shutil
import time
from collections import deque
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alembic.script import ScriptDirectory
from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from aegis import __version__
from aegis.audit import with_reason
from aegis.branding.service import (
    clear_icon,
    clear_logo,
    get_branding,
    set_icon,
    set_logo,
    update_branding,
)
from aegis.branding.theme import check_pair
from aegis.db import alembic_config
from aegis.errors import AegisError, NotFound
from aegis.models.platform import Firm
from aegis.models.technician import FirmBranding
from aegis.technician.accounts import record_activity
from aegis.technician.session import CurrentTechnician, TechnicianPrincipal
from aegis.technician.support import (
    active_session,
    activity_views,
    cancel_request,
    request_session,
    session_view,
    technician_sessions,
)
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, app_engine, app_settings

router = APIRouter(prefix="/api/technician")

MAX_IMAGE_UPLOAD_BYTES = 1024 * 1024
MAX_FIRM_NAME_LENGTH = 200
MAX_TIMEZONE_LENGTH = 64
RECENT_ERROR_LINES = 20
DATA_DIR_ENV = "AEGIS_DESKTOP_DATA_DIR"
FILE_FIELD = "file"

_STARTED = time.monotonic()
_BOUNDARY = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_PARAM = re.compile(r'(?:^|;)\s*(name|filename)="([^"]*)"', re.IGNORECASE)


class LetterheadBody(BaseModel):
    firm_name: str | None = None
    address_lines: list[str] | None = None
    phone: str | None = None
    email: str | None = None
    website: str | None = None


class BrandingBody(BaseModel):
    app_name: str | None = None
    short_name: str | None = None
    primary_color: str | None = None
    accent_color: str | None = None
    letterhead: LetterheadBody | None = None
    portal_name: str | None = None
    email_sender_name: str | None = None
    hide_powered_by: bool | None = None


class SupportRequestBody(BaseModel):
    reason: str
    minutes: int


class FirmBody(BaseModel):
    name: str | None = None
    timezone: str | None = None
    address_lines: list[str] | None = None
    phone: str | None = None


# --------------------------------------------------------------------------- helpers


def _engine(request: Request) -> Engine:
    return app_engine(request)


def _branding_json(session: Session, firm_id: UUID) -> dict[str, Any]:
    view = get_branding(session, firm_id)
    return {**asdict(view), "warnings": check_pair(view.primary_color, view.accent_color)}


def _json(view: Any) -> dict[str, Any]:
    """A SessionView or ActivityView as JSON-ready values (UUID and datetime as strings)."""
    encoded: dict[str, Any] = jsonable_encoder(asdict(view))
    return encoded


# --------------------------------------------------------------------------- branding


@router.get("/branding")
def technician_branding(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """The firm's branding (as GET /api/branding) with the colour warnings."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        return _branding_json(session, technician.firm_id)


@router.put("/branding")
def technician_update_branding(
    body: BrandingBody, request: Request, technician: CurrentTechnician
) -> dict[str, Any]:
    """Save the given branding fields; contrast problems come back as warnings."""
    fields = body.model_dump(exclude_unset=True)
    with firm_session(_engine(request), technician.firm_id, None) as session:
        result = update_branding(session, technician.firm_id, technician.technician_id, **fields)
        return {"branding": asdict(result.view), "warnings": list(result.warnings)}


def _upload_too_large() -> ApiError:
    return ApiError(413, "UPLOAD_TOO_LARGE", "The file is larger than 1 MB. Pick a smaller image.")


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_IMAGE_UPLOAD_BYTES:
        raise _upload_too_large()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_IMAGE_UPLOAD_BYTES:
            raise _upload_too_large()
    return bytes(body)


def _file_part(content_type: str, body: bytes) -> tuple[bytes, str]:
    """The (content, mime type) of the ``file`` field of a multipart/form-data body."""
    match = _BOUNDARY.search(content_type)
    if not content_type.lower().startswith("multipart/form-data") or match is None:
        raise ApiError(400, "UPLOAD_NOT_MULTIPART", 'Send the image as a multipart form field "file".')
    delimiter = b"--" + (match.group(1) or match.group(2)).encode("latin-1")
    for chunk in body.split(delimiter)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        head, separator, data = chunk.partition(b"\r\n\r\n")
        if not separator:
            continue
        if data.endswith(b"\r\n"):
            data = data[:-2]
        params: dict[str, str] = {}
        mime = ""
        for line in head.decode("utf-8", errors="replace").split("\r\n"):
            key, _, value = line.partition(":")
            name = key.strip().lower()
            if name == "content-disposition":
                params = {m.group(1).lower(): m.group(2) for m in _PARAM.finditer(value)}
            elif name == "content-type":
                mime = value.strip()
        if params.get("name") != FILE_FIELD:
            continue
        if not mime or mime.lower() == "application/octet-stream":
            guessed, _encoding = mimetypes.guess_type(params.get("filename", ""))
            mime = guessed or mime
        return data, mime
    raise ApiError(400, "UPLOAD_MISSING_FILE", 'Send the image as a multipart form field "file".')


def _store_image(
    engine: Engine, technician: TechnicianPrincipal, which: str, data: bytes, mime: str
) -> dict[str, Any]:
    with firm_session(engine, technician.firm_id, None) as session:
        if which == "logo":
            set_logo(session, technician.firm_id, technician.technician_id, data, mime)
        else:
            set_icon(session, technician.firm_id, technician.technician_id, data, mime)
        return _branding_json(session, technician.firm_id)


def _clear_image(engine: Engine, technician: TechnicianPrincipal, which: str) -> dict[str, Any]:
    with firm_session(engine, technician.firm_id, None) as session:
        if which == "logo":
            clear_logo(session, technician.firm_id, technician.technician_id)
        else:
            clear_icon(session, technician.firm_id, technician.technician_id)
        return _branding_json(session, technician.firm_id)


async def _upload(request: Request, technician: TechnicianPrincipal, which: str) -> dict[str, Any]:
    body = await _read_body(request)
    data, mime = _file_part(request.headers.get("content-type", ""), body)
    return await run_in_threadpool(_store_image, _engine(request), technician, which, data, mime)


@router.post("/branding/logo")
async def technician_upload_logo(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """Store a PNG or SVG logo (multipart field ``file``); unsafe files answer BAD_LOGO."""
    return await _upload(request, technician, "logo")


@router.delete("/branding/logo")
def technician_clear_logo(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    return _clear_image(_engine(request), technician, "logo")


@router.post("/branding/icon")
async def technician_upload_icon(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """Store a 256x256 PNG or an ICO icon (multipart field ``file``); others answer BAD_ICON."""
    return await _upload(request, technician, "icon")


@router.delete("/branding/icon")
def technician_clear_icon(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    return _clear_image(_engine(request), technician, "icon")


# --------------------------------------------------------------------------- support sessions


@router.get("/support-sessions")
def technician_support_sessions(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """This technician's support sessions, newest first."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        views = technician_sessions(session, technician.firm_id, technician.technician_id)
        return {"sessions": [_json(v) for v in views]}


@router.post("/support-sessions")
def technician_request_support(
    body: SupportRequestBody, request: Request, technician: CurrentTechnician
) -> dict[str, Any]:
    """Ask a managing partner for a read-only support session."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        support = request_session(
            session, technician.firm_id, technician.technician_id, body.reason, body.minutes
        )
        return _json(session_view(session, support))


@router.get("/support-sessions/active")
def technician_active_support(request: Request, technician: CurrentTechnician) -> dict[str, Any] | None:
    """The approved, unexpired session of this technician, or null."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        now = datetime.now(UTC)
        support = active_session(session, technician.firm_id, technician.technician_id, now)
        return None if support is None else _json(session_view(session, support))


@router.post("/support-sessions/{session_id}/cancel")
def technician_cancel_support(
    session_id: UUID, request: Request, technician: CurrentTechnician
) -> dict[str, Any]:
    """Withdraw a waiting request (it becomes EXPIRED)."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        view = cancel_request(session, technician.firm_id, technician.technician_id, session_id)
        return _json(view)


# --------------------------------------------------------------------------- health


def _database(engine: Engine) -> dict[str, Any]:
    try:
        with engine.connect() as connection:
            version = connection.execute(text("SHOW server_version")).scalar_one()
            size = connection.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
    except SQLAlchemyError:
        return {"ok": False, "server_version": None, "size_bytes": None}
    return {"ok": True, "server_version": str(version), "size_bytes": int(size)}


def _migrations(engine: Engine) -> dict[str, Any]:
    current: str | None = None
    try:
        with engine.connect() as connection:
            found = connection.execute(text("SELECT version_num FROM alembic_version"))
            version = found.scalar_one_or_none()
        current = None if version is None else str(version)
    except SQLAlchemyError:
        current = None
    head: str | None = None
    try:
        found_head = ScriptDirectory.from_config(alembic_config()).get_current_head()
        head = None if found_head is None else str(found_head)
    except Exception:  # an unreadable migrations folder must not break the health page
        head = None
    return {"current": current, "head": head, "up_to_date": current is not None and current == head}


def _data_folder() -> Path:
    configured = os.environ.get(DATA_DIR_ENV)
    if configured and Path(configured).is_dir():
        return Path(configured)
    return Path.cwd()


def _disk() -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(_data_folder())
    except OSError:
        return {"free_bytes": None, "total_bytes": None}
    return {"free_bytes": int(usage.free), "total_bytes": int(usage.total)}


def _log_files() -> list[Path]:
    files: list[Path] = []
    for logger in (logging.getLogger(), logging.getLogger("aegis")):
        for handler in logger.handlers:
            if isinstance(handler, logging.FileHandler):
                path = Path(handler.baseFilename)
                if path not in files:
                    files.append(path)
    return files


def _recent_errors() -> list[str]:
    lines: deque[str] = deque(maxlen=RECENT_ERROR_LINES)
    for path in _log_files():
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if "ERROR" in line:
                        lines.append(line.rstrip("\r\n"))
        except OSError:
            continue
    return list(lines)


@router.get("/health")
def technician_health(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """Version, database, migrations, disk, uptime and the most recent logged errors."""
    engine = _engine(request)
    return {
        "version": __version__,
        "edition": app_settings(request).edition,
        "database": _database(engine),
        "migrations": _migrations(engine),
        "disk": _disk(),
        "uptime_seconds": int(time.monotonic() - _STARTED),
        "recent_errors": _recent_errors(),
    }


# --------------------------------------------------------------------------- firm setup


def _firm_json(session: Session, firm_id: UUID, edition: str) -> dict[str, Any]:
    firm = session.get(Firm, firm_id)
    if firm is None:
        raise NotFound("NOT_FOUND", "That firm does not exist.")
    letterhead = get_branding(session, firm_id).letterhead
    return {
        "name": firm.name,
        "address_lines": list(letterhead.get("address_lines") or []),
        "phone": letterhead.get("phone"),
        "timezone": firm.timezone,
        "edition": edition,
    }


def _clean_name(value: str) -> str:
    name = value.strip()
    if not name or len(name) > MAX_FIRM_NAME_LENGTH:
        raise AegisError(
            "INVALID_FIRM_NAME", f"The firm name must be 1 to {MAX_FIRM_NAME_LENGTH} characters."
        )
    return name


def _clean_timezone(value: str) -> str:
    zone = value.strip()
    message = f"{zone!r} is not a known time zone. Use an IANA name such as America/New_York."
    if not zone or len(zone) > MAX_TIMEZONE_LENGTH:
        raise AegisError("INVALID_TIMEZONE", message)
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise AegisError("INVALID_TIMEZONE", message) from None
    return zone


@router.get("/firm")
def technician_firm(request: Request, technician: CurrentTechnician) -> dict[str, Any]:
    """The firm's name, address lines, phone, time zone and edition."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        return _firm_json(session, technician.firm_id, app_settings(request).edition)


@router.put("/firm")
def technician_update_firm(
    body: FirmBody, request: Request, technician: CurrentTechnician
) -> dict[str, Any]:
    """Change the firm's name and time zone; address lines and phone go to the letterhead."""
    changes: dict[str, str] = {}
    if body.name is not None:
        changes["name"] = _clean_name(body.name)
    if body.timezone is not None:
        changes["timezone"] = _clean_timezone(body.timezone)
    firm_id = technician.firm_id
    with firm_session(_engine(request), firm_id, None) as session:
        firm = session.get(Firm, firm_id)
        if firm is None:
            raise NotFound("NOT_FOUND", "That firm does not exist.")
        if changes:
            with with_reason(session, "Technician firm setup change"):
                for name, value in changes.items():
                    setattr(firm, name, value)
                session.flush()
                record_activity(
                    session,
                    firm_id,
                    technician.technician_id,
                    "SETTINGS_CHANGE",
                    "Changed firm setup: " + ", ".join(sorted(changes)),
                )
        if body.address_lines is not None or body.phone is not None:
            row = session.get(FirmBranding, firm_id)
            letterhead: dict[str, Any] = dict(row.letterhead or {}) if row is not None else {}
            if body.address_lines is not None:
                letterhead["address_lines"] = list(body.address_lines)
            if body.phone is not None:
                letterhead["phone"] = body.phone.strip() or None
            update_branding(session, firm_id, technician.technician_id, letterhead=letterhead)
        return _firm_json(session, firm_id, app_settings(request).edition)


# --------------------------------------------------------------------------- activity


@router.get("/activity")
def technician_activity(
    request: Request,
    technician: CurrentTechnician,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """This firm's technician activity, newest first."""
    with firm_session(_engine(request), technician.firm_id, None) as session:
        views = activity_views(session, technician.firm_id, limit)
        return {"activity": [_json(v) for v in views]}
