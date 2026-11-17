"""JSON API for the calendar, calendar events and the sync log (see docs/api-deadlines.md).

A thin layer over ``aegis.deadlines.calendar_service.CalendarService``, which checks permissions
and ethical walls and raises ``AegisError`` (turned into ``{"code", "message"}`` JSON by the app).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from aegis.deadlines.calendar_service import CalendarService
from aegis.errors import AegisError
from aegis.web.routers.deadlines import _date, _obj
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")

MAX_RANGE_DAYS = 120


class CalendarEventBody(BaseModel):
    kind: str
    title: str
    starts_at: datetime
    ends_at: datetime | None = None
    all_day: bool = False
    location: str | None = None
    matter_id: UUID | None = None


class CalendarEventChanges(BaseModel):
    kind: str | None = None
    title: str | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    all_day: bool | None = None
    location: str | None = None
    matter_id: UUID | None = None


@router.get("/calendar")
def get_calendar(
    session: DbSession,
    user: CurrentUser,
    date_from: str | None = Query(None, alias="from"),
    date_to: str | None = Query(None, alias="to"),
    scope: str = "mine",
) -> dict[str, Any]:
    if scope not in ("mine", "all"):
        raise AegisError("INVALID_SCOPE", "The scope must be mine or all.")
    if date_from is None or date_to is None:
        raise AegisError("INVALID_RANGE", "Both from and to are required, written YYYY-MM-DD.")
    start, end = _date(date_from), _date(date_to)
    if (end - start).days > MAX_RANGE_DAYS:
        raise AegisError("RANGE_TOO_LONG", f"Ask for at most {MAX_RANGE_DAYS} days at a time.")
    found = CalendarService(session, user).calendar(start, end, mine=scope == "mine")
    return {
        "items": [_obj(item) for item in found.items],
        "firm_timezone": found.firm_timezone,
        "rules_label": found.rules_label,
    }


@router.post("/calendar-events")
def add_calendar_event(body: CalendarEventBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    created = CalendarService(session, user).add_calendar_event(
        body.matter_id,
        body.kind,
        body.title,
        body.starts_at,
        body.ends_at,
        body.all_day,
        body.location,
    )
    return _obj(created)


@router.patch("/calendar-events/{calendar_event_id}")
def update_calendar_event(
    calendar_event_id: UUID, body: CalendarEventChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    return _obj(CalendarService(session, user).update_calendar_event(calendar_event_id, **changes))


@router.delete("/calendar-events/{calendar_event_id}", status_code=204)
def delete_calendar_event(calendar_event_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    CalendarService(session, user).delete_calendar_event(calendar_event_id)
    return Response(status_code=204)


@router.get("/calendar/sync-log")
def get_sync_log(
    session: DbSession, user: CurrentUser, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    page = CalendarService(session, user).sync_log(limit=limit, offset=offset)
    return {"entries": [_obj(e) for e in page.entries], "total": page.total}
