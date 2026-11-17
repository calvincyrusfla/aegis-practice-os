"""Per-firm branding: reading it, changing it (technician only) and the letterhead the PDFs use.

``get_branding`` answers with the defaults when a firm has no ``firm_branding`` row. Changes are written
by the technician through ``update_branding``, ``set_logo``/``clear_logo`` and ``set_icon``/``clear_icon``;
each writes one ``SETTINGS_CHANGE`` row to the technician activity log naming the fields it changed.
"""

from __future__ import annotations

import hashlib
import struct
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.branding.theme import (
    DEFAULT_ACCENT,
    DEFAULT_PRIMARY,
    check_logo,
    check_pair,
    parse_hex,
)
from aegis.errors import AegisError, NotFound
from aegis.models.platform import Firm
from aegis.models.technician import FirmBranding, TechnicianActivity

DEFAULT_APP_NAME = "Aegis"
LIMITS = {"app_name": 40, "short_name": 16, "portal_name": 60, "email_sender_name": 60}
LETTERHEAD_LINE_MAX = 120
LETTERHEAD_TEXT_KEYS = ("firm_name", "phone", "email", "website")
MAX_ICON_BYTES = 512 * 1024
ICON_PNG_SIDE = 256
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ICO_HEADER = b"\x00\x00\x01\x00"
ICON_MIMES = ("image/png", "image/x-icon", "image/vnd.microsoft.icon")
SCALAR_FIELDS = (
    "app_name",
    "short_name",
    "primary_color",
    "accent_color",
    "portal_name",
    "email_sender_name",
    "hide_powered_by",
)


@dataclass(frozen=True)
class BrandingView:
    app_name: str
    short_name: str
    primary_color: str
    accent_color: str
    has_logo: bool
    has_icon: bool
    letterhead: dict[str, Any]
    portal_name: str
    email_sender_name: str
    show_powered_by: bool
    version: str


@dataclass(frozen=True)
class BrandingResult:
    view: BrandingView
    warnings: list[str] = field(default_factory=list)


def _firm_name(session: Session, firm_id: uuid.UUID) -> str:
    name = session.execute(select(Firm.name).where(Firm.firm_id == firm_id)).scalar_one_or_none()
    if name is None:
        raise NotFound("NOT_FOUND", "That firm does not exist.")
    return str(name)


def _letterhead(firm_name: str, stored: dict[str, Any] | None) -> dict[str, Any]:
    stored = stored or {}
    lines = stored.get("address_lines")
    return {
        "firm_name": stored.get("firm_name") or firm_name,
        "address_lines": [str(x) for x in lines] if isinstance(lines, list) else [],
        "phone": stored.get("phone"),
        "email": stored.get("email"),
        "website": stored.get("website"),
    }


def _version(row: FirmBranding | None, view_values: tuple[object, ...]) -> str:
    digest = hashlib.sha256(repr(view_values).encode("utf-8"))
    if row is not None:
        digest.update(hashlib.sha256(row.logo or b"").digest())
        digest.update(hashlib.sha256(row.icon or b"").digest())
    return digest.hexdigest()[:16]


def _view(firm_name: str, row: FirmBranding | None) -> BrandingView:
    primary = (row.primary_color if row else None) or DEFAULT_PRIMARY
    accent = (row.accent_color if row else None) or DEFAULT_ACCENT
    app_name = (row.app_name if row else None) or DEFAULT_APP_NAME
    short_name = (row.short_name if row else None) or app_name[: LIMITS["short_name"]]
    letterhead = _letterhead(firm_name, row.letterhead if row else None)
    portal_name = (row.portal_name if row else None) or f"{firm_name} Client Portal"
    sender = (row.email_sender_name if row else None) or firm_name
    hidden = bool(row.hide_powered_by) if row else False
    values = (app_name, short_name, primary, accent, sorted(letterhead.items(), key=str), portal_name)
    return BrandingView(
        app_name=app_name,
        short_name=short_name,
        primary_color=primary.upper(),
        accent_color=accent.upper(),
        has_logo=bool(row and row.logo),
        has_icon=bool(row and row.icon),
        letterhead=letterhead,
        portal_name=portal_name,
        email_sender_name=sender,
        show_powered_by=not hidden,
        version=_version(row, (*values, sender, hidden)),
    )


def get_branding(session: Session, firm_id: uuid.UUID) -> BrandingView:
    """The firm's branding, with the Aegis defaults for anything not set."""
    return _view(_firm_name(session, firm_id), session.get(FirmBranding, firm_id))


def letterhead_for(session: Session, firm_id: uuid.UUID) -> dict[str, Any]:
    """The letterhead lines every PDF of the firm uses."""
    return get_branding(session, firm_id).letterhead


