"""Audit helpers: record why a change was made, and read a row's history."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from aegis.models.platform import AuditLog, User


@dataclass(frozen=True)
class AuditEntry:
    at: datetime
    action: str
    actor_user_id: UUID | None
    actor_name: str | None
    reason: str | None
    changed_fields: dict[str, dict[str, Any]]


@contextmanager
def with_reason(session: Session, reason: str) -> Iterator[None]:
    """Set ``app.reason`` for this transaction so the audit rows of changes made inside record it."""
    session.execute(text("SELECT set_config('app.reason', :value, true)"), {"value": reason})
    try:
        yield
    finally:
        session.execute(text("SELECT set_config('app.reason', '', true)"))


def _changed(
    action: str, before: dict[str, Any] | None, after: dict[str, Any] | None
) -> dict[str, dict[str, Any]]:
    if action != "UPDATE" or before is None or after is None:
        return {}
    return {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }


def history(session: Session, table_name: str, row_id: str) -> list[AuditEntry]:
    """Audit entries for one row, newest first."""
    rows = session.execute(
        select(AuditLog, User.full_name)
        .outerjoin(User, User.user_id == AuditLog.actor_user_id)
        .where(AuditLog.table_name == table_name, AuditLog.row_id == str(row_id))
        .order_by(AuditLog.at.desc(), AuditLog.audit_id.desc())
    ).all()
    return [
        AuditEntry(
            at=log.at,
            action=log.action,
            actor_user_id=log.actor_user_id,
            actor_name=name,
            reason=log.reason,
            changed_fields=_changed(log.action, log.before, log.after),
        )
        for log, name in rows
    ]
