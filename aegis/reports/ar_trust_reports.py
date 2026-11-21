"""Standard reports 6 to 9 of docs/reports.md: ar_aging, trust_ledger, trust_journal and
trust_reconciliation_summary.

Each report is ``report(session, user, filters) -> ReportResult``. Ethical walls always apply: rows
of walled matters are left out of every row and every total. Rows carry a ``row_type`` key
(``item``, ``subtotal``, ``opening``, ``closing``, ``day_total``, ``client_ledger``) that is not a
column; exports read only the column keys.

Filters that ``ReportFilters`` has no field for are read from the nearest one: the trust_ledger
``matter_id`` is the single entry of ``matter_ids``, and the trust account of trust_journal and
trust_reconciliation_summary (``trust_account_id`` / ``trust_account_ids``) is ``bank_account_id``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, aliased

from aegis.ar.aging import BUCKETS, OpenItem, bucket_for
from aegis.ar.service import ARService
from aegis.auth.permissions import Permission, require_matter_access, visible_matters_clause
from aegis.core.firm_time import firm_today
from aegis.core.money import to_money
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.models.ar import InvoiceAdjustment, InvoiceDispute, PaymentApplication
from aegis.models.billing import Invoice
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import Firm, User
from aegis.models.trust import BankAccount, MatterTrustBalance, TrustLedgerEntry
from aegis.models.trust_ops import TrustDepositClearance
from aegis.models.trust_recon import TrustReconciliation
from aegis.reports.model import Column, ColumnKind, ReportFilters, ReportResult, date_text
from aegis.web.session import SessionUser

__all__ = [
    "AR_AGING_COLUMNS",
    "TRUST_JOURNAL_COLUMNS",
    "TRUST_LEDGER_COLUMNS",
    "TRUST_RECONCILIATION_COLUMNS",
    "ar_aging",
    "trust_journal",
    "trust_ledger",
    "trust_reconciliation_summary",
]

ZERO = Decimal("0.00")

# The report model has no "flag" kind yet; such a cell shows True/False as text.
_FLAG = cast(ColumnKind, "flag")

_BUCKET_KEYS: dict[str, str] = {
    BUCKETS[0]: "bucket_0_30",
    BUCKETS[1]: "bucket_31_60",
    BUCKETS[2]: "bucket_61_90",
    BUCKETS[3]: "bucket_91_120",
    BUCKETS[4]: "bucket_over_120",
}

AR_AGING_COLUMNS: tuple[Column, ...] = (
    Column("client", "Client"),
    Column("invoice_number", "Invoice"),
    Column("invoice_date", "Invoice date", "date"),
    Column("matter_number", "Matter"),
    Column("age_days", "Days", "count"),
    Column("bucket_0_30", "0-30", "money"),
    Column("bucket_31_60", "31-60", "money"),
    Column("bucket_61_90", "61-90", "money"),
    Column("bucket_91_120", "91-120", "money"),
    Column("bucket_over_120", "Over 120", "money"),
    Column("balance", "Balance", "money"),
    Column("disputed", "Disputed", _FLAG),
)

TRUST_LEDGER_COLUMNS: tuple[Column, ...] = (
    Column("entry_date", "Date", "date"),
    Column("entry_type", "Type"),
    Column("description", "Description"),
    Column("reference", "Reference"),
    Column("deposits", "Deposits", "money"),
    Column("withdrawals", "Withdrawals", "money"),
    Column("balance", "Balance", "money"),
)

TRUST_JOURNAL_COLUMNS: tuple[Column, ...] = (
    Column("entry_date", "Date", "date"),
    Column("entry_type", "Type"),
    Column("client", "Client"),
    Column("matter_number", "Matter"),
    Column("description", "Description"),
    Column("reference", "Reference"),
    Column("deposits", "Deposits", "money"),
    Column("withdrawals", "Withdrawals", "money"),
    Column("balance", "Balance", "money"),
    # Part B (client ledger listing) rows use client, matter_number and ledger_balance.
    Column("ledger_balance", "Ledger balance", "money"),
)

TRUST_RECONCILIATION_COLUMNS: tuple[Column, ...] = (
    Column("trust_account", "Trust account"),
    Column("month", "Month"),
    Column("bank_statement_balance", "Bank statement balance", "money"),
    Column("outstanding_deposits", "Outstanding deposits", "money"),
    Column("outstanding_checks", "Outstanding checks", "money"),
    Column("adjusted_bank_balance", "Adjusted bank balance", "money"),
    Column("journal_balance", "Journal balance", "money"),
    Column("client_ledger_total", "Client ledger total", "money"),
    Column("difference", "Difference", "money"),
    Column("status", "Status"),
    Column("signed_off_by", "Signed off by"),
    Column("signed_off_at", "Signed off", "date"),
)


# --------------------------------------------------------------------------- helpers


def _need(user: SessionUser, permission: Permission, action: str) -> None:
    if permission not in user.permissions:
        raise PermissionDenied(
            "PERMISSION_DENIED",
            f"You don't have permission to {action}. Ask a managing partner to change your role.",
        )


def _required(value: date | None, name: str, report: str) -> date:
    if value is None:
        raise AegisError(
            "REPORT_FILTER_REQUIRED",
            f"The {report} report needs a {name}. Choose one and run the report again.",
        )
    return value


def _date_range(filters: ReportFilters, report: str) -> tuple[date, date]:
    date_from = _required(filters.date_from, "start date", report)
    date_to = _required(filters.date_to, "end date", report)
    if date_to < date_from:
        raise AegisError(
            "REPORT_DATE_RANGE",
            "The end date is before the start date. Check the dates and run the report again.",
        )
    return date_from, date_to


def _client_name() -> Any:
    return func.coalesce(Client.display_name, Client.legal_name)


def _client_labels(session: Session, user: SessionUser, ids: tuple[UUID, ...]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = session.execute(
        select(Client.client_id, _client_name()).where(
            Client.firm_id == user.firm_id, Client.client_id.in_(ids)
        )
    ).tuples()
    return {client_id: name for client_id, name in rows.all()}


def _matter_labels(session: Session, user: SessionUser, ids: tuple[UUID, ...]) -> dict[UUID, str]:
    if not ids:
        return {}
    rows = session.execute(
        select(Matter.matter_id, Matter.matter_number).where(
            Matter.firm_id == user.firm_id,
            Matter.matter_id.in_(ids),
            visible_matters_clause(user.user_id),
        )
    ).tuples()
    return {matter_id: number for matter_id, number in rows.all()}


def _trust_account(session: Session, user: SessionUser, bank_account_id: UUID) -> BankAccount:
    account = session.execute(
        select(BankAccount).where(
            BankAccount.bank_account_id == bank_account_id, BankAccount.firm_id == user.firm_id
        )
    ).scalar_one_or_none()
    if account is None:
        raise NotFound("BANK_ACCOUNT_NOT_FOUND", "That bank account does not exist. Pick one from the list.")
    if account.kind != "TRUST":
        raise AegisError("NOT_TRUST_ACCOUNT", "This report is for trust accounts. Choose a trust account.")
    return account


def _type_text(entry_type: str) -> str:
    """'INVOICE_APPLICATION' -> 'Invoice application'."""
    return entry_type.replace("_", " ").capitalize()


def _in_out(amount: Decimal) -> tuple[Decimal | None, Decimal | None]:
    """(deposits, withdrawals); a withdrawal is shown as a positive number."""
    if amount >= 0:
        return amount, None
    return None, -amount


def _cleared_at() -> Any:
    return func.coalesce(TrustDepositClearance.cleared_at, TrustLedgerEntry.cleared_at)


def _uncleared(entry_type: str, cleared_at: datetime | None, as_of: date) -> bool:
    return entry_type == "DEPOSIT" and (cleared_at is None or cleared_at.date() > as_of)


def _now() -> datetime:
    return datetime.now(UTC)


def _month_start(value: date) -> date:
    return value.replace(day=1)


def _next_month(value: date) -> date:
    return date(value.year + 1, 1, 1) if value.month == 12 else date(value.year, value.month + 1, 1)


# --------------------------------------------------------------------------- 6. ar_aging


def ar_aging(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """What clients owe, by age, as of a date. Balances count only activity dated by ``as_of``."""
    _need(user, Permission.run_reports, "run reports")
    as_of = filters.as_of or firm_today(session, user.firm_id)
    filters_used = filters if filters.as_of is not None else ReportFilters(
        as_of=as_of, client_ids=filters.client_ids, matter_ids=filters.matter_ids
    )

    paid = (
        select(func.coalesce(func.sum(PaymentApplication.amount), 0))
        .where(PaymentApplication.invoice_id == Invoice.invoice_id, PaymentApplication.applied_on <= as_of)
        .correlate(Invoice)
        .scalar_subquery()
    )
    adjusted = (
        select(func.coalesce(func.sum(InvoiceAdjustment.amount), 0))
        .where(InvoiceAdjustment.invoice_id == Invoice.invoice_id, InvoiceAdjustment.adjusted_on <= as_of)
        .correlate(Invoice)
        .scalar_subquery()
    )
    disputed = (
        select(InvoiceDispute.dispute_id)
        .where(
            InvoiceDispute.invoice_id == Invoice.invoice_id,
            InvoiceDispute.opened_on <= as_of,
            or_(InvoiceDispute.resolved_on.is_(None), InvoiceDispute.resolved_on > as_of),
        )
        .correlate(Invoice)
        .exists()
    )
    # The same visibility as the A/R service's open items: firm, ethical walls, own team's
    # matters for users without view_firm_financials.
    visibility = ARService(session, user)._matter_filters()
    stmt = (
        select(
            Invoice,
            paid.label("paid"),
            adjusted.label("adjusted"),
            disputed.label("disputed"),
            _client_name().label("client_name"),
            Matter.matter_number,
        )
        .join(Matter, Matter.matter_id == Invoice.matter_id)
        .join(Client, Client.client_id == Invoice.bill_to_client_id)
        .where(
            Invoice.firm_id == user.firm_id,
            Invoice.status.in_(("ISSUED", "SENT")),
            Invoice.credit_of_invoice_id.is_(None),
            Invoice.invoice_date <= as_of,
        )
        .where(*visibility)
    )
    if filters.client_ids:
        stmt = stmt.where(Invoice.bill_to_client_id.in_(filters.client_ids))
    if filters.matter_ids:
        stmt = stmt.where(Invoice.matter_id.in_(filters.matter_ids))

    lines: list[tuple[str, OpenItem, bool, str]] = []
    for row in session.execute(stmt).all():
        invoice: Invoice = row[0]
        item = OpenItem(
            invoice_id=invoice.invoice_id,
            client_id=invoice.bill_to_client_id,
            matter_id=invoice.matter_id,
            invoice_number=invoice.invoice_number or "",
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            total=to_money(invoice.total),
            paid=to_money(row.paid),
            adjusted=to_money(row.adjusted),
        )
        if item.balance > 0:
            lines.append((row.client_name or "", item, bool(row.disputed), row.matter_number))
    lines.sort(
        key=lambda x: (
            x[0],
            str(x[1].client_id),
            x[1].invoice_date,
            x[1].invoice_number,
            str(x[1].invoice_id),
        )
    )

    money_keys = (*_BUCKET_KEYS.values(), "balance")
    totals: dict[str, Decimal] = {k: ZERO for k in money_keys}
    rows: list[Mapping[str, object]] = []
    subtotal: dict[str, Decimal] = {}
    current: UUID | None = None
    current_name = ""

    def close_client() -> None:
        if current is not None:
            rows.append({"row_type": "subtotal", "client": f"{current_name} subtotal", **subtotal})

    for name, item, is_disputed, matter_number in lines:
        if item.client_id != current:
            close_client()
            current, current_name = item.client_id, name
            subtotal = {k: ZERO for k in money_keys}
        bucket_key = _BUCKET_KEYS[bucket_for(item.invoice_date, as_of)]
        balance = item.balance
        line: dict[str, object] = {
            "row_type": "item",
            "client": name,
            "invoice_number": item.invoice_number,
            "invoice_date": item.invoice_date,
            "matter_number": matter_number,
            "age_days": (as_of - item.invoice_date).days,
            **{k: ZERO for k in _BUCKET_KEYS.values()},
            "balance": balance,
            "disputed": is_disputed,
        }
        line[bucket_key] = balance
        rows.append(line)
        for key in (bucket_key, "balance"):
            subtotal[key] += balance
            totals[key] += balance
    close_client()

    labels = {
        **_client_labels(session, user, filters.client_ids),
        **_matter_labels(session, user, filters.matter_ids),
    }
    return ReportResult(
        key="ar_aging",
        title="A/R aging",
        filters=filters_used,
        columns=AR_AGING_COLUMNS,
        rows=tuple(rows),
        totals=totals,
        notes=(f"Balances as of {date_text(as_of)}. The grand total excludes the client subtotals.",),
        generated_at=_now(),
        labels=labels,
    )


# --------------------------------------------------------------------------- 7. trust_ledger


def trust_ledger(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """One matter's trust ledger with opening, running and closing balances."""
    _need(user, Permission.view_trust, "view trust reports")
    if len(filters.matter_ids) != 1:
        raise AegisError(
            "REPORT_FILTER_REQUIRED",
            "The trust ledger report is for one matter. Choose a matter and run the report again.",
        )
    date_from, date_to = _date_range(filters, "trust ledger")
    matter_id = filters.matter_ids[0]
    matter = session.execute(
        select(Matter).where(Matter.matter_id == matter_id, Matter.firm_id == user.firm_id)
    ).scalar_one_or_none()
    if matter is None:
        raise NotFound("MATTER_NOT_FOUND", "That matter does not exist. Pick one from the list.")
    require_matter_access(session, user.user_id, matter_id)

    opening = to_money(
        session.execute(
            select(func.coalesce(func.sum(TrustLedgerEntry.amount), 0)).where(
                TrustLedgerEntry.firm_id == user.firm_id,
                TrustLedgerEntry.matter_id == matter_id,
                TrustLedgerEntry.transaction_date < date_from,
            )
        ).scalar_one()
    )
    # Every entry through date_to: the range rows, and the cleared balance as of date_to.
    entries = session.execute(
        select(TrustLedgerEntry, _cleared_at().label("cleared"))
        .outerjoin(TrustDepositClearance, TrustDepositClearance.entry_id == TrustLedgerEntry.entry_id)
        .where(
            TrustLedgerEntry.firm_id == user.firm_id,
            TrustLedgerEntry.matter_id == matter_id,
            TrustLedgerEntry.transaction_date <= date_to,
        )
        .order_by(TrustLedgerEntry.transaction_date, TrustLedgerEntry.created_at, TrustLedgerEntry.entry_id)
    ).all()

    rows: list[Mapping[str, object]] = [
        {"row_type": "opening", "entry_date": date_from, "description": "Opening balance", "balance": opening}
    ]
    balance = opening
    deposits_total = ZERO
    withdrawals_total = ZERO
    cleared = ZERO
    for entry, cleared_at in entries:
        amount = to_money(entry.amount)
        uncleared = _uncleared(entry.entry_type, cleared_at, date_to)
        if not uncleared:
            cleared += amount
        if entry.transaction_date < date_from:
            continue
        balance += amount
        deposits, withdrawals = _in_out(amount)
        deposits_total += deposits or ZERO
        withdrawals_total += withdrawals or ZERO
        description = entry.memo or ""
        if uncleared:
            description = f"{description} (uncleared)" if description else "(uncleared)"
        rows.append(
            {
                "row_type": "item",
                "entry_date": entry.transaction_date,
                "entry_type": _type_text(entry.entry_type),
                "description": description,
                "reference": entry.reference_number or "",
                "deposits": deposits,
                "withdrawals": withdrawals,
                "balance": balance,
            }
        )
    rows.append(
        {"row_type": "closing", "entry_date": date_to, "description": "Closing balance", "balance": balance}
    )

    pending = to_money(
        session.execute(
            select(func.coalesce(func.sum(MatterTrustBalance.pending_amount), 0)).where(
                MatterTrustBalance.matter_id == matter_id
            )
        ).scalar_one()
    )
    available = max(cleared - pending, ZERO)
    notes = (
        f"Matter {matter.matter_number}.",
        f"Cleared balance as of {date_text(date_to)}: {cleared:f}. "
        f"Available balance (cleared less pending disbursement requests): {available:f}.",
    )
    return ReportResult(
        key="trust_ledger",
        title="Trust ledger",
        filters=filters,
        columns=TRUST_LEDGER_COLUMNS,
        rows=tuple(rows),
        totals={"deposits": deposits_total, "withdrawals": withdrawals_total},
        notes=notes,
        generated_at=_now(),
        labels={matter_id: matter.matter_number},
    )


