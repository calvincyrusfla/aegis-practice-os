"""Deadline tables (0014): trigger events, deadlines, verifications, change log, calendar.

Guards live in the database: a deadline closes once, a second person verifies it, and the
verification rows, the change log and the calendar sync log are insert-only. The rule set is the
"Sample rules (demo)" and is never presented as real law.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

EVENT_TYPE = (
    "TRIAL_DATE",
    "COMPLAINT_SERVED",
    "AMENDED_COMPLAINT_SERVED",
    "MOTION_SERVED",
    "DISCOVERY_SERVED",
)
COURT_CODE = ("WM_CIRCUIT_BAYVIEW", "WM_DISTRICT")
DEADLINE_SOURCE = ("RULE", "MANUAL")
DEADLINE_STATUS = ("OPEN", "COMPLETE", "CANCELLED")
VERIFICATION_STATUS = ("UNVERIFIED", "VERIFIED", "DISPUTED")
VERIFICATION_OUTCOME = ("CONFIRMED", "DISPUTED")
CHANGE_REASON = ("CASCADE", "OVERRIDE", "MANUAL_EDIT")
CALENDAR_KIND = ("HEARING", "MEETING", "CALL", "OTHER")
SYNC_OBJECT_KIND = ("DEADLINE", "MATTER_EVENT", "CALENDAR_EVENT")
SYNC_ACTION = ("CREATE", "UPDATE", "DELETE")


class MatterEvent(Base):
    """A trigger event on a matter (a service date, a trial date) that deadlines are counted from."""

    __tablename__ = "matter_events"
    __table_args__ = (
        CheckConstraint(in_list("event_type", EVENT_TYPE), name="event_type"),
        CheckConstraint(in_list("court_code", COURT_CODE), name="court_code"),
        Index(
            "matter_events_one_trial_date_idx",
            "matter_id",
            unique=True,
            postgresql_where=text("event_type = 'TRIAL_DATE'"),
        ),
        Index("matter_events_firm_matter_idx", "firm_id", "matter_id"),
    )

    event_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    event_type: Mapped[str] = mapped_column(String(40))
    court_code: Mapped[str] = mapped_column(String(40))
    event_date: Mapped[date] = mapped_column(Date)
    subject: Mapped[str | None] = mapped_column(String(200))
    rule_set_code: Mapped[str] = mapped_column(String(40), server_default=text("'WM-SAMPLE-2026'"))
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class Deadline(Base):
    """A due date on a matter, from a rule or by hand. ``verification_status`` is set by a trigger."""

    __tablename__ = "deadlines"
    __table_args__ = (
        CheckConstraint(in_list("source", DEADLINE_SOURCE), name="source"),
        CheckConstraint(in_list("status", DEADLINE_STATUS), name="status"),
        CheckConstraint(in_list("verification_status", VERIFICATION_STATUS), name="verification_status"),
        CheckConstraint(
            "source <> 'RULE' OR ("
            "event_id IS NOT NULL AND rule_set_code IS NOT NULL AND rule_code IS NOT NULL "
            "AND court_code IS NOT NULL AND computed_due_date IS NOT NULL)",
            name="rule_fields",
        ),
        CheckConstraint(
            "source <> 'MANUAL' OR (event_id IS NULL AND rule_code IS NULL AND computed_due_date IS NULL)",
            name="manual_fields",
        ),
        CheckConstraint(
            "source <> 'RULE' OR due_date = computed_due_date OR override_reason IS NOT NULL",
            name="override_reason",
        ),
        CheckConstraint(
            "(completed_at IS NOT NULL) = (status = 'COMPLETE') "
            "AND (completed_by IS NOT NULL) = (status = 'COMPLETE')",
            name="completed",
        ),
        CheckConstraint("(cancel_reason IS NOT NULL) = (status = 'CANCELLED')", name="cancel_reason"),
        Index("deadlines_firm_due_date_idx", "firm_id", "due_date"),
        Index("deadlines_event_idx", "event_id"),
    )

    deadline_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID] = fk("matters.matter_id")
    title: Mapped[str] = mapped_column(String(200))
    due_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(10))
    event_id: Mapped[uuid.UUID | None] = fk("matter_events.event_id", nullable=True)
    rule_set_code: Mapped[str | None] = mapped_column(String(40))
    rule_code: Mapped[str | None] = mapped_column(String(40))
    court_code: Mapped[str | None] = mapped_column(String(40))
    computed_due_date: Mapped[date | None] = mapped_column(Date)
    explanation: Mapped[str | None] = mapped_column(Text)
    override_reason: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    calculated_by: Mapped[uuid.UUID] = fk("users.user_id")
    status: Mapped[str] = mapped_column(String(10), server_default=text("'OPEN'"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[uuid.UUID | None] = fk("users.user_id", nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    verification_status: Mapped[str] = mapped_column(String(12), server_default=text("'UNVERIFIED'"))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class DeadlineVerification(Base):
    """A second person's check of a deadline. Insert-only (``VERIFICATION_IMMUTABLE``)."""

    __tablename__ = "deadline_verifications"
    __table_args__ = (
        CheckConstraint(in_list("outcome", VERIFICATION_OUTCOME), name="outcome"),
        CheckConstraint("outcome <> 'DISPUTED' OR note IS NOT NULL", name="note"),
        Index("deadline_verifications_firm_deadline_idx", "firm_id", "deadline_id"),
    )

    verification_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    deadline_id: Mapped[uuid.UUID] = fk("deadlines.deadline_id")
    verified_by: Mapped[uuid.UUID] = fk("users.user_id")
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    checked_due_date: Mapped[date] = mapped_column(Date)
    outcome: Mapped[str] = mapped_column(String(10))
    note: Mapped[str | None] = mapped_column(Text)


