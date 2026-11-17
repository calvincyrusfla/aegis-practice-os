"""Support sessions: the technician asks, a managing partner decides (docs/technician-and-branding.md).

``request_session``, ``technician_sessions`` and ``cancel_request`` are the technician side.
``SupportAdmin`` is the managing partner side: list, approve, deny and end. ``expire_due`` expires
approved sessions past their end and requests nobody answered for 24 hours. ``active_session`` is the
check made before the technician may see client data. Every step writes an insert-only
``technician_activity`` row. The caller owns the transaction.

Activity rows are ordered by ``occurred_at`` and then ``activity_id`` (a UUIDv7, strictly increasing in
one process), so rows written in the same transaction with the same timestamp keep their real order.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.intake.outbox import record_message
from aegis.models.platform import Role, User, UserRole
from aegis.models.technician import (
    ACTIVITY_KIND,
    SESSION_STATUS,
    SupportSession,
    TechnicianAccount,
    TechnicianActivity,
)
from aegis.web.session import SessionUser

__all__ = [
    "MAX_MINUTES",
    "MIN_MINUTES",
    "MIN_REASON_LENGTH",
    "REQUEST_LIFETIME",
    "ActivityView",
    "SessionView",
    "SupportAdmin",
    "active_session",
    "activity_views",
    "cancel_request",
    "expire_due",
    "request_session",
    "session_view",
    "technician_sessions",
]

MIN_REASON_LENGTH = 10
MIN_MINUTES = 30
MAX_MINUTES = 480
REQUEST_LIFETIME = timedelta(hours=24)
MANAGING_PARTNER = "MANAGING_PARTNER"
MAX_ACTIVITY_LIMIT = 1000


@dataclass(frozen=True)
class SessionView:
    session_id: UUID
    technician_id: UUID
    technician_name: str
    reason: str
    requested_minutes: int
    status: str
    requested_at: datetime
    decided_by: UUID | None
    decided_by_name: str | None
    decided_at: datetime | None
    decision_note: str | None
    starts_at: datetime | None
    expires_at: datetime | None
    ended_by: UUID | None
    ended_at: datetime | None


@dataclass(frozen=True)
class ActivityView:
    activity_id: UUID
    technician_id: UUID | None
    technician_name: str | None
    session_id: UUID | None
    kind: str
    detail: str
    path: str | None
    occurred_at: datetime


SessionViews = list[SessionView]
ActivityViews = list[ActivityView]


def _now(now: datetime | None) -> datetime:
    return datetime.now(UTC) if now is None else now


def _log(
    session: Session,
    firm_id: UUID,
    technician_id: UUID | None,
    support: SupportSession | None,
    kind: str,
    detail: str,
    when: datetime,
) -> None:
    session.add(
        TechnicianActivity(
            firm_id=firm_id,
            technician_id=technician_id,
            session_id=None if support is None else support.session_id,
            kind=kind,
            detail=detail,
            occurred_at=when,
        )
    )
    session.flush()


def _partners(session: Session, firm_id: UUID) -> Sequence[tuple[UUID, str]]:
    rows = session.execute(
        select(User.user_id, User.email)
        .join(UserRole, UserRole.user_id == User.user_id)
        .join(Role, Role.role_id == UserRole.role_id)
        .where(User.firm_id == firm_id, User.status == "ACTIVE", Role.role_key == MANAGING_PARTNER)
        .order_by(User.email, User.user_id)
    ).tuples()
    return [(user_id, str(email)) for user_id, email in rows.all()]


def request_session(
    session: Session,
    firm_id: UUID,
    technician_id: UUID,
    reason: str,
    minutes: int,
    now: datetime | None = None,
) -> SupportSession:
    """The technician asks for a support session; every managing partner gets an outbox message."""
    when = _now(now)
    text = reason.strip()
    if len(text) < MIN_REASON_LENGTH:
        raise AegisError(
            "REASON_TOO_SHORT",
            f"Say why you need access, in at least {MIN_REASON_LENGTH} characters.",
        )
    if not MIN_MINUTES <= minutes <= MAX_MINUTES:
        raise AegisError(
            "INVALID_MINUTES",
            f"A support session lasts between {MIN_MINUTES} and {MAX_MINUTES} minutes.",
        )
    technician = session.get(TechnicianAccount, technician_id)
    if technician is None or technician.firm_id != firm_id:
        raise NotFound("TECHNICIAN_NOT_FOUND", "That technician account does not exist.")
    expire_due(session, firm_id, when)
    open_id = session.execute(
        select(SupportSession.session_id).where(
            SupportSession.technician_id == technician_id,
            SupportSession.status.in_(("REQUESTED", "APPROVED")),
        )
    ).first()
    if open_id is not None:
        raise AegisError(
            "SESSION_ALREADY_OPEN",
            "A support session is already requested or approved. Wait for it to end first.",
        )
    support = SupportSession(
        firm_id=firm_id,
        technician_id=technician_id,
        reason=text,
        requested_minutes=minutes,
        status="REQUESTED",
        requested_at=when,
    )
    session.add(support)
    session.flush()
    _log(
        session,
        firm_id,
        technician_id,
        support,
        "SUPPORT_REQUESTED",
        f"Requested a support session of {minutes} minutes: {text}",
        when,
    )
    partners = _partners(session, firm_id)
    if partners:
        record_message(
            session,
            firm_id=firm_id,
            created_by=partners[0][0],
            kind="OTHER",
            to=[email for _, email in partners],
            subject="Support access requested",
            body=(
                f"{technician.display_name} has asked for read-only access to client data for "
                f"{minutes} minutes.\n\nReason: {text}\n\n"
                "Open Support sessions in the app to approve or deny the request."
            ),
            related_kind="support_session",
            related_id=support.session_id,
        )
    return support


def expire_due(session: Session, firm_id: UUID, now: datetime) -> int:
    """Expire approved sessions past ``expires_at`` and requests older than 24 hours. Returns the count."""
    count = 0
    approved = session.execute(
        select(SupportSession).where(
            SupportSession.firm_id == firm_id,
            SupportSession.status == "APPROVED",
            SupportSession.expires_at <= now,
        )
    ).scalars()
    stale = session.execute(
        select(SupportSession).where(
            SupportSession.firm_id == firm_id,
            SupportSession.status == "REQUESTED",
            SupportSession.requested_at < now - REQUEST_LIFETIME,
        )
    ).scalars()
    due = [(s, "The approved support session ran out of time.") for s in approved.all()]
    due += [(s, "The support request was not answered within 24 hours.") for s in stale.all()]
    for support, detail in due:
        support.status = "EXPIRED"
        session.flush()
        _log(session, firm_id, support.technician_id, support, "SUPPORT_EXPIRED", detail, now)
        count += 1
    return count


def active_session(
    session: Session, firm_id: UUID, technician_id: UUID, now: datetime
) -> SupportSession | None:
    """The technician's approved, unexpired session, or None."""
    expire_due(session, firm_id, now)
    return session.execute(
        select(SupportSession).where(
            SupportSession.firm_id == firm_id,
            SupportSession.technician_id == technician_id,
            SupportSession.status == "APPROVED",
            SupportSession.expires_at > now,
        )
    ).scalar_one_or_none()


