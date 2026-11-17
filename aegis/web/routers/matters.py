"""JSON API for matters: the list, one matter, its time and its invoices (see docs/api-matters.md).

A thin layer over ``aegis.matters.queries.MatterQueries``, which checks ethical walls and who may see
money and raises ``AegisError``; the app's error handlers turn that into ``{"code", "message"}`` JSON.
The matter-scoped routes of other modules (``/events``, ``/emails``) have their own paths.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query

from aegis.errors import AegisError
from aegis.matters.queries import DEFAULT_LIMIT, MatterQueries
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api")


def _optional_date(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise AegisError("INVALID_DATE", "Dates are written YYYY-MM-DD, for example 2026-12-14.") from None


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


def _user_id(value: str, label: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise AegisError("INVALID_FILTER", f"{label} must be a valid id.") from None


@router.get("/matters")
def list_matters(
    session: DbSession,
    user: CurrentUser,
    q: str | None = None,
    status: str = "OPEN",
    practice_area: str | None = None,
    responsible: str | None = None,
    client_id: str | None = None,
    limit: Annotated[int, Query(ge=1)] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    attorney: UUID | None = None
    if responsible == "me":
        attorney = user.user_id
    elif responsible is not None:
        try:
            attorney = UUID(responsible)
        except ValueError:
            raise AegisError("INVALID_FILTER", "responsible must be me or a user id.") from None
    found = MatterQueries(session, user).list_matters(
        q=q,
        status=status,
        practice_area=practice_area,
        responsible=attorney,
        client_id=None if client_id is None else _user_id(client_id, "client_id"),
        limit=limit,
    )
    return _obj(found)


@router.get("/matters/{matter_id}")
def get_matter(matter_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(MatterQueries(session, user).get_matter(matter_id))


@router.get("/matters/{matter_id}/time")
def matter_time(
    matter_id: UUID,
    session: DbSession,
    user: CurrentUser,
    date_from: str | None = Query(None, alias="from"),
    date_to: str | None = Query(None, alias="to"),
    status: str = "ALL",
) -> dict[str, Any]:
    found = MatterQueries(session, user).list_time(
        matter_id, _optional_date(date_from), _optional_date(date_to), status
    )
    return _obj(found)


@router.get("/matters/{matter_id}/invoices")
def matter_invoices(matter_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _obj(MatterQueries(session, user).list_invoices(matter_id))
