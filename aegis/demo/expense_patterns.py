"""Demo expense plans: realistic expenses with UTBMS expense codes for 18 months.

Pure Python (docs/demo-edition.md section 5.3): no database. Batch 5b writes these plans into the
database.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from aegis.demo.dates import DemoCalendar, add_months, first_of_month, month_end, work_days
from aegis.demo.time_patterns import (
    CIVIL,
    CODED_AREAS,
    ESTATE,
    INJURY,
    MatterInfo,
)

HARD = "HARD"
SOFT = "SOFT"
FLAT_FEE = "FLAT_FEE"
MIN_PER_MONTH = 2
MAX_PER_MONTH = 6
CENT = Decimal("0.01")
COPY_RATE = Decimal("0.15")
MILE_RATE = Decimal("0.67")

LITIGATION_CODES = frozenset({"E110", "E112", "E113", "E115", "E119"})
EXPERT_AREAS = frozenset({CIVIL, INJURY})

# (code, weight): the codes any matter can have.
_COMMON: tuple[tuple[str, float], ...] = (
    ("E101", 4.0),
    ("E106", 3.0),
    ("E107", 3.0),
    ("E108", 3.0),
    ("E109", 3.0),
)
_LITIGATION: tuple[tuple[str, float], ...] = (
    ("E110", 0.3),
    ("E112", 2.0),
    ("E113", 1.0),
    ("E115", 1.5),
)
_EXPERT: tuple[str, float] = ("E119", 0.2)
_ESTATE: tuple[str, float] = ("E124", 2.0)

COURIERS = (
    "Courier to Bayview County Circuit Court",
    "Westmark Legal Couriers: document delivery",
    "Messenger to U.S. District Court for the District of Westmark",
    "Westmark Legal Couriers: same-day delivery to opposing counsel",
)
RESEARCH = (
    "Online legal research, Westmark Law Online",
    "Online research: case law database charges",
    "Online research: Bayview records search",
)
POSTAGE = (
    "Postage: certified mail",
    "Postage: first-class mailing",
    "Postage: overnight letter",
)
TRAVEL_PLACES = (
    "Mileage to Bayview County Circuit Court",
    "Mileage to client meeting",
    "Mileage to records office",
    "Mileage to opposing counsel's office",
)
OUT_OF_TOWN = (
    "Travel to deposition in Harrow Point, WM: airfare and lodging",
    "Out-of-town travel for site inspection: Westmark Lakes",
    "Travel to mediation in Port Alder, WM: lodging and mileage",
)
COURT_FEES = (
    "Filing fee, Bayview County Circuit Court",
    "Filing fee, U.S. District Court for the District of Westmark",
    "Motion filing fee, Bayview County Circuit Court",
)
SUBPOENA = (
    "Subpoena service fee: Westmark Legal Couriers",
    "Witness fee and subpoena service",
)
TRANSCRIPTS = (
    "Deposition transcript: Bayview Court Reporting Co.",
    "Court reporter and transcript: Bayview Court Reporting Co.",
    "Expedited deposition transcript: Harbor Reporting Services",
)
EXPERTS = (
    "Expert consultation and report: Lindqvist Forensic Associates",
    "Expert witness fee: Marlowe Engineering Consultants",
    "Medical records review: Westmark Medical Review Group",
)
RECORDING = (
    "Recording fee, Bayview County Recorder",
    "Recording fee: deed and probate filings",
)


@dataclass(frozen=True)
class ExpensePlan:
    matter: str
    expense_date: date
    description: str
    quantity: Decimal
    unit_cost: Decimal
    amount: Decimal
    expense_code: str
    kind: str  # 'HARD' | 'SOFT'
    is_billable: bool


def cents(value: Decimal) -> Decimal:
    """Round to whole cents, half up."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _money(rng: random.Random, low: str, high: str) -> Decimal:
    return Decimal(rng.randint(int(Decimal(low) * 100), int(Decimal(high) * 100))) / 100


def allowed_codes(practice_area: str) -> list[tuple[str, float]]:
    """The expense codes (with weights) a matter of this practice area may carry."""
    codes = list(_COMMON)
    if practice_area in CODED_AREAS:
        codes.extend(_LITIGATION)
        if practice_area in EXPERT_AREAS:
            codes.append(_EXPERT)
    if practice_area == ESTATE:
        codes.append(_ESTATE)
    return codes


def _build(rng: random.Random, matter: MatterInfo, code: str, day: date) -> ExpensePlan:
    quantity = Decimal(1)
    kind = HARD
    billable = True
    if code == "E101":
        quantity = Decimal(rng.randint(40, 900))
        unit = COPY_RATE
        description = f"Copying: {quantity} pages"
        kind = SOFT
        billable = matter.billing_arrangement != FLAT_FEE
    elif code == "E109":
        quantity = Decimal(rng.randint(8, 60))
        unit = MILE_RATE
        description = f"{rng.choice(TRAVEL_PLACES)}, {quantity} miles"
    else:
        unit, descriptions, kind = {
            "E106": (_money(rng, "25.00", "180.00"), RESEARCH, SOFT),
            "E107": (_money(rng, "18.00", "65.00"), COURIERS, HARD),
            "E108": (_money(rng, "0.73", "24.50"), POSTAGE, HARD),
            "E110": (_money(rng, "180.00", "950.00"), OUT_OF_TOWN, HARD),
            "E112": (_money(rng, "75.00", "405.00"), COURT_FEES, HARD),
            "E113": (_money(rng, "45.00", "120.00"), SUBPOENA, HARD),
            "E115": (_money(rng, "350.00", "1800.00"), TRANSCRIPTS, HARD),
            "E119": (_money(rng, "1500.00", "12000.00"), EXPERTS, HARD),
            "E124": (_money(rng, "20.00", "90.00"), RECORDING, HARD),
        }[code]
        description = rng.choice(descriptions)
    return ExpensePlan(
        matter=matter.key,
        expense_date=day,
        description=description,
        quantity=quantity,
        unit_cost=unit,
        amount=cents(quantity * unit),
        expense_code=code,
        kind=kind,
        is_billable=billable,
    )


def plan_expenses(seed: int, calendar: DemoCalendar, matters: Sequence[MatterInfo]) -> list[ExpensePlan]:
    """Two to six expenses per open matter per active month, from H to A-2, on work days."""
    rng = random.Random(f"{seed}:expense_patterns")
    last = calendar.offset(-2)
    plans: list[ExpensePlan] = []
    for matter in sorted(matters, key=lambda m: m.key):
        start = max(matter.opened, calendar.H)
        end = last if matter.closed is None else min(matter.closed, last)
        codes = allowed_codes(matter.practice_area)
        names = [c for c, _ in codes]
        weights = [w for _, w in codes]
        month = first_of_month(start)
        while month <= end:
            days = work_days(max(start, month), min(end, month_end(month)))
            if days:
                batch = [
                    _build(rng, matter, rng.choices(names, weights)[0], rng.choice(days))
                    for _ in range(rng.randint(MIN_PER_MONTH, MAX_PER_MONTH))
                ]
                plans.extend(sorted(batch, key=lambda p: p.expense_date))
            month = add_months(month, 1)
    return plans