def session_view(session: Session, support: SupportSession) -> SessionView:
    """The view of one support session, with the technician's and the decider's names."""
    technician = session.get(TechnicianAccount, support.technician_id)
    decider = None if support.decided_by is None else session.get(User, support.decided_by)
    return SessionView(
        session_id=support.session_id,
        technician_id=support.technician_id,
        technician_name="" if technician is None else technician.display_name,
        reason=support.reason,
        requested_minutes=support.requested_minutes,
        status=support.status,
        requested_at=support.requested_at,
        decided_by=support.decided_by,
        decided_by_name=None if decider is None else decider.full_name,
        decided_at=support.decided_at,
        decision_note=support.decision_note,
        starts_at=support.starts_at,
        expires_at=support.expires_at,
        ended_by=support.ended_by,
        ended_at=support.ended_at,
    )


def technician_sessions(
    session: Session, firm_id: UUID, technician_id: UUID, now: datetime | None = None
) -> SessionViews:
    """The technician's own sessions, newest first. Overdue ones are expired first."""
    expire_due(session, firm_id, _now(now))
    rows = session.execute(
        select(SupportSession)
        .where(SupportSession.firm_id == firm_id, SupportSession.technician_id == technician_id)
        .order_by(SupportSession.requested_at.desc(), SupportSession.session_id.desc())
    ).scalars()
    return [session_view(session, s) for s in rows.all()]


