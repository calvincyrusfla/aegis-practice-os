"""Deadline service: trigger events, calculated and manual deadlines, cascade, overrides, verification.

Follows docs/deadline-rules.md. Used by signed-in users: permissions and ethical walls are checked.
The rule set is the "Sample rules (demo)". Every create or update of a deadline or trigger event
writes one simulated calendar sync log row (nothing is sent anywhere).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access
from aegis.deadlines.calc import Existing, compute_deadlines, compute_due, fmt_date, plan_cascade
from aegis.deadlines.rules import COURTS, RULE_SET_CODE, RULE_SET_LABEL, RULES, TRIGGER_TYPES, rules_for
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.deadlines import CalendarSyncLog, DeadlineChange, DeadlineVerification
from aegis.models.deadlines import Deadline as DeadlineRow
from aegis.models.deadlines import MatterEvent as MatterEventRow
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.web.session import SessionUser

__all__ = [
    "CascadePreview",
    "Deadline",
    "DeadlineService",
    "MatterEvent",
    "PreviewKept",
    "PreviewMove",
]

T = TypeVar("T")

_TRIGGER_NAMES = {
    "TRIAL_DATE": "Trial date",
    "COMPLAINT_SERVED": "Complaint served",
    "AMENDED_COMPLAINT_SERVED": "Amended complaint served",
    "MOTION_SERVED": "Motion served",
    "DISCOVERY_SERVED": "Discovery served",
}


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


@dataclass(frozen=True)
class PreviewMove:
    deadline_id: UUID
    title: str
    rule_code: str
    old_due: date
    new_due: date
    explanation: str
    into_past: bool


@dataclass(frozen=True)
class PreviewKept:
    deadline_id: UUID
    title: str
    rule_code: str
    due_date: date
    reason: str


@dataclass(frozen=True)
class CascadePreview:
    event_id: UUID
    old_date: date
    new_date: date
    moves: list[PreviewMove]
    kept: list[PreviewKept]
    plan_token: str


def _plan_token(event_id: UUID, new_date: date, moves: list[PreviewMove]) -> str:
    pairs = sorted((str(m.deadline_id), m.new_due.isoformat()) for m in moves)
    text_ = f"{event_id}|{new_date.isoformat()}|" + "|".join(f"{d}:{n}" for d, n in pairs)
    return hashlib.sha256(text_.encode("utf-8")).hexdigest()


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run ``action`` and flush inside a savepoint, with the audit reason set.

    Database guard errors become AegisError; the savepoint keeps the transaction usable.
    """
    with with_reason(session, reason):
        try:
            with session.begin_nested():
                result = action()
                session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise
    return result


def rule_catalog() -> dict[str, Any]:
    """The sample rule set: courts, trigger types and every rule."""
    return {
        "rule_set_code": RULE_SET_CODE,
        "rules_label": RULE_SET_LABEL,
        "courts": [{"code": code, "name": name} for code, name in COURTS.items()],
        "trigger_types": list(TRIGGER_TYPES),
        "rules": [
            {
                "rule_code": r.code,
                "court_code": r.court_code,
                "trigger": r.trigger,
                "title": r.title,
                "offset_days": r.offset_days,
                "counting": r.counting,
                "citation": r.citation,
            }
            for r in RULES
        ],
    }


