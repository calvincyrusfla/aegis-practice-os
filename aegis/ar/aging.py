"""A/R aging: buckets, open balances and overdue days. Pure functions, no database."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID

from aegis.core.money import to_money

BUCKETS = ("0-30", "31-60", "61-90", "91-120", "over 120")

_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class OpenItem:
    invoice_id: UUID
    client_id: UUID
    matter_id: UUID
    invoice_number: str
    invoice_date: date
    due_date: date
    total: Decimal
    paid: Decimal
    adjusted: Decimal

    @property
    def balance(self) -> Decimal:
        return to_money(self.total) - to_money(self.paid) - to_money(self.adjusted)


@dataclass(frozen=True)
class AgingRow:
    client_id: UUID
    buckets: dict[str, Decimal] = field(default_factory=dict)
    total: Decimal = _ZERO


def bucket_for(invoice_date: date, as_of: date) -> str:
    """Aging bucket by days since the invoice date."""
    days = (as_of - invoice_date).days
    if days < 0:
        raise ValueError(
            f"The invoice date {invoice_date.isoformat()} is after the as-of date "
            f"{as_of.isoformat()}. Choose a later as-of date."
        )
    if days <= 30:
        return BUCKETS[0]
    if days <= 60:
        return BUCKETS[1]
    if days <= 90:
        return BUCKETS[2]
    if days <= 120:
        return BUCKETS[3]
    return BUCKETS[4]


def days_overdue(due_date: date, as_of: date) -> int:
    """Whole days past the due date; 0 when not yet due."""
    return max((as_of - due_date).days, 0)


def aging_rows(items: Iterable[OpenItem], as_of: date) -> list[AgingRow]:
    """One row per client with a nonzero balance, ordered by first appearance."""
    per_client: dict[UUID, dict[str, Decimal]] = {}
    for item in items:
        balance = item.balance
        if balance < 0:
            raise ValueError(
                f"Invoice {item.invoice_number} is overpaid (balance {balance}). "
                "Correct the payments or adjustments before running aging."
            )
        if balance == 0:
            continue
        buckets = per_client.setdefault(item.client_id, {b: _ZERO for b in BUCKETS})
        name = bucket_for(item.invoice_date, as_of)
        buckets[name] += balance
    rows: list[AgingRow] = []
    for client_id, buckets in per_client.items():
        rows.append(AgingRow(client_id, buckets, sum(buckets.values(), _ZERO)))
    return rows


def aging_totals(rows: Iterable[AgingRow]) -> tuple[dict[str, Decimal], Decimal]:
    """Totals per bucket and the grand total."""
    totals = {b: _ZERO for b in BUCKETS}
    grand = _ZERO
    for row in rows:
        for name, amount in row.buckets.items():
            totals[name] += amount
        grand += row.total
    return totals, grand
