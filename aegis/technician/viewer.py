"""The read-only support viewer: a firm user row that stands in for a technician (docs/schema.md, 0019).

``support_user_for`` finds or creates the one support user of a technician. ``viewer_for_request`` is
called by ``aegis.web.session.current_user`` when a request carries only a technician cookie: it returns
the support user for an approved, unexpired support session (and logs the view) or None.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission
from aegis.models.platform import Firm, User
from aegis.models.technician import TechnicianAccount, TechnicianActivity
from aegis.technician.support import active_session
from aegis.web.session import SessionUser, SupportInfo

__all__ = [
    "SUPPORT_PERMISSIONS",
    "SUPPORT_ROLE",
    "VIEW_THROTTLE",
    "support_user_for",
    "viewer_for_request",
]

SUPPORT_ROLE = "SUPPORT_VIEWER"
SUPPORT_PERMISSIONS = frozenset(
    {
        Permission.view_all_matters,
        Permission.view_all_time,
        Permission.view_firm_financials,
        Permission.view_trust,
        Permission.run_reports,
    }
)
VIEW_THROTTLE = timedelta(minutes=1)
_READ_METHODS = ("GET", "HEAD")


class TechnicianLike(Protocol):
    @property
    def technician_id(self) -> UUID: ...

    @property
    def username(self) -> str: ...

    @property
    def display_name(self) -> str: ...


def _find(session: Session, firm_id: UUID, technician_id: UUID) -> User | None:
    return session.execute(
        select(User).where(User.firm_id == firm_id, User.support_technician_id == technician_id)
    ).scalar_one_or_none()


def support_user_for(session: Session, firm_id: UUID, technician: TechnicianLike) -> User:
    """The technician's support user, created on first use. It has no roles and is not a timekeeper."""
    existing = _find(session, firm_id, technician.technician_id)
    if existing is not None:
        return existing
    try:
        with session.begin_nested():
            created = User(
                firm_id=firm_id,
                email=f"{technician.username}@support.invalid",
                full_name=f"Support: {technician.display_name}",
                status="ACTIVE",
                is_timekeeper=False,
                is_support=True,
                support_technician_id=technician.technician_id,
            )
            session.add(created)
            session.flush()
        return created
    except IntegrityError:
        raced = _find(session, firm_id, technician.technician_id)
        if raced is None:
            raise
        return raced


def _log_view(
    session: Session, firm_id: UUID, technician_id: UUID, session_id: UUID, path: str, now: datetime
) -> None:
    """One DATA_VIEW row per path per minute."""
    recent = session.execute(
        select(TechnicianActivity.activity_id)
        .where(
            TechnicianActivity.firm_id == firm_id,
            TechnicianActivity.session_id == session_id,
            TechnicianActivity.kind == "DATA_VIEW",
            TechnicianActivity.path == path,
            TechnicianActivity.occurred_at > now - VIEW_THROTTLE,
        )
        .limit(1)
    ).first()
    if recent is not None:
        return
    session.add(
        TechnicianActivity(
            firm_id=firm_id,
            technician_id=technician_id,
            session_id=session_id,
            kind="DATA_VIEW",
            detail=f"Viewed {path}",
            path=path,
            occurred_at=now,
        )
    )
    session.flush()


def viewer_for_request(
    session: Session, firm_id: UUID, technician_id: UUID, method: str, path: str, now: datetime
) -> SessionUser | None:
    """The support user for the technician's approved session, or None when there is none."""
    technician = session.execute(
        select(TechnicianAccount).where(
            TechnicianAccount.technician_id == technician_id, TechnicianAccount.firm_id == firm_id
        )
    ).scalar_one_or_none()
    if technician is None or technician.status != "ACTIVE":
        return None
    support = active_session(session, firm_id, technician_id, now)
    if support is None or support.expires_at is None:
        return None
    user = support_user_for(session, firm_id, technician)
    firm_name = session.execute(select(Firm.name).where(Firm.firm_id == firm_id)).scalar_one()
    approver = None if support.decided_by is None else session.get(User, support.decided_by)
    if method.upper() in _READ_METHODS and path.startswith("/api/"):
        _log_view(session, firm_id, technician_id, support.session_id, path, now)
    return SessionUser(
        user_id=user.user_id,
        firm_id=firm_id,
        full_name=user.full_name,
        firm_name=firm_name,
        role_keys=(SUPPORT_ROLE,),
        permissions=SUPPORT_PERMISSIONS,
        support=SupportInfo(
            expires_at=support.expires_at, approved_by="" if approver is None else approver.full_name
        ),
    )
