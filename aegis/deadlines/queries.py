"""Reading deadlines and trigger events: lists, filters and the detail of one deadline.

Every list is limited to the matters the user may see: never a matter an ethical wall screens
from them, and only the matters they are on unless they hold ``view_all_matters``. A matter or
deadline the user may not see answers ``*_NOT_FOUND``, as if it did not exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, aliased

from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.deadlines.rules import COURTS, RULE_SET_LABEL
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models import deadlines as tables
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.web.session import SessionUser

DeadlineRow = tables.Deadline
ChangeRow = tables.DeadlineChange
VerificationRow = tables.DeadlineVerification
EventRow = tables.MatterEvent
DEADLINE_STATUS = tables.DEADLINE_STATUS
VERIFICATION_STATUS = tables.VERIFICATION_STATUS

__all__ = [
    "Deadline",
    "DeadlineChange",
    "DeadlineDetail",
    "DeadlineQueries",
    "DeadlineVerification",
    "MatterEvent",
]

# The table stores CONFIRMED; the API shape (docs/api-deadlines.md) calls it VERIFIED.
_OUTCOME_NAMES = {"CONFIRMED": "VERIFIED", "DISPUTED": "DISPUTED"}


@dataclass(frozen=True)
class Deadline:
    deadline_id: UUID
    matter_id: UUID
    matter_number: str
    matter_title: str
    client_name: str
    title: str
    due_date: date
    source: str
    event_id: UUID | None
    event_type: str | None
    rule_set_code: str | None
    rule_code: str | None
    court_code: str | None
    court_name: str | None
    computed_due_date: date | None
    explanation: str | None
    override_reason: str | None
    assigned_to: UUID | None
    assigned_to_name: str | None
    calculated_by: UUID
    calculated_by_name: str
    status: str
    completed_at: datetime | None
    completed_by_name: str | None
    cancel_reason: str | None
    verification_status: str
    last_verified_by_name: str | None
    last_verified_at: datetime | None
    rules_label: str | None


@dataclass(frozen=True)
class DeadlineVerification:
    verification_id: UUID
    verified_by_name: str
    verified_at: datetime
    checked_due_date: date
    outcome: str
    note: str | None


@dataclass(frozen=True)
class DeadlineChange:
    change_id: UUID
    old_due_date: date
    new_due_date: date
    reason: str
    note: str | None
    changed_by_name: str
    changed_at: datetime


@dataclass(frozen=True)
class DeadlineDetail(Deadline):
    verifications: list[DeadlineVerification]
    changes: list[DeadlineChange]


@dataclass(frozen=True)
class MatterEvent:
    event_id: UUID
    matter_id: UUID
    event_type: str
    court_code: str
    court_name: str
    event_date: date
    subject: str | None
    rule_set_code: str
    rules_label: str
    deadline_count: int


def _court_name(court_code: str | None) -> str | None:
    if court_code is None:
        return None
    return COURTS.get(court_code, court_code)


class DeadlineQueries:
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

    def _matter_filters(self) -> list[Any]:
        """WHERE clauses on Matter for the matters this user may see."""
        clauses: list[Any] = [Matter.firm_id == self.user.firm_id, visible_matters_clause(self.user.user_id)]
        if Permission.view_all_matters not in self.user.permissions:
            clauses.append(
                Matter.matter_id.in_(
                    select(MatterTeamMember.matter_id).where(MatterTeamMember.user_id == self.user.user_id)
                )
            )
        return clauses

    def _matter(self, matter_id: UUID) -> None:
        found = self.session.execute(
            select(Matter.matter_id).where(Matter.matter_id == matter_id, *self._matter_filters())
        ).scalar_one_or_none()
        if found is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, matter_id)

    def _deadline_select(self) -> Select[Any]:
        assigned = aliased(User)
        calculator = aliased(User)
        finisher = aliased(User)
        return (
            select(
                DeadlineRow,
                Matter.matter_number,
                Matter.title.label("matter_title"),
                func.coalesce(Client.display_name, Client.legal_name).label("client_name"),
                EventRow.event_type,
                assigned.full_name.label("assigned_to_name"),
                calculator.full_name.label("calculated_by_name"),
                finisher.full_name.label("completed_by_name"),
            )
            .join(Matter, Matter.matter_id == DeadlineRow.matter_id)
            .join(Client, Client.client_id == Matter.client_id)
            .outerjoin(EventRow, EventRow.event_id == DeadlineRow.event_id)
            .outerjoin(assigned, assigned.user_id == DeadlineRow.assigned_to)
            .join(calculator, calculator.user_id == DeadlineRow.calculated_by)
            .outerjoin(finisher, finisher.user_id == DeadlineRow.completed_by)
            .where(DeadlineRow.firm_id == self.user.firm_id, *self._matter_filters())
        )

    def _last_verifications(self, deadline_ids: list[UUID]) -> dict[UUID, tuple[str, datetime]]:
        if not deadline_ids:
            return {}
        rows = self.session.execute(
            select(VerificationRow.deadline_id, User.full_name, VerificationRow.verified_at)
            .join(User, User.user_id == VerificationRow.verified_by)
            .where(VerificationRow.deadline_id.in_(deadline_ids))
            .order_by(
                VerificationRow.verified_at.desc(),
                VerificationRow.verification_id.desc(),
            )
        ).all()
        last: dict[UUID, tuple[str, datetime]] = {}
        for row in rows:
            last.setdefault(row.deadline_id, (row.full_name, row.verified_at))
        return last

    def _to_deadlines(self, rows: list[Any]) -> list[Deadline]:
        last = self._last_verifications([row[0].deadline_id for row in rows])
        out: list[Deadline] = []
        for row in rows:
            d: DeadlineRow = row[0]
            verified = last.get(d.deadline_id)
            rule = d.source == "RULE"
            out.append(
                Deadline(
                    deadline_id=d.deadline_id,
                    matter_id=d.matter_id,
                    matter_number=row.matter_number,
                    matter_title=row.matter_title,
                    client_name=row.client_name,
                    title=d.title,
                    due_date=d.due_date,
                    source=d.source,
                    event_id=d.event_id,
                    event_type=row.event_type,
                    rule_set_code=d.rule_set_code,
                    rule_code=d.rule_code,
                    court_code=d.court_code,
                    court_name=_court_name(d.court_code),
                    computed_due_date=d.computed_due_date,
                    explanation=d.explanation,
                    override_reason=d.override_reason,
                    assigned_to=d.assigned_to,
                    assigned_to_name=row.assigned_to_name,
                    calculated_by=d.calculated_by,
                    calculated_by_name=row.calculated_by_name,
                    status=d.status,
                    completed_at=d.completed_at,
                    completed_by_name=row.completed_by_name,
                    cancel_reason=d.cancel_reason,
                    verification_status=d.verification_status,
                    last_verified_by_name=verified[0] if verified else None,
                    last_verified_at=verified[1] if verified else None,
                    rules_label=RULE_SET_LABEL if rule else None,
                )
            )
        return out

    # --- trigger events ---

    def list_events(self, matter_id: UUID) -> list[MatterEvent]:
        """The trigger events of a matter, by date, each with its count of open RULE deadlines."""
        self._matter(matter_id)
        open_count = (
            select(func.count(DeadlineRow.deadline_id))
            .where(
                DeadlineRow.event_id == EventRow.event_id,
                DeadlineRow.source == "RULE",
                DeadlineRow.status == "OPEN",
            )
            .correlate(EventRow)
            .scalar_subquery()
        )
        rows = self.session.execute(
            select(EventRow, open_count.label("deadline_count"))
            .where(EventRow.matter_id == matter_id, EventRow.firm_id == self.user.firm_id)
            .order_by(EventRow.event_date, EventRow.event_id)
        ).all()
        return [
            MatterEvent(
                event_id=event.event_id,
                matter_id=event.matter_id,
                event_type=event.event_type,
                court_code=event.court_code,
                court_name=COURTS.get(event.court_code, event.court_code),
                event_date=event.event_date,
                subject=event.subject,
                rule_set_code=event.rule_set_code,
                rules_label=RULE_SET_LABEL,
                deadline_count=int(count or 0),
            )
            for event, count in rows
        ]

    # --- deadlines ---

    def list_deadlines(
        self,
        matter_id: UUID | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        status: str | None = None,
        assigned_to: UUID | None = None,
        verification_status: str | None = None,
    ) -> list[Deadline]:
        """Deadlines on the matters the user may see, by due date then title. Every filter is optional."""
        if date_from is not None and date_to is not None and date_from > date_to:
            raise AegisError("INVALID_RANGE", "The start date must be on or before the end date.")
        if status is not None and status not in DEADLINE_STATUS:
            raise AegisError("INVALID_FILTER", "The status must be OPEN, COMPLETE or CANCELLED.")
        if verification_status is not None and verification_status not in VERIFICATION_STATUS:
            raise AegisError("INVALID_FILTER", "The verification must be UNVERIFIED, VERIFIED or DISPUTED.")
        stmt = self._deadline_select()
        if matter_id is not None:
            self._matter(matter_id)
            stmt = stmt.where(DeadlineRow.matter_id == matter_id)
        if date_from is not None:
            stmt = stmt.where(DeadlineRow.due_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(DeadlineRow.due_date <= date_to)
        if status is not None:
            stmt = stmt.where(DeadlineRow.status == status)
        if assigned_to is not None:
            stmt = stmt.where(DeadlineRow.assigned_to == assigned_to)
        if verification_status is not None:
            stmt = stmt.where(DeadlineRow.verification_status == verification_status)
        stmt = stmt.order_by(DeadlineRow.due_date, DeadlineRow.title, DeadlineRow.deadline_id)
        return self._to_deadlines(list(self.session.execute(stmt).all()))

    def get_deadline(self, deadline_id: UUID) -> DeadlineDetail:
        """One deadline with its verifications and due-date changes, newest first."""
        row = self.session.execute(
            self._deadline_select().where(DeadlineRow.deadline_id == deadline_id)
        ).one_or_none()
        if row is None:
            raise NotFound("DEADLINE_NOT_FOUND", "That deadline does not exist. Reload and try again.")
        (base,) = self._to_deadlines([row])
        require_matter_access(self.session, self.user.user_id, base.matter_id)
        verifications = self.session.execute(
            select(VerificationRow, User.full_name)
            .join(User, User.user_id == VerificationRow.verified_by)
            .where(VerificationRow.deadline_id == deadline_id)
            .order_by(
                VerificationRow.verified_at.desc(),
                VerificationRow.verification_id.desc(),
            )
        ).all()
        changes = self.session.execute(
            select(ChangeRow, User.full_name)
            .join(User, User.user_id == ChangeRow.changed_by)
            .where(ChangeRow.deadline_id == deadline_id)
            .order_by(
                ChangeRow.changed_at.desc(),
                ChangeRow.change_id.desc(),
            )
        ).all()
        return DeadlineDetail(
            **{name: getattr(base, name) for name in Deadline.__dataclass_fields__},
            verifications=[
                DeadlineVerification(
                    verification_id=v.verification_id,
                    verified_by_name=name,
                    verified_at=v.verified_at,
                    checked_due_date=v.checked_due_date,
                    outcome=_OUTCOME_NAMES.get(v.outcome, v.outcome),
                    note=v.note,
                )
                for v, name in verifications
            ],
            changes=[
                DeadlineChange(
                    change_id=c.change_id,
                    old_due_date=c.old_due_date,
                    new_due_date=c.new_due_date,
                    reason=c.reason,
                    note=c.note,
                    changed_by_name=name,
                    changed_at=c.changed_at,
                )
                for c, name in changes
            ],
        )
