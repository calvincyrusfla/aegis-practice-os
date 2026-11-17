"""Calendar JSON API, driven through TestClient on a demo database."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import calendar as calendar_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

NO_WALL = "NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id)"


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[Callable[[str | None], TestClient]]:
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str | None) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(calendar_router.router)
            client = stack.enter_context(TestClient(app))
            if role_key is not None:
                options = client.get("/api/demo/sign-in-options").json()["options"]
                user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
                assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _fails(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _open_matter(world: Engine) -> str:
    sql = (
        f"SELECT m.matter_id FROM matters m WHERE m.status = 'OPEN' AND {NO_WALL} "
        "ORDER BY m.matter_number"
    )
    with world.connect() as conn:
        return str(conn.execute(text(sql)).scalars().first())


def _event(title: str, **extra: Any) -> dict[str, Any]:
    return {
        "kind": "HEARING",
        "title": title,
        "starts_at": "2026-12-03T15:00:00Z",
        "ends_at": "2026-12-03T16:00:00Z",
        "location": "Courtroom 4",
        **extra,
    }


def _log_for(client: TestClient, event_id: str) -> list[str]:
    log = _ok(client.get("/api/calendar/sync-log?limit=200"))
    return [e["action"] for e in log["entries"] if e["object_id"] == event_id]


def test_requires_a_session(sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in(None)
    assert client.get("/api/calendar?from=2026-12-01&to=2026-12-31").status_code == 401
    assert client.post("/api/calendar-events", json=_event("Hearing")).status_code == 401
    assert client.patch(f"/api/calendar-events/{uuid4()}", json={"title": "x"}).status_code == 401
    assert client.delete(f"/api/calendar-events/{uuid4()}").status_code == 401
    assert client.get("/api/calendar/sync-log").status_code == 401


def test_month_has_trigger_and_deadlines(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    sql = (
        "SELECT e.event_id, e.event_date FROM matter_events e JOIN matters m ON m.matter_id = e.matter_id "
        f"WHERE {NO_WALL} AND EXISTS (SELECT 1 FROM deadlines d WHERE d.event_id = e.event_id) "
        "ORDER BY e.event_date DESC, e.event_id"
    )
    with world.connect() as conn:
        found = conn.execute(text(sql)).first()
    assert found is not None
    first = found.event_date.replace(day=1)
    last = first + timedelta(days=90)

    client = sign_in("MANAGING_PARTNER")
    path = f"/api/calendar?from={first.isoformat()}&to={last.isoformat()}&scope=all"
    month = _ok(client.get(path))
    assert month["rules_label"] == "Sample rules (demo)" and month["firm_timezone"]
    items = month["items"]
    assert str(found.event_id) in {i["id"] for i in items if i["kind"] == "TRIGGER"}
    assert any(i["kind"] == "DEADLINE" for i in items)
    assert [i["date"] for i in items] == sorted(i["date"] for i in items)
    assert all(first.isoformat() <= i["date"] <= last.isoformat() for i in items)
    sample = next(i for i in items if i["kind"] == "DEADLINE")
    wanted = {"matter_number", "verification_status", "assigned_to_name", "kind_detail", "location"}
    assert wanted <= set(sample)

    associate = sign_in("ASSOCIATE")
    mine = _ok(associate.get(path.replace("scope=all", "scope=mine")))["items"]
    default = _ok(associate.get(path.replace("&scope=all", "")))["items"]
    everything = _ok(associate.get(path))["items"]
    assert mine == default and len(mine) <= len(everything)
    assert {i["id"] for i in mine} <= {i["id"] for i in everything}
    assert len({i["assigned_to_name"] for i in mine if i["kind"] == "DEADLINE"}) <= 1


def test_range_and_scope_errors(sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    start = date(2026, 1, 1)
    edge = (start + timedelta(days=120)).isoformat()
    _ok(client.get(f"/api/calendar?from=2026-01-01&to={edge}"))
    too_long = (start + timedelta(days=121)).isoformat()
    _fails(client.get(f"/api/calendar?from=2026-01-01&to={too_long}"), 400, "RANGE_TOO_LONG")
    _fails(client.get("/api/calendar?from=2026-12-31&to=2026-12-01"), 400, "INVALID_RANGE")
    _fails(client.get("/api/calendar?from=2026-12-01"), 400, "INVALID_RANGE")
    _fails(client.get("/api/calendar?from=2026-12-01&to=2026-12-31&scope=team"), 400, "INVALID_SCOPE")
    _fails(client.get("/api/calendar?from=soon&to=2026-12-31"), 400, "INVALID_DATE")


def test_event_lifecycle_and_sync_log(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    matter_id = _open_matter(world)
    made = _ok(client.post("/api/calendar-events", json=_event("Motion hearing", matter_id=matter_id)))
    event_id = made["calendar_event_id"]
    assert made["kind"] == "HEARING" and made["matter_id"] == matter_id and made["matter_number"]
    assert made["starts_at"] == "2026-12-03T15:00:00Z" and made["owner_name"] and made["all_day"] is False
    assert _log_for(client, event_id) == ["CREATE"]

    day = _ok(client.get("/api/calendar?from=2026-12-01&to=2026-12-31&scope=mine"))["items"]
    shown = next(i for i in day if i["id"] == event_id)
    assert shown["kind"] == "EVENT" and shown["kind_detail"] == "HEARING"
    assert shown["location"] == "Courtroom 4" and shown["starts_at"] == "2026-12-03T15:00:00Z"

    edit = {"title": "Moved hearing", "kind": "CALL"}
    changed = _ok(client.patch(f"/api/calendar-events/{event_id}", json=edit))
    assert changed["title"] == "Moved hearing" and changed["kind"] == "CALL"
    assert changed["location"] == "Courtroom 4" and changed["matter_id"] == matter_id
    off = _ok(client.patch(f"/api/calendar-events/{event_id}", json={"matter_id": None}))
    assert off["matter_id"] is None and off["matter_number"] is None
    assert _log_for(client, event_id) == ["UPDATE", "UPDATE", "CREATE"]

    page = _ok(client.get("/api/calendar/sync-log?limit=1&offset=0"))
    assert len(page["entries"]) == 1 and page["total"] >= 3
    assert {"log_id", "object_kind", "object_id", "action", "summary", "provider", "logged_at"} <= set(
        page["entries"][0]
    )
    _fails(client.get("/api/calendar/sync-log?limit=0"), 400, "INVALID_RANGE")
    _fails(client.get("/api/calendar/sync-log?offset=-1"), 400, "INVALID_RANGE")

    gone = client.delete(f"/api/calendar-events/{event_id}")
    assert gone.status_code == 204 and gone.content == b""
    assert _log_for(client, event_id)[0] == "DELETE"
    day = _ok(client.get("/api/calendar?from=2026-12-01&to=2026-12-31&scope=mine"))["items"]
    assert event_id not in {i["id"] for i in day}


def test_event_errors_and_ownership(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    partner = sign_in("MANAGING_PARTNER")
    _fails(partner.post("/api/calendar-events", json=_event("  ")), 400, "TITLE_REQUIRED")
    _fails(partner.post("/api/calendar-events", json=_event("Hearing", kind="PARTY")), 400, "INVALID_KIND")
    backwards = _event("Hearing", ends_at="2026-12-03T14:00:00Z")
    _fails(partner.post("/api/calendar-events", json=backwards), 400, "INVALID_RANGE")
    unknown_matter = _event("Hearing", matter_id=str(uuid4()))
    _fails(partner.post("/api/calendar-events", json=unknown_matter), 404, "MATTER_NOT_FOUND")

    _fails(partner.delete(f"/api/calendar-events/{uuid4()}"), 404, "CALENDAR_EVENT_NOT_FOUND")
    missing = partner.patch(f"/api/calendar-events/{uuid4()}", json={"title": "x"})
    _fails(missing, 404, "CALENDAR_EVENT_NOT_FOUND")

    own = _ok(partner.post("/api/calendar-events", json=_event("Partner only call", kind="CALL")))
    own_id = own["calendar_event_id"]
    assert own["matter_id"] is None
    associate = sign_in("ASSOCIATE")
    _fails(associate.delete(f"/api/calendar-events/{own_id}"), 404, "CALENDAR_EVENT_NOT_FOUND")
    hijack = associate.patch(f"/api/calendar-events/{own_id}", json={"title": "x"})
    _fails(hijack, 404, "CALENDAR_EVENT_NOT_FOUND")
    still = _ok(partner.get("/api/calendar?from=2026-12-01&to=2026-12-31&scope=mine"))["items"]
    assert own_id in {i["id"] for i in still}
    assert partner.delete(f"/api/calendar-events/{own_id}").status_code == 204
