"""Pure tests for the demo time patterns (docs/demo-edition.md sections 5.3, 7.3 and S4)."""

from __future__ import annotations

import ast
import inspect
from collections import defaultdict
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest

import aegis.demo.time_patterns as tp
from aegis.demo.dates import DemoCalendar, is_work_day, month_end
from aegis.demo.time_patterns import (
    EntryPlan,
    MatterInfo,
    TimekeeperInfo,
    plan_suggestions,
    plan_time,
)
from aegis.guidelines.examples import harborline_example, sales_demo_extras
from aegis.guidelines.rules import EntryDraft

ANCHOR = date(2026, 11, 13)
CAL = DemoCalendar(ANCHOR)
SEED = 2026

TIMEKEEPERS = [
    TimekeeperInfo(key, role)
    for key, role in (
        ("EV", "MANAGING_PARTNER"), ("TW", "PARTNER"), ("RH", "PARTNER"), ("GA", "OF_COUNSEL"),
        ("DO", "ASSOCIATE"), ("PR", "ASSOCIATE"), ("SB", "ASSOCIATE"), ("LF", "ASSOCIATE"),
        ("MC", "PARALEGAL"), ("JP", "PARALEGAL"), ("RD", "PARALEGAL"), ("OM", "LAW_CLERK"),
    )
]
ROLE = {t.key: t.role_key for t in TIMEKEEPERS}

TEAMS = {
    tp.CIVIL: ("EV", "DO", "PR", "MC", "JP", "OM"),
    tp.COMMERCIAL: ("TW", "SB", "LF", "RD"),
    tp.ESTATE: ("RH", "LF", "RD"),
    tp.EMPLOYMENT: ("TW", "GA", "PR", "JP"),
    tp.INSURANCE: ("RH", "DO", "SB", "MC"),
    tp.INJURY: ("EV", "PR", "MC"),
    tp.PRO_BONO: ("GA", "OM", "JP"),
}
ARRANGEMENT = {
    tp.CIVIL: "HOURLY", tp.COMMERCIAL: "HOURLY", tp.ESTATE: "FLAT_FEE", tp.EMPLOYMENT: "HOURLY",
    tp.INSURANCE: "HOURLY", tp.INJURY: "CONTINGENCY", tp.PRO_BONO: "PRO_BONO",
}


def _matters() -> list[MatterInfo]:
    result: list[MatterInfo] = []
    for n, area in enumerate(TEAMS):
        for i in range(3):
            opened = CAL.H + timedelta(days=40 * i)
            closed = CAL.offset(-200) if (area == tp.CIVIL and i == 2) else None
            result.append(
                MatterInfo(f"2025-{n:04d}-{i + 1:03d}", area, ARRANGEMENT[area], opened, closed, TEAMS[area])
            )
    return result


MATTERS = _matters()
BY_KEY = {m.key: m for m in MATTERS}
BANNED = ("work on file", "attention to", "review file")
RANGES = {
    "MANAGING_PARTNER": ((3, 7), (300, 480), (10, 20)),
    "PARTNER": ((3, 7), (300, 480), (10, 20)),
    "OF_COUNSEL": ((2, 4), (120, 300), (5, 10)),
    "ASSOCIATE": ((4, 8), (360, 540), (5, 15)),
    "PARALEGAL": ((4, 8), (300, 450), (10, 20)),
    "LAW_CLERK": ((2, 5), (180, 300), (20, 30)),
}


@pytest.fixture(scope="module")
def plans() -> list[EntryPlan]:
    return plan_time(SEED, CAL, TIMEKEEPERS, MATTERS)


def _by_day(plans: list[EntryPlan], released: bool) -> dict[tuple[str, date], list[EntryPlan]]:
    grouped: dict[tuple[str, date], list[EntryPlan]] = defaultdict(list)
    for p in plans:
        if p.released == released:
            grouped[(p.timekeeper, p.entry_date)].append(p)
    return grouped


def test_daily_ranges_per_role(plans: list[EntryPlan]) -> None:
    grouped = _by_day(plans, True)
    checked = 0
    for (key, _day), entries in grouped.items():
        if any(e.showcase for e in entries):
            continue
        (lo_n, hi_n), (lo_m, hi_m), (lo_s, hi_s) = RANGES[ROLE[key]]
        total = sum(e.minutes for e in entries)
        non_billable = sum(e.minutes for e in entries if not e.is_billable)
        assert lo_n <= len(entries) <= hi_n
        assert lo_m <= total <= hi_m
        assert lo_s * total <= 100 * non_billable <= hi_s * total
        checked += 1
    assert checked > 3000


