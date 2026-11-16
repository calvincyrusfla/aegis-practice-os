"""Time reports: time_detail, time_summary and productivity (docs/reports.md sections 1 to 3).

Each report is ``report(session, user, filters) -> ReportResult``. Only ``RELEASED`` and
``BILLED`` entries count. Ethical walls always apply; a user without ``view_all_time`` sees only
their own time, and every total covers only the rows shown.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, visible_matters_clause
from aegis.billing.rates import RateError, RateQuery, RateRule, resolve_rate
from aegis.core.money import amount_for_minutes, to_money
from aegis.demo.dates import is_work_day
from aegis.errors import AegisError, PermissionDenied
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.models.time import TimeEntry
from aegis.reports.model import Column, ReportFilters, ReportResult
from aegis.time.settings import firm_rate_rules
from aegis.web.session import SessionUser

__all__ = [
    "DAILY_TARGET_MINUTES",
    "GROUP_BY_CHOICES",
    "PRODUCTIVITY_COLUMNS",
    "TIME_DETAIL_COLUMNS",
    "TIME_SUMMARY_COLUMNS",
    "time_summary_columns",
    "firm_work_days",
    "productivity",
    "standard_rate_rules",
    "time_detail",
    "time_summary",
]

REPORTED_STATUSES = ("RELEASED", "BILLED")
DAILY_TARGET_MINUTES = 450
GROUP_BY_CHOICES = ("timekeeper", "client", "matter", "practice_area")
RATIO_QUANTUM = Decimal("0.0001")
DAYS_QUANTUM = Decimal("0.1")
ZERO = Decimal("0.00")

TIME_DETAIL_COLUMNS: tuple[Column, ...] = (
    Column("entry_date", "Date", "date"),
    Column("timekeeper", "Timekeeper", "text"),
    Column("client", "Client", "text"),
    Column("matter_number", "Matter", "text"),
    Column("narrative", "Narrative", "text"),
    Column("task_code", "Task/activity code", "text"),
    Column("billable_minutes", "Hours", "hours"),
    Column("rate", "Rate", "money"),
    Column("amount", "Amount", "money"),
    Column("status", "Status", "text"),
)

GROUP_LABELS = {
    "timekeeper": "Timekeeper",
    "client": "Client",
    "matter": "Matter",
    "practice_area": "Practice area",
}

# The value columns; time_summary puts a group_label column, named after the grouping, in front.
TIME_SUMMARY_COLUMNS: tuple[Column, ...] = (
    Column("worked_minutes", "Worked", "hours"),
    Column("billable_minutes", "Billable", "hours"),
    Column("non_billable_minutes", "Non-billable", "hours"),
    Column("standard_value", "Value at standard rate", "money"),
    Column("billed_value", "Value at billed rate", "money"),
)


def time_summary_columns(group_by: str) -> tuple[Column, ...]:
    return (Column("group_label", GROUP_LABELS[group_by], "text"), *TIME_SUMMARY_COLUMNS)

PRODUCTIVITY_COLUMNS: tuple[Column, ...] = (
    Column("timekeeper", "Timekeeper", "text"),
    Column("work_days", "Work days", "count"),
    Column("target_hours", "Target hours", "hours"),
    Column("worked_hours", "Worked", "hours"),
    Column("billable_hours", "Billable", "hours"),
    Column("billable_pct", "Billable %", "percent"),
    Column("target_pct", "% of target", "percent"),
    Column("avg_days_to_release", "Avg days to release", "decimal"),
)

_OWN_TIME_NOTE = "Only your own time is shown."


@dataclass(frozen=True)
class _Entry:
    entry_id: UUID
    entry_date: date
    timekeeper_id: UUID
    timekeeper: str
    timekeeper_class: str | None
    default_rate: Decimal | None
    client_id: UUID
    client_number: str
    client: str
    matter_id: UUID
    matter_number: str
    matter_title: str
    practice_area: str
    narrative: str
    task_code: str | None
    activity_code: str | None
    actual_minutes: int
    billable_minutes: int
    rate: Decimal
    amount: Decimal
    is_billable: bool
    status: str
    released_at: datetime | None


# --- shared helpers ---


def _require_reports(user: SessionUser) -> None:
    if Permission.run_reports not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to run reports. Ask a managing partner to change your role.",
        )


def _own_time_only(user: SessionUser) -> bool:
    return Permission.view_all_time not in user.permissions


def _date_range(filters: ReportFilters) -> tuple[date, date]:
    if filters.date_from is None or filters.date_to is None:
        raise AegisError("REPORT_DATES_REQUIRED", "Choose a start date and an end date for this report.")
    if filters.date_from > filters.date_to:
        raise AegisError("REPORT_DATES_REVERSED", "The start date must be on or before the end date.")
    return filters.date_from, filters.date_to


def _client_name() -> Any:
    return func.coalesce(Client.display_name, Client.legal_name)


def _ratio(numerator: int, denominator: int) -> Decimal | None:
    """A ratio such as 0.8125; None when the denominator is 0."""
    if denominator == 0:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(RATIO_QUANTUM, rounding=ROUND_HALF_UP)


def _task_code(task: str | None, activity: str | None) -> str | None:
    text = " ".join(code for code in (task, activity) if code)
    return text or None


def _labels(session: Session, user: SessionUser, filters: ReportFilters) -> dict[UUID, str]:
    """Names for the ids used in the filters, so ReportFilters.describe reads well."""
    labels: dict[UUID, str] = {}
    if filters.timekeeper_ids:
        labels.update(
            session.execute(
                select(User.user_id, User.full_name).where(
                    User.firm_id == user.firm_id, User.user_id.in_(filters.timekeeper_ids)
                )
            )
            .tuples()
            .all()
        )
    if filters.client_ids:
        labels.update(
            session.execute(
                select(Client.client_id, _client_name()).where(
                    Client.firm_id == user.firm_id, Client.client_id.in_(filters.client_ids)
                )
            )
            .tuples()
            .all()
        )
    if filters.matter_ids:
        labels.update(
            session.execute(
                select(Matter.matter_id, Matter.matter_number).where(
                    Matter.firm_id == user.firm_id,
                    Matter.matter_id.in_(filters.matter_ids),
                    visible_matters_clause(user.user_id),
                )
            )
            .tuples()
            .all()
        )
    return labels


@dataclass(frozen=True)
class _EntryQuery:
    date_from: date
    date_to: date
    timekeeper_ids: tuple[UUID, ...] = ()
    client_ids: tuple[UUID, ...] = ()
    matter_ids: tuple[UUID, ...] = ()
    practice_areas: tuple[str, ...] = ()


def _load_entries(session: Session, user: SessionUser, query: _EntryQuery) -> list[_Entry]:
    """Released and billed entries the user may see, in one query."""
    stmt = (
        select(
            TimeEntry.entry_id,
            TimeEntry.entry_date,
            TimeEntry.timekeeper_id,
            User.full_name.label("timekeeper_name"),
            User.timekeeper_class,
            User.default_rate,
            Matter.client_id,
            Client.client_number,
            _client_name().label("client_name"),
            TimeEntry.matter_id,
            Matter.matter_number,
            Matter.title.label("matter_title"),
            Matter.practice_area,
            TimeEntry.narrative,
            TimeEntry.task_code,
            TimeEntry.activity_code,
            TimeEntry.actual_minutes,
            TimeEntry.billable_minutes,
            TimeEntry.rate,
            TimeEntry.is_billable,
            TimeEntry.status,
            TimeEntry.released_at,
        )
        .join(Matter, Matter.matter_id == TimeEntry.matter_id)
        .join(Client, Client.client_id == Matter.client_id)
        .join(User, User.user_id == TimeEntry.timekeeper_id)
        .where(
            TimeEntry.firm_id == user.firm_id,
            TimeEntry.status.in_(REPORTED_STATUSES),
            TimeEntry.entry_date >= query.date_from,
            TimeEntry.entry_date <= query.date_to,
            visible_matters_clause(user.user_id),
        )
    )
    if _own_time_only(user):
        stmt = stmt.where(TimeEntry.timekeeper_id == user.user_id)
    if query.timekeeper_ids:
        stmt = stmt.where(TimeEntry.timekeeper_id.in_(query.timekeeper_ids))
    if query.client_ids:
        stmt = stmt.where(Matter.client_id.in_(query.client_ids))
    if query.matter_ids:
        stmt = stmt.where(TimeEntry.matter_id.in_(query.matter_ids))
    if query.practice_areas:
        stmt = stmt.where(Matter.practice_area.in_(query.practice_areas))
    entries: list[_Entry] = []
    for row in session.execute(stmt).all():
        rate = Decimal(row.rate) if row.rate is not None else Decimal(0)
        billable = bool(row.is_billable)
        minutes = int(row.billable_minutes) if billable else 0
        entries.append(
            _Entry(
                entry_id=row.entry_id,
                entry_date=row.entry_date,
                timekeeper_id=row.timekeeper_id,
                timekeeper=row.timekeeper_name,
                timekeeper_class=row.timekeeper_class,
                default_rate=row.default_rate,
                client_id=row.client_id,
                client_number=row.client_number,
                client=row.client_name,
                matter_id=row.matter_id,
                matter_number=row.matter_number,
                matter_title=row.matter_title,
                practice_area=row.practice_area,
                narrative=row.narrative,
                task_code=row.task_code,
                activity_code=row.activity_code,
                actual_minutes=int(row.actual_minutes),
                billable_minutes=minutes,
                rate=rate,
                amount=amount_for_minutes(minutes, rate) if billable else ZERO,
                is_billable=billable,
                status=row.status,
                released_at=row.released_at,
            )
        )
    return entries


def _entry_query(filters: ReportFilters) -> _EntryQuery:
    date_from, date_to = _date_range(filters)
    return _EntryQuery(
        date_from=date_from,
        date_to=date_to,
        timekeeper_ids=filters.timekeeper_ids,
        client_ids=filters.client_ids,
        matter_ids=filters.matter_ids,
        practice_areas=filters.practice_areas,
    )


def _notes(user: SessionUser) -> tuple[str, ...]:
    return (_OWN_TIME_NOTE,) if _own_time_only(user) else ()


# --- standard rate ---


def standard_rate_rules(session: Session) -> list[RateRule]:
    """The firm-level rate rules: client- and matter-specific overrides are ignored."""
    return [rule for rule in firm_rate_rules(session) if rule.scope == "FIRM"]


def _standard_rate(entry: _Entry, rules: Sequence[RateRule]) -> Decimal:
    try:
        resolved = resolve_rate(
            rules,
            RateQuery(
                on=entry.entry_date,
                timekeeper_id=entry.timekeeper_id,
                timekeeper_class=entry.timekeeper_class,
                client_id=entry.client_id,
                matter_id=entry.matter_id,
                task_code=entry.task_code,
                default_rate=entry.default_rate,
            ),
        )
    except RateError:
        # No firm-level rate (or an ambiguous one): fall back to the rate stored on the entry.
        return entry.rate
    return resolved.rate


def _standard_value(entry: _Entry, rules: Sequence[RateRule]) -> Decimal:
    if not entry.is_billable:
        return ZERO
    return amount_for_minutes(entry.billable_minutes, _standard_rate(entry, rules))


# --- 1. time_detail ---


def time_detail(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """Every released and billed time entry in the date range."""
    _require_reports(user)
    entries = _load_entries(session, user, _entry_query(filters))
    entries.sort(key=lambda e: (e.entry_date, e.timekeeper, e.matter_number, e.entry_id))
    rows = tuple(
        {
            "entry_date": e.entry_date,
            "timekeeper": e.timekeeper,
            "client": e.client,
            "matter_number": e.matter_number,
            "narrative": e.narrative,
            "task_code": _task_code(e.task_code, e.activity_code),
            "billable_minutes": e.billable_minutes,
            "rate": e.rate,
            "amount": e.amount,
            "status": e.status,
        }
        for e in entries
    )
    totals: dict[str, object] = {
        "billable_minutes": sum(e.billable_minutes for e in entries),
        "amount": to_money(sum((e.amount for e in entries), ZERO)),
    }
    return ReportResult(
        key="time_detail",
        title="Time detail",
        filters=filters,
        columns=TIME_DETAIL_COLUMNS,
        rows=rows,
        totals=totals,
        notes=_notes(user),
        generated_at=datetime.now(UTC),
        labels=_labels(session, user, filters),
    )


# --- 2. time_summary ---


@dataclass
class _Group:
    key: str
    label: str
    worked: int = 0
    billable: int = 0
    standard: Decimal = ZERO
    billed: Decimal = ZERO


def _group_of(entry: _Entry, group_by: str) -> tuple[str, str]:
    if group_by == "timekeeper":
        return str(entry.timekeeper_id), entry.timekeeper
    if group_by == "client":
        return entry.client_number, entry.client
    if group_by == "matter":
        return entry.matter_number, f"{entry.matter_number} {entry.matter_title}"
    return entry.practice_area, entry.practice_area


def time_summary(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """The time_detail entries grouped by timekeeper, client, matter or practice area."""
    _require_reports(user)
    group_by = filters.group_by
    if group_by is None or group_by not in GROUP_BY_CHOICES:
        raise AegisError(
            "REPORT_GROUP_BY_INVALID",
            "Choose how to group the time summary: by timekeeper, client, matter or practice area.",
        )
    entries = _load_entries(session, user, _entry_query(filters))
    rules = standard_rate_rules(session) if entries else []
    groups: dict[str, _Group] = {}
    for entry in entries:
        key, label = _group_of(entry, group_by)
        group = groups.get(key)
        if group is None:
            group = groups[key] = _Group(key, label)
        group.worked += entry.actual_minutes
        group.billable += entry.billable_minutes
        group.standard += _standard_value(entry, rules)
        group.billed += entry.amount
    ordered = sorted(groups.values(), key=lambda g: (g.label, g.key))
    rows = tuple(
        {
            "group_key": g.key,
            "group_label": g.label,
            "worked_minutes": g.worked,
            "billable_minutes": g.billable,
            "non_billable_minutes": g.worked - g.billable,
            "standard_value": to_money(g.standard),
            "billed_value": to_money(g.billed),
        }
        for g in ordered
    )
    worked = sum(g.worked for g in ordered)
    billable = sum(g.billable for g in ordered)
    totals: dict[str, object] = {
        "worked_minutes": worked,
        "billable_minutes": billable,
        "non_billable_minutes": worked - billable,
        "standard_value": to_money(sum((g.standard for g in ordered), ZERO)),
        "billed_value": to_money(sum((g.billed for g in ordered), ZERO)),
    }
    return ReportResult(
        key="time_summary",
        title="Time summary",
        filters=filters,
        columns=time_summary_columns(group_by),
        rows=rows,
        totals=totals,
        notes=_notes(user),
        generated_at=datetime.now(UTC),
        labels=_labels(session, user, filters),
    )


# --- 3. productivity ---


def firm_work_days(date_from: date, date_to: date) -> int:
    """Weekdays from ``date_from`` to ``date_to`` inclusive that are not firm holidays."""
    count = 0
    day = date_from
    while day <= date_to:
        if is_work_day(day):
            count += 1
        day += timedelta(days=1)
    return count


@dataclass
class _Timekeeper:
    user_id: UUID
    name: str
    worked: int = 0
    billable: int = 0
    release_days: int = 0
    released: int = 0


def _average_days(total_days: int, count: int) -> Decimal | None:
    """Average whole days with one decimal; None when there is nothing to average."""
    if count == 0:
        return None
    return (Decimal(total_days) / Decimal(count)).quantize(DAYS_QUANTUM, rounding=ROUND_HALF_UP)


def _firm_zone(session: Session, user: SessionUser) -> ZoneInfo:
    name = session.execute(select(Firm.timezone).where(Firm.firm_id == user.firm_id)).scalar_one()
    return ZoneInfo(name)


def productivity(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """Each timekeeper's worked and billable time against the firm target."""
    _require_reports(user)
    date_from, date_to = _date_range(filters)
    entries = _load_entries(
        session, user, _EntryQuery(date_from, date_to, timekeeper_ids=filters.timekeeper_ids)
    )

    active = select(User.user_id, User.full_name).where(
        User.firm_id == user.firm_id, User.is_timekeeper.is_(True), User.status == "ACTIVE"
    )
    if _own_time_only(user):
        active = active.where(User.user_id == user.user_id)
    if filters.timekeeper_ids:
        active = active.where(User.user_id.in_(filters.timekeeper_ids))
    people: dict[UUID, _Timekeeper] = {
        user_id: _Timekeeper(user_id, name) for user_id, name in session.execute(active).tuples().all()
    }

    zone = _firm_zone(session, user) if entries else None
    for entry in entries:
        person = people.get(entry.timekeeper_id)
        if person is None:
            person = people[entry.timekeeper_id] = _Timekeeper(entry.timekeeper_id, entry.timekeeper)
        person.worked += entry.actual_minutes
        person.billable += entry.billable_minutes
        if entry.released_at is not None and zone is not None:
            released_on = entry.released_at.astimezone(zone).date()
            person.release_days += (released_on - entry.entry_date).days
            person.released += 1

    work_days = firm_work_days(date_from, date_to)
    target = work_days * DAILY_TARGET_MINUTES
    ordered = sorted(people.values(), key=lambda p: (p.name, p.user_id))
    rows = tuple(
        {
            "timekeeper": p.name,
            "work_days": work_days,
            "target_hours": target,
            "worked_hours": p.worked,
            "billable_hours": p.billable,
            "billable_pct": _ratio(p.billable, p.worked),
            "target_pct": _ratio(p.billable, target),
            "avg_days_to_release": _average_days(p.release_days, p.released),
        }
        for p in ordered
    )
    total_target = target * len(ordered)
    total_worked = sum(p.worked for p in ordered)
    total_billable = sum(p.billable for p in ordered)
    totals: dict[str, object] = {
        "target_hours": total_target,
        "worked_hours": total_worked,
        "billable_hours": total_billable,
        "billable_pct": _ratio(total_billable, total_worked),
        "target_pct": _ratio(total_billable, total_target),
    }
    return ReportResult(
        key="productivity",
        title="Productivity",
        filters=filters,
        columns=PRODUCTIVITY_COLUMNS,
        rows=rows,
        totals=totals,
        notes=_notes(user),
        generated_at=datetime.now(UTC),
        labels=_labels(session, user, filters),
    )
