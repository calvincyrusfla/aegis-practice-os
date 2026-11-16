"""Pure deadline calculator for the Sample rules (demo). No database, no wall clock."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from aegis.deadlines.rules import COURT, RULE_SET_LABEL, Rule, court_holidays, rules_for

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_TRIGGER_LABELS = {
    "TRIAL_DATE": "Trial date",
    "COMPLAINT_SERVED": "Complaint served",
    "AMENDED_COMPLAINT_SERVED": "Amended complaint served",
    "MOTION_SERVED": "Motion served",
    "DISCOVERY_SERVED": "Discovery served",
}


@dataclass(frozen=True)
class Computed:
    rule_code: str
    title: str
    due_date: date
    unrolled_date: date
    rolled: bool
    explanation: str


@dataclass(frozen=True)
class Existing:
    deadline_id: str
    rule_code: str
    due_date: date
    computed_due_date: date
    status: str
    overridden: bool


@dataclass(frozen=True)
class CascadeMove:
    deadline_id: str
    rule_code: str
    old_due: date
    new_due: date
    explanation: str
    into_past: bool


@dataclass(frozen=True)
class Kept:
    deadline_id: str
    rule_code: str
    due_date: date
    reason: str


@dataclass(frozen=True)
class CascadePlan:
    moves: list[CascadeMove]
    kept: list[Kept]


def fmt_date(d: date) -> str:
    return f"{_WEEKDAYS[d.weekday()]} {d.day} {_MONTHS[d.month - 1]} {d.year}"


def is_court_day(d: date) -> bool:
    return d.weekday() < 5 and d not in court_holidays(d.year)


def next_court_day(d: date) -> date:
    while not is_court_day(d):
        d += timedelta(days=1)
    return d


def add_court_days(d: date, n: int) -> date:
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    while remaining:
        d += timedelta(days=step)
        if is_court_day(d):
            remaining -= 1
    return d


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}" if n == 1 else f"{n} {unit}s"


def compute_due(rule: Rule, trigger_date: date, subject: str | None = None) -> Computed:
    title = rule.title
    if rule.code == "RESPONSE_TO_MOTION" and subject:
        title = f"Response to {subject} due"
    if rule.counting == COURT:
        unrolled = add_court_days(trigger_date, rule.offset_days)
        unit = "court day"
    else:
        unrolled = trigger_date + timedelta(days=rule.offset_days)
        unit = "calendar day"
    due = next_court_day(unrolled)
    rolled = due != unrolled
    verb = "minus" if rule.offset_days < 0 else "plus"
    label = _TRIGGER_LABELS.get(rule.trigger, rule.trigger)
    text = (
        f"{label} {fmt_date(trigger_date)} {verb} {_plural(abs(rule.offset_days), unit)} "
        f"= {fmt_date(unrolled)}"
    )
    if rolled:
        text += f", not a court day, rolled to {fmt_date(due)}"
    text += f". {rule.citation}, {RULE_SET_LABEL}."
    return Computed(rule.code, title, due, unrolled, rolled, text)


def compute_deadlines(
    court_code: str, trigger: str, trigger_date: date, subject: str | None = None
) -> list[Computed]:
    out = [compute_due(r, trigger_date, subject) for r in rules_for(court_code, trigger)]
    return sorted(out, key=lambda c: (c.due_date, c.rule_code))


def plan_cascade(
    existing: Sequence[Existing],
    court_code: str,
    trigger: str,
    new_trigger_date: date,
    today: date,
    subject: str | None = None,
) -> CascadePlan:
    rules = {r.code: r for r in rules_for(court_code, trigger)}
    moves: list[CascadeMove] = []
    kept: list[Kept] = []
    for e in existing:
        rule = rules.get(e.rule_code)
        if rule is None:
            kept.append(Kept(e.deadline_id, e.rule_code, e.due_date, "NO_RULE"))
        elif e.status == "COMPLETE":
            kept.append(Kept(e.deadline_id, e.rule_code, e.due_date, "COMPLETE"))
        elif e.status == "CANCELLED":
            kept.append(Kept(e.deadline_id, e.rule_code, e.due_date, "CANCELLED"))
        elif e.overridden:
            kept.append(Kept(e.deadline_id, e.rule_code, e.due_date, "OVERRIDDEN"))
        else:
            computed = compute_due(rule, new_trigger_date, subject)
            if computed.due_date == e.due_date:
                kept.append(Kept(e.deadline_id, e.rule_code, e.due_date, "UNCHANGED"))
            else:
                moves.append(
                    CascadeMove(
                        e.deadline_id,
                        e.rule_code,
                        e.due_date,
                        computed.due_date,
                        computed.explanation,
                        computed.due_date < today,
                    )
                )
    return CascadePlan(moves, kept)
