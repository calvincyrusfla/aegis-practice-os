"""Reports and accounting JSON API, driven through TestClient as signed-in demo users."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.reports.registry import REPORTS
from aegis.web import auth_routes
from aegis.web.routers import accounting as accounting_router
from aegis.web.routers import reports as reports_router
from aegis.web.routers import trust_recon as recon_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

RANGE = {"date_from": "2026-01-01", "date_to": ANCHOR.isoformat()}


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[Callable[[str], TestClient]]:
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(reports_router.router)
            app.include_router(accounting_router.router)
            app.include_router(recon_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _params(world: Engine, client: TestClient, key: str) -> dict[str, Any]:
    params: dict[str, Any] = dict(RANGE)
    if key == "time_summary":
        params["group_by"] = "timekeeper"
    elif key == "realization":
        params["group_by"] = "matter"
    elif key == "ar_aging":
        params = {"as_of": ANCHOR.isoformat()}
    elif key == "trust_ledger":
        with world.connect() as conn:
            params["matter_id"] = str(
                conn.execute(text("select matter_id from trust_ledger_entries limit 1")).scalar_one()
            )
    elif key == "trust_journal":
        accounts = _ok(client.get("/api/trust/reconciliations/status"))["accounts"]
        params["bank_account_id"] = accounts[0]["bank_account_id"]
    return params


def test_list_has_ten_reports_for_managing_partner(sign_in: Callable[[str], TestClient]) -> None:
    items = _ok(sign_in("MANAGING_PARTNER").get("/api/reports"))
    assert [i["key"] for i in items] == [r.key for r in REPORTS]
    assert len(items) == 10
    assert {i["group"] for i in items} == {"Time", "Billing", "Receivables", "Trust"}
    summary = next(i for i in items if i["key"] == "time_summary")
    assert "group_by" in summary["filters"] and summary["group_by_options"]


def test_list_hides_reports_the_user_may_not_run(sign_in: Callable[[str], TestClient]) -> None:
    assert _ok(sign_in("LAW_CLERK").get("/api/reports")) == []


def test_refusals(sign_in: Callable[[str], TestClient]) -> None:
    clerk = sign_in("LAW_CLERK")
    response = clerk.get("/api/reports/time_detail", params=RANGE)
    assert response.status_code == 403 and response.json()["code"] == "PERMISSION_DENIED"
    assert clerk.get("/api/accounting/runs").status_code == 403
    partner = sign_in("MANAGING_PARTNER")
    missing = partner.get("/api/reports/nope")
    assert missing.status_code == 404 and missing.json()["code"] == "REPORT_NOT_FOUND"
    dates = partner.get("/api/reports/time_detail")
    assert dates.status_code == 400 and dates.json()["code"] == "REPORT_DATES_REQUIRED"


def test_options_for_managing_partner(world: Engine, sign_in: Callable[[str], TestClient]) -> None:
    body = _ok(sign_in("MANAGING_PARTNER").get("/api/reports/options"))
    assert set(body) == {"timekeepers", "clients", "matters", "practice_areas", "trust_accounts"}
    names = [t["name"] for t in body["timekeepers"]]
    assert "Eleanor Vance" in names and "Samuel Brandt" in names and len(names) > 2
    with world.connect() as conn:
        matter_count = conn.execute(text("select count(*) from matters")).scalar_one()
        closed = conn.execute(text("select count(*) from matters where status = 'CLOSED'")).scalar_one()
    assert closed > 0 and len(body["matters"]) == matter_count
    assert {"id", "number", "title", "client_id"} <= set(body["matters"][0])
    client_ids = {c["id"] for c in body["clients"]}
    assert {m["client_id"] for m in body["matters"]} == client_ids
    assert "Ostrander Marine Supply" in [c["name"] for c in body["clients"]]
    assert body["practice_areas"] and body["practice_areas"] == sorted(set(body["practice_areas"]))
    assert body["trust_accounts"] and {"id", "name"} <= set(body["trust_accounts"][0])


def test_options_for_walled_associate(world: Engine, sign_in: Callable[[str], TestClient]) -> None:
    with world.connect() as conn:
        samuel = str(
            conn.execute(text("select user_id from users where full_name = 'Samuel Brandt'")).scalar_one()
        )
        walled = {
            str(m)
            for m in conn.execute(
                text("select matter_id from ethical_walls where user_id = :u"), {"u": samuel}
            ).scalars()
        }
        ostrander = {
            str(m)
            for m in conn.execute(
                text(
                    "select m.matter_id from matters m join clients c on c.client_id = m.client_id"
                    " where c.legal_name = 'Ostrander Marine Supply'"
                )
            ).scalars()
        }
        matter_count = conn.execute(text("select count(*) from matters")).scalar_one()
    assert walled and walled <= ostrander

    client = sign_in("ASSOCIATE")
    assert client.post("/api/session", json={"user_id": samuel}).status_code == 200
    body = _ok(client.get("/api/reports/options"))
    assert body["timekeepers"] == [{"id": samuel, "name": "Samuel Brandt"}]
    matter_ids = {m["id"] for m in body["matters"]}
    # The Ostrander Marine Supply matter behind the wall is gone; every other matter is listed.
    assert not walled & matter_ids
    assert len(matter_ids) == matter_count - len(walled)
    assert matter_ids & ostrander == ostrander - walled
    # Ostrander stays a client choice only through its other matter, which is not walled.
    client_ids = {c["id"] for c in body["clients"]}
    assert {m["client_id"] for m in body["matters"]} == client_ids
    ostrander_clients = [c for c in body["clients"] if c["name"] == "Ostrander Marine Supply"]
    assert bool(ostrander_clients) == bool(ostrander - walled)
    assert "trust_accounts" in body  # associates hold view_trust


def test_options_refused_without_reports(sign_in: Callable[[str], TestClient]) -> None:
    response = sign_in("LAW_CLERK").get("/api/reports/options")
    assert response.status_code == 403 and response.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("spec", REPORTS, ids=[r.key for r in REPORTS])
def test_every_report_as_json_csv_and_pdf(
    spec: Any, world: Engine, sign_in: Callable[[str], TestClient]
) -> None:
    client = sign_in("MANAGING_PARTNER")
    params = _params(world, client, spec.key)
    body = _ok(client.get(f"/api/reports/{spec.key}", params=params))
    assert body["key"] == spec.key and body["title"] == spec.title
    assert body["filters_text"] and body["generated_at"]
    columns = [c["key"] for c in body["columns"]]
    # Rows may carry extra keys (ids for linking) and may leave columns out (subtotal rows
    # leave cells blank); every row must still fill at least one displayed column.
    assert all(row and set(columns) & set(row) for row in body["rows"])
    for row in body["rows"]:
        for column in body["columns"]:
            if column["kind"] == "money" and row.get(column["key"]) is not None:
                assert isinstance(row[column["key"]], str)
                Decimal(row[column["key"]])

    csv_response = client.get(f"/api/reports/{spec.key}.csv", params=params)
    assert csv_response.status_code == 200, csv_response.text
    assert csv_response.headers["content-disposition"].startswith(f'attachment; filename="{spec.key}-')
    assert csv_response.headers["content-disposition"].endswith('.csv"')
    table = list(csv.reader(io.StringIO(csv_response.content.decode("utf-8"))))
    assert [c["label"] for c in body["columns"]] == table[0]
    assert len(table) == 1 + len(body["rows"]) + (1 if body["totals"] is not None else 0)

    pdf_response = client.get(f"/api/reports/{spec.key}.pdf", params=params)
    assert pdf_response.status_code == 200, pdf_response.text
    assert pdf_response.headers["content-type"] == "application/pdf"
    assert pdf_response.headers["content-disposition"].endswith('.pdf"')
    assert pdf_response.content.startswith(b"%PDF")


def test_accounting_preview_and_post(sign_in: Callable[[str], TestClient]) -> None:
    client = sign_in("MANAGING_PARTNER")
    query = {"target": "QBO", "year": 2020, "month": 1}
    preview = _ok(client.get("/api/accounting/preview", params=query))
    assert preview["target"] == "QBO"
    assert preview["period_start"] == "2020-01-01" and preview["period_end"] == "2020-01-31"
    assert Decimal(preview["total_debits"]) == Decimal(preview["total_credits"])
    for line in preview["lines"]:
        assert {"account_code", "account_name", "dimension", "debit", "credit", "memo"} <= set(line)

    recent = _ok(client.get("/api/accounting/preview", params={**query, "year": ANCHOR.year, "month": 10}))
    assert recent["lines"]
    debits = sum((Decimal(ln["debit"]) for ln in recent["lines"]), Decimal(0))
    assert Decimal(recent["total_debits"]) == debits

    post = {"target": "QBO", "year": 2020, "month": 1}
    run_id = _ok(client.post("/api/accounting/post", json=post))["run_id"]
    runs = _ok(client.get("/api/accounting/runs", params={"target": "QBO"}))
    run = next(r for r in runs if r["run_id"] == run_id)
    assert run["status"] == "POSTED" and run["posted_at"] and run["created_by_name"]
    assert run["period_start"] == "2020-01-01"

    again = client.post("/api/accounting/post", json=post)
    assert again.status_code == 400 and again.json()["code"] == "ALREADY_POSTED"

    bad = client.get("/api/accounting/preview", params={**query, "target": "SAGE"})
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_TARGET"
