"""CalendarService on the generated demo: calendar items, calendar events, the sync log and walls.

Runs on a fresh demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.deadlines.calendar_service import CalendarItem, CalendarService
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
LABEL = "Sample rules (demo)"
ZONE = "America/New_York"
MISSING = UUID("00000000-0000-7000-8000-000000000001")


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_calendar_{secrets.token_hex(4)}"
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
        yield {"engine": engine, "firm_id": firm_id, "users": users}


@contextmanager
def _as(world: dict[str, Any], name: str = "Eleanor Vance") -> Iterator[CalendarService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield CalendarService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _owner(world: dict[str, Any], sql: str, **params: Any) -> list[Any]:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Calendar test setup', true)"))
        result = conn.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


def _ids(items: list[CalendarItem], kind: str) -> set[UUID]:
    return {i.id for i in items if i.kind == kind}


def _key(item: CalendarItem) -> tuple[date, int, str, str, str]:
    start = item.starts_at.isoformat() if item.starts_at else ""
    return (item.date, 1 if item.starts_at else 0, start, item.title.lower(), str(item.id))


def _team_matter(world: dict[str, Any], name: str) -> UUID:
    rows = _owner(
        world,
        "SELECT t.matter_id FROM matter_team t JOIN matters m ON m.matter_id = t.matter_id "
        "WHERE t.user_id = :u AND m.status = 'OPEN' "
        "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = t.matter_id) "
        "ORDER BY m.matter_number LIMIT 1",
        u=world["users"][name],
    )
    matter_id: UUID = rows[0][0]
    return matter_id


def test_a_month_of_deadlines_triggers_and_events(world: dict[str, Any]) -> None:
    low, high = ANCHOR - timedelta(days=15), ANCHOR + timedelta(days=15)
    with _as(world) as cal:
        items, zone, label = cal.calendar(low, high)
        assert _code(lambda: cal.calendar(high, low)) == "INVALID_RANGE"
    assert zone == ZONE and label == LABEL
    assert all(low <= i.date <= high for i in items)
    assert [_key(i) for i in items] == sorted(_key(i) for i in items)
    deadline_sql = "SELECT deadline_id FROM deadlines WHERE due_date BETWEEN :a AND :b"
    trigger_sql = "SELECT event_id FROM matter_events WHERE event_date BETWEEN :a AND :b"
    event_sql = (
        "SELECT calendar_event_id FROM calendar_events "
        "WHERE (starts_at AT TIME ZONE :z)::date BETWEEN :a AND :b "
        "AND (matter_id IS NOT NULL OR owner_user_id = :u)"
    )
    deadlines = {r[0] for r in _owner(world, deadline_sql, a=low, b=high)}
    triggers = {r[0] for r in _owner(world, trigger_sql, a=low, b=high)}
    me = world["users"]["Eleanor Vance"]
    events = {r[0] for r in _owner(world, event_sql, z=ZONE, a=low, b=high, u=me)}
    assert deadlines and triggers and events
    assert _ids(items, "DEADLINE") == deadlines
    assert _ids(items, "TRIGGER") == triggers
    assert _ids(items, "EVENT") == events
    for item in items:
        assert item.matter_number and item.matter_title
        if item.kind == "DEADLINE":
            assert item.all_day and item.starts_at is None and item.status and item.source
            assert item.verification_status and item.kind_detail is None
        elif item.kind == "TRIGGER":
            assert item.all_day and item.event_type and item.status is None
        else:
            assert item.kind_detail in ("HEARING", "MEETING", "CALL", "OTHER")
            assert item.starts_at is not None and item.ends_at is not None
            assert item.starts_at.utcoffset() == timedelta(0)


def test_the_s7_trial_date_is_a_trigger(world: dict[str, Any]) -> None:
    ((event_id, matter_id, trial),) = _owner(
        world, "SELECT event_id, matter_id, event_date FROM matter_events WHERE event_type = 'TRIAL_DATE'"
    )
    with _as(world) as cal:
        items = cal.calendar(trial, trial).items
    (item,) = [i for i in items if i.kind == "TRIGGER"]
    assert item.id == event_id and item.matter_id == matter_id and item.date == trial
    assert item.event_type == "TRIAL_DATE" and item.title == "Trial date"


def test_mine_for_daniel_okafor(world: dict[str, Any]) -> None:
    daniel = world["users"]["Daniel Okafor"]
    team = {r[0] for r in _owner(world, "SELECT matter_id FROM matter_team WHERE user_id = :u", u=daniel)}
    owned_sql = "SELECT calendar_event_id FROM calendar_events WHERE owner_user_id = :u"
    owned = {r[0] for r in _owner(world, owned_sql, u=daniel)}
    low, high = ANCHOR - timedelta(days=30), ANCHOR + timedelta(days=30)
    with _as(world, "Daniel Okafor") as cal:
        mine = cal.calendar(low, high, mine=True).items
        everything = cal.calendar(low, high).items
    titles = {(i.title, i.date, i.assigned_to_name) for i in mine if i.kind == "DEADLINE"}
    assert ("Response to motion to compel due", ANCHOR, "Daniel Okafor") in titles
    assert all(i.assigned_to_name == "Daniel Okafor" for i in mine if i.kind == "DEADLINE")
    assert all(i.id in owned for i in mine if i.kind == "EVENT")
    assert all(i.matter_id in team for i in mine if i.kind == "TRIGGER")
    assert {i.id for i in mine} <= {i.id for i in everything}
    assert all(i.matter_id in team for i in everything)


def test_an_event_late_in_the_evening_utc_keeps_its_firm_local_date(world: dict[str, Any]) -> None:
    matter_id = _team_matter(world, "Priya Raman")
    late = datetime(2026, 11, 20, 3, 30, tzinfo=UTC)  # 10:30 PM on 19 November in New York
    with _as(world) as cal:
        end = late + timedelta(hours=1)
        event = cal.add_calendar_event(matter_id, "CALL", "Late call with expert", late, end)
    with _as(world) as cal:
        on_19 = cal.calendar(date(2026, 11, 19), date(2026, 11, 19)).items
        on_20 = cal.calendar(date(2026, 11, 20), date(2026, 11, 20)).items
    (item,) = [i for i in on_19 if i.id == event.calendar_event_id]
    assert item.date == date(2026, 11, 19) and item.starts_at == late
    assert item.kind == "EVENT" and item.kind_detail == "CALL"
    assert event.calendar_event_id not in {i.id for i in on_20}


def test_add_update_delete_write_sync_rows(world: dict[str, Any]) -> None:
    matter_id = _team_matter(world, "Priya Raman")
    start = datetime(2026, 12, 2, 15, 0, tzinfo=UTC)
    with _as(world, "Priya Raman") as cal:
        before = cal.sync_log().total
        early = start - timedelta(hours=1)

        def add(matter: UUID, kind: str, title: str, end: datetime) -> Callable[[], object]:
            return lambda: cal.add_calendar_event(matter, kind, title, start, end)

        assert _code(add(matter_id, "PARTY", "x", start)) == "INVALID_KIND"
        assert _code(add(matter_id, "CALL", " ", start)) == "TITLE_REQUIRED"
        assert _code(add(matter_id, "CALL", "x", early)) == "INVALID_RANGE"
        assert _code(add(MISSING, "CALL", "x", start)) == "MATTER_NOT_FOUND"
        assert _code(lambda: cal.sync_log(limit=0)) == "INVALID_RANGE"
        event = cal.add_calendar_event(
            matter_id, "MEETING", "Witness prep", start, start + timedelta(hours=1), location="Room 2"
        )
    assert event.owner_name == "Priya Raman" and event.matter_id == matter_id and event.matter_number
    assert (event.kind, event.title, event.location) == ("MEETING", "Witness prep", "Room 2")
    assert event.all_day is False
    assert event.starts_at == start
    event_id = event.calendar_event_id
    with _as(world, "Priya Raman") as cal:
        changed = cal.update_calendar_event(event_id, title="Witness preparation", kind="HEARING")
        assert _code(lambda: cal.update_calendar_event(event_id, colour="red")) == "INVALID_FIELD"
    assert (changed.title, changed.kind, changed.location) == ("Witness preparation", "HEARING", "Room 2")
    with _as(world, "Priya Raman") as cal:
        cal.delete_calendar_event(event_id)
        assert _code(lambda: cal.delete_calendar_event(event_id)) == "CALENDAR_EVENT_NOT_FOUND"
        assert _code(lambda: cal.update_calendar_event(event_id, title="x")) == "CALENDAR_EVENT_NOT_FOUND"
    with _as(world, "Priya Raman") as cal:
        page = cal.sync_log(limit=3)
    assert page.total == before + 3
    assert [(e.object_id, e.action) for e in page.entries] == [
        (event_id, "DELETE"),
        (event_id, "UPDATE"),
        (event_id, "CREATE"),
    ]
    assert all(e.object_kind == "CALENDAR_EVENT" and e.provider == "SIMULATED" for e in page.entries)
    assert page.entries[0].summary == "Calendar event deleted: Witness preparation (HEARING) on 2026-12-02"
    assert page.entries[2].summary == "Calendar event created: Witness prep (MEETING) on 2026-12-02"
    gone = _owner(world, "SELECT 1 FROM calendar_events WHERE calendar_event_id = :e", e=event_id)
    assert gone == []
    audited = _owner(
        world,
        "SELECT action FROM audit_log WHERE table_name = 'calendar_events' AND row_id = :r ORDER BY at",
        r=str(event_id),
    )
    assert [r[0] for r in audited] == ["INSERT", "UPDATE", "DELETE"]


def test_another_user_cannot_change_someones_own_event(world: dict[str, Any]) -> None:
    matter_id = _team_matter(world, "Priya Raman")
    start = datetime(2026, 12, 3, 14, 0, tzinfo=UTC)
    with _as(world) as cal:
        on_matter = cal.add_calendar_event(matter_id, "MEETING", "Partner review", start, start)
        private = cal.add_calendar_event(None, "OTHER", "Dentist", start, start, all_day=True)
    assert private.matter_id is None and private.matter_number is None
    with _as(world, "Hannah Kerr") as cal:  # sees every matter, cannot manage deadlines
        on_id, private_id = on_matter.calendar_event_id, private.calendar_event_id
        assert _code(lambda: cal.update_calendar_event(on_id, title="Mine now")) == "PERMISSION_DENIED"
        assert _code(lambda: cal.delete_calendar_event(on_id)) == "PERMISSION_DENIED"
        assert _code(lambda: cal.update_calendar_event(private_id, title="x")) == "CALENDAR_EVENT_NOT_FOUND"
        seen = {i.id for i in cal.calendar(start.date(), start.date()).items}
    assert on_id in seen and private_id not in seen
    with _as(world, "Thomas Whitcombe") as cal:  # manage_deadlines: may change events on a matter
        moved = cal.update_calendar_event(on_id, location="Conference room")
        assert _code(lambda: cal.delete_calendar_event(private_id)) == "CALENDAR_EVENT_NOT_FOUND"
    assert moved.location == "Conference room" and moved.owner_name == "Eleanor Vance"
    with _as(world) as cal:
        mine = cal.calendar(start.date(), start.date(), mine=True).items
    (item,) = [i for i in mine if i.id == private_id]
    assert item.all_day and item.starts_at is None and item.matter_id is None


def test_a_walled_user_sees_nothing_of_the_ostrander_matter(world: dict[str, Any]) -> None:
    samuel = world["users"]["Samuel Brandt"]
    eleanor = world["users"]["Eleanor Vance"]
    ((walled,),) = _owner(world, "SELECT matter_id FROM ethical_walls WHERE user_id = :u", u=samuel)
    day = date(2030, 2, 4)
    ((deadline_id,),) = _owner(
        world,
        "INSERT INTO deadlines (firm_id, matter_id, title, due_date, source, calculated_by) "
        "VALUES (:f, :m, 'Walled calendar filing', :d, 'MANUAL', :c) RETURNING deadline_id",
        f=world["firm_id"],
        m=walled,
        d=day,
        c=eleanor,
    )
    ((trigger_id,),) = _owner(
        world,
        "INSERT INTO matter_events (firm_id, matter_id, event_type, court_code, event_date, subject, "
        "created_by) VALUES (:f, :m, 'MOTION_SERVED', 'WM_CIRCUIT_BAYVIEW', :d, 'motion to strike', :c) "
        "RETURNING event_id",
        f=world["firm_id"],
        m=walled,
        d=day,
        c=eleanor,
    )
    for object_kind, object_id in (("DEADLINE", deadline_id), ("MATTER_EVENT", trigger_id)):
        _owner(
            world,
            "INSERT INTO calendar_sync_log (firm_id, object_kind, object_id, action, summary) "
            "VALUES (:f, :k, :o, 'CREATE', 'Walled test entry')",
            f=world["firm_id"],
            k=object_kind,
            o=object_id,
        )
    start = datetime(2030, 2, 4, 15, 0, tzinfo=UTC)
    with _as(world) as cal:
        kept = cal.add_calendar_event(walled, "HEARING", "Walled hearing", start, start)
        dropped = cal.add_calendar_event(walled, "CALL", "Walled call", start, start)
        cal.update_calendar_event(dropped.calendar_event_id, title="Walled call moved")
    with _as(world) as cal:
        cal.delete_calendar_event(dropped.calendar_event_id)
    hidden = {deadline_id, trigger_id, kept.calendar_event_id, dropped.calendar_event_id}
    with _as(world) as cal:
        assert hidden <= {i.id for i in cal.calendar(day, day).items} | {dropped.calendar_event_id}
        assert hidden <= {e.object_id for e in cal.sync_log(limit=20).entries}
    with _as(world, "Samuel Brandt") as cal:
        items = cal.calendar(ANCHOR - timedelta(days=30), day).items
        page = cal.sync_log(limit=200)
        kept_id = kept.calendar_event_id
        later = start + timedelta(hours=1)
        assert _code(lambda: cal.update_calendar_event(kept_id, title="x")) == "CALENDAR_EVENT_NOT_FOUND"
        assert _code(lambda: cal.delete_calendar_event(kept_id)) == "CALENDAR_EVENT_NOT_FOUND"
        code = _code(lambda: cal.add_calendar_event(walled, "CALL", "x", start, later))
        assert code == "MATTER_NOT_FOUND"
    assert items and all(i.matter_id != walled for i in items)
    assert page.entries and not hidden & {e.object_id for e in page.entries}
