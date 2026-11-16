"""Tests for the pure Sample rules (demo) deadline calculator."""

from __future__ import annotations

from datetime import date

import pytest

from aegis.deadlines.calc import (
    Existing,
    add_court_days,
    compute_deadlines,
    compute_due,
    is_court_day,
    next_court_day,
    plan_cascade,
)
from aegis.deadlines.rules import CIRCUIT, DISTRICT, RULE_SET_LABEL, court_holidays, rules_for

HOLIDAYS_2026 = {
    date(2026, 1, 1),
    date(2026, 1, 19),
    date(2026, 5, 25),
    date(2026, 7, 3),
    date(2026, 9, 7),
    date(2026, 11, 26),
    date(2026, 11, 27),
    date(2026, 12, 25),
}
HOLIDAYS_2027 = {
    date(2027, 1, 1),
    date(2027, 1, 18),
    date(2027, 5, 31),
    date(2027, 7, 5),
    date(2027, 9, 6),
    date(2027, 11, 25),
    date(2027, 11, 26),
    date(2027, 12, 24),
    date(2027, 12, 31),  # New Year's Day 2028 is a Saturday, observed Friday before
}


def test_holidays_2026() -> None:
    assert court_holidays(2026) == HOLIDAYS_2026


def test_holidays_2027() -> None:
    assert court_holidays(2027) == HOLIDAYS_2027


def test_observed_days() -> None:
    assert date(2026, 7, 4).weekday() == 5
    assert not is_court_day(date(2026, 7, 3))
    assert date(2027, 12, 25).weekday() == 5
    assert not is_court_day(date(2027, 12, 24))
    assert not is_court_day(date(2027, 7, 5))  # Sunday July 4 observed Monday


def test_rolling_over_weekend_and_holiday_weekend() -> None:
    assert next_court_day(date(2026, 12, 5)) == date(2026, 12, 7)
    assert next_court_day(date(2026, 12, 7)) == date(2026, 12, 7)
    assert next_court_day(date(2026, 9, 5)) == date(2026, 9, 8)  # Saturday, Labor Day Monday
    assert next_court_day(date(2026, 11, 26)) == date(2026, 11, 30)


def test_court_counting_across_holiday() -> None:
    assert add_court_days(date(2026, 11, 25), 2) == date(2026, 12, 1)
    assert add_court_days(date(2026, 11, 30), -1) == date(2026, 11, 25)
    assert add_court_days(date(2026, 11, 30), 0) == date(2026, 11, 30)


TRIAL = date(2027, 1, 4)

CIRCUIT_TRIAL = {
    "EXPERT_DISCLOSURE": date(2026, 10, 6),
    "DISCOVERY_CUTOFF": date(2026, 11, 5),
    "WITNESS_LIST": date(2026, 12, 7),
    "EXHIBIT_LIST": date(2026, 12, 7),
    "MOTIONS_IN_LIMINE": date(2026, 12, 14),
    "PRETRIAL_CONFERENCE": date(2026, 12, 21),
    "JURY_INSTRUCTIONS": date(2026, 12, 28),
}
DISTRICT_TRIAL = {
    "EXPERT_DISCLOSURE": date(2026, 10, 6),
    "DISCOVERY_CUTOFF": date(2026, 11, 5),
    "WITNESS_LIST": date(2026, 12, 7),
    "EXHIBIT_LIST": date(2026, 12, 7),
    "MOTIONS_IN_LIMINE": date(2026, 12, 21),
    "PRETRIAL_CONFERENCE": date(2026, 12, 28),  # Dec 25 is a holiday, rolled
    "JURY_INSTRUCTIONS": date(2026, 12, 28),
}


@pytest.mark.parametrize(
    ("court", "expected"), [(CIRCUIT, CIRCUIT_TRIAL), (DISTRICT, DISTRICT_TRIAL)]
)
def test_trial_rules(court: str, expected: dict[str, date]) -> None:
    result = compute_deadlines(court, "TRIAL_DATE", TRIAL)
    assert {c.rule_code: c.due_date for c in result} == expected
    keys = [(c.due_date, c.rule_code) for c in result]
    assert keys == sorted(keys)


