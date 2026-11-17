"""The demo reset JSON API (docs/api.md), driven through TestClient on a demo database."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import demo_reset as demo_reset_router
from aegis.web.session import COOKIE_NAME, sign_session
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


def _client(world: Engine, edition: str) -> TestClient:
    url = world.url.render_as_string(hide_password=False)
    settings = Settings(database_url=url, edition=edition, secret_key=SECRET)
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = world
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(demo_reset_router.router)
    client = TestClient(app)
    with world.connect() as conn:
        row = conn.execute(text("SELECT user_id, firm_id FROM users ORDER BY full_name LIMIT 1")).one()
    token = sign_session(SECRET, UUID(str(row.user_id)), UUID(str(row.firm_id)))
    client.cookies.set(COOKIE_NAME, token)
    return client


def test_requires_a_session(world: Engine) -> None:
    client = _client(world, "demo")
    client.cookies.clear()
    assert client.get("/api/demo/state").status_code == 401
    assert client.post("/api/demo/reset", json={}).status_code == 401


def test_refused_outside_the_demo_edition(world: Engine) -> None:
    client = _client(world, "production")
    for response in (client.get("/api/demo/state"), client.post("/api/demo/reset", json={})):
        assert response.status_code == 404
        assert response.json()["code"] == "NOT_DEMO"


def test_bad_anchor_is_refused(world: Engine) -> None:
    response = _client(world, "demo").post("/api/demo/reset", json={"anchor": "13/11/2026"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE"


def test_second_reset_while_one_runs_gets_409(world: Engine) -> None:
    client = _client(world, "demo")
    assert demo_reset_router.RESET_LOCK.acquire(blocking=False)
    try:
        response = client.post("/api/demo/reset", json={})
    finally:
        demo_reset_router.RESET_LOCK.release()
    assert response.status_code == 409
    assert response.json()["code"] == "RESET_RUNNING"


def test_reset_then_state_shows_the_seed_and_anchor(world: Engine) -> None:
    client = _client(world, "demo")
    response = client.post("/api/demo/reset", json={"seed": 2026, "anchor": ANCHOR.isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["seed"] == 2026
    assert body["anchor"] == ANCHOR.isoformat()
    assert body["counts"]["clients"] > 0
    assert body["took_seconds"] >= 0
    # Same seed and anchor regenerate the same user ids, so the cookie still works.
    assert body["sign_in_again"] is False
    state = client.get("/api/demo/state")
    assert state.status_code == 200, state.text
    shown = state.json()
    assert shown["seed"] == 2026
    assert shown["anchor"] == ANCHOR.isoformat()
    assert shown["generated_at"]
    assert date.fromisoformat(shown["anchor"]) == ANCHOR
