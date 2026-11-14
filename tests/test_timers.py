"""Timer service and API: one running timer, elapsed time, stop into a draft entry, walls."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import timers as timers_router

SECRET = "test-secret-key-for-the-timer-tests"
ANCHOR = date(2026, 11, 13)
ASSOCIATE = "Daniel Okafor"
PARALEGAL = "Maya Chen"


@pytest.fixture(scope="module")
def demo_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_timers_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        engine: Engine | None = None
        try:
            upgrade_head(url)
            engine = make_engine(url)
            generate(engine, seed=2026, anchor=ANCHOR)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _make_app(engine: Engine) -> FastAPI:
    app = FastAPI()
    app.state.settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(timers_router.router)
    return app


def _sign_in(client: TestClient, full_name: str) -> str:
    options = client.get("/api/demo/sign-in-options").json()["options"]
    user_id = next(str(o["user_id"]) for o in options if o["full_name"] == full_name)
    response = client.post("/api/session", json={"user_id": user_id})
    assert response.status_code == 200, response.text
    return user_id


def _discard_all(client: TestClient) -> None:
    for timer in client.get("/api/timers/").json()["timers"]:
        assert client.delete(f"/api/timers/{timer['timer_id']}").status_code == 204


@pytest.fixture()
def associate(demo_engine: Engine) -> Iterator[TestClient]:
    with TestClient(_make_app(demo_engine)) as client:
        _sign_in(client, ASSOCIATE)
        _discard_all(client)
        yield client


@pytest.fixture()
def paralegal(demo_engine: Engine) -> Iterator[TestClient]:
    with TestClient(_make_app(demo_engine)) as client:
        _sign_in(client, PARALEGAL)
        _discard_all(client)
        yield client


def _default_rounding_matters(engine: Engine, user_name: str, count: int = 2) -> list[str]:
    """Matters not walled from the user whose client uses the default rounding (6 minutes, up)."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT m.matter_id FROM matters m "
                "JOIN firms f ON f.firm_id = m.firm_id AND f.name = 'Hale & Whitcombe LLP' "
                "LEFT JOIN client_billing_settings s ON s.client_id = m.client_id "
                "WHERE (s.client_id IS NULL OR (s.rounding_increment_minutes = 6 "
                "AND s.rounding_mode = 'UP' AND s.minimum_minutes = 0)) "
                "AND NOT EXISTS (SELECT 1 FROM ethical_walls w JOIN users u ON u.user_id = w.user_id "
                "WHERE w.matter_id = m.matter_id AND u.full_name = :name) "
                "ORDER BY m.matter_number LIMIT :count"
            ),
            {"name": user_name, "count": count},
        ).all()
    assert len(rows) == count
    return [str(r[0]) for r in rows]


def _set_started_back(engine: Engine, timer_id: str, seconds: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE timers SET started_at = now() - make_interval(secs => :s) WHERE timer_id = :id"),
            {"s": seconds, "id": timer_id},
        )


