"""Timers: start, pause, resume, switch and stop a stopwatch into a draft time entry.

A user has at most one running timer: starting or resuming one pauses the running one first.
All instants come from the database clock (``now()``), never from the application server.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, require_matter_access
from aegis.core.timeunits import FIRM_DEFAULT_RULE, RoundingRule, billable_minutes, minutes_from_seconds
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.billing_setup import ClientBillingSettings
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm
from aegis.models.time import TimeEntry, Timer
from aegis.web.session import SessionUser

RUNNING: Final = "RUNNING"
PAUSED: Final = "PAUSED"
STOPPED: Final = "STOPPED"


class _Unset:
    """Marks an argument that was not given (as opposed to an explicit None)."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Final = _Unset()

_MODES: Final[dict[str, Literal["up", "nearest", "down"]]] = {
    "up": "up",
    "nearest": "nearest",
    "down": "down",
}


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def elapsed_seconds(timer: Timer, now: datetime) -> int:
    """Accumulated seconds plus the time since ``started_at`` while running."""
    total = timer.accumulated_seconds or 0
    if timer.state == RUNNING and timer.started_at is not None:
        total += max(0, int((now - timer.started_at).total_seconds()))
    return total


def rounding_rule_for_matter(session: Session, matter_id: UUID) -> RoundingRule:
    """The client's rounding rule for the matter, or the firm default when the client has none."""
    row = session.execute(
        select(
            ClientBillingSettings.rounding_increment_minutes,
            ClientBillingSettings.rounding_mode,
            ClientBillingSettings.minimum_minutes,
        )
        .join(Matter, Matter.client_id == ClientBillingSettings.client_id)
        .where(Matter.matter_id == matter_id)
    ).one_or_none()
    if row is None:
        return FIRM_DEFAULT_RULE
    mode = _MODES.get(str(row.rounding_mode).lower())
    if mode is None:
        return FIRM_DEFAULT_RULE
    return RoundingRule(int(row.rounding_increment_minutes), mode, int(row.minimum_minutes))