class DeadlineChange(Base):
    """One move of a deadline's due date. Insert-only (``CHANGE_LOG_IMMUTABLE``)."""

    __tablename__ = "deadline_changes"
    __table_args__ = (
        CheckConstraint(in_list("reason", CHANGE_REASON), name="reason"),
        Index("deadline_changes_firm_deadline_idx", "firm_id", "deadline_id"),
    )

    change_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    deadline_id: Mapped[uuid.UUID] = fk("deadlines.deadline_id")
    event_id: Mapped[uuid.UUID | None] = fk("matter_events.event_id", nullable=True)
    old_due_date: Mapped[date] = mapped_column(Date)
    new_due_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID] = fk("users.user_id")
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class CalendarEvent(Base):
    """A hearing, meeting, call or other entry on a user's calendar."""

    __tablename__ = "calendar_events"
    __table_args__ = (
        CheckConstraint(in_list("kind", CALENDAR_KIND), name="kind"),
        CheckConstraint("ends_at >= starts_at", name="ends_at"),
        Index("calendar_events_firm_starts_idx", "firm_id", "starts_at"),
    )

    calendar_event_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    matter_id: Mapped[uuid.UUID | None] = fk("matters.matter_id", nullable=True)
    owner_user_id: Mapped[uuid.UUID] = fk("users.user_id")
    kind: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    all_day: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    location: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()


class CalendarSyncLog(Base):
    """What would have been sent to a calendar provider. Insert-only (``SYNC_LOG_IMMUTABLE``)."""

    __tablename__ = "calendar_sync_log"
    __table_args__ = (
        CheckConstraint(in_list("object_kind", SYNC_OBJECT_KIND), name="object_kind"),
        CheckConstraint(in_list("action", SYNC_ACTION), name="action"),
        Index("calendar_sync_log_firm_logged_idx", "firm_id", "logged_at"),
    )

    log_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    object_kind: Mapped[str] = mapped_column(String(20))
    object_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(10))
    summary: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(20), server_default=text("'SIMULATED'"))
    logged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
