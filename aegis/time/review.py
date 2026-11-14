"""The Time Review inbox: a user's open suggestions and draft entries for a day.

Accepting a suggestion makes one DRAFT time entry; merging several suggestions makes one draft
with their minutes added; dismissing marks the suggestion DISMISSED. Releasing the day is done
by the time entries service, not here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, is_walled, require_matter_access
from aegis.core.timeunits import FIRM_DEFAULT_RULE, RoundingRule, billable_minutes
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.billing_setup import ClientBillingSettings
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm
from aegis.models.time import ActivitySignal, TimeEntry
from aegis.web.session import SessionUser

TARGET_MINUTES = 450  # 7.5 hours for timekeepers


@dataclass(frozen=True)
class SignalView:
    signal_id: uuid.UUID
    source: str
    occurred_at: datetime
    measured_minutes: int | None
    title: str
    detail: str | None
    matter_id: uuid.UUID | None
    matter_number: str | None
    matter_title: str | None
    client_name: str | None
    suggested_narrative: str | None
    suggested_task_code: str | None
    suggested_activity_code: str | None
    status: str


@dataclass(frozen=True)
class DraftView:
    entry_id: uuid.UUID
    matter_id: uuid.UUID
    matter_number: str
    matter_title: str
    client_name: str
    actual_minutes: int
    billable_minutes: int
    narrative: str
    task_code: str | None
    activity_code: str | None
    flag_count: int
    block_count: int


@dataclass(frozen=True)
class ReviewDay:
    date: date
    released_minutes: int
    draft_minutes: int
    target_minutes: int
    suggestions: list[SignalView]
    drafts: list[DraftView]


def _client_name(client: Client) -> str:
    return client.display_name or client.legal_name


class ReviewService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user
        self._tz: ZoneInfo | None = None

    # --- helpers ---

    def _require_permission(self) -> None:
        if Permission.record_time not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to record time. Ask a managing partner to change your role.",
            )

    def _firm_tz(self) -> ZoneInfo:
        if self._tz is None:
            name = self.session.execute(
                select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
            ).scalar_one_or_none()
            self._tz = ZoneInfo(name or "America/New_York")
        return self._tz

    def today(self) -> date:
        """Today's date in the firm time zone."""
        return datetime.now(UTC).astimezone(self._firm_tz()).date()

    def _local_date(self, instant: datetime) -> date:
        return instant.astimezone(self._firm_tz()).date()

    def _own_signal(self, signal_id: uuid.UUID) -> ActivitySignal:
        signal = self.session.execute(
            select(ActivitySignal)
            .where(ActivitySignal.signal_id == signal_id, ActivitySignal.user_id == self.user.user_id)
            .with_for_update()
        ).scalar_one_or_none()
        if signal is None:
            raise NotFound("NOT_FOUND", "That suggestion does not exist.")
        if signal.matter_id is not None and is_walled(self.session, self.user.user_id, signal.matter_id):
            raise NotFound("NOT_FOUND", "That suggestion does not exist.")
        return signal

    def _open_signal(self, signal_id: uuid.UUID) -> ActivitySignal:
        signal = self._own_signal(signal_id)
        if signal.status != "OPEN":
            raise AegisError(
                "SUGGESTION_DECIDED",
                "This suggestion has already been decided. Reload the review list.",
            )
        return signal

    def _matter(self, matter_id: uuid.UUID) -> Matter:
        matter = self.session.get(Matter, matter_id)
        if matter is None or matter.firm_id != self.user.firm_id:
            raise NotFound("NOT_FOUND", "That matter does not exist.")
        require_matter_access(self.session, self.user.user_id, matter_id)
        return matter

    def _rounding(self, client_id: uuid.UUID) -> RoundingRule:
        row = self.session.get(ClientBillingSettings, client_id)
        if row is None:
            return FIRM_DEFAULT_RULE
        mode = cast(Literal["up", "nearest", "down"], row.rounding_mode.lower())
        return RoundingRule(row.rounding_increment_minutes, mode, row.minimum_minutes)

    def _new_draft(
        self,
        matter: Matter,
        entry_date: date,
        minutes: int,
        narrative: str,
        task_code: str | None,
        activity_code: str | None,
    ) -> TimeEntry:
        if not narrative.strip():
            raise AegisError("NARRATIVE_REQUIRED", "Write a narrative describing the work before accepting.")
        if minutes <= 0:
            raise AegisError(
                "MINUTES_REQUIRED", "Enter the minutes worked (more than zero) before accepting."
            )
        entry = TimeEntry(
            firm_id=self.user.firm_id,
            matter_id=matter.matter_id,
            timekeeper_id=self.user.user_id,
            entry_date=entry_date,
            actual_minutes=minutes,
            billable_minutes=billable_minutes(minutes, self._rounding(matter.client_id)),
            narrative=narrative.strip(),
            task_code=task_code or None,
            activity_code=activity_code or None,
            is_billable=True,
            is_travel=False,
            status="DRAFT",
            guideline_flags=[],
            source="SUGGESTION",
            created_by=self.user.user_id,
        )
        self.session.add(entry)
        self.session.flush()
        return entry

    def _decide(self, signal: ActivitySignal, status: str, entry_id: uuid.UUID | None) -> None:
        signal.status = status
        signal.entry_id = entry_id
        signal.decided_at = datetime.now(UTC)
        self.session.flush()

    # --- queries ---

    def day(self, on: date) -> ReviewDay:
        self._require_permission()
        tz = self._firm_tz()
        start = datetime(on.year, on.month, on.day, tzinfo=tz)
        end_day = date.fromordinal(on.toordinal() + 1)
        end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=tz)

        signal_rows = self.session.execute(
            select(ActivitySignal, Matter, Client)
            .outerjoin(Matter, Matter.matter_id == ActivitySignal.matter_id)
            .outerjoin(Client, Client.client_id == Matter.client_id)
            .where(
                ActivitySignal.user_id == self.user.user_id,
                ActivitySignal.status == "OPEN",
                ActivitySignal.occurred_at >= start,
                ActivitySignal.occurred_at < end,
            )
            .order_by(ActivitySignal.occurred_at, ActivitySignal.signal_id)
        ).all()
        suggestions: list[SignalView] = []
        for signal, matter, client in signal_rows:
            if matter is not None and is_walled(self.session, self.user.user_id, matter.matter_id):
                continue
            suggestions.append(signal_view(signal, matter, client))

        entry_rows = self.session.execute(
            select(TimeEntry, Matter, Client)
            .join(Matter, Matter.matter_id == TimeEntry.matter_id)
            .join(Client, Client.client_id == Matter.client_id)
            .where(
                TimeEntry.timekeeper_id == self.user.user_id,
                TimeEntry.entry_date == on,
                TimeEntry.status.in_(("DRAFT", "RELEASED")),
            )
            .order_by(TimeEntry.created_at, TimeEntry.entry_id)
        ).all()
        released = 0
        draft_total = 0
        drafts: list[DraftView] = []
        for entry, matter, client in entry_rows:
            if entry.status == "RELEASED":
                released += entry.billable_minutes
                continue
            draft_total += entry.billable_minutes
            flags = [f for f in (entry.guideline_flags or []) if isinstance(f, dict)]
            drafts.append(
                DraftView(
                    entry_id=entry.entry_id,
                    matter_id=matter.matter_id,
                    matter_number=matter.matter_number,
                    matter_title=matter.title,
                    client_name=_client_name(client),
                    actual_minutes=entry.actual_minutes,
                    billable_minutes=entry.billable_minutes,
                    narrative=entry.narrative,
                    task_code=entry.task_code,
                    activity_code=entry.activity_code,
                    flag_count=len(flags),
                    block_count=sum(1 for f in flags if f.get("severity") == "BLOCK"),
                )
            )
        return ReviewDay(
            date=on,
            released_minutes=released,
            draft_minutes=draft_total,
            target_minutes=TARGET_MINUTES,
            suggestions=suggestions,
            drafts=drafts,
        )

    # --- decisions ---

    def accept(
        self,
        signal_id: uuid.UUID,
        matter_id: uuid.UUID | None = None,
        narrative: str | None = None,
        minutes: int | None = None,
        task_code: str | None = None,
        activity_code: str | None = None,
    ) -> uuid.UUID:
        self._require_permission()
        signal = self._open_signal(signal_id)
        target = matter_id or signal.matter_id
        if target is None:
            raise AegisError("MATTER_REQUIRED", "Choose a matter for this suggestion before accepting it.")
        matter = self._matter(target)
        entry = self._new_draft(
            matter,
            self._local_date(signal.occurred_at),
            minutes if minutes is not None else (signal.measured_minutes or 0),
            narrative if narrative is not None else (signal.suggested_narrative or ""),
            task_code if task_code is not None else signal.suggested_task_code,
            activity_code if activity_code is not None else signal.suggested_activity_code,
        )
        if signal.matter_id != matter.matter_id:
            signal.matter_id = matter.matter_id
        self._decide(signal, "ACCEPTED", entry.entry_id)
        return entry.entry_id

    def merge(
        self,
        signal_ids: list[uuid.UUID],
        matter_id: uuid.UUID | None,
        narrative: str,
        task_code: str | None = None,
        activity_code: str | None = None,
    ) -> uuid.UUID:
        self._require_permission()
        unique_ids = list(dict.fromkeys(signal_ids))
        if not unique_ids:
            raise AegisError("SIGNALS_REQUIRED", "Choose at least one suggestion to merge.")
        signals = [self._open_signal(signal_id) for signal_id in sorted(unique_ids)]
        if matter_id is None:
            raise AegisError("MATTER_REQUIRED", "Choose a matter for the merged entry.")
        matter = self._matter(matter_id)
        total = sum(s.measured_minutes or 0 for s in signals)
        first = min(signals, key=lambda s: s.occurred_at)
        entry = self._new_draft(
            matter, self._local_date(first.occurred_at), total, narrative, task_code, activity_code
        )
        for signal in signals:
            self._decide(signal, "MERGED", entry.entry_id)
        return entry.entry_id

    def dismiss(self, signal_id: uuid.UUID) -> None:
        self._require_permission()
        signal = self._open_signal(signal_id)
        self._decide(signal, "DISMISSED", None)


def signal_view(signal: ActivitySignal, matter: Matter | None, client: Client | None) -> SignalView:
    return SignalView(
        signal_id=signal.signal_id,
        source=signal.source,
        occurred_at=signal.occurred_at,
        measured_minutes=signal.measured_minutes,
        title=signal.title,
        detail=signal.detail,
        matter_id=signal.matter_id,
        matter_number=matter.matter_number if matter is not None else None,
        matter_title=matter.title if matter is not None else None,
        client_name=_client_name(client) if client is not None else None,
        suggested_narrative=signal.suggested_narrative,
        suggested_task_code=signal.suggested_task_code,
        suggested_activity_code=signal.suggested_activity_code,
        status=signal.status,
    )


__all__ = [
    "TARGET_MINUTES",
    "DraftView",
    "ReviewDay",
    "ReviewService",
    "SignalView",
    "signal_view",
]
