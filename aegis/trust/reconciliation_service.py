"""Monthly three-way trust reconciliation (trust rules 14 to 16): statements, matching, sign-off."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TypeVar
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.models.matters import Matter
from aegis.models.trust import BankAccount, TrustLedgerEntry
from aegis.models.trust_ops import TrustDepositClearance
from aegis.models.trust_recon import BankStatement, BankStatementLine, TrustReconciliation
from aegis.trust.reconcile import LedgerItem, Matching, StatementLine, ThreeWay, match_lines, three_way
from aegis.web.session import SessionUser

T = TypeVar("T")

StatementLineInput = tuple[date, Decimal | int | str, str, str | None]


@dataclass(frozen=True)
class OutstandingItem:
    entry_id: UUID
    kind: str  # "DEPOSIT" or "CHECK"
    transaction_date: date
    matter_number: str
    amount: Decimal  # signed as stored
    reference: str | None


@dataclass(frozen=True)
class MatterBalance:
    matter_id: UUID
    matter_number: str
    balance: Decimal


@dataclass(frozen=True)
class ReconciliationResult:
    reconciliation_id: UUID
    bank_account_id: UUID
    period_end: date
    statement_id: UUID
    status: str
    bank_balance: Decimal
    outstanding_deposits: Decimal
    outstanding_checks: Decimal
    adjusted_bank_balance: Decimal
    journal_balance: Decimal
    client_ledger_total: Decimal
    difference: Decimal
    outstanding: list[OutstandingItem] = field(default_factory=list)
    per_matter: list[MatterBalance] = field(default_factory=list)
    explanations: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MonthStatus:
    bank_account_id: UUID
    month: date  # first day of the month
    status: str  # "reconciled", "draft" or "missing"
    reconciliation_id: UUID | None


def _month_start(value: date) -> date:
    return value.replace(day=1)


def _next_month(value: date) -> date:
    return date(value.year + 1, 1, 1) if value.month == 12 else date(value.year, value.month + 1, 1)


class TrustReconciliationService:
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

    def _write(self, reason: str, action: Callable[[], T]) -> T:
        """Run ``action`` and flush in a savepoint with the audit reason set.

        Guard errors become AegisError.
        """
        with with_reason(self.session, reason):
            try:
                with self.session.begin_nested():
                    result = action()
                    self.session.flush()
            except DBAPIError as exc:
                error = from_db_message(str(exc.orig))
                if error is not None:
                    raise error from None
                raise
        return result

    def _trust_account(self, bank_account_id: UUID) -> BankAccount:
        account = self.session.execute(
            select(BankAccount).where(
                BankAccount.bank_account_id == bank_account_id, BankAccount.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if account is None:
            raise NotFound(
                "BANK_ACCOUNT_NOT_FOUND",
                "That bank account does not exist. Pick one from the list.",
            )
        if account.kind != "TRUST":
            raise AegisError(
                "STATEMENT_NOT_TRUST",
                "Only a trust account is reconciled. Choose a trust account.",
            )
        return account

    def _reconciliation(self, reconciliation_id: UUID) -> TrustReconciliation:
        row = self.session.execute(
            select(TrustReconciliation).where(
                TrustReconciliation.reconciliation_id == reconciliation_id,
                TrustReconciliation.firm_id == self.user.firm_id,
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound(
                "RECONCILIATION_NOT_FOUND",
                "That reconciliation does not exist. Reload the list and try again.",
            )
        return row

    # --- statements ---

    def add_statement(
        self,
        bank_account_id: UUID,
        period_start: date,
        period_end: date,
        opening_balance: Decimal | int | str,
        closing_balance: Decimal | int | str,
        lines: Sequence[StatementLineInput],
        source: str = "IMPORTED",
    ) -> UUID:
        self._need(Permission.trust_reconcile, "record a bank statement")
        self._trust_account(bank_account_id)
        if period_end < period_start:
            raise AegisError(
                "STATEMENT_PERIOD",
                "The statement ends before it starts. Check the period dates and try again.",
            )
        cleaned: list[tuple[date, Decimal, str, str | None]] = []
        for posted_on, amount, description, reference in lines:
            value = to_money(amount)
            if value == 0:
                raise AegisError(
                    "STATEMENT_LINE_AMOUNT",
                    "A statement line cannot be for 0.00. Remove it or enter the amount.",
                )
            cleaned.append((posted_on, value, description.strip() or "Statement line", reference))

        def action() -> UUID:
            statement = BankStatement(
                firm_id=self.user.firm_id,
                bank_account_id=bank_account_id,
                period_start=period_start,
                period_end=period_end,
                opening_balance=to_money(opening_balance),
                closing_balance=to_money(closing_balance),
                source=source,
                created_by=self.user.user_id,
            )
            self.session.add(statement)
            self.session.flush()
            for posted_on, value, description, reference in cleaned:
                self.session.add(
                    BankStatementLine(
                        firm_id=self.user.firm_id,
                        statement_id=statement.statement_id,
                        posted_on=posted_on,
                        amount=value,
                        description=description,
                        reference=reference,
                    )
                )
            return statement.statement_id

        return self._write("Bank statement recorded", action)

    # --- reconciling ---

    def _ledger(self, bank_account_id: UUID, period_end: date) -> tuple[list[LedgerItem], dict[UUID, str]]:
        rows = self.session.execute(
            select(TrustLedgerEntry, Matter.matter_number, TrustDepositClearance.cleared_at)
            .join(Matter, Matter.matter_id == TrustLedgerEntry.matter_id)
            .outerjoin(TrustDepositClearance, TrustDepositClearance.entry_id == TrustLedgerEntry.entry_id)
            .where(
                TrustLedgerEntry.firm_id == self.user.firm_id,
                TrustLedgerEntry.bank_account_id == bank_account_id,
                TrustLedgerEntry.transaction_date <= period_end,
            )
            .order_by(TrustLedgerEntry.transaction_date, TrustLedgerEntry.entry_id)
        ).all()
        items: list[LedgerItem] = []
        numbers: dict[UUID, str] = {}
        for entry, matter_number, cleared_at in rows:
            numbers[entry.matter_id] = matter_number
            items.append(
                LedgerItem(
                    entry_id=entry.entry_id,
                    matter_id=entry.matter_id,
                    client_id=entry.client_id,
                    entry_type=entry.entry_type,
                    amount=to_money(entry.amount),
                    transaction_date=entry.transaction_date,
                    cleared_on=cleared_at.date() if cleared_at is not None else None,
                    reference=entry.reference_number,
                    payor_payee=entry.payor_payee,
                )
            )
        return items, numbers

    def _run(
        self, bank_account_id: UUID, period_end: date, supersedes_id: UUID | None
    ) -> ReconciliationResult:
        statement = self.session.execute(
            select(BankStatement).where(
                BankStatement.firm_id == self.user.firm_id,
                BankStatement.bank_account_id == bank_account_id,
                BankStatement.period_end == period_end,
            )
        ).scalar_one_or_none()
        if statement is None:
            raise NotFound(
                "STATEMENT_MISSING",
                f"There is no bank statement for this trust account ending {period_end.isoformat()}. "
                "Record the statement first.",
            )
        ledger, numbers = self._ledger(bank_account_id, period_end)

        statement_lines = list(
            self.session.scalars(
                select(BankStatementLine)
                .where(BankStatementLine.statement_id == statement.statement_id)
                .order_by(BankStatementLine.posted_on, BankStatementLine.line_id)
            )
        )
        # Matches already stored (this statement or an earlier one of the account) are kept.
        stored = self.session.execute(
            select(BankStatementLine.line_id, BankStatementLine.matched_entry_id, BankStatement.period_end)
            .join(BankStatement, BankStatement.statement_id == BankStatementLine.statement_id)
            .where(
                BankStatement.firm_id == self.user.firm_id,
                BankStatement.bank_account_id == bank_account_id,
                BankStatementLine.matched_entry_id.is_not(None),
            )
        ).all()
        taken_entries = {row.matched_entry_id for row in stored}
        prior = [(row.line_id, row.matched_entry_id) for row in stored if row.period_end <= period_end]
        already_lines = {row.line_id for row in stored}

        lines = [
            StatementLine(
                line_id=ln.line_id,
                posted_on=ln.posted_on,
                amount=to_money(ln.amount),
                description=ln.description,
                reference=ln.reference,
            )
            for ln in statement_lines
            if ln.line_id not in already_lines
        ]
        found = match_lines([e for e in ledger if e.entry_id not in taken_entries], lines, period_end)
        matching = Matching(
            matches=prior + found.matches,
            unmatched_lines=found.unmatched_lines,
            unmatched_entries=found.unmatched_entries,
        )
        result: ThreeWay = three_way(period_end, to_money(statement.closing_balance), ledger, matching)

        def action() -> UUID:
            for line_id, entry_id in found.matches:
                self.session.execute(
                    update(BankStatementLine)
                    .where(BankStatementLine.line_id == line_id, BankStatementLine.matched_entry_id.is_(None))
                    .values(matched_entry_id=entry_id)
                )
            row = TrustReconciliation(
                firm_id=self.user.firm_id,
                bank_account_id=bank_account_id,
                period_end=period_end,
                statement_id=statement.statement_id,
                bank_balance=result.bank_balance,
                outstanding_deposits=result.outstanding_deposits,
                outstanding_checks=result.outstanding_checks,
                adjusted_bank_balance=result.adjusted_bank_balance,
                journal_balance=result.journal_balance,
                client_ledger_total=result.client_ledger_total,
                difference=result.difference,
                status="DRAFT",
                supersedes_id=supersedes_id,
                created_by=self.user.user_id,
            )
            self.session.add(row)
            self.session.flush()
            return row.reconciliation_id

        reason = "Trust reconciliation superseded" if supersedes_id else "Trust reconciliation prepared"
        reconciliation_id = self._write(reason, action)

        matched_ids = {entry_id for _, entry_id in matching.matches}
        outstanding = [
            OutstandingItem(
                entry_id=e.entry_id,
                kind="DEPOSIT" if e.amount > 0 else "CHECK",
                transaction_date=e.transaction_date,
                matter_number=numbers.get(e.matter_id, ""),
                amount=e.amount,
                reference=e.reference,
            )
            for e in ledger
            if e.entry_id not in matched_ids
        ]
        per_matter = sorted(
            (MatterBalance(m, numbers.get(m, ""), bal) for m, bal in result.per_matter.items()),
            key=lambda b: (b.matter_number, str(b.matter_id)),
        )
        return ReconciliationResult(
            reconciliation_id=reconciliation_id,
            bank_account_id=bank_account_id,
            period_end=period_end,
            statement_id=statement.statement_id,
            status="DRAFT",
            bank_balance=result.bank_balance,
            outstanding_deposits=result.outstanding_deposits,
            outstanding_checks=result.outstanding_checks,
            adjusted_bank_balance=result.adjusted_bank_balance,
            journal_balance=result.journal_balance,
            client_ledger_total=result.client_ledger_total,
            difference=result.difference,
            outstanding=outstanding,
            per_matter=per_matter,
            explanations=result.explanations,
        )

    def reconcile(self, bank_account_id: UUID, period_end: date) -> ReconciliationResult:
        self._need(Permission.trust_reconcile, "reconcile a trust account")
        self._trust_account(bank_account_id)
        signed = self.session.execute(
            select(TrustReconciliation.reconciliation_id).where(
                TrustReconciliation.firm_id == self.user.firm_id,
                TrustReconciliation.bank_account_id == bank_account_id,
                TrustReconciliation.status == "SIGNED_OFF",
                func.date_trunc("month", TrustReconciliation.period_end) == _month_start(period_end),
            )
        ).first()
        if signed is not None:
            raise AegisError(
                "RECONCILIATION_EXISTS",
                "This account and month already has a signed-off reconciliation. Supersede it instead.",
            )
        return self._run(bank_account_id, period_end, None)

    def sign_off(self, reconciliation_id: UUID) -> None:
        self._need(Permission.trust_reconcile, "sign off a trust reconciliation")
        row = self._reconciliation(reconciliation_id)

        def action() -> None:
            row.status = "SIGNED_OFF"
            row.signed_off_by = self.user.user_id
            row.signed_off_at = datetime.now(UTC)

        self._write("Trust reconciliation signed off", action)

    def supersede(self, reconciliation_id: UUID) -> ReconciliationResult:
        self._need(Permission.trust_reconcile, "supersede a trust reconciliation")
        original = self._reconciliation(reconciliation_id)
        if original.status != "SIGNED_OFF":
            raise AegisError(
                "RECONCILIATION_NOT_SIGNED_OFF",
                "Only a signed-off reconciliation is superseded. Sign this one off or prepare it again.",
            )
        return self._run(original.bank_account_id, original.period_end, original.reconciliation_id)

    # --- reading ---

    def list_reconciliations(
        self, bank_account_id: UUID | None = None, year: int | None = None
    ) -> list[TrustReconciliation]:
        self._need(Permission.view_trust, "view trust reconciliations")
        stmt = select(TrustReconciliation).where(TrustReconciliation.firm_id == self.user.firm_id)
        if bank_account_id is not None:
            stmt = stmt.where(TrustReconciliation.bank_account_id == bank_account_id)
        if year is not None:
            stmt = stmt.where(
                TrustReconciliation.period_end >= date(year, 1, 1),
                TrustReconciliation.period_end <= date(year, 12, 31),
            )
        stmt = stmt.order_by(
            TrustReconciliation.period_end.desc(),
            TrustReconciliation.created_at.desc(),
            TrustReconciliation.reconciliation_id,
        )
        return list(self.session.scalars(stmt))

    def status_by_month(self, as_of: date, since: date | None = None) -> list[MonthStatus]:
        """Per trust account and month, from ``since`` (default: first ledger entry) to ``as_of``."""
        self._need(Permission.view_trust, "view trust reconciliations")
        accounts = list(
            self.session.scalars(
                select(BankAccount)
                .where(
                    BankAccount.firm_id == self.user.firm_id,
                    BankAccount.kind == "TRUST",
                    BankAccount.is_active.is_(True),
                )
                .order_by(BankAccount.bank_account_id)
            )
        )
        first_entry = dict(
            self.session.execute(
                select(TrustLedgerEntry.bank_account_id, func.min(TrustLedgerEntry.transaction_date))
                .where(TrustLedgerEntry.firm_id == self.user.firm_id)
                .group_by(TrustLedgerEntry.bank_account_id)
            )
            .tuples()
            .all()
        )
        found: dict[tuple[UUID, date], tuple[str, UUID]] = {}
        rows = self.session.execute(
            select(
                TrustReconciliation.bank_account_id,
                TrustReconciliation.period_end,
                TrustReconciliation.status,
                TrustReconciliation.reconciliation_id,
            )
            .where(TrustReconciliation.firm_id == self.user.firm_id)
            .order_by(TrustReconciliation.created_at, TrustReconciliation.reconciliation_id)
        ).all()
        for account_id, period_end, status, rec_id in rows:
            key = (account_id, _month_start(period_end))
            previous = found.get(key)
            if status == "SIGNED_OFF":
                found[key] = ("reconciled", rec_id)
            elif previous is None or previous[0] != "reconciled":
                found[key] = ("draft", rec_id)

        result: list[MonthStatus] = []
        last = _month_start(as_of)
        for account in accounts:
            start = since or first_entry.get(account.bank_account_id)
            if start is None:
                continue
            month = _month_start(start)
            while month <= last:
                status, rec_id = found.get((account.bank_account_id, month), ("missing", None))
                result.append(MonthStatus(account.bank_account_id, month, status, rec_id))
                month = _next_month(month)
        return result