def test_every_timekeeper_works_every_eligible_day(plans: list[EntryPlan]) -> None:
    grouped = _by_day(plans, True)
    days = [d for d in CAL.history_work_days() if d <= CAL.offset(-2)]
    for tk in TIMEKEEPERS:
        for day in days:
            if tk.key == "GA" and day.weekday() not in (1, 2, 3):
                continue
            if tk.key == "OM" and day.weekday() not in (0, 2, 4):
                continue
            assert (tk.key, day) in grouped, (tk.key, day)


def test_ashby_and_marsh_weekdays(plans: list[EntryPlan]) -> None:
    released = [p for p in plans if p.released]
    assert {p.entry_date.weekday() for p in released if p.timekeeper == "GA"} == {1, 2, 3}
    assert {p.entry_date.weekday() for p in released if p.timekeeper == "OM"} == {0, 2, 4}


def test_dates_and_release_state(plans: list[EntryPlan]) -> None:
    for p in plans:
        if p.released:
            assert CAL.H <= p.entry_date <= CAL.offset(-2)
            assert is_work_day(p.entry_date)
        else:
            assert p.entry_date in (CAL.offset(-1), CAL.A)


def test_drafts(plans: list[EntryPlan]) -> None:
    grouped = _by_day(plans, False)
    for tk in TIMEKEEPERS:
        yesterday = grouped[(tk.key, CAL.offset(-1))]
        today = grouped[(tk.key, CAL.A)]
        assert 3 <= len(yesterday) <= 6 and 180 <= sum(e.minutes for e in yesterday) <= 420
        assert 1 <= len(today) <= 3 and 30 <= sum(e.minutes for e in today) <= 150


def test_drafts_on_weekend_yesterday() -> None:
    cal = DemoCalendar(date(2026, 11, 16))  # Monday, so A-1 is a Sunday
    result = plan_time(SEED, cal, TIMEKEEPERS, MATTERS)
    sunday = [p for p in result if p.entry_date == cal.offset(-1)]
    assert {p.timekeeper for p in sunday} == {t.key for t in TIMEKEEPERS}
    assert all(not p.released for p in sunday)


def test_matters_open_and_on_team(plans: list[EntryPlan]) -> None:
    for p in plans:
        matter = BY_KEY[p.matter]
        assert p.timekeeper in matter.team
        assert matter.opened <= p.entry_date
        assert matter.closed is None or matter.closed >= p.entry_date
    keys = {(p.timekeeper, BY_KEY[p.matter].team[0] == p.timekeeper) for p in plans}
    assert ("EV", True) in keys and ("DO", False) in keys


def test_pro_bono_is_billable(plans: list[EntryPlan]) -> None:
    pro_bono = [p for p in plans if BY_KEY[p.matter].practice_area == tp.PRO_BONO]
    assert pro_bono and all(p.is_billable for p in pro_bono)


def test_codes_by_area(plans: list[EntryPlan]) -> None:
    for p in plans:
        area = BY_KEY[p.matter].practice_area
        if p.showcase:
            continue
        if area in (tp.CIVIL, tp.EMPLOYMENT, tp.INSURANCE):
            assert p.task_code and p.task_code.startswith("L")
            assert p.activity_code and p.activity_code.startswith("A")
        elif area in (tp.COMMERCIAL, tp.ESTATE, tp.PRO_BONO):
            assert p.task_code is None and p.activity_code is None


def test_template_counts() -> None:
    for area in (tp.CIVIL, tp.COMMERCIAL, tp.ESTATE, tp.EMPLOYMENT, tp.INSURANCE, tp.INJURY, tp.PRO_BONO):
        assert len(tp.TEMPLATES[area]) >= 25
        for text, _task, _activity in tp.TEMPLATES[area]:
            assert ";" not in text


