"""Closing statement calculator and payout check. Pure: no database, Decimal cents only."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from aegis.core.money import percent_of, to_money
from aegis.errors import AegisError

FEE_BASIS = ("PERCENT", "FIXED")
COUNTED_STATUSES = frozenset({"PENDING", "APPROVED"})


class PayeeKind(StrEnum):
    COST = "COST"
    LIEN = "LIEN"
    OTHER_PAYEE = "OTHER_PAYEE"


class LineKind(StrEnum):
    FEE = "FEE"
    COST = "COST"
    LIEN = "LIEN"
    OTHER_PAYEE = "OTHER_PAYEE"
    CLIENT_NET = "CLIENT_NET"


@dataclass(frozen=True)
class Payee:
    kind: PayeeKind
    payee: str
    description: str
    amount: Decimal


@dataclass(frozen=True)
class StatementLine:
    kind: LineKind
    payee: str
    description: str
    amount: Decimal
    sort_order: int


@dataclass(frozen=True)
class Statement:
    gross: Decimal
    fee_basis: str
    fee_percent: Decimal | None
    fee_amount: Decimal
    lines: tuple[StatementLine, ...]
    client_net: Decimal


def _percent_text(percent: Decimal) -> str:
    return format(percent.normalize(), "f")


def build_statement(
    gross: Decimal | int | str,
    *,
    fee_percent: Decimal | int | str | None = None,
    fee_amount: Decimal | int | str | None = None,
    payees: Sequence[Payee] = (),
    client_name: str,
) -> Statement:
    """Build a closing statement; the lines always add up to the gross settlement."""
    if (fee_percent is None) == (fee_amount is None):
        raise AegisError("FEE_BASIS", "Give either a fee percent or a fixed fee, not both or neither.")
    gross_money = to_money(gross)
    if gross_money <= 0:
        raise AegisError("INVALID_SETTLEMENT", "The gross settlement must be more than zero.")

    percent: Decimal | None = None
    if fee_percent is not None:
        percent = fee_percent if isinstance(fee_percent, Decimal) else Decimal(str(fee_percent))
        if percent < 0 or percent > 100:
            raise AegisError("FEE_BASIS", "The fee percent must be between 0 and 100.")
        basis = "PERCENT"
        fee = percent_of(gross_money, percent)
        fee_text = f"Attorney's fee, {_percent_text(percent)}% of the gross settlement"
    else:
        assert fee_amount is not None
        basis = "FIXED"
        fee = to_money(fee_amount)
        if fee < 0:
            raise AegisError("FEE_BASIS", "The fee amount cannot be negative.")
        fee_text = "Attorney's fee (fixed)"

    ordered: list[Payee] = []
    for kind in (PayeeKind.COST, PayeeKind.LIEN, PayeeKind.OTHER_PAYEE):
        for p in payees:
            if p.kind == kind:
                amount = to_money(p.amount)
                if amount < 0:
                    raise AegisError("INVALID_SETTLEMENT", "A payee amount cannot be negative.")
                ordered.append(Payee(kind, p.payee, p.description, amount))

    net = gross_money - fee - sum((p.amount for p in ordered), Decimal("0.00"))
    if net < 0:
        raise AegisError(
            "NEGATIVE_NET",
            "The fee, costs and liens add up to more than the settlement; the client net would be negative.",
        )

    lines = [StatementLine(LineKind.FEE, "Attorney", fee_text, fee, 1)]
    for p in ordered:
        lines.append(StatementLine(LineKind(p.kind.value), p.payee, p.description, p.amount, len(lines) + 1))
    lines.append(StatementLine(LineKind.CLIENT_NET, client_name, "Net to client", net, len(lines) + 1))
    return Statement(gross_money, basis, percent, fee, tuple(lines), net)


def remaining_for_line(line_amount: Decimal, existing_requests: Sequence[tuple[str, Decimal]]) -> Decimal:
    """What can still be paid out on a line: pending and approved requests count, others do not."""
    used = sum((to_money(a) for s, a in existing_requests if s in COUNTED_STATUSES), Decimal("0.00"))
    return to_money(line_amount) - used


def check_payout(
    line_amount: Decimal,
    existing_requests: Sequence[tuple[str, Decimal]],
    amount: Decimal,
) -> Decimal:
    """Return the amount left after this payout, or raise SETTLEMENT_LINE_EXCEEDED."""
    remaining = remaining_for_line(line_amount, existing_requests)
    requested = to_money(amount)
    if requested > remaining:
        raise AegisError(
            "SETTLEMENT_LINE_EXCEEDED",
            f"The payout is more than the {remaining} left on this statement line.",
        )
    return remaining - requested
