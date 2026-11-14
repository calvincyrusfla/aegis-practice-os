"""Billing row builders. Pure Python: no database, no session, no SQLAlchemy.

These functions sit between stored rows (plain dicts with the column names of the tables in
migration 0005) and the pre-bill engine in ``aegis.billing.prebill``:

* ``prebill_inputs_from_rows`` turns matter, terms, time, expense and milestone rows into the
  engine's input dataclasses;
* ``prebill_rows`` turns a ``PrebillDraft`` into rows for ``prebills`` and ``prebill_lines``;
* ``invoice_rows`` splits a stored pre-bill between its payers with ``split_invoice`` and returns
  rows for ``invoices`` and ``invoice_lines``, one invoice per payer.

Every returned row fills every NOT NULL column except ``created_at`` and ``updated_at``, which the
database fills; a caller can insert the rows as they are. Money stays ``Decimal``; the JSONB
columns (``warnings``, ``flags``) hold JSON-ready dicts with money as strings.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from aegis.billing.prebill import (
    ZERO,
    Arrangement,
    CapStatus,
    DraftLine,
    ExpenseItem,
    FlatFeeBillOn,
    MatterTerms,
    PrebillDraft,
    RefId,
    Split,
    TimeItem,
    split_invoice,
)
from aegis.core.money import to_money, to_rate
from aegis.guidelines import Flag

Row = dict[str, Any]

# Column values allowed by the CHECK constraints of migration 0005 (kept here so this module
# never imports the models).
PREBILL_STATES = ("BUILT", "ATTORNEY_REVIEW", "READY", "HELD", "FINALIZED")
PREBILL_LINE_SOURCES = ("TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT")
INVOICE_LINE_SOURCES = (*PREBILL_LINE_SOURCES, "CREDIT")
STORED_WRITEDOWN_REASONS = (
    "COURTESY",
    "INEFFICIENCY",
    "CLIENT_GUIDELINE",
    "RATE_DISCOUNT",
    "DUPLICATE",
    "NON_BILLABLE_WORK",
    "OTHER",
)
INVOICE_LAYOUTS = ("STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER")
LEDES_FORMATS = ("NONE", "LEDES_1998B", "LEDES_1998BI")
TIMEKEEPER_CLASSES = ("PARTNER", "ASSOCIATE", "OF_COUNSEL", "PARALEGAL", "LAW_CLERK", "STAFF")
FLAT_FEE_BILL_ONS = ("OPENING", "COMPLETION", "MILESTONES")
ARRANGEMENTS = ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO")

# The pre-bill engine's write-down reasons mapped onto the stored ``writedown_reason`` values.
WRITEDOWN_REASON_MAP: dict[str, str] = {
    "BILLING_JUDGMENT": "INEFFICIENCY",
    "CLIENT_REQUEST": "COURTESY",
    "DUPLICATE_WORK": "DUPLICATE",
    "TRAINING_TIME": "NON_BILLABLE_WORK",
    "GUIDELINE_VIOLATION": "CLIENT_GUIDELINE",
    "RATE_ADJUSTMENT": "RATE_DISCOUNT",
    "COURTESY": "COURTESY",
    "OTHER": "OTHER",
}

_FEE_SOURCES = frozenset({"TIME", "FLAT_FEE", "HYBRID_FEE"})


# ---------------------------------------------------------------- helpers


def due_date_for(invoice_date: date, payment_terms_days: int | None) -> date:
    """The due date of an invoice: the invoice date plus the client's payment terms."""
    days = 30 if payment_terms_days is None else int(payment_terms_days)
    if days < 0:
        raise ValueError("Payment terms cannot be negative")
    return invoice_date + timedelta(days=days)