def _running(timers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [t for t in timers if t["state"] == "RUNNING"]


@pytest.mark.db
def test_start_pause_resume_and_switch_keep_one_running(associate: TestClient, demo_engine: Engine) -> None:
    first_matter, second_matter = _default_rounding_matters(demo_engine, ASSOCIATE)
    first = associate.post("/api/timers/start", json={"matter_id": first_matter, "narrative": "Draft"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["state"] == "RUNNING"
    assert body["matter_id"] == first_matter
    assert body["matter_number"] and body["matter_title"] and body["client_name"]
    assert body["started_at"].endswith("Z")
    assert set(body) == {
        "timer_id", "matter_id", "matter_number", "matter_title", "client_name",
        "narrative", "state", "elapsed_seconds", "started_at",
    }

    # Switching: starting another timer pauses the first.
    second = associate.post("/api/timers/start", json={"matter_id": second_matter}).json()
    timers = associate.get("/api/timers/").json()["timers"]
    assert [t["timer_id"] for t in _running(timers)] == [second["timer_id"]]
    paused = {t["timer_id"]: t for t in timers if t["state"] == "PAUSED"}
    assert body["timer_id"] in paused
    assert paused[body["timer_id"]]["started_at"] is None

    # Resuming the first pauses the second.
    resumed = associate.post(f"/api/timers/{body['timer_id']}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["state"] == "RUNNING"
    current = associate.get("/api/timers/current").json()["timer"]
    assert current["timer_id"] == body["timer_id"]
    timers = associate.get("/api/timers/").json()["timers"]
    assert len(_running(timers)) == 1

    paused_now = associate.post(f"/api/timers/{body['timer_id']}/pause").json()
    assert paused_now["state"] == "PAUSED"
    assert associate.get("/api/timers/current").json() == {"timer": None}

    patched = associate.patch(f"/api/timers/{second['timer_id']}", json={"narrative": "Research"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["narrative"] == "Research"
    assert patched.json()["matter_id"] == second_matter


@pytest.mark.db
def test_elapsed_time_grows_while_running(associate: TestClient, demo_engine: Engine) -> None:
    (matter,) = _default_rounding_matters(demo_engine, ASSOCIATE, 1)
    timer = associate.post("/api/timers/start", json={"matter_id": matter}).json()
    _set_started_back(demo_engine, timer["timer_id"], 120)
    current = associate.get("/api/timers/current").json()["timer"]
    assert current["elapsed_seconds"] >= 120
    paused = associate.post(f"/api/timers/{timer['timer_id']}/pause").json()
    assert paused["elapsed_seconds"] >= 120
    later = associate.get("/api/timers/").json()["timers"]
    assert next(t for t in later if t["timer_id"] == timer["timer_id"])["elapsed_seconds"] == paused[
        "elapsed_seconds"
    ]


@pytest.mark.db
def test_stop_creates_a_draft_entry_with_rounding(associate: TestClient, demo_engine: Engine) -> None:
    (matter,) = _default_rounding_matters(demo_engine, ASSOCIATE, 1)
    timer = associate.post("/api/timers/start", json={"matter_id": matter, "narrative": "Call"}).json()
    _set_started_back(demo_engine, timer["timer_id"], 61)
    stopped = associate.post(f"/api/timers/{timer['timer_id']}/stop", json={"entry_date": "2026-11-13"})
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert body["timer"]["state"] == "STOPPED"
    with demo_engine.connect() as connection:
        entry = connection.execute(
            text(
                "SELECT status, source, actual_minutes, billable_minutes, narrative, entry_date, matter_id "
                "FROM time_entries WHERE entry_id = :id"
            ),
            {"id": body["entry_id"]},
        ).one()
    assert entry.status == "DRAFT"
    assert entry.source == "TIMER"
    assert entry.actual_minutes == 2
    assert entry.billable_minutes == 6
    assert entry.narrative == "Call"
    assert entry.entry_date == date(2026, 11, 13)
    assert str(entry.matter_id) == matter

    # A stopped timer is no longer listed, cannot be stopped again or discarded.
    assert timer["timer_id"] not in {t["timer_id"] for t in associate.get("/api/timers/").json()["timers"]}
    assert associate.post(f"/api/timers/{timer['timer_id']}/stop").status_code == 400
    assert associate.delete(f"/api/timers/{timer['timer_id']}").status_code == 400


@pytest.mark.db
def test_stop_without_a_matter_is_refused(associate: TestClient) -> None:
    timer = associate.post("/api/timers/start", json={"narrative": "Unassigned"}).json()
    assert timer["matter_id"] is None and timer["client_name"] is None
    response = associate.post(f"/api/timers/{timer['timer_id']}/stop")
    assert response.status_code == 400
    assert response.json()["code"] == "MATTER_REQUIRED"
    assert associate.delete(f"/api/timers/{timer['timer_id']}").status_code == 204


@pytest.mark.db
def test_other_users_timers_are_invisible(associate: TestClient, paralegal: TestClient) -> None:
    mine = associate.post("/api/timers/start", json={"narrative": "Mine"}).json()
    assert paralegal.get("/api/timers/current").json() == {"timer": None}
    assert mine["timer_id"] not in {t["timer_id"] for t in paralegal.get("/api/timers/").json()["timers"]}
    for response in (
        paralegal.post(f"/api/timers/{mine['timer_id']}/pause"),
        paralegal.post(f"/api/timers/{mine['timer_id']}/resume"),
        paralegal.post(f"/api/timers/{mine['timer_id']}/stop"),
        paralegal.patch(f"/api/timers/{mine['timer_id']}", json={"narrative": "x"}),
        paralegal.delete(f"/api/timers/{mine['timer_id']}"),
    ):
        assert response.status_code == 404
        assert response.json()["code"] == "TIMER_NOT_FOUND"
    # The paralegal's own running timer does not pause the associate's.
    paralegal.post("/api/timers/start", json={"narrative": "Theirs"})
    assert associate.get("/api/timers/current").json()["timer"]["timer_id"] == mine["timer_id"]


@pytest.mark.db
def test_walled_matter_is_refused(associate: TestClient, demo_engine: Engine) -> None:
    walled, other = _default_rounding_matters(demo_engine, ASSOCIATE)
    with demo_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "SELECT m.firm_id, m.matter_id, u.user_id, 'Timer test wall', u.user_id "
                "FROM matters m JOIN users u "
                "ON u.firm_id = m.firm_id AND u.full_name = :name WHERE m.matter_id = :matter"
            ),
            {"name": ASSOCIATE, "matter": walled},
        )
    try:
        response = associate.post("/api/timers/start", json={"matter_id": walled})
        assert response.status_code == 403
        assert response.json()["code"] == "PERMISSION_DENIED"
        timer = associate.post("/api/timers/start", json={"matter_id": other}).json()
        moved = associate.patch(f"/api/timers/{timer['timer_id']}", json={"matter_id": walled})
        assert moved.status_code == 403
    finally:
        with demo_engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM ethical_walls WHERE matter_id = :matter AND user_id = "
                    "(SELECT user_id FROM users WHERE full_name = :name)"
                ),
                {"name": ASSOCIATE, "matter": walled},
            )
