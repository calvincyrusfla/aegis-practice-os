"""Pre-bill builder. Pure Python: no database, no models.

The bill run service turns database rows into the input dataclasses below and calls
``build_prebill``. Everything returned is a frozen dataclass; the helpers
(``apply_writedown``, ``exclude_line``, ``include_line``) return a new draft.

Totals always follow the same rule, in cents:
``total = fees_total + expenses_total - adjustments_total`` where the first two are the sums of
the included lines and ``adjustments_total`` is the sum of their write-downs. Lines that are only
listed (work done under a flat fee, pro bono time) carry 0.00 and are not included.
All items dated on or before the cut-off belong to this pre-bill (callers pass released, unbilled
items); ``period_start`` only labels the hybrid monthly fee. ``ADJUSTMENT`` is a line source for
callers that store adjustments as lines; this module never creates such lines.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from aegis.core.money import allocate, amount_for_minutes, format_usd, to_money
from aegis.guidelines import EntryDraft, Flag, GuidelineSet, check_entry

Arrangement = Literal["HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO"]
FlatFeeBillOn = Literal["OPENING", "COMPLETION", "MILESTONES"]
LineSource = Literal["TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT"]

ARRANGEMENTS = ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO")
WRITEDOWN_REASONS = (
    "BILLING_JUDGMENT",
    "CLIENT_REQUEST",
    "DUPLICATE_WORK",
    "TRAINING_TIME",
    "GUIDELINE_VIOLATION",
    "RATE_ADJUSTMENT",
    "COURTESY",
    "OTHER",
)

ZERO = Decimal("0.00")
_FEE_SOURCES = frozenset({"TIME", "FLAT_FEE", "HYBRID_FEE"})
_MINUTES_PER_HOUR = Decimal(60)

RefId = UUID | str


@dataclass(frozen=True)
class TimeItem:
    entry_id: RefId
    entry_date: date
    timekeeper_id: RefId
    timekeeper_name: str
    timekeeper_class: str
    billable_minutes: int
    rate: Decimal
    amount: Decimal
    narrative: str
    task_code: str | None = None
    activity_code: str | None = None
    is_billable: bool = True
    flags: tuple[Flag, ...] = ()


@dataclass(frozen=True)
class ExpenseItem:
    expense_id: RefId
    expense_date: date
    description: str
    quantity: Decimal
    unit_cost: Decimal
    amount: Decimal
    expense_code: str | None = None
    is_billable: bool = True


@dataclass(frozen=True)
class MatterTerms:
    arrangement: Arrangement
    fee_cap: Decimal | None = None
    billed_fees_to_date: Decimal = ZERO
    flat_fee_amount: Decimal | None = None
    flat_fee_bill_on: FlatFeeBillOn | None = None
    flat_fee_already_billed: bool = False
    milestones_due: Sequence[tuple[RefId, str, Decimal]] = ()
    hybrid_monthly_amount: Decimal | None = None
    hybrid_included_minutes: int = 0
    budget_amount: Decimal | None = None


@dataclass(frozen=True)
class Split:
    client_id: RefId
    percent: Decimal
    is_primary: bool = False


@dataclass(frozen=True)
class Warning:
    code: str
    message: str


@dataclass(frozen=True)
class CapStatus:
    cap: Decimal
    billed_to_date: Decimal
    this_prebill_fees: Decimal
    percent: int
    over_amount: Decimal


@dataclass(frozen=True)
class DraftLine:
    source: LineSource
    ref_id: RefId | None
    line_date: date | None
    description: str
    quantity: Decimal
    rate: Decimal | None
    amount: Decimal
    included: bool
    writedown_amount: Decimal = ZERO
    writedown_reason: str | None = None
    flags: tuple[Flag, ...] = ()
    sort_order: int = 0
    writedown_note: str | None = None


@dataclass(frozen=True)
class PrebillDraft:
    lines: list[DraftLine]
    fees_total: Decimal
    expenses_total: Decimal
    adjustments_total: Decimal
    total: Decimal
    warnings: list[Warning] = field(default_factory=list)
    flag_count: int = 0
    cap_status: CapStatus | None = None
    budget_status: CapStatus | None = None


@dataclass(frozen=True)
class PayerShare:
    client_id: RefId
    percent: Decimal
    is_primary: bool
    lines: list[DraftLine]
    fees_total: Decimal
    expenses_total: Decimal
    adjustments_total: Decimal
    total: Decimal


# ---------------------------------------------------------------- totals and caps


def _hours(minutes: int) -> Decimal:
    """Hours to 2 decimals, for display only; money never comes from this value."""
    return to_money(Decimal(minutes) / _MINUTES_PER_HOUR)


def _totals(lines: Sequence[DraftLine]) -> tuple[Decimal, Decimal, Decimal]:
    fees = expenses = adjustments = ZERO
    for line in lines:
        if not line.included:
            continue
        if line.source in _FEE_SOURCES:
            fees += line.amount
        elif line.source == "EXPENSE":
            expenses += line.amount
        adjustments += line.writedown_amount
    return fees, expenses, adjustments


def _net_fees(lines: Sequence[DraftLine]) -> Decimal:
    return sum(
        (
            line.amount - line.writedown_amount
            for line in lines
            if line.included and line.source in _FEE_SOURCES
        ),
        ZERO,
    )


def _status(cap: Decimal, billed: Decimal, fees: Decimal) -> CapStatus:
    cap = to_money(cap)
    if cap <= 0:
        raise ValueError("A fee cap or budget must be more than zero")
    billed = to_money(billed)
    total = billed + fees
    return CapStatus(
        cap=cap,
        billed_to_date=billed,
        this_prebill_fees=fees,
        percent=int(total * 100 // cap),
        over_amount=max(total - cap, ZERO),
    )


def _status_warnings(status: CapStatus, prefix: str, noun: str) -> list[Warning]:
    if status.percent >= 100:
        code = f"{prefix}_REACHED"
    elif status.percent >= 90:
        code = f"{prefix}_90"
    elif status.percent >= 75:
        code = f"{prefix}_75"
    else:
        return []
    total = status.billed_to_date + status.this_prebill_fees
    message = (
        f"Fees billed and on this pre-bill total {format_usd(total)}, "
        f"{status.percent}% of the {format_usd(status.cap)} {noun}."
    )
    if status.over_amount > 0:
        message += f" That is {format_usd(status.over_amount)} over the {noun}."
    return [Warning(code, message)]


def _is_status_warning(warning: Warning) -> bool:
    return warning.code.startswith(("FEE_CAP_", "BUDGET_"))


def _finish(
    lines: list[DraftLine],
    warnings: Sequence[Warning],
    cap_status: CapStatus | None,
    budget_status: CapStatus | None,
) -> PrebillDraft:
    fees, expenses, adjustments = _totals(lines)
    net = _net_fees(lines)
    out = [w for w in warnings if not _is_status_warning(w)]
    if cap_status is not None:
        cap_status = _status(cap_status.cap, cap_status.billed_to_date, net)
        out.extend(_status_warnings(cap_status, "FEE_CAP", "cap"))
    if budget_status is not None:
        budget_status = _status(budget_status.cap, budget_status.billed_to_date, net)
        out.extend(_status_warnings(budget_status, "BUDGET", "budget"))
    flagged = sum(1 for line in lines if any(f.severity in ("WARN", "BLOCK") for f in line.flags))
    return PrebillDraft(
        lines=lines,
        fees_total=fees,
        expenses_total=expenses,
        adjustments_total=adjustments,
        total=fees + expenses - adjustments,
        warnings=out,
        flag_count=flagged,
        cap_status=cap_status,
        budget_status=budget_status,
    )


# ---------------------------------------------------------------- building


def _item_flags(item: TimeItem, guideline_set: GuidelineSet | None) -> tuple[Flag, ...]:
    if guideline_set is None:
        return item.flags
    entry = EntryDraft(
        narrative=item.narrative,
        actual_minutes=item.billable_minutes,
        billable_minutes=item.billable_minutes,
        timekeeper_class=item.timekeeper_class,
        task_code=item.task_code,
        activity_code=item.activity_code,
        rate=item.rate,
        entry_date=item.entry_date,
    )
    return check_entry(entry, guideline_set).flags


def _time_line(
    item: TimeItem,
    flags: tuple[Flag, ...],
    *,
    amount: Decimal,
    included: bool,
    minutes: int | None = None,
    description: str | None = None,
) -> DraftLine:
    shown = item.billable_minutes if minutes is None else minutes
    return DraftLine(
        source="TIME",
        ref_id=item.entry_id,
        line_date=item.entry_date,
        description=description or item.narrative,
        quantity=_hours(shown),
        rate=item.rate,
        amount=amount,
        included=included,
        flags=flags,
    )


def _hybrid_time_lines(
    items: Sequence[TimeItem], included_minutes: int, guideline_set: GuidelineSet | None
) -> list[DraftLine]:
    lines: list[DraftLine] = []
    used = 0
    for item in items:
        flags = _item_flags(item, guideline_set)
        before = used
        used += item.billable_minutes
        if used <= included_minutes:
            lines.append(_time_line(item, flags, amount=ZERO, included=False))
        elif before >= included_minutes:
            lines.append(_time_line(item, flags, amount=to_money(item.amount), included=True))
        else:
            excess = used - included_minutes
            note = (
                f"{item.narrative} ({excess} of {item.billable_minutes} minutes are above the "
                f"{included_minutes} minutes included in the monthly fee)"
            )
            lines.append(
                _time_line(
                    item,
                    flags,
                    amount=amount_for_minutes(excess, item.rate),
                    included=True,
                    minutes=excess,
                    description=note,
                )
            )
    return lines


def _fee_lines(terms: MatterTerms, period_start: date, cut_off: date) -> list[DraftLine]:
    lines: list[DraftLine] = []
    if terms.arrangement == "HYBRID" and terms.hybrid_monthly_amount is not None:
        lines.append(
            DraftLine(
                source="HYBRID_FEE",
                ref_id="hybrid-fee",
                line_date=cut_off,
                description=f"Monthly fee, {period_start:%b %d, %Y} to {cut_off:%b %d, %Y}",
                quantity=Decimal(1),
                rate=None,
                amount=to_money(terms.hybrid_monthly_amount),
                included=True,
            )
        )
    elif terms.arrangement == "FLAT_FEE":
        if (
            terms.flat_fee_bill_on == "OPENING"
            and not terms.flat_fee_already_billed
            and terms.flat_fee_amount is not None
        ):
            lines.append(
                DraftLine(
                    source="FLAT_FEE",
                    ref_id="flat-fee",
                    line_date=cut_off,
                    description="Flat fee",
                    quantity=Decimal(1),
                    rate=None,
                    amount=to_money(terms.flat_fee_amount),
                    included=True,
                )
            )
        elif terms.flat_fee_bill_on in ("MILESTONES", "COMPLETION"):
            for milestone_id, description, amount in terms.milestones_due:
                lines.append(
                    DraftLine(
                        source="FLAT_FEE",
                        ref_id=milestone_id,
                        line_date=cut_off,
                        description=description,
                        quantity=Decimal(1),
                        rate=None,
                        amount=to_money(amount),
                        included=True,
                    )
                )
    return lines


def build_prebill(
    period_start: date,
    cut_off: date,
    terms: MatterTerms,
    time_items: Sequence[TimeItem],
    expense_items: Sequence[ExpenseItem],
    guideline_set: GuidelineSet | None = None,
    *,
    bill_contingency_expenses: bool = False,
) -> PrebillDraft:
    """Turn released time and expenses up to ``cut_off`` into lines and totals."""
    arrangement = terms.arrangement
    if arrangement not in ARRANGEMENTS:
        raise ValueError(f"Unknown billing arrangement {arrangement!r}")

    items = sorted(
        (t for t in time_items if t.is_billable and t.entry_date <= cut_off),
        key=lambda t: t.entry_date,
    )
    if arrangement == "HOURLY":
        time_lines = [
            _time_line(t, _item_flags(t, guideline_set), amount=to_money(t.amount), included=True)
            for t in items
        ]
    elif arrangement == "HYBRID":
        time_lines = _hybrid_time_lines(items, terms.hybrid_included_minutes, guideline_set)
    else:
        time_lines = [
            _time_line(t, _item_flags(t, guideline_set), amount=ZERO, included=False) for t in items
        ]

    charge_expenses = arrangement != "PRO_BONO" and (
        arrangement != "CONTINGENCY" or bill_contingency_expenses
    )
    expense_lines = [
        DraftLine(
            source="EXPENSE",
            ref_id=e.expense_id,
            line_date=e.expense_date,
            description=e.description,
            quantity=e.quantity,
            rate=e.unit_cost,
            amount=to_money(e.amount) if charge_expenses else ZERO,
            included=charge_expenses,
        )
        for e in sorted(
            (e for e in expense_items if e.is_billable and e.expense_date <= cut_off),
            key=lambda e: e.expense_date,
        )
    ]

    lines = [*_fee_lines(terms, period_start, cut_off), *time_lines, *expense_lines]
    lines = [dataclasses.replace(line, sort_order=i) for i, line in enumerate(lines, start=1)]
    billed = terms.billed_fees_to_date
    cap = _status(terms.fee_cap, billed, ZERO) if terms.fee_cap is not None else None
    budget = _status(terms.budget_amount, billed, ZERO) if terms.budget_amount is not None else None
    return _finish(lines, [], cap, budget)


# ---------------------------------------------------------------- editing


def _find(draft: PrebillDraft, line_ref: RefId | int) -> int:
    for i, line in enumerate(draft.lines):
        if line.ref_id is not None and line.ref_id == line_ref:
            return i
    if isinstance(line_ref, int):
        for i, line in enumerate(draft.lines):
            if line.sort_order == line_ref:
                return i
    raise ValueError(f"There is no line {line_ref!r} on this pre-bill")


def _replace_line(draft: PrebillDraft, index: int, **changes: object) -> PrebillDraft:
    lines = list(draft.lines)
    lines[index] = dataclasses.replace(lines[index], **changes)  # type: ignore[arg-type]
    return _finish(lines, draft.warnings, draft.cap_status, draft.budget_status)


def apply_writedown(
    draft: PrebillDraft,
    line_ref: RefId | int,
    amount: Decimal | int | str,
    reason: str,
    note: str | None = None,
) -> PrebillDraft:
    """Write down a line by ``amount`` (replacing any earlier write-down on it)."""
    if reason not in WRITEDOWN_REASONS:
        raise ValueError(f"Choose a write-down reason from: {', '.join(WRITEDOWN_REASONS)}")
    if reason == "OTHER" and not (note and note.strip()):
        raise ValueError("Add a note to explain a write-down with reason OTHER")
    cents = to_money(amount)
    if cents <= 0:
        raise ValueError("A write-down must be more than zero")
    index = _find(draft, line_ref)
    line = draft.lines[index]
    if not line.included:
        raise ValueError("A line that is not on the bill cannot be written down")
    if cents > line.amount:
        raise ValueError(
            f"A write-down of {format_usd(cents)} is more than the line amount "
            f"of {format_usd(line.amount)}"
        )
    return _replace_line(
        draft,
        index,
        writedown_amount=cents,
        writedown_reason=reason,
        writedown_note=note.strip() if note else None,
    )


def exclude_line(draft: PrebillDraft, line_ref: RefId | int) -> PrebillDraft:
    """Take a line off the bill; any write-down on it is dropped."""
    index = _find(draft, line_ref)
    return _replace_line(
        draft,
        index,
        included=False,
        writedown_amount=ZERO,
        writedown_reason=None,
        writedown_note=None,
    )


def include_line(draft: PrebillDraft, line_ref: RefId | int) -> PrebillDraft:
    """Put a line back on the bill."""
    index = _find(draft, line_ref)
    if draft.lines[index].amount == 0:
        raise ValueError("This line is listed as work done and carries no charge")
    return _replace_line(draft, index, included=True)


# ---------------------------------------------------------------- split billing


def split_invoice(
    draft_or_lines: PrebillDraft | Sequence[DraftLine], splits: Sequence[Split]
) -> list[PayerShare]:
    """Divide every line (and its write-down) between payers with ``allocate``."""
    if not splits:
        raise ValueError("Give at least one payer to split between")
    percents = [Decimal(s.percent) for s in splits]
    if any(p <= 0 for p in percents):
        raise ValueError("Every split percent must be more than zero")
    if sum(percents, Decimal(0)) != 100:
        raise ValueError("The split percents must total 100")
    lines = draft_or_lines.lines if isinstance(draft_or_lines, PrebillDraft) else draft_or_lines

    shares: list[list[DraftLine]] = [[] for _ in splits]
    for line in lines:
        amounts = allocate(line.amount, percents)
        writedowns = allocate(line.writedown_amount, percents)
        for i, bucket in enumerate(shares):
            bucket.append(
                dataclasses.replace(line, amount=amounts[i], writedown_amount=writedowns[i])
            )

    result: list[PayerShare] = []
    for split, percent, payer_lines in zip(splits, percents, shares, strict=True):
        fees, expenses, adjustments = _totals(payer_lines)
        result.append(
            PayerShare(
                client_id=split.client_id,
                percent=percent,
                is_primary=split.is_primary,
                lines=payer_lines,
                fees_total=fees,
                expenses_total=expenses,
                adjustments_total=adjustments,
                total=fees + expenses - adjustments,
            )
        )
    return result
