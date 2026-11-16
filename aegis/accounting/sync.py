"""The accounting sync service: gather a month, build its summary journal, record the simulated post.

Nothing leaves the machine: posting to QuickBooks Online or Xero is simulated (docs/demo-edition.md
section 9) by recording the journal the sync would post in ``accounting_sync_runs`` and
``accounting_journal_lines``. The chart lives in ``accounting_accounts``; each account carries a
fictional external id such as ``QBO-1200``.

The month is read from the books of the whole firm (the ledger has to tie, so ethical walls do not
apply here; the permission ``view_firm_financials`` does):

- invoices and credit memos dated in the month (status issued, sent or void), by the practice area
  of their matter; an invoice voided in the month is posted again with the opposite sign;
- payment applications dated in the month by method and source, a TRUST payment from its trust
  account; negative applications (reversals, returned payments) are posted as returns;
- credits and write-offs dated in the month;
- trust ledger entries dated in the month by trust account: deposits, disbursements, refunds,
  reversals (under the type of the entry they reverse) and transfers between trust accounts. Trust
  money applied to invoices is posted through the TRUST payments; any part of it that the payment
  applications do not account for is posted as a deposit or disbursement, so client trust liability
  per account always moves by the trust ledger's net amount.
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Date, case, cast, func, literal_column, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, aliased

from aegis.accounting.journal import (
    DEFAULT_CHART,
    ZERO,
    AccountKind,
    ChartAccount,
    CreditOrWriteOff,
    InvoiceIssued,
    JournalLine,
    MonthInputs,
    PaymentApplied,
    TrustAccount,
    TrustMovement,
    TrustTransfer,
    TrustType,
    build_journal,
)
from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.core.money import to_money
from aegis.errors import AegisError, PermissionDenied, from_db_message
from aegis.models.accounting import (
    SYNC_TARGET,
    AccountingAccount,
    AccountingJournalLine,
    AccountingSyncRun,
)
from aegis.models.ar import InvoiceAdjustment, Payment, PaymentApplication
from aegis.models.billing import Invoice
from aegis.models.matters import Matter
from aegis.models.platform import Firm
from aegis.models.trust import BankAccount, TrustLedgerEntry
from aegis.web.session import SessionUser

__all__ = [
    "AccountingSyncService",
    "JournalPreview",
    "SyncRunSummary",
    "month_bounds",
]

T = TypeVar("T")

_ISSUED_STATUSES = ("ISSUED", "SENT", "VOID")
_DIMENSION_LENGTH = 100


def month_bounds(year: int, month: int) -> tuple[date, date]:
    """The first and last day of a calendar month."""
    if not 1 <= month <= 12 or not 1900 <= year <= 9999:
        raise AegisError("INVALID_PERIOD", "Choose a month from 1 to 12 and a four-digit year.")
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


@dataclass(frozen=True)
class JournalPreview:
    """The summary journal a sync would post for one month and target."""

    target: str
    period_start: date
    period_end: date
    lines: tuple[JournalLine, ...]
    total_debits: Decimal
    total_credits: Decimal


@dataclass(frozen=True)
class SyncRunSummary:
    """One recorded sync run."""

    run_id: UUID
    target: str
    period_start: date
    period_end: date
    status: str
    total_debits: Decimal
    total_credits: Decimal
    message: str | None
    created_by: UUID
    created_at: datetime
    posted_at: datetime | None


def _money(value: Any) -> Decimal:
    return to_money(Decimal(0) if value is None else value)


_KINDS: dict[str, AccountKind] = {
    "ASSET": "ASSET",
    "LIABILITY": "LIABILITY",
    "EQUITY": "EQUITY",
    "INCOME": "INCOME",
    "EXPENSE": "EXPENSE",
    "CONTRA_INCOME": "CONTRA_INCOME",
}


def cast_kind(value: str) -> AccountKind:
    """The account kind of a stored chart row."""
    kind = _KINDS.get(value)
    if kind is None:
        raise AegisError("INVALID_ACCOUNT_KIND", f"The chart has an account of unknown kind {value!r}.")
    return kind


def _trust_type(value: str | None) -> TrustType:
    return "SEPARATE_INTEREST" if value == "SEPARATE_INTEREST" else "IOLTA"


def _movement(
    account: TrustAccount, amount: Decimal, outgoing: str = "DISBURSEMENT"
) -> TrustMovement | None:
    """A trust movement for a signed net amount: in is a deposit, out a disbursement (or refund)."""
    if amount > 0:
        return TrustMovement("DEPOSIT", account, amount)
    if amount < 0:
        return TrustMovement("REFUND" if outgoing == "REFUND" else "DISBURSEMENT", account, -amount)
    return None


def _pair_transfers(
    nets: dict[TrustAccount, Decimal],
) -> tuple[list[TrustTransfer], list[TrustMovement]]:
    """Pair the net transfers of each trust account into transfers between accounts.

    Whatever cannot be paired (transfers whose other side is outside the month) becomes a deposit or
    a disbursement of that account.
    """
    senders = sorted(((a, -n) for a, n in nets.items() if n < 0), key=lambda item: item[0].name)
    receivers = sorted(((a, n) for a, n in nets.items() if n > 0), key=lambda item: item[0].name)
    transfers: list[TrustTransfer] = []
    s = r = 0
    sent = [amount for _, amount in senders]
    received = [amount for _, amount in receivers]
    while s < len(senders) and r < len(receivers):
        amount = min(sent[s], received[r])
        transfers.append(TrustTransfer(senders[s][0], receivers[r][0], amount))
        sent[s] -= amount
        received[r] -= amount
        if sent[s] == 0:
            s += 1
        if received[r] == 0:
            r += 1
    leftovers: list[TrustMovement] = []
    for (account, _), rest in zip(senders, sent, strict=True):
        movement = _movement(account, -rest)
        if movement is not None:
            leftovers.append(movement)
    for (account, _), rest in zip(receivers, received, strict=True):
        movement = _movement(account, rest)
        if movement is not None:
            leftovers.append(movement)
    return transfers, leftovers


class AccountingSyncService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self) -> None:
        if Permission.view_firm_financials not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You don't have permission to see or sync the firm's books. "
                "Ask a managing partner to change your role.",
            )

    @staticmethod
    def _target(target: str) -> str:
        cleaned = (target or "").strip().upper()
        if cleaned not in SYNC_TARGET:
            raise AegisError(
                "INVALID_TARGET", "Choose QBO (QuickBooks Online) or XERO as the sync target."
            )
        return cleaned

    def _write(self, reason: str, action: Callable[[], T]) -> T:
        """Run ``action`` and flush inside a savepoint, with the audit reason set."""
        with with_reason(self.session, reason):
            try:
                with self.session.begin_nested():
                    result = action()
                    self.session.flush()
            except IntegrityError as exc:
                if "accounting_sync_runs_posted_idx" in str(exc.orig):
                    raise self._already_posted() from None
                raise
            except DBAPIError as exc:
                error = from_db_message(str(exc.orig))
                if error is not None:
                    raise error from None
                raise
        return result

    @staticmethod
    def _already_posted() -> AegisError:
        return AegisError(
            "ALREADY_POSTED",
            "The journal of this month was already posted to this target. A posted run is final.",
        )

    def _firm_timezone(self) -> str:
        zone = self.session.execute(
            select(Firm.timezone).where(Firm.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        return zone or "America/New_York"

    # --- chart ---

    def _ensure_chart(self) -> dict[str, UUID]:
        existing = {
            code: account_id
            for code, account_id in self.session.execute(
                select(AccountingAccount.code, AccountingAccount.account_id).where(
                    AccountingAccount.firm_id == self.user.firm_id
                )
            ).tuples().all()
        }
        missing = [account for account in DEFAULT_CHART if account.code not in existing]
        if missing:

            def action() -> list[AccountingAccount]:
                rows = [
                    AccountingAccount(
                        firm_id=self.user.firm_id,
                        code=account.code,
                        name=account.name,
                        kind=account.kind,
                        target_ref=f"QBO-{account.code}",
                    )
                    for account in missing
                ]
                self.session.add_all(rows)
                return rows

            for row in self._write("Set up the accounting chart", action):
                existing[row.code] = row.account_id
        return existing

    def ensure_chart(self) -> dict[str, UUID]:
        """Create the accounts of the default chart that the firm lacks. Returns code -> account id."""
        self._need()
        return self._ensure_chart()

    def _chart(self) -> list[ChartAccount]:
        rows = self.session.execute(
            select(AccountingAccount.code, AccountingAccount.name, AccountingAccount.kind).where(
                AccountingAccount.firm_id == self.user.firm_id
            )
        ).tuples().all()
        if not rows:
            return list(DEFAULT_CHART)
        chart = {account.code: account for account in DEFAULT_CHART}
        for code, name, kind in rows:
            default = chart.get(code)
            account_kind: AccountKind = default.kind if default else cast_kind(kind)
            chart[code] = ChartAccount(code, name, account_kind)
        return list(chart.values())

    # --- gathering the month ---

    def _invoices(self, start: date, end: date) -> list[InvoiceIssued]:
        firm = self.user.firm_id
        area = Matter.practice_area
        issued = self.session.execute(
            select(
                area,
                func.sum(Invoice.fees_total),
                func.sum(Invoice.expenses_total),
                func.sum(Invoice.total),
            )
            .select_from(Invoice)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(Invoice.firm_id == firm, Invoice.status.in_(_ISSUED_STATUSES))
            .where(Invoice.invoice_date >= start, Invoice.invoice_date <= end)
            .group_by(area)
            .order_by(area)
        ).tuples().all()
        local_void = cast(func.timezone(self._firm_timezone(), Invoice.void_at), Date)
        voided_on = func.greatest(func.coalesce(local_void, Invoice.invoice_date), Invoice.invoice_date)
        voided = self.session.execute(
            select(
                area,
                func.sum(Invoice.fees_total),
                func.sum(Invoice.expenses_total),
                func.sum(Invoice.total),
            )
            .select_from(Invoice)
            .join(Matter, Matter.matter_id == Invoice.matter_id)
            .where(Invoice.firm_id == firm, Invoice.status == "VOID")
            .where(voided_on >= start, voided_on <= end)
            .group_by(area)
            .order_by(area)
        ).tuples().all()
        result: list[InvoiceIssued] = []
        for rows, sign in ((issued, 1), (voided, -1)):
            for practice_area, fees, expenses, total in rows:
                fees_total, expenses_total, invoice_total = _money(fees), _money(expenses), _money(total)
                # invoices.total = fees_total + expenses_total - adjustments_total (write-downs are
                # positive), so the adjustment InvoiceIssued adds to the fees is the negative of
                # adjustments_total; taking it from the stored total keeps A/R equal to the invoices.
                adjustments = invoice_total - fees_total - expenses_total
                result.append(
                    InvoiceIssued(
                        fees=fees_total * sign,
                        expenses=expenses_total * sign,
                        practice_area=practice_area or "",
                        adjustments=adjustments * sign,
                    )
                )
        return result

    def _payments(
        self, start: date, end: date, trust_accounts: dict[UUID, TrustAccount]
    ) -> tuple[list[PaymentApplied], list[PaymentApplied], dict[UUID, Decimal]]:
        """Applied and returned payments, and the net applied from trust per trust bank account."""
        # A literal, not a bound parameter: the same expression appears in SELECT and GROUP BY.
        positive = PaymentApplication.amount > literal_column("0")
        rows = self.session.execute(
            select(
                Payment.method,
                Payment.bank_account_id,
                positive.label("applied"),
                func.sum(PaymentApplication.amount),
            )
            .select_from(PaymentApplication)
            .join(Payment, Payment.payment_id == PaymentApplication.payment_id)
            .where(PaymentApplication.firm_id == self.user.firm_id)
            .where(PaymentApplication.applied_on >= start, PaymentApplication.applied_on <= end)
            .group_by(Payment.method, Payment.bank_account_id, positive)
            .order_by(Payment.method, Payment.bank_account_id, positive)
        ).tuples().all()
        applied: list[PaymentApplied] = []
        returned: list[PaymentApplied] = []
        from_trust: dict[UUID, Decimal] = defaultdict(lambda: ZERO)
        for method, bank_account_id, is_applied, total in rows:
            amount = _money(total)
            if amount == 0:
                continue
            if method == "TRUST":
                account = trust_accounts.get(bank_account_id)
                if account is None:
                    raise AegisError(
                        "TRUST_ACCOUNT_NOT_FOUND",
                        "A payment from trust names a bank account that is not a trust account.",
                    )
                payment = PaymentApplied(abs(amount), method, "TRUST", account)
                from_trust[bank_account_id] += amount
            else:
                payment = PaymentApplied(abs(amount), method)
            (applied if is_applied else returned).append(payment)
        return applied, returned, dict(from_trust)

    def _adjustments(self, start: date, end: date) -> list[CreditOrWriteOff]:
        rows = self.session.execute(
            select(InvoiceAdjustment.kind, func.sum(InvoiceAdjustment.amount))
            .where(InvoiceAdjustment.firm_id == self.user.firm_id)
            .where(InvoiceAdjustment.adjusted_on >= start, InvoiceAdjustment.adjusted_on <= end)
            .group_by(InvoiceAdjustment.kind)
            .order_by(InvoiceAdjustment.kind)
        ).tuples().all()
        return [
            CreditOrWriteOff(_money(total), "WRITE_OFF" if kind == "WRITE_OFF" else "CREDIT")
            for kind, total in rows
            if _money(total) > 0
        ]

    def _trust_accounts(self) -> dict[UUID, TrustAccount]:
        rows = self.session.execute(
            select(BankAccount.bank_account_id, BankAccount.display_name, BankAccount.trust_type)
            .where(BankAccount.firm_id == self.user.firm_id, BankAccount.kind == "TRUST")
            .order_by(BankAccount.display_name, BankAccount.bank_account_id)
        ).tuples().all()
        return {
            bank_account_id: TrustAccount(name[:_DIMENSION_LENGTH], _trust_type(trust_type))
            for bank_account_id, name, trust_type in rows
        }

    def _trust(
        self,
        start: date,
        end: date,
        trust_accounts: dict[UUID, TrustAccount],
        from_trust: dict[UUID, Decimal],
    ) -> tuple[list[TrustMovement], list[TrustTransfer]]:
        reversed_entry = aliased(TrustLedgerEntry)
        # Literals, not bound parameters: the expression appears in SELECT and GROUP BY.
        reversed_kind = func.coalesce(reversed_entry.entry_type, literal_column("'OTHER'"))
        kind = case(
            (TrustLedgerEntry.entry_type == literal_column("'REVERSAL'"), reversed_kind),
            else_=TrustLedgerEntry.entry_type,
        ).label("kind")
        rows = self.session.execute(
            select(TrustLedgerEntry.bank_account_id, kind, func.sum(TrustLedgerEntry.amount))
            .outerjoin(reversed_entry, reversed_entry.entry_id == TrustLedgerEntry.reverses_entry_id)
            .where(TrustLedgerEntry.firm_id == self.user.firm_id)
            .where(TrustLedgerEntry.transaction_date >= start, TrustLedgerEntry.transaction_date <= end)
            .group_by(TrustLedgerEntry.bank_account_id, kind)
            .order_by(TrustLedgerEntry.bank_account_id, kind)
        ).tuples().all()
        movements: list[TrustMovement] = []
        transfer_nets: dict[TrustAccount, Decimal] = {}
        applied_from_ledger: dict[UUID, Decimal] = defaultdict(lambda: ZERO)
        for bank_account_id, entry_kind, total in rows:
            account = trust_accounts.get(bank_account_id)
            if account is None:
                raise AegisError(
                    "TRUST_ACCOUNT_NOT_FOUND",
                    "A trust ledger entry names a bank account that is not a trust account.",
                )
            amount = _money(total)
            if entry_kind == "INVOICE_APPLICATION":
                applied_from_ledger[bank_account_id] += amount
            elif entry_kind in ("TRANSFER_IN", "TRANSFER_OUT"):
                transfer_nets[account] = transfer_nets.get(account, ZERO) + amount
            else:
                movement = _movement(account, amount, entry_kind)
                if movement is not None:
                    movements.append(movement)
        # Trust money applied to invoices: the TRUST payments post it; the rest is a plain movement.
        for bank_account_id in sorted(set(applied_from_ledger) | set(from_trust), key=str):
            account = trust_accounts.get(bank_account_id)
            if account is None:
                continue
            rest = applied_from_ledger.get(bank_account_id, ZERO) + from_trust.get(bank_account_id, ZERO)
            movement = _movement(account, rest)
            if movement is not None:
                movements.append(movement)
        transfers, leftovers = _pair_transfers(transfer_nets)
        return movements + leftovers, transfers

    def _gather(self, start: date, end: date) -> MonthInputs:
        trust_accounts = self._trust_accounts()
        payments, returned, from_trust = self._payments(start, end, trust_accounts)
        movements, transfers = self._trust(start, end, trust_accounts, from_trust)
        return MonthInputs(
            period_start=start,
            period_end=end,
            invoices=tuple(self._invoices(start, end)),
            payments=tuple(payments),
            returned_payments=tuple(returned),
            credits_and_write_offs=tuple(self._adjustments(start, end)),
            trust_movements=tuple(movements),
            trust_transfers=tuple(transfers),
        )

    def gather(self, year: int, month: int) -> MonthInputs:
        """Everything of one month that the summary journal posts, read from the books."""
        self._need()
        start, end = month_bounds(year, month)
        return self._gather(start, end)

    # --- preview, post and list ---

    def _journal(self, target: str, year: int, month: int) -> JournalPreview:
        cleaned = self._target(target)
        start, end = month_bounds(year, month)
        try:
            lines = build_journal(self._gather(start, end), self._chart())
        except ValueError as exc:
            raise AegisError(
                "JOURNAL_INVALID", f"The journal of this month cannot be built: {exc}"
            ) from None
        return JournalPreview(
            target=cleaned,
            period_start=start,
            period_end=end,
            lines=tuple(lines),
            total_debits=sum((line.debit for line in lines), ZERO),
            total_credits=sum((line.credit for line in lines), ZERO),
        )

    def preview(self, target: str, year: int, month: int) -> JournalPreview:
        """The journal a sync of the month would post, with its totals. Writes nothing."""
        self._need()
        return self._journal(target, year, month)

    def _posted_run(self, target: str, end: date) -> UUID | None:
        return self.session.execute(
            select(AccountingSyncRun.run_id).where(
                AccountingSyncRun.firm_id == self.user.firm_id,
                AccountingSyncRun.target == target,
                AccountingSyncRun.period_end == end,
                AccountingSyncRun.status == "POSTED",
            )
        ).scalar_one_or_none()

    def post(self, target: str, year: int, month: int, *, posted_at: datetime | None = None) -> UUID:
        """Record the simulated post of the month's journal. Returns the run id.

        ``posted_at`` dates the post (the demo uses it); it defaults to now.
        """
        self._need()
        journal = self._journal(target, year, month)
        if self._posted_run(journal.target, journal.period_end) is not None:
            raise self._already_posted()
        if journal.total_debits != journal.total_credits:
            raise AegisError("JOURNAL_INVALID", "The journal of this month does not balance.")
        accounts = self._ensure_chart()
        missing = sorted({line.account_code for line in journal.lines} - set(accounts))
        if missing:
            raise AegisError("ACCOUNT_NOT_FOUND", f"The chart has no account {', '.join(missing)}.")

        def action() -> UUID:
            run = AccountingSyncRun(
                firm_id=self.user.firm_id,
                target=journal.target,
                period_start=journal.period_start,
                period_end=journal.period_end,
                status="DRAFT",
                total_debits=journal.total_debits,
                total_credits=journal.total_credits,
                message=f"Simulated {journal.target} summary journal: {len(journal.lines)} lines",
                created_by=self.user.user_id,
            )
            self.session.add(run)
            self.session.flush()
            self.session.add_all(
                AccountingJournalLine(
                    firm_id=self.user.firm_id,
                    run_id=run.run_id,
                    account_id=accounts[line.account_code],
                    debit=line.debit,
                    credit=line.credit,
                    memo=line.memo,
                    dimension=line.dimension[:_DIMENSION_LENGTH] if line.dimension else None,
                    sort_order=index,
                )
                for index, line in enumerate(journal.lines)
            )
            self.session.flush()
            run.status = "POSTED"
            run.posted_at = posted_at if posted_at is not None else datetime.now(UTC)
            return run.run_id

        return self._write(f"Posted the {journal.target} summary journal of {year}-{month:02d}", action)

    def list_runs(self, target: str | None = None) -> list[SyncRunSummary]:
        """The firm's sync runs, newest period first."""
        self._need()
        stmt = select(AccountingSyncRun).where(AccountingSyncRun.firm_id == self.user.firm_id)
        if target is not None:
            stmt = stmt.where(AccountingSyncRun.target == self._target(target))
        stmt = stmt.order_by(
            AccountingSyncRun.period_end.desc(),
            AccountingSyncRun.target,
            AccountingSyncRun.created_at.desc(),
        )
        return [
            SyncRunSummary(
                run_id=run.run_id,
                target=run.target,
                period_start=run.period_start,
                period_end=run.period_end,
                status=run.status,
                total_debits=run.total_debits,
                total_credits=run.total_credits,
                message=run.message,
                created_by=run.created_by,
                created_at=run.created_at,
                posted_at=run.posted_at,
            )
            for run in self.session.execute(stmt).scalars().all()
        ]