def cancel_request(
    session: Session, firm_id: UUID, technician_id: UUID, session_id: UUID, now: datetime | None = None
) -> SessionView:
    """The technician withdraws its own waiting request.

    The database only lets a request move to approved, denied or expired, so a cancelled request is
    marked ``EXPIRED`` and logged as ``SUPPORT_EXPIRED`` saying the technician cancelled it.
    """
    when = _now(now)
    expire_due(session, firm_id, when)
    support = session.get(SupportSession, session_id)
    if support is None or support.firm_id != firm_id or support.technician_id != technician_id:
        raise NotFound(
            "SUPPORT_SESSION_NOT_FOUND", "That support session does not exist. Reload the list."
        )
    if support.status != "REQUESTED":
        raise AegisError(
            "SESSION_NOT_REQUESTED", f"That support session is {support.status.lower()}, not waiting."
        )
    support.status = "EXPIRED"
    session.flush()
    _log(
        session,
        firm_id,
        technician_id,
        support,
        "SUPPORT_EXPIRED",
        "The technician cancelled the support request.",
        when,
    )
    return session_view(session, support)


def activity_views(
    session: Session, firm_id: UUID, limit: int = 200, kind: str | None = None
) -> ActivityViews:
    """The firm's technician activity, newest first (``occurred_at``, then ``activity_id``)."""
    if kind is not None and kind not in ACTIVITY_KIND:
        raise AegisError("INVALID_KIND", f"The kind must be one of: {', '.join(ACTIVITY_KIND)}.")
    capped = max(1, min(limit, MAX_ACTIVITY_LIMIT))
    joined = TechnicianAccount.technician_id == TechnicianActivity.technician_id
    query = (
        select(TechnicianActivity, TechnicianAccount.display_name)
        .outerjoin(TechnicianAccount, joined)
        .where(TechnicianActivity.firm_id == firm_id)
    )
    if kind is not None:
        query = query.where(TechnicianActivity.kind == kind)
    newest_first = (TechnicianActivity.occurred_at.desc(), TechnicianActivity.activity_id.desc())
    rows = session.execute(query.order_by(*newest_first).limit(capped)).tuples()
    return [
        ActivityView(
            activity_id=a.activity_id,
            technician_id=a.technician_id,
            technician_name=name,
            session_id=a.session_id,
            kind=a.kind,
            detail=a.detail,
            path=a.path,
            occurred_at=a.occurred_at,
        )
        for a, name in rows.all()
    ]


