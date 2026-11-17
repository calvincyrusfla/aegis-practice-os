"""Closing statement PDF. Pure: takes a ClosingStatementDoc, returns PDF bytes. No database access.

Fonts and colours come from the invoice renderer so the documents look alike.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any

from reportlab.lib.pagesizes import letter as LETTER_SIZE
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from aegis.billing.pdf import (
    DEMO_FOOTER,
    FONT,
    FONT_BOLD,
    GREY,
    NAVY,
    RULE_LIGHT,
    _lines_block,
    _p,
    _style,
    money_text,
)
from aegis.branding.documents import (
    POWERED_BY,
    DocumentBrand,
    letterhead_lines,
    logo_flowable,
    primary_color,
    recolor,
)

DEMO_NOTE = "This statement is a sample in the demo edition. The firm and people in it are fictional."

_BODY = _style("csBody", fontSize=10, leading=14)
_BODY_RIGHT = _style("csBodyRight", fontSize=10, leading=14, alignment=2)
_BOLD = _style("csBold", fontName=FONT_BOLD, fontSize=10, leading=14)
_BOLD_RIGHT = _style("csBoldRight", fontName=FONT_BOLD, fontSize=10, leading=14, alignment=2)
_HEADING = _style("csHeading", fontName=FONT_BOLD, fontSize=11, leading=14, textColor=NAVY,
                  spaceBefore=10, spaceAfter=3)
_FIRM = _style("csFirm", fontName=FONT_BOLD, fontSize=15, leading=19, textColor=NAVY)
_SMALL = _style("csSmall", fontSize=9, leading=12, textColor=GREY)
_LABEL = _style("csLabel", fontName=FONT_BOLD, fontSize=9, leading=12, textColor=NAVY)

_KIND_LABEL = {
    "FEE": "Attorney's fee",
    "COST": "Cost",
    "LIEN": "Lien",
    "OTHER_PAYEE": "Other payee",
    "CLIENT_NET": "Net to client",
}


@dataclass(frozen=True)
class ClosingLine:
    kind: str
    payee: str
    description: str
    amount: Decimal


@dataclass(frozen=True)
class ClosingStatementDoc:
    firm_name: str
    firm_address_lines: tuple[str, ...]
    firm_phone: str
    statement_date: date
    client_name: str
    matter_number: str
    matter_title: str
    gross_amount: Decimal
    lines: tuple[ClosingLine, ...]
    signer_name: str
    demo: bool = False


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _table(doc: ClosingStatementDoc) -> Table:
    rows: list[list[Any]] = [
        [_p("Item", _LABEL), _p("Payee", _LABEL), _p("Amount", _style("csLabelR", fontName=FONT_BOLD,
                                                                       fontSize=9, leading=12,
                                                                       textColor=NAVY, alignment=2))],
        [_p("Gross settlement", _BOLD), _p("", _BODY), _p(money_text(doc.gross_amount), _BOLD_RIGHT)],
    ]
    last = len(doc.lines) - 1
    for index, line in enumerate(doc.lines):
        bold = line.kind == "CLIENT_NET" or index == last
        text_style = _BOLD if bold else _BODY
        amount_style = _BOLD_RIGHT if bold else _BODY_RIGHT
        label = _esc(line.description) if line.description else _KIND_LABEL.get(line.kind, line.kind)
        rows.append(
            [
                Paragraph(f"{_KIND_LABEL.get(line.kind, line.kind)}: {label}"
                          if line.description else label, text_style),
                Paragraph(_esc(line.payee), text_style),
                _p(money_text(line.amount), amount_style),
            ]
        )
    table = Table(rows, colWidths=[3.2 * inch, 2.2 * inch, 1.4 * inch], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY),
                ("LINEBELOW", (0, 1), (-1, -2), 0.3, RULE_LIGHT),
                ("LINEABOVE", (0, -1), (-1, -1), 0.8, NAVY),
            ]
        )
    )
    return table


def _signature_table(doc: ClosingStatementDoc) -> Table:
    left = [
        _p("Client", _LABEL), Spacer(1, 30),
        _p("______________________________", _BODY),
        _p(doc.signer_name, _BODY),
        _p("Date: ____________________", _BODY),
    ]
    right = [
        _p("For the firm", _LABEL), Spacer(1, 30),
        _p("______________________________", _BODY),
        _p(doc.firm_name, _BODY),
        _p("Date: ____________________", _BODY),
    ]
    table = Table([[left, right]], colWidths=[3.4 * inch, 3.4 * inch])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return table


def _story(doc: ClosingStatementDoc) -> list[Any]:
    story: list[Any] = [
        _p(_esc(doc.firm_name), _FIRM),
        _lines_block([_esc(x) for x in (*doc.firm_address_lines, doc.firm_phone)], _SMALL),
        Spacer(1, 14),
        _p(doc.statement_date.strftime("%B %d, %Y").replace(" 0", " "), _BODY),
        Spacer(1, 10),
        Paragraph(f"<b>Closing statement - {_esc(doc.matter_title)}</b>", _BODY),
        _p(f"Client: {_esc(doc.client_name)}. Matter {_esc(doc.matter_number)}.", _BODY),
        Spacer(1, 8),
        _p("This statement shows how the settlement of your matter will be paid out. Please read it "
           "carefully. Money is paid out of the firm's trust account only after you sign.", _BODY),
        _p("Settlement and payments", _HEADING),
        _table(doc),
        Spacer(1, 14),
        _p("By signing, I confirm that I have read this statement and agree to the payments listed above.",
           _BODY),
        Spacer(1, 14),
        KeepTogether([_signature_table(doc)]),
    ]
    if doc.demo:
        story += [Spacer(1, 16), _p(DEMO_NOTE, _SMALL)]
    return story


def _decorate(doc: ClosingStatementDoc, brand: DocumentBrand | None = None) -> Any:
    ink: Any = NAVY if brand is None else primary_color(brand)

    def draw(canv: Any, _doc: Any) -> None:
        page_w, _ = LETTER_SIZE
        left = 0.9 * inch
        right = page_w - 0.9 * inch
        canv.saveState()
        canv.setStrokeColor(ink)
        canv.setLineWidth(0.6)
        canv.line(left, 0.7 * inch, right, 0.7 * inch)
        canv.setFont(FONT, 8)
        canv.setFillColor(GREY)
        canv.drawString(left, 0.52 * inch, DEMO_FOOTER if doc.demo else doc.firm_name)
        canv.drawRightString(right, 0.52 * inch, f"Page {canv.getPageNumber()}")
        if brand is not None and brand.show_powered_by:
            canv.setFont(FONT, 7)
            canv.drawCentredString(page_w / 2, 0.36 * inch, POWERED_BY)
        canv.restoreState()

    return draw


def render_closing_statement(
    doc: ClosingStatementDoc, *, compress: bool = True, brand: DocumentBrand | None = None
) -> bytes:
    """Render the closing statement to PDF bytes. Pass compress=False for readable streams (tests)."""
    if brand is not None:
        lines = letterhead_lines(brand)
        doc = replace(
            doc,
            firm_name=brand.firm_name or doc.firm_name,
            firm_address_lines=tuple(lines) if any(lines) else doc.firm_address_lines,
            firm_phone="" if any(lines) else doc.firm_phone,
        )
    margin = 0.9 * inch
    buf = io.BytesIO()
    template = SimpleDocTemplate(
        buf,
        pagesize=LETTER_SIZE,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=0.8 * inch,
        bottomMargin=0.95 * inch,
        title=f"Closing statement - {doc.matter_title}",
        author=doc.firm_name,
        pageCompression=1 if compress else 0,
    )
    draw = _decorate(doc, brand)
    story = _story(doc)
    if brand is not None:
        story = recolor(recolor(story, _HEADING, brand), _FIRM, brand)
        logo = logo_flowable(brand)
        if logo is not None:
            story.insert(0, logo)
    template.build(story, onFirstPage=draw, onLaterPages=draw)
    return buf.getvalue()
