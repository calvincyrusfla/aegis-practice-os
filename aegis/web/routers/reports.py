"""JSON API for the standard reports under /api/reports (see docs/api-reports.md).

A thin layer over the report registry: the report functions check their own permissions; the
registry is only used here to hide reports the user may not run and to refuse them early.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from aegis.core.money import to_money
from aegis.errors import NotFound, PermissionDenied
from aegis.reports.export import to_csv, to_pdf
from aegis.reports.model import ReportFilters, ReportResult
from aegis.reports.registry import ReportSpec, available_reports, get_report
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/reports")


def _filters(
    date_from: date | None = None,
    date_to: date | None = None,
    as_of: date | None = None,
    timekeeper_id: Annotated[list[UUID] | None, Query()] = None,
    client_id: Annotated[list[UUID] | None, Query()] = None,
    matter_id: Annotated[list[UUID] | None, Query()] = None,
    practice_area: Annotated[list[str] | None, Query()] = None,
    bank_account_id: UUID | None = None,
    group_by: str | None = None,
) -> ReportFilters:
    return ReportFilters(
        date_from=date_from,
        date_to=date_to,
        as_of=as_of,
        timekeeper_ids=tuple(timekeeper_id or ()),
        client_ids=tuple(client_id or ()),
        matter_ids=tuple(matter_id or ()),
        practice_areas=tuple(practice_area or ()),
        bank_account_id=bank_account_id,
        group_by=group_by or None,
    )


Filters = Annotated[ReportFilters, Depends(_filters)]


def _cell(kind: str, value: object) -> object:
    if value is None:
        return None
    if kind == "money" and isinstance(value, Decimal | int | str) and not isinstance(value, bool):
        return f"{to_money(value):f}"
    if isinstance(value, bool | int | str):
        return value
    if isinstance(value, Decimal):
        return f"{value:f}"
    if isinstance(value, date):  # datetime is a date too
        return value.isoformat()
    return str(value)


def _values(columns: Any, values: Any) -> dict[str, object]:
    kinds = {c.key: c.kind for c in columns}
    return {key: _cell(kinds.get(key, "text"), value) for key, value in values.items()}


def _spec(key: str, user: CurrentUser) -> ReportSpec:
    spec = get_report(key)
    if spec is None:
        raise NotFound("REPORT_NOT_FOUND", "That report does not exist. Pick one from the report list.")
    if not spec.allowed(user):
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to run this report. Ask a managing partner to change your role.",
        )
    return spec


def _run(spec: ReportSpec, session: DbSession, user: CurrentUser, filters: ReportFilters) -> ReportResult:
    return spec.run(session, user, filters)


def _download(result: ReportResult, content: bytes | str, media_type: str, extension: str) -> Response:
    body = content.encode("utf-8") if isinstance(content, str) else content
    filename = f"{result.key}-{date.today().isoformat()}.{extension}"
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("")
def list_reports(user: CurrentUser) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for spec in available_reports(user):
        item: dict[str, Any] = {
            "key": spec.key,
            "title": spec.title,
            "group": spec.group,
            "description": spec.description,
            "filters": list(spec.filters),
            "permission": spec.permission.value,
        }
        if spec.group_by_options:
            item["group_by_options"] = list(spec.group_by_options)
        out.append(item)
    return out


# The file routes come first so that "{key}.csv" is not taken for a report named "x.csv".


@router.get("/{key}.csv")
def report_csv(key: str, session: DbSession, user: CurrentUser, filters: Filters) -> Response:
    result = _run(_spec(key, user), session, user, filters)
    return _download(result, to_csv(result), "text/csv; charset=utf-8", "csv")


@router.get("/{key}.pdf")
def report_pdf(key: str, session: DbSession, user: CurrentUser, filters: Filters) -> Response:
    result = _run(_spec(key, user), session, user, filters)
    return _download(result, to_pdf(result, user.firm_name), "application/pdf", "pdf")


@router.get("/{key}")
def report_json(key: str, session: DbSession, user: CurrentUser, filters: Filters) -> dict[str, Any]:
    result = _run(_spec(key, user), session, user, filters)
    return {
        "key": result.key,
        "title": result.title,
        "filters_text": result.filters_text(),
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in result.columns],
        "rows": [_values(result.columns, row) for row in result.rows],
        "totals": _values(result.columns, result.totals) if result.totals is not None else None,
        "notes": list(result.notes),
        "generated_at": result.generated_at.isoformat(),
    }


__all__ = ["router"]
