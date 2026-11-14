"""Example guideline sets for the fictional demo firm."""

from __future__ import annotations

from decimal import Decimal

from aegis.guidelines.rules import (
    BannedPhrases,
    BlockBilling,
    GuidelineSet,
    MaxMinutesForActivity,
    MaxMinutesPerEntry,
    MinNarrativeLength,
    NonBillableActivity,
    RateCap,
    RequireCodes,
    Rule,
    TravelPercent,
)


def harborline_example() -> GuidelineSet:
    """Harborline Mutual Insurance guidelines (docs/demo-edition.md section 6.3)."""
    caps = (
        ("partner", "395.0000"),
        ("of counsel", "375.0000"),
        ("associate", "250.0000"),
        ("paralegal", "125.0000"),
    )
    rules: list[Rule] = [
        RateCap(name, Decimal(cap), rule_id="rate_cap_" + name.replace(" ", "_"))
        for name, cap in caps
    ]
    rules += [
        BlockBilling(max_tasks=1),
        RequireCodes(task=True, activity=True),
        MaxMinutesPerEntry(480),
        TravelPercent(Decimal("50")),
        NonBillableActivity(),
    ]
    return GuidelineSet("harborline-mutual", "Harborline Mutual Insurance", tuple(rules))


def sales_demo_extras() -> tuple[Rule, ...]:
    """The softer rules the sales demo shows on other clients."""
    return (
        MaxMinutesForActivity(
            6, frozenset(), ("email", "e-mail", "letter", "correspondence")
        ),
        BannedPhrases(("work on file", "attention to", "review file")),
        MinNarrativeLength(15),
    )
