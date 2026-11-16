"""The Sample rules (demo) rule set. Fictional, never presented as real law."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

RULE_SET_CODE = "WM-SAMPLE-2026"
RULE_SET_LABEL = "Sample rules (demo)"

CIRCUIT = "WM_CIRCUIT_BAYVIEW"
DISTRICT = "WM_DISTRICT"

COURTS: dict[str, str] = {
    CIRCUIT: "Bayview County Circuit Court",
    DISTRICT: "U.S. District Court for the District of Westmark",
}

TRIAL_DATE = "TRIAL_DATE"
COMPLAINT_SERVED = "COMPLAINT_SERVED"
AMENDED_COMPLAINT_SERVED = "AMENDED_COMPLAINT_SERVED"
MOTION_SERVED = "MOTION_SERVED"
DISCOVERY_SERVED = "DISCOVERY_SERVED"

TRIGGER_TYPES: tuple[str, ...] = (
    TRIAL_DATE,
    COMPLAINT_SERVED,
    AMENDED_COMPLAINT_SERVED,
    MOTION_SERVED,
    DISCOVERY_SERVED,
)

CALENDAR = "CALENDAR"
COURT = "COURT"


@dataclass(frozen=True)
class Rule:
    code: str
    court_code: str
    trigger: str
    title: str
    offset_days: int
    counting: str  # "CALENDAR" or "COURT"
    citation: str


def _trial_rules(court: str, offsets: tuple[int, ...], cites: tuple[str, ...]) -> list[Rule]:
    items = (
        ("EXPERT_DISCLOSURE", "Expert witness disclosure due"),
        ("DISCOVERY_CUTOFF", "Discovery cutoff"),
        ("WITNESS_LIST", "Witness list due"),
        ("EXHIBIT_LIST", "Exhibit list due"),
        ("MOTIONS_IN_LIMINE", "Motions in limine due"),
        ("PRETRIAL_CONFERENCE", "Pretrial conference"),
        ("JURY_INSTRUCTIONS", "Proposed jury instructions due"),
    )
    return [
        Rule(code, court, TRIAL_DATE, title, offset, CALENDAR, cite)
        for (code, title), offset, cite in zip(items, offsets, cites, strict=True)
    ]


def _common_rules(court: str) -> list[Rule]:
    return [
        Rule("ANSWER_DUE", court, COMPLAINT_SERVED, "Answer to complaint due", 21, CALENDAR,
             "Sample Rule 12.1"),
        Rule("ANSWER_AMENDED", court, AMENDED_COMPLAINT_SERVED, "Answer to amended complaint due", 14,
             CALENDAR, "Sample Rule 15.2"),
        Rule("DISCOVERY_RESPONSES", court, DISCOVERY_SERVED, "Discovery responses due", 30, CALENDAR,
             "Sample Rule 33.1"),
    ]


RULES: tuple[Rule, ...] = tuple(
    _trial_rules(
        CIRCUIT,
        (-90, -60, -30, -30, -21, -14, -7),
        (
            "Sample Rule 26.4",
            "Sample Rule 26.9",
            "Sample Rule 16.2(a)",
            "Sample Rule 16.2(b)",
            "Sample Rule 16.3",
            "Sample Rule 16.1",
            "Sample Rule 51.1",
        ),
    )
    + _trial_rules(
        DISTRICT,
        (-90, -60, -28, -28, -14, -10, -7),
        (
            "Sample L.R. 26.4",
            "Sample L.R. 26.9",
            "Sample L.R. 16.2(a)",
            "Sample L.R. 16.2(b)",
            "Sample L.R. 16.3",
            "Sample L.R. 16.1",
            "Sample L.R. 51.1",
        ),
    )
    + _common_rules(CIRCUIT)
    + _common_rules(DISTRICT)
    + [
        Rule("RESPONSE_TO_MOTION", CIRCUIT, MOTION_SERVED, "Response to motion due", 14, CALENDAR,
             "Sample Rule 7.2"),
        Rule("RESPONSE_TO_MOTION", DISTRICT, MOTION_SERVED, "Response to motion due", 10, COURT,
             "Sample L.R. 7.2"),
    ]
)


def rules_for(court_code: str, trigger: str) -> list[Rule]:
    return [r for r in RULES if r.court_code == court_code and r.trigger == trigger]


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def court_holidays(year: int) -> frozenset[date]:
    """Sample court holidays that fall in ``year``, with observed days for fixed-date holidays."""
    days: set[date] = set()
    for y in (year - 1, year, year + 1):
        for month, dom in ((1, 1), (7, 4), (12, 25)):
            days.add(_observed(date(y, month, dom)))
    days = {d for d in days if d.year == year}
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    days.update(
        {
            _nth_weekday(year, 1, 0, 3),
            _last_weekday(year, 5, 0),
            _nth_weekday(year, 9, 0, 1),
            thanksgiving,
            thanksgiving + timedelta(days=1),
        }
    )
    return frozenset(days)
