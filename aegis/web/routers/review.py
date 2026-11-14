"""Time Review inbox API: GET /api/review and the accept, merge and dismiss decisions."""

from __future__ import annotations

from datetime import UTC, date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from aegis.time.review import DraftView, ReviewService, SignalView
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/review")


class AcceptBody(BaseModel):
    matter_id: UUID | None = None
    narrative: str | None = None
    minutes: int | None = None
    task_code: str | None = None
    activity_code: str | None = None


class MergeBody(BaseModel):
    signal_ids: list[UUID]
    matter_id: UUID | None = None
    narrative: str
    task_code: str | None = None
    activity_code: str | None = None


def _service(session: Session, user: CurrentUser) -> ReviewService:
    return ReviewService(session, user)


def _opt(value: UUID | None) -> str | None:
    return None if value is None else str(value)


def signal_json(view: SignalView) -> dict[str, Any]:
    return {
        "signal_id": str(view.signal_id),
        "source": view.source,
        "occurred_at": view.occurred_at.astimezone(UTC).isoformat(),
        "measured_minutes": view.measured_minutes,
        "title": view.title,
        "detail": view.detail,
        "matter_id": _opt(view.matter_id),
        "matter_number": view.matter_number,
        "matter_title": view.matter_title,
        "client_name": view.client_name,
        "suggested_narrative": view.suggested_narrative,
        "suggested_task_code": view.suggested_task_code,
        "suggested_activity_code": view.suggested_activity_code,
        "status": view.status,
    }


def draft_json(view: DraftView) -> dict[str, Any]:
    return {
        "entry_id": str(view.entry_id),
        "matter_id": str(view.matter_id),
        "matter_number": view.matter_number,
        "matter_title": view.matter_title,
        "client_name": view.client_name,
        "actual_minutes": view.actual_minutes,
        "billable_minutes": view.billable_minutes,
        "narrative": view.narrative,
        "task_code": view.task_code,
        "activity_code": view.activity_code,
        "flag_count": view.flag_count,
        "block_count": view.block_count,
    }


@router.get("")
def review_day(
    user: CurrentUser, session: DbSession, on: Annotated[date | None, Query(alias="date")] = None
) -> dict[str, Any]:
    service = _service(session, user)
    result = service.day(on if on is not None else service.today())
    return {
        "date": result.date.isoformat(),
        "released_minutes": result.released_minutes,
        "draft_minutes": result.draft_minutes,
        "target_minutes": result.target_minutes,
        "suggestions": [signal_json(s) for s in result.suggestions],
        "drafts": [draft_json(d) for d in result.drafts],
    }


@router.post("/suggestions/merge")
def merge_suggestions(body: MergeBody, user: CurrentUser, session: DbSession) -> dict[str, str]:
    entry_id = _service(session, user).merge(
        body.signal_ids, body.matter_id, body.narrative, body.task_code, body.activity_code
    )
    return {"entry_id": str(entry_id)}


@router.post("/suggestions/{signal_id}/accept")
def accept_suggestion(
    signal_id: UUID, body: AcceptBody, user: CurrentUser, session: DbSession
) -> dict[str, str]:
    entry_id = _service(session, user).accept(
        signal_id, body.matter_id, body.narrative, body.minutes, body.task_code, body.activity_code
    )
    return {"entry_id": str(entry_id)}


@router.post("/suggestions/{signal_id}/dismiss", status_code=204)
def dismiss_suggestion(signal_id: UUID, user: CurrentUser, session: DbSession) -> Response:
    _service(session, user).dismiss(signal_id)
    return Response(status_code=204)
