"""Billing guideline checker tests (no database)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from aegis.core.timeunits import RoundingRule
from aegis.guidelines import (
    BannedPhrases,
    BlockBilling,
    EntryDraft,
    GuidelineSet,
    MaxMinutesForActivity,
    MaxMinutesPerEntry,
    MinNarrativeLength,
    NonBillableActivity,
    RateCap,
    RequireCodes,
    TravelPercent,
    check_entry,
    harborline_example,
    override,
    sales_demo_extras,
    split_suggestion,
)

CLEAN = "Draft argument section of motion for summary judgment."


def entry(narrative: str = CLEAN, minutes: int = 60, **kw: object) -> EntryDraft:
    base = EntryDraft(
        narrative=narrative,
        actual_minutes=minutes,
        billable_minutes=minutes,
        timekeeper_class="associate",
        task_code="L240",
        activity_code="A103",
        rate=Decimal("200.0000"),
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def combined() -> GuidelineSet:
    h = harborline_example()
    return GuidelineSet("combined", "Combined", h.rules + sales_demo_extras())


# --- each rule alone ---------------------------------------------------------


def test_require_codes() -> None:
    rule = RequireCodes(task=True, activity=True)
    assert rule.evaluate(entry()) == []
    flags = rule.evaluate(entry(task_code=None, activity_code=" "))
    assert [f.field for f in flags] == ["task_code", "activity_code"]
    assert all(f.severity == "BLOCK" for f in flags)


def test_max_minutes_for_activity() -> None:
    rule = MaxMinutesForActivity(6, frozenset({"A108"}), ("email", "letter"))
    assert rule.evaluate(entry("Email to client about schedule.", 9))[0].field == "minutes"
    assert rule.evaluate(entry("Email to client about schedule.", 6)) == []
    assert rule.evaluate(entry("Talk to client about schedule.", 9)) == []
    assert rule.evaluate(entry("Talk to client about schedule.", 9, activity_code="a108"))


def test_banned_phrases() -> None:
    rule = BannedPhrases(("work on file", "attention to"))
    flags = rule.evaluate(entry("WORK ON FILE for client."))
    assert len(flags) == 1 and '"work on file"' in flags[0].message
    assert rule.evaluate(entry("Network on filesystem.")) == []


def test_block_billing() -> None:
    text = "Draft motion; call with opposing counsel; review documents."
    flags = BlockBilling().evaluate(entry(text))
    assert flags[0].message == (
        "Block-billed: 3 tasks in one entry. Split it so each task has its own time."
    )
    assert BlockBilling().evaluate(entry(CLEAN)) == []
    assert BlockBilling(max_tasks=3).evaluate(entry(text)) == []
    assert split_suggestion("Draft a; review b\nCall c / meet d and then file e") == [
        "Draft a",
        "review b",
        "Call c",
        "meet d",
        "file e",
    ]


def test_non_billable_activity() -> None:
    rule = NonBillableActivity()
    assert rule.evaluate(entry("Internal conference with partner on strategy."))
    assert rule.evaluate(entry("Intra-office discussion."))
    assert rule.evaluate(entry(CLEAN)) == []
    assert NonBillableActivity((), frozenset({"A101"})).evaluate(entry(activity_code="A101"))


def test_rate_cap() -> None:
    rule = RateCap("associate", Decimal("250"))
    flag = rule.evaluate(entry(rate=Decimal("300.0000")))[0]
    assert flag.severity == "ADJUST" and flag.adjusted_rate == Decimal("250.0000")
    assert rule.evaluate(entry(rate=Decimal("250.0000"))) == []
    assert rule.evaluate(entry(rate=Decimal("300"), timekeeper_class="partner")) == []
    with pytest.raises(TypeError):
        RateCap("associate", 250.0)  # type: ignore[arg-type]


def test_travel_percent() -> None:
    rule = TravelPercent(Decimal("50"))
    flag = rule.evaluate(entry("Travel to court.", 90, is_travel=True))[0]
    assert flag.adjusted_billable_minutes == 48
    assert rule.evaluate(entry("Travel to court.", 90)) == []


def test_min_narrative_length() -> None:
    rule = MinNarrativeLength(15)
    assert rule.evaluate(entry("Call."))
    assert rule.evaluate(entry(CLEAN)) == []


def test_max_minutes_per_entry() -> None:
    rule = MaxMinutesPerEntry(480)
    assert rule.evaluate(entry(minutes=481))
    assert rule.evaluate(entry(minutes=480)) == []


# --- combined sets -----------------------------------------------------------


def test_clean_entry_has_no_flags() -> None:
    result = check_entry(entry(), combined())
    assert result.flags == ()
    assert result.can_release and not result.blocking
    assert result.final_rate == Decimal("200.0000")


def test_vague_and_block_billed() -> None:
    result = check_entry(
        entry("Work on file; call with opposing counsel; review documents."), combined()
    )
    ids = [(f.rule_id, f.severity) for f in result.flags]
    assert ids[0] == ("block_billing", "BLOCK")
    assert ("banned_phrases", "WARN") in ids
    assert result.blocking and not result.can_release


def test_harborline_block_billing_and_cap() -> None:
    result = check_entry(
        entry(
            "Draft motion; call with opposing counsel; review documents.",
            rate=Decimal("300.0000"),
        ),
        harborline_example(),
    )
    assert result.flags[0].severity == "BLOCK"
    assert result.final_rate == Decimal("250.0000")


def test_540_minutes_blocks() -> None:
    result = check_entry(entry(minutes=540), combined())
    assert [f.rule_id for f in result.flags] == ["max_minutes_per_entry"]
    assert result.flags[0].severity == "BLOCK"


def test_internal_conference_blocks() -> None:
    result = check_entry(entry("Internal conference with partner on strategy."), combined())
    assert [f.rule_id for f in result.flags] == ["non_billable_activity"]
    assert result.blocking


def test_missing_task_code_blocks() -> None:
    result = check_entry(entry(task_code=None), combined())
    assert [(f.field, f.severity) for f in result.flags] == [("task_code", "BLOCK")]


def test_associate_rate_adjusted() -> None:
    result = check_entry(entry(rate=Decimal("300.0000")), combined())
    assert [f.severity for f in result.flags] == ["ADJUST"]
    assert result.final_rate == Decimal("250.0000")
    assert result.can_release


def test_nine_minute_email_warns() -> None:
    result = check_entry(entry("Email to client about hearing date.", 9), combined())
    assert [(f.rule_id, f.severity) for f in result.flags] == [
        ("max_minutes_for_activity", "WARN")
    ]


def test_paralegal_rate_adjusted() -> None:
    result = check_entry(
        entry(timekeeper_class="paralegal", rate=Decimal("150.0000")), combined()
    )
    assert result.final_rate == Decimal("125.0000")


def test_travel_adjusted_to_48() -> None:
    result = check_entry(
        entry("Travel to Bayview County courthouse.", 90, is_travel=True,
              rounding=RoundingRule(6, "up", 0)),
        combined(),
    )
    assert result.final_billable_minutes == 48
    assert [f.severity for f in result.flags] == ["ADJUST"]


# --- override ----------------------------------------------------------------


def test_override() -> None:
    result = check_entry(entry(minutes=540), combined())
    with pytest.raises(ValueError):
        override(result, "max_minutes_per_entry", "short")
    with pytest.raises(ValueError):
        override(result, "no_such_rule", "A long enough reason")
    done = override(result, "max_minutes_per_entry", "Trial day approved by client")
    assert done.can_release and not done.blocking
    assert done.flags[0].severity == "WARN"
    assert done.overrides == (("max_minutes_per_entry", "Trial day approved by client"),)
    assert not result.can_release


# --- serialisation -----------------------------------------------------------


def test_round_trip() -> None:
    gs = combined()
    again = GuidelineSet.from_dict(gs.to_dict())
    assert again == gs


def test_unknown_type() -> None:
    with pytest.raises(ValueError, match="Unknown guideline rule type"):
        GuidelineSet.from_dict(
            {"set_id": "x", "name": "x", "rules": [{"type": "Nope"}]}
        )
