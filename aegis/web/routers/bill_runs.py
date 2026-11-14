"""JSON API for bill runs and pre-bills under /api/billing (see docs/api-bill-runs.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from aegis.billing.runs import BillRunService, writedown_reasons
from aegis.config import Settings
from aegis.web.session import CurrentUser, DbSession, app_settings

router = APIRouter(prefix="/api/billing")

AppSettings = Annotated[Settings, Depends(app_settings)]


class NewRun(BaseModel):
    cut_off: date
    period_start: date | None = None
    name: str | None = None
    matter_ids: list[UUID] | None = None


class StateChange(BaseModel):
    state: str


class Writedown(BaseModel):
    amount: Decimal
    reason: str | None = None
    note: str | None = None


class DescriptionChange(BaseModel):
    description: str


def _service(session: DbSession, user: CurrentUser, settings: Settings) -> BillRunService:
    return BillRunService(session, user, settings.is_demo)


@router.get("/runs")
def list_runs(session: DbSession, user: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    return {"runs": _service(session, user, settings).list_runs()}


@router.post("/runs")
def open_run(body: NewRun, session: DbSession, user: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    return _service(session, user, settings).open_run(
        body.cut_off, body.period_start, body.name, body.matter_ids
    )


@router.get("/runs/{run_id}")
def get_run(run_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    return _service(session, user, settings).run_detail(run_id)


@router.post("/runs/{run_id}/close")
def close_run(run_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings) -> dict[str, Any]:
    return _service(session, user, settings).close_run(run_id)


@router.get("/prebills/{prebill_id}")
def get_prebill(
    prebill_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings
) -> dict[str, Any]:
    return _service(session, user, settings).prebill_detail(prebill_id)


@router.post("/prebills/{prebill_id}/state")
def set_state(
    prebill_id: UUID, body: StateChange, session: DbSession, user: CurrentUser, settings: AppSettings
) -> dict[str, Any]:
    return _service(session, user, settings).set_state(prebill_id, body.state)


@router.post("/prebills/{prebill_id}/lines/{line_id}/writedown")
def writedown(
    prebill_id: UUID,
    line_id: UUID,
    body: Writedown,
    session: DbSession,
    user: CurrentUser,
    settings: AppSettings,
) -> dict[str, Any]:
    return _service(session, user, settings).writedown(
        prebill_id, line_id, body.amount, body.reason, body.note
    )


@router.post("/prebills/{prebill_id}/lines/{line_id}/exclude")
def exclude_line(
    prebill_id: UUID, line_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings
) -> dict[str, Any]:
    return _service(session, user, settings).exclude_line(prebill_id, line_id)


@router.post("/prebills/{prebill_id}/lines/{line_id}/include")
def include_line(
    prebill_id: UUID, line_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings
) -> dict[str, Any]:
    return _service(session, user, settings).include_line(prebill_id, line_id)


@router.patch("/prebills/{prebill_id}/lines/{line_id}")
def edit_line(
    prebill_id: UUID,
    line_id: UUID,
    body: DescriptionChange,
    session: DbSession,
    user: CurrentUser,
    settings: AppSettings,
) -> dict[str, Any]:
    return _service(session, user, settings).edit_description(prebill_id, line_id, body.description)


@router.post("/prebills/{prebill_id}/rebuild")
def rebuild(
    prebill_id: UUID, session: DbSession, user: CurrentUser, settings: AppSettings
) -> dict[str, Any]:
    return _service(session, user, settings).rebuild(prebill_id)


@router.get("/writedown-reasons")
def get_writedown_reasons(_user: CurrentUser) -> dict[str, Any]:
    return {"reasons": writedown_reasons()}
