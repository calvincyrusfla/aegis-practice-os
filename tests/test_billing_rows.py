"""Billing row builders: pre-bill inputs from rows, pre-bill rows and invoice rows. No database;
the models are imported only to compare row keys with their columns. All data is synthetic."""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from aegis.billing.prebill import (
    MatterTerms,
    PrebillDraft,
    Split,
    apply_writedown,
    build_prebill,
)
from aegis.billing.rows import (
    due_date_for,
    invoice_rows,
    prebill_inputs_from_rows,
    prebill_rows,
)
from aegis.models.billing import (
    INVOICE_LAYOUT,
    INVOICE_LINE_SOURCE,
    INVOICE_STATUS,
    LEDES_FORMAT,
    PREBILL_LINE_SOURCE,
    PREBILL_STATE,
    WRITEDOWN_REASON,
    Invoice,
    InvoiceLine,
    Prebill,
    PrebillLine,
)
from aegis.models.platform import TIMEKEEPER_CLASS

FIRM = uuid.UUID("00000000-0000-0000-0000-00000000f001")
RUN = uuid.UUID("00000000-0000-0000-0000-0000000b0001")
MATTER = uuid.UUID("00000000-0000-0000-0000-0000000a0001")
CLIENT = uuid.UUID("00000000-0000-0000-0000-0000000c0001")
INSURER = uuid.UUID("00000000-0000-0000-0000-0000000c0002")
PARTNER = uuid.UUID("00000000-0000-0000-0000-0000000e0001")
ASSOCIATE = uuid.UUID("00000000-0000-0000-0000-0000000e0002")
REVIEWER = PARTNER

PERIOD_START = date(2026, 10, 1)
CUT_OFF = date(2026, 10, 31)
INVOICE_DATE = date(2026, 11, 3)
ISSUED_AT = datetime(2026, 11, 3, 15, 0, tzinfo=UTC)
SERVER_FILLED = {"created_at", "updated_at"}

TIMEKEEPERS: dict[uuid.UUID, tuple[str, str]] = {
    PARTNER: ("Eleanor Hale", "PARTNER"),
    ASSOCIATE: ("Marcus Whitcombe", "ASSOCIATE"),
}


class Ids:
    """A ``new_id`` that hands out predictable ids and remembers them."""

    def __init__(self) -> None:
        self._counter: Iterator[int] = itertools.count(1)
        self.issued: list[uuid.UUID] = []

    def __call__(self) -> uuid.UUID:
        value = uuid.UUID(int=0xABC0000000000000 + next(self._counter))
        self.issued.append(value)
        return value


def _columns(model: Any) -> set[str]:
    return {c.name for c in model.__table__.columns}


def _required(model: Any) -> set[str]:
    return {
        c.name
        for c in model.__table__.columns
        if not c.nullable and c.server_default is None and c.default is None
    }


def _assert_row(row: Mapping[str, Any], model: Any) -> None:
    assert set(row) == _columns(model) - SERVER_FILLED
    for name in _required(model):
        assert row[name] is not None, name
    non_null = {c.name for c in model.__table__.columns if not c.nullable} - SERVER_FILLED
    for name in non_null:
        assert row[name] is not None, name


def _matter(arrangement: str, fee_cap: str | None = None) -> dict[str, Any]:
    return {
        "matter_id": MATTER,
        "firm_id": FIRM,
        "client_id": CLIENT,
        "billing_arrangement": arrangement,
        "fee_cap_amount": Decimal(fee_cap) if fee_cap else None,
    }


def _time(
    n: int,
    day: int,
    minutes: int,
    rate: str,
    timekeeper: uuid.UUID = ASSOCIATE,
    flags: Sequence[dict[str, Any]] = (),
) -> dict[str, Any]:
    amount = (Decimal(rate) * minutes / 60).quantize(Decimal("0.01"))
    name, tk_class = TIMEKEEPERS[timekeeper]
    return {
        "entry_id": uuid.UUID(int=0x7000 + n),
        "firm_id": FIRM,
        "matter_id": MATTER,
        "timekeeper_id": timekeeper,
        "timekeeper_name": name,
        "timekeeper_class": tk_class,
        "entry_date": date(2026, 10, day),
        "actual_minutes": minutes,
        "billable_minutes": minutes,
        "narrative": f"Draft and revise motion papers, part {n}",
        "task_code": "L210",
        "activity_code": "A103",
        "is_billable": True,
        "status": "RELEASED",
        "rate": Decimal(rate),
        "amount": amount,
        "guideline_flags": list(flags),
    }


