"""JSON API for deadlines and trigger events (see docs/api-deadlines.md).

A thin layer over ``aegis.deadlines.service.DeadlineService`` (changes) and
``aegis.deadlines.queries.DeadlineQueries`` (reads). The services check permissions and ethical
walls and raise ``AegisError``, which the app's error handlers turn into ``{"code", "message"}``
JSON. The calendar routes live in their own module.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel

from aegis.deadlines.queries import DeadlineQueries
from aegis.deadlines.service import DeadlineService
from aegis.errors import AegisError
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")


class DeadlineBody(BaseModel):
    matter_id: UUID
    title: str
    due_date: str
    assigned_to: UUID | None = None


class DeadlineChanges(BaseModel):
    title: str | None = None
    due_date: str | None = None
    assigned_to: UUID | None = None
    override_reason: str | None = None


class VerifyBody(BaseModel):
    checked_due_date: str
    note: str | None = None


class CancelBody(BaseModel):
    reason: str


class EventBody(BaseModel):
    event_type: str
    court_code: str
    event_date: str
    subject: str | None = None
    assigned_to: UUID | None = None


class MoveBody(BaseModel):
    new_date: str
    plan_token: str


class PreviewBody(BaseModel):
    new_date: str


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise AegisError("INVALID_DATE", "Dates are written YYYY-MM-DD, for example 2026-12-14.") from None


def _optional_date(value: str | None) -> date | None:
    return None if value is None else _date(value)


def _plain(value: Any) -> Any:
    """JSON-ready: ids as strings, dates as YYYY-MM-DD, instants as ISO 8601 UTC."""
    if is_dataclass(value) and not isinstance(value, type):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _obj(value: object) -> dict[str, Any]:
    result: dict[str, Any] = _plain(value)
    return result


def _rule_catalog(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_set_code": raw["rule_set_code"],
        "rules_label": raw["rules_label"],
        "courts": [{"court_code": c["code"], "court_name": c["name"]} for c in raw["courts"]],
        "rules": [
            {
                "rule_code": r["rule_code"],
                "court_code": r["court_code"],
                "event_type": r["trigger"],
                "title": r["title"],
                "days": abs(r["offset_days"]),
                "day_type": r["counting"],
                "direction": "BEFORE" if r["offset_days"] < 0 else "AFTER",
                "description": r["citation"],
            }
            for r in raw["rules"]
        ],
    }


# --- rules ---


@router.get("/deadline-rules")
def deadline_rules(session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _rule_catalog(DeadlineService(session, user).rule_catalog())


# --- deadlines ---


@router.get("/deadlines")
def list_deadlines(
    session: DbSession,
    user: CurrentUser,
    matter_id: UUID | None = None,
    date_from: str | None = Query(None, alias="from"),
    date_to: str | None = Query(None, alias="to"),
    status: str | None = None,
    assigned_to: str | None = None,
    verification: str | None = None,
) -> list[dict[str, Any]]:
    assignee: UUID | None = None
    if assigned_to == "me":
        assignee = user.user_id
    elif assigned_to is not None:
        try:
            assignee = UUID(assigned_to)
        except ValueError:
            raise AegisError("INVALID_FILTER", "assigned_to must be me or a user id.") from None
    found = DeadlineQueries(session, user).list_deadlines(
        matter_id=matter_id,
        date_from=_optional_date(date_from),
        date_to=_optional_date(date_to),
        status=status,
        assigned_to=assignee,
        verification_status=verification,
    )
    return [_obj(d) for d in found]


@router.post("/deadlines")
def add_deadline(body: DeadlineBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    created = DeadlineService(session, user).add_manual(
        body.matter_id, body.title, _date(body.due_date), body.assigned_to
    )
    return _obj(created)


@router.get("/deadlines/{deadline_id}")
def get_deadline(deadline_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(DeadlineQueries(session, user).get_deadline(deadline_id))


@router.patch("/deadlines/{deadline_id}")
def edit_deadline(
    deadline_id: UUID, body: DeadlineChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    edited = DeadlineService(session, user).edit(
        deadline_id,
        title=body.title,
        due_date=_optional_date(body.due_date),
        assigned_to=body.assigned_to,
        override_reason=body.override_reason,
    )
    return _obj(edited)


@router.post("/deadlines/{deadline_id}/reset-to-rule")
def reset_deadline(deadline_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(DeadlineService(session, user).reset_to_rule(deadline_id))


@router.post("/deadlines/{deadline_id}/verify")
def verify_deadline(
    deadline_id: UUID, body: VerifyBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    verified = DeadlineService(session, user).verify(deadline_id, _date(body.checked_due_date), body.note)
    return _obj(verified)


@router.post("/deadlines/{deadline_id}/complete")
def complete_deadline(deadline_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(DeadlineService(session, user).complete(deadline_id))


@router.post("/deadlines/{deadline_id}/cancel")
def cancel_deadline(
    deadline_id: UUID, body: CancelBody, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    return _obj(DeadlineService(session, user).cancel(deadline_id, body.reason))


# --- trigger events ---


@router.get("/matters/{matter_id}/events")
def list_events(matter_id: UUID, session: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return [_obj(e) for e in DeadlineQueries(session, user).list_events(matter_id)]


@router.post("/matters/{matter_id}/events")
def add_event(matter_id: UUID, body: EventBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    event, deadlines = DeadlineService(session, user).add_event(
        matter_id,
        body.event_type,
        body.court_code,
        _date(body.event_date),
        body.subject,
        body.assigned_to,
    )
    return {"event": _obj(event), "deadlines": [_obj(d) for d in deadlines]}


@router.post("/matter-events/{event_id}/preview-move")
def preview_move(event_id: UUID, body: PreviewBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    preview = DeadlineService(session, user).preview_move(event_id, _date(body.new_date))
    return _obj(preview)


@router.post("/matter-events/{event_id}/move")
def move_event(event_id: UUID, body: MoveBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    applied = DeadlineService(session, user).move_event(event_id, _date(body.new_date), body.plan_token)
    return _obj(applied)