class TimerService:
    """Timer operations for the signed-in user, on that user's own timers only."""

    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def now(self) -> datetime:
        value: datetime = self.session.execute(select(func.now())).scalar_one()
        return value

    def _require_record_time(self) -> None:
        if Permission.record_time not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to record time. Ask a managing partner to change your role.",
            )

    def _get(self, timer_id: UUID) -> Timer:
        timer: Timer | None = self.session.execute(
            select(Timer).where(Timer.timer_id == timer_id, Timer.user_id == self.user.user_id)
        ).scalar_one_or_none()
        if timer is None:
            raise NotFound("TIMER_NOT_FOUND", "That timer does not exist, or it is not yours.")
        return timer

    def _check_matter(self, matter_id: UUID) -> None:
        found = self.session.execute(
            select(Matter.matter_id).where(Matter.matter_id == matter_id)
        ).scalar_one_or_none()
        if found is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist.")
        require_matter_access(self.session, self.user.user_id, matter_id)

    def _require_open(self, timer: Timer) -> None:
        if timer.state == STOPPED:
            raise AegisError("TIMER_STOPPED", "This timer has already been stopped into a time entry.")

    def _pause(self, timer: Timer, now: datetime) -> None:
        if timer.state != RUNNING:
            return
        timer.accumulated_seconds = elapsed_seconds(timer, now)
        timer.state = PAUSED
        timer.started_at = None

    def _pause_running(self, now: datetime, except_id: UUID | None = None) -> None:
        running = self.current()
        if running is not None and running.timer_id != except_id:
            self._pause(running, now)
            self.session.flush()

    def firm_today(self) -> date:
        tz = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        value: date = self.session.execute(
            text("SELECT (now() AT TIME ZONE :tz)::date"), {"tz": tz or "America/New_York"}
        ).scalar_one()
        return value

    # --- queries ---

    def current(self) -> Timer | None:
        """The user's running timer, if any."""
        timer: Timer | None = self.session.execute(
            select(Timer).where(Timer.user_id == self.user.user_id, Timer.state == RUNNING)
        ).scalar_one_or_none()
        return timer

    def list_paused(self) -> list[Timer]:
        return list(
            self.session.execute(
                select(Timer)
                .where(Timer.user_id == self.user.user_id, Timer.state == PAUSED)
                .order_by(Timer.updated_at.desc(), Timer.created_at.desc())
            ).scalars()
        )

    def list_open(self) -> list[Timer]:
        """The running timer (first) and the paused ones."""
        running = self.current()
        return ([running] if running is not None else []) + self.list_paused()

    # --- commands ---

    def start(self, matter_id: UUID | None = None, narrative: str | None = None) -> Timer:
        self._require_record_time()
        if matter_id is not None:
            self._check_matter(matter_id)
        now = self.now()
        self._pause_running(now)
        timer = Timer(
            firm_id=self.user.firm_id,
            user_id=self.user.user_id,
            matter_id=matter_id,
            narrative=narrative,
            state=RUNNING,
            started_at=now,
            accumulated_seconds=0,
        )
        self.session.add(timer)
        self.session.flush()
        return timer

    def pause(self, timer_id: UUID) -> Timer:
        timer = self._get(timer_id)
        self._require_open(timer)
        self._pause(timer, self.now())
        self.session.flush()
        return timer

    def resume(self, timer_id: UUID) -> Timer:
        self._require_record_time()
        timer = self._get(timer_id)
        self._require_open(timer)
        if timer.state == RUNNING:
            return timer
        if timer.matter_id is not None:
            require_matter_access(self.session, self.user.user_id, timer.matter_id)
        now = self.now()
        self._pause_running(now, except_id=timer.timer_id)
        timer.state = RUNNING
        timer.started_at = now
        self.session.flush()
        return timer

    def update(
        self,
        timer_id: UUID,
        matter_id: UUID | None | _Unset = UNSET,
        narrative: str | None | _Unset = UNSET,
    ) -> Timer:
        timer = self._get(timer_id)
        self._require_open(timer)
        if not isinstance(matter_id, _Unset):
            if matter_id is not None:
                self._check_matter(matter_id)
            timer.matter_id = matter_id
        if not isinstance(narrative, _Unset):
            timer.narrative = narrative
        self.session.flush()
        return timer

    def stop(self, timer_id: UUID, entry_date: date | None = None) -> tuple[Timer, UUID]:
        """Stop the timer into a DRAFT time entry and return the timer and the new entry id."""
        self._require_record_time()
        timer = self._get(timer_id)
        self._require_open(timer)
        if timer.matter_id is None:
            raise AegisError(
                "MATTER_REQUIRED", "Choose a matter for this timer before stopping it into a time entry."
            )
        matter_id = timer.matter_id
        require_matter_access(self.session, self.user.user_id, matter_id)
        now = self.now()
        seconds = elapsed_seconds(timer, now)
        actual = minutes_from_seconds(seconds)
        rule = rounding_rule_for_matter(self.session, matter_id)
        billable = billable_minutes(actual, rule)
        entry = TimeEntry(
            firm_id=self.user.firm_id,
            matter_id=matter_id,
            timekeeper_id=self.user.user_id,
            entry_date=entry_date if entry_date is not None else self.firm_today(),
            actual_minutes=actual,
            billable_minutes=billable,
            narrative=timer.narrative or "",
            status="DRAFT",
            source="TIMER",
            rounding={
                "increment_minutes": rule.increment_minutes,
                "mode": rule.mode,
                "minimum_minutes": rule.minimum_minutes,
                "timer_seconds": seconds,
            },
            created_by=self.user.user_id,
        )
        self.session.add(entry)
        self.session.flush()
        timer.accumulated_seconds = seconds
        timer.state = STOPPED
        timer.started_at = None
        timer.entry_id = entry.entry_id
        self.session.flush()
        return timer, entry.entry_id

    def discard(self, timer_id: UUID) -> None:
        timer = self._get(timer_id)
        if timer.entry_id is not None or timer.state == STOPPED:
            raise AegisError(
                "TIMER_STOPPED", "This timer was stopped into a time entry; change the entry instead."
            )
        self.session.delete(timer)
        self.session.flush()

    # --- JSON ---

    def to_json(self, timer: Timer, now: datetime | None = None) -> dict[str, Any]:
        now = now if now is not None else self.now()
        matter_number: str | None = None
        matter_title: str | None = None
        client_name: str | None = None
        if timer.matter_id is not None:
            row = self.session.execute(
                select(Matter.matter_number, Matter.title, Client.display_name, Client.legal_name)
                .join(Client, Client.client_id == Matter.client_id)
                .where(Matter.matter_id == timer.matter_id)
            ).one_or_none()
            if row is not None:
                matter_number = row.matter_number
                matter_title = row.title
                client_name = row.display_name or row.legal_name
        return {
            "timer_id": str(timer.timer_id),
            "matter_id": None if timer.matter_id is None else str(timer.matter_id),
            "matter_number": matter_number,
            "matter_title": matter_title,
            "client_name": client_name,
            "narrative": timer.narrative,
            "state": timer.state,
            "elapsed_seconds": elapsed_seconds(timer, now),
            "started_at": _iso_utc(timer.started_at),
        }