def _expense(n: int, day: int, quantity: str, unit_cost: str) -> dict[str, Any]:
    return {
        "expense_id": uuid.UUID(int=0xE000 + n),
        "firm_id": FIRM,
        "matter_id": MATTER,
        "expense_date": date(2026, 10, day),
        "description": f"Courier and copying, batch {n}",
        "quantity": Decimal(quantity),
        "unit_cost": Decimal(unit_cost),
        "amount": (Decimal(quantity) * Decimal(unit_cost)).quantize(Decimal("0.01")),
        "expense_code": "E107",
        "is_billable": True,
        "status": "RELEASED",
    }


WARN_FLAG = {
    "rule_id": "block_billing",
    "severity": "WARN",
    "message": "Block-billed: 2 tasks in one entry.",
    "field": "narrative",
    "suggestion": "Split the entry",
}

TIME_ROWS = [
    _time(1, 3, 90, "325.0000", flags=[WARN_FLAG]),
    _time(2, 9, 45, "550.0000", timekeeper=PARTNER),
    _time(3, 20, 125, "325.0000"),
]
EXPENSE_ROWS = [_expense(1, 5, "3", "12.3333"), _expense(2, 22, "1", "89.10")]


def _draft(
    matter_row: dict[str, Any],
    terms_row: dict[str, Any] | None,
    milestones: Sequence[dict[str, Any]] = (),
    billed: str = "0",
) -> tuple[MatterTerms, PrebillDraft]:
    terms, time_items, expense_items = prebill_inputs_from_rows(
        matter_row, terms_row, TIME_ROWS, EXPENSE_ROWS, milestones, Decimal(billed)
    )
    return terms, build_prebill(PERIOD_START, CUT_OFF, terms, time_items, expense_items)


def _issue(
    prebill: dict[str, Any],
    lines: list[dict[str, Any]],
    splits: Sequence[Split],
    new_id: Callable[[], uuid.UUID],
    **kwargs: Any,
) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    details = {
        row["entry_id"]: {
            "timekeeper_id": row["timekeeper_id"],
            "task_code": row["task_code"],
            "activity_code": row["activity_code"],
        }
        for row in TIME_ROWS
    } | {row["expense_id"]: {"expense_code": row["expense_code"]} for row in EXPENSE_ROWS}
    return invoice_rows(
        FIRM,
        prebill,
        lines,
        list(splits),
        [f"2026-{1001 + i}" for i in range(max(1, len(splits)))],
        INVOICE_DATE,
        due_date_for(INVOICE_DATE, 30),
        _matter("HOURLY"),
        RUN,
        TIMEKEEPERS,
        PARTNER,
        ISSUED_AT,
        new_id,
        line_details=details,
        **kwargs,
    )


def _check_prebill(prebill: dict[str, Any], lines: list[dict[str, Any]], draft: PrebillDraft) -> None:
    _assert_row(prebill, Prebill)
    assert prebill["state"] in PREBILL_STATE
    assert prebill["total"] == draft.total
    assert prebill["fees_total"] + prebill["expenses_total"] - prebill["adjustments_total"] == draft.total
    assert len(lines) == len(draft.lines)
    for row, line in zip(lines, draft.lines, strict=True):
        _assert_row(row, PrebillLine)
        assert row["prebill_id"] == prebill["prebill_id"]
        assert row["source"] in PREBILL_LINE_SOURCE
        assert row["sort_order"] == line.sort_order
        if row["source"] == "TIME":
            assert row["time_entry_id"] == line.ref_id and row["expense_id"] is None
        elif row["source"] == "EXPENSE":
            assert row["expense_id"] == line.ref_id and row["time_entry_id"] is None
        else:
            assert row["time_entry_id"] is None and row["expense_id"] is None
        if row["writedown_reason"] is not None:
            assert row["writedown_reason"] in WRITEDOWN_REASON
        assert row["writedown_amount"] == 0 or row["writedown_reason"] is not None


def _check_invoices(
    invoices: list[tuple[dict[str, Any], list[dict[str, Any]]]],
    prebill: dict[str, Any],
    lines: list[dict[str, Any]],
) -> None:
    included = [r for r in lines if r["included"]]
    for invoice, invoice_lines in invoices:
        _assert_row(invoice, Invoice)
        assert invoice["status"] == "ISSUED" and invoice["status"] in INVOICE_STATUS
        assert invoice["layout"] in INVOICE_LAYOUT
        assert invoice["ledes_format"] in LEDES_FORMAT
        assert invoice["due_date"] >= invoice["invoice_date"]
        assert len(invoice_lines) == len(included)
        fees = expenses = adjustments = Decimal("0.00")
        for row in invoice_lines:
            _assert_row(row, InvoiceLine)
            assert row["invoice_id"] == invoice["invoice_id"]
            assert row["source"] in INVOICE_LINE_SOURCE
            if row["timekeeper_class"] is not None:
                assert row["timekeeper_class"] in TIMEKEEPER_CLASS
            if row["source"] == "EXPENSE":
                expenses += row["amount"]
            elif row["source"] in ("TIME", "FLAT_FEE", "HYBRID_FEE"):
                fees += row["amount"]
            adjustments += row["writedown_amount"]
        assert (fees, expenses, adjustments) == (
            invoice["fees_total"],
            invoice["expenses_total"],
            invoice["adjustments_total"],
        )
        assert invoice["total"] == fees + expenses - adjustments
    for key in ("fees_total", "expenses_total", "adjustments_total", "total"):
        assert sum((inv[key] for inv, _ in invoices), Decimal("0.00")) == prebill[key]


