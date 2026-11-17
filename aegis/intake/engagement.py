"""Engagement letter PDF. Pure: takes an EngagementLetter, returns PDF bytes. No database access.

Money, percent and hours are printed from the Decimals given; no float is ever used.
Fonts and colours come from the invoice renderer so both documents look alike.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from reportlab.lib.pagesizes import letter as LETTER_SIZE
from reportlab.lib.units import inch
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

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
    hours_text,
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

Arrangement = Literal["HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID"]

DEMO_NOTE = "This letter is a sample in the demo edition. The firm and people in it are fictional."

_BODY = _style("engBody", fontSize=10, leading=14)
_HEADING = _style("engHeading", fontName=FONT_BOLD, fontSize=11, leading=14, textColor=NAVY,
                  spaceBefore=10, spaceAfter=3)
_FIRM = _style("engFirm", fontName=FONT_BOLD, fontSize=15, leading=19, textColor=NAVY)
_SMALL = _style("engSmall", fontSize=9, leading=12, textColor=GREY)
_LABEL = _style("engLabel", fontName=FONT_BOLD, fontSize=9, leading=12, textColor=NAVY)


@dataclass(frozen=True)
class RateLine:
    """One hourly rate: who or which role, and the rate."""

    title: str
    rate: Decimal


@dataclass(frozen=True)
class Milestone:
    """One flat-fee milestone: what it is and the part of the fee due at that point."""

    description: str
    amount: Decimal


@dataclass(frozen=True)
class EngagementLetter:
    firm_name: str
    firm_address_lines: tuple[str, ...]
    firm_phone: str
    letter_date: date
    client_name: str
    client_address_lines: tuple[str, ...]
    matter_title: str
    practice_area: str
    attorney_name: str
    attorney_title: str
    arrangement: Arrangement
    scope: str = ""
    hourly_rates: tuple[RateLine, ...] = ()
    flat_fee_amount: Decimal | None = None
    milestones: tuple[Milestone, ...] = ()
    contingency_percent: Decimal | None = None
    costs_advanced_by_firm: bool = True
    hybrid_monthly_amount: Decimal | None = None
    hybrid_included_hours: Decimal | None = None
    hybrid_overage_rate: Decimal | None = None
    retainer_amount: Decimal | None = None
    payment_terms_days: int = 30
    demo: bool = False
    # The person who signs for the client (an organization's contact); None means the client itself.
    signer_name: str | None = None


def _addressee(letter_: EngagementLetter) -> str:
    return letter_.signer_name or letter_.client_name


def _signer_line(letter_: EngagementLetter) -> str:
    signer = letter_.signer_name
    if not signer or signer == letter_.client_name:
        return letter_.client_name
    return f"{signer}, for {letter_.client_name}"


def _percent_text(value: Decimal) -> str:
    text = f"{value:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text}%"


def _need(value: Any, name: str, arrangement: str) -> Any:
    if value is None:
        raise ValueError(f"{name} is required for a {arrangement} engagement letter")
    return value


def _hourly_blocks(letter_: EngagementLetter) -> list[Any]:
    if not letter_.hourly_rates:
        raise ValueError("hourly_rates is required for a HOURLY engagement letter")
    rows: list[list[Any]] = [[_p("Timekeeper", _LABEL), _p("Hourly rate", _LABEL)]]
    for r in letter_.hourly_rates:
        rows.append([_p(r.title, _BODY), _p(money_text(r.rate), _BODY)])
    table = Table(rows, colWidths=[3.6 * inch, 1.6 * inch], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, NAVY),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, RULE_LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return [
        _p("We will bill you for our time at the hourly rates below. Time is recorded in tenths of an "
           "hour, and you will see each entry on your invoice.", _BODY),
        Spacer(1, 4),
        table,
    ]


def _flat_blocks(letter_: EngagementLetter) -> list[Any]:
    fee: Decimal = _need(letter_.flat_fee_amount, "flat_fee_amount", "FLAT_FEE")
    out: list[Any] = [
        _p(f"We will handle this matter for a flat fee of {money_text(fee)}. The fee covers the work "
           "described in the scope above, no matter how many hours it takes us.", _BODY),
    ]
    if letter_.milestones:
        rows: list[list[Any]] = [[_p("Milestone", _LABEL), _p("Amount due", _LABEL)]]
        for m in letter_.milestones:
            rows.append([_p(m.description, _BODY), _p(money_text(m.amount), _BODY)])
        table = Table(rows, colWidths=[3.6 * inch, 1.6 * inch], hAlign="LEFT")
        table.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, NAVY),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, RULE_LIGHT),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        out += [Spacer(1, 4), _p("The fee is due in stages, as we reach each milestone:", _BODY),
                Spacer(1, 2), table]
    else:
        out.append(_p("The fee is due when you receive our invoice.", _BODY))
    out.append(_p("Court costs and other expenses are not part of the flat fee unless we agree otherwise "
                  "in writing.", _BODY))
    return out


def _contingency_blocks(letter_: EngagementLetter) -> list[Any]:
    pct: Decimal = _need(letter_.contingency_percent, "contingency_percent", "CONTINGENCY")
    if letter_.costs_advanced_by_firm:
        costs = ("We will advance the costs of the case, such as filing fees, experts and records. We "
                 "repay ourselves for those costs out of any recovery. If there is no recovery, you do "
                 "not owe us for the costs we advanced.")
    else:
        costs = ("You are responsible for the costs of the case, such as filing fees, experts and "
                 "records. We will send you an invoice for them as they come up.")
    return [
        _p(f"Our fee is {_percent_text(pct)} of the gross amount we recover for you, whether by "
           "settlement or judgment. If there is no recovery, you owe no fee.", _BODY),
        Spacer(1, 4),
        _p(costs, _BODY),
    ]


def _hybrid_blocks(letter_: EngagementLetter) -> list[Any]:
    monthly: Decimal = _need(letter_.hybrid_monthly_amount, "hybrid_monthly_amount", "HYBRID")
    hours: Decimal = _need(letter_.hybrid_included_hours, "hybrid_included_hours", "HYBRID")
    out: list[Any] = [
        _p(f"You will pay a fixed amount of {money_text(monthly)} each month. That amount includes up to "
           f"{hours_text(hours)} hours of our time each month.", _BODY),
        Spacer(1, 4),
    ]
    overage = letter_.hybrid_overage_rate
    if overage is not None:
        out.append(_p(f"Time beyond the included hours is billed at {money_text(overage)} per hour.", _BODY))
    else:
        out.append(_p("If we expect to go beyond the included hours, we will talk with you first and agree "
                      "on the rate in writing.", _BODY))
    return out


def _fee_blocks(letter_: EngagementLetter) -> list[Any]:
    if letter_.arrangement == "HOURLY":
        return _hourly_blocks(letter_)
    if letter_.arrangement == "FLAT_FEE":
        return _flat_blocks(letter_)
    if letter_.arrangement == "CONTINGENCY":
        return _contingency_blocks(letter_)
    if letter_.arrangement == "HYBRID":
        return _hybrid_blocks(letter_)
    raise ValueError(f"Unknown fee arrangement: {letter_.arrangement!r}")


def _retainer_blocks(letter_: EngagementLetter) -> list[Any]:
    amount = letter_.retainer_amount
    if amount is None or amount <= 0:
        return []
    return [
        _p("Retainer and trust account", _HEADING),
        _p(f"We ask for a retainer of {money_text(amount)} before we begin. We hold it in the firm's "
           "client trust account, separate from the firm's own money. It stays your money until we earn "
           "it. When we send an invoice, we may apply the retainer to it, and we will show that on the "
           "invoice. Any part we have not used when the matter ends is refunded to you.", _BODY),
    ]


def _signature_table(letter_: EngagementLetter) -> Table:
    left = [
        _p("Client", _LABEL), Spacer(1, 30),
        _p("______________________________", _BODY),
        _p(_signer_line(letter_), _BODY),
        _p("Date: ____________________", _BODY),
    ]
    right = [
        _p("For the firm", _LABEL), Spacer(1, 30),
        _p("______________________________", _BODY),
        _p(f"{letter_.attorney_name}, {letter_.attorney_title}", _BODY),
        _p("Date: ____________________", _BODY),
    ]
    table = Table([[left, right]], colWidths=[3.4 * inch, 3.4 * inch])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return table


def _story(letter_: EngagementLetter) -> list[Any]:
    story: list[Any] = [
        _p(letter_.firm_name, _FIRM),
        _lines_block([*letter_.firm_address_lines, letter_.firm_phone], _SMALL),
        Spacer(1, 14),
        _p(letter_.letter_date.strftime("%B %d, %Y").replace(" 0", " "), _BODY),
        Spacer(1, 10),
        _lines_block([letter_.client_name, *letter_.client_address_lines], _BODY),
        Spacer(1, 10),
        Paragraph(f"<b>Re: Engagement letter - {_esc(letter_.matter_title)}</b>", _BODY),
        Spacer(1, 8),
        _p(f"Dear {_addressee(letter_)},", _BODY),
        Spacer(1, 6),
        _p(f"Thank you for choosing {letter_.firm_name} to help you. This letter explains what we will do, "
           "how we will charge for it, and how we will work together. Please read it carefully, and call "
           "us with any questions.", _BODY),
        _p("Scope of the matter", _HEADING),
        _p(f"You have asked us to represent you in the following matter: {letter_.matter_title} "
           f"(practice area: {letter_.practice_area}). "
           f"{letter_.attorney_name}, {letter_.attorney_title}, will be responsible for your matter and "
           "may be helped by other lawyers and staff at the firm.", _BODY),
    ]
    if letter_.scope.strip():
        story += [Spacer(1, 4), _p(letter_.scope.strip(), _BODY)]
    story += [
        Spacer(1, 4),
        _p("Our work is limited to this matter. If you would like us to help with anything else, such as "
           "an appeal, we will agree on that in writing first.", _BODY),
        _p("Fee arrangement", _HEADING),
        *_fee_blocks(letter_),
        *_retainer_blocks(letter_),
        _p("Billing and payment", _HEADING),
        _p("We will send you an invoice each month, or when the matter ends. Payment is due within "
           f"{letter_.payment_terms_days} days of the invoice date. If you have a question about an "
           "invoice, please tell us right away and we will go through it with you.", _BODY),
        _p("Ending our work together", _HEADING),
        _p("You may end our representation at any time by telling us in writing. We may end it for good "
           "reason, such as non-payment or a conflict of interest, and we will give you reasonable "
           "notice and take steps to protect your interests. You will owe us for work done and costs "
           "incurred up to that date, and we will return your file on request.", _BODY),
        PageBreak(),
        _p("Acceptance", _HEADING),
        _p("If these terms are acceptable, please sign and date below and return a copy to us. Our "
           "representation begins when we receive your signed copy"
           + (" and the retainer." if _has_retainer(letter_) else "."), _BODY),
        Spacer(1, 8),
        _p("Sincerely,", _BODY),
        Spacer(1, 4),
        _p(letter_.firm_name, _BODY),
        Spacer(1, 14),
        KeepTogether([_signature_table(letter_)]),
    ]
    if letter_.demo:
        story += [Spacer(1, 16), _p(DEMO_NOTE, _SMALL)]
    return story


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _has_retainer(letter_: EngagementLetter) -> bool:
    return letter_.retainer_amount is not None and letter_.retainer_amount > 0


def _decorate(letter_: EngagementLetter, brand: DocumentBrand | None = None) -> Any:
    ink: Any = NAVY if brand is None else primary_color(brand)

    def draw(canv: Any, doc: Any) -> None:
        page_w, _ = LETTER_SIZE
        left = 0.9 * inch
        right = page_w - 0.9 * inch
        canv.saveState()
        canv.setStrokeColor(ink)
        canv.setLineWidth(0.6)
        canv.line(left, 0.7 * inch, right, 0.7 * inch)
        canv.setFont(FONT, 8)
        canv.setFillColor(GREY)
        canv.drawString(left, 0.52 * inch, DEMO_FOOTER if letter_.demo else letter_.firm_name)
        canv.drawRightString(right, 0.52 * inch, f"Page {canv.getPageNumber()}")
        if brand is not None and brand.show_powered_by:
            canv.setFont(FONT, 7)
            canv.drawCentredString(page_w / 2, 0.36 * inch, POWERED_BY)
        canv.restoreState()

    return draw


def render_engagement_letter(
    letter: EngagementLetter, *, compress: bool = True, brand: DocumentBrand | None = None
) -> bytes:
    """Render the engagement letter to PDF bytes. Pass compress=False for readable streams (tests)."""
    if brand is not None:
        lines = letterhead_lines(brand)
        letter = replace(
            letter,
            firm_name=brand.firm_name or letter.firm_name,
            firm_address_lines=tuple(lines) if any(lines) else letter.firm_address_lines,
            firm_phone="" if any(lines) else letter.firm_phone,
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
        title=f"Engagement letter - {letter.matter_title}",
        author=letter.firm_name,
        pageCompression=1 if compress else 0,
    )
    draw = _decorate(letter, brand)
    story = _story(letter)
    if brand is not None:
        story = recolor(recolor(story, _HEADING, brand), _FIRM, brand)
        logo = logo_flowable(brand)
        if logo is not None:
            story.insert(0, logo)
    template.build(story, onFirstPage=draw, onLaterPages=draw)
    return buf.getvalue()
