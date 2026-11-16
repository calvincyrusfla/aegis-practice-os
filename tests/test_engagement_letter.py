"""Engagement letter PDF tests. Synthetic data only (fictional firm)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from aegis.intake.engagement import (
    EngagementLetter,
    Milestone,
    RateLine,
    render_engagement_letter,
)

D = Decimal


def _letter(**over: object) -> EngagementLetter:
    values: dict[str, object] = {
        "firm_name": "Hale & Whitcombe LLP",
        "firm_address_lines": ("400 Harbor Street, Suite 1200", "Bayview, WM 99991"),
        "firm_phone": "(555) 555-0100",
        "letter_date": date(2026, 11, 16),
        "client_name": "Iris Calloway",
        "client_address_lines": ("18 Cooper Lane", "Bayview, WM 99993"),
        "matter_title": "Calloway lease dispute",
        "practice_area": "Civil litigation",
        "attorney_name": "Elena Vance",
        "attorney_title": "Partner",
        "arrangement": "HOURLY",
        "hourly_rates": (RateLine("Elena Vance, Partner", D("350.00")),
                         RateLine("Marcus Reid, Associate", D("275.00"))),
        "retainer_amount": D("5000.00"),
        "payment_terms_days": 30,
    }
    values.update(over)
    return EngagementLetter(**values)  # type: ignore[arg-type]


def _pages(data: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def _visible_text(data: bytes) -> bytes:
    """Text shown on the pages (string operands of Tj/TJ), not the PDF catalog keywords."""
    return b" ".join(re.findall(rb"\(((?:[^()\\]|\\.)*)\)", data))


ARRANGEMENTS: list[tuple[str, dict[str, object], list[bytes]]] = [
    ("HOURLY", {}, [b"$350.00", b"$275.00", b"hourly rates"]),
    ("FLAT_FEE", {"flat_fee_amount": D("7500.00"),
                  "milestones": (Milestone("Filing of the complaint", D("2500.00")),
                                 Milestone("Close of discovery", D("5000.00")))},
     [b"flat fee of $7,500.00", b"Filing of the complaint", b"$2,500.00"]),
    ("CONTINGENCY", {"contingency_percent": D("33.33")}, [b"33.33%", b"gross amount", b"costs"]),
    ("HYBRID", {"hybrid_monthly_amount": D("1200.00"), "hybrid_included_hours": D("4"),
                "hybrid_overage_rate": D("300.00")},
     [b"$1,200.00", b"4.00", b"$300.00 per hour"]),
]


@pytest.mark.parametrize(("arrangement", "extra", "phrases"), ARRANGEMENTS)
def test_every_arrangement_renders(arrangement: str, extra: dict[str, object], phrases: list[bytes]) -> None:
    data = render_engagement_letter(_letter(arrangement=arrangement, **extra), compress=False)
    assert data.startswith(b"%PDF")
    assert 2 <= _pages(data) <= 3
    for phrase in phrases:
        assert phrase in data
    for phrase in (b"Hale & Whitcombe LLP", b"November 16, 2026", b"Iris Calloway", b"Scope of the matter",
                   b"Billing and payment", b"Ending our work", b"Client", b"For the firm"):
        assert phrase in data
    assert b"None" not in _visible_text(data)


def test_retainer_terms_only_when_retainer_applies() -> None:
    with_retainer = render_engagement_letter(_letter(), compress=False)
    assert b"Retainer and trust account" in with_retainer
    assert b"$5,000.00" in with_retainer
    without = render_engagement_letter(_letter(retainer_amount=None), compress=False)
    assert b"Retainer and trust account" not in without
    assert b"None" not in _visible_text(without)


def test_contingency_costs_wording() -> None:
    firm = render_engagement_letter(
        _letter(arrangement="CONTINGENCY", contingency_percent=D("30")), compress=False)
    assert b"We will advance the costs" in firm
    assert b"30%" in firm
    client = render_engagement_letter(
        _letter(arrangement="CONTINGENCY", contingency_percent=D("30"), costs_advanced_by_firm=False),
        compress=False)
    assert b"You are responsible for the costs" in client


def test_hybrid_without_overage_rate() -> None:
    data = render_engagement_letter(
        _letter(arrangement="HYBRID", hybrid_monthly_amount=D("900"), hybrid_included_hours=D("3")),
        compress=False)
    assert b"agree" in data
    assert b"None" not in _visible_text(data)


def test_payment_terms_and_demo_note() -> None:
    data = render_engagement_letter(_letter(payment_terms_days=45), compress=False)
    assert b"45" in data
    assert b"sample in the demo edition" not in data
    demo = render_engagement_letter(_letter(demo=True), compress=False)
    assert b"sample in the demo edition" in demo
    assert b"Demo data - fictional firm" in demo


def test_signer_name_for_an_organization() -> None:
    data = render_engagement_letter(
        _letter(client_name="Corvane Freight LLC", signer_name="Dana Mercer"), compress=False)
    text = _visible_text(data)
    assert b"Dear Dana Mercer," in text
    assert b"Dana Mercer, for Corvane Freight LLC" in text
    assert b"Dear Corvane Freight LLC" not in text
    plain = _visible_text(
        render_engagement_letter(_letter(client_name="Corvane Freight LLC"), compress=False)
    )
    assert b"Dear Corvane Freight LLC," in plain
    assert b", for Corvane Freight LLC" not in plain
    person = _visible_text(render_engagement_letter(_letter(), compress=False))
    assert b"Dear Iris Calloway," in person
    assert b"Iris Calloway, for" not in person


def test_compressed_default_is_pdf() -> None:
    assert render_engagement_letter(_letter()).startswith(b"%PDF")


def test_missing_terms_raise() -> None:
    with pytest.raises(ValueError, match="flat_fee_amount"):
        render_engagement_letter(_letter(arrangement="FLAT_FEE"))
    with pytest.raises(ValueError, match="contingency_percent"):
        render_engagement_letter(_letter(arrangement="CONTINGENCY"))
    with pytest.raises(ValueError, match="hybrid_monthly_amount"):
        render_engagement_letter(_letter(arrangement="HYBRID"))
    with pytest.raises(ValueError, match="hourly_rates"):
        render_engagement_letter(replace(_letter(), hourly_rates=()))
