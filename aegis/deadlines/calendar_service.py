"""The calendar: deadlines, trigger events and calendar events by firm-local date, and the sync log.

Every list is limited to the matters the user may see: never a matter an ethical wall screens
from them, and only the matters they are on unless they hold ``view_all_matters``. Calendar events
without a matter are private to their owner. A calendar event or matter the user may not see
answers ``*_NOT_FOUND``, as if it did not exist.

Each change to a calendar event writes a ``calendar_sync_log`` row (provider ``SIMULATED``): what
would have been sent to an outside calendar. Nothing is sent in the demo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, NamedTuple, TypeVar
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import ColumnElement, String, and_, cast, exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, aliased

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.deadlines.rules import RULE_SET_LABEL
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models import deadlines as tables
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.platform import AuditLog, Firm, User
from aegis.web.session import SessionUser

DeadlineRow = tables.Deadline
EventRow = tables.MatterEvent
CalendarRow = tables.CalendarEvent
SyncRow = tables.CalendarSyncLog
CALENDAR_KIND = tables.CALENDAR_KIND

__all__ = [
    "Calendar",
    "CalendarEvent",
    "CalendarItem",
    "CalendarService",
    "SyncLogEntry",
    "SyncLogPage",
]

T = TypeVar("T")
_Date = date  # CalendarItem has a field named ``date``

DEFAULT_TIMEZONE = "America/New_York"
MAX_TEXT = 200
MAX_PAGE = 200
EDITABLE_FIELDS = frozenset({"matter_id", "kind", "title", "starts_at", "ends_at", "all_day", "location"})

_TRIGGER_TITLES = {
    "TRIAL_DATE": "Trial date",
    "COMPLAINT_SERVED": "Complaint served",
    "AMENDED_COMPLAINT_SERVED": "Amended complaint served",
    "MOTION_SERVED": "Motion served",
    "DISCOVERY_SERVED": "Discovery served",
}


@dataclass(frozen=True)
class CalendarItem:
    kind: str  # DEADLINE, TRIGGER or EVENT
    id: UUID
    date: _Date
    starts_at: datetime | None
    ends_at: datetime | None
    all_day: bool
    title: str
    matter_id: UUID | None
    matter_number: str | None
    matter_title: str | None
    status: str | None
    verification_status: str | None
    assigned_to_name: str | None
    source: str | None
    event_type: str | None
    kind_detail: str | None
    location: str | None


class Calendar(NamedTuple):
    items: list[CalendarItem]
    firm_timezone: str
    rules_label: str


@dataclass(frozen=True)
class CalendarEvent:
    calendar_event_id: UUID
    matter_id: UUID | None
    matter_number: str | None
    owner_user_id: UUID
    owner_name: str
    kind: str
    title: str
    starts_at: datetime
    ends_at: datetime
    all_day: bool
    location: str | None


@dataclass(frozen=True)
class SyncLogEntry:
    log_id: UUID
    object_kind: str
    object_id: UUID
    action: str
    summary: str
    provider: str
    logged_at: datetime


class SyncLogPage(NamedTuple):
    entries: list[SyncLogEntry]
    total: int


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _sort_key(item: CalendarItem) -> tuple[date, int, str, str, str]:
    timed = item.starts_at is not None
    start = item.starts_at.isoformat() if item.starts_at is not None else ""
    return (item.date, 1 if timed else 0, start, item.title.lower(), str(item.id))


def _instant(value: Any, label: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AegisError("INVALID_TIME", f"The {label} must be a date and time with its time zone.")
    return value


def _clean_title(value: Any) -> str:
    title = str(value or "").strip()
    if not title:
        raise AegisError("TITLE_REQUIRED", "A calendar event needs a title.")
    if len(title) > MAX_TEXT:
        raise AegisError("TITLE_TOO_LONG", f"The title can be at most {MAX_TEXT} characters.")
    return title


def _clean_location(value: Any) -> str | None:
    location = str(value).strip() if value is not None else ""
    if len(location) > MAX_TEXT:
        raise AegisError("LOCATION_TOO_LONG", f"The location can be at most {MAX_TEXT} characters.")
    return location or None


def _clean_kind(value: Any) -> str:
    kind = str(value or "").strip().upper()
    if kind not in CALENDAR_KIND:
        raise AegisError("INVALID_KIND", "The kind must be HEARING, MEETING, CALL or OTHER.")
    return kind


class CalendarService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _write(self, reason: str, action: Callable[[], T]) -> T:
        """Run ``action`` and flush inside a savepoint, with the audit reason set."""
        with with_reason(self.session, reason):
            try:
                with self.session.begin_nested():
                    result = action()
                    self.session.flush()
            except DBAPIError as exc:
                error = from_db_message(str(exc.orig))
                if error is not None:
                    raise error from None
                raise
        return result

    def _zone_name(self) -> str:
        name = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        return name or DEFAULT_TIMEZONE

    @staticmethod
    def _zone(name: str) -> ZoneInfo:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo(DEFAULT_TIMEZONE)

    def _matter_filters(self) -> list[Any]:
        """WHERE clauses on Matter for the matters this user may see."""
        clauses: list[Any] = [Matter.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id)]
        if Permission.view_all_matters not in self.user.permissions:
            clauses.append(Matter.matter_id.in_(self._team_matters()))
        return clauses

    def _team_matters(self) -> Any:
        return select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)

    def _visible_matter_ids(self) -> Any:
        return select(Matter.matter_id).where(*self._matter_filters())

    def _matter(self, matter_id: UUID) -> None:
        found = self.session.execute(
            select(Matter.matter_id).where(Matter.matter_id == matter_id, *self._matter_filters())
        ).scalar_one_or_none()
        if found is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, matter_id)

    def _event_visible(self) -> ColumnElement[bool]:
        """Calendar events of visible matters, and the user's own events without a matter."""
        return or_(
            CalendarRow.matter_id.in_(self._visible_matter_ids()),
            and_(CalendarRow.matter_id.is_(None), CalendarRow.owner_user_id == self.user.user_id),
        )

    def _editable(self, calendar_event_id: UUID) -> CalendarRow:
        """The event, if the user may change it: its owner, or ``manage_deadlines`` on a matter event."""
        row = self.session.execute(
            select(CalendarRow).where(
                CalendarRow.calendar_event_id == calendar_event_id,
                CalendarRow.firm_id == self.user.firm_id,
                self._event_visible(),
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound(
                "CALENDAR_EVENT_NOT_FOUND", "That calendar event does not exist. Reload and try again."
            )
        if row.matter_id is not None:
            require_matter_access(self.session, self.user.user_id, row.matter_id)
        if row.owner_user_id == self.user.user_id:
            return row
        if row.matter_id is None or Permission.manage_deadlines not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You can only change your own calendar events. Ask the owner or a deadline manager.",
            )
        return row

    def _local_day(self, instant: datetime) -> date:
        return instant.astimezone(self._zone(self._zone_name())).date()

    def _sync(self, object_id: UUID, action: str, summary: str) -> None:
        self.session.add(
            SyncRow(
                firm_id=self.user.firm_id,
                object_kind="CALENDAR_EVENT",
                object_id=object_id,
                action=action,
                summary=summary,
                provider="SIMULATED",
                logged_at=func.clock_timestamp(),
            )
        )

    def _summary(self, verb: str, row: CalendarRow) -> str:
        day = self._local_day(row.starts_at).isoformat()
        return f"Calendar event {verb}: {row.title} ({row.kind}) on {day}"

    def _to_event(self, calendar_event_id: UUID) -> CalendarEvent:
        owner = aliased(User)
        found = self.session.execute(
            select(CalendarRow, Matter.matter_number, owner.full_name)
            .outerjoin(Matter, Matter.matter_id == CalendarRow.matter_id)
            .join(owner, owner.user_id == CalendarRow.owner_user_id)
            .where(CalendarRow.calendar_event_id == calendar_event_id)
        ).one()
        row: CalendarRow = found[0]
        return CalendarEvent(
            calendar_event_id=row.calendar_event_id,
            matter_id=row.matter_id,
            matter_number=found[1],
            owner_user_id=row.owner_user_id,
            owner_name=found[2],
            kind=row.kind,
            title=row.title,
            starts_at=_utc(row.starts_at),
            ends_at=_utc(row.ends_at),
            all_day=row.all_day,
            location=row.location,
        )

    # --- the calendar ---

    def calendar(self, date_from: date, date_to: date, mine: bool = False) -> Calendar:
        """Deadlines, trigger events and calendar events dated from ``date_from`` to ``date_to``.

        Dates are firm-local. ``mine`` keeps deadlines assigned to the user, events they own and
        trigger events of the matters they are on.
        """
        if date_from > date_to:
            raise AegisError("INVALID_RANGE", "The start date must be on or before the end date.")
        zone_name = self._zone_name()
        zone = self._zone(zone_name)
        items = self._deadline_items(date_from, date_to, mine)
        items += self._trigger_items(date_from, date_to, mine)
        items += self._event_items(date_from, date_to, mine, zone)
        items.sort(key=_sort_key)
        return Calendar(items=items, firm_timezone=zone_name, rules_label=RULE_SET_LABEL)

    def _deadline_items(self, date_from: date, date_to: date, mine: bool) -> list[CalendarItem]:
        assigned = aliased(User)
        stmt = (
            select(
                DeadlineRow,
                Matter.matter_number,
                Matter.title.label("matter_title"),
                EventRow.event_type,
                assigned.full_name.label("assigned_to_name"),
            )
            .join(Matter, Matter.matter_id == DeadlineRow.matter_id)
            .outerjoin(EventRow, EventRow.event_id == DeadlineRow.event_id)
            .outerjoin(assigned, assigned.user_id == DeadlineRow.assigned_to)
            .where(
                DeadlineRow.firm_id == self.user.firm_id,
                DeadlineRow.due_date >= date_from,
                DeadlineRow.due_date <= date_to,
                *self._matter_filters(),
            )
        )
        if mine:
            stmt = stmt.where(DeadlineRow.assigned_to == self.user.user_id)
        out: list[CalendarItem] = []
        for row in self.session.execute(stmt).all():
            d: DeadlineRow = row[0]
            out.append(
                CalendarItem(
                    kind="DEADLINE",
                    id=d.deadline_id,
                    date=d.due_date,
                    starts_at=None,
                    ends_at=None,
                    all_day=True,
                    title=d.title,
                    matter_id=d.matter_id,
                    matter_number=row.matter_number,
                    matter_title=row.matter_title,
                    status=d.status,
                    verification_status=d.verification_status,
                    assigned_to_name=row.assigned_to_name,
                    source=d.source,
                    event_type=row.event_type,
                    kind_detail=None,
                    location=None,
                )
            )
        return out

    def _trigger_items(self, date_from: date, date_to: date, mine: bool) -> list[CalendarItem]:
        stmt = (
            select(EventRow, Matter.matter_number, Matter.title.label("matter_title"))
            .join(Matter, Matter.matter_id == EventRow.matter_id)
            .where(
                EventRow.firm_id == self.user.firm_id,
                EventRow.event_date >= date_from,
                EventRow.event_date <= date_to,
                *self._matter_filters(),
            )
        )
        if mine:
            stmt = stmt.where(EventRow.matter_id.in_(self._team_matters()))
        out: list[CalendarItem] = []
        for row in self.session.execute(stmt).all():
            e: EventRow = row[0]
            title = _TRIGGER_TITLES.get(e.event_type, e.event_type)
            if e.subject:
                title = f"{title}: {e.subject}"
            out.append(
                CalendarItem(
                    kind="TRIGGER",
                    id=e.event_id,
                    date=e.event_date,
                    starts_at=None,
                    ends_at=None,
                    all_day=True,
                    title=title,
                    matter_id=e.matter_id,
                    matter_number=row.matter_number,
                    matter_title=row.matter_title,
                    status=None,
                    verification_status=None,
                    assigned_to_name=None,
                    source=None,
                    event_type=e.event_type,
                    kind_detail=None,
                    location=None,
                )
            )
        return out

    def _event_items(
        self, date_from: date, date_to: date, mine: bool, zone: ZoneInfo
    ) -> list[CalendarItem]:
        low = datetime.combine(date_from, time(), tzinfo=zone)
        high = datetime.combine(date_to + timedelta(days=1), time(), tzinfo=zone)
        stmt = (
            select(CalendarRow, Matter.matter_number, Matter.title.label("matter_title"))
            .outerjoin(Matter, Matter.matter_id == CalendarRow.matter_id)
            .where(
                CalendarRow.firm_id == self.user.firm_id,
                CalendarRow.starts_at >= low,
                CalendarRow.starts_at < high,
                self._event_visible(),
            )
        )
        if mine:
            stmt = stmt.where(CalendarRow.owner_user_id == self.user.user_id)
        out: list[CalendarItem] = []
        for row in self.session.execute(stmt).all():
            c: CalendarRow = row[0]
            timed = not c.all_day
            out.append(
                CalendarItem(
                    kind="EVENT",
                    id=c.calendar_event_id,
                    date=c.starts_at.astimezone(zone).date(),
                    starts_at=_utc(c.starts_at) if timed else None,
                    ends_at=_utc(c.ends_at) if timed else None,
                    all_day=c.all_day,
                    title=c.title,
                    matter_id=c.matter_id,
                    matter_number=row.matter_number,
                    matter_title=row.matter_title,
                    status=None,
                    verification_status=None,
                    assigned_to_name=None,
                    source=None,
                    event_type=None,
                    kind_detail=c.kind,
                    location=c.location,
                )
            )
        return out

    # --- calendar events ---

    def add_calendar_event(
        self,
        matter_id: UUID | None,
        kind: str,
        title: str,
        starts_at: datetime,
        ends_at: datetime | None,
        all_day: bool = False,
        location: str | None = None,
    ) -> CalendarEvent:
        """A new calendar event owned by the user, on a matter they may see or on no matter."""
        clean_kind = _clean_kind(kind)
        clean_title = _clean_title(title)
        start = _instant(starts_at, "start")
        end = start if ends_at is None else _instant(ends_at, "end")
        if end < start:
            raise AegisError("INVALID_RANGE", "The end must be at or after the start.")
        clean_location = _clean_location(location)
        if matter_id is not None:
            self._matter(matter_id)
        row = CalendarRow(
            firm_id=self.user.firm_id,
            matter_id=matter_id,
            owner_user_id=self.user.user_id,
            kind=clean_kind,
            title=clean_title,
            starts_at=start,
            ends_at=end,
            all_day=bool(all_day),
            location=clean_location,
        )

        def action() -> None:
            self.session.add(row)
            self.session.flush()
            self._sync(row.calendar_event_id, "CREATE", self._summary("created", row))

        self._write("Add calendar event", action)
        return self._to_event(row.calendar_event_id)

    def update_calendar_event(self, calendar_event_id: UUID, **fields: Any) -> CalendarEvent:
        """Change any of matter_id, kind, title, starts_at, ends_at, all_day and location."""
        unknown = sorted(set(fields) - EDITABLE_FIELDS)
        if unknown:
            raise AegisError("INVALID_FIELD", f"A calendar event has no field {unknown[0]} to change.")
        row = self._editable(calendar_event_id)
        values: dict[str, Any] = {}
        if "kind" in fields:
            values["kind"] = _clean_kind(fields["kind"])
        if "title" in fields:
            values["title"] = _clean_title(fields["title"])
        if "location" in fields:
            values["location"] = _clean_location(fields["location"])
        if "all_day" in fields:
            values["all_day"] = bool(fields["all_day"])
        start = _instant(fields["starts_at"], "start") if "starts_at" in fields else row.starts_at
        end = row.ends_at
        if "ends_at" in fields:
            end = start if fields["ends_at"] is None else _instant(fields["ends_at"], "end")
        if end < start:
            raise AegisError("INVALID_RANGE", "The end must be at or after the start.")
        values["starts_at"], values["ends_at"] = start, end
        if "matter_id" in fields:
            matter_id = fields["matter_id"]
            if matter_id is not None:
                try:
                    matter_id = UUID(str(matter_id))
                except ValueError:
                    raise NotFound(
                        "MATTER_NOT_FOUND", "That matter does not exist. Reload and try again."
                    ) from None
                self._matter(matter_id)
            if matter_id is None and row.owner_user_id != self.user.user_id:
                raise PermissionDenied(
                    "PERMISSION_DENIED",
                    "Only the owner can take a calendar event off its matter.",
                )
            values["matter_id"] = matter_id

        def action() -> None:
            for name, value in values.items():
                setattr(row, name, value)
            self.session.flush()
            self._sync(row.calendar_event_id, "UPDATE", self._summary("updated", row))

        self._write("Update calendar event", action)
        return self._to_event(row.calendar_event_id)

    def delete_calendar_event(self, calendar_event_id: UUID) -> None:
        """Delete the event; the audit trigger keeps the row as it was."""
        row = self._editable(calendar_event_id)
        summary = self._summary("deleted", row)
        object_id = row.calendar_event_id

        def action() -> None:
            self.session.delete(row)
            self.session.flush()
            self._sync(object_id, "DELETE", summary)

        self._write("Delete calendar event", action)

    # --- sync log ---

    def _sync_visible(self) -> ColumnElement[bool]:
        """Sync log rows about objects the user may see.

        A deleted calendar event is no longer in ``calendar_events``; its matter and owner come from
        the audit row of the delete, so entries about a deleted event on a walled matter stay hidden.
        """
        visible = self._visible_matter_ids()
        deadline = exists().where(
            DeadlineRow.deadline_id == SyncRow.object_id,
            DeadlineRow.firm_id == self.user.firm_id,
            DeadlineRow.matter_id.in_(visible),
        )
        trigger = exists().where(
            EventRow.event_id == SyncRow.object_id,
            EventRow.firm_id == self.user.firm_id,
            EventRow.matter_id.in_(visible),
        )
        current = exists().where(
            CalendarRow.calendar_event_id == SyncRow.object_id,
            CalendarRow.firm_id == self.user.firm_id,
            self._event_visible(),
        )
        old_matter = func.jsonb_extract_path_text(AuditLog.before, "matter_id")
        old_owner = func.jsonb_extract_path_text(AuditLog.before, "owner_user_id")
        visible_text = select(cast(Matter.matter_id, String)).where(*self._matter_filters())
        deleted = exists().where(
            AuditLog.firm_id == self.user.firm_id,
            AuditLog.table_name == "calendar_events",
            AuditLog.action == "DELETE",
            AuditLog.row_id == cast(SyncRow.object_id, String),
            or_(
                old_matter.in_(visible_text),
                and_(old_matter.is_(None), old_owner == str(self.user.user_id)),
            ),
        )
        return or_(
            and_(SyncRow.object_kind == "DEADLINE", deadline),
            and_(SyncRow.object_kind == "MATTER_EVENT", trigger),
            and_(SyncRow.object_kind == "CALENDAR_EVENT", or_(current, deleted)),
        )

    def sync_log(self, limit: int = 50, offset: int = 0) -> SyncLogPage:
        """The sync log entries about what the user may see, newest first, and how many there are."""
        if not 1 <= limit <= MAX_PAGE:
            raise AegisError("INVALID_RANGE", f"The limit must be from 1 to {MAX_PAGE}.")
        if offset < 0:
            raise AegisError("INVALID_RANGE", "The offset cannot be negative.")
        where = [SyncRow.firm_id == self.user.firm_id, self._sync_visible()]
        total = self.session.execute(select(func.count()).select_from(SyncRow).where(*where)).scalar_one()
        rows = self.session.execute(
            select(SyncRow)
            .where(*where)
            .order_by(SyncRow.logged_at.desc(), SyncRow.log_id.desc())
            .limit(limit)
            .offset(offset)
        ).scalars()
        entries = [
            SyncLogEntry(
                log_id=r.log_id,
                object_kind=r.object_kind,
                object_id=r.object_id,
                action=r.action,
                summary=r.summary,
                provider=r.provider,
                logged_at=_utc(r.logged_at),
            )
            for r in rows
        ]
        return SyncLogPage(entries=entries, total=int(total))
