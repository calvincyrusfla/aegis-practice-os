"""Branding on the PDFs: letterhead, logo, colour and the 'Powered by Aegis' note. Fictional data only."""

from __future__ import annotations

import struct
import zlib
from datetime import date
from decimal import Decimal

from aegis.billing.pdf import FirmInfo, InvoiceDoc, Line, Party, render_invoice_pdf
from aegis.branding.documents import LOGO_MAX_WIDTH, DocumentBrand, logo_flowable
from aegis.intake.engagement import EngagementLetter, RateLine, render_engagement_letter
from aegis.settlements.pdf import ClosingLine, ClosingStatementDoc, render_closing_statement

D = Decimal
POWERED = b"Powered by Aegis"


def _png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + b"\x20\x40\x80" * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _brand(**over: object) -> DocumentBrand:
    values: dict[str, object] = {
        "firm_name": "Larkspur Legal Group",
        "address_lines": ("9 Orchard Way", "Bayview, WM 99994"),
        "phone": "(555) 555-0142",
        "email": "office@larkspur.example",
        "website": "www.larkspur.example",
        "primary_color": "#7A1F3D",
        "accent_color": "#C8A464",
        "logo_png": None,
        "show_powered_by": True,
    }
    values.update(over)
    return DocumentBrand(**values)  # type: ignore[arg-type]


def _invoice() -> InvoiceDoc:
    line = Line(date(2026, 10, 2), "EV", "Elena Vance", "Review draft letter", "L120", "A104",
                D("1.00"), D("350.00"), D("350.00"))
    return InvoiceDoc(
        firm=FirmInfo("Hale & Whitcombe LLP", ["400 Harbor Street, Suite 1200"], "(555) 555-0100",
                      "billing@example.com", None),
        bill_to=Party("Harborline Marine Supply", None, ["12 Dock Road"]),
        invoice_number="INV-26-1187",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        period_start=date(2026, 10, 1),
        period_end=date(2026, 10, 31),
        matter_number="2026-0042-001",
        matter_title="Harborline v. Bayview Freight",
        layout="STANDARD_DETAIL",
        lines=[line],
        fees_total=D("350.00"),
        expenses_total=D("0.00"),
        adjustments_total=D("0.00"),
        total=D("350.00"),
    )


def _letter() -> EngagementLetter:
    return EngagementLetter(
        firm_name="Hale & Whitcombe LLP",
        firm_address_lines=("400 Harbor Street, Suite 1200",),
        firm_phone="(555) 555-0100",
        letter_date=date(2026, 11, 16),
        client_name="Iris Calloway",
        client_address_lines=("18 Cooper Lane",),
        matter_title="Calloway lease dispute",
        practice_area="Civil litigation",
        attorney_name="Elena Vance",
        attorney_title="Partner",
        arrangement="HOURLY",
        hourly_rates=(RateLine("Elena Vance, Partner", D("350.00")),),
    )


def _statement() -> ClosingStatementDoc:
    return ClosingStatementDoc(
        firm_name="Hale & Whitcombe LLP",
        firm_address_lines=("400 Harbor Street, Suite 1200",),
        firm_phone="(555) 555-0100",
        statement_date=date(2026, 11, 16),
        client_name="Iris Calloway",
        matter_number="2026-0042-001",
        matter_title="Calloway lease dispute",
        gross_amount=D("10000.00"),
        lines=(
            ClosingLine("FEE", "Hale & Whitcombe LLP", "", D("3000.00")),
            ClosingLine("CLIENT_NET", "Iris Calloway", "", D("7000.00")),
        ),
        signer_name="Iris Calloway",
    )


def test_invoice_with_a_brand_shows_the_letterhead() -> None:
    data = render_invoice_pdf(_invoice(), compress=False, brand=_brand())
    assert data.startswith(b"%PDF")
    for phrase in (b"Larkspur Legal Group", b"www.larkspur.example", b"9 Orchard Way", POWERED):
        assert phrase in data


def test_invoice_without_powered_by_when_hidden() -> None:
    data = render_invoice_pdf(_invoice(), compress=False, brand=_brand(show_powered_by=False))
    assert b"Larkspur Legal Group" in data
    assert POWERED not in data


def test_invoice_default_brand_is_unchanged() -> None:
    data = render_invoice_pdf(_invoice(), compress=False)
    assert b"Hale & Whitcombe LLP" in data and b"billing@example.com" in data
    assert POWERED not in data
    assert b"Larkspur" not in data


def test_invoice_brand_without_letterhead_keeps_the_standard_lines() -> None:
    bare = _brand(firm_name="Hale & Whitcombe LLP", address_lines=(), phone=None, email=None, website=None)
    data = render_invoice_pdf(_invoice(), compress=False, brand=bare)
    assert b"billing@example.com" in data and b"400 Harbor Street" in data


def test_engagement_letter_with_a_brand() -> None:
    data = render_engagement_letter(_letter(), compress=False, brand=_brand())
    assert b"Larkspur Legal Group" in data and b"www.larkspur.example" in data
    assert POWERED in data
    assert b"555-0100" not in data
    hidden = render_engagement_letter(_letter(), compress=False, brand=_brand(show_powered_by=False))
    assert POWERED not in hidden


def test_engagement_letter_default_is_unchanged() -> None:
    data = render_engagement_letter(_letter(), compress=False)
    assert b"Hale & Whitcombe LLP" in data and b"555-0100" in data
    assert POWERED not in data


def test_closing_statement_with_a_brand() -> None:
    data = render_closing_statement(_statement(), compress=False, brand=_brand())
    assert b"Larkspur Legal Group" in data and b"www.larkspur.example" in data
    assert POWERED in data
    hidden = render_closing_statement(_statement(), compress=False, brand=_brand(show_powered_by=False))
    assert POWERED not in hidden
    assert POWERED not in render_closing_statement(_statement(), compress=False)


def test_logo_is_scaled_to_at_most_40_mm_and_keeps_its_aspect() -> None:
    flowable = logo_flowable(_brand(logo_png=_png(400, 100)))
    assert flowable is not None
    assert abs(flowable.drawWidth - LOGO_MAX_WIDTH) < 0.01
    assert abs(flowable.drawHeight - LOGO_MAX_WIDTH / 4) < 0.01


def test_no_logo_or_a_bad_logo_gives_none() -> None:
    assert logo_flowable(None) is None
    assert logo_flowable(_brand()) is None
    assert logo_flowable(_brand(logo_png=b"not an image")) is None


def test_documents_with_a_logo_render() -> None:
    brand = _brand(logo_png=_png(120, 60))
    assert render_invoice_pdf(_invoice(), compress=False, brand=brand).startswith(b"%PDF")
    assert render_engagement_letter(_letter(), compress=False, brand=brand).startswith(b"%PDF")
    assert render_closing_statement(_statement(), compress=False, brand=brand).startswith(b"%PDF")
