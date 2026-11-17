"""Staff JSON API for support sessions and the technician activity log (docs/api-support-sessions.md).

A thin layer over ``aegis.technician.support.SupportAdmin``. The service checks the role and raises
``AegisError``, which the app's error handlers turn into ``{"code", "message"}`` JSON.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from aegis.technician.support import ActivityView, SessionView, SupportAdmin
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")


class NoteBody(BaseModel):
    note: str | None = None


class DenyBody(BaseModel):
    note: str


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value


def _session(view: SessionView) -> dict[str, Any]:
    result: dict[str, Any] = _plain(asdict(view))
    return result


def _activity(view: ActivityView) -> dict[str, Any]:
    result: dict[str, Any] = _plain(asdict(view))
    return result


@router.get("/support-sessions")
def list_support_sessions(
    session: DbSession, user: CurrentUser, status: str | None = None
) -> list[dict[str, Any]]:
    return [_session(v) for v in SupportAdmin(session, user).list(status)]


@router.post("/support-sessions/{session_id}/approve")
def approve_support_session(
    session_id: UUID, session: DbSession, user: CurrentUser, body: NoteBody | None = None
) -> dict[str, Any]:
    note = None if body is None else body.note
    return _session(SupportAdmin(session, user).approve(session_id, note))


@router.post("/support-sessions/{session_id}/deny")
def deny_support_session(
    session_id: UUID, body: DenyBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _session(SupportAdmin(session, user).deny(session_id, body.note))


@router.post("/support-sessions/{session_id}/end")
def end_support_session(session_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _session(SupportAdmin(session, user).end(session_id))


@router.get("/technician-activity")
def technician_activity(
    session: DbSession, user: CurrentUser, kind: str | None = None, limit: int = 200
) -> list[dict[str, Any]]:
    return [_activity(v) for v in SupportAdmin(session, user).activity(limit, kind)]