def _uuid(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _opt_uuid(value: Any) -> UUID | None:
    return None if value is None else _uuid(value)


def _money(value: Any) -> Decimal:
    return to_money(value if isinstance(value, Decimal | int | str) else str(value))


def _opt_money(value: Any) -> Decimal | None:
    return None if value is None else _money(value)


def _dec(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _choice(value: str, allowed: Sequence[str], what: str) -> str:
    if value not in allowed:
        raise ValueError(f"{value!r} is not a valid {what}; use one of: {', '.join(allowed)}")
    return value


def _flag_from_json(data: Any) -> Flag | None:
    if isinstance(data, Flag):
        return data
    if not isinstance(data, Mapping) or "rule_id" not in data:
        return None
    return Flag(
        rule_id=str(data["rule_id"]),
        severity=data.get("severity", "WARN"),
        message=str(data.get("message", "")),
        field=data.get("field", "narrative"),
        suggestion=data.get("suggestion"),
    )


def flag_json(flag: Flag) -> dict[str, Any]:
    """A guideline flag as the JSON stored in ``prebill_lines.flags``."""
    return {
        "rule_id": flag.rule_id,
        "severity": flag.severity,
        "message": flag.message,
        "field": flag.field,
        "suggestion": flag.suggestion,
    }


def _status_json(status: CapStatus) -> dict[str, Any]:
    return {
        "cap": f"{status.cap:.2f}",
        "billed_to_date": f"{status.billed_to_date:.2f}",
        "this_prebill_fees": f"{status.this_prebill_fees:.2f}",
        "percent": status.percent,
        "over_amount": f"{status.over_amount:.2f}",
    }


def stored_writedown_reason(reason: str | None) -> str | None:
    """The stored ``writedown_reason`` for an engine reason (or a stored one passed through)."""
    if reason is None:
        return None
    if reason in STORED_WRITEDOWN_REASONS:
        return reason
    if reason in WRITEDOWN_REASON_MAP:
        return WRITEDOWN_REASON_MAP[reason]
    raise ValueError(f"Unknown write-down reason {reason!r}")


# ---------------------------------------------------------------- pre-bill inputs


def prebill_inputs_from_rows(
    matter_row: Mapping[str, Any],
    terms_row: Mapping[str, Any] | None,
    time_rows: Iterable[Mapping[str, Any]],
    expense_rows: Iterable[Mapping[str, Any]],
    milestone_rows: Iterable[Mapping[str, Any]],
    billed_fees_to_date: Decimal | int | str,
    *,
    flat_fee_already_billed: bool = False,
) -> tuple[MatterTerms, list[TimeItem], list[ExpenseItem]]:
    """Turn stored rows into the inputs of ``build_prebill``.

    Time rows carry the ``time_entries`` columns plus ``timekeeper_name`` and
    ``timekeeper_class`` joined from ``users``; they keep their stored rate, amount and
    guideline flags. Milestones are due when ``completed_on`` is set and ``billed_invoice_id``
    is empty, in ``sequence`` order.
    """
    arrangement = _choice(str(matter_row["billing_arrangement"]), ARRANGEMENTS, "billing arrangement")
    terms = terms_row or {}
    bill_on = terms.get("flat_fee_bill_on")
    if bill_on is not None:
        _choice(str(bill_on), FLAT_FEE_BILL_ONS, "flat fee billing point")
    due = sorted(
        (
            m
            for m in milestone_rows
            if m.get("completed_on") is not None and m.get("billed_invoice_id") is None
        ),
        key=lambda m: (m.get("sequence") or 0, str(m.get("milestone_id"))),
    )
    matter_terms = MatterTerms(
        arrangement=cast(Arrangement, arrangement),
        fee_cap=_opt_money(matter_row.get("fee_cap_amount")),
        billed_fees_to_date=_money(billed_fees_to_date or 0),
        flat_fee_amount=_opt_money(terms.get("flat_fee_amount")),
        flat_fee_bill_on=cast(FlatFeeBillOn | None, bill_on),
        flat_fee_already_billed=flat_fee_already_billed,
        milestones_due=tuple(
            (_uuid(m["milestone_id"]), str(m["description"]), _money(m["amount"])) for m in due
        ),
        hybrid_monthly_amount=_opt_money(terms.get("hybrid_monthly_amount")),
        hybrid_included_minutes=int(terms.get("hybrid_included_minutes") or 0),
        budget_amount=_opt_money(terms.get("budget_amount")),
    )

    time_items: list[TimeItem] = []
    for t in time_rows:
        if t.get("rate") is None or t.get("amount") is None:
            raise ValueError(f"Time entry {t.get('entry_id')} has no rate or amount; release it first")
        flags = tuple(
            f for f in (_flag_from_json(x) for x in (t.get("guideline_flags") or [])) if f is not None
        )
        time_items.append(
            TimeItem(
                entry_id=_uuid(t["entry_id"]),
                entry_date=t["entry_date"],
                timekeeper_id=_uuid(t["timekeeper_id"]),
                timekeeper_name=str(t.get("timekeeper_name") or ""),
                timekeeper_class=str(t.get("timekeeper_class") or ""),
                billable_minutes=int(t["billable_minutes"]),
                rate=to_rate(_dec(t["rate"])),
                amount=_money(t["amount"]),
                narrative=str(t["narrative"]),
                task_code=t.get("task_code"),
                activity_code=t.get("activity_code"),
                is_billable=bool(t.get("is_billable", True)),
                flags=flags,
            )
        )

    expense_items: list[ExpenseItem] = []
    for e in expense_rows:
        quantity = _dec(e.get("quantity") if e.get("quantity") is not None else 1)
        amount = _money(e["amount"])
        if e.get("unit_cost") is not None:
            unit_cost = to_rate(_dec(e["unit_cost"]))
        else:
            unit_cost = to_rate(amount / quantity) if quantity else to_rate(amount)
        expense_items.append(
            ExpenseItem(
                expense_id=_uuid(e["expense_id"]),
                expense_date=e["expense_date"],
                description=str(e["description"]),
                quantity=quantity,
                unit_cost=unit_cost,
                amount=amount,
                expense_code=e.get("expense_code"),
                is_billable=bool(e.get("is_billable", True)),
            )
        )
    return matter_terms, time_items, expense_items


# ---------------------------------------------------------------- pre-bill rows


def _warnings_json(draft: PrebillDraft) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for w in draft.warnings:
        item: dict[str, Any] = {"code": w.code, "message": w.message}
        if w.code.startswith("FEE_CAP_") and draft.cap_status is not None:
            item["cap"] = _status_json(draft.cap_status)
        elif w.code.startswith("BUDGET_") and draft.budget_status is not None:
            item["budget"] = _status_json(draft.budget_status)
        out.append(item)
    return out


def prebill_rows(
    firm_id: UUID,
    bill_run_id: UUID,
    matter_id: UUID,
    reviewer_id: UUID | None,
    draft: PrebillDraft,
    state: str,
    new_id: Callable[[], UUID],
) -> tuple[Row, list[Row]]:
    """Rows for ``prebills`` and ``prebill_lines`` from a draft built by ``build_prebill``."""
    _choice(state, PREBILL_STATES, "pre-bill state")
    prebill_id = new_id()
    prebill: Row = {
        "prebill_id": prebill_id,
        "firm_id": firm_id,
        "bill_run_id": bill_run_id,
        "matter_id": matter_id,
        "state": state,
        "reviewer_id": reviewer_id,
        "fees_total": draft.fees_total,
        "expenses_total": draft.expenses_total,
        "adjustments_total": draft.adjustments_total,
        "total": draft.total,
        "flag_count": draft.flag_count,
        "warnings": _warnings_json(draft),
        "reviewed_at": None,
    }
    lines: list[Row] = []
    for line in draft.lines:
        source = _choice(line.source, PREBILL_LINE_SOURCES, "line source")
        if line.line_date is None:
            raise ValueError(f"Line {line.sort_order} ({line.description!r}) has no date")
        lines.append(
            {
                "line_id": new_id(),
                "firm_id": firm_id,
                "prebill_id": prebill_id,
                "source": source,
                "time_entry_id": _uuid(line.ref_id) if source == "TIME" else None,
                "expense_id": _uuid(line.ref_id) if source == "EXPENSE" else None,
                "line_date": line.line_date,
                "description": line.description,
                "quantity": line.quantity,
                "rate": line.rate,
                "amount": line.amount,
                "included": line.included,
                "writedown_amount": line.writedown_amount,
                "writedown_reason": stored_writedown_reason(line.writedown_reason),
                "writedown_note": line.writedown_note,
                "edited_description": None,
                "flags": [flag_json(f) for f in line.flags],
                "sort_order": line.sort_order,
            }
        )
    return prebill, lines


# ---------------------------------------------------------------- invoice rows


def _line_ref(row: Mapping[str, Any]) -> RefId | None:
    if row.get("source") == "TIME":
        return _opt_uuid(row.get("time_entry_id"))
    if row.get("source") == "EXPENSE":
        return _opt_uuid(row.get("expense_id"))
    return row.get("line_id")


def _draft_line(row: Mapping[str, Any]) -> DraftLine:
    return DraftLine(
        source=row["source"],
        ref_id=_line_ref(row),
        line_date=row["line_date"],
        description=row.get("edited_description") or row["description"],
        quantity=_dec(row.get("quantity") if row.get("quantity") is not None else 1),
        rate=None if row.get("rate") is None else _dec(row["rate"]),
        amount=_money(row["amount"]),
        included=bool(row.get("included", True)),
        writedown_amount=_money(row.get("writedown_amount") or 0),
        writedown_reason=row.get("writedown_reason"),
        writedown_note=row.get("writedown_note"),
        sort_order=int(row.get("sort_order") or 0),
    )


def invoice_rows(
    firm_id: UUID,
    prebill_row: Mapping[str, Any],
    line_rows: Sequence[Mapping[str, Any]],
    splits: Sequence[Split],
    invoice_numbers: Sequence[str],
    invoice_date: date,
    due_date: date,
    matter_row: Mapping[str, Any],
    bill_run_id: UUID | None,
    timekeepers: Mapping[UUID, tuple[str, str | None]],
    issued_by: UUID | None,
    issued_at: datetime,
    new_id: Callable[[], UUID],
    *,
    layout: str | None = None,
    ledes_format: str | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
    line_details: Mapping[UUID, Mapping[str, Any]] | None = None,
) -> list[tuple[Row, list[Row]]]:
    """Issued invoices, one per payer, from a stored pre-bill and its line rows.

    Without ``splits`` the matter's client pays 100%. Only included lines are copied. Each
    payer's lines come from ``split_invoice``, so the payers add up exactly to the pre-bill.

    Time and expense details that ``prebill_lines`` does not store (``timekeeper_id``,
    ``task_code``, ``activity_code``, ``expense_code``) are read from the line row itself when
    present, otherwise from ``line_details`` keyed by ``time_entry_id`` / ``expense_id``.
    ``timekeepers`` maps a timekeeper's user id to its name and class.
    """
    payers = list(splits) or [
        Split(client_id=_uuid(matter_row["client_id"]), percent=Decimal(100), is_primary=True)
    ]
    if len(invoice_numbers) < len(payers):
        raise ValueError(f"Give {len(payers)} invoice numbers, one per payer")
    if due_date < invoice_date:
        raise ValueError("The due date cannot be before the invoice date")
    chosen_layout = _choice(
        layout or prebill_row.get("invoice_layout") or prebill_row.get("layout") or "STANDARD_DETAIL",
        INVOICE_LAYOUTS,
        "invoice layout",
    )
    chosen_ledes = _choice(
        ledes_format or prebill_row.get("ledes_format") or "NONE", LEDES_FORMATS, "LEDES format"
    )
    matter_id = _uuid(prebill_row.get("matter_id") or matter_row["matter_id"])
    details = line_details or {}

    included_rows = sorted(
        (r for r in line_rows if r.get("included", True)), key=lambda r: int(r.get("sort_order") or 0)
    )
    shares = split_invoice([_draft_line(r) for r in included_rows], payers)

    result: list[tuple[Row, list[Row]]] = []
    for share, number in zip(shares, invoice_numbers, strict=False):
        invoice_id = new_id()
        lines: list[Row] = []
        fees = expenses = adjustments = ZERO
        for row, line in zip(included_rows, share.lines, strict=True):
            source = _choice(line.source, INVOICE_LINE_SOURCES, "line source")
            time_entry_id = _opt_uuid(row.get("time_entry_id")) if source == "TIME" else None
            expense_id = _opt_uuid(row.get("expense_id")) if source == "EXPENSE" else None
            ref = time_entry_id or expense_id
            extra = details.get(ref, {}) if ref is not None else {}

            def pick(key: str, row: Mapping[str, Any] = row, extra: Mapping[str, Any] = extra) -> Any:
                return row[key] if row.get(key) is not None else extra.get(key)

            timekeeper_id = _opt_uuid(pick("timekeeper_id")) if source == "TIME" else None
            name: str | None = pick("timekeeper_name")
            tk_class: str | None = pick("timekeeper_class")
            if timekeeper_id is not None and timekeeper_id in timekeepers:
                known_name, known_class = timekeepers[timekeeper_id]
                name = name or known_name
                tk_class = tk_class or known_class
            if tk_class is not None:
                _choice(tk_class, TIMEKEEPER_CLASSES, "timekeeper class")
            lines.append(
                {
                    "invoice_line_id": new_id(),
                    "firm_id": firm_id,
                    "invoice_id": invoice_id,
                    "source": source,
                    "time_entry_id": time_entry_id,
                    "expense_id": expense_id,
                    "line_date": line.line_date,
                    "timekeeper_id": timekeeper_id,
                    "timekeeper_name": name if source == "TIME" else None,
                    "timekeeper_class": tk_class if source == "TIME" else None,
                    "description": line.description,
                    "task_code": pick("task_code") if source == "TIME" else None,
                    "activity_code": pick("activity_code") if source == "TIME" else None,
                    "expense_code": pick("expense_code") if source == "EXPENSE" else None,
                    "quantity": line.quantity,
                    "rate": line.rate,
                    "amount": line.amount,
                    "writedown_amount": line.writedown_amount,
                    "sort_order": line.sort_order,
                }
            )
            if source in _FEE_SOURCES:
                fees += line.amount
            elif source == "EXPENSE":
                expenses += line.amount
            adjustments += line.writedown_amount
        if (fees, expenses, adjustments) != (
            share.fees_total,
            share.expenses_total,
            share.adjustments_total,
        ):
            raise ValueError("The invoice lines do not add up to the payer's share")
        invoice: Row = {
            "invoice_id": invoice_id,
            "firm_id": firm_id,
            "invoice_number": number,
            "bill_run_id": bill_run_id,
            "matter_id": matter_id,
            "bill_to_client_id": _uuid(share.client_id),
            "split_percent": to_money(share.percent),
            "invoice_date": invoice_date,
            "due_date": due_date,
            "period_start": period_start,
            "period_end": period_end,
            "status": "ISSUED",
            "fees_total": share.fees_total,
            "expenses_total": share.expenses_total,
            "adjustments_total": share.adjustments_total,
            "total": share.total,
            "layout": chosen_layout,
            "ledes_format": chosen_ledes,
            "issued_at": issued_at,
            "issued_by": issued_by,
            "sent_at": None,
            "sent_via": None,
            "void_at": None,
            "void_reason": None,
            "credit_of_invoice_id": None,
            "legacy_source": None,
            "legacy_id": None,
        }
        result.append((invoice, lines))
    return result