def _text(name: str, value: object, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AegisError("BAD_BRANDING", f"{name} cannot be empty.")
    cleaned = value.strip()
    if len(cleaned) > limit:
        raise AegisError(
            "BAD_BRANDING", f"{name} can be at most {limit} characters; this has {len(cleaned)}."
        )
    return cleaned


def _clean_letterhead(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AegisError("BAD_BRANDING", "The letterhead must be an object of lines.")
    allowed = {*LETTERHEAD_TEXT_KEYS, "address_lines"}
    unknown = sorted(str(k) for k in value if k not in allowed)
    if unknown:
        raise AegisError("BAD_BRANDING", f"Unknown letterhead lines: {', '.join(unknown)}.")
    clean: dict[str, Any] = {}
    for key in LETTERHEAD_TEXT_KEYS:
        raw = value.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if key == "firm_name" and key in value:
                raise AegisError("BAD_BRANDING", "The letterhead needs a firm name.")
            continue
        clean[key] = _text(f"Letterhead {key}", raw, LETTERHEAD_LINE_MAX)
    lines = value.get("address_lines") or []
    if not isinstance(lines, list):
        raise AegisError("BAD_BRANDING", "address_lines must be a list of lines.")
    clean["address_lines"] = [
        _text("Each address line", line, LETTERHEAD_LINE_MAX) for line in lines if str(line).strip()
    ]
    return clean


def _record(
    session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID | None, names: list[str]
) -> None:
    detail = (
        "Branding applied by the installer"
        if technician_id is None
        else "Changed branding: " + ", ".join(names)
    )
    session.add(
        TechnicianActivity(
            firm_id=firm_id, technician_id=technician_id, kind="SETTINGS_CHANGE", detail=detail
        )
    )
    session.flush()


def _row(session: Session, firm_id: uuid.UUID) -> FirmBranding:
    row = session.get(FirmBranding, firm_id)
    if row is None:
        row = FirmBranding(firm_id=firm_id, app_name=DEFAULT_APP_NAME, letterhead={}, hide_powered_by=False)
        session.add(row)
    return row


def update_branding(
    session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID | None, **fields: Any
) -> BrandingResult:
    """Save the given fields. Errors raise ``BAD_BRANDING``/``BAD_COLOR``; contrast problems are warnings.

    ``technician_id`` None means the installer applies it (``updated_by_technician`` stays NULL).
    """
    allowed = {*SCALAR_FIELDS, "letterhead"}
    unknown = sorted(set(fields) - allowed)
    if unknown:
        raise AegisError("BAD_BRANDING", f"Unknown branding fields: {', '.join(unknown)}.")
    if not fields:
        return BrandingResult(get_branding(session, firm_id))
    firm_name = _firm_name(session, firm_id)
    clean: dict[str, Any] = {}
    for name, value in fields.items():
        if name in LIMITS:
            if value is None and name != "app_name":
                clean[name] = None
            else:
                clean[name] = _text(name, value, LIMITS[name])
        elif name in ("primary_color", "accent_color"):
            if value is None:
                clean[name] = None
            else:
                parse_hex(value)
                clean[name] = value.upper()
        elif name == "hide_powered_by":
            if not isinstance(value, bool):
                raise AegisError("BAD_BRANDING", "hide_powered_by must be true or false.")
            clean[name] = value
        else:
            clean[name] = _clean_letterhead(value)
    row = _row(session, firm_id)
    with with_reason(session, "Technician branding change"):
        for name, value in clean.items():
            setattr(row, name, value)
        row.updated_by_technician = technician_id
        session.flush()
        _record(session, firm_id, technician_id, sorted(clean))
    session.refresh(row)
    view = _view(firm_name, row)
    return BrandingResult(view, check_pair(view.primary_color, view.accent_color))


def set_logo(
    session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID | None, data: bytes, mime: str
) -> None:
    """Store a PNG or SVG logo after ``check_logo`` accepts it; unsafe files raise ``BAD_LOGO``."""
    kind, _width, _height = check_logo(data, mime)
    _store_image(session, firm_id, technician_id, "logo", data, kind)


def clear_logo(session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID) -> None:
    _store_image(session, firm_id, technician_id, "logo", None, None)


def _check_icon(data: bytes, mime: str) -> str:
    kind = (mime or "").split(";", 1)[0].strip().lower()
    if kind not in ICON_MIMES or not data or len(data) > MAX_ICON_BYTES:
        raise AegisError("BAD_ICON", "The icon must be a PNG or ICO file of at most 512 KB.")
    if kind == "image/png":
        if len(data) < 24 or not data.startswith(PNG_SIGNATURE):
            raise AegisError("BAD_ICON", "The file is not a PNG image.")
        width, height = struct.unpack(">II", data[16:24])
        if (width, height) != (ICON_PNG_SIDE, ICON_PNG_SIDE):
            raise AegisError("BAD_ICON", "A PNG icon must be 256x256 pixels.")
    elif not data.startswith(ICO_HEADER):
        raise AegisError("BAD_ICON", "The file is not an ICO image.")
    return kind


def set_icon(
    session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID | None, data: bytes, mime: str
) -> None:
    _store_image(session, firm_id, technician_id, "icon", data, _check_icon(data, mime))


def clear_icon(session: Session, firm_id: uuid.UUID, technician_id: uuid.UUID) -> None:
    _store_image(session, firm_id, technician_id, "icon", None, None)


def _store_image(
    session: Session,
    firm_id: uuid.UUID,
    technician_id: uuid.UUID | None,
    which: str,
    data: bytes | None,
    mime: str | None,
) -> None:
    _firm_name(session, firm_id)
    row = _row(session, firm_id)
    with with_reason(session, "Technician branding change"):
        setattr(row, which, data)
        setattr(row, f"{which}_mime", mime)
        row.updated_by_technician = technician_id
        session.flush()
        _record(session, firm_id, technician_id, [which])


def stored_image(session: Session, firm_id: uuid.UUID, which: str) -> tuple[bytes, str] | None:
    """The stored ``logo`` or ``icon`` bytes with their mime type, or None."""
    row = session.get(FirmBranding, firm_id)
    if row is None:
        return None
    data, mime = (row.logo, row.logo_mime) if which == "logo" else (row.icon, row.icon_mime)
    return (bytes(data), mime) if data and mime else None
