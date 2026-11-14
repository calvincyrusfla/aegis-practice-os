"""The Time Review inbox: service and /api/review."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.core.timeunits import FIRM_DEFAULT_RULE, RoundingRule, billable_minutes
from aegis.db import make_engine
from aegis.demo.generate import generate
from aegis.web.auth_routes import install_error_handlers
from aegis.web.auth_routes import router as auth_router
from aegis.web.routers.review import router as review_router
from aegis.web.session import COOKIE_NAME, sign_session
from tests.test_web_session import ANCHOR, SECRET, fresh_engine

DAY = date(2026, 11, 13)
NOON_UTC = "2026-11-13 17:00:00+00"


@dataclass
class World:
    engine: Engine
    firm_id: UUID
    owen: UUID
    maya: UUID
    matters: list[UUID]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[World]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.connect() as connection:
            firm_id = connection.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            owen = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Owen Marsh'")
            ).scalar_one()
            maya = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Maya Chen'")
            ).scalar_one()
            matters = list(
                connection.execute(
                    text(
                        "SELECT matter_id FROM matters WHERE status = 'OPEN' "
                        "ORDER BY matter_number LIMIT 6"
                    )
                ).scalars()
            )
        yield World(engine, firm_id, owen, maya, matters)


@pytest.fixture()
def client(world: World) -> Iterator[TestClient]:
    app = FastAPI()
    app.state.settings = Settings(
        database_url=world.engine.url.render_as_string(hide_password=False),
        edition="demo",
        secret_key=SECRET,
    )
    app.state.engine = make_engine(app.state.settings.database_url)
    install_error_handlers(app)
    app.include_router(auth_router)
    app.include_router(review_router)
    with TestClient(app) as test_client:
        yield test_client
    app.state.engine.dispose()


def sign_in(client: TestClient, world: World, user_id: UUID) -> None:
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, sign_session(SECRET, user_id, world.firm_id))


def add_signal(
    world: World,
    user_id: UUID,
    *,
    matter_id: UUID | None,
    minutes: int | None = 20,
    narrative: str | None = "Reviewed correspondence",
    task_code: str | None = "L120",
    activity_code: str | None = "A104",
    occurred_at: str = NOON_UTC,
    title: str = "Email thread",
) -> str:
    with world.engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Review test', true)"))
        signal_id = connection.execute(
            text(
                "INSERT INTO activity_signals (firm_id, user_id, matter_id, source, occurred_at, "
                "measured_minutes, title, suggested_narrative, suggested_task_code, "
                "suggested_activity_code) VALUES (:firm_id, :user_id, :matter_id, 'EMAIL', "
                ":occurred_at, :minutes, :title, :narrative, :task_code, :activity_code) "
                "RETURNING signal_id"
            ),
            {
                "firm_id": world.firm_id,
                "user_id": user_id,
                "matter_id": matter_id,
                "occurred_at": occurred_at,
                "minutes": minutes,
                "title": title,
                "narrative": narrative,
                "task_code": task_code,
                "activity_code": activity_code,
            },
        ).scalar_one()
    return str(signal_id)


def rounded(world: World, matter_id: UUID, minutes: int) -> int:
    with world.engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT s.rounding_increment_minutes, s.rounding_mode, s.minimum_minutes "
                "FROM matters m JOIN client_billing_settings s ON s.client_id = m.client_id "
                "WHERE m.matter_id = :matter_id"
            ),
            {"matter_id": matter_id},
        ).one_or_none()
    rule = FIRM_DEFAULT_RULE
    if row is not None:
        rule = RoundingRule(row[0], row[1].lower(), row[2])
    return billable_minutes(minutes, rule)


def entry_row(world: World, entry_id: str) -> Any:
    with world.engine.connect() as connection:
        return connection.execute(
            text("SELECT * FROM time_entries WHERE entry_id = :entry_id"), {"entry_id": entry_id}
        ).one()


def signal_row(world: World, signal_id: str) -> Any:
    with world.engine.connect() as connection:
        return connection.execute(
            text("SELECT * FROM activity_signals WHERE signal_id = :signal_id"), {"signal_id": signal_id}
        ).one()


@pytest.mark.db
def test_day_lists_open_suggestions_and_drafts(client: TestClient, world: World) -> None:
    sign_in(client, world, world.maya)
    day = "2026-11-12"
    before = client.get("/api/review", params={"date": day}).json()
    signal_id = add_signal(
        world, world.maya, matter_id=world.matters[0], occurred_at="2026-11-12 15:00:00+00"
    )
    add_signal(world, world.maya, matter_id=None, occurred_at="2026-11-12 16:00:00+00", title="Call")
    response = client.get("/api/review", params={"date": day})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == day
    assert body["target_minutes"] == 450
    assert len(body["suggestions"]) == len(before["suggestions"]) + 2
    mine = next(s for s in body["suggestions"] if s["signal_id"] == signal_id)
    assert mine["status"] == "OPEN"
    assert mine["matter_number"]
    assert mine["client_name"]
    assert mine["measured_minutes"] == 20
    assert mine["occurred_at"].endswith("+00:00")
    assert {
        "signal_id", "source", "occurred_at", "measured_minutes", "title", "detail", "matter_id",
        "matter_number", "matter_title", "client_name", "suggested_narrative",
        "suggested_task_code", "suggested_activity_code", "status",
    } == set(mine)
    nomatter = [s for s in body["suggestions"] if s["matter_id"] is None]
    assert nomatter and nomatter[0]["matter_number"] is None

    entry_id = client.post(f"/api/review/suggestions/{signal_id}/accept", json={}).json()["entry_id"]
    after = client.get("/api/review", params={"date": day}).json()
    draft = next(d for d in after["drafts"] if d["entry_id"] == entry_id)
    assert after["draft_minutes"] == before["draft_minutes"] + draft["billable_minutes"]
    assert draft["flag_count"] == 0 and draft["block_count"] == 0
    assert all(s["signal_id"] != signal_id for s in after["suggestions"])
    assert {
        "entry_id", "matter_id", "matter_number", "matter_title", "client_name", "actual_minutes",
        "billable_minutes", "narrative", "task_code", "activity_code", "flag_count", "block_count",
    } == set(draft)


@pytest.mark.db
def test_default_date_is_accepted_without_the_parameter(client: TestClient, world: World) -> None:
    sign_in(client, world, world.maya)
    body = client.get("/api/review").json()
    assert len(body["date"]) == 10
    assert body["suggestions"] is not None


@pytest.mark.db
def test_accept_uses_the_suggestion(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    matter = world.matters[1]
    signal_id = add_signal(world, world.owen, matter_id=matter, minutes=20)
    response = client.post(f"/api/review/suggestions/{signal_id}/accept", json={})
    assert response.status_code == 200, response.text
    entry_id = response.json()["entry_id"]
    entry = entry_row(world, entry_id)
    assert entry.status == "DRAFT"
    assert entry.source == "SUGGESTION"
    assert entry.actual_minutes == 20
    assert entry.billable_minutes == rounded(world, matter, 20)
    assert entry.narrative == "Reviewed correspondence"
    assert (entry.task_code, entry.activity_code) == ("L120", "A104")
    assert entry.matter_id == matter
    assert entry.timekeeper_id == world.owen
    assert entry.entry_date == DAY
    signal = signal_row(world, signal_id)
    assert signal.status == "ACCEPTED"
    assert str(signal.entry_id) == entry_id
    assert signal.decided_at is not None


@pytest.mark.db
def test_accept_with_overrides(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    signal_id = add_signal(world, world.owen, matter_id=world.matters[1], minutes=20)
    response = client.post(
        f"/api/review/suggestions/{signal_id}/accept",
        json={
            "matter_id": str(world.matters[2]),
            "narrative": "Drafted a letter to opposing counsel",
            "minutes": 35,
            "task_code": "L110",
            "activity_code": "A103",
        },
    )
    assert response.status_code == 200, response.text
    entry = entry_row(world, response.json()["entry_id"])
    assert entry.matter_id == world.matters[2]
    assert entry.actual_minutes == 35
    assert entry.billable_minutes == rounded(world, world.matters[2], 35)
    assert entry.narrative == "Drafted a letter to opposing counsel"
    assert (entry.task_code, entry.activity_code) == ("L110", "A103")


@pytest.mark.db
def test_suggestion_without_a_matter_needs_one(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    signal_id = add_signal(world, world.owen, matter_id=None)
    refused = client.post(f"/api/review/suggestions/{signal_id}/accept", json={})
    assert refused.status_code == 400
    assert refused.json()["code"] == "MATTER_REQUIRED"
    assert signal_row(world, signal_id).status == "OPEN"
    accepted = client.post(
        f"/api/review/suggestions/{signal_id}/accept", json={"matter_id": str(world.matters[0])}
    )
    assert accepted.status_code == 200, accepted.text


@pytest.mark.db
def test_merge_adds_minutes(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    matter = world.matters[0]
    first = add_signal(world, world.owen, matter_id=matter, minutes=12, occurred_at="2026-11-13 14:00:00+00")
    second = add_signal(world, world.owen, matter_id=None, minutes=18, occurred_at="2026-11-13 15:00:00+00")
    response = client.post(
        "/api/review/suggestions/merge",
        json={
            "signal_ids": [first, second],
            "matter_id": str(matter),
            "narrative": "Reviewed and answered the client's emails",
            "task_code": "L120",
        },
    )
    assert response.status_code == 200, response.text
    entry_id = response.json()["entry_id"]
    entry = entry_row(world, entry_id)
    assert entry.actual_minutes == 30
    assert entry.billable_minutes == rounded(world, matter, 30)
    assert entry.source == "SUGGESTION"
    assert entry.status == "DRAFT"
    assert entry.activity_code is None
    for signal_id in (first, second):
        signal = signal_row(world, signal_id)
        assert signal.status == "MERGED"
        assert str(signal.entry_id) == entry_id
        assert signal.decided_at is not None


@pytest.mark.db
def test_dismiss(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    signal_id = add_signal(world, world.owen, matter_id=world.matters[0])
    response = client.post(f"/api/review/suggestions/{signal_id}/dismiss")
    assert response.status_code == 204
    signal = signal_row(world, signal_id)
    assert signal.status == "DISMISSED"
    assert signal.entry_id is None
    assert signal.decided_at is not None


@pytest.mark.db
def test_deciding_twice_is_refused(client: TestClient, world: World) -> None:
    sign_in(client, world, world.owen)
    signal_id = add_signal(world, world.owen, matter_id=world.matters[0])
    assert client.post(f"/api/review/suggestions/{signal_id}/dismiss").status_code == 204
    for path, body in (
        (f"/api/review/suggestions/{signal_id}/dismiss", None),
        (f"/api/review/suggestions/{signal_id}/accept", {}),
        (
            "/api/review/suggestions/merge",
            {"signal_ids": [signal_id], "matter_id": str(world.matters[0]), "narrative": "x"},
        ),
    ):
        response = client.post(path, json=body)
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "SUGGESTION_DECIDED"


@pytest.mark.db
def test_other_users_suggestions_are_invisible(client: TestClient, world: World) -> None:
    signal_id = add_signal(world, world.owen, matter_id=world.matters[0])
    sign_in(client, world, world.maya)
    listed = client.get("/api/review", params={"date": "2026-11-13"}).json()
    assert all(s["signal_id"] != signal_id for s in listed["suggestions"])
    for path in ("accept", "dismiss"):
        response = client.post(f"/api/review/suggestions/{signal_id}/{path}", json={})
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_FOUND"
    merged = client.post(
        "/api/review/suggestions/merge",
        json={"signal_ids": [signal_id], "matter_id": str(world.matters[0]), "narrative": "x"},
    )
    assert merged.status_code == 404
    assert signal_row(world, signal_id).status == "OPEN"


@pytest.mark.db
def test_walled_matter_is_refused(client: TestClient, world: World) -> None:
    walled = world.matters[5]
    with world.engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Review test', true)"))
        connection.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:firm_id, :matter_id, :user_id, 'Test screen', :user_id)"
            ),
            {"firm_id": world.firm_id, "matter_id": walled, "user_id": world.owen},
        )
    sign_in(client, world, world.owen)
    signal_id = add_signal(world, world.owen, matter_id=world.matters[0])
    response = client.post(
        f"/api/review/suggestions/{signal_id}/accept", json={"matter_id": str(walled)}
    )
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    merged = client.post(
        "/api/review/suggestions/merge",
        json={"signal_ids": [signal_id], "matter_id": str(walled), "narrative": "x"},
    )
    assert merged.status_code == 403
    assert signal_row(world, signal_id).status == "OPEN"


@pytest.mark.db
def test_not_signed_in(client: TestClient) -> None:
    client.cookies.clear()
    assert client.get("/api/review").status_code == 401
