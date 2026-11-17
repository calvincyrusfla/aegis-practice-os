"""JSON API for filing emails to matters (see docs/api-filing-settlements.md).

A thin layer over ``aegis.email_filing.service.EmailFiling``. The service checks the ``record_time``
permission and ethical walls and raises ``AegisError``, which the app's error handlers turn into
``{"code", "message"}`` JSON. Uploads are ``multipart/form-data`` with one ``.eml`` file.
"""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from aegis.email_filing.parse import ParsedEmail
from aegis.email_filing.service import EmailFiling, FiledEmailView
from aegis.errors import AegisError
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.web.session import ApiError, CurrentUser, DbSession

router = APIRouter(prefix="/api")

MAX_FILE_BYTES = 10 * 1024 * 1024
# The form around the file (boundaries, headers, the matter id) may add a little.
MAX_BODY_BYTES = MAX_FILE_BYTES + 64 * 1024
BODY_PREVIEW_CHARS = 2000

_BOUNDARY = re.compile(r'boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_PARAM = re.compile(r'(?:^|;)\s*(name|filename)="([^"]*)"', re.IGNORECASE)

Fields = dict[str, tuple[str, bytes]]


def _too_large() -> ApiError:
    return ApiError(
        413, "FILE_TOO_LARGE", "That file is larger than 10 MB. Upload an .eml file under 10 MB."
    )


def _instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise _too_large()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise _too_large()
    return bytes(body)


def _fields(content_type: str, body: bytes) -> Fields:
    """The (file name, content) of each part of a multipart/form-data body, by field name."""
    match = _BOUNDARY.search(content_type)
    if not content_type.lower().startswith("multipart/form-data") or match is None:
        raise ApiError(
            400,
            "UPLOAD_NOT_MULTIPART",
            "Send the email as a multipart form with the .eml in a field named file.",
        )
    delimiter = b"--" + (match.group(1) or match.group(2)).encode("latin-1")
    found: Fields = {}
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
        for line in head.decode("utf-8", errors="replace").split("\r\n"):
            key, _, value = line.partition(":")
            if key.strip().lower() == "content-disposition":
                params = {m.group(1).lower(): m.group(2) for m in _PARAM.finditer(value)}
        if "name" in params:
            found[params["name"]] = (params.get("filename", ""), data)
    return found


async def _upload(request: Request, _user: CurrentUser) -> Fields:
    return _fields(request.headers.get("content-type", ""), await _read_body(request))


Upload = Annotated[Fields, Depends(_upload)]


def _file(fields: Fields) -> bytes:
    if "file" not in fields:
        raise ApiError(400, "NO_FILE", "Choose an .eml file to upload in the field named file.")
    data = fields["file"][1]
    if len(data) > MAX_FILE_BYTES:
        raise _too_large()
    return data


def _matter_id(fields: Fields) -> UUID:
    raw = fields.get("matter_id", ("", b""))[1].decode("utf-8", errors="replace").strip()
    if not raw:
        raise AegisError("MATTER_REQUIRED", "Choose the matter to file the email to.")
    try:
        return UUID(raw)
    except ValueError:
        raise AegisError("MATTER_REQUIRED", "matter_id must be a matter id.") from None


def _email_preview(parsed: ParsedEmail) -> dict[str, Any]:
    return {
        "subject": parsed.subject,
        "from": parsed.from_address,
        "from_name": parsed.from_name or None,
        "to": list(parsed.to_addresses),
        "cc": list(parsed.cc_addresses),
        "sent_at": _instant(parsed.sent_at),
        "word_count": parsed.word_count,
        "attachments": [{"name": n, "size": s, "content_type": c} for n, s, c in parsed.attachments],
        "body_preview": parsed.body_text[:BODY_PREVIEW_CHARS],
    }


def _filed(view: FiledEmailView, with_body: bool) -> dict[str, Any]:
    raw = asdict(view)
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "body_text" and not with_body:
            continue
        if isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, datetime):
            value = _instant(value)
        elif isinstance(value, tuple):
            value = list(value)
        out[key] = value
    return out


# --- routes ---


@router.post("/email-filing/preview")
def preview_email(fields: Upload, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    parsed, matches = EmailFiling(session, user).preview(_file(fields))
    names: dict[UUID, tuple[str, str, str]] = {}
    if matches:
        rows = (
            session.execute(
                select(
                    Matter.matter_id,
                    Matter.matter_number,
                    Matter.title,
                    Client.display_name,
                    Client.legal_name,
                )
                .join(Client, Client.client_id == Matter.client_id)
                .where(Matter.matter_id.in_([m.matter_id for m in matches]))
            )
            .tuples()
            .all()
        )
        names = {mid: (number, title, display or legal) for mid, number, title, display, legal in rows}
    return {
        "email": _email_preview(parsed),
        "matches": [
            {
                "matter_id": str(m.matter_id),
                "matter_number": names[m.matter_id][0],
                "matter_title": names[m.matter_id][1],
                "client_name": names[m.matter_id][2],
                "score": m.score,
                "reason": m.reason,
            }
            for m in matches
            if m.matter_id in names
        ],
    }


@router.post("/email-filing")
def file_email(fields: Upload, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _filed(EmailFiling(session, user).file(_matter_id(fields), _file(fields)), True)


@router.get("/matters/{matter_id}/emails")
def list_emails(matter_id: UUID, session: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return [_filed(v, False) for v in EmailFiling(session, user).list_for_matter(matter_id)]


@router.get("/emails/{email_id}")
def get_email(email_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _filed(EmailFiling(session, user).get(email_id), True)
