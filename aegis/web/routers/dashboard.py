"""JSON API for the firm dashboard (see docs/api-dashboard.md).

A thin layer over ``aegis.dashboard.service.DashboardService``, which decides which tiles the
signed-in user may see and applies the ethical walls.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter

from aegis.dashboard.service import DashboardService
from aegis.errors import AegisError
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")


def _as_of(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise AegisError("INVALID_DATE", "Dates are written YYYY-MM-DD, for example 2026-12-14.") from None


@router.get("/dashboard")
def dashboard(session: DbSession, user: CurrentUser, as_of: str | None = None) -> dict[str, Any]:
    return DashboardService(session, user).dashboard(_as_of(as_of))