# --------------------------------------------------------------------------- 8. trust_journal


def trust_journal(session: Session, user: SessionUser, filters: ReportFilters) -> ReportResult:
    """One trust account's journal (Part A) and the client ledger listing as of date_to (Part B)."""
    _need(user, Permission.view_trust, "view trust reports")
    if filters.bank_account_id is None:
        raise AegisError(
            "REPORT_FILTER_REQUIRED",
            "The trust journal report needs a trust account. Choose one and run the report again.",
        )
    date_from, date_to = _date_range(filters, "trust journal")
    account = _trust_account(session, user, filters.bank_account_id)
    scope = (
        TrustLedgerEntry.firm_id == user.firm_id,
        TrustLedgerEntry.bank_account_id == account.bank_account_id,
        visible_matters_clause(user.user_id),
    )

    opening = to_money(
        session.execute(
            select(func.coalesce(func.sum(TrustLedgerEntry.amount), 0))
            .join(Matter, Matter.matter_id == TrustLedgerEntry.matter_id)
            .where(*scope, TrustLedgerEntry.transaction_date < date_from)
        ).scalar_one()
    )
    entries = session.execute(
        select(
            TrustLedgerEntry,
            _client_name().label("client_name"),
            Matter.matter_number,
            _cleared_at().label("cleared"),
        )
        .join(Matter, Matter.matter_id == TrustLedgerEntry.matter_id)
        .join(Client, Client.client_id == TrustLedgerEntry.client_id)
        .outerjoin(TrustDepositClearance, TrustDepositClearance.entry_id == TrustLedgerEntry.entry_id)
        .where(*scope, TrustLedgerEntry.transaction_date.between(date_from, date_to))
        .order_by(TrustLedgerEntry.transaction_date, TrustLedgerEntry.created_at, TrustLedgerEntry.entry_id)
    ).all()

    rows: list[Mapping[str, object]] = [
        {"row_type": "opening", "entry_date": date_from, "description": "Opening balance", "balance": opening}
    ]
    balance = opening
    deposits_total = ZERO
    withdrawals_total = ZERO
    day: date | None = None
    day_in = ZERO
    day_out = ZERO

    def close_day() -> None:
        if day is not None:
            rows.append(
                {
                    "row_type": "day_total",
                    "entry_date": day,
                    "description": f"Total for {date_text(day)}",
                    "deposits": day_in,
                    "withdrawals": day_out,
                    "balance": balance,
                }
            )

    for entry, client_name, matter_number, cleared_at in entries:
        if entry.transaction_date != day:
            close_day()
            day, day_in, day_out = entry.transaction_date, ZERO, ZERO
        amount = to_money(entry.amount)
        balance += amount
        deposits, withdrawals = _in_out(amount)
        day_in += deposits or ZERO
        day_out += withdrawals or ZERO
        deposits_total += deposits or ZERO
        withdrawals_total += withdrawals or ZERO
        description = entry.memo or ""
        if _uncleared(entry.entry_type, cleared_at, date_to):
            description = f"{description} (uncleared)" if description else "(uncleared)"
        rows.append(
            {
                "row_type": "item",
                "entry_date": entry.transaction_date,
                "entry_type": _type_text(entry.entry_type),
                "client": client_name or "",
                "matter_number": matter_number,
                "description": description,
                "reference": entry.reference_number or "",
                "deposits": deposits,
                "withdrawals": withdrawals,
                "balance": balance,
            }
        )
    close_day()
    rows.append(
        {"row_type": "closing", "entry_date": date_to, "description": "Closing balance", "balance": balance}
    )

    # Part B: one row per matter with a nonzero balance or an entry in the range.
    in_range = func.sum(case((TrustLedgerEntry.transaction_date >= date_from, 1), else_=0))
    ledgers = session.execute(
        select(
            Matter.matter_id,
            Matter.matter_number,
            _client_name().label("client_name"),
            func.sum(TrustLedgerEntry.amount).label("ledger_balance"),
            in_range.label("in_range"),
        )
        .join(Matter, Matter.matter_id == TrustLedgerEntry.matter_id)
        .join(Client, Client.client_id == Matter.client_id)
        .where(*scope, TrustLedgerEntry.transaction_date <= date_to)
        .group_by(Matter.matter_id, Matter.matter_number, Client.display_name, Client.legal_name)
    ).all()
    listing = sorted(
        (
            (row.client_name or "", row.matter_number, str(row.matter_id), to_money(row.ledger_balance))
            for row in ledgers
            if to_money(row.ledger_balance) != 0 or row.in_range
        ),
    )
    client_ledger_total = ZERO
    for client_name, matter_number, _matter_id, ledger_balance in listing:
        client_ledger_total += ledger_balance
        rows.append(
            {
                "row_type": "client_ledger",
                "client": client_name,
                "matter_number": matter_number,
                "ledger_balance": ledger_balance,
            }
        )

    notes = (
        f"Trust account {account.display_name}.",
        f"Part A: journal from {date_text(date_from)} to {date_text(date_to)}; closing journal balance "
        f"{balance:f}.",
        f"Part B: client ledger listing as of {date_text(date_to)}; client ledger total "
        f"{client_ledger_total:f}.",
    )
    return ReportResult(
        key="trust_journal",
        title="Trust journal",
        filters=filters,
        columns=TRUST_JOURNAL_COLUMNS,
        rows=tuple(rows),
        totals={
            "deposits": deposits_total,
            "withdrawals": withdrawals_total,
            "ledger_balance": client_ledger_total,
        },
        notes=notes,
        generated_at=_now(),
        labels={account.bank_account_id: account.display_name},
    )


