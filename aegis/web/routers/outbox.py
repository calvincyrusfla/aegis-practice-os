"""JSON API for the demo email outbox under /api/outbox (see docs/api-intake.md).

Needs ``manage_firm_settings`` or ``reset_demo``. Nothing here sends anything; it only shows what the
app would have emailed.
"""

from __future__ import annotations

import base64
import binascii
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from aegis.auth.permissions import Permission
from aegis.errors import NotFound, PermissionDenied
from aegis.models.intake import OutboxMessage
from aegis.models.platform import User
from aegis.web.session import CurrentUser, DbSession, SessionUser

router = APIRouter(prefix="/api/outbox")

PAGE_SIZE = 50


def _need(user: SessionUser) -> None:
    held = user.permissions
    if Permission.manage_firm_settings not in held and Permission.reset_demo not in held:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to view the outbox. Ask a managing partner to change your role.",
        )


def _json(message: OutboxMessage, creator: str | None, *, body: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "message_id": str(message.message_id),
        "kind": message.kind,
        "to": list(message.to_addresses or []),
        "cc": list(message.cc_addresses or []),
        "subject": message.subject,
        "created_at": message.created_at.isoformat(),
        "created_by_name": creator,
        "attachments": [
            {
                "index": index,
                "filename": item.get("filename"),
                "content_type": item.get("content_type"),
                "size": item.get("size"),
            }
            for index, item in enumerate(message.attachments or [])
        ],
    }
    if body:
        out["body"] = message.body
        out["related_kind"] = message.related_kind
        out["related_id"] = None if message.related_id is None else str(message.related_id)
    return out


def _find(session: DbSession, user: SessionUser, message_id: UUID) -> tuple[OutboxMessage, str | None]:
    row = session.execute(
        select(OutboxMessage, User.full_name)
        .join(User, User.user_id == OutboxMessage.created_by)
        .where(OutboxMessage.message_id == message_id, OutboxMessage.firm_id == user.firm_id)
    ).one_or_none()
    if row is None:
        raise NotFound("MESSAGE_NOT_FOUND", "That message does not exist. Reload and try again.")
    return row[0], row[1]


@router.get("")
def list_messages(
    session: DbSession,
    user: CurrentUser,
    kind: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> dict[str, Any]:
    _need(user)
    where = [OutboxMessage.firm_id == user.firm_id]
    if kind:
        where.append(OutboxMessage.kind == kind)
    total = session.execute(select(func.count()).select_from(OutboxMessage).where(*where)).scalar_one()
    rows = session.execute(
        select(OutboxMessage, User.full_name)
        .join(User, User.user_id == OutboxMessage.created_by)
        .where(*where)
        .order_by(OutboxMessage.created_at.desc(), OutboxMessage.message_id)
        .limit(PAGE_SIZE)
        .offset((page - 1) * PAGE_SIZE)
    ).all()
    return {"messages": [_json(row[0], row[1]) for row in rows], "total": int(total)}


@router.get("/{message_id}")
def get_message(message_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    _need(user)
    message, creator = _find(session, user, message_id)
    return _json(message, creator, body=True)


@router.get("/{message_id}/attachments/{index}")
def get_attachment(message_id: UUID, index: int, session: DbSession, user: CurrentUser) -> Response:
    _need(user)
    message, _ = _find(session, user, message_id)
    items = message.attachments or []
    if index < 0 or index >= len(items):
        raise NotFound("ATTACHMENT_NOT_FOUND", "That attachment does not exist.")
    item = items[index]
    try:
        data = base64.b64decode(item.get("content_base64", ""), validate=True)
    except (binascii.Error, ValueError):
        raise NotFound("ATTACHMENT_NOT_FOUND", "That attachment cannot be read.") from None
    filename = str(item.get("filename", "attachment")).replace('"', "")
    return Response(
        content=data,
        media_type=str(item.get("content_type") or "application/octet-stream"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
