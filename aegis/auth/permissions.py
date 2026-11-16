"""Role permissions and ethical walls."""

from __future__ import annotations

import enum
from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.orm import Session

from aegis.errors import PermissionDenied
from aegis.models.matters import EthicalWall, Matter
from aegis.models.platform import Role, UserRole


class Permission(enum.Enum):
    view_firm_financials = "view_firm_financials"
    manage_firm_settings = "manage_firm_settings"
    manage_users = "manage_users"
    lock_periods = "lock_periods"
    view_all_matters = "view_all_matters"
    open_close_matters = "open_close_matters"
    record_time = "record_time"
    view_all_time = "view_all_time"
    release_own_time = "release_own_time"
    edit_others_time = "edit_others_time"
    review_prebills = "review_prebills"
    run_bill_runs = "run_bill_runs"
    send_invoices = "send_invoices"
    record_payments = "record_payments"
    write_off = "write_off"
    trust_deposit = "trust_deposit"
    trust_request_disbursement = "trust_request_disbursement"
    trust_approve_disbursement = "trust_approve_disbursement"
    trust_reconcile = "trust_reconcile"
    view_trust = "view_trust"
    run_reports = "run_reports"
    manage_rates_guidelines = "manage_rates_guidelines"
    manage_conflicts = "manage_conflicts"
    view_audit_log = "view_audit_log"
    manage_deadlines = "manage_deadlines"
    verify_deadlines = "verify_deadlines"
    reset_demo = "reset_demo"


P = Permission

# reset_demo is not in the static matrix: it is granted to every role in the demo edition only.
_EVERYTHING = frozenset(p for p in Permission if p is not P.reset_demo)

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "MANAGING_PARTNER": _EVERYTHING,
    "PARTNER": _EVERYTHING - {P.manage_firm_settings, P.manage_users, P.lock_periods},
    "OF_COUNSEL": frozenset(
        {
            P.view_all_matters,
            P.open_close_matters,
            P.record_time,
            P.view_all_time,
            P.release_own_time,
            P.review_prebills,
            P.view_trust,
            P.run_reports,
            P.manage_conflicts,
            P.manage_deadlines,
            P.verify_deadlines,
        }
    ),
    "ASSOCIATE": frozenset(
        {
            P.record_time,
            P.release_own_time,
            P.view_trust,
            P.run_reports,
            P.manage_deadlines,
            P.verify_deadlines,
        }
    ),
    "PARALEGAL": frozenset(
        {
            P.record_time,
            P.release_own_time,
            P.view_trust,
            P.trust_request_disbursement,
            P.manage_deadlines,
        }
    ),
    "LAW_CLERK": frozenset({P.record_time, P.release_own_time}),
    "BILLING_ADMIN": frozenset(
        {
            P.view_firm_financials,
            P.view_all_matters,
            P.view_all_time,
            P.edit_others_time,
            P.review_prebills,
            P.run_bill_runs,
            P.send_invoices,
            P.record_payments,
            P.write_off,
            P.run_reports,
            P.manage_rates_guidelines,
            P.view_trust,
        }
    ),
    "BOOKKEEPER": frozenset(
        {
            P.view_firm_financials,
            P.view_all_matters,
            P.record_payments,
            P.trust_deposit,
            P.trust_request_disbursement,
            P.trust_approve_disbursement,
            P.trust_reconcile,
            P.view_trust,
            P.run_reports,
            P.view_audit_log,
        }
    ),
}


def permissions_for(role_keys: Iterable[str], is_demo: bool) -> frozenset[Permission]:
    """All permissions held through the given roles. ``reset_demo`` only in the demo edition."""
    keys = list(role_keys)
    granted: set[Permission] = set()
    for key in keys:
        granted |= ROLE_PERMISSIONS.get(key, frozenset())
    if is_demo and keys:
        granted.add(P.reset_demo)
    return frozenset(granted)


def user_role_keys(session: Session, user_id: UUID) -> set[str]:
    rows = session.execute(
        select(Role.role_key)
        .join(UserRole, UserRole.role_id == Role.role_id)
        .where(UserRole.user_id == user_id)
    ).scalars()
    return set(rows)


def has_permission(session: Session, user_id: UUID, perm: Permission, is_demo: bool) -> bool:
    return perm in permissions_for(user_role_keys(session, user_id), is_demo)


def require_permission(
    session: Session, user_id: UUID, perm: Permission, is_demo: bool, action_label: str
) -> None:
    if not has_permission(session, user_id, perm, is_demo):
        raise PermissionDenied(
            "PERMISSION_DENIED",
            f"You don't have permission to {action_label}. Ask a managing partner to change your role.",
        )


def is_walled(session: Session, user_id: UUID, matter_id: UUID) -> bool:
    """True when an ethical wall blocks the user from the matter."""
    found = session.execute(
        select(exists().where(EthicalWall.user_id == user_id, EthicalWall.matter_id == matter_id))
    ).scalar_one()
    return bool(found)


def require_matter_access(session: Session, user_id: UUID, matter_id: UUID) -> None:
    if is_walled(session, user_id, matter_id):
        raise PermissionDenied("PERMISSION_DENIED", "This matter is screened from you by an ethical wall.")


def visible_matters_clause(user_id: UUID) -> ColumnElement[bool]:
    """A WHERE expression on ``Matter`` that excludes matters walled off from the user."""
    return ~exists().where(EthicalWall.matter_id == Matter.matter_id, EthicalWall.user_id == user_id)
