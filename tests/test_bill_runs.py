"""Bill run service and API against a freshly generated demo database."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.audit import history
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import bill_runs as bill_runs_router

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
CUT_OFF = "2026-10-31"
DRAFT_DAY = "2026-10-29"
M2_END = date(2026, 9, 30)  # last day of M2 for the anchor: the demo history billed up to here
RUNS = "/api/billing/runs"
PREBILLS = "/api/billing/prebills"
HARBORLINE = "Harborline Mutual Insurance"


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_billruns_{secrets.token_hex(4)}"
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


def _owner(engine: Engine, sql: str, **params: Any) -> list[Any]:
    """Run SQL as the database owner (no row-level security), with an audit reason."""
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Bill run test setup', true)"))
        result = connection.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


_CONTENT_SQL = """
SELECT m.matter_id FROM matters m
WHERE m.status = 'OPEN' AND (
    EXISTS (SELECT 1 FROM time_entries t WHERE t.matter_id = m.matter_id AND t.status = 'RELEASED'
            AND t.is_billable AND t.entry_date <= :cut)
    OR EXISTS (SELECT 1 FROM expenses e WHERE e.matter_id = m.matter_id AND e.status = 'RELEASED'
               AND e.is_billable AND e.expense_date <= :cut))
"""

_POOL_SQL = """
SELECT m.matter_id FROM matters m
WHERE m.status = 'OPEN' AND m.billing_arrangement = 'HOURLY'
  AND (SELECT count(*) FROM time_entries t WHERE t.matter_id = m.matter_id AND t.status = 'RELEASED'
       AND t.is_billable AND t.amount >= 20 AND t.entry_date <= :cut) >= 4
