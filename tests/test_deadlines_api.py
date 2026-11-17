"""Deadlines and trigger events JSON API, driven through TestClient on a demo database."""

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
from aegis.deadlines.rules import CIRCUIT
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import deadlines as deadlines_router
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
            app.include_router(deadlines_router.router)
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


def test_requires_a_session(sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in(None)
    assert client.get("/api/deadlines").status_code == 401
    assert client.get("/api/deadline-rules").status_code == 401


def test_rules_clerk_and_not_found(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    catalog = _ok(client.get("/api/deadline-rules"))
    assert catalog["rules_label"] == "Sample rules (demo)"
    assert {c["court_code"] for c in catalog["courts"]} >= {CIRCUIT}
    assert catalog["rules"] and {"rule_code", "event_type", "days", "day_type", "direction"} <= set(
        catalog["rules"][0]
    )
    _fails(client.get(f"/api/deadlines/{uuid4()}"), 404, "DEADLINE_NOT_FOUND")
    clerk = sign_in("LAW_CLERK")
    body = {"matter_id": _open_matter(world), "title": "File notice", "due_date": "2026-12-01"}
    _fails(clerk.post("/api/deadlines", json=body), 403, "PERMISSION_DENIED")


def test_events_and_deadline_lifecycle(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    matter_id = _open_matter(world)
    served = {"event_type": "COMPLAINT_SERVED", "court_code": CIRCUIT, "event_date": "2026-11-16"}
    made = _ok(client.post(f"/api/matters/{matter_id}/events", json=served))
    assert made["event"]["rules_label"] == "Sample rules (demo)"
    assert made["event"]["event_date"] == "2026-11-16"
    assert made["deadlines"] and all(d["source"] == "RULE" for d in made["deadlines"])
    listed_events = _ok(client.get(f"/api/matters/{matter_id}/events"))
    assert made["event"]["event_id"] in {e["event_id"] for e in listed_events}
    bad_event = {**served, "event_date": "16/11/2026"}
    _fails(client.post(f"/api/matters/{matter_id}/events", json=bad_event), 400, "INVALID_DATE")

    rule = made["deadlines"][0]
    base = f"/api/deadlines/{rule['deadline_id']}"
    detail = _ok(client.get(base))
    assert detail["verifications"] == [] and isinstance(detail["changes"], list)
    assert detail["rules_label"] == "Sample rules (demo)"
    moved = (date.fromisoformat(rule["due_date"]) + timedelta(days=3)).isoformat()
    _fails(client.patch(base, json={"due_date": moved}), 400, "OVERRIDE_REASON_REQUIRED")
    edited = _ok(client.patch(base, json={"due_date": moved, "override_reason": "Agreed extension"}))
    assert edited["due_date"] == moved and edited["override_reason"] == "Agreed extension"
    assert "OVERRIDE" in [c["reason"] for c in _ok(client.get(base))["changes"]]
    reset = _ok(client.post(f"{base}/reset-to-rule"))
    assert reset["due_date"] == reset["computed_due_date"] and reset["override_reason"] is None
    done = _ok(client.post(f"{base}/complete"))
    assert done["status"] == "COMPLETE" and done["completed_at"].endswith("Z")
    _fails(client.post(f"{base}/complete"), 400, "DEADLINE_CLOSED")

    manual = {"matter_id": matter_id, "title": "  Serve witness subpoena ", "due_date": "2026-12-09"}
    _fails(client.post("/api/deadlines", json={**manual, "due_date": "soon"}), 400, "INVALID_DATE")
    added = _ok(client.post("/api/deadlines", json=manual))
    assert added["source"] == "MANUAL" and added["title"] == "Serve witness subpoena"
    assert added["rules_label"] is None and added["event_id"] is None
    manual_base = f"/api/deadlines/{added['deadline_id']}"
    _fails(client.post(f"{manual_base}/cancel", json={"reason": " "}), 400, "REASON_REQUIRED")
    cancelled = _ok(client.post(f"{manual_base}/cancel", json={"reason": "Case settled"}))
    assert cancelled["status"] == "CANCELLED" and cancelled["cancel_reason"] == "Case settled"

    rows = _ok(client.get(f"/api/deadlines?matter_id={matter_id}&from=2026-11-01&to=2028-12-31"))
    ids = {d["deadline_id"] for d in rows}
    assert {rule["deadline_id"], added["deadline_id"]} <= ids
    assert [d["due_date"] for d in rows] == sorted(d["due_date"] for d in rows)
    open_rows = _ok(client.get(f"/api/deadlines?matter_id={matter_id}&status=OPEN&assigned_to=me"))
    assert added["deadline_id"] not in {d["deadline_id"] for d in open_rows}
    _fails(client.get("/api/deadlines?status=BOGUS"), 400, "INVALID_FILTER")
    _fails(client.get("/api/deadlines?assigned_to=nobody"), 400, "INVALID_FILTER")
    _fails(client.get("/api/deadlines?from=2026-12-31&to=2026-11-01"), 400, "INVALID_RANGE")
    _fails(client.get(f"/api/deadlines?matter_id={uuid4()}"), 404, "MATTER_NOT_FOUND")


def test_verify_confirmed_and_same_person(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    associate = sign_in("ASSOCIATE")
    options = associate.get("/api/demo/sign-in-options").json()["options"]
    user_id = next(o["user_id"] for o in options if o["role_key"] == "ASSOCIATE")
    sql = (
        "SELECT m.matter_id FROM matters m JOIN matter_team t ON t.matter_id = m.matter_id "
        f"WHERE t.user_id = :u AND m.status = 'OPEN' AND {NO_WALL} ORDER BY m.matter_number"
    )
    with world.connect() as conn:
        matter_id = str(conn.execute(text(sql), {"u": user_id}).scalars().first())
    body = {"matter_id": matter_id, "title": "Exchange expert reports", "due_date": "2026-12-15"}
    added = _ok(associate.post("/api/deadlines", json=body))
    path = f"/api/deadlines/{added['deadline_id']}/verify"
    _fails(associate.post(path, json={"checked_due_date": "2026-12-15"}), 400, "SAME_PERSON")

    partner = sign_in("MANAGING_PARTNER")
    _fails(partner.post(path, json={"checked_due_date": "2026-12-16"}), 400, "NOTE_REQUIRED")
    verified = _ok(partner.post(path, json={"checked_due_date": "2026-12-15"}))
    assert verified["verification_status"] == "VERIFIED"
    assert verified["last_verified_at"].endswith("Z") and verified["last_verified_by_name"]
    detail = _ok(partner.get(f"/api/deadlines/{added['deadline_id']}"))
    assert [v["outcome"] for v in detail["verifications"]] == ["VERIFIED"]
    assert detail["verifications"][0]["checked_due_date"] == "2026-12-15"


def test_trial_date_move(world: Engine, sign_in: Callable[[str | None], TestClient]) -> None:
    sql = (
        "SELECT e.event_id, e.matter_id, e.event_date FROM matter_events e "
        "JOIN deadlines d ON d.event_id = e.event_id "
        "WHERE e.event_type = 'TRIAL_DATE' AND d.override_reason IS NOT NULL"
    )
    with world.connect() as conn:
        trial = conn.execute(text(sql)).first()
    assert trial is not None
    event_id, matter_id = str(trial.event_id), str(trial.matter_id)
    new_date = (trial.event_date + timedelta(days=14)).isoformat()
    client = sign_in("MANAGING_PARTNER")
    preview = _ok(client.post(f"/api/matter-events/{event_id}/preview-move", json={"new_date": new_date}))
    assert preview["event_id"] == event_id and preview["new_date"] == new_date
    assert preview["old_date"] == trial.event_date.isoformat()
    assert preview["moves"] and len(preview["plan_token"]) == 64
    assert {"deadline_id", "old_due", "new_due", "into_past"} <= set(preview["moves"][0])
    unchanged = _ok(client.get(f"/api/matters/{matter_id}/events"))
    assert next(e for e in unchanged if e["event_id"] == event_id)["event_date"] != new_date

    move = {"new_date": new_date, "plan_token": preview["plan_token"]}
    applied = _ok(client.post(f"/api/matter-events/{event_id}/move", json=move))
    assert applied["plan_token"] == preview["plan_token"]
    after = _ok(client.get(f"/api/matters/{matter_id}/events"))
    assert next(e for e in after if e["event_id"] == event_id)["event_date"] == new_date
    # The token belongs to the plan before the move; the deadlines have changed since.
    _fails(client.post(f"/api/matter-events/{event_id}/move", json=move), 400, "PLAN_STALE")
    _fails(client.post(f"/api/matter-events/{uuid4()}/move", json=move), 404, "EVENT_NOT_FOUND")
    bad = {"new_date": new_date, "plan_token": "0" * 64}
    _fails(client.post(f"/api/matter-events/{event_id}/move", json=bad), 400, "PLAN_STALE")
