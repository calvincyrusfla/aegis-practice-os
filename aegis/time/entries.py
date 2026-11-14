"""The time entry service: drafts, checks and release, with permissions and ethical walls."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.billing.rates import RateError, RateRule
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.guidelines.rules import Flag
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.models.time import TimeEntry
from aegis.time.pricing import (
    EntryFields,
    OverrideReasonRequired,
    PricedEntry,
    TimekeeperFacts,
    flag_json,
    preview,
    price,
)
from aegis.time.settings import ClientTimeSettings, firm_rate_rules, load_client_settings
from aegis.web.session import SessionUser

__all__ = [
    "EntryNotDraft",
    "EntryNotFound",
    "GuidelineBlock",
    "OverrideReasonRequired",
    "TimeEntryService",
    "totals_for",
]

EDITABLE_FIELDS = (
    "matter_id",
    "entry_date",
    "actual_minutes",
    "narrative",
    "task_code",
    "activity_code",
    "is_billable",
    "is_travel",
)


class EntryNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("ENTRY_NOT_FOUND", "That time entry does not exist. Reload the list and try again.")


class EntryNotDraft(AegisError):
    def __init__(self, status: str = "released") -> None:
        super().__init__(
            "ENTRY_NOT_DRAFT",
            f"Only draft time can be changed here, and this entry is {status.lower()}. "
            "Released time is corrected or written off instead.",
        )


class GuidelineBlock(AegisError):
    def __init__(self, flags: Sequence[Flag]) -> None:
        blocking = [f for f in flags if f.severity == "BLOCK"]
        listing = " ".join(f"[{f.rule_id}] {f.message}" for f in blocking)
        super().__init__(
            "GUIDELINE_BLOCK",
            f"The client's billing guidelines block this entry. {listing} "
            "Fix the entry, or override each block with a reason of at least 10 characters.",
        )
        self.flags = list(flags)


@dataclass(frozen=True)
class _Pricing:
    fields: EntryFields
    settings: ClientTimeSettings
    facts: TimekeeperFacts
    team_override: Decimal | None


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _rate(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.4f}"


def totals_for(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The ``totals`` object of GET /api/time/entries for a list of EntryJSON dicts."""
    by_date: dict[str, dict[str, int]] = {}
    actual = billable = 0
    for entry in sorted(entries, key=lambda e: e["entry_date"]):
        day = by_date.setdefault(
            entry["entry_date"],
            {"actual_minutes": 0, "billable_minutes": 0, "released_minutes": 0, "draft_minutes": 0},
        )
        day["actual_minutes"] += entry["actual_minutes"]
        day["billable_minutes"] += entry["billable_minutes"]
        key = "draft_minutes" if entry["status"] == "DRAFT" else "released_minutes"
        day[key] += entry["billable_minutes"]
        actual += entry["actual_minutes"]
        billable += entry["billable_minutes"]
    return {"by_date": by_date, "actual_minutes": actual, "billable_minutes": billable}


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class TimeEntryService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- permissions ---

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _can(self, permission: Permission) -> bool:
        return permission in self.user.permissions

    def _authorize(self, entry: TimeEntry, *, write: bool) -> None:
        if entry.timekeeper_id == self.user.user_id:
            if write:
                self._need(Permission.record_time, "record time")
        elif write:
            self._need(Permission.edit_others_time, "change other people's time")
        elif not (self._can(Permission.view_all_time) or self._can(Permission.edit_others_time)):
            self._need(Permission.view_all_time, "see other people's time")
        require_matter_access(self.session, self.user.user_id, entry.matter_id)

    # --- loading ---

    def _flush(self) -> None:
        try:
            self.session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise

    def _load(self, entry_id: UUID) -> TimeEntry:
        entry = self.session.get(TimeEntry, entry_id)
        if entry is None:
            raise EntryNotFound
        return entry

    def _load_matter(self, matter_id: UUID) -> Matter:
        matter = self.session.get(Matter, matter_id)
        if matter is None:
            raise NotFound("NOT_FOUND", "That matter does not exist. Pick the matter again.")
        require_matter_access(self.session, self.user.user_id, matter_id)
        return matter

    def _pricing(self, entry: TimeEntry) -> _Pricing:
        matter = self.session.get(Matter, entry.matter_id)
        assert matter is not None
        timekeeper = self.session.get(User, entry.timekeeper_id)
        assert timekeeper is not None
        override = self.session.execute(
            select(MatterTeamMember.rate_override).where(
                MatterTeamMember.matter_id == entry.matter_id,
                MatterTeamMember.user_id == entry.timekeeper_id,
            )
        ).scalar_one_or_none()
        fields = EntryFields(
            matter_id=entry.matter_id,
            client_id=matter.client_id,
            entry_date=entry.entry_date,
            actual_minutes=entry.actual_minutes,
            narrative=entry.narrative,
            task_code=entry.task_code,
            activity_code=entry.activity_code,
            is_billable=entry.is_billable,
            is_travel=entry.is_travel,
        )
        return _Pricing(
            fields,
            load_client_settings(self.session, matter.client_id),
            TimekeeperFacts(timekeeper.user_id, timekeeper.timekeeper_class, timekeeper.default_rate),
            override,
        )

    def _price(
        self,
        entry: TimeEntry,
        rules: list[RateRule],
        overrides: Mapping[str, str] | None = None,
    ) -> PricedEntry:
        ctx = self._pricing(entry)
        try:
            return price(ctx.fields, ctx.settings, rules, ctx.facts, ctx.team_override, overrides)
        except RateError as exc:
            raise AegisError(exc.code, str(exc)) from None

    def _refresh_preview(self, entry: TimeEntry) -> None:
        ctx = self._pricing(entry)
        minutes, flags = preview(ctx.fields, ctx.settings, ctx.facts.timekeeper_class)
        entry.billable_minutes = minutes
        entry.guideline_flags = [flag_json(f) for f in flags]

    # --- JSON ---

    def entry_json(self, entries: Sequence[TimeEntry]) -> list[dict[str, Any]]:
        if not entries:
            return []
        matter_ids = {e.matter_id for e in entries}
        matters = {
            row.matter_id: row
            for row in self.session.execute(
                select(
                    Matter.matter_id,
                    Matter.matter_number,
                    Matter.title,
                    func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
                )
                .join(Client, Client.client_id == Matter.client_id)
                .where(Matter.matter_id.in_(matter_ids))
            )
        }
        timekeeper_ids = {e.timekeeper_id for e in entries}
        names = dict(
            self.session.execute(
                select(User.user_id, User.full_name).where(User.user_id.in_(timekeeper_ids))
            )
            .tuples()
            .all()
        )
        result: list[dict[str, Any]] = []
        for e in entries:
            m = matters[e.matter_id]
            result.append(
                {
                    "entry_id": str(e.entry_id),
                    "matter_id": str(e.matter_id),
                    "matter_number": m.matter_number,
                    "matter_title": m.title,
                    "client_name": m.client_name,
                    "timekeeper_id": str(e.timekeeper_id),
                    "timekeeper_name": names.get(e.timekeeper_id),
                    "entry_date": e.entry_date.isoformat(),
                    "actual_minutes": e.actual_minutes,
                    "billable_minutes": e.billable_minutes,
                    "narrative": e.narrative,
                    "task_code": e.task_code,
                    "activity_code": e.activity_code,
                    "is_billable": e.is_billable,
                    "is_travel": e.is_travel,
                    "status": e.status,
                    "rate": _rate(e.rate),
                    "amount": _money(e.amount),
                    "rate_source": e.rate_source,
                    "guideline_flags": list(e.guideline_flags or []),
                    "override_reason": e.override_reason,
                    "source": e.source,
                }
            )
        return result

    # --- operations ---

    def list_entries(
        self, from_date: date, to_date: date, timekeeper_id: UUID | None = None
    ) -> list[dict[str, Any]]:
        who = timekeeper_id or self.user.user_id
        if who != self.user.user_id and not (
            self._can(Permission.view_all_time) or self._can(Permission.edit_others_time)
        ):
            self._need(Permission.view_all_time, "see other people's time")
        if to_date < from_date:
            raise AegisError("INVALID_RANGE", "The end date is before the start date. Swap the dates.")
        rows = (
            self.session.execute(
                select(TimeEntry)
                .join(Matter, Matter.matter_id == TimeEntry.matter_id)
                .where(
                    TimeEntry.timekeeper_id == who,
                    TimeEntry.entry_date >= from_date,
                    TimeEntry.entry_date <= to_date,
                    visible_matters_clause(self.user.user_id),
                )
                .order_by(TimeEntry.entry_date, TimeEntry.created_at, TimeEntry.entry_id)
            )
            .scalars()
            .all()
        )
        return self.entry_json(rows)

    def create_draft(
        self,
        matter_id: UUID,
        entry_date: date,
        actual_minutes: int,
        narrative: str,
        task_code: str | None = None,
        activity_code: str | None = None,
        is_billable: bool = True,
        is_travel: bool = False,
    ) -> dict[str, Any]:
        self._need(Permission.record_time, "record time")
        self._load_matter(matter_id)
        self._check_minutes(actual_minutes)
        entry = TimeEntry(
            firm_id=self.user.firm_id,
            matter_id=matter_id,
            timekeeper_id=self.user.user_id,
            entry_date=entry_date,
            actual_minutes=actual_minutes,
            billable_minutes=0,
            narrative=narrative,
            task_code=task_code or None,
            activity_code=activity_code or None,
            is_billable=is_billable,
            is_travel=is_travel,
            status="DRAFT",
            source="MANUAL",
            guideline_flags=[],
            created_by=self.user.user_id,
        )
        self._refresh_preview(entry)
        self.session.add(entry)
        self._flush()
        self.session.refresh(entry)
        return self.entry_json([entry])[0]

    @staticmethod
    def _check_minutes(minutes: int) -> None:
        if minutes < 0:
            raise AegisError("INVALID_MINUTES", "Minutes cannot be negative. Enter the time worked.")

    def update_draft(self, entry_id: UUID, changes: Mapping[str, Any]) -> dict[str, Any]:
        entry = self._load(entry_id)
        self._authorize(entry, write=True)
        if entry.status != "DRAFT":
            raise EntryNotDraft(entry.status)
        for name, value in changes.items():
            if name not in EDITABLE_FIELDS:
                raise AegisError("INVALID_FIELD", f"'{name}' cannot be changed on a time entry.")
            if name == "matter_id":
                if value is None:
                    raise AegisError("INVALID_FIELD", "A time entry needs a matter.")
                self._load_matter(value)
            elif name == "actual_minutes":
                self._check_minutes(value)
            elif name in ("task_code", "activity_code"):
                value = value or None
            elif value is None:
                raise AegisError("INVALID_FIELD", f"'{name}' cannot be empty.")
            setattr(entry, name, value)
        self._refresh_preview(entry)
        self._flush()
        self.session.refresh(entry)
        return self.entry_json([entry])[0]

    def delete_draft(self, entry_id: UUID) -> None:
        entry = self._load(entry_id)
        self._authorize(entry, write=True)
        if entry.status != "DRAFT":
            raise EntryNotDraft(entry.status)
        self.session.delete(entry)
        self._flush()

    def check(self, entry_id: UUID) -> PricedEntry:
        entry = self._load(entry_id)
        self._authorize(entry, write=False)
        if entry.status != "DRAFT":
            raise EntryNotDraft(entry.status)
        return self._price(entry, firm_rate_rules(self.session))

    def _release_one(
        self, entry: TimeEntry, rules: list[RateRule], overrides: Mapping[str, str]
    ) -> None:
        priced = self._price(entry, rules, overrides)
        entry.guideline_flags = [flag_json(f) for f in priced.flags]
        if not priced.can_release:
            raise GuidelineBlock(priced.flags)
        entry.billable_minutes = priced.billable_minutes
        entry.rate = priced.rate
        entry.amount = priced.amount
        entry.rate_source = priced.rate_source
        entry.rounding = priced.rounding_dict
        entry.override_reason = priced.override_reason
        entry.status = "RELEASED"
        entry.released_at = datetime.now(UTC)
        entry.released_by = self.user.user_id

    def release(
        self,
        entry_ids: Sequence[UUID],
        overrides: Mapping[Any, Mapping[str, str]] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Release the user's own drafts. Returns (released entries, blocked entries with flags)."""
        self._need(Permission.release_own_time, "release time")
        by_entry = {str(k): v for k, v in (overrides or {}).items()}
        rules = firm_rate_rules(self.session)
        released: list[TimeEntry] = []
        blocked: list[dict[str, Any]] = []
        for entry_id in dict.fromkeys(entry_ids):
            entry = self._load(entry_id)
            if entry.timekeeper_id != self.user.user_id:
                raise PermissionDenied(
                    "PERMISSION_DENIED",
                    "You can only release your own time. Ask its owner to release it.",
                )
            require_matter_access(self.session, self.user.user_id, entry.matter_id)
            if entry.status != "DRAFT":
                raise EntryNotDraft(entry.status)
            try:
                with self.session.begin_nested():
                    self._release_one(entry, rules, by_entry.get(str(entry_id), {}))
                    self._flush()
            except GuidelineBlock as exc:
                self.session.refresh(entry)
                blocked.append({"entry_id": str(entry_id), "flags": [flag_json(f) for f in exc.flags]})
                continue
            released.append(entry)
        for entry in released:
            self.session.refresh(entry)
        return self.entry_json(released), blocked

    def release_day(self, day: date) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        self._need(Permission.release_own_time, "release time")
        ids = (
            self.session.execute(
                select(TimeEntry.entry_id)
                .join(Matter, Matter.matter_id == TimeEntry.matter_id)
                .where(
                    TimeEntry.timekeeper_id == self.user.user_id,
                    TimeEntry.entry_date == day,
                    TimeEntry.status == "DRAFT",
                    visible_matters_clause(self.user.user_id),
                )
                .order_by(TimeEntry.created_at, TimeEntry.entry_id)
            )
            .scalars()
            .all()
        )
        return self.release(list(ids))

    def matter_search(self, q: str, limit: int = 20) -> list[dict[str, Any]]:
        """Open matters the user may use; their own team's first; matches number, title or client."""
        client_name = func.coalesce(Client.display_name, Client.legal_name)
        on_team = exists().where(
            MatterTeamMember.matter_id == Matter.matter_id, MatterTeamMember.user_id == self.user.user_id
        )
        stmt = (
            select(
                Matter.matter_id,
                Matter.matter_number,
                Matter.title,
                client_name.label("client_name"),
                Matter.practice_area,
                on_team.label("is_my_team"),
            )
            .join(Client, Client.client_id == Matter.client_id)
            .where(Matter.status == "OPEN", visible_matters_clause(self.user.user_id))
        )
        text = q.strip()
        if text:
            pattern = _like(text)
            stmt = stmt.where(
                or_(
                    Matter.matter_number.ilike(pattern, escape="\\"),
                    Matter.title.ilike(pattern, escape="\\"),
                    client_name.ilike(pattern, escape="\\"),
                    Client.legal_name.ilike(pattern, escape="\\"),
                )
            )
        stmt = stmt.order_by(on_team.desc(), Matter.matter_number).limit(max(1, min(limit, 200)))
        return [
            {
                "matter_id": str(row.matter_id),
                "matter_number": row.matter_number,
                "title": row.title,
                "client_name": row.client_name,
                "practice_area": row.practice_area,
                "is_my_team": bool(row.is_my_team),
            }
            for row in self.session.execute(stmt)
        ]
