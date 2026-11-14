"""Time capture tables: time entries, timers and activity signals (migration 0004).

Time is stored in whole minutes. A guard trigger on ``time_entries`` refuses changes to billed
time (``ENTRY_BILLED``), deletes of anything but draft time (``ENTRY_NOT_DRAFT``) and time dated
in a locked accounting period (``PERIOD_LOCKED``).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import (
    LegacyMixin,
    created_at_col,
    firm_fk,
    fk,
    in_list,
    updated_at_col,
    uuid_pk,
)

TIME_STATUS = ("DRAFT", "RELEASED", "BILLED", "WRITTEN_OFF")
TIME_SOURCE = ("MANUAL", "TIMER", "SUGGESTION", "IMPORT", "DEMO")
TIMER_STATE = ("RUNNING", "PAUSED", "STOPPED")
SIGNAL_SOURCE = ("EMAIL", "DOCUMENT", "CALENDAR", "DEADLINE", "CALL")
SIGNAL_STATUS = ("OPEN", "ACCEPTED", "MERGED", "DISMISSED")


class TimeEntry(LegacyMixin, Base):
    """Time worked on a matter. Draft until released; released time carries its rate and amount."""

    __tablename__ = "time_entries"
    __table_args__ = (
        CheckConstraint("actual_minutes >= 0", name="actual_minutes"),
        CheckConstraint("billable_minutes >= 0", name="billable_minutes"),
        CheckConstraint(in_list("status", TIME_STATUS), name="status"),
        CheckConstraint(in_list("source", TIME_SOURCE), name="source"),
        CheckConstraint(
            "status = 'DRAFT' OR (released_at IS NOT NULL AND released_by IS NOT NULL "
            "AND rate IS NOT NULL AND amount IS NOT NULL)",
            name="released_state",
        ),
        Index("time_entries_firm_timekeeper_date_idx", "firm_id", "timekeeper_id", "entry_date"),
        Index("time_entries_firm_matter_status_idx", "firm_id", "matter_id", "status"),
        Index(
            "time_entries_legacy_idx",
            "firm_id",
            "legacy_source",
            "legacy_id",
            unique=True,
            postgresql_where=text("legacy_id IS NOT NULL"),
        ),
    )

    entry_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    timekeeper_id: Mapped[uuid.UUID] = fk("users.user_id")
    entry_date: Mapped[date] = mapped_column(Date)
    actual_minutes: Mapped[int] = mapped_column(Integer)
    billable_minutes: Mapped[int] = mapped_column(Integer)
    narrative: Mapped[str] = mapped_column(Text)
    task_code: Mapped[str | None] = mapped_column(String(10))
    activity_code: Mapped[str | None] = mapped_column(String(10))
    is_billable: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    is_travel: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'DRAFT'"))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    rate_source: Mapped[str | None] = mapped_column(Text)
    rounding: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    guideline_flags: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    override_reason: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), server_default=text("'MANUAL'"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Timer(Base):
    """A running, paused or stopped stopwatch. A user has at most one running timer."""

    __tablename__ = "timers"
    __table_args__ = (
        CheckConstraint(in_list("state", TIMER_STATE), name="state"),
        CheckConstraint("(state = 'RUNNING') = (started_at IS NOT NULL)", name="started_at"),
        CheckConstraint("accumulated_seconds >= 0", name="accumulated_seconds"),
        Index("timers_firm_user_idx", "firm_id", "user_id"),
        Index(
            "timers_one_running_idx",
            "user_id",
            unique=True,
            postgresql_where=text("state = 'RUNNING'"),
        ),
    )

    timer_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID] = fk("users.user_id")
    matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    narrative: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(30))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accumulated_seconds: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    entry_id: Mapped[uuid.UUID | None] = fk("time_entries.entry_id", nullable=True)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class ActivitySignal(Base):
    """Something the user did (an email, a document, a call) that may become a time entry."""

    __tablename__ = "activity_signals"
    __table_args__ = (
        CheckConstraint(in_list("source", SIGNAL_SOURCE), name="source"),
        CheckConstraint(in_list("status", SIGNAL_STATUS), name="status"),
        CheckConstraint("measured_minutes >= 0", name="measured_minutes"),
        Index("activity_signals_firm_user_status_idx", "firm_id", "user_id", "status", "occurred_at"),
    )

    signal_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID] = fk("users.user_id")
    matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    source: Mapped[str] = mapped_column(String(30))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    measured_minutes: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str | None] = mapped_column(Text)
    suggested_narrative: Mapped[str | None] = mapped_column(Text)
    suggested_task_code: Mapped[str | None] = mapped_column(String(10))
    suggested_activity_code: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(30), server_default=text("'OPEN'"))
    entry_id: Mapped[uuid.UUID | None] = fk("time_entries.entry_id", nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
