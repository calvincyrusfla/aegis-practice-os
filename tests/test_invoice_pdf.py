"""Invoice PDF renderer tests. Synthetic data only (fictional firm)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from aegis.billing.pdf import (
    AccountBlock,
    FirmInfo,
    InvoiceDoc,
    Line,
    Party,
    TrustBlock,
    hours_text,
    money_text,
    render_invoice_pdf,
)

D = Decimal


def _fee_lines(count: int) -> list[Line]:
    out: list[Line] = []
    for i in range(count):
        initials, name, rate = (("EV", "Elena Vance", D("350.00")) if i % 2 == 0
                                else ("MR", "Marcus Reid", D("275.00")))
        out.append(Line(
            line_date=date(2026, 10, 1) + timedelta(days=i % 28),
            timekeeper_initials=initials,
            timekeeper_name=name,
            description=f"Review and revise draft correspondence, item {i + 1}",
            task_code="L120",
            activity_code="A104",
            hours=D("0.50"),
            rate=rate,
            amount=(rate / 2).quantize(D("0.01")),
            kind="FEE",
            writedown=D("0.00"),
        ))
    return out


def _expense_line() -> Line:
    return Line(date(2026, 10, 5), "", "", "Court filing fee", "E112", None, None, None,
                D("85.00"), "EXPENSE", D("0.00"))


def _doc(layout: str = "STANDARD_DETAIL", *, expenses: bool = True, count: int = 87, **kw) -> InvoiceDoc:
    lines = _fee_lines(count)
    fees = sum((ln.amount for ln in lines), D("0.00"))
    expense_total = D("0.00")
    if expenses:
        lines.append(_expense_line())
        expense_total = D("85.00")
    values = dict(
        firm=FirmInfo("Hale & Whitcombe LLP", ["400 Harbor Street, Suite 1200", "Bayview, WM 99991"],
                      "(555) 555-0100", "billing@example.com", None),
        bill_to=Party("Harborline Marine Supply", "A. Pierce", ["12 Dock Road", "Bayview, WM 99992"]),
        invoice_number="INV-26-1187",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        matter_number="2026-0042-001",
        matter_title="Harborline v. Bayview Freight",
        claim_number=None,
        layout=layout,
        lines=lines,
        fees_total=fees,
        expenses_total=expense_total,
        adjustments_total=D("0.00"),
        total=fees + expense_total,
        split_note=None,
        trust=None,
        account=None,
        remittance_lines=["Make checks payable to Hale & Whitcombe LLP."],
        is_demo=False,
    )
    values.update(kw)
    return InvoiceDoc(**values)  # type: ignore[arg-type]


def _page_labels(data: bytes) -> list[tuple[int, int]]:
    return [(int(a), int(b)) for a, b in re.findall(rb"Page (\d+) of (\d+)", data)]


def test_money_and_hours_text() -> None:
    assert money_text(D("1234.5")) == "$1,234.50"
    assert money_text(D("-10")) == "-$10.00"
    assert hours_text(D("1.5")) == "1.50"
    assert hours_text(D("0.125")) == "0.13"
    assert hours_text(None) == ""


def test_standard_detail_multi_page() -> None:
    doc = _doc()
    data = render_invoice_pdf(doc, compress=False)
    assert data.startswith(b"%PDF")
    assert b"INV-26-1187" in data
    assert money_text(doc.total).encode() in data
    labels = _page_labels(data)
    total_pages = labels[0][1]
    assert total_pages >= 3
    assert set(labels) == {(n, total_pages) for n in range(1, total_pages + 1)}
    assert b"Hale & Whitcombe LLP" in data
    assert b"Demo data" not in data


def test_summary_layout() -> None:
    doc = _doc("SUMMARY_BY_TIMEKEEPER")
    data = render_invoice_pdf(doc, compress=False)
    assert data.startswith(b"%PDF")
    assert b"INV-26-1187" in data
    assert money_text(doc.total).encode() in data
    assert b"Summary by timekeeper" in data
    assert b"Professional services" not in data
    assert b"Court filing fee" in data
    assert b"Page 1 of 1" in data


def test_compressed_default_is_pdf() -> None:
    data = render_invoice_pdf(_doc(count=3))
    assert data.startswith(b"%PDF")


def test_empty_expenses_section_omitted() -> None:
    for layout in ("STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER"):
        data = render_invoice_pdf(_doc(layout, expenses=False, count=5), compress=False)
        assert b"(Expenses)" not in data
        assert b"Total expenses" not in data
    with_expenses = render_invoice_pdf(_doc(count=5), compress=False)
    assert b"(Expenses)" in with_expenses


def test_trust_and_account_blocks() -> None:
    doc = _doc(
        count=5,
        trust=TrustBlock(D("2500.00"), D("500.00"), D("2000.00")),
        account=AccountBlock(D("1200.00"), D("1200.00"), D("1234.50"),
                             {"Current": D("1234.50"), "31-60": D("0.00"), "61-90": D("0.00"),
                              "Over 90": D("0.00")}),
        split_note="This invoice is 80% of the total for this matter; the insured is billed 20%.",
        claim_number="CLM-558812",
    )
    data = render_invoice_pdf(doc, compress=False)
    assert b"Trust account" in data
    assert b"$2,500.00" in data
    assert b"$2,000.00" in data
    assert b"Account summary" in data
    assert b"Balance due" in data
    assert b"$1,234.50" in data
    assert b"Over 90" in data
    assert b"the insured is billed 20%." in data
    assert b"CLM-558812" in data


def test_writedown_courtesy_discount_and_demo_footer() -> None:
    doc = _doc(count=2)
    lines = list(doc.lines)
    lines[0] = replace(lines[0], writedown=D("25.00"))
    doc = replace(doc, lines=lines, adjustments_total=D("-25.00"), total=doc.total - D("25.00"),
                  is_demo=True)
    data = render_invoice_pdf(doc, compress=False)
    assert b"Courtesy discount" in data
    assert b"-$25.00" in data
    assert b"Demo data - fictional firm" in data


@pytest.mark.parametrize("layout", ["STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER"])
def test_remittance_printed(layout: str) -> None:
    data = render_invoice_pdf(_doc(layout, count=3), compress=False)
    assert b"Make checks payable" in data