# --------------------------------------------------------------------------- 9. trust_reconciliation_summary


def trust_reconciliation_summary(
    session: Session, user: SessionUser, filters: ReportFilters
) -> ReportResult:
    """Every trust account's reconciliation state for each month overlapping the range."""
    _need(user, Permission.view_trust, "view trust reports")
    date_from, date_to = _date_range(filters, "trust reconciliation summary")
    first_month = _month_start(date_from)
    after_last = _next_month(_month_start(date_to))

    account_stmt = select(BankAccount).where(
        BankAccount.firm_id == user.firm_id, BankAccount.kind == "TRUST"
    )
    if filters.bank_account_id is not None:
        account_stmt = account_stmt.where(BankAccount.bank_account_id == filters.bank_account_id)
    accounts = list(
        session.scalars(account_stmt.order_by(BankAccount.display_name, BankAccount.bank_account_id))
    )
    if filters.bank_account_id is not None and not accounts:
        _trust_account(session, user, filters.bank_account_id)  # raises the right error

    timezone = session.execute(
        select(Firm.timezone).where(Firm.firm_id == user.firm_id)
    ).scalar_one_or_none()
    zone = ZoneInfo(timezone or "America/New_York")

    superseding = aliased(TrustReconciliation, name="superseding")
    recon_rows = session.execute(
        select(TrustReconciliation, User.full_name)
        .outerjoin(User, User.user_id == TrustReconciliation.signed_off_by)
        .where(
            TrustReconciliation.firm_id == user.firm_id,
            TrustReconciliation.bank_account_id.in_([a.bank_account_id for a in accounts]),
            TrustReconciliation.period_end >= first_month,
            TrustReconciliation.period_end < after_last,
            ~select(superseding.reconciliation_id)
            .where(superseding.supersedes_id == TrustReconciliation.reconciliation_id)
            .exists(),
        )
        .order_by(TrustReconciliation.created_at, TrustReconciliation.reconciliation_id)
    ).all()
    chosen: dict[tuple[UUID, date], tuple[TrustReconciliation, str | None]] = {}
    for recon, signer in recon_rows:
        key = (recon.bank_account_id, _month_start(recon.period_end))
        previous = chosen.get(key)
        # A signed-off reconciliation wins; otherwise the latest one.
        if previous is None or recon.status == "SIGNED_OFF" or previous[0].status != "SIGNED_OFF":
            chosen[key] = (recon, signer)

    rows: list[Mapping[str, object]] = []
    for account in accounts:
        month = first_month
        while month < after_last:
            label = f"{month.strftime('%B')} {month.year}"
            found = chosen.get((account.bank_account_id, month))
            if found is None:
                rows.append(
                    {"row_type": "item", "trust_account": account.display_name, "month": label,
                     "status": "NOT_STARTED"}
                )
            else:
                recon, signer = found
                signed_at = recon.signed_off_at
                rows.append(
                    {
                        "row_type": "item",
                        "trust_account": account.display_name,
                        "month": label,
                        "bank_statement_balance": to_money(recon.bank_balance),
                        "outstanding_deposits": to_money(recon.outstanding_deposits),
                        "outstanding_checks": to_money(recon.outstanding_checks),
                        "adjusted_bank_balance": to_money(recon.adjusted_bank_balance),
                        "journal_balance": to_money(recon.journal_balance),
                        "client_ledger_total": to_money(recon.client_ledger_total),
                        "difference": to_money(recon.difference),
                        "status": recon.status,
                        "signed_off_by": signer if recon.status == "SIGNED_OFF" else None,
                        "signed_off_at": signed_at.astimezone(zone).date() if signed_at else None,
                    }
                )
            month = _next_month(month)

    labels: dict[UUID, str] = {}
    if filters.bank_account_id is not None:
        labels = {a.bank_account_id: a.display_name for a in accounts}
    return ReportResult(
        key="trust_reconciliation_summary",
        title="Trust reconciliation summary",
        filters=filters,
        columns=TRUST_RECONCILIATION_COLUMNS,
        rows=tuple(rows),
        totals=None,
        notes=("A month with no reconciliation shows NOT_STARTED and blank amounts.",),
        generated_at=_now(),
        labels=labels,
    )