def test_explanation_rolled() -> None:
    rule = next(r for r in rules_for(CIRCUIT, "TRIAL_DATE") if r.code == "WITNESS_LIST")
    c = compute_due(rule, TRIAL)
    assert c.rolled
    assert c.unrolled_date == date(2026, 12, 5)
    assert c.explanation == (
        "Trial date Mon 4 Jan 2027 minus 30 calendar days = Sat 5 Dec 2026, not a court day, "
        f"rolled to Mon 7 Dec 2026. Sample Rule 16.2(a), {RULE_SET_LABEL}."
    )


def test_explanation_not_rolled() -> None:
    rule = next(r for r in rules_for(CIRCUIT, "COMPLAINT_SERVED"))
    c = compute_due(rule, date(2026, 3, 2))
    assert not c.rolled
    assert c.due_date == date(2026, 3, 23)
    assert "rolled" not in c.explanation
    assert c.explanation.startswith(
        "Complaint served Mon 2 Mar 2026 plus 21 calendar days = Mon 23 Mar 2026."
    )


def test_subject_title() -> None:
    served = date(2026, 12, 14)
    plain = compute_deadlines(CIRCUIT, "MOTION_SERVED", served)
    assert plain[0].title == "Response to motion due"
    with_subject = compute_deadlines(CIRCUIT, "MOTION_SERVED", served, "motion to compel")
    assert with_subject[0].title == "Response to motion to compel due"
    assert with_subject[0].due_date == date(2026, 12, 28)
    district = compute_deadlines(DISTRICT, "MOTION_SERVED", served, "motion to compel")
    assert district[0].due_date == date(2026, 12, 29)
    assert "10 court days" in district[0].explanation


def test_other_triggers() -> None:
    assert compute_deadlines(DISTRICT, "AMENDED_COMPLAINT_SERVED", date(2026, 3, 2))[0].due_date == date(
        2026, 3, 16
    )
    assert compute_deadlines(CIRCUIT, "DISCOVERY_SERVED", date(2026, 3, 2))[0].due_date == date(2026, 4, 1)


def test_cascade() -> None:
    existing = [
        Existing("d1", "WITNESS_LIST", date(2026, 12, 1), date(2026, 12, 1), "OPEN", False),
        Existing("d2", "EXHIBIT_LIST", date(2026, 12, 1), date(2026, 12, 1), "COMPLETE", False),
        Existing("d3", "JURY_INSTRUCTIONS", date(2026, 12, 15), date(2026, 12, 1), "OPEN", True),
        Existing("d4", "EXPERT_DISCLOSURE", date(2026, 9, 1), date(2026, 9, 1), "OPEN", False),
        Existing("d5", "PRETRIAL_CONFERENCE", date(2026, 12, 21), date(2026, 12, 21), "OPEN", False),
        Existing("d6", "DISCOVERY_CUTOFF", date(2026, 11, 1), date(2026, 11, 1), "CANCELLED", False),
        Existing("d7", "GONE_RULE", date(2026, 11, 1), date(2026, 11, 1), "OPEN", False),
    ]
    plan = plan_cascade(existing, CIRCUIT, "TRIAL_DATE", TRIAL, date(2026, 10, 15))
    moves = {m.deadline_id: m for m in plan.moves}
    assert set(moves) == {"d1", "d4"}
    assert moves["d1"].new_due == date(2026, 12, 7)
    assert moves["d1"].old_due == date(2026, 12, 1)
    assert not moves["d1"].into_past
    assert moves["d4"].new_due == date(2026, 10, 6)
    assert moves["d4"].into_past
    assert "Sample Rule 26.4" in moves["d4"].explanation
    reasons = {k.deadline_id: k.reason for k in plan.kept}
    assert reasons == {
        "d2": "COMPLETE",
        "d3": "OVERRIDDEN",
        "d5": "UNCHANGED",
        "d6": "CANCELLED",
        "d7": "NO_RULE",
    }