class SupportAdmin:
    """Managing partner side of support sessions."""

    def __init__(self, session: Session, user: SessionUser, now: datetime | None = None) -> None:
        self.session = session
        self.user = user
        self._fixed_now = now

    def _need_partner(self) -> None:
        if MANAGING_PARTNER not in self.user.role_keys:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "Only a managing partner can handle support sessions. Ask a managing partner.",
            )

    def _view(self, support: SupportSession) -> SessionView:
        return session_view(self.session, support)

    def _get(self, session_id: UUID) -> SupportSession:
        support = self.session.get(SupportSession, session_id)
        if support is None or support.firm_id != self.user.firm_id:
            raise NotFound(
                "SUPPORT_SESSION_NOT_FOUND", "That support session does not exist. Reload the list."
            )
        return support

    def list(self, status: str | None = None) -> SessionViews:
        """Sessions newest first, optionally only one status. Overdue ones are expired first."""
        self._need_partner()
        if status is not None and status not in SESSION_STATUS:
            raise AegisError("INVALID_STATUS", f"The status must be one of: {', '.join(SESSION_STATUS)}.")
        expire_due(self.session, self.user.firm_id, _now(self._fixed_now))
        query = select(SupportSession).where(SupportSession.firm_id == self.user.firm_id)
        if status is not None:
            query = query.where(SupportSession.status == status)
        rows = self.session.execute(
            query.order_by(SupportSession.requested_at.desc(), SupportSession.session_id.desc())
        ).scalars()
        return [self._view(s) for s in rows.all()]

    def _decidable(self, session_id: UUID, when: datetime) -> SupportSession:
        self._need_partner()
        expire_due(self.session, self.user.firm_id, when)
        support = self._get(session_id)
        if support.status != "REQUESTED":
            raise AegisError(
                "SESSION_NOT_REQUESTED", f"That support session is {support.status.lower()}, not waiting."
            )
        return support

    def approve(self, session_id: UUID, note: str | None = None) -> SessionView:
        when = _now(self._fixed_now)
        support = self._decidable(session_id, when)
        support.status = "APPROVED"
        support.decided_by = self.user.user_id
        support.decided_at = when
        support.decision_note = note
        support.starts_at = when
        support.expires_at = when + timedelta(minutes=support.requested_minutes)
        self.session.flush()
        _log(
            self.session,
            support.firm_id,
            support.technician_id,
            support,
            "SUPPORT_APPROVED",
            f"{self.user.full_name} approved the support session until "
            f"{when + timedelta(minutes=support.requested_minutes):%Y-%m-%d %H:%M} UTC.",
            when,
        )
        return self._view(support)

    def deny(self, session_id: UUID, note: str) -> SessionView:
        when = _now(self._fixed_now)
        if not note.strip():
            raise AegisError("NOTE_REQUIRED", "Say why the request is denied.")
        support = self._decidable(session_id, when)
        support.status = "DENIED"
        support.decided_by = self.user.user_id
        support.decided_at = when
        support.decision_note = note.strip()
        self.session.flush()
        _log(
            self.session,
            support.firm_id,
            support.technician_id,
            support,
            "SUPPORT_DENIED",
            f"{self.user.full_name} denied the support session: {note.strip()}",
            when,
        )
        return self._view(support)

    def end(self, session_id: UUID) -> SessionView:
        self._need_partner()
        when = _now(self._fixed_now)
        expire_due(self.session, self.user.firm_id, when)
        support = self._get(session_id)
        if support.status != "APPROVED":
            raise AegisError(
                "SESSION_NOT_APPROVED", f"That support session is {support.status.lower()}, not running."
            )
        support.status = "ENDED"
        support.ended_by = self.user.user_id
        support.ended_at = when
        self.session.flush()
        _log(
            self.session,
            support.firm_id,
            support.technician_id,
            support,
            "SUPPORT_ENDED",
            f"{self.user.full_name} ended the support session.",
            when,
        )
        return self._view(support)

    def activity(self, limit: int = 200, kind: str | None = None) -> ActivityViews:
        """Technician activity, newest first. For a managing partner or a `view_audit_log` user."""
        partner = MANAGING_PARTNER in self.user.role_keys
        if not partner and Permission.view_audit_log not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to view technician activity. Ask a managing partner.",
            )
        return activity_views(self.session, self.user.firm_id, limit, kind)