# ---------------------------------------------------------------- inputs


def test_inputs_map_matter_terms_time_and_milestones() -> None:
    milestones = [
        {"milestone_id": uuid.UUID(int=0x5002), "description": "Discovery closed", "amount": Decimal("2500"),
         "sequence": 2, "completed_on": date(2026, 10, 15), "billed_invoice_id": None},
        {"milestone_id": uuid.UUID(int=0x5001), "description": "Complaint filed", "amount": Decimal("1500"),
         "sequence": 1, "completed_on": date(2026, 9, 1), "billed_invoice_id": uuid.UUID(int=9)},
        {"milestone_id": uuid.UUID(int=0x5003), "description": "Trial", "amount": Decimal("9000"),
         "sequence": 3, "completed_on": None, "billed_invoice_id": None},
    ]
    terms_row = {"flat_fee_amount": Decimal("12000"), "flat_fee_bill_on": "MILESTONES",
                 "hybrid_monthly_amount": None, "hybrid_included_minutes": None,
                 "budget_amount": Decimal("40000")}
    terms, time_items, expense_items = prebill_inputs_from_rows(
        _matter("FLAT_FEE", "50000"), terms_row, TIME_ROWS, EXPENSE_ROWS, milestones, "1200"
    )
    assert terms.arrangement == "FLAT_FEE"
    assert terms.fee_cap == Decimal("50000.00")
    assert terms.billed_fees_to_date == Decimal("1200.00")
    assert terms.budget_amount == Decimal("40000.00")
    assert terms.hybrid_included_minutes == 0
    assert [m[0] for m in terms.milestones_due] == [uuid.UUID(int=0x5002)]
    assert time_items[0].rate == Decimal("325.0000")
    assert time_items[0].amount == TIME_ROWS[0]["amount"]
    assert time_items[0].flags[0].rule_id == "block_billing"
    assert time_items[1].timekeeper_class == "PARTNER"
    assert expense_items[0].unit_cost == Decimal("12.3333")
    assert expense_items[0].expense_code == "E107"


def test_due_date_for() -> None:
    assert due_date_for(date(2026, 11, 3), 30) == date(2026, 12, 3)
    assert due_date_for(date(2026, 11, 3), 0) == date(2026, 11, 3)
    with pytest.raises(ValueError):
        due_date_for(date(2026, 11, 3), -1)


# ---------------------------------------------------------------- arrangements


def test_hourly_matter_rows() -> None:
    _, draft = _draft(_matter("HOURLY", "2000"), None, billed="1000")
    draft = apply_writedown(draft, TIME_ROWS[2]["entry_id"], "100.00", "BILLING_JUDGMENT")
    ids = Ids()
    prebill, lines = prebill_rows(FIRM, RUN, MATTER, REVIEWER, draft, "BUILT", ids)
    _check_prebill(prebill, lines, draft)
    assert prebill["flag_count"] == 1
    assert lines[0]["flags"] == [WARN_FLAG]
    written = next(r for r in lines if r["time_entry_id"] == TIME_ROWS[2]["entry_id"])
    assert written["writedown_reason"] == "INEFFICIENCY"
    cap_warnings = [w for w in prebill["warnings"] if w["code"].startswith("FEE_CAP_")]
    assert cap_warnings and set(cap_warnings[0]) == {"code", "message", "cap"}
    assert cap_warnings[0]["cap"]["cap"] == "2000.00"

    invoices = _issue(prebill, lines, [], ids)
    assert len(invoices) == 1
    invoice, invoice_lines = invoices[0]
    _check_invoices(invoices, prebill, lines)
    assert invoice["bill_to_client_id"] == CLIENT
    assert invoice["split_percent"] == Decimal("100.00")
    assert invoice["invoice_number"] == "2026-1001"
    assert invoice["layout"] == "STANDARD_DETAIL" and invoice["ledes_format"] == "NONE"
    partner_line = next(r for r in invoice_lines if r["time_entry_id"] == TIME_ROWS[1]["entry_id"])
    assert partner_line["timekeeper_id"] == PARTNER
    assert partner_line["timekeeper_name"] == "Eleanor Hale"
    assert partner_line["timekeeper_class"] == "PARTNER"
    assert partner_line["task_code"] == "L210" and partner_line["activity_code"] == "A103"
    expense_line = next(r for r in invoice_lines if r["source"] == "EXPENSE")
    assert expense_line["expense_code"] == "E107" and expense_line["timekeeper_id"] is None
    assert sum(r["writedown_amount"] for r in invoice_lines) == Decimal("100.00")
    every_id = [prebill["prebill_id"], *(r["line_id"] for r in lines), invoice["invoice_id"],
                *(r["invoice_line_id"] for r in invoice_lines)]
    assert every_id == ids.issued


