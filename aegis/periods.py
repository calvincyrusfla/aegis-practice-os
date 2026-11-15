"""Accounting period locking (convention L4)."""

from __future__ import annotations

import calendar
from datetime import date
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_permission
from aegis.errors import AegisError, NotFound, PeriodLocked, from_db_message
from aegis.models.platform import AccountingPeriod
from aegis.tenancy import current_firm_id

MIN_REASON_LENGTH = 10


def period_bounds(year: int, month: int) -> tuple[date, date]:
    """First and last day of the month (both inclusive)."""
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _find(session: Session, firm_id: UUID, year: int, month: int) -> AccountingPeriod | None:
    start, _ = period_bounds(year, month)
    return session.execute(
        select(AccountingPeriod).where(
            AccountingPeriod.firm_id == firm_id, AccountingPeriod.period_start == start
        )
    ).scalar_one_or_none()


def ensure_period(session: Session, firm_id: UUID, year: int, month: int) -> AccountingPeriod:
    """The accounting period for the month, created (unlocked) if missing."""
    period = _find(session, firm_id, year, month)
    if period is None:
        start, end = period_bounds(year, month)
        period = AccountingPeriod(firm_id=firm_id, period_start=start, period_end=end)
        session.add(period)
        session.flush()
    return period


def _firm(session: Session) -> UUID:
    firm_id = current_firm_id(session)
    if firm_id is None:
        raise AegisError("NO_FIRM", "No firm is selected for this session. Sign in again.")
    return firm_id


def _check_reason(reason: str, action: str) -> str:
    cleaned = reason.strip()
    if len(cleaned) < MIN_REASON_LENGTH:
        raise AegisError(
            "REASON_REQUIRED",
            f"A reason of at least {MIN_REASON_LENGTH} characters is required to {action}. "
            "Say why, then try again.",
        )
    return cleaned


def lock_period(
    session: Session, user_id: UUID, year: int, month: int, reason: str, is_demo: bool
) -> AccountingPeriod:
    """Lock a month. Needs ``lock_periods`` and a reason of at least 10 characters."""
    require_permission(session, user_id, Permission.lock_periods, is_demo, "lock an accounting period")
    cleaned = _check_reason(reason, "lock an accounting period")
    firm_id = _firm(session)
    _, last_day = period_bounds(year, month)
    try:
        session.execute(text("SELECT aegis_assert_trust_reconciled(:f, :d)"), {"f": firm_id, "d": last_day})
    except DBAPIError as exc:
        error = from_db_message(str(exc.orig))
        if error is None:
            raise
        raise error from exc
    period = ensure_period(session, firm_id, year, month)
    with with_reason(session, cleaned):
        session.execute(
            text("UPDATE accounting_periods SET locked_at = now(), locked_by = :u WHERE period_id = :p"),
            {"u": user_id, "p": period.period_id},
        )
    session.refresh(period)
    return period


def unlock_period(
    session: Session, user_id: UUID, year: int, month: int, reason: str, is_demo: bool
) -> AccountingPeriod:
    """Unlock a month. Needs ``lock_periods`` and a reason of at least 10 characters."""
    require_permission(session, user_id, Permission.lock_periods, is_demo, "unlock an accounting period")
    cleaned = _check_reason(reason, "unlock an accounting period")
    period = _find(session, _firm(session), year, month)
    if period is None:
        raise NotFound("NOT_FOUND", f"There is no accounting period for {year}-{month:02d}. Check the month.")
    with with_reason(session, cleaned):
        session.execute(
            text("UPDATE accounting_periods SET locked_at = NULL, locked_by = NULL WHERE period_id = :p"),
            {"p": period.period_id},
        )
    session.refresh(period)
    return period


def is_locked(session: Session, firm_id: UUID, day: date) -> bool:
    found = session.execute(
        select(AccountingPeriod.period_id).where(
            AccountingPeriod.firm_id == firm_id,
            AccountingPeriod.locked_at.is_not(None),
            AccountingPeriod.period_start <= day,
            AccountingPeriod.period_end >= day,
        )
    ).first()
    return found is not None


def translate_db_error(exc: BaseException) -> PeriodLocked | None:
    """Map a database error starting ``PERIOD_LOCKED: `` to PeriodLocked; None otherwise."""
    original = exc.orig if isinstance(exc, DBAPIError) else exc
    error = from_db_message(str(original))
    if isinstance(error, PeriodLocked):
        return error
    return None
