"""Rate resolver: pick the hourly rate for a time entry.

Pure Python, no database. Rules come from the rate tables; the query describes one
time entry (who, for which client and matter, on which date, for which task).
The most specific rule in effect wins; see ``LEVEL_LABELS`` for the order.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from aegis.core.money import to_rate

Scope = Literal["FIRM", "CLIENT", "MATTER"]

TEAM_OVERRIDE_LEVEL = 3
DEFAULT_RATE_LEVEL = 16

LEVEL_LABELS: dict[int, str] = {
    1: "Matter rate for this timekeeper and task",
    2: "Matter rate for this timekeeper",
    3: "Matter team rate override",
    4: "Matter rate for this timekeeper class and task",
    5: "Matter rate for this timekeeper class",
    6: "Matter rate for this task",
    7: "Matter rate for any timekeeper",
    8: "Client rate for this timekeeper and task",
    9: "Client rate for this timekeeper",
    10: "Client rate for this timekeeper class",
    11: "Client rate for this task",
    12: "Client rate for any timekeeper",
    13: "Firm rate for this timekeeper and task",
    14: "Firm rate for this timekeeper",
    15: "Firm rate for this timekeeper class",
    16: "Timekeeper's default rate",
    17: "Firm-wide flat rate",
}

# (scope, has timekeeper_id, has timekeeper_class, has task_code) -> level
_RULE_LEVELS: dict[tuple[str, bool, bool, bool], int] = {
    ("MATTER", True, False, True): 1,
    ("MATTER", True, False, False): 2,
    ("MATTER", False, True, True): 4,
    ("MATTER", False, True, False): 5,
    ("MATTER", False, False, True): 6,
    ("MATTER", False, False, False): 7,
    ("CLIENT", True, False, True): 8,
    ("CLIENT", True, False, False): 9,
    ("CLIENT", False, True, False): 10,
    ("CLIENT", False, False, True): 11,
    ("CLIENT", False, False, False): 12,
    ("FIRM", True, False, True): 13,
    ("FIRM", True, False, False): 14,
    ("FIRM", False, True, False): 15,
    ("FIRM", False, False, False): 17,
}


@dataclass(frozen=True)
class RateRule:
    rule_id: UUID
    scope: Scope
    rate: Decimal
    effective_from: date
    effective_to: date | None = None
    client_id: UUID | None = None
    matter_id: UUID | None = None
    timekeeper_id: UUID | None = None
    timekeeper_class: str | None = None
    task_code: str | None = None


@dataclass(frozen=True)
class RateQuery:
    on: date
    timekeeper_id: UUID
    timekeeper_class: str | None
    client_id: UUID
    matter_id: UUID
    task_code: str | None = None
    default_rate: Decimal | None = None
    team_rate_override: Decimal | None = None


@dataclass(frozen=True)
class ResolvedRate:
    rate: Decimal
    level: int
    source: str
    rule_id: UUID | None


class RateError(Exception):
    """Base class for rate resolution errors; ``code`` is the stable error code."""

    code = "RATE_ERROR"


class InvalidRateRuleError(RateError):
    code = "INVALID_RATE_RULE"

    def __init__(self, rule_id: UUID, problem: str) -> None:
        self.rule_id = rule_id
        self.problem = problem
        super().__init__(f"Rate rule {rule_id} is not valid: {problem}")


class AmbiguousRateError(RateError):
    code = "AMBIGUOUS_RATE"

    def __init__(self, level: int, rule_ids: Sequence[UUID]) -> None:
        self.level = level
        self.rule_ids = list(rule_ids)
        ids = ", ".join(str(r) for r in self.rule_ids)
        super().__init__(
            f"More than one rate applies at the same level ({LEVEL_LABELS[level]}): "
            f"rules {ids}. End one of them or narrow its dates so only one is in effect."
        )


class NoRateError(RateError):
    code = "NO_RATE"

    def __init__(self, query: RateQuery) -> None:
        self.query = query
        super().__init__(
            f"No rate found for {query.timekeeper_id} on {query.on.isoformat()} "
            f"for matter {query.matter_id}. Add a rate for this timekeeper or a firm default."
        )


def rule_level(rule: RateRule) -> int:
    """Validate a rule and return its specificity level (1 = most specific)."""
    if rule.scope not in ("FIRM", "CLIENT", "MATTER"):
        raise InvalidRateRuleError(rule.rule_id, f"unknown scope {rule.scope!r}")
    if rule.scope in ("CLIENT", "MATTER") and rule.client_id is None:
        raise InvalidRateRuleError(rule.rule_id, f"a {rule.scope} rate needs a client")
    if rule.scope == "MATTER" and rule.matter_id is None:
        raise InvalidRateRuleError(rule.rule_id, "a MATTER rate needs a matter")
    if rule.scope == "FIRM" and (rule.client_id is not None or rule.matter_id is not None):
        raise InvalidRateRuleError(rule.rule_id, "a FIRM rate cannot name a client or matter")
    if rule.scope == "CLIENT" and rule.matter_id is not None:
        raise InvalidRateRuleError(rule.rule_id, "a CLIENT rate cannot name a matter")
    if rule.effective_to is not None and rule.effective_to < rule.effective_from:
        raise InvalidRateRuleError(rule.rule_id, "the end date is before the start date")
    if isinstance(rule.rate, float):
        raise InvalidRateRuleError(rule.rule_id, "the rate must be a Decimal, not a float")
    try:
        to_rate(rule.rate)
    except (TypeError, ValueError) as exc:
        problem = "the rate cannot be negative" if "negative" in str(exc) else str(exc)
        raise InvalidRateRuleError(rule.rule_id, problem) from None
    if rule.timekeeper_id is not None and rule.timekeeper_class is not None:
        raise InvalidRateRuleError(
            rule.rule_id, "set either a timekeeper or a timekeeper class, not both"
        )
    key = (
        rule.scope,
        rule.timekeeper_id is not None,
        rule.timekeeper_class is not None,
        rule.task_code is not None,
    )
    level = _RULE_LEVELS.get(key)
    if level is None:
        raise InvalidRateRuleError(
            rule.rule_id,
            f"a {rule.scope} rate for a timekeeper class cannot also name a task"
            if rule.timekeeper_class is not None
            else f"a {rule.scope} rate for a task must also name a timekeeper",
        )
    return level


def _in_effect(rule: RateRule, on: date) -> bool:
    if on < rule.effective_from:
        return False
    return rule.effective_to is None or on <= rule.effective_to


def _period(rule: RateRule) -> str:
    end = rule.effective_to.isoformat() if rule.effective_to is not None else "open-ended"
    return f"{rule.effective_from.isoformat()} to {end}"


def _skip_reason(rule: RateRule, query: RateQuery) -> str | None:
    """Why the rule does not apply to the query, or None when it matches."""
    if not _in_effect(rule, query.on):
        return f"not in effect on {query.on.isoformat()} (effective {_period(rule)})"
    if rule.client_id is not None and rule.client_id != query.client_id:
        return "different client"
    if rule.matter_id is not None and rule.matter_id != query.matter_id:
        return "different matter"
    if rule.timekeeper_id is not None and rule.timekeeper_id != query.timekeeper_id:
        return "different timekeeper"
    if rule.timekeeper_class is not None and rule.timekeeper_class != query.timekeeper_class:
        if query.timekeeper_class is None:
            return f"for {rule.timekeeper_class} timekeepers; this timekeeper has no class"
        return (
            f"for {rule.timekeeper_class} timekeepers; "
            f"this timekeeper is {query.timekeeper_class}"
        )
    if rule.task_code is not None and rule.task_code != query.task_code:
        if query.task_code is None:
            return f"for task {rule.task_code}; this entry has no task code"
        return f"for task {rule.task_code}; this entry is task {query.task_code}"
    return None


def _source(level: int, rule: RateRule | None) -> str:
    if rule is None:
        return LEVEL_LABELS[level]
    prefix = {"MATTER": "Matter", "CLIENT": "Client", "FIRM": "Firm"}[rule.scope]
    if rule.timekeeper_id is not None:
        who = " for this timekeeper"
    elif rule.timekeeper_class is not None:
        who = f" for {rule.timekeeper_class} timekeepers"
    else:
        who = ""
    if rule.task_code is not None:
        task = f" and task {rule.task_code}" if who else f" for task {rule.task_code}"
    else:
        task = ""
    if level == 17:
        return "Firm-wide flat rate"
    if not who and not task:
        return f"{prefix} rate for any timekeeper"
    return f"{prefix} rate{who}{task}"


def _levelled(rules: Iterable[RateRule]) -> list[tuple[int, RateRule]]:
    return [(rule_level(rule), rule) for rule in rules]


def resolve_rate(rules: Iterable[RateRule], query: RateQuery) -> ResolvedRate:
    """Return the most specific rate that applies to the query.

    Raises InvalidRateRuleError for a malformed rule, AmbiguousRateError when two
    rules at the winning level both match, and NoRateError when nothing applies.
    """
    levelled = _levelled(rules)
    for level in range(1, 18):
        if level == TEAM_OVERRIDE_LEVEL:
            if query.team_rate_override is not None:
                return ResolvedRate(
                    to_rate(query.team_rate_override), level, LEVEL_LABELS[level], None
                )
            continue
        if level == DEFAULT_RATE_LEVEL:
            if query.default_rate is not None:
                return ResolvedRate(to_rate(query.default_rate), level, LEVEL_LABELS[level], None)
            continue
        matches = [
            rule for lv, rule in levelled if lv == level and _skip_reason(rule, query) is None
        ]
        if len(matches) > 1:
            raise AmbiguousRateError(level, [rule.rule_id for rule in matches])
        if matches:
            rule = matches[0]
            return ResolvedRate(to_rate(rule.rate), level, _source(level, rule), rule.rule_id)
    raise NoRateError(query)


def explain_rate(rules: Iterable[RateRule], query: RateQuery) -> list[str]:
    """Describe every level checked and why each candidate rule matched or was skipped.

    Never raises for bad data: invalid rules and ambiguity are reported as lines.
    """
    lines: list[str] = []
    levelled: list[tuple[int, RateRule]] = []
    for rule in rules:
        try:
            levelled.append((rule_level(rule), rule))
        except InvalidRateRuleError as exc:
            lines.append(f"Rule {rule.rule_id} ignored: {exc.problem}")

    winner: str | None = None
    for level in range(1, 18):
        lines.append(f"Level {level}: {LEVEL_LABELS[level]}")
        if level in (TEAM_OVERRIDE_LEVEL, DEFAULT_RATE_LEVEL):
            value = (
                query.team_rate_override if level == TEAM_OVERRIDE_LEVEL else query.default_rate
            )
            if value is None:
                lines.append("  not set")
            elif winner is None:
                winner = f"{to_rate(value)} from level {level} ({LEVEL_LABELS[level]})"
                lines.append(f"  set to {to_rate(value)}: used")
            else:
                lines.append(f"  set to {to_rate(value)}: not used, a more specific rate applies")
            continue
        candidates = [rule for lv, rule in levelled if lv == level]
        if not candidates:
            lines.append("  no rules")
            continue
        matched: list[RateRule] = []
        for rule in candidates:
            reason = _skip_reason(rule, query)
            if reason is None:
                matched.append(rule)
                lines.append(f"  rule {rule.rule_id} ({to_rate(rule.rate)}): matches")
            else:
                lines.append(f"  rule {rule.rule_id} ({to_rate(rule.rate)}): skipped, {reason}")
        if not matched or winner is not None:
            if matched:
                lines.append("  not used, a more specific rate applies")
            continue
        if len(matched) > 1:
            ids = ", ".join(str(rule.rule_id) for rule in matched)
            winner = f"ambiguous at level {level}: rules {ids} all apply"
        else:
            rule = matched[0]
            winner = f"{to_rate(rule.rate)} from rule {rule.rule_id} ({_source(level, rule)})"
            lines.append("  used")
    lines.append(f"Result: {winner}" if winner is not None else "Result: no rate found")
    return lines