class DeadlineService:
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

    def rule_catalog(self) -> dict[str, Any]:
        return rule_catalog()

    def _today(self) -> date:
        tz = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        value: date = self.session.execute(
            text("SELECT (now() AT TIME ZONE :tz)::date"), {"tz": tz or "America/New_York"}
        ).scalar_one()
        return value

    def _matter(self, matter_id: UUID) -> Matter:
        matter = self.session.execute(
            select(Matter).where(Matter.matter_id == matter_id, Matter.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if matter is None:
            raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, matter.matter_id)
        return matter

    def _event_row(self, event_id: UUID) -> MatterEventRow:
        row = self.session.execute(
            select(MatterEventRow).where(
                MatterEventRow.event_id == event_id, MatterEventRow.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("EVENT_NOT_FOUND", "That trigger event does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, row.matter_id)
        return row

    def _deadline_row(self, deadline_id: UUID) -> DeadlineRow:
        row = self.session.execute(
            select(DeadlineRow).where(
                DeadlineRow.deadline_id == deadline_id, DeadlineRow.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound("DEADLINE_NOT_FOUND", "That deadline does not exist. Reload and try again.")
        require_matter_access(self.session, self.user.user_id, row.matter_id)
        return row

    def _assignee(self, user_id: UUID | None) -> None:
        if user_id is None:
            return
        found = self.session.execute(
            select(User.user_id).where(User.user_id == user_id, User.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if found is None:
            raise AegisError("ASSIGNEE_NOT_FOUND", "That person is not a user of this firm.")

    def _name(self, user_id: UUID | None) -> str | None:
        if user_id is None:
            return None
        stmt = select(User.full_name).where(User.user_id == user_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def _sync(self, kind: str, object_id: UUID, action: str, summary: str) -> None:
        self.session.add(
            CalendarSyncLog(
                firm_id=self.user.firm_id,
                object_kind=kind,
                object_id=object_id,
                action=action,
                summary=summary,
                provider="SIMULATED",
            )
        )

    def _log_deadline(self, row: DeadlineRow, action: str, summary: str) -> None:
        self._sync("DEADLINE", row.deadline_id, action, summary)

    def _change(
        self, row: DeadlineRow, old: date, new: date, reason: str, note: str | None = None
    ) -> None:
        self.session.add(
            DeadlineChange(
                firm_id=self.user.firm_id,
                deadline_id=row.deadline_id,
                event_id=row.event_id,
                old_due_date=old,
                new_due_date=new,
                reason=reason,
                note=note,
                changed_by=self.user.user_id,
            )
        )

    @staticmethod
    def _updated_summary(title: str, old: date, new: date) -> str:
        if old == new:
            return f"Updated deadline {title}"
        return f"Updated deadline {title}: {fmt_date(old)} -> {fmt_date(new)}"

    # --- views ---

    def _view(self, row: DeadlineRow) -> Deadline:
        self.session.refresh(row)
        matter = self.session.execute(select(Matter).where(Matter.matter_id == row.matter_id)).scalar_one()
        client = self.session.execute(
            select(Client).where(Client.client_id == matter.client_id)
        ).scalar_one()
        event_type: str | None = None
        if row.event_id is not None:
            event_type = self.session.execute(
                select(MatterEventRow.event_type).where(MatterEventRow.event_id == row.event_id)
            ).scalar_one_or_none()
        last = self.session.execute(
            select(DeadlineVerification)
            .where(DeadlineVerification.deadline_id == row.deadline_id)
            .order_by(DeadlineVerification.verified_at.desc(), DeadlineVerification.verification_id.desc())
            .limit(1)
        ).scalar_one_or_none()
        is_rule = row.source == "RULE"
        return Deadline(
            deadline_id=row.deadline_id,
            matter_id=row.matter_id,
            matter_number=matter.matter_number,
            matter_title=matter.title,
            client_name=client.display_name or client.legal_name,
            title=row.title,
            due_date=row.due_date,
            source=row.source,
            event_id=row.event_id,
            event_type=event_type,
            rule_set_code=row.rule_set_code,
            rule_code=row.rule_code,
            court_code=row.court_code,
            court_name=COURTS.get(row.court_code or ""),
            computed_due_date=row.computed_due_date,
            explanation=row.explanation,
            override_reason=row.override_reason,
            assigned_to=row.assigned_to,
            assigned_to_name=self._name(row.assigned_to),
            calculated_by=row.calculated_by,
            calculated_by_name=self._name(row.calculated_by) or "",
            status=row.status,
            completed_at=row.completed_at,
            completed_by_name=self._name(row.completed_by),
            cancel_reason=row.cancel_reason,
            verification_status=row.verification_status,
            last_verified_by_name=self._name(last.verified_by) if last else None,
            last_verified_at=last.verified_at if last else None,
            rules_label=RULE_SET_LABEL if is_rule else None,
        )

    def _event_view(self, row: MatterEventRow) -> MatterEvent:
        count = self.session.execute(
            select(func.count())
            .select_from(DeadlineRow)
            .where(
                DeadlineRow.event_id == row.event_id,
                DeadlineRow.source == "RULE",
                DeadlineRow.status == "OPEN",
            )
        ).scalar_one()
        return MatterEvent(
            event_id=row.event_id,
            matter_id=row.matter_id,
            event_type=row.event_type,
            court_code=row.court_code,
            court_name=COURTS.get(row.court_code, row.court_code),
            event_date=row.event_date,
            subject=row.subject,
            rule_set_code=row.rule_set_code,
            rules_label=RULE_SET_LABEL,
            deadline_count=int(count),
        )

    # --- trigger events ---

    def add_event(
        self,
        matter_id: UUID,
        event_type: str,
        court_code: str,
        event_date: date,
        subject: str | None = None,
        assigned_to: UUID | None = None,
    ) -> tuple[MatterEvent, list[Deadline]]:
        """Insert a trigger event and one RULE deadline for each rule it triggers."""
        self._need(Permission.manage_deadlines, "add a trigger event")
        matter = self._matter(matter_id)
        if event_type not in TRIGGER_TYPES:
            raise AegisError("INVALID_EVENT_TYPE", "That is not a trigger event type in the sample rules.")
        if court_code not in COURTS:
            raise AegisError("INVALID_COURT", "That court is not in the sample rules.")
        self._assignee(assigned_to)
        if event_type == "TRIAL_DATE":
            existing = self.session.execute(
                select(MatterEventRow.event_id).where(
                    MatterEventRow.matter_id == matter.matter_id, MatterEventRow.event_type == "TRIAL_DATE"
                )
            ).first()
            if existing is not None:
                raise AegisError(
                    "TRIAL_EXISTS",
                    "This matter already has a trial date. Move the existing one instead.",
                )
        cleaned = (subject or "").strip() or None
        computed = compute_deadlines(court_code, event_type, event_date, cleaned)
        event = MatterEventRow(
            firm_id=self.user.firm_id,
            matter_id=matter.matter_id,
            event_type=event_type,
            court_code=court_code,
            event_date=event_date,
            subject=cleaned,
            rule_set_code=RULE_SET_CODE,
            created_by=self.user.user_id,
        )
        rows: list[DeadlineRow] = []

        def action() -> None:
            self.session.add(event)
            self.session.flush()
            for c in computed:
                row = DeadlineRow(
                    firm_id=self.user.firm_id,
                    matter_id=matter.matter_id,
                    title=c.title,
                    due_date=c.due_date,
                    source="RULE",
                    event_id=event.event_id,
                    rule_set_code=RULE_SET_CODE,
                    rule_code=c.rule_code,
                    court_code=court_code,
                    computed_due_date=c.due_date,
                    explanation=c.explanation,
                    assigned_to=assigned_to,
                    calculated_by=self.user.user_id,
                )
                self.session.add(row)
                rows.append(row)
            self.session.flush()
            label = _TRIGGER_NAMES.get(event_type, event_type)
            summary = f"Created trigger event {label}: {fmt_date(event_date)}"
            self._sync("MATTER_EVENT", event.event_id, "CREATE", summary)
            for row in rows:
                self._log_deadline(
                    row, "CREATE", f"Created deadline {row.title}: due {fmt_date(row.due_date)}"
                )

        _write(self.session, "Trigger event added", action)
        return self._event_view(event), [self._view(r) for r in rows]

    def _plan(self, event: MatterEventRow, new_date: date) -> tuple[CascadePreview, list[DeadlineRow]]:
        rows = list(
            self.session.execute(
                select(DeadlineRow)
                .where(DeadlineRow.event_id == event.event_id, DeadlineRow.source == "RULE")
                .order_by(DeadlineRow.due_date, DeadlineRow.rule_code)
            ).scalars()
        )
        by_id = {str(r.deadline_id): r for r in rows}
        existing = [
            Existing(
                str(r.deadline_id),
                r.rule_code or "",
                r.due_date,
                r.computed_due_date or r.due_date,
                r.status,
                r.due_date != r.computed_due_date,
            )
            for r in rows
        ]
        plan = plan_cascade(
            existing, event.court_code, event.event_type, new_date, self._today(), event.subject
        )
        moves = [
            PreviewMove(
                UUID(m.deadline_id),
                by_id[m.deadline_id].title,
                m.rule_code,
                m.old_due,
                m.new_due,
                m.explanation,
                m.into_past,
            )
            for m in plan.moves
        ]
        kept = [
            PreviewKept(UUID(k.deadline_id), by_id[k.deadline_id].title, k.rule_code, k.due_date, k.reason)
            for k in plan.kept
        ]
        token = _plan_token(event.event_id, new_date, moves)
        preview = CascadePreview(event.event_id, event.event_date, new_date, moves, kept, token)
        return preview, rows

    def preview_move(self, event_id: UUID, new_date: date) -> CascadePreview:
        """What moving the trigger date would do to its deadlines. Changes nothing."""
        self._need(Permission.manage_deadlines, "move a trigger event")
        event = self._event_row(event_id)
        return self._plan(event, new_date)[0]

    def move_event(self, event_id: UUID, new_date: date, plan_token: str) -> CascadePreview:
        """Move the trigger date and apply the cascade the user confirmed."""
        self._need(Permission.manage_deadlines, "move a trigger event")
        event = self._event_row(event_id)
        preview, rows = self._plan(event, new_date)
        if preview.plan_token != plan_token:
            raise AegisError(
                "PLAN_STALE", "The deadlines changed since you previewed the move. Preview it again."
            )
        moved = {m.deadline_id: m for m in preview.moves}
        old_date = event.event_date
        rules = {r.code: r for r in rules_for(event.court_code, event.event_type)}

        def action() -> None:
            event.event_date = new_date
            label = _TRIGGER_NAMES.get(event.event_type, event.event_type)
            self._sync(
                "MATTER_EVENT",
                event.event_id,
                "UPDATE",
                f"Updated trigger event {label}: {fmt_date(old_date)} -> {fmt_date(new_date)}",
            )
            for row in rows:
                rule = rules.get(row.rule_code or "")
                if rule is None or row.status != "OPEN":
                    continue
                computed = compute_due(rule, new_date, event.subject)
                move = moved.get(row.deadline_id)
                if move is not None:
                    old_due = row.due_date
                    row.due_date = move.new_due
                    row.computed_due_date = computed.due_date
                    row.explanation = computed.explanation
                    self._change(row, old_due, move.new_due, "CASCADE")
                    summary = self._updated_summary(row.title, old_due, move.new_due)
                    self._log_deadline(row, "UPDATE", summary)
                else:
                    row.computed_due_date = computed.due_date
                    row.explanation = computed.explanation

        _write(self.session, "Trigger event moved", action)
        return preview

    # --- deadlines ---

    def add_manual(
        self, matter_id: UUID, title: str, due_date: date, assigned_to: UUID | None = None
    ) -> Deadline:
        self._need(Permission.manage_deadlines, "add a deadline")
        matter = self._matter(matter_id)
        cleaned = title.strip()
        if not cleaned:
            raise AegisError("TITLE_REQUIRED", "A deadline needs a title.")
        self._assignee(assigned_to)
        row = DeadlineRow(
            firm_id=self.user.firm_id,
            matter_id=matter.matter_id,
            title=cleaned,
            due_date=due_date,
            source="MANUAL",
            assigned_to=assigned_to,
            calculated_by=self.user.user_id,
        )

        def action() -> None:
            self.session.add(row)
            self.session.flush()
            self._log_deadline(row, "CREATE", f"Created deadline {cleaned}: due {fmt_date(due_date)}")

        _write(self.session, "Deadline added", action)
        return self._view(row)

    def _open(self, row: DeadlineRow) -> None:
        if row.status != "OPEN":
            raise AegisError("DEADLINE_CLOSED", "A completed or cancelled deadline cannot be changed.")

    def edit(
        self,
        deadline_id: UUID,
        title: str | None = None,
        due_date: date | None = None,
        assigned_to: UUID | None = None,
        override_reason: str | None = None,
    ) -> Deadline:
        self._need(Permission.manage_deadlines, "change a deadline")
        row = self._deadline_row(deadline_id)
        self._open(row)
        new_title = row.title
        if title is not None:
            new_title = title.strip()
            if not new_title:
                raise AegisError("TITLE_REQUIRED", "A deadline needs a title.")
        self._assignee(assigned_to)
        reason = (override_reason or "").strip() or None
        old_due = row.due_date
        new_due = due_date if due_date is not None else old_due
        change_reason: str | None = None
        change_note: str | None = None
        new_override = row.override_reason
        if new_due != old_due:
            if row.source == "RULE":
                if new_due == row.computed_due_date:
                    new_override = None
                    change_reason, change_note = "MANUAL_EDIT", "Returned to the calculated date"
                else:
                    if reason is None:
                        raise AegisError(
                            "OVERRIDE_REASON_REQUIRED",
                            "Say why this date differs from the calculated date.",
                        )
                    new_override = reason
                    change_reason, change_note = "OVERRIDE", reason
            else:
                change_reason = "MANUAL_EDIT"
        elif row.source == "RULE" and reason is not None and row.override_reason is not None:
            new_override = reason

        def action() -> None:
            row.title = new_title
            if assigned_to is not None:
                row.assigned_to = assigned_to
            row.override_reason = new_override
            row.due_date = new_due
            if change_reason is not None:
                self._change(row, old_due, new_due, change_reason, change_note)
            self._log_deadline(row, "UPDATE", self._updated_summary(new_title, old_due, new_due))

        _write(self.session, "Deadline edited", action)
        return self._view(row)

    def reset_to_rule(self, deadline_id: UUID) -> Deadline:
        self._need(Permission.manage_deadlines, "change a deadline")
        row = self._deadline_row(deadline_id)
        if row.source != "RULE" or row.computed_due_date is None:
            raise AegisError("NOT_A_RULE_DEADLINE", "Only a calculated deadline can be reset to its rule.")
        self._open(row)
        computed = row.computed_due_date
        old_due = row.due_date

        def action() -> None:
            row.override_reason = None
            row.due_date = computed
            if computed != old_due:
                self._change(row, old_due, computed, "MANUAL_EDIT", "Reset to the calculated date")
            self._log_deadline(row, "UPDATE", self._updated_summary(row.title, old_due, computed))

        _write(self.session, "Deadline reset to its rule", action)
        return self._view(row)

    def complete(self, deadline_id: UUID) -> Deadline:
        self._need(Permission.manage_deadlines, "complete a deadline")
        row = self._deadline_row(deadline_id)
        self._open(row)

        def action() -> None:
            row.status = "COMPLETE"
            row.completed_at = datetime.now(UTC)
            row.completed_by = self.user.user_id
            self._log_deadline(row, "UPDATE", f"Updated deadline {row.title}: completed")

        _write(self.session, "Deadline completed", action)
        return self._view(row)

    def cancel(self, deadline_id: UUID, reason: str) -> Deadline:
        self._need(Permission.manage_deadlines, "cancel a deadline")
        cleaned = reason.strip()
        if not cleaned:
            raise AegisError("REASON_REQUIRED", "Say why the deadline is being cancelled.")
        row = self._deadline_row(deadline_id)
        self._open(row)

        def action() -> None:
            row.status = "CANCELLED"
            row.cancel_reason = cleaned
            self._log_deadline(row, "UPDATE", f"Updated deadline {row.title}: cancelled")

        _write(self.session, "Deadline cancelled", action)
        return self._view(row)

    def verify(self, deadline_id: UUID, checked_due_date: date, note: str | None = None) -> Deadline:
        """Record a second person's check: CONFIRMED when the date matches, else DISPUTED with a note."""
        self._need(Permission.verify_deadlines, "verify a deadline")
        row = self._deadline_row(deadline_id)
        cleaned = (note or "").strip() or None
        outcome = "CONFIRMED" if checked_due_date == row.due_date else "DISPUTED"
        if outcome == "DISPUTED" and cleaned is None:
            raise AegisError("NOTE_REQUIRED", "Say how you got a different date.")

        def action() -> None:
            self.session.add(
                DeadlineVerification(
                    firm_id=self.user.firm_id,
                    deadline_id=row.deadline_id,
                    verified_by=self.user.user_id,
                    checked_due_date=checked_due_date,
                    outcome=outcome,
                    note=cleaned,
                )
            )

        _write(self.session, "Deadline verified", action)
        return self._view(row)
