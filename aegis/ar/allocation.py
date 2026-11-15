"""Payment allocation and reminder schedule. Pure functions, no database."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from aegis.ar.aging import OpenItem, days_overdue
from aegis.core.money import format_usd, to_money

REMINDER_DAYS = {1: 15, 2: 45, 3: 75}


@dataclass(frozen=True)
class Allocation:
    invoice_id: UUID
    amount: Decimal


def allocate_payment(
    amount: Decimal | int | str, items: Iterable[OpenItem], *, order: str = "oldest"
) -> tuple[list[Allocation], Decimal]:
    """Apply a payment to the oldest invoices first; returns allocations and the unapplied rest."""
    if order != "oldest":
        raise ValueError(f"Unknown allocation order {order!r}. Use 'oldest'.")
    remaining = to_money(amount)
    if remaining <= 0:
        raise ValueError("The payment amount must be more than zero.")
    allocations: list[Allocation] = []
    for item in sorted(items, key=lambda i: (i.invoice_date, i.invoice_number)):
        if remaining <= 0:
            break
        balance = item.balance
        if balance <= 0:
            continue
        part = min(remaining, balance)
        allocations.append(Allocation(item.invoice_id, part))
        remaining -= part
    return allocations, remaining


def allocate_explicit(
    amount: Decimal | int | str,
    requested: Mapping[UUID, Decimal],
    items: Iterable[OpenItem],
) -> tuple[list[Allocation], Decimal]:
    """Validate a user-chosen split of a payment; returns allocations and the unapplied rest."""
    total = to_money(amount)
    if total <= 0:
        raise ValueError("The payment amount must be more than zero.")
    by_id = {i.invoice_id: i for i in items}
    allocations: list[Allocation] = []
    used = Decimal("0.00")
    for invoice_id, wanted in requested.items():
        item = by_id.get(invoice_id)
        if item is None:
            raise ValueError(f"Invoice {invoice_id} is not one of this client's invoices. Remove it.")
        part = to_money(wanted)
        balance = item.balance
        if balance <= 0:
            raise ValueError(
                f"Invoice {item.invoice_number} has no open balance. Remove it from the split."
            )
        if part <= 0:
            raise ValueError(f"The amount for invoice {item.invoice_number} must be more than zero.")
        if part > balance:
            raise ValueError(
                f"The amount for invoice {item.invoice_number} is {format_usd(part)}, "
                f"more than its open balance of {format_usd(balance)}. Reduce the amount."
            )
        allocations.append(Allocation(invoice_id, part))
        used += part
    if used > total:
        raise ValueError(
            f"The split adds up to {format_usd(used)}, more than the payment of "
            f"{format_usd(total)}. Reduce the amounts."
        )
    return allocations, total - used


def reminder_due(due_date: date, as_of: date, sent_levels: set[int], disputed: bool) -> int | None:
    """Lowest reminder level that is due and not yet sent; None when nothing is due."""
    if disputed:
        return None
    overdue = days_overdue(due_date, as_of)
    for level in sorted(REMINDER_DAYS):
        if overdue >= REMINDER_DAYS[level] and level not in sent_levels:
            return level
    return None
