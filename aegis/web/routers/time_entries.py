"""JSON API for time entries under /api/time (see docs/api.md)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field

from aegis.time.entries import TimeEntryService, totals_for
from aegis.time.pricing import flag_json
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/time")


class NewEntry(BaseModel):
    matter_id: UUID
    entry_date: date
    actual_minutes: int = Field(ge=0)
    narrative: str
    task_code: str | None = None
    activity_code: str | None = None
    is_billable: bool = True
    is_travel: bool = False


class EntryChanges(BaseModel):
    matter_id: UUID | None = None
    entry_date: date | None = None
    actual_minutes: int | None = Field(default=None, ge=0)
    narrative: str | None = None
    task_code: str | None = None
    activity_code: str | None = None
    is_billable: bool | None = None
    is_travel: bool | None = None


class ReleaseRequest(BaseModel):
    entry_ids: list[UUID]
    overrides: dict[UUID, dict[str, str]] = Field(default_factory=dict)


class ReleaseDayRequest(BaseModel):
    date: date


def _service(session: DbSession, user: CurrentUser) -> TimeEntryService:
    return TimeEntryService(session, user)


@router.get("/entries")
def list_entries(
    session: DbSession,
    user: CurrentUser,
    from_date: Annotated[date, Query(alias="from")],
    to_date: Annotated[date, Query(alias="to")],
    timekeeper_id: UUID | None = None,
) -> dict[str, Any]:
    entries = _service(session, user).list_entries(from_date, to_date, timekeeper_id)
    return {"entries": entries, "totals": totals_for(entries)}


@router.post("/entries")
def create_entry(body: NewEntry, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _service(session, user).create_draft(**body.model_dump())


@router.patch("/entries/{entry_id}")
def update_entry(
    entry_id: UUID, body: EntryChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    return _service(session, user).update_draft(entry_id, changes)


@router.delete("/entries/{entry_id}", status_code=204)
def delete_entry(entry_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    _service(session, user).delete_draft(entry_id)
    return Response(status_code=204)


@router.post("/entries/{entry_id}/check")
def check_entry(entry_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    priced = _service(session, user).check(entry_id)
    return {
        "flags": [flag_json(f) for f in priced.flags],
        "can_release": priced.can_release,
        "rate": f"{priced.rate:.4f}",
        "amount": f"{priced.amount:.2f}",
        "rate_source": priced.rate_source,
        "billable_minutes": priced.billable_minutes,
    }


@router.post("/release")
def release(body: ReleaseRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    released, blocked = _service(session, user).release(body.entry_ids, body.overrides)
    return {"released": released, "blocked": blocked}


@router.post("/release-day")
def release_day(body: ReleaseDayRequest, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    released, blocked = _service(session, user).release_day(body.date)
    return {"released": released, "blocked": blocked}


@router.get("/matters")
def matters(
    session: DbSession, user: CurrentUser, q: str = "", limit: Annotated[int, Query(ge=1, le=200)] = 20
) -> dict[str, Any]:
    return {"matters": _service(session, user).matter_search(q, limit)}
