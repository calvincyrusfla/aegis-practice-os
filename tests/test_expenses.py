"""Expense service and API against a freshly generated demo database."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.billing.expenses import EXPENSE_CODES, expense_code_label
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import expenses as expenses_router

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
DAY = "2026-12-01"
LOCKED_MONTH_START = "2027-03-01"
LOCKED_MONTH_END = "2027-03-31"
LOCKED_DAY = "2027-03-10"
URL = "/api/expenses/"


def test_expense_codes_have_labels() -> None:
    codes = [code for code, _label in EXPENSE_CODES]
    assert codes[0] == "E101" and codes[-1] == "E124"
    assert len(set(codes)) == len(codes) == 14
    assert expense_code_label("E101") == "Copying"
    assert expense_code_label("E124") == "Other"
    assert expense_code_label("E999") is None
    assert expense_code_label(None) is None


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_expenses_{secrets.token_hex(4)}"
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
        with engine.begin() as connection:
            connection.execute(text("SELECT set_config('app.reason', 'Expense test setup', true)"))
            firm_id = connection.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            matters = connection.execute(
                text(
                    "SELECT DISTINCT ON (client_id) matter_id, client_id FROM matters "
                    "WHERE status = 'OPEN' ORDER BY client_id, matter_number"
                )
            ).all()
            assert len(matters) >= 2
            plain, walled = matters[:2]
            owen = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Owen Marsh'")
            ).scalar_one()
            eleanor = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Eleanor Vance'")
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                    "VALUES (:f, :m, :u, 'Test wall', :by)"
                ),
                {"f": firm_id, "m": walled.matter_id, "u": owen, "by": eleanor},
            )
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "eleanor": eleanor,
            "plain": str(plain.matter_id),
            "walled": str(walled.matter_id),
        }


def _app(settings: Settings, engine: Engine) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(expenses_router.router)
    return app


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(full_name: str) -> TestClient:
            client = stack.enter_context(TestClient(_app(settings, engine)))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["full_name"] == full_name)
            response = client.post("/api/session", json={"user_id": user_id})
            assert response.status_code == 200, response.text
            return client

        yield _sign_in


def _body(matter_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "matter_id": matter_id,
        "expense_date": DAY,
        "description": "Copies of the deposition exhibits",
        "quantity": "3",
        "unit_cost": "0.15",
        "expense_code": "E101",
        "kind": "SOFT",
        **extra,
    }


def _create(client: TestClient, matter_id: str, **extra: Any) -> dict[str, Any]:
    response = client.post(URL, json=_body(matter_id, **extra))
    assert response.status_code == 200, response.text
    expense: dict[str, Any] = response.json()
    return expense


def _error(response: Any) -> str:
    assert response.status_code >= 400, response.text
    return str(response.json()["code"])


@pytest.mark.db
def test_create_computes_the_amount(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    small = _create(daniel, world["plain"])
    assert small["amount"] == "0.45"
    assert small["quantity"] == "3.00"
    assert small["unit_cost"] == "0.1500"
    assert small["status"] == "DRAFT"
    assert small["expense_code"] == "E101"
    assert small["expense_code_label"] == "Copying"
    assert small["kind"] == "SOFT"
    assert small["is_billable"] is True
    assert small["incurred_by_name"] == "Daniel Okafor"
    assert small["expense_date"] == DAY
    assert small["matter_number"] and small["matter_title"] and small["client_name"]
    big = _create(daniel, world["plain"], quantity=412, receipt_ref="RCPT-1")
    assert big["amount"] == "61.80"
    assert big["receipt_ref"] == "RCPT-1"

    listed = daniel.get(URL, params={"matter_id": world["plain"], "from": DAY, "to": DAY})
    assert listed.status_code == 200, listed.text
    ids = {e["expense_id"] for e in listed.json()["expenses"]}
    assert {small["expense_id"], big["expense_id"]} <= ids


@pytest.mark.db
def test_validation(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    assert _error(daniel.post(URL, json=_body(world["plain"], quantity="-1"))) == "INVALID_QUANTITY"
    assert _error(daniel.post(URL, json=_body(world["plain"], expense_code="E999"))) == (
        "INVALID_EXPENSE_CODE"
    )
    assert _error(daniel.post(URL, json=_body(world["plain"], unit_cost="-2"))) == "INVALID_UNIT_COST"
    assert _error(daniel.post(URL, json=_body(world["plain"], kind="SPARKLY"))) == "INVALID_KIND"


@pytest.mark.db
def test_codes_route(sign_in: Callable[[str], TestClient]) -> None:
    daniel = sign_in("Daniel Okafor")
    response = daniel.get("/api/expenses/codes")
    assert response.status_code == 200, response.text
    codes = response.json()["codes"]
    assert codes[0] == {"code": "E101", "label": "Copying"}
    assert codes[-1] == {"code": "E124", "label": "Other"}
    assert len(codes) == 14


@pytest.mark.db
def test_edit_and_delete_drafts_only(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    expense = _create(daniel, world["plain"])
    path = f"{URL}{expense['expense_id']}"
    response = daniel.patch(path, json={"quantity": "412", "description": "Exhibit binders"})
    assert response.status_code == 200, response.text
    changed = response.json()
    assert changed["amount"] == "61.80"
    assert changed["description"] == "Exhibit binders"
    assert changed["expense_code"] == "E101"

    gone = _create(daniel, world["plain"])
    response = daniel.delete(f"{URL}{gone['expense_id']}")
    assert response.status_code == 204, response.text
    assert _error(daniel.delete(f"{URL}{gone['expense_id']}")) == "EXPENSE_NOT_FOUND"

    response = daniel.post("/api/expenses/release", json={"expense_ids": [expense["expense_id"]]})
    assert response.status_code == 200, response.text
    [released] = response.json()["released"]
    assert released["status"] == "RELEASED"
    assert _error(daniel.patch(path, json={"description": "Changed"})) == "EXPENSE_NOT_DRAFT"
    assert _error(daniel.delete(path)) == "EXPENSE_NOT_DRAFT"
    again = daniel.post("/api/expenses/release", json={"expense_ids": [expense["expense_id"]]})
    assert _error(again) == "EXPENSE_NOT_DRAFT"


@pytest.mark.db
def test_permissions(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    owen = sign_in("Owen Marsh")
    victor = sign_in("Victor Lund")
    eleanor = sign_in("Eleanor Vance")

    assert _error(victor.post(URL, json=_body(world["plain"]))) == "PERMISSION_DENIED"

    first = _create(daniel, world["plain"])
    second = _create(daniel, world["plain"])
    path = f"{URL}{first['expense_id']}"
    assert _error(owen.patch(path, json={"description": "Changed"})) == "PERMISSION_DENIED"
    assert _error(owen.delete(path)) == "PERMISSION_DENIED"
    refused = owen.post("/api/expenses/release", json={"expense_ids": [first["expense_id"]]})
    assert _error(refused) == "PERMISSION_DENIED"
    assert _error(owen.get(URL, params={"mine": "false"})) == "PERMISSION_DENIED"

    response = eleanor.post("/api/expenses/release", json={"expense_ids": [second["expense_id"]]})
    assert response.status_code == 200, response.text
    assert response.json()["released"][0]["status"] == "RELEASED"
    everyone = eleanor.get(URL, params={"mine": "false", "matter_id": world["plain"]})
    assert everyone.status_code == 200, everyone.text
    assert first["expense_id"] in {e["expense_id"] for e in everyone.json()["expenses"]}
    own_only = eleanor.get(URL, params={"matter_id": world["plain"]})
    assert first["expense_id"] not in {e["expense_id"] for e in own_only.json()["expenses"]}

    missing = "00000000-0000-0000-0000-000000000000"
    assert _error(daniel.patch(f"{URL}{missing}", json={"description": "x"})) == "EXPENSE_NOT_FOUND"


@pytest.mark.db
def test_walled_matters_are_refused_and_hidden(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    owen = sign_in("Owen Marsh")
    assert _error(owen.post(URL, json=_body(world["walled"]))) == "PERMISSION_DENIED"
    daniel = sign_in("Daniel Okafor")
    hidden = _create(daniel, world["walled"])
    eleanor = sign_in("Eleanor Vance")
    seen = eleanor.get(URL, params={"mine": "false", "matter_id": world["walled"]})
    assert hidden["expense_id"] in {e["expense_id"] for e in seen.json()["expenses"]}
    listed = owen.get(URL, params={"matter_id": world["walled"]})
    assert listed.status_code == 200, listed.text
    assert listed.json()["expenses"] == []


def _lock_march(world: dict[str, Any]) -> None:
    engine: Engine = world["engine"]
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Expense test locks March', true)"))
        connection.execute(
            text(
                "INSERT INTO accounting_periods (firm_id, period_start, period_end) "
                "SELECT :f, CAST(:s AS date), CAST(:e AS date) WHERE NOT EXISTS ("
                "SELECT 1 FROM accounting_periods WHERE firm_id = :f AND period_start = CAST(:s AS date))"
            ),
            {"f": world["firm_id"], "s": LOCKED_MONTH_START, "e": LOCKED_MONTH_END},
        )
        connection.execute(
            text(
                "UPDATE accounting_periods SET locked_at = now(), locked_by = :u "
                "WHERE firm_id = :f AND period_start = CAST(:s AS date)"
            ),
            {"f": world["firm_id"], "u": world["eleanor"], "s": LOCKED_MONTH_START},
        )


@pytest.mark.db
def test_period_lock(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    before = _create(daniel, world["plain"], expense_date=LOCKED_DAY)
    _lock_march(world)
    response = daniel.post("/api/expenses/release", json={"expense_ids": [before["expense_id"]]})
    assert _error(response) == "PERIOD_LOCKED"
    assert _error(daniel.post(URL, json=_body(world["plain"], expense_date=LOCKED_DAY))) == "PERIOD_LOCKED"
    other = _create(daniel, world["plain"])
    moved = daniel.patch(f"{URL}{other['expense_id']}", json={"expense_date": LOCKED_DAY})
    assert _error(moved) == "PERIOD_LOCKED"
