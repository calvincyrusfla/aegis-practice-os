"""The monthly summary journal for the simulated QuickBooks Online / Xero sync. Pure: no database.

``build_journal`` turns the month's events into one balanced journal. Every event posts a debit and
a credit of the same amount; the postings are then summed per account and dimension, so each pair
gives one line (on the debit or the credit side, whichever its net is), zero lines are dropped and the
lines are ordered by account code, then dimension.

Mapping (codes of ``DEFAULT_CHART``):

- invoice: Dr 1200 total / Cr 4000 fees plus invoice adjustments (dimension practice area) and
  Cr 4100 expenses. A credit memo has negative amounts and so posts the reverse.
- payment from operating: Dr 1000 / Cr 1200.
- payment from trust: Dr 2100 / Cr 1200, and the cash leaving trust Dr 1000 / Cr 1010 or 1011.
- returned payment: the reverse of its receipt.
- credit or write-off: Dr 4900 / Cr 1200.
- trust deposit: Dr 1010|1011 / Cr 2100; disbursement and refund: Dr 2100 / Cr 1010|1011.
- trust transfer between trust accounts: cash and liability move from one account to the other.
- card fee: Dr 6100 / Cr 1000.

Trust cash and client trust liability carry the trust account's name as their dimension, so the
liability of every trust account equals its cash.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from aegis.core.money import to_money

AccountKind = Literal["ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE", "CONTRA_INCOME"]
PaymentSource = Literal["OPERATING", "TRUST"]
TrustType = Literal["IOLTA", "SEPARATE_INTEREST"]
TrustMovementKind = Literal["DEPOSIT", "DISBURSEMENT", "REFUND"]

ZERO = Decimal("0.00")

OPERATING_CASH = "1000"
TRUST_CASH_IOLTA = "1010"
TRUST_CASH_SEPARATE = "1011"
ACCOUNTS_RECEIVABLE = "1200"
CLIENT_TRUST_LIABILITY = "2100"
FEE_INCOME = "4000"
EXPENSE_RECOVERIES = "4100"
CREDITS_AND_WRITE_OFFS = "4900"
BANK_AND_CARD_FEES = "6100"


@dataclass(frozen=True)
class ChartAccount:
    """An account of the chart: its code, name and kind."""

    code: str
    name: str
    kind: AccountKind


DEFAULT_CHART: tuple[ChartAccount, ...] = (
    ChartAccount(OPERATING_CASH, "Operating cash", "ASSET"),
    ChartAccount(TRUST_CASH_IOLTA, "Trust cash - IOLTA", "ASSET"),
    ChartAccount(TRUST_CASH_SEPARATE, "Trust cash - separate interest-bearing", "ASSET"),
    ChartAccount(ACCOUNTS_RECEIVABLE, "Accounts receivable", "ASSET"),
    ChartAccount(CLIENT_TRUST_LIABILITY, "Client trust liability", "LIABILITY"),
    ChartAccount(FEE_INCOME, "Fee income", "INCOME"),
    ChartAccount(EXPENSE_RECOVERIES, "Expense recoveries", "INCOME"),
    ChartAccount(CREDITS_AND_WRITE_OFFS, "Credits and write-offs", "CONTRA_INCOME"),
    ChartAccount(BANK_AND_CARD_FEES, "Bank and card fees", "EXPENSE"),
)


@dataclass(frozen=True)
class TrustAccount:
    """A trust bank account; its name is the dimension of its cash and liability lines."""

    name: str
    trust_type: TrustType = "IOLTA"

    @property
    def cash_code(self) -> str:
        return TRUST_CASH_IOLTA if self.trust_type == "IOLTA" else TRUST_CASH_SEPARATE


@dataclass(frozen=True)
class InvoiceIssued:
    """An invoice issued in the month. A credit memo has negative amounts."""

    fees: Decimal
    expenses: Decimal
    practice_area: str
    adjustments: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.fees + self.expenses + self.adjustments


@dataclass(frozen=True)
class PaymentApplied:
    """A payment applied to invoices, from operating receipts or from a trust account."""

    amount: Decimal
    method: str
    source: PaymentSource = "OPERATING"
    trust_account: TrustAccount | None = None


@dataclass(frozen=True)
class CreditOrWriteOff:
    """A credit or write-off that lowers an invoice's balance."""

    amount: Decimal
    kind: Literal["CREDIT", "WRITE_OFF"] = "CREDIT"


@dataclass(frozen=True)
class TrustMovement:
    """A deposit into, or a disbursement or refund out of, a trust account."""

    kind: TrustMovementKind
    account: TrustAccount
    amount: Decimal


@dataclass(frozen=True)
class TrustTransfer:
    """Money moved from one trust account to another."""

    from_account: TrustAccount
    to_account: TrustAccount
    amount: Decimal


@dataclass(frozen=True)
class MonthInputs:
    """Everything of one month that the summary journal posts."""

    period_start: date
    period_end: date
    invoices: Sequence[InvoiceIssued] = ()
    payments: Sequence[PaymentApplied] = ()
    returned_payments: Sequence[PaymentApplied] = ()
    credits_and_write_offs: Sequence[CreditOrWriteOff] = ()
    trust_movements: Sequence[TrustMovement] = ()
    trust_transfers: Sequence[TrustTransfer] = ()
    card_fees: Sequence[Decimal] = ()


@dataclass(frozen=True)
class JournalLine:
    """One line of the summary journal. Exactly one of debit and credit is above zero."""

    account_code: str
    debit: Decimal
    credit: Decimal
    memo: str
    dimension: str | None = None

    @property
    def net(self) -> Decimal:
        """Debit minus credit."""
        return self.debit - self.credit


