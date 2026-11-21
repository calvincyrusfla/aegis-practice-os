"""JSON API for trust reconciliation under /api/trust (see docs/api-trust-recon.md).

A thin layer over ``TrustReconciliationService``, which checks the permissions itself
(``view_trust`` to read; ``trust_reconcile`` to add statements, reconcile, sign off and supersede).
The detail of a stored reconciliation is rebuilt from the stored balances, the statement lines'
saved matches and the trust ledger, so it reads the same as the result returned when it was prepared.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission
from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.models.trust import BankAccount, TrustLedgerEntry
from aegis.models.trust_recon import BankStatement, BankStatementLine, TrustReconciliation
from aegis.trust.reconcile import Matching, StatementLine, three_way
from aegis.trust.reconciliation_service import StatementLineInput, TrustReconciliationService
from aegis.web.session import CurrentUser, DbSession, SessionUser

router = APIRouter(prefix="/api/trust")


class StatementLineIn(BaseModel):
    posted_on: date
    amount: Decimal | str
    description: str
    reference: str | None = None


class StatementIn(BaseModel):
    bank_account_id: UUID
    period_start: date
    period_end: date
    opening_balance: Decimal | str
    closing_balance: Decimal | str
    lines: list[StatementLineIn]


class ReconcileIn(BaseModel):
    bank_account_id: UUID
    period_end: date


# --- helpers ---


def _money(value: Decimal | int | str) -> str:
    return f"{to_money(value):.2f}"


def _amount(value: Decimal | str) -> Decimal:
    try:
        return to_money(value)
    except (ValueError, ArithmeticError):
        raise AegisError("INVALID_AMOUNT", "The amount is not a valid amount. Correct the amount.") from None


def _day(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _month_end(month: date) -> date:
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


def _detail(
    session: Session, user: SessionUser, service: TrustReconciliationService, rec_id: UUID
) -> dict[str, Any]:
    rec = session.execute(
        select(TrustReconciliation).where(
            TrustReconciliation.reconciliation_id == rec_id, TrustReconciliation.firm_id == user.firm_id
        )
    ).scalar_one_or_none()
    if rec is None:
        raise NotFound(
            "RECONCILIATION_NOT_FOUND", "That reconciliation does not exist. Reload the list and try again."
        )
    account_name = session.execute(
        select(BankAccount.display_name).where(BankAccount.bank_account_id == rec.bank_account_id)
    ).scalar_one()
    signer = (
        session.execute(select(User.full_name).where(User.user_id == rec.signed_off_by)).scalar_one_or_none()
        if rec.signed_off_by is not None
        else None
    )
    statement = session.execute(
        select(BankStatement).where(BankStatement.statement_id == rec.statement_id)
    ).scalar_one()
    lines = list(
        session.scalars(
            select(BankStatementLine)
            .where(BankStatementLine.statement_id == statement.statement_id)
            .order_by(BankStatementLine.posted_on, BankStatementLine.line_id)
        )
    )

    ledger, numbers = service._ledger(rec.bank_account_id, rec.period_end)
    stored = session.execute(
        select(BankStatementLine.line_id, BankStatementLine.matched_entry_id)
        .join(BankStatement, BankStatement.statement_id == BankStatementLine.statement_id)
        .where(
            BankStatement.firm_id == user.firm_id,
            BankStatement.bank_account_id == rec.bank_account_id,
            BankStatement.period_end <= rec.period_end,
            BankStatementLine.matched_entry_id.is_not(None),
        )
    ).all()
    matches = [(row.line_id, row.matched_entry_id) for row in stored if row.matched_entry_id is not None]
    matched_ids = {entry_id for _, entry_id in matches}
    unmatched_lines = [
        StatementLine(
            line_id=ln.line_id,
            posted_on=ln.posted_on,
            amount=to_money(ln.amount),
            description=ln.description,
            reference=ln.reference,
        )
        for ln in lines
        if ln.matched_entry_id is None
    ]
    matching = Matching(
        matches=matches,
        unmatched_lines=unmatched_lines,
        unmatched_entries=[e for e in ledger if e.entry_id not in matched_ids],
    )
    result = three_way(rec.period_end, to_money(rec.bank_balance), ledger, matching)

    client_names = dict(
        session.execute(
            select(Matter.matter_id, func.coalesce(Client.display_name, Client.legal_name))
            .join(Client, Client.client_id == Matter.client_id)
            .where(Matter.matter_id.in_(list(result.per_matter)))
        )
        .tuples()
        .all()
        if result.per_matter
        else []
    )
    per_matter = sorted(
        (
            {
                "matter_id": str(matter_id),
                "matter_number": numbers.get(matter_id, ""),
                "client_name": client_names.get(matter_id, ""),
                "balance": _money(balance),
            }
            for matter_id, balance in result.per_matter.items()
        ),
        key=lambda row: (row["matter_number"], row["matter_id"]),
    )
    outstanding = [
        {
            "kind": "deposit" if e.amount > 0 else "check",
            "entry_id": str(e.entry_id),
            "date": e.transaction_date.isoformat(),
            "matter_number": numbers.get(e.matter_id, ""),
            "amount": _money(e.amount),
            "reference": e.reference,
            "payor_payee": e.payor_payee,
        }
        for e in ledger
        if e.entry_id not in matched_ids
    ]
    return {
        "reconciliation_id": str(rec.reconciliation_id),
        "bank_account_id": str(rec.bank_account_id),
        "account_name": account_name,
        "period_end": rec.period_end.isoformat(),
        "status": rec.status,
        "signed_off_by_name": signer,
        "signed_off_at": rec.signed_off_at.isoformat() if rec.signed_off_at is not None else None,
        "supersedes_id": str(rec.supersedes_id) if rec.supersedes_id is not None else None,
        "bank_balance": _money(rec.bank_balance),
        "outstanding_deposits": _money(rec.outstanding_deposits),
        "outstanding_checks": _money(rec.outstanding_checks),
        "adjusted_bank_balance": _money(rec.adjusted_bank_balance),
        "journal_balance": _money(rec.journal_balance),
        "client_ledger_total": _money(rec.client_ledger_total),
        "difference": _money(rec.difference),
        "outstanding": outstanding,
        "per_matter": per_matter,
        "explanations": result.explanations,
        "statement": {
            "statement_id": str(statement.statement_id),
            "opening_balance": _money(statement.opening_balance),
            "closing_balance": _money(statement.closing_balance),
            "lines": [
                {
                    "posted_on": ln.posted_on.isoformat(),
                    "amount": _money(ln.amount),
                    "description": ln.description,
                    "reference": ln.reference,
                    "matched": ln.matched_entry_id is not None,
                }
                for ln in lines
            ],
        },
    }


# --- reads ---


@router.get("/reconciliations/status")
def reconciliation_status(
    session: DbSession, user: CurrentUser, as_of: date | None = None
) -> dict[str, Any]:
    if Permission.view_trust not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to view trust reconciliations. "
            "Ask a managing partner to change your role.",
        )
    service = TrustReconciliationService(session, user)
    day = as_of or firm_today(session, user.firm_id)
    months = service.status_by_month(day)
    accounts = session.execute(
        select(BankAccount.bank_account_id, BankAccount.display_name)
        .where(
            BankAccount.firm_id == user.firm_id,
            BankAccount.kind == "TRUST",
            BankAccount.is_active.is_(True),
        )
        .order_by(BankAccount.display_name, BankAccount.bank_account_id)
    ).all()
    active_entries = {
        (account_id, entry_day.replace(day=1))
        for account_id, entry_day in session.execute(
            select(TrustLedgerEntry.bank_account_id, TrustLedgerEntry.transaction_date).where(
                TrustLedgerEntry.firm_id == user.firm_id
            )
        )
    }
    statements = {
        (account_id, end.replace(day=1))
        for account_id, end in session.execute(
            select(BankStatement.bank_account_id, BankStatement.period_end).where(
                BankStatement.firm_id == user.firm_id
            )
        )
    }
    by_account: dict[UUID, list[dict[str, Any]]] = {account_id: [] for account_id, _ in accounts}
    for item in months:
        state = item.status
        key = (item.bank_account_id, item.month)
        if state == "missing" and key not in active_entries and key not in statements:
            state = "no_activity"
        by_account.setdefault(item.bank_account_id, []).append(
            {
                "month": item.month.strftime("%Y-%m"),
                "period_end": _month_end(item.month).isoformat(),
                "state": state,
                "reconciliation_id": str(item.reconciliation_id) if item.reconciliation_id else None,
            }
        )
    return {
        "accounts": [
            {"bank_account_id": str(account_id), "name": name, "months": by_account[account_id]}
            for account_id, name in accounts
        ]
    }


@router.get("/reconciliations/{reconciliation_id}")
def reconciliation_detail(reconciliation_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    if Permission.view_trust not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            "You don't have permission to view trust reconciliations. "
            "Ask a managing partner to change your role.",
        )
    return _detail(session, user, TrustReconciliationService(session, user), reconciliation_id)


# --- writes ---


@router.post("/statements")
def add_statement(body: StatementIn, session: DbSession, user: CurrentUser) -> dict[str, str]:
    service = TrustReconciliationService(session, user)
    lines: list[StatementLineInput] = [
        (ln.posted_on, _amount(ln.amount), ln.description, ln.reference) for ln in body.lines
    ]
    statement_id = service.add_statement(
        body.bank_account_id,
        body.period_start,
        body.period_end,
        _amount(body.opening_balance),
        _amount(body.closing_balance),
        lines,
    )
    return {"statement_id": str(statement_id)}


@router.post("/reconciliations")
def reconcile(body: ReconcileIn, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    service = TrustReconciliationService(session, user)
    result = service.reconcile(body.bank_account_id, body.period_end)
    return _detail(session, user, service, result.reconciliation_id)


@router.post("/reconciliations/{reconciliation_id}/sign-off")
def sign_off(reconciliation_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    service = TrustReconciliationService(session, user)
    service.sign_off(reconciliation_id)
    return _detail(session, user, service, reconciliation_id)


@router.post("/reconciliations/{reconciliation_id}/supersede")
def supersede(reconciliation_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    service = TrustReconciliationService(session, user)
    result = service.supersede(reconciliation_id)
    return _detail(session, user, service, result.reconciliation_id)
