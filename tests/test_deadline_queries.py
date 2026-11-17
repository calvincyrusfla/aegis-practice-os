"""DeadlineQueries on the generated demo: lists, filters, details, walls and team limits.

Runs on a fresh demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import dataclasses
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.deadlines.queries import Deadline, DeadlineQueries
from aegis.deadlines.rules import COURTS
from aegis.demo.deadline_history import OVERRIDE_REASON
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
LABEL = "Sample rules (demo)"
MISSING = UUID("00000000-0000-7000-8000-000000000001")


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_deadline_queries_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        engine: Engine | None = None
        try:
            upgrade_head(url)
            engine = make_engine(url)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "users": users,
        }


@contextmanager
def _as(world: dict[str, Any], name: str = "Eleanor Vance") -> Iterator[DeadlineQueries]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield DeadlineQueries(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _owner(world: dict[str, Any], sql: str, **params: Any) -> list[Any]:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Deadline query test setup', true)"))
        result = conn.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


def _trial(world: dict[str, Any]) -> tuple[UUID, UUID]:
    ((event_id, matter_id),) = _owner(
        world, "SELECT event_id, matter_id FROM matter_events WHERE event_type = 'TRIAL_DATE'"
    )
    return event_id, matter_id


def _assert_filled(deadline: Deadline) -> None:
    for field in dataclasses.fields(Deadline):
        assert getattr(deadline, field.name) != "None", field.name
    assert deadline.matter_number and deadline.matter_title and deadline.client_name
    assert deadline.calculated_by_name
    if deadline.source == "RULE":
        assert deadline.rules_label == LABEL
        assert deadline.court_code is not None
        assert deadline.court_name == COURTS[deadline.court_code]
        assert deadline.event_type is not None and deadline.rule_code is not None
    else:
        assert deadline.rules_label is None
        assert deadline.court_name is None and deadline.event_type is None
    if deadline.assigned_to is not None:
        assert deadline.assigned_to_name
    assert (deadline.completed_by_name is not None) == (deadline.status == "COMPLETE")
    verified = deadline.verification_status != "UNVERIFIED"
    assert (deadline.last_verified_by_name is not None) == verified
    assert (deadline.last_verified_at is not None) == verified


def test_section_7_3_deadlines_by_date_range(world: dict[str, Any]) -> None:
    trial_event, _ = _trial(world)
    with _as(world) as q:
        rows = q.list_deadlines(date_from=ANCHOR, date_to=ANCHOR + timedelta(days=6))
    assert rows
    assert all(ANCHOR <= d.due_date <= ANCHOR + timedelta(days=6) for d in rows)
    assert [(d.due_date, d.title) for d in rows] == sorted((d.due_date, d.title) for d in rows)
    for row in rows:
        _assert_filled(row)
    found = [
        (d.due_date - ANCHOR, d.title, d.assigned_to_name, d.status)
        for d in rows
        if d.event_id != trial_event
    ]
    assert found == [
        (timedelta(days=0), "Response to motion to compel due", "Daniel Okafor", "OPEN"),
        (timedelta(days=3), "Expert witness disclosure due", "Priya Raman", "OPEN"),
        (timedelta(days=6), "Answer to amended complaint due", "Samuel Brandt", "OPEN"),
    ]
    expert = next(d for d in rows if d.title == "Expert witness disclosure due")
    assert expert.source == "MANUAL" and expert.verification_status == "UNVERIFIED"
    assert expert.rules_label is None


def test_filters_by_status_assignee_and_verification(world: dict[str, Any]) -> None:
    samuel = world["users"]["Samuel Brandt"]
    with _as(world) as q:
        everything = q.list_deadlines()
        complete = q.list_deadlines(status="COMPLETE")
        mine = q.list_deadlines(assigned_to=samuel)
        disputed = q.list_deadlines(verification_status="DISPUTED")
        unverified = q.list_deadlines(verification_status="UNVERIFIED", status="OPEN")
        assert _code(lambda: q.list_deadlines(status="DONE")) == "INVALID_FILTER"
        assert _code(lambda: q.list_deadlines(verification_status="MAYBE")) == "INVALID_FILTER"
        before = ANCHOR - timedelta(days=1)
        assert _code(lambda: q.list_deadlines(date_from=ANCHOR, date_to=before)) == "INVALID_RANGE"
    assert len(everything) == 3 + 25 + 7 + 120
    keys = [(d.due_date, d.title) for d in everything]
    assert keys == sorted(keys)
    for row in everything:
        _assert_filled(row)
    assert len(complete) == 122 and all(d.status == "COMPLETE" for d in complete)
    assert mine and all(d.assigned_to == samuel for d in mine)
    assert all(d.assigned_to_name == "Samuel Brandt" for d in mine)
    assert "Answer to amended complaint due" in {d.title for d in mine}
    assert len(disputed) == 1 and disputed[0].verification_status == "DISPUTED"
    assert disputed[0].last_verified_by_name is not None
    assert len(unverified) == 5 + 1 + 1
    assert {"Expert witness disclosure due", "Pretrial conference"} <= {d.title for d in unverified}


def test_trial_event_and_pretrial_override(world: dict[str, Any]) -> None:
    event_id, matter_id = _trial(world)
    ((expected_count,),) = _owner(
        world,
        "SELECT count(*) FROM deadlines WHERE event_id = :e AND source = 'RULE' AND status = 'OPEN'",
        e=event_id,
    )
    with _as(world) as q:
        events = q.list_events(matter_id)
        on_matter = q.list_deadlines(matter_id=matter_id)
        pretrial_row = next(d for d in on_matter if d.title == "Pretrial conference")
        detail = q.get_deadline(pretrial_row.deadline_id)
        assert _code(lambda: q.list_events(MISSING)) == "MATTER_NOT_FOUND"
        assert _code(lambda: q.get_deadline(MISSING)) == "DEADLINE_NOT_FOUND"
    trial = next(e for e in events if e.event_type == "TRIAL_DATE")
    assert trial.event_id == event_id and trial.matter_id == matter_id
    assert trial.deadline_count == expected_count and expected_count >= 1
    assert trial.court_name == "Bayview County Circuit Court"
    assert trial.rules_label == LABEL and trial.subject is None
    assert [e.event_date for e in events] == sorted(e.event_date for e in events)
    assert all(d.matter_id == matter_id for d in on_matter)
    _assert_filled(detail)
    assert detail.source == "RULE" and detail.event_id == event_id
    assert detail.override_reason == OVERRIDE_REASON
    assert detail.computed_due_date is not None and detail.due_date != detail.computed_due_date
    assert detail.verification_status == "UNVERIFIED" and detail.verifications == []
    (change,) = detail.changes
    assert change.reason == "OVERRIDE" and change.note == OVERRIDE_REASON
    assert (change.old_due_date, change.new_due_date) == (detail.computed_due_date, detail.due_date)
    assert change.changed_by_name == detail.calculated_by_name


def test_verifications_on_a_past_deadline(world: dict[str, Any]) -> None:
    with _as(world) as q:
        past = q.list_deadlines(date_to=ANCHOR - timedelta(days=1), status="COMPLETE")
        detail = q.get_deadline(past[0].deadline_id)
    _assert_filled(detail)
    assert detail.status == "COMPLETE" and detail.completed_at is not None
    assert detail.completed_by_name is not None
    (check,) = detail.verifications
    assert check.outcome == "VERIFIED" and check.note is None
    assert check.checked_due_date == detail.due_date
    assert check.verified_by_name and check.verified_by_name != detail.calculated_by_name
    assert detail.last_verified_by_name == check.verified_by_name
    assert detail.last_verified_at == check.verified_at
    assert detail.verification_status == "VERIFIED"


def test_a_role_without_view_all_matters_sees_only_its_matters(world: dict[str, Any]) -> None:
    daniel = world["users"]["Daniel Okafor"]
    team = {
        row[0] for row in _owner(world, "SELECT matter_id FROM matter_team WHERE user_id = :u", u=daniel)
    }
    with _as(world) as q:
        everything = q.list_deadlines()
    with _as(world, "Hannah Kerr") as q:
        assert len(q.list_deadlines()) == len(everything)
    outside = next(d for d in everything if d.matter_id not in team)
    with _as(world, "Daniel Okafor") as q:
        visible = q.list_deadlines()
        assert _code(lambda: q.get_deadline(outside.deadline_id)) == "DEADLINE_NOT_FOUND"
        assert _code(lambda: q.list_events(outside.matter_id)) == "MATTER_NOT_FOUND"
        assert _code(lambda: q.list_deadlines(matter_id=outside.matter_id)) == "MATTER_NOT_FOUND"
    assert visible and all(d.matter_id in team for d in visible)
    expected = [d.deadline_id for d in everything if d.matter_id in team]
    assert [d.deadline_id for d in visible] == expected


def test_samuel_brandt_cannot_see_the_walled_ostrander_matter(world: dict[str, Any]) -> None:
    samuel = world["users"]["Samuel Brandt"]
    ((walled,),) = _owner(world, "SELECT matter_id FROM ethical_walls WHERE user_id = :u", u=samuel)
    ((deadline_id,),) = _owner(
        world,
        "INSERT INTO deadlines (firm_id, matter_id, title, due_date, source, calculated_by) "
        "VALUES (:f, :m, 'Wall test filing', DATE '2030-01-15', 'MANUAL', :c) RETURNING deadline_id",
        f=world["firm_id"],
        m=walled,
        c=world["users"]["Eleanor Vance"],
    )
    with _as(world) as q:
        seen = q.get_deadline(deadline_id)
    _assert_filled(seen)
    assert seen.client_name == "Ostrander Marine Supply"
    assert seen.rules_label is None and seen.assigned_to_name is None
    with _as(world, "Samuel Brandt") as q:
        rows = q.list_deadlines()
        assert _code(lambda: q.get_deadline(deadline_id)) == "DEADLINE_NOT_FOUND"
        assert _code(lambda: q.list_deadlines(matter_id=walled)) == "MATTER_NOT_FOUND"
        assert _code(lambda: q.list_events(walled)) == "MATTER_NOT_FOUND"
    assert rows and all(d.matter_id != walled for d in rows)
    assert "Answer to amended complaint due" in {d.title for d in rows}
