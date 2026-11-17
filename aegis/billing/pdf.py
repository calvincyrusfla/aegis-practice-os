"""Invoice PDF renderer. Pure: takes an InvoiceDoc, returns PDF bytes. No database access.

Money and hours are printed from the Decimals given; no float is ever used.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from aegis.branding.documents import (
    POWERED_BY,
    DocumentBrand,
    letterhead_lines,
    logo_flowable,
    primary_color,
    tinted,
)
from aegis.core.money import format_usd

Layout = Literal["STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER"]
LineKind = Literal["FEE", "EXPENSE", "FLAT", "ADJUSTMENT"]

NAVY = colors.HexColor("#0F1E36")
GREY = colors.HexColor("#5B6577")
RULE_LIGHT = colors.HexColor("#C9CFD9")
HOURS_QUANTUM = Decimal("0.01")
DEMO_FOOTER = "Demo data - fictional firm"
FONT = "Helvetica"
FONT_BOLD = "Helvetica-Bold"


@dataclass(frozen=True)
class FirmInfo:
    name: str
    address_lines: list[str]
    phone: str
    email: str
    tax_note: str | None = None


@dataclass(frozen=True)
class Party:
    name: str
    attention: str | None
    address_lines: list[str]


@dataclass(frozen=True)
class Line:
    line_date: date | str
    timekeeper_initials: str
    timekeeper_name: str
    description: str
    task_code: str | None
    activity_code: str | None
    hours: Decimal | None
    rate: Decimal | None
    amount: Decimal
    kind: LineKind = "FEE"
    writedown: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class TrustBlock:
    opening: Decimal
    applied: Decimal
    closing: Decimal


@dataclass(frozen=True)
class AccountBlock:
    previous_balance: Decimal
    payments: Decimal
    balance_due: Decimal
    aging: dict[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class InvoiceDoc:
    firm: FirmInfo
    bill_to: Party
    invoice_number: str
    invoice_date: date | str
    due_date: date | str
    period_start: date | str
    period_end: date | str
    matter_number: str
    matter_title: str
    layout: Layout
    lines: list[Line]
    fees_total: Decimal
    expenses_total: Decimal
    adjustments_total: Decimal
    total: Decimal
    claim_number: str | None = None
    split_note: str | None = None
    trust: TrustBlock | None = None
    account: AccountBlock | None = None
    remittance_lines: list[str] = field(default_factory=list)
    is_demo: bool = False


def money_text(amount: Decimal | int | str) -> str:
    """'$1,234.50'; negatives '-$1,234.50'."""
    return format_usd(amount)


def hours_text(hours: Decimal | None) -> str:
    """Hours with two decimals, '1.50'. Empty for None."""
    if hours is None:
        return ""
    return f"{hours.quantize(HOURS_QUANTUM, rounding=ROUND_HALF_UP):f}"


def _date_text(value: date | str) -> str:
    if isinstance(value, str):
        return value
    return value.strftime("%m/%d/%Y")


def _style(name: str, **kw: Any) -> ParagraphStyle:
    base: dict[str, Any] = {"fontName": FONT, "fontSize": 8, "leading": 10, "textColor": colors.black}
    base.update(kw)
    return ParagraphStyle(name, **base)


_BODY = _style("body")
_BODY_RIGHT = _style("bodyRight", alignment=TA_RIGHT)
_SMALL = _style("small", fontSize=7.5, leading=9.5, textColor=GREY)
_HEADING = _style("heading", fontName=FONT_BOLD, fontSize=10, leading=13, textColor=NAVY, spaceBefore=10)
_TITLE = _style("title", fontName=FONT_BOLD, fontSize=16, leading=20, textColor=NAVY)
_FIRM = _style("firm", fontName=FONT_BOLD, fontSize=13, leading=16, textColor=NAVY)
_LABEL = _style("label", fontName=FONT_BOLD, fontSize=8, leading=10, textColor=NAVY)


def _p(text: str, style: ParagraphStyle = _BODY) -> Paragraph:
    return Paragraph(escape(text), style)


def _lines_block(lines: list[str], style: ParagraphStyle = _BODY) -> Paragraph:
    return Paragraph("<br/>".join(escape(x) for x in lines if x), style)


def _header_blocks(doc: InvoiceDoc, width: float, brand: DocumentBrand | None = None) -> list[Any]:
    firm = doc.firm
    ink: Any = NAVY if brand is None else primary_color(brand)
    firm_name = firm.name
    firm_lines = [*firm.address_lines, f"{firm.phone}  |  {firm.email}"]
    if brand is not None:
        firm_name = brand.firm_name or firm.name
        if any(letterhead_lines(brand)):  # a firm with no letterhead set keeps the standard lines
            firm_lines = letterhead_lines(brand)
    if firm.tax_note:
        firm_lines.append(firm.tax_note)
    firm_style = _FIRM if brand is None else tinted(_FIRM, brand)
    left: list[Any] = []
    logo = logo_flowable(brand)
    if logo is not None:
        left.append(logo)
    left += [_p(firm_name, firm_style), _lines_block(firm_lines, _SMALL)]
    right = [_p("INVOICE", _style("invTitle", fontName=FONT_BOLD, fontSize=16, leading=20,
                                  textColor=ink, alignment=TA_RIGHT))]
    top = Table([[left, right]], colWidths=[width * 0.6, width * 0.4])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                             ("LINEBELOW", (0, 0), (-1, 0), 1.2, ink),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))

    bill = doc.bill_to
    bill_lines = [bill.name]
    if bill.attention:
        bill_lines.append(f"Attn: {bill.attention}")
    bill_lines.extend(bill.address_lines)
    meta_rows = [
        [_p("Invoice number", _LABEL), _p(doc.invoice_number)],
        [_p("Invoice date", _LABEL), _p(_date_text(doc.invoice_date))],
        [_p("Due date", _LABEL), _p(_date_text(doc.due_date))],
        [_p("Period", _LABEL), _p(f"{_date_text(doc.period_start)} to {_date_text(doc.period_end)}")],
        [_p("Matter", _LABEL), _p(f"{doc.matter_number} - {doc.matter_title}")],
    ]
    if doc.claim_number:
        meta_rows.append([_p("Claim number", _LABEL), _p(doc.claim_number)])
    meta = Table(meta_rows, colWidths=[78, width * 0.5 - 78])
    meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("TOPPADDING", (0, 0), (-1, -1), 1),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
    info = Table([[[_p("Bill to", _LABEL), _lines_block(bill_lines)], meta]],
                 colWidths=[width * 0.5, width * 0.5])
    info.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return [top, Spacer(1, 10), info]


def _data_table(rows: list[list[Any]], widths: list[float], right_cols: list[int]) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1)
    style: list[tuple[Any, ...]] = [
        ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
        ("LINEBELOW", (0, 0), (-1, 0), 1, NAVY),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, RULE_LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    for col in right_cols:
        style.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    table.setStyle(TableStyle(style))
    return table


def _task_text(line: Line) -> str:
    return " ".join(x for x in (line.task_code, line.activity_code) if x)


def _fees_table(fee_lines: list[Line], width: float) -> Table:
    rows: list[list[Any]] = [["Date", "TK", "Description", "Task", "Hours", "Rate", "Amount"]]
    for ln in sorted(fee_lines, key=lambda x: x.line_date):
        rows.append([
            _date_text(ln.line_date),
            ln.timekeeper_initials,
            _p(ln.description),
            _task_text(ln),
            hours_text(ln.hours),
            money_text(ln.rate) if ln.rate is not None else "",
            money_text(ln.amount),
        ])
    widths = [52.0, 28.0, width - 52 - 28 - 56 - 40 - 52 - 66, 56.0, 40.0, 52.0, 66.0]
    return _data_table(rows, widths, [4, 5, 6])


def _expenses_table(expense_lines: list[Line], width: float) -> Table:
    rows: list[list[Any]] = [["Date", "Description", "Code", "Amount"]]
    for ln in sorted(expense_lines, key=lambda x: x.line_date):
        rows.append([_date_text(ln.line_date), _p(ln.description), _task_text(ln), money_text(ln.amount)])
    widths = [56.0, width - 56 - 60 - 90, 60.0, 90.0]
    return _data_table(rows, widths, [3])


def _timekeeper_table(fee_lines: list[Line], width: float) -> Table:
    groups: dict[tuple[str, Decimal | None], list[Decimal]] = {}
    order: list[tuple[str, Decimal | None]] = []
    for ln in fee_lines:
        key = (ln.timekeeper_name, ln.rate)
        if key not in groups:
            groups[key] = [Decimal(0), Decimal(0)]
            order.append(key)
        if ln.hours is not None:
            groups[key][0] += ln.hours
        groups[key][1] += ln.amount
    rows: list[list[Any]] = [["Timekeeper", "Hours", "Rate", "Amount"]]
    for key in sorted(order, key=lambda k: k[0]):
        name, rate = key
        hours, amount = groups[key]
        rows.append([name, hours_text(hours), money_text(rate) if rate is not None else "",
                     money_text(amount)])
    widths = [width - 70 - 80 - 90, 70.0, 80.0, 90.0]
    return _data_table(rows, widths, [1, 2, 3])


def _adjustments_table(doc: InvoiceDoc, width: float) -> Table | None:
    rows: list[list[Any]] = [["Date", "Description", "Amount"]]
    for ln in sorted(doc.lines, key=lambda x: x.line_date):
        if ln.kind == "ADJUSTMENT":
            rows.append([_date_text(ln.line_date), _p(ln.description), money_text(ln.amount)])
    for ln in sorted(doc.lines, key=lambda x: x.line_date):
        if ln.writedown != 0:
            label = f"Courtesy discount - {ln.description}"
            rows.append([_date_text(ln.line_date), _p(label), money_text(-abs(ln.writedown))])
    if len(rows) == 1:
        return None
    return _data_table(rows, [56.0, width - 56 - 90, 90.0], [2])


def _box(rows: list[list[Any]], width: float, bold_last: bool = True) -> Table:
    table = Table(rows, colWidths=[width * 0.6, width * 0.4], hAlign="RIGHT")
    style: list[tuple[Any, ...]] = [
        ("FONTNAME", (0, 0), (-1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("BOX", (0, 0), (-1, -1), 1, NAVY),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if bold_last:
        style += [("FONTNAME", (0, -1), (-1, -1), FONT_BOLD),
                  ("LINEABOVE", (0, -1), (-1, -1), 1, NAVY),
                  ("TEXTCOLOR", (0, -1), (-1, -1), NAVY)]
    table.setStyle(TableStyle(style))
    return table


def _totals_box(doc: InvoiceDoc, has_expenses: bool) -> Table:
    rows: list[list[Any]] = [["Total fees", money_text(doc.fees_total)]]
    if has_expenses:
        rows.append(["Total expenses", money_text(doc.expenses_total)])
    if doc.adjustments_total != 0:
        rows.append(["Adjustments", money_text(doc.adjustments_total)])
    rows.append(["Total this invoice", money_text(doc.total)])
    return _box(rows, 240)


def _trust_box(trust: TrustBlock, heading: ParagraphStyle = _HEADING) -> list[Any]:
    rows: list[list[Any]] = [
        ["Opening trust balance", money_text(trust.opening)],
        ["Applied to this invoice", money_text(trust.applied)],
        ["Closing trust balance", money_text(trust.closing)],
    ]
    return [Spacer(1, 8), _p("Trust account", heading), _box(rows, 240)]


def _account_blocks(
    account: AccountBlock, width: float, heading: ParagraphStyle = _HEADING
) -> list[Any]:
    rows: list[list[Any]] = [
        ["Previous balance", money_text(account.previous_balance)],
        ["Payments received", money_text(account.payments)],
        ["Balance due", money_text(account.balance_due)],
    ]
    out: list[Any] = [Spacer(1, 8), _p("Account summary", heading), _box(rows, 240)]
    if account.aging:
        head = list(account.aging.keys())
        aging = Table([head, [money_text(account.aging[k]) for k in head]],
                      colWidths=[width / len(head)] * len(head))
        aging.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
            ("FONTNAME", (0, 1), (-1, 1), FONT),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
            ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
            ("LINEBELOW", (0, 0), (-1, 0), 1, NAVY),
        ]))
        out += [Spacer(1, 6), _p("Aging", _LABEL), aging]
    return out


def _story(doc: InvoiceDoc, width: float, brand: DocumentBrand | None = None) -> list[Any]:
    story: list[Any] = _header_blocks(doc, width, brand)
    heading = _HEADING if brand is None else tinted(_HEADING, brand)
    fee_lines = [ln for ln in doc.lines if ln.kind in ("FEE", "FLAT")]
    expense_lines = [ln for ln in doc.lines if ln.kind == "EXPENSE"]

    if doc.layout == "STANDARD_DETAIL":
        if fee_lines:
            story += [_p("Professional services", heading), _fees_table(fee_lines, width)]
        if expense_lines:
            story += [_p("Expenses", heading), _expenses_table(expense_lines, width)]
        if fee_lines:
            story += [_p("Summary by timekeeper", heading), _timekeeper_table(fee_lines, width)]
    else:
        if fee_lines:
            story += [_p("Summary by timekeeper", heading), _timekeeper_table(fee_lines, width)]
        if expense_lines:
            story += [_p("Expenses", heading), _expenses_table(expense_lines, width)]

    adjustments = _adjustments_table(doc, width)
    if adjustments is not None:
        story += [_p("Adjustments", heading), adjustments]

    totals: list[Any] = [Spacer(1, 10), _totals_box(doc, bool(expense_lines) or doc.expenses_total != 0)]
    if doc.split_note:
        totals += [Spacer(1, 6), _p(doc.split_note)]
    groups: list[list[Any]] = [totals]
    if doc.trust is not None:
        groups.append(list(_trust_box(doc.trust, heading)))
    if doc.account is not None:
        groups.append(list(_account_blocks(doc.account, width, heading)))
    if doc.remittance_lines:
        # Keep the remittance on the same page as the block before it.
        groups[-1] = groups[-1] + [Spacer(1, 8), _p("Remittance", heading),
                                   _lines_block(doc.remittance_lines)]
    story += [KeepTogether(g) for g in groups]
    return story


def _canvas_maker(doc: InvoiceDoc, brand: DocumentBrand | None = None) -> type[canvas.Canvas]:
    ink: Any = NAVY if brand is None else primary_color(brand)
    running_name = doc.firm.name if brand is None else (brand.firm_name or doc.firm.name)

    class NumberedCanvas(canvas.Canvas):  # type: ignore[misc]  # reportlab is untyped
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._saved_pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 - reportlab API
            self._saved_pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._saved_pages)
            for state in self._saved_pages:
                self.__dict__.update(state)
                self._decorate(total)
                super().showPage()
            super().save()

        def _decorate(self, total: int) -> None:
            page_w, page_h = letter
            left = 0.75 * inch
            right = page_w - 0.75 * inch
            self.saveState()
            self.setFont(FONT, 8)
            self.setFillColor(ink)
            self.drawString(left, page_h - 0.5 * inch, f"{running_name}  |  Invoice {doc.invoice_number}")
            self.setStrokeColor(ink)
            self.setLineWidth(0.6)
            self.line(left, page_h - 0.56 * inch, right, page_h - 0.56 * inch)
            self.line(left, 0.6 * inch, right, 0.6 * inch)
            self.setFillColor(GREY)
            self.drawRightString(right, 0.45 * inch, f"Page {self.getPageNumber()} of {total}")
            if doc.is_demo:
                self.setFont(FONT, 7)
                self.drawString(left, 0.45 * inch, DEMO_FOOTER)
            if brand is not None and brand.show_powered_by:
                self.setFont(FONT, 7)
                self.drawCentredString(page_w / 2, 0.3 * inch, POWERED_BY)
            self.restoreState()

    return NumberedCanvas


def render_invoice_pdf(
    doc: InvoiceDoc, *, compress: bool = True, brand: DocumentBrand | None = None
) -> bytes:
    """Render the invoice to PDF bytes. Pass compress=False to get readable page streams (tests)."""
    page_w, _ = letter
    margin = 0.75 * inch
    width = page_w - 2 * margin
    buf = io.BytesIO()
    template = SimpleDocTemplate(
        buf,
        pagesize=letter,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title=f"Invoice {doc.invoice_number}",
        author=doc.firm.name,
        pageCompression=1 if compress else 0,
    )
    template.build(_story(doc, width, brand), canvasmaker=_canvas_maker(doc, brand))
    return buf.getvalue()
