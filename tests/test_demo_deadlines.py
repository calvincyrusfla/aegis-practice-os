"""Demo deadlines, events, verifications and calendar (docs/demo-edition.md 7.3 and showcase S7)."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from functools import cache
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from aegis.deadlines.calc import add_court_days, compute_deadlines, is_court_day, next_court_day
from aegis.deadlines.rules import CIRCUIT, TRIAL_DATE
from aegis.demo.clients import ClientsData, build_clients
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar, local_instant
from aegis.demo.deadline_history import OVERRIDE_REASON, DeadlineData, build_deadline_history
from aegis.demo.people import PeopleData, build_people
from aegis.demo.time_data import build_time

Row = dict[str, Any]
Built = tuple[DemoCalendar, PeopleData, ClientsData, DeadlineData]

SEED = 2026
SATURDAY = date(2026, 11, 14)
ANCHORS = (date(2026, 11, 13), date(2026, 11, 30), date(2026, 12, 1), date(2027, 1, 4), SATURDAY)
ANCHOR = ANCHORS[0]
ZONE = ZoneInfo(FIRM_TIMEZONE)


@cache
def built(anchor: date) -> Built:
    calendar = DemoCalendar(anchor)
    people = build_people(SEED, calendar)
    clients = build_clients(SEED, calendar, people)
    time_data = build_time(SEED, calendar, people, clients)
    return calendar, people, clients, build_deadline_history(SEED, calendar, people, clients, time_data)


def _name_to_id(people: PeopleData) -> dict[str, Any]:
    return {user["full_name"]: user["user_id"] for user in people.users}


def _due(data: DeadlineData, day: date) -> list[Row]:
    return [d for d in data.deadlines if d["due_date"] == day]


def _s7(data: DeadlineData) -> tuple[Row, list[Row]]:
    trials = [e for e in data.matter_events if e["event_type"] == TRIAL_DATE]
    assert len(trials) == 1
    return trials[0], [d for d in data.deadlines if d["event_id"] == trials[0]["event_id"]]


def test_build_is_deterministic() -> None:
    calendar, people, clients, first = built(ANCHOR)
    time_data = build_time(SEED, calendar, people, clients)
    assert build_deadline_history(SEED, calendar, people, clients, time_data) == first


@pytest.mark.parametrize("anchor", ANCHORS)
def test_section_7_3_deadlines(anchor: date) -> None:
    _, people, clients, data = built(anchor)
    ids = _name_to_id(people)
    wall_users = {(w["matter_id"], w["user_id"]) for w in clients.ethical_walls}
    area = {m["matter_id"]: m["practice_area"] for m in clients.matters}
    expected = (
        (anchor, "Response to motion to compel due", "General civil litigation", "Daniel Okafor"),
        (
            next_court_day(anchor + timedelta(days=3)),
            "Expert witness disclosure due",
            "Employment",
            "Priya Raman",
        ),
        (
            next_court_day(anchor + timedelta(days=6)),
            "Answer to amended complaint due",
            "Insurance defense",
            "Samuel Brandt",
        ),
    )
    fixed: list[Row] = []
    for day, title, practice_area, person in expected:
        (row,) = [d for d in _due(data, day) if d["title"] == title]
        fixed.append(row)
        assert row["status"] == "OPEN"
        assert row["assigned_to"] == ids[person]
        assert area[row["matter_id"]] == practice_area
        assert (row["matter_id"], row["assigned_to"]) not in wall_users
    motion, expert, amended = fixed
    assert (motion["source"] == "RULE") == is_court_day(anchor)
    assert expert["source"] == "MANUAL"
    assert amended["source"] == "RULE"
    assert expert["verification_status"] == "UNVERIFIED"

    _, s7 = _s7(data)
    s7_ids = {d["deadline_id"] for d in s7} | {d["deadline_id"] for d in fixed}
    others = [d for d in data.deadlines if d["deadline_id"] not in s7_ids]
    upcoming = [d for d in others if d["status"] == "OPEN" and d["due_date"] >= anchor + timedelta(days=7)]
    assert len(upcoming) == 25
    assert all(d["due_date"] <= anchor + timedelta(days=120) for d in upcoming)
    assert all(area[d["matter_id"]] != "Commercial transactions" for d in upcoming)
    assert Counter(d["verification_status"] for d in upcoming) == {
        "VERIFIED": 19,
        "UNVERIFIED": 5,
        "DISPUTED": 1,
    }
    assert 6 <= sum(d["source"] == "RULE" for d in upcoming) <= 11
    past = [d for d in others if d["due_date"] < anchor]
    assert len(past) == 120
    assert all(d["status"] == "COMPLETE" and d["verification_status"] == "VERIFIED" for d in past)
    assert 30 <= sum(d["source"] == "RULE" for d in past) <= 50
    assert len(data.deadlines) == 3 + 25 + 7 + 120
    assert min(d["due_date"] for d in past) >= DemoCalendar(anchor).H


@pytest.mark.parametrize("anchor", [*ANCHORS, date(2026, 11, 20)])
def test_only_the_deadline_due_today_may_fall_on_a_non_court_day(anchor: date) -> None:
    _, _, _, data = built(anchor)
    off = [d for d in data.deadlines if not is_court_day(d["due_date"])]
    assert all(d["due_date"] == anchor for d in off)


@pytest.mark.parametrize("anchor", ANCHORS)
def test_past_deadlines_complete_on_or_before_due(anchor: date) -> None:
    _, _, _, data = built(anchor)
    done = [d for d in data.deadlines if d["status"] == "COMPLETE"]
    assert len(done) == 122
    for row in done:
        local = row["completed_at"].astimezone(ZONE)
        assert local.date() <= row["due_date"]
        assert (local.hour, local.minute) <= (17, 0)
        assert row["completed_by"] is not None
    assert all(d["completed_at"] is None for d in data.deadlines if d["status"] == "OPEN")


@pytest.mark.parametrize("anchor", ANCHORS)
def test_rule_deadlines_agree_with_the_calculator(anchor: date) -> None:
    _, _, _, data = built(anchor)
    events = {e["event_id"]: e for e in data.matter_events}
    for row in data.deadlines:
        if row["source"] == "MANUAL":
            assert row["event_id"] is None and row["computed_due_date"] is None
            continue
        event = events[row["event_id"]]
        assert event["matter_id"] == row["matter_id"]
        results = compute_deadlines(
            event["court_code"], event["event_type"], event["event_date"], event["subject"]
        )
        computed = {c.rule_code: c for c in results}[row["rule_code"]]
        assert row["computed_due_date"] == computed.due_date
        assert row["explanation"] == computed.explanation
        assert row["court_code"] == event["court_code"]
        assert row["due_date"] == computed.due_date or row["override_reason"]


@pytest.mark.parametrize("anchor", ANCHORS)
def test_showcase_s7_trial_cascade(anchor: date) -> None:
    _, _, clients, data = built(anchor)
    trial, s7 = _s7(data)
    first = anchor + timedelta(days=45)
    assert trial["event_date"].weekday() == 0
    assert first <= trial["event_date"] < first + timedelta(days=7)
    assert trial["court_code"] == CIRCUIT
    matter = next(m for m in clients.matters if m["matter_id"] == trial["matter_id"])
    assert matter["practice_area"] == "General civil litigation" and matter["status"] == "OPEN"
    assert len(s7) >= 5
    computed = {c.rule_code: c for c in compute_deadlines(CIRCUIT, TRIAL_DATE, trial["event_date"])}
    changes = {c["deadline_id"]: c for c in data.deadline_changes}
    assert len(changes) == len(data.deadline_changes) == 1
    for row in s7:
        expected = computed[row["rule_code"]]
        assert row["title"] == expected.title
        if row["title"] == "Pretrial conference":
            assert row["due_date"] == add_court_days(expected.due_date, 1)
            assert row["override_reason"] == OVERRIDE_REASON
            assert row["verification_status"] == "UNVERIFIED"
            change = changes[row["deadline_id"]]
            assert (change["old_due_date"], change["new_due_date"]) == (
                expected.due_date,
                row["due_date"],
            )
            assert change["reason"] == "OVERRIDE"
        else:
            assert row["due_date"] == expected.due_date
            assert row["verification_status"] == "VERIFIED"
        assert (row["status"] == "COMPLETE") == (row["due_date"] < anchor)
    hearings = [
        e
        for e in data.calendar_events
        if e["kind"] == "HEARING" and e["matter_id"] == trial["matter_id"]
    ]
    pretrial = next(d for d in s7 if d["title"] == "Pretrial conference")
    assert any(h["starts_at"].astimezone(ZONE).date() == pretrial["due_date"] for h in hearings)


@pytest.mark.parametrize("anchor", ANCHORS)
def test_verifier_differs_from_calculator(anchor: date) -> None:
    _, people, clients, data = built(anchor)
    by_id = {d["deadline_id"]: d for d in data.deadlines}
    role_of = {u["user_id"]: u["full_name"] for u in people.users}
    team = {(t["matter_id"], t["user_id"]) for t in clients.matter_team}
    doers = {"Daniel Okafor", "Priya Raman", "Samuel Brandt", "Lucia Ferreira"}
    doers |= {"Maya Chen", "Jordan Pike", "Rosa Delgado"}
    assert len(data.deadline_verifications) == len(
        [d for d in data.deadlines if d["verification_status"] != "UNVERIFIED"]
    )
    for verification in data.deadline_verifications:
        deadline = by_id[verification["deadline_id"]]
        assert verification["verified_by"] != deadline["calculated_by"]
        assert (deadline["matter_id"], verification["verified_by"]) in team
        if verification["outcome"] == "CONFIRMED":
            assert verification["checked_due_date"] == deadline["due_date"]
        else:
            assert verification["note"]
        assert verification["verified_at"] > deadline["created_at"]
    for deadline in data.deadlines:
        assert role_of[deadline["calculated_by"]] in doers
        assert (deadline["matter_id"], deadline["calculated_by"]) in team
        assert (deadline["matter_id"], deadline["assigned_to"]) in team


@pytest.mark.parametrize("anchor", ANCHORS)
def test_calendar_events_and_sync_log(anchor: date) -> None:
    _, _, _, data = built(anchor)
    events = data.calendar_events
    assert all(e["ends_at"] >= e["starts_at"] for e in events)
    kinds = Counter(e["kind"] for e in events)
    assert set(kinds) <= {"HEARING", "MEETING", "CALL"}
    assert len(events) >= 30 + 1
    low = local_instant(anchor - timedelta(days=14), 0, 0)
    high = local_instant(anchor + timedelta(days=31), 0, 0)
    extras = [e for e in events if e["title"] != "Pretrial conference"]
    assert sum(e["starts_at"].astimezone(ZONE).date() == anchor for e in extras) >= 1
    assert all(low <= e["starts_at"] < high for e in extras)
    logged = Counter(row["object_kind"] for row in data.calendar_sync_log)
    assert logged == {
        "DEADLINE": len(data.deadlines),
        "MATTER_EVENT": len(data.matter_events),
        "CALENDAR_EVENT": len(events),
    }
    assert all(r["action"] == "CREATE" and r["provider"] == "SIMULATED" for r in data.calendar_sync_log)
    created = {
        **{d["deadline_id"]: d["created_at"] for d in data.deadlines},
        **{e["event_id"]: e["created_at"] for e in data.matter_events},
        **{e["calendar_event_id"]: e["created_at"] for e in events},
    }
    assert all(created[r["object_id"]] == r["logged_at"] for r in data.calendar_sync_log)


@pytest.mark.parametrize("anchor", ANCHORS)
def test_nothing_is_created_after_the_anchor(anchor: date) -> None:
    _, _, _, data = built(anchor)
    limit = local_instant(anchor + timedelta(days=1), 0, 0)
    for table in (data.deadlines, data.matter_events, data.calendar_events):
        assert all(row["created_at"] < limit for row in table)
    assert all(row["logged_at"] < limit for row in data.calendar_sync_log)
    assert all(v["verified_at"] < limit for v in data.deadline_verifications)
    assert all(c["changed_at"] < limit for c in data.deadline_changes)
    assert all(d["completed_at"] < limit for d in data.deadlines if d["completed_at"])
    for event in data.matter_events:
        assert event["event_type"] == TRIAL_DATE or event["event_date"] <= anchor
