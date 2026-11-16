"""JSON API for the accounting sync under /api/accounting (see docs/api-reports.md).

A thin layer over ``AccountingSyncService``, which checks ``view_firm_financials`` itself.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from aegis.accounting.sync import AccountingSyncService
from aegis.core.money import to_money
from aegis.models.platform import User
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/accounting")


class PostIn(BaseModel):
    target: str
    year: int
    month: int


def _money(value: Decimal | int | str) -> str:
    return f"{to_money(value):.2f}"


@router.get("/runs")
def runs(session: DbSession, user: CurrentUser, target: str | None = None) -> list[dict[str, Any]]:
    summaries = AccountingSyncService(session, user).list_runs(target or None)
    names: dict[Any, str] = {}
    ids = {s.created_by for s in summaries}
    if ids:
        names = dict(
            session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(ids))).tuples().all()
        )
    return [
        {
            "run_id": str(s.run_id),
            "target": s.target,
            "period_start": s.period_start.isoformat(),
            "period_end": s.period_end.isoformat(),
            "status": s.status,
            "total_debits": _money(s.total_debits),
            "total_credits": _money(s.total_credits),
            "posted_at": s.posted_at.isoformat() if s.posted_at is not None else None,
            "created_by_name": names.get(s.created_by, ""),
        }
        for s in summaries
    ]


@router.get("/preview")
def preview(session: DbSession, user: CurrentUser, target: str, year: int, month: int) -> dict[str, Any]:
    service = AccountingSyncService(session, user)
    journal = service.preview(target, year, month)
    chart = {account.code: account.name for account in service._chart()}
    return {
        "target": journal.target,
        "period_start": journal.period_start.isoformat(),
        "period_end": journal.period_end.isoformat(),
        "lines": [
            {
                "account_code": line.account_code,
                "account_name": chart.get(line.account_code, line.account_code),
                "dimension": line.dimension,
                "debit": _money(line.debit),
                "credit": _money(line.credit),
                "memo": line.memo,
            }
            for line in journal.lines
        ],
        "total_debits": _money(journal.total_debits),
        "total_credits": _money(journal.total_credits),
    }


@router.post("/post")
def post(body: PostIn, session: DbSession, user: CurrentUser) -> dict[str, str]:
    run_id = AccountingSyncService(session, user).post(body.target, body.year, body.month)
    return {"run_id": str(run_id)}


__all__ = ["router"]
