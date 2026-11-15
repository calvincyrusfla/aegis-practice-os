"""Pure three-way reconciliation logic (trust rules 14 to 16).

No database access: callers pass plain values in and get plain values out.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from aegis.core.money import format_usd, to_money

MATCH_WINDOW_DAYS = 10

# Days between the ledger date and the bank date. Keys are payment methods; CHECK_OUT is a
# check the payee cashes (a debit), CHECK is a check deposited (a credit).
DEFAULT_LAG_DAYS: dict[str, int] = {
    "CHECK": 2,
    "ACH": 1,
    "WIRE": 0,
    "CASH": 0,
    "INTERNAL": 0,
    "CHECK_OUT": 3,
}

_INTERNAL_TYPES = frozenset({"INVOICE_APPLICATION", "TRANSFER_IN", "TRANSFER_OUT"})
_LINE_NAMESPACE = uuid.UUID("5d0c3f0e-6b54-4a5e-9a0e-7a1f2b9c4d11")


@dataclass(frozen=True)
class LedgerItem:
    entry_id: uuid.UUID
    matter_id: uuid.UUID
    client_id: uuid.UUID
    entry_type: str
    amount: Decimal  # signed as stored
    transaction_date: date
    cleared_on: date | None
    reference: str | None
    payor_payee: str | None


@dataclass(frozen=True)
class StatementLine:
    line_id: uuid.UUID
    posted_on: date
    amount: Decimal  # signed
    description: str
    reference: str | None


@dataclass(frozen=True)
class Matching:
    matches: list[tuple[uuid.UUID, uuid.UUID]]  # (line_id, entry_id)
    unmatched_lines: list[StatementLine]
    unmatched_entries: list[LedgerItem]


@dataclass(frozen=True)
class ThreeWay:
    bank_balance: Decimal
    outstanding_deposits: Decimal
    outstanding_checks: Decimal
    adjusted_bank_balance: Decimal
    journal_balance: Decimal
    client_ledger_total: Decimal
    per_matter: dict[uuid.UUID, Decimal]
    difference: Decimal
    explanations: list[str] = field(default_factory=list)


def _ref(value: str | None) -> str:
    return (value or "").strip().casefold()


def _entry_label(item: LedgerItem) -> str:
    who = f" {item.payor_payee}" if item.payor_payee else ""
    ref = f" (ref {item.reference})" if item.reference else ""
    kind = item.entry_type.replace("_", " ").lower()
    return f"{kind}{who}{ref} of {format_usd(item.amount)} dated {item.transaction_date.isoformat()}"


def match_lines(ledger: Sequence[LedgerItem], lines: Sequence[StatementLine], period_end: date) -> Matching:
    """Pair statement lines with ledger entries: equal reference first, then nearest date."""
    candidates = sorted(
        (e for e in ledger if e.transaction_date <= period_end),
        key=lambda e: (e.transaction_date, str(e.entry_id)),
    )
    ordered_lines = sorted(lines, key=lambda ln: (ln.posted_on, str(ln.line_id)))
    used_entries: set[uuid.UUID] = set()
    pairs: dict[uuid.UUID, uuid.UUID] = {}

    def pick(line: StatementLine, by_reference: bool) -> LedgerItem | None:
        best: LedgerItem | None = None
        best_key: tuple[int, date, str] | None = None
        for e in candidates:
            if e.entry_id in used_entries or to_money(e.amount) != to_money(line.amount):
                continue
            gap = abs((line.posted_on - e.transaction_date).days)
            if by_reference:
                if not _ref(line.reference) or _ref(line.reference) != _ref(e.reference):
                    continue
            elif gap > MATCH_WINDOW_DAYS:
                continue
            key = (gap, e.transaction_date, str(e.entry_id))
            if best_key is None or key < best_key:
                best, best_key = e, key
        return best

    for by_reference in (True, False):
        for line in ordered_lines:
            if line.line_id in pairs:
                continue
            found = pick(line, by_reference)
            if found is not None:
                pairs[line.line_id] = found.entry_id
                used_entries.add(found.entry_id)

    matches = [(ln.line_id, pairs[ln.line_id]) for ln in ordered_lines if ln.line_id in pairs]
    return Matching(
        matches=matches,
        unmatched_lines=[ln for ln in ordered_lines if ln.line_id not in pairs],
        unmatched_entries=[e for e in candidates if e.entry_id not in used_entries],
    )


def three_way(
    period_end: date,
    statement_closing_balance: Decimal,
    ledger: Sequence[LedgerItem],
    matching: Matching,
) -> ThreeWay:
    """The three balances of rule 14 and the largest gap between them."""
    matched_ids = {entry_id for _, entry_id in matching.matches}
    in_period = [e for e in ledger if e.transaction_date <= period_end]
    outstanding = [e for e in in_period if e.entry_id not in matched_ids]

    bank = to_money(statement_closing_balance)
    deposits = to_money(sum((e.amount for e in outstanding if e.amount > 0), Decimal(0)))
    checks = to_money(sum((-e.amount for e in outstanding if e.amount < 0), Decimal(0)))
    adjusted = to_money(bank + deposits - checks)
    journal = to_money(sum((e.amount for e in in_period), Decimal(0)))

    per_matter: dict[uuid.UUID, Decimal] = {}
    for e in in_period:
        per_matter[e.matter_id] = per_matter.get(e.matter_id, Decimal(0)) + e.amount
    per_matter = {m: to_money(v) for m, v in per_matter.items()}
    client_total = to_money(sum(per_matter.values(), Decimal(0)))

    difference = max(abs(adjusted - journal), abs(journal - client_total))

    explanations: list[str] = []
    for line in matching.unmatched_lines:
        explanations.append(
            f"Bank statement line '{line.description}' of {format_usd(line.amount)} posted on "
            f"{line.posted_on.isoformat()} has no matching ledger entry."
        )
    for e in sorted(outstanding, key=lambda x: (x.transaction_date, str(x.entry_id))):
        kind = "outstanding deposit" if e.amount > 0 else "outstanding check"
        explanations.append(f"Ledger {_entry_label(e)} is not on the bank statement yet ({kind}).")
    for matter_id, balance in per_matter.items():
        if balance < 0:
            explanations.append(f"Matter {matter_id} has a negative trust balance of {format_usd(balance)}.")

    return ThreeWay(
        bank_balance=bank,
        outstanding_deposits=deposits,
        outstanding_checks=checks,
        adjusted_bank_balance=adjusted,
        journal_balance=journal,
        client_ledger_total=client_total,
        per_matter=per_matter,
        difference=difference,
        explanations=explanations,
    )


def _lag_key(item: LedgerItem) -> str:
    if item.entry_type in _INTERNAL_TYPES:
        return "INTERNAL"
    word = re.split(r"[^A-Za-z]", (item.reference or "").strip(), maxsplit=1)[0].upper()
    method = word if word in DEFAULT_LAG_DAYS and word != "CHECK_OUT" else "CHECK"
    if method == "CHECK" and item.amount < 0:
        return "CHECK_OUT"
    return method


def simulate_statement(
    ledger: Sequence[LedgerItem],
    period_start: date,
    period_end: date,
    opening_balance: Decimal,
    lag_days_by_method: Mapping[str, int],
) -> tuple[list[StatementLine], Decimal]:
    """The bank's view of a period (demo generator): each entry posts transaction_date + lag.

    The method is the first word of the reference (CHECK, ACH, WIRE, CASH); trust-internal
    entry types use INTERNAL. Entries whose bank date is after period_end stay outstanding;
    entries whose bank date is before period_start are assumed to be in opening_balance.
    A reversal posts like any other entry and so offsets its original.
    """
    lags = {**DEFAULT_LAG_DAYS, **lag_days_by_method}
    lines: list[StatementLine] = []
    for item in sorted(ledger, key=lambda e: (e.transaction_date, str(e.entry_id))):
        posted = item.transaction_date + timedelta(days=lags.get(_lag_key(item), 0))
        if posted < period_start or posted > period_end:
            continue
        lines.append(
            StatementLine(
                line_id=uuid.uuid5(_LINE_NAMESPACE, str(item.entry_id)),
                posted_on=posted,
                amount=item.amount,
                description=item.payor_payee or item.entry_type.replace("_", " ").title(),
                reference=item.reference,
            )
        )
    lines.sort(key=lambda ln: (ln.posted_on, str(ln.line_id)))
    closing = to_money(opening_balance + sum((ln.amount for ln in lines), Decimal(0)))
    return lines, closing