Key = tuple[str, str | None]


def _cents(value: Decimal, what: str) -> Decimal:
    if not isinstance(value, Decimal):
        raise TypeError(f"The {what} must be a Decimal, not {type(value).__name__}")
    if not value.is_finite() or to_money(value) != value:
        raise ValueError(f"The {what} must be a whole number of cents: {value!r}")
    return to_money(value)


def _positive(value: Decimal, what: str) -> Decimal:
    amount = _cents(value, what)
    if amount <= 0:
        raise ValueError(f"The {what} must be more than zero: {value!r}")
    return amount


class _Postings:
    def __init__(self) -> None:
        self.net: dict[Key, Decimal] = {}

    def pair(self, debit: Key, credit: Key, amount: Decimal) -> None:
        """Debit one account and credit another by the same (signed) amount."""
        self.net[debit] = self.net.get(debit, ZERO) + amount
        self.net[credit] = self.net.get(credit, ZERO) - amount


def _post_receipt(postings: _Postings, payment: PaymentApplied, sign: int) -> None:
    """Post a payment applied to invoices (sign 1) or the return of one (sign -1)."""
    amount = _positive(payment.amount, "payment amount") * sign
    receivable: Key = (ACCOUNTS_RECEIVABLE, None)
    account = payment.trust_account
    if payment.source == "OPERATING":
        if account is not None:
            raise ValueError("A payment from operating has no trust account")
        postings.pair((OPERATING_CASH, None), receivable, amount)
    elif payment.source == "TRUST":
        if account is None:
            raise ValueError("A payment from trust needs its trust account")
        postings.pair((CLIENT_TRUST_LIABILITY, account.name), receivable, amount)
        postings.pair((OPERATING_CASH, None), (account.cash_code, account.name), amount)
    else:
        raise ValueError(f"Unknown payment source: {payment.source!r}")


def _post_trust_movement(postings: _Postings, movement: TrustMovement) -> None:
    amount = _positive(movement.amount, "trust amount")
    cash: Key = (movement.account.cash_code, movement.account.name)
    liability: Key = (CLIENT_TRUST_LIABILITY, movement.account.name)
    if movement.kind == "DEPOSIT":
        postings.pair(cash, liability, amount)
    elif movement.kind in ("DISBURSEMENT", "REFUND"):
        postings.pair(liability, cash, amount)
    else:
        raise ValueError(f"Unknown trust movement: {movement.kind!r}")


def _postings(inputs: MonthInputs) -> _Postings:
    postings = _Postings()
    receivable: Key = (ACCOUNTS_RECEIVABLE, None)
    for invoice in inputs.invoices:
        fees = _cents(invoice.fees, "invoice fees") + _cents(invoice.adjustments, "invoice adjustments")
        expenses = _cents(invoice.expenses, "invoice expenses")
        postings.pair(receivable, (FEE_INCOME, invoice.practice_area or None), fees)
        postings.pair(receivable, (EXPENSE_RECOVERIES, None), expenses)
    for payment in inputs.payments:
        _post_receipt(postings, payment, 1)
    for returned in inputs.returned_payments:
        _post_receipt(postings, returned, -1)
    for credit in inputs.credits_and_write_offs:
        postings.pair(
            (CREDITS_AND_WRITE_OFFS, None), receivable, _positive(credit.amount, "credit or write-off")
        )
    for movement in inputs.trust_movements:
        _post_trust_movement(postings, movement)
    for transfer in inputs.trust_transfers:
        amount = _positive(transfer.amount, "transfer amount")
        source, target = transfer.from_account, transfer.to_account
        postings.pair((target.cash_code, target.name), (source.cash_code, source.name), amount)
        postings.pair((CLIENT_TRUST_LIABILITY, source.name), (CLIENT_TRUST_LIABILITY, target.name), amount)
    for fee in inputs.card_fees:
        postings.pair((BANK_AND_CARD_FEES, None), (OPERATING_CASH, None), _positive(fee, "card fee"))
    return postings


def _sort_key(key: Key) -> tuple[str, bool, str]:
    code, dimension = key
    return (code, dimension is not None, dimension or "")


def build_journal(
    inputs: MonthInputs, chart: Iterable[ChartAccount] = DEFAULT_CHART
) -> list[JournalLine]:
    """The balanced summary journal of one month. Raises ValueError when it would not balance."""
    if inputs.period_end < inputs.period_start:
        raise ValueError("The period ends before it starts")
    accounts: Mapping[str, ChartAccount] = {account.code: account for account in chart}
    label = f"{inputs.period_start.isoformat()} to {inputs.period_end.isoformat()}"
    lines: list[JournalLine] = []
    totals = _postings(inputs).net
    for key in sorted(totals, key=_sort_key):
        net = totals[key]
        if net == 0:
            continue
        code, dimension = key
        account = accounts.get(code)
        if account is None:
            raise ValueError(f"The chart has no account {code}")
        memo = f"{account.name}{f' ({dimension})' if dimension else ''}, {label}"
        debit, credit = (net, ZERO) if net > 0 else (ZERO, -net)
        lines.append(JournalLine(code, debit, credit, memo, dimension))
    debits = sum((line.debit for line in lines), ZERO)
    credits = sum((line.credit for line in lines), ZERO)
    if debits != credits:
        raise ValueError(f"The journal does not balance: debits {debits}, credits {credits}")
    return lines
