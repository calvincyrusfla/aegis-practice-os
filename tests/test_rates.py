"""Rate resolver tests. Pure Python: no database needed."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from aegis.billing import (
    LEVEL_LABELS,
    AmbiguousRateError,
    InvalidRateRuleError,
    NoRateError,
    RateQuery,
    RateRule,
    explain_rate,
    resolve_rate,
)
from aegis.core.ids import uuid7

TK = uuid7()
OTHER_TK = uuid7()
CLIENT = uuid7()
MATTER = uuid7()
START = date(2026, 1, 1)
ON = date(2026, 6, 15)


def make_query(**changes: Any) -> RateQuery:
    base = RateQuery(
        on=ON,
        timekeeper_id=TK,
        timekeeper_class="PARTNER",
        client_id=CLIENT,
        matter_id=MATTER,
        task_code="L120",
    )
    return replace(base, **changes)


def rule(scope: str, rate: str, **fields: Any) -> RateRule:
    if scope in ("CLIENT", "MATTER"):
        fields.setdefault("client_id", CLIENT)
    if scope == "MATTER":
        fields.setdefault("matter_id", MATTER)
    fields.setdefault("effective_from", START)
    return RateRule(rule_id=uuid7(), scope=scope, rate=Decimal(rate), **fields)  # type: ignore[arg-type]


def setup_for_level(level: int) -> tuple[list[RateRule], dict[str, Any]]:
    """Rules and query changes that make exactly ``level`` match."""
    rate = str(100 + level)
    tk = {"timekeeper_id": TK}
    cls = {"timekeeper_class": "PARTNER"}
    task = {"task_code": "L120"}
    rules: dict[int, RateRule] = {
        1: rule("MATTER", rate, **tk, **task),
        2: rule("MATTER", rate, **tk),
        4: rule("MATTER", rate, **cls, **task),
        5: rule("MATTER", rate, **cls),
        6: rule("MATTER", rate, **task),
        7: rule("MATTER", rate),
        8: rule("CLIENT", rate, **tk, **task),
        9: rule("CLIENT", rate, **tk),
        10: rule("CLIENT", rate, **cls),
        11: rule("CLIENT", rate, **task),
        12: rule("CLIENT", rate),
        13: rule("FIRM", rate, **tk, **task),
        14: rule("FIRM", rate, **tk),
        15: rule("FIRM", rate, **cls),
        17: rule("FIRM", rate),
    }
    if level == 3:
        return [], {"team_rate_override": Decimal(rate)}
    if level == 16:
        return [], {"default_rate": Decimal(rate)}
    return [rules[level]], {}


@pytest.mark.parametrize("level", range(1, 18))
def test_each_level_resolves_on_its_own(level: int) -> None:
    rules, changes = setup_for_level(level)
    result = resolve_rate(rules, make_query(**changes))
    assert result.level == level
    assert result.rate == Decimal(100 + level).quantize(Decimal("0.0001"))
    if rules:
        assert result.rule_id == rules[0].rule_id
    else:
        assert result.rule_id is None
        assert result.source == LEVEL_LABELS[level]


@pytest.mark.parametrize("level", range(1, 17))
def test_each_level_beats_the_level_below(level: int) -> None:
    upper_rules, upper_changes = setup_for_level(level)
    lower_rules, lower_changes = setup_for_level(level + 1)
    query = make_query(**upper_changes, **lower_changes)
    result = resolve_rate(lower_rules + upper_rules, query)
    assert result.level == level
    assert result.rate == Decimal(100 + level)


def test_source_wording() -> None:
    r = rule("MATTER", "300", timekeeper_id=TK, task_code="L120")
    assert resolve_rate([r], make_query()).source == (
        "Matter rate for this timekeeper and task L120"
    )
    c = rule("CLIENT", "200", timekeeper_class="PARTNER")
    assert resolve_rate([c], make_query()).source == "Client rate for PARTNER timekeepers"
    f = rule("FIRM", "150")
    assert resolve_rate([f], make_query()).source == "Firm-wide flat rate"


def test_rate_is_quantized_to_four_places() -> None:
    r = rule("FIRM", "250.123456")
    assert resolve_rate([r], make_query()).rate == Decimal("250.1235")


# --- matching -------------------------------------------------------------


def test_rules_for_other_people_and_places_do_not_match() -> None:
    rules = [
        rule("MATTER", "900", matter_id=uuid7()),
        rule("CLIENT", "800", client_id=uuid7()),
        rule("FIRM", "700", timekeeper_id=OTHER_TK),
        rule("FIRM", "600", timekeeper_class="ASSOCIATE"),
        rule("MATTER", "500", task_code="L130"),
        rule("FIRM", "100"),
    ]
    result = resolve_rate(rules, make_query())
    assert result.level == 17
    assert result.rate == Decimal("100")


def test_task_rule_does_not_match_entry_without_task() -> None:
    rules = [rule("MATTER", "500", task_code="L120"), rule("MATTER", "400")]
    result = resolve_rate(rules, make_query(task_code=None))
    assert result.level == 7


def test_class_rule_does_not_match_timekeeper_without_class() -> None:
    rules = [rule("CLIENT", "500", timekeeper_class="PARTNER"), rule("CLIENT", "400")]
    result = resolve_rate(rules, make_query(timekeeper_class=None))
    assert result.level == 12


# --- effective dates ------------------------------------------------------


def _rate_increase() -> tuple[RateRule, RateRule]:
    old = rule(
        "FIRM",
        "300",
        timekeeper_id=TK,
        effective_from=date(2025, 1, 1),
        effective_to=date(2025, 12, 31),
    )
    new = rule("FIRM", "325", timekeeper_id=TK, effective_from=date(2026, 1, 1))
    return old, new


def test_old_rate_applies_on_december_31_inclusive() -> None:
    old, new = _rate_increase()
    result = resolve_rate([old, new], make_query(on=date(2025, 12, 31)))
    assert result.rule_id == old.rule_id
    assert result.rate == Decimal("300")


def test_new_rate_applies_from_january_1() -> None:
    old, new = _rate_increase()
    result = resolve_rate([old, new], make_query(on=date(2026, 1, 1)))
    assert result.rule_id == new.rule_id
    assert result.rate == Decimal("325")


def test_rule_not_in_effect_before_its_start() -> None:
    r = rule("FIRM", "300", effective_from=date(2026, 7, 1))
    with pytest.raises(NoRateError):
        resolve_rate([r], make_query(on=date(2026, 6, 30)))


def test_single_day_rule() -> None:
    day = date(2026, 6, 15)
    r = rule("FIRM", "300", effective_from=day, effective_to=day)
    assert resolve_rate([r], make_query(on=day)).rule_id == r.rule_id


# --- ambiguity ------------------------------------------------------------


def test_two_rules_at_same_level_in_effect_are_ambiguous() -> None:
    a = rule("MATTER", "300", timekeeper_id=TK)
    b = rule("MATTER", "310", timekeeper_id=TK, effective_from=date(2026, 3, 1))
    with pytest.raises(AmbiguousRateError) as info:
        resolve_rate([a, b], make_query())
    assert info.value.rule_ids == [a.rule_id, b.rule_id]
    assert info.value.level == 2
    assert info.value.code == "AMBIGUOUS_RATE"
    assert str(a.rule_id) in str(info.value)
    assert str(b.rule_id) in str(info.value)


def test_same_level_rules_with_disjoint_dates_are_not_ambiguous() -> None:
    old, new = _rate_increase()
    assert resolve_rate([old, new], make_query()).rule_id == new.rule_id


# --- validation -----------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"scope": "CLIENT", "client_id": None}, "needs a client"),
        ({"scope": "MATTER", "client_id": CLIENT, "matter_id": None}, "needs a matter"),
        ({"scope": "MATTER", "client_id": None, "matter_id": MATTER}, "needs a client"),
        ({"scope": "FIRM", "client_id": CLIENT}, "cannot name a client"),
        ({"scope": "CLIENT", "client_id": CLIENT, "matter_id": MATTER}, "cannot name a matter"),
        (
            {"effective_from": date(2026, 2, 1), "effective_to": date(2026, 1, 31)},
            "end date is before",
        ),
        ({"rate": Decimal("-1")}, "cannot be negative"),
        ({"timekeeper_id": TK, "timekeeper_class": "PARTNER"}, "not both"),
        ({"scope": "BOGUS"}, "unknown scope"),
        ({"timekeeper_class": "PARTNER", "task_code": "L120", "scope": "CLIENT",
          "client_id": CLIENT}, "cannot also name a task"),
        ({"task_code": "L120"}, "must also name a timekeeper"),
    ],
)
def test_invalid_rules_are_rejected(fields: dict[str, Any], problem: str) -> None:
    base: dict[str, Any] = {
        "rule_id": uuid7(),
        "scope": "FIRM",
        "rate": Decimal("100"),
        "effective_from": START,
    }
    base.update(fields)
    bad = RateRule(**base)
    with pytest.raises(InvalidRateRuleError) as info:
        resolve_rate([bad], make_query())
    assert info.value.rule_id == bad.rule_id
    assert problem in str(info.value)
    assert str(bad.rule_id) in str(info.value)
    assert info.value.code == "INVALID_RATE_RULE"


def test_zero_rate_is_allowed() -> None:
    r = rule("MATTER", "0")
    assert resolve_rate([r], make_query()).rate == Decimal("0")


# --- no rate --------------------------------------------------------------


def test_no_rate_message() -> None:
    query = make_query()
    with pytest.raises(NoRateError) as info:
        resolve_rate([], query)
    assert str(info.value) == (
        f"No rate found for {TK} on 2026-06-15 for matter {MATTER}. "
        "Add a rate for this timekeeper or a firm default."
    )
    assert info.value.code == "NO_RATE"


# --- explain --------------------------------------------------------------


def test_explain_rate_typical_case() -> None:
    old, new = _rate_increase()
    other = rule("MATTER", "500", timekeeper_id=OTHER_TK)
    flat = rule("FIRM", "150")
    query = make_query(default_rate=Decimal("275"))
    lines = explain_rate([other, old, new, flat], query)

    assert lines[0] == "Level 1: Matter rate for this timekeeper and task"
    assert "Level 2: Matter rate for this timekeeper" in lines
    assert f"  rule {other.rule_id} (500.0000): skipped, different timekeeper" in lines
    assert (
        f"  rule {old.rule_id} (300.0000): skipped, not in effect on 2026-06-15 "
        "(effective 2025-01-01 to 2025-12-31)"
    ) in lines
    assert f"  rule {new.rule_id} (325.0000): matches" in lines
    assert "  set to 275.0000: not used, a more specific rate applies" in lines
    assert f"  rule {flat.rule_id} (150.0000): matches" in lines
    assert lines[-1] == (
        f"Result: 325.0000 from rule {new.rule_id} (Firm rate for this timekeeper)"
    )
    for level in range(1, 18):
        assert f"Level {level}: {LEVEL_LABELS[level]}" in lines
    assert resolve_rate([other, old, new, flat], query).rule_id == new.rule_id


def test_explain_rate_reports_problems_without_raising() -> None:
    bad = rule("FIRM", "100", timekeeper_id=TK, timekeeper_class="PARTNER")
    a = rule("CLIENT", "200")
    b = rule("CLIENT", "210")
    lines = explain_rate([bad, a, b], make_query())
    assert lines[0].startswith(f"Rule {bad.rule_id} ignored:")
    assert lines[-1].startswith("Result: ambiguous at level 12")
    assert explain_rate([], make_query())[-1] == "Result: no rate found"