def test_clean_narratives(plans: list[EntryPlan]) -> None:
    rules = list(harborline_example().rules) + list(sales_demo_extras())
    for p in plans:
        if p.showcase:
            continue
        lowered = p.narrative.lower()
        assert not any(b in lowered for b in BANNED)
        assert ";" not in p.narrative
        assert "{" not in p.narrative
        if p.is_travel:
            assert p.narrative.startswith("Travel to/from ")
        draft = EntryDraft(p.narrative, p.minutes, p.minutes, "associate", p.task_code, p.activity_code,
                           p.is_travel)
        area = BY_KEY[p.matter].practice_area
        for rule in rules:
            if rule.rule_id == "require_codes" and area not in tp.CODED_AREAS:
                continue
            if rule.rule_id == "non_billable_activity" and area != tp.INSURANCE:
                continue
            if rule.rule_id == "max_minutes_per_entry" and area != tp.INSURANCE:
                continue
            flags = [f for f in rule.evaluate(draft) if f.severity != "ADJUST"]
            assert not flags, (p, flags)


def test_insurance_has_no_internal_conferences(plans: list[EntryPlan]) -> None:
    for p in plans:
        if BY_KEY[p.matter].practice_area == tp.INSURANCE and not p.showcase:
            assert p.activity_code != "A105"
            assert p.minutes <= 480


def test_showcase_entries(plans: list[EntryPlan]) -> None:
    showcase = [p for p in plans if p.showcase is not None]
    assert len(showcase) == 4
    assert {p.showcase for p in showcase} == {"S4"}
    assert len({p.matter for p in showcase}) == 1
    assert BY_KEY[showcase[0].matter].practice_area == tp.INSURANCE
    for p in showcase:
        assert CAL.M1 <= p.entry_date <= month_end(CAL.M1)
        assert p.released and p.is_billable
    assert sum(";" in p.narrative for p in showcase) == 1
    assert sum(p.task_code is None for p in showcase) == 1
    assert sum(p.minutes == 540 for p in showcase) == 1
    assert sum(p.activity_code == "A105" for p in showcase) == 1
    flagged = set()
    for p in showcase:
        draft = EntryDraft(p.narrative, p.minutes, p.minutes, "partner", p.task_code, p.activity_code)
        ids = {f.rule_id for rule in harborline_example().rules for f in rule.evaluate(draft)}
        ids.discard("rate_cap_partner")
        assert len(ids) == 1, (p, ids)
        flagged |= ids
    assert flagged == {"block_billing", "require_codes", "max_minutes_per_entry", "non_billable_activity"}


def test_odd_minutes_and_travel(plans: list[EntryPlan]) -> None:
    released = [p for p in plans if p.released]
    odd = sum(p.minutes % 6 != 0 for p in released) / len(released)
    assert 0.10 <= odd <= 0.30
    assert all(p.minutes > 0 for p in plans)
    litigation = [p for p in released if BY_KEY[p.matter].practice_area in tp.CODED_AREAS]
    travel = sum(p.minutes for p in litigation if p.is_travel) / sum(p.minutes for p in litigation)
    assert 0.005 <= travel <= 0.05


def test_suggestions() -> None:
    suggestions = plan_suggestions(SEED, CAL, TIMEKEEPERS, MATTERS)
    tz = ZoneInfo("America/New_York")
    for tk in TIMEKEEPERS:
        mine = [s for s in suggestions if s.timekeeper == tk.key]
        calendar_count = sum(s.source == "CALENDAR" for s in mine)
        email_count = sum(s.source == "EMAIL" for s in mine)
        assert (calendar_count, email_count) == ((4, 2) if tk.key == "EV" else (2, 1))
    for s in suggestions:
        assert 4 <= s.measured_minutes <= 95
        assert s.occurred_at.astimezone(tz).date() == CAL.A
        assert s.title and s.suggested_narrative and "{" not in s.title
        matter = BY_KEY[s.matter]
        assert s.timekeeper in matter.team
        if matter.practice_area in tp.CODED_AREAS:
            assert s.suggested_task_code and s.suggested_activity_code
        else:
            assert s.suggested_task_code is None


def test_determinism(plans: list[EntryPlan]) -> None:
    assert plan_time(SEED, CAL, TIMEKEEPERS, list(reversed(MATTERS))) == plans
    assert plan_time(SEED + 1, CAL, TIMEKEEPERS, MATTERS) != plans
    first = plan_suggestions(SEED, CAL, TIMEKEEPERS, MATTERS)
    assert plan_suggestions(SEED, CAL, list(reversed(TIMEKEEPERS)), MATTERS) == first
    assert plan_suggestions(SEED + 1, CAL, TIMEKEEPERS, MATTERS) != first


def test_no_database_imports() -> None:
    tree = ast.parse(inspect.getsource(tp))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    assert not any(n.startswith(("sqlalchemy", "aegis.db", "aegis.models", "psycopg")) for n in names)
