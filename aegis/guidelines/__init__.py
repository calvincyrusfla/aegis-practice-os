"""Client billing guideline checker (pure Python, no database)."""

from aegis.guidelines.check import CheckResult, check_entry, override
from aegis.guidelines.examples import harborline_example, sales_demo_extras
from aegis.guidelines.rules import (
    BannedPhrases,
    BlockBilling,
    EntryDraft,
    Flag,
    GuidelineSet,
    MaxMinutesForActivity,
    MaxMinutesPerEntry,
    MinNarrativeLength,
    NonBillableActivity,
    RateCap,
    RequireCodes,
    TravelPercent,
    split_suggestion,
)

__all__ = [
    "BannedPhrases",
    "BlockBilling",
    "CheckResult",
    "EntryDraft",
    "Flag",
    "GuidelineSet",
    "MaxMinutesForActivity",
    "MaxMinutesPerEntry",
    "MinNarrativeLength",
    "NonBillableActivity",
    "RateCap",
    "RequireCodes",
    "TravelPercent",
    "check_entry",
    "harborline_example",
    "override",
    "sales_demo_extras",
    "split_suggestion",
]
