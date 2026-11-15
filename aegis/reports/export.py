"""CSV and PDF export of a ReportResult. Pure: no database access."""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from aegis.billing.pdf import FONT, FONT_BOLD, GREY, NAVY, RULE_LIGHT, _style
from aegis.reports.model import Column, ReportResult, date_text, format_cell, raw_cell

TOTALS_LABEL = "Totals"
EMPTY_TEXT = "No records match these filters."

_BODY = _style("reportBody")
_SMALL = _style("reportSmall", fontSize=7.5, leading=9.5, textColor=GREY)
_TITLE = _style("reportTitle", fontName=FONT_BOLD, fontSize=16, leading=20, textColor=NAVY)
_FIRM = _style("reportFirm", fontName=FONT_BOLD, fontSize=11, leading=14, textColor=NAVY)
_FILTERS = _style("reportFilters", fontSize=9, leading=12)


def _totals_cells(result: ReportResult, render: Any) -> list[Any]:
    totals = result.totals or {}
    cells: list[Any] = []
    for i, col in enumerate(result.columns):
        value = totals.get(col.key)
        if i == 0 and value is None:
            cells.append(TOTALS_LABEL)
        else:
            cells.append(render(col, value))
    return cells


def to_csv(result: ReportResult) -> str:
    """RFC 4180 CSV (CRLF line ends, minimal quoting) of labels, raw values and a final Totals row.

    Encode the returned text as UTF-8 when writing it out.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([c.label for c in result.columns])
    for row in result.rows:
        writer.writerow([raw_cell(c, row.get(c.key)) for c in result.columns])
    if result.totals is not None:
        writer.writerow(_totals_cells(result, raw_cell))
    return buf.getvalue()


def _generated_text(value: datetime) -> str:
    zone = value.tzname()
    text = f"{date_text(value)}, {value.strftime('%H:%M')}"
    return f"{text} {zone}" if zone else text


def _widths(columns: tuple[Column, ...], width: float) -> list[float]:
    weights = [3.0 if c.kind == "text" else 1.2 for c in columns]
    total = sum(weights)
    return [width * w / total for w in weights]


def _cell(col: Column, value: object) -> Any:
    text = format_cell(col, value)
    return Paragraph(escape(text), _BODY) if col.kind == "text" else text


def _table(result: ReportResult, width: float) -> Table:
    data: list[list[Any]] = [[c.label for c in result.columns]]
    for row in result.rows:
        data.append([_cell(c, row.get(c.key)) for c in result.columns])
    has_totals = result.totals is not None
    if has_totals:
        data.append(_totals_cells(result, format_cell))
    table = Table(data, colWidths=_widths(result.columns, width), repeatRows=1)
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
    for i, col in enumerate(result.columns):
        if col.align == "right":
            style.append(("ALIGN", (i, 0), (i, -1), "RIGHT"))
    if has_totals:
        style += [
            ("FONTNAME", (0, -1), (-1, -1), FONT_BOLD),
            ("TEXTCOLOR", (0, -1), (-1, -1), NAVY),
            ("LINEABOVE", (0, -1), (-1, -1), 1, NAVY),
        ]
    table.setStyle(TableStyle(style))
    return table


def _story(result: ReportResult, firm_name: str, width: float) -> list[Any]:
    story: list[Any] = [
        Paragraph(escape(firm_name), _FIRM),
        Paragraph(escape(result.title), _TITLE),
        Spacer(1, 4),
        Paragraph(escape(result.filters_text()), _FILTERS),
        Paragraph(escape(f"Generated {_generated_text(result.generated_at)}"), _SMALL),
        Spacer(1, 10),
    ]
    if result.rows or result.totals is not None:
        story.append(_table(result, width))
    else:
        story.append(Paragraph(EMPTY_TEXT, _BODY))
    if result.notes:
        story.append(Spacer(1, 8))
        story += [Paragraph(escape(n), _SMALL) for n in result.notes]
    return story


def _canvas_maker(result: ReportResult, firm_name: str) -> type[canvas.Canvas]:
    page_w, page_h = landscape(letter)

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
            left = 0.6 * inch
            right = page_w - 0.6 * inch
            self.saveState()
            self.setFont(FONT, 8)
            self.setFillColor(NAVY)
            self.drawString(left, page_h - 0.4 * inch, f"{firm_name}  |  {result.title}")
            self.setStrokeColor(NAVY)
            self.setLineWidth(0.6)
            self.line(left, page_h - 0.46 * inch, right, page_h - 0.46 * inch)
            self.line(left, 0.5 * inch, right, 0.5 * inch)
            self.setFillColor(GREY)
            self.drawRightString(right, 0.35 * inch, f"Page {self.getPageNumber()} of {total}")
            self.restoreState()

    return NumberedCanvas


def to_pdf(result: ReportResult, firm_name: str, *, compress: bool = True) -> bytes:
    """Landscape letter PDF: title, firm, filters, generated time, a table repeating its header
    row on every page, a bold totals row and 'Page 1 of 3' numbers."""
    page_w, _ = landscape(letter)
    margin = 0.6 * inch
    buf = io.BytesIO()
    template = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=margin,
        rightMargin=margin,
        topMargin=0.65 * inch,
        bottomMargin=0.7 * inch,
        title=result.title,
        author=firm_name,
        pageCompression=1 if compress else 0,
    )
    story = _story(result, firm_name, page_w - 2 * margin)
    template.build(story, canvasmaker=_canvas_maker(result, firm_name))
    return buf.getvalue()
