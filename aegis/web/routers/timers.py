"""Timer API: start, pause, resume, switch, edit, stop into a draft entry and discard."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel

from aegis.time.timers import UNSET, TimerService
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/timers")


class StartBody(BaseModel):
    matter_id: UUID | None = None
    narrative: str | None = None


class UpdateBody(BaseModel):
    matter_id: UUID | None = None
    narrative: str | None = None


class StopBody(BaseModel):
    entry_date: date | None = None


@router.get("/current")
def current_timer(user: CurrentUser, session: DbSession) -> dict[str, Any]:
    service = TimerService(session, user)
    timer = service.current()
    return {"timer": None if timer is None else service.to_json(timer)}


@router.get("/")
@router.get("", include_in_schema=False)
def list_timers(user: CurrentUser, session: DbSession) -> dict[str, Any]:
    service = TimerService(session, user)
    now = service.now()
    return {"timers": [service.to_json(t, now) for t in service.list_open()]}


@router.post("/start")
def start_timer(user: CurrentUser, session: DbSession, body: StartBody | None = None) -> dict[str, Any]:
    body = body if body is not None else StartBody()
    service = TimerService(session, user)
    return service.to_json(service.start(body.matter_id, body.narrative))


@router.post("/{timer_id}/pause")
def pause_timer(timer_id: UUID, user: CurrentUser, session: DbSession) -> dict[str, Any]:
    service = TimerService(session, user)
    return service.to_json(service.pause(timer_id))


@router.post("/{timer_id}/resume")
def resume_timer(timer_id: UUID, user: CurrentUser, session: DbSession) -> dict[str, Any]:
    service = TimerService(session, user)
    return service.to_json(service.resume(timer_id))


@router.patch("/{timer_id}")
def update_timer(timer_id: UUID, body: UpdateBody, user: CurrentUser, session: DbSession) -> dict[str, Any]:
    service = TimerService(session, user)
    fields = body.model_fields_set
    timer = service.update(
        timer_id,
        matter_id=body.matter_id if "matter_id" in fields else UNSET,
        narrative=body.narrative if "narrative" in fields else UNSET,
    )
    return service.to_json(timer)


@router.post("/{timer_id}/stop")
def stop_timer(
    timer_id: UUID, user: CurrentUser, session: DbSession, body: StopBody | None = None
) -> dict[str, Any]:
    service = TimerService(session, user)
    timer, entry_id = service.stop(timer_id, body.entry_date if body is not None else None)
    return {"timer": service.to_json(timer), "entry_id": str(entry_id)}


@router.delete("/{timer_id}", status_code=204)
def discard_timer(timer_id: UUID, user: CurrentUser, session: DbSession) -> Response:
    TimerService(session, user).discard(timer_id)
    return Response(status_code=204)