def test_flat_fee_opening_copies_only_included_lines() -> None:
    terms_row = {"flat_fee_amount": Decimal("7500"), "flat_fee_bill_on": "OPENING"}
    _, draft = _draft(_matter("FLAT_FEE"), terms_row)
    ids = Ids()
    prebill, lines = prebill_rows(FIRM, RUN, MATTER, None, draft, "READY", ids)
    _check_prebill(prebill, lines, draft)
    assert lines[0]["source"] == "FLAT_FEE" and lines[0]["amount"] == Decimal("7500.00")
    time_lines = [r for r in lines if r["source"] == "TIME"]
    assert time_lines and all(not r["included"] and r["amount"] == 0 for r in time_lines)
    assert prebill["fees_total"] == Decimal("7500.00")

    invoices = _issue(prebill, lines, [], ids, layout="SUMMARY_BY_TIMEKEEPER", ledes_format="LEDES_1998B")
    _check_invoices(invoices, prebill, lines)
    invoice, invoice_lines = invoices[0]
    assert {r["source"] for r in invoice_lines} == {"FLAT_FEE", "EXPENSE"}
    assert invoice["layout"] == "SUMMARY_BY_TIMEKEEPER" and invoice["ledes_format"] == "LEDES_1998B"
    assert invoice["total"] == prebill["total"]


def test_hybrid_matter_rows() -> None:
    terms_row = {"hybrid_monthly_amount": Decimal("3000"), "hybrid_included_minutes": 120}
    _, draft = _draft(_matter("HYBRID"), terms_row)
    ids = Ids()
    prebill, lines = prebill_rows(FIRM, RUN, MATTER, REVIEWER, draft, "ATTORNEY_REVIEW", ids)
    _check_prebill(prebill, lines, draft)
    assert lines[0]["source"] == "HYBRID_FEE"
    assert lines[0]["time_entry_id"] is None
    assert [r["included"] for r in lines if r["source"] == "TIME"] == [False, True, True]
    invoices = _issue(prebill, lines, [], ids)
    _check_invoices(invoices, prebill, lines)


def test_split_80_20_reconciles_in_cents() -> None:
    _, draft = _draft(_matter("HOURLY"), None)
    draft = apply_writedown(draft, TIME_ROWS[0]["entry_id"], "33.33", "COURTESY")
    ids = Ids()
    prebill, lines = prebill_rows(FIRM, RUN, MATTER, REVIEWER, draft, "READY", ids)
    splits = [
        Split(client_id=CLIENT, percent=Decimal("80"), is_primary=True),
        Split(client_id=INSURER, percent=Decimal("20")),
    ]
    invoices = _issue(prebill, lines, splits, ids)
    assert len(invoices) == 2
    _check_invoices(invoices, prebill, lines)
    (first, first_lines), (second, second_lines) = invoices
    assert first["bill_to_client_id"] == CLIENT and first["split_percent"] == Decimal("80.00")
    assert second["bill_to_client_id"] == INSURER and second["split_percent"] == Decimal("20.00")
    assert [first["invoice_number"], second["invoice_number"]] == ["2026-1001", "2026-1002"]
    assert first["invoice_id"] != second["invoice_id"]
    for a, b, original in zip(first_lines, second_lines, [r for r in lines if r["included"]], strict=True):
        assert a["amount"] + b["amount"] == original["amount"]
        assert a["writedown_amount"] + b["writedown_amount"] == original["writedown_amount"]
    assert set(ids.issued) >= {first["invoice_id"], second["invoice_id"]}


def test_invoice_rows_refuse_bad_input() -> None:
    _, draft = _draft(_matter("HOURLY"), None)
    prebill, lines = prebill_rows(FIRM, RUN, MATTER, None, draft, "READY", Ids())
    splits = [Split(CLIENT, Decimal("50")), Split(INSURER, Decimal("50"))]
    with pytest.raises(ValueError):
        invoice_rows(FIRM, prebill, lines, splits, ["2026-1001"], INVOICE_DATE, INVOICE_DATE,
                     _matter("HOURLY"), RUN, TIMEKEEPERS, PARTNER, ISSUED_AT, Ids())
    with pytest.raises(ValueError):
        _issue(prebill, lines, [], Ids(), layout="FANCY")
    with pytest.raises(ValueError):
        prebill_rows(FIRM, RUN, MATTER, None, draft, "DONE", Ids())