ORDER BY m.matter_number
"""


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        # The demo leaves an OPEN M1 run holding a pre-bill for every matter with unbilled time, and a
        # run skips matters already in an open run. These tests need matters that are in no open run.
        _owner(
            engine,
            "DELETE FROM prebill_lines WHERE prebill_id IN (SELECT p.prebill_id FROM prebills p "
            "JOIN bill_runs r ON r.bill_run_id = p.bill_run_id WHERE r.status = 'OPEN')",
        )
        _owner(
            engine,
            "DELETE FROM prebills WHERE bill_run_id IN "
            "(SELECT bill_run_id FROM bill_runs WHERE status = 'OPEN')",
        )
        _owner(engine, "DELETE FROM bill_runs WHERE status = 'OPEN'")
        assert not _owner(engine, "SELECT 1 FROM bill_runs WHERE status = 'OPEN'")
        cut = date.fromisoformat(CUT_OFF)
        pool = [str(r.matter_id) for r in _owner(engine, _POOL_SQL, cut=cut)]
        assert len(pool) >= 8
        content = {str(r.matter_id) for r in _owner(engine, _CONTENT_SQL, cut=cut)}
        users = {r.full_name: r.user_id for r in _owner(engine, "SELECT user_id, full_name FROM users")}
        firm_id = _owner(engine, "SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")[0].firm_id
        # pool[0] is split 80/20 between its client and another client.
        client_id = _owner(engine, "SELECT client_id FROM matters WHERE matter_id = :m", m=pool[0])[
            0
        ].client_id
        other = _owner(
            engine,
            "SELECT client_id FROM clients WHERE client_id <> :c ORDER BY client_number LIMIT 1",
            c=client_id,
        )[0].client_id
        _owner(
            engine,
            "INSERT INTO matter_split_payers (matter_id, client_id, firm_id, percent, is_primary) VALUES "
            "(:m, :c1, :f, 80, true), (:m, :c2, :f, 20, false)",
            m=pool[0],
            c1=client_id,
            c2=other,
            f=firm_id,
        )
        # Draft (unreleased) time on or before the cut-off.
        _owner(
            engine,
            "INSERT INTO time_entries (firm_id, matter_id, timekeeper_id, entry_date, actual_minutes, "
            "billable_minutes, narrative, status, created_by) VALUES "
            "(:f, :m, :u, :d, 45, 45, 'Draft that was never released', 'DRAFT', :u)",
            f=firm_id,
            m=pool[1],
            u=users["Daniel Okafor"],
            d=date.fromisoformat(DRAFT_DAY),
        )
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "users": users,
            "pool": pool,
            "content": content,
            "client_id": str(client_id),
            "other_client_id": str(other),
        }


def _app(settings: Settings, engine: Engine) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(bill_runs_router.router)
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


def _open(client: TestClient, matter_ids: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"cut_off": CUT_OFF, **extra}
    if matter_ids is not None:
        body["matter_ids"] = matter_ids
    response = client.post(RUNS, json=body)
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    return detail


def _error(response: Any) -> str:
    assert response.status_code >= 400, response.text
    return str(response.json()["code"])


def _prebill(client: TestClient, prebill_id: str) -> dict[str, Any]:
    response = client.get(f"{PREBILLS}/{prebill_id}")
    assert response.status_code == 200, response.text
    detail: dict[str, Any] = response.json()
    return detail


def _hold_and_close(client: TestClient, run_id: str) -> dict[str, Any]:
    run = client.get(f"{RUNS}/{run_id}").json()
    for p in run["prebills"]:
        if p["state"] not in ("HELD", "FINALIZED"):
            response = client.post(f"{PREBILLS}/{p['prebill_id']}/state", json={"state": "HELD"})
            assert response.status_code == 200, response.text
    response = client.post(f"{RUNS}/{run_id}/close")
    assert response.status_code == 200, response.text
    closed: dict[str, Any] = response.json()
    return closed


def _billed_count(engine: Engine) -> int:
    rows = _owner(engine, "SELECT count(*) FROM time_entries WHERE status = 'BILLED'")
    return int(rows[0][0])


def _money(value: str) -> Decimal:
    return Decimal(value)


def _time_lines(detail: dict[str, Any], minimum: str = "20") -> list[dict[str, Any]]:
    lines = [
        line
        for line in detail["lines"]
        if line["source"] == "TIME" and line["included"] and _money(line["amount"]) >= Decimal(minimum)
    ]
    assert len(lines) >= 3
    return lines


@pytest.mark.db
def test_full_run_builds_prebills_only_for_matters_with_content(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    eleanor = sign_in("Eleanor Vance")
    billed_before = _billed_count(world["engine"])
    run = _open(eleanor)
    assert run["name"] == "October 2026 run"
    assert run["period_start"] == "2026-10-01"
    assert run["cut_off"] == CUT_OFF
    assert run["status"] == "OPEN"
    assert run["created_by_name"] == "Eleanor Vance"
    assert isinstance(run["skipped"], list)

    prebills = run["prebills"]
    assert prebills
    built = {p["matter_id"] for p in prebills}
    assert built <= world["content"]
    assert set(world["pool"]) <= built
    assert all(p["state"] == "BUILT" for p in prebills)
    assert run["counts"] == {
        "BUILT": len(prebills),
        "ATTORNEY_REVIEW": 0,
        "READY": 0,
        "HELD": 0,
        "FINALIZED": 0,
    }

    for p in prebills:
        fees = _money(p["fees_total"])
        expenses = _money(p["expenses_total"])
        adjustments = _money(p["adjustments_total"])
        assert _money(p["total"]) == fees + expenses - adjustments
        assert p["split"]
        assert "." in p["trust_available"]
        assert all(set(w) == {"code", "message"} for w in p["warnings"])
    assert _money(run["totals"]["total"]) == sum((_money(p["total"]) for p in prebills), Decimal(0))

    # The reviewer is the matter's responsible attorney.
    owners = {
        str(r.matter_id): str(r.responsible_attorney_id)
        for r in _owner(world["engine"], "SELECT matter_id, responsible_attorney_id FROM matters")
    }
    assert all(p["reviewer_id"] == owners[p["matter_id"]] and p["reviewer_name"] for p in prebills)

    # Harborline pre-bills carry guideline flags.
    harborline = [p for p in prebills if p["client_name"] == HARBORLINE]
    assert harborline
    assert sum(p["flag_count"] for p in harborline) >= 1
    flagged = [
        line
        for p in harborline
        for line in _prebill(eleanor, p["prebill_id"])["lines"]
        if line["flags"]
    ]
    assert flagged
    assert set(flagged[0]["flags"][0]) == {"rule_id", "severity", "message", "field", "suggestion"}

    # Unreleased draft time is listed per timekeeper and day.
    assert {
        "timekeeper_id": str(world["users"]["Daniel Okafor"]),
        "timekeeper_name": "Daniel Okafor",
        "date": DRAFT_DAY,
        "minutes": 45,
    } in run["unreleased_time"]

    listed = eleanor.get(RUNS).json()["runs"]
    summary = next(r for r in listed if r["run_id"] == run["run_id"])
    assert summary["counts"] == run["counts"] and "prebills" not in summary

    # The run cannot close while pre-bills are being built; after holding them it can.
    assert _error(eleanor.post(f"{RUNS}/{run['run_id']}/close")) == "RUN_NOT_CLOSABLE"
    closed = _hold_and_close(eleanor, run["run_id"])
    assert closed["status"] == "CLOSED"
    assert closed["counts"]["HELD"] == len(prebills)
    assert _error(eleanor.post(f"{RUNS}/{run['run_id']}/close")) == "WRONG_STATE"
    # Held items stay unbilled: the demo history billed everything up to the end of M2 (September),
    # and the run itself billed nothing. The cut-off is already in M1, so it builds from unbilled time.
    assert _billed_count(world["engine"]) == billed_before
    assert not _owner(
        world["engine"],
        "SELECT 1 FROM time_entries WHERE status = 'BILLED' AND entry_date > :m2_end",
        m2_end=M2_END,
    )


@pytest.mark.db
def test_split_matter_shows_the_payers(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    eleanor = sign_in("Eleanor Vance")
    run = _open(eleanor, [world["pool"][0]])
    (prebill,) = run["prebills"]
    assert [(s["client_id"], s["percent"]) for s in prebill["split"]] == [
        (world["client_id"], "80.00"),
        (world["other_client_id"], "20.00"),
    ]
    assert all(s["client_name"] for s in prebill["split"])
    _hold_and_close(eleanor, run["run_id"])


@pytest.mark.db
def test_second_run_skips_matters_with_a_prebill_in_an_open_run(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    eleanor = sign_in("Eleanor Vance")
    matter = world["pool"][1]
    first = _open(eleanor, [matter])
    assert [p["matter_id"] for p in first["prebills"]] == [matter]
    assert first["skipped"] == []
    second = _open(eleanor, [matter], name="Overlap")
    assert second["name"] == "Overlap"
    assert second["prebills"] == []
    assert [(s["matter_id"], s["code"]) for s in second["skipped"]] == [(matter, "PREBILL_EXISTS")]
    _hold_and_close(eleanor, first["run_id"])
    _hold_and_close(eleanor, second["run_id"])
    # Once the first run is closed the matter can be billed again.
    third = _open(eleanor, [matter])
    assert third["skipped"] == [] and len(third["prebills"]) == 1
    _hold_and_close(eleanor, third["run_id"])


@pytest.mark.db
def test_writedown_exclude_include_and_edit(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    eleanor = sign_in("Eleanor Vance")
    run = _open(eleanor, [world["pool"][2]])
    prebill_id = run["prebills"][0]["prebill_id"]
    before = _prebill(eleanor, prebill_id)
    line = _time_lines(before)[0]
    url = f"{PREBILLS}/{prebill_id}/lines/{line['line_id']}"
    start_total = _money(before["total"])
    start_fees = _money(before["fees_total"])

    # A reason is required.
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": "10.00"})) == "WRITEDOWN_REASON_REQUIRED"
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": "10.00", "reason": " "})) == (
        "WRITEDOWN_REASON_REQUIRED"
    )
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": "10.00", "reason": "NOPE"})) == (
        "INVALID_WRITEDOWN_REASON"
    )
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": "10.00", "reason": "OTHER"})) == (
        "INVALID_WRITEDOWN"
    )
    too_much = str(_money(line["amount"]) + 1)
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": too_much, "reason": "COURTESY"})) == (
        "INVALID_WRITEDOWN"
    )
    assert _prebill(eleanor, prebill_id)["total"] == before["total"]

    response = eleanor.post(
        f"{url}/writedown", json={"amount": "10.00", "reason": "COURTESY", "note": "Good client"}
    )
    assert response.status_code == 200, response.text
    after = response.json()
    assert _money(after["adjustments_total"]) == _money(before["adjustments_total"]) + 10
    assert _money(after["total"]) == start_total - 10
    assert after["fees_total"] == before["fees_total"]
    changed = next(x for x in after["lines"] if x["line_id"] == line["line_id"])
    assert (changed["writedown_amount"], changed["writedown_reason"], changed["writedown_note"]) == (
        "10.00",
        "COURTESY",
        "Good client",
    )
    # The stored totals and the run follow.
    stored = eleanor.get(f"{RUNS}/{run['run_id']}").json()
    assert stored["prebills"][0]["total"] == after["total"]
    assert stored["totals"]["adjustments"] == after["adjustments_total"]

    # A new write-down replaces the earlier one.
    again = eleanor.post(f"{url}/writedown", json={"amount": "4.00", "reason": "INEFFICIENCY"}).json()
    assert _money(again["total"]) == start_total - 4

    # The change is audited with its reason.
    with Session(world["engine"]) as owner:
        entries = history(owner, "prebill_lines", line["line_id"])
    assert any(e.reason and "Wrote down" in e.reason for e in entries)

    # Excluding drops the line and its write-down; writing down an excluded line is refused.
    excluded = eleanor.post(f"{url}/exclude").json()
    assert _money(excluded["fees_total"]) == start_fees - _money(line["amount"])
    assert _money(excluded["total"]) == start_total - _money(line["amount"])
    assert _money(excluded["adjustments_total"]) == _money(before["adjustments_total"])
    gone = next(x for x in excluded["lines"] if x["line_id"] == line["line_id"])
    assert gone["included"] is False
    assert gone["writedown_amount"] == "0.00" and gone["writedown_reason"] is None
    assert _error(eleanor.post(f"{url}/writedown", json={"amount": "1.00", "reason": "COURTESY"})) == (
        "INVALID_WRITEDOWN"
    )
    restored = eleanor.post(f"{url}/include").json()
    assert restored["total"] == before["total"] and restored["fees_total"] == before["fees_total"]

    # Descriptions: edit and clear.
    edited = eleanor.patch(url, json={"description": "  Reviewed and revised the motion  "}).json()
    shown = next(x for x in edited["lines"] if x["line_id"] == line["line_id"])
    assert shown["edited_description"] == "Reviewed and revised the motion"
    assert shown["description"] == line["description"]
    cleared = eleanor.patch(url, json={"description": ""}).json()
    assert next(x for x in cleared["lines"] if x["line_id"] == line["line_id"])["edited_description"] is None
    assert _error(eleanor.post(f"{PREBILLS}/{prebill_id}/lines/{uuid.uuid4()}/exclude")) == "LINE_NOT_FOUND"

    # States.
    for state in ("ATTORNEY_REVIEW", "READY", "BUILT", "HELD"):
        response = eleanor.post(f"{PREBILLS}/{prebill_id}/state", json={"state": state})
        assert response.status_code == 200, response.text
        assert response.json()["state"] == state
    state_url = f"{PREBILLS}/{prebill_id}/state"
    assert _error(eleanor.post(state_url, json={"state": "FINALIZED"})) == "INVALID_STATE"
    assert _error(eleanor.post(state_url, json={"state": "DONE"})) == "INVALID_STATE"
    closed = eleanor.post(f"{RUNS}/{run['run_id']}/close")
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED"
    # A closed run's pre-bills no longer change.
    assert _error(eleanor.post(f"{url}/exclude")) == "WRONG_STATE"


@pytest.mark.db
def test_permissions_and_walls(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    engine: Engine = world["engine"]
    users = world["users"]
    eleanor = sign_in("Eleanor Vance")
    daniel = sign_in("Daniel Okafor")
    gerald = sign_in("Gerald Ashby")
    matters = world["pool"][3:6]
    run = _open(eleanor, matters)
    by_matter = {p["matter_id"]: p["prebill_id"] for p in run["prebills"]}
    mine, walled, theirs = (by_matter[m] for m in matters)
    for prebill_id, reviewer in ((mine, "Gerald Ashby"), (walled, "Gerald Ashby"), (theirs, "Eleanor Vance")):
        _owner(
            engine,
            "UPDATE prebills SET reviewer_id = :u WHERE prebill_id = :p",
            u=users[reviewer],
            p=prebill_id,
        )
    _owner(
        engine,
        "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
        "VALUES (:f, :m, :u, 'Test wall', :by)",
        f=world["firm_id"],
        m=matters[1],
        u=users["Gerald Ashby"],
        by=users["Eleanor Vance"],
    )

    # An associate has no billing permissions at all.
    assert _error(daniel.get(RUNS)) == "PERMISSION_DENIED"
    assert _error(daniel.post(RUNS, json={"cut_off": CUT_OFF})) == "PERMISSION_DENIED"
    assert _error(daniel.get(f"{RUNS}/{run['run_id']}")) == "PERMISSION_DENIED"
    line_id = _time_lines(_prebill(eleanor, mine))[0]["line_id"]
    body = {"amount": "5.00", "reason": "COURTESY"}
    mine_url = f"{PREBILLS}/{mine}/lines/{line_id}"
    assert _error(daniel.post(f"{mine_url}/writedown", json=body)) == "PERMISSION_DENIED"
    assert _error(daniel.get(f"{PREBILLS}/{mine}")) == "PERMISSION_DENIED"

    # A reviewer without run_bill_runs can work on their own pre-bills only.
    assert _error(gerald.post(RUNS, json={"cut_off": CUT_OFF})) == "PERMISSION_DENIED"
    assert _error(gerald.post(f"{RUNS}/{run['run_id']}/close")) == "PERMISSION_DENIED"
    seen = gerald.get(f"{RUNS}/{run['run_id']}").json()
    assert [p["prebill_id"] for p in seen["prebills"]] == [mine]
    response = gerald.post(f"{PREBILLS}/{mine}/lines/{line_id}/writedown", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["adjustments_total"] == "5.00"
    other_line = _time_lines(_prebill(eleanor, theirs))[0]["line_id"]
    assert _error(gerald.post(f"{PREBILLS}/{theirs}/lines/{other_line}/writedown", json=body)) == (
        "PERMISSION_DENIED"
    )
    assert _error(gerald.post(f"{PREBILLS}/{theirs}/state", json={"state": "READY"})) == "PERMISSION_DENIED"
    assert _error(gerald.get(f"{PREBILLS}/{theirs}")) == "PERMISSION_DENIED"
    # An ethical wall refuses even the reviewer.
    wall_line = _time_lines(_prebill(eleanor, walled))[0]["line_id"]
    assert _error(gerald.post(f"{PREBILLS}/{walled}/lines/{wall_line}/writedown", json=body)) == (
        "PERMISSION_DENIED"
    )
    # Anyone with run_bill_runs can work on any pre-bill.
    assert eleanor.post(f"{PREBILLS}/{theirs}/lines/{other_line}/writedown", json=body).status_code == 200
    _hold_and_close(eleanor, run["run_id"])


@pytest.mark.db
def test_rebuild_keeps_writedowns_exclusions_and_edits(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    eleanor = sign_in("Eleanor Vance")
    run = _open(eleanor, [world["pool"][6]])
    prebill_id = run["prebills"][0]["prebill_id"]
    before = _prebill(eleanor, prebill_id)
    first, second, third = (line["line_id"] for line in _time_lines(before)[:3])
    base = f"{PREBILLS}/{prebill_id}/lines"
    assert eleanor.post(
        f"{base}/{first}/writedown", json={"amount": "5.00", "reason": "OTHER", "note": "Per partner"}
    ).status_code == 200
    assert eleanor.post(f"{base}/{second}/exclude").status_code == 200
    assert eleanor.patch(f"{base}/{third}", json={"description": "Edited text"}).status_code == 200
    assert eleanor.post(f"{PREBILLS}/{prebill_id}/state", json={"state": "READY"}).status_code == 200
    edited = _prebill(eleanor, prebill_id)

    response = eleanor.post(f"{PREBILLS}/{prebill_id}/rebuild")
    assert response.status_code == 200, response.text
    rebuilt = response.json()
    assert rebuilt["prebill_id"] == prebill_id
    assert rebuilt["state"] == "BUILT"
    for key in ("fees_total", "expenses_total", "adjustments_total", "total", "flag_count"):
        assert rebuilt[key] == edited[key]
    assert rebuilt["adjustments_total"] == "5.00"
    assert len(rebuilt["lines"]) == len(before["lines"])
    keys = ("line_date", "description", "amount", "included", "writedown_amount", "edited_description")
    assert [[x[k] for k in keys] for x in rebuilt["lines"]] == [[x[k] for k in keys] for x in edited["lines"]]
    index = [x["line_id"] for x in before["lines"]].index(first)
    assert rebuilt["lines"][index]["writedown_reason"] == "OTHER"
    assert rebuilt["lines"][index]["writedown_note"] == "Per partner"
    assert rebuilt["lines"][[x["line_id"] for x in before["lines"]].index(second)]["included"] is False
    assert rebuilt["lines"][[x["line_id"] for x in before["lines"]].index(third)]["edited_description"] == (
        "Edited text"
    )
    _hold_and_close(eleanor, run["run_id"])


@pytest.mark.db
def test_finalized_prebills_are_refused_and_do_not_block_closing(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    eleanor = sign_in("Eleanor Vance")
    run = _open(eleanor, [world["pool"][7]])
    prebill_id = run["prebills"][0]["prebill_id"]
    line_id = _time_lines(_prebill(eleanor, prebill_id))[0]["line_id"]
    _owner(world["engine"], "UPDATE prebills SET state = 'FINALIZED' WHERE prebill_id = :p", p=prebill_id)
    url = f"{PREBILLS}/{prebill_id}"
    body = {"amount": "1.00", "reason": "COURTESY"}
    assert _error(eleanor.post(f"{url}/lines/{line_id}/writedown", json=body)) == "WRONG_STATE"
    assert _error(eleanor.post(f"{url}/lines/{line_id}/exclude")) == "WRONG_STATE"
    assert _error(eleanor.post(f"{url}/lines/{line_id}/include")) == "WRONG_STATE"
    assert _error(eleanor.patch(f"{url}/lines/{line_id}", json={"description": "x"})) == "WRONG_STATE"
    assert _error(eleanor.post(f"{url}/state", json={"state": "READY"})) == "WRONG_STATE"
    assert _error(eleanor.post(f"{url}/rebuild")) == "WRONG_STATE"
    closed = eleanor.post(f"{RUNS}/{run['run_id']}/close")
    assert closed.status_code == 200, closed.text
    assert closed.json()["counts"]["FINALIZED"] == 1


@pytest.mark.db
def test_not_found_and_reasons(sign_in: Callable[[str], TestClient]) -> None:
    eleanor = sign_in("Eleanor Vance")
    missing = uuid.uuid4()
    assert _error(eleanor.get(f"{RUNS}/{missing}")) == "RUN_NOT_FOUND"
    assert _error(eleanor.post(f"{RUNS}/{missing}/close")) == "RUN_NOT_FOUND"
    assert _error(eleanor.get(f"{PREBILLS}/{missing}")) == "PREBILL_NOT_FOUND"
    assert _error(eleanor.post(f"{PREBILLS}/{missing}/rebuild")) == "PREBILL_NOT_FOUND"
    assert eleanor.post(RUNS, json={"cut_off": CUT_OFF, "period_start": "2026-11-01"}).json()["code"] == (
        "INVALID_RANGE"
    )
    reasons = eleanor.get("/api/billing/writedown-reasons").json()["reasons"]
    assert [r["code"] for r in reasons] == [
        "COURTESY",
        "INEFFICIENCY",
        "CLIENT_GUIDELINE",
        "RATE_DISCOUNT",
        "DUPLICATE",
        "NON_BILLABLE_WORK",
        "OTHER",
    ]
    assert reasons[0] == {"code": "COURTESY", "label": "Courtesy discount"}
    assert reasons[4]["label"] == "Duplicate entry"
