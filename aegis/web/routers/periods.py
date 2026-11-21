"""JSON API for accounting periods under /api/periods (see docs/api-trust-recon.md).

Locking and unlocking go through ``aegis.periods``, which checks ``lock_periods`` and the reason;
locking a month whose trust accounts are not reconciled and signed off is refused with
``TRUST_NOT_RECONCILED``.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis import periods
from aegis.core.firm_time import firm_today
from aegis.models.platform import AccountingPeriod, User
from aegis.web.session import CurrentUser, DbSession, app_settings

router = APIRouter(prefix="/api/periods")

MonthPath = Annotated[int, Path(ge=1, le=12)]
YearPath = Annotated[int, Path(ge=1900, le=9999)]


class ReasonIn(BaseModel):
    reason: str


def _period_json(
    year: int, month: int, row: AccountingPeriod | None, names: dict[UUID, str]
) -> dict[str, Any]:
    start, end = periods.period_bounds(year, month)
    locked_at = row.locked_at if row is not None else None
    locked_by = row.locked_by if row is not None else None
    return {
        "year": year,
        "month": month,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "locked": locked_at is not None,
        "locked_at": locked_at.isoformat() if locked_at is not None else None,
        "locked_by_name": names.get(locked_by) if locked_by is not None else None,
    }


def _names(session: Session, user_ids: set[UUID | None]) -> dict[UUID, str]:
    ids = [u for u in user_ids if u is not None]
    if not ids:
        return {}
    rows = session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(ids))).tuples().all()
    return dict(rows)


@router.get("")
def list_periods(session: DbSession, user: CurrentUser, year: int | None = None) -> list[dict[str, Any]]:
    chosen = year if year is not None else firm_today(session, user.firm_id).year
    rows = {
        row.period_start.month: row
        for row in session.scalars(
            select(AccountingPeriod).where(
                AccountingPeriod.firm_id == user.firm_id,
                AccountingPeriod.period_start >= date(chosen, 1, 1),
                AccountingPeriod.period_start <= date(chosen, 12, 31),
            )
        )
    }
    names = _names(session, {row.locked_by for row in rows.values()})
    return [_period_json(chosen, month, rows.get(month), names) for month in range(1, 13)]


@router.post("/{year}/{month}/lock")
def lock(
    year: YearPath, month: MonthPath, body: ReasonIn, request: Request, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    row = periods.lock_period(
        session, user.user_id, year, month, body.reason, app_settings(request).is_demo
    )
    return _period_json(year, month, row, _names(session, {row.locked_by}))


@router.post("/{year}/{month}/unlock")
def unlock(
    year: YearPath, month: MonthPath, body: ReasonIn, request: Request, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    row = periods.unlock_period(
        session, user.user_id, year, month, body.reason, app_settings(request).is_demo
    )
    return _period_json(year, month, row, _names(session, {row.locked_by}))
