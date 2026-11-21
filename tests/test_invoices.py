"""Invoice service and API (list, detail, send, void, credit memos) on top of the demo firm."""

from __future__ import annotations

import secrets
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

from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import invoices as invoices_router

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
BASE = "/api/billing/invoices"
MISSING = "00000000-0000-4000-8000-000000000000"

pytestmark = pytest.mark.db


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_invoices_{secrets.token_hex(4)}"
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


def _insert_invoice(
    conn: Any, firm_id: Any, matter: Any, day: str, lines: list[tuple[str, str, str]], status: str = "ISSUED"
) -> str:
    """Insert an invoice as the owner: a draft with its lines, then moved to its status."""
    invoice_day = date.fromisoformat(day)
    number = conn.execute(
        text("SELECT aegis_next_invoice_number(:f, :d)"), {"f": firm_id, "d": invoice_day}
    ).scalar_one()
    fees = sum((Decimal(a) for s, a, _d in lines if s != "EXPENSE"), Decimal("0"))
    expenses = sum((Decimal(a) for s, a, _d in lines if s == "EXPENSE"), Decimal("0"))
    invoice_id = conn.execute(
        text(
            "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, invoice_date, "
            "due_date, status, fees_total, expenses_total, total) "
            "VALUES (:f, :n, :m, :c, :d, :due, 'DRAFT', :fees, :exp, :tot) RETURNING invoice_id"
        ),
        {
            "f": firm_id,
            "n": number,
            "m": matter.matter_id,
            "c": matter.client_id,
            "d": invoice_day,
            "due": date(2026, 12, 31),
            "fees": fees,
            "exp": expenses,
            "tot": fees + expenses,
        },
    ).scalar_one()
    for order, (source, amount, description) in enumerate(lines):
        conn.execute(
            text(
                "INSERT INTO invoice_lines (firm_id, invoice_id, source, line_date, description, "
                "quantity, amount, sort_order) VALUES (:f, :i, :s, :d, :desc, 1, :a, :o)"
            ),
            {"f": firm_id, "i": invoice_id, "s": source, "d": invoice_day, "desc": description,
             "a": Decimal(amount), "o": order},
        )
    conn.execute(
        text("UPDATE invoices SET status = :s WHERE invoice_id = :i"), {"s": status, "i": invoice_id}
    )
    return str(invoice_id)


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.reason', 'Invoice test setup', true)"))
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            daniel = conn.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Daniel Okafor'")
            ).scalar_one()
            mine = conn.execute(
                text(
                    "SELECT m.matter_id, m.client_id, m.matter_number FROM matters m "
                    "JOIN matter_team t ON t.matter_id = m.matter_id AND t.user_id = :u "
                    "ORDER BY m.matter_number LIMIT 1"
                ),
                {"u": daniel},
            ).one()
            other = conn.execute(
                text(
                    "SELECT matter_id, client_id, matter_number FROM matters WHERE matter_id NOT IN "
                    "(SELECT matter_id FROM matter_team WHERE user_id = :u) ORDER BY matter_number LIMIT 1"
                ),
                {"u": daniel},
            ).one()
            sent = _insert_invoice(conn, firm_id, mine, "2026-12-01", [("TIME", "300.00", "Research")])
            conn.execute(
                text("UPDATE invoices SET status = 'SENT', sent_at = now(), sent_via = 'EMAIL' "
                     "WHERE invoice_id = :i"),
                {"i": sent},
            )
            issued = _insert_invoice(
                conn,
                firm_id,
                mine,
                "2026-12-02",
                [
                    ("TIME", "400.00", "Drafting motion"),
                    ("TIME", "100.00", "Call"),
                    ("EXPENSE", "50.00", "Filing"),
                ],
            )
            hidden = _insert_invoice(conn, firm_id, other, "2026-12-03", [("TIME", "200.00", "Other work")])
        yield {
            "engine": engine,
            "mine": mine,
            "other": other,
            "sent": sent,
            "issued": issued,
            "hidden": hidden,
        }


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(full_name: str) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = engine
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(invoices_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["full_name"] == full_name)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ids(response: Any) -> set[str]:
    assert response.status_code == 200, response.text
    return {i["invoice_id"] for i in response.json()["invoices"]}


def test_list_filters_and_paging(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    everything = kerr.get(BASE)
    # The demo billing history already holds hundreds of invoices; the test's own are the newest.
    assert {world["sent"], world["issued"], world["hidden"]} <= _ids(everything)
    body = everything.json()
    with world["engine"].connect() as conn:
        db_total = conn.execute(text("SELECT count(*) FROM invoices")).scalar_one()
    assert body["total_count"] == db_total >= 3
    assert body["page"] == 1 and body["page_size"] == 50
    assert len(body["invoices"]) == min(50, db_total)
    # Paging returns the remaining ones, each invoice exactly once.
    seen = [i["invoice_id"] for i in body["invoices"]]
    page = 2
    while len(seen) < db_total:
        rest = kerr.get(BASE, params={"page": page}).json()["invoices"]
        assert rest
        seen.extend(i["invoice_id"] for i in rest)
        page += 1
    assert len(seen) == len(set(seen)) == db_total
    assert {world["sent"], world["issued"], world["hidden"]} <= set(seen)
    summary = next(i for i in body["invoices"] if i["invoice_id"] == world["issued"])
    assert summary["total"] == "550.00" and summary["fees_total"] == "500.00"
    assert summary["expenses_total"] == "50.00" and summary["status"] == "ISSUED"
    assert summary["credit_of_invoice_number"] is None and summary["sent_at"] is None

    # The history's invoices are all dated before December 2026, so a date window isolates the test's own.
    december = {"from": "2026-12-01", "to": "2026-12-31"}
    assert _ids(kerr.get(BASE, params={"status": "SENT", **december})) == {world["sent"]}
    by_matter = kerr.get(BASE, params={"matter_id": str(world["other"].matter_id), **december})
    assert _ids(by_matter) == {world["hidden"]}
    by_client = kerr.get(BASE, params={"client_id": str(world["other"].client_id), **december})
    assert world["hidden"] in _ids(by_client)
    window = kerr.get(BASE, params={"from": "2026-12-02", "to": "2026-12-02"})
    assert _ids(window) == {world["issued"]}
    by_text = kerr.get(BASE, params={"q": world["other"].matter_number, **december})
    assert _ids(by_text) >= {world["hidden"]}
    # Without the window, the history's SENT invoices are listed too.
    all_sent = kerr.get(BASE, params={"status": "SENT"}).json()
    assert all_sent["total_count"] > 1 and all_sent["invoices"]
    number = summary["invoice_number"]
    assert _ids(kerr.get(BASE, params={"q": number.lower()})) == {world["issued"]}
    assert _ids(kerr.get(BASE, params={"q": "no-such-text-anywhere"})) == set()

    first = kerr.get(BASE, params={"page": 1, "page_size": 1}).json()
    second = kerr.get(BASE, params={"page": 2, "page_size": 1}).json()
    assert first["total_count"] == second["total_count"] >= 3
    assert len(first["invoices"]) == len(second["invoices"]) == 1
    assert first["invoices"][0]["invoice_id"] != second["invoices"][0]["invoice_id"]
    assert kerr.get(BASE, params={"page": 0}).json()["code"] == "INVALID_PAGE"
    assert kerr.get(BASE, params={"status": "NOPE"}).json()["code"] == "INVALID_STATUS"


def test_timekeeper_sees_only_own_matters(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    daniel = sign_in("Daniel Okafor")
    ids = _ids(daniel.get(BASE))
    assert {world["sent"], world["issued"]} <= ids
    assert world["hidden"] not in ids
    assert daniel.get(f"{BASE}/{world['hidden']}").json()["code"] == "INVOICE_NOT_FOUND"
    assert daniel.get(f"{BASE}/{world['issued']}").status_code == 200
    assert sign_in("Hannah Kerr").get(f"{BASE}/{world['hidden']}").status_code == 200


def test_ebilling_filter_and_status(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    with world["engine"].connect() as conn:
        s8 = str(
            conn.execute(
                text("SELECT invoice_id FROM ebilling_submissions WHERE status = 'REJECTED'")
            ).scalar_one()
        )
    # The demo S8 Harborline invoice (docs/demo-edition.md section 8) is the only rejected one.
    rejected = kerr.get(BASE, params={"ebilling": "rejected"})
    assert _ids(rejected) == {s8}
    row = rejected.json()["invoices"][0]
    assert row["ebilling_status"] == "REJECTED" and "Harborline" in row["bill_to_name"]
    assert rejected.json()["total_count"] == 1

    accepted = kerr.get(BASE, params={"ebilling": "accepted", "page_size": 200}).json()
    assert accepted["total_count"] >= 1 and accepted["invoices"]
    assert {i["ebilling_status"] for i in accepted["invoices"]} == {"ACCEPTED"}
    assert s8 not in {i["invoice_id"] for i in accepted["invoices"]}

    december = {"from": "2026-12-01", "to": "2026-12-31"}
    none = kerr.get(BASE, params={"ebilling": "none", **december})
    assert {world["sent"], world["issued"], world["hidden"]} <= _ids(none)
    assert all(i["ebilling_status"] is None for i in none.json()["invoices"])
    # Other filters still apply alongside it.
    assert _ids(kerr.get(BASE, params={"ebilling": "rejected", **december})) == set()
    assert _ids(kerr.get(BASE, params={"ebilling": "none", "status": "SENT", **december})) == {world["sent"]}
    assert kerr.get(BASE, params={"ebilling": "maybe"}).json()["code"] == "INVALID_EBILLING"
    everything = kerr.get(BASE).json()["invoices"]
    assert all("ebilling_status" in i for i in everything)


def test_detail_with_lines_and_credits(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    detail = kerr.get(f"{BASE}/{world['issued']}").json()
    assert [ln["description"] for ln in detail["lines"]] == ["Drafting motion", "Call", "Filing"]
    assert detail["lines"][0]["amount"] == "400.00" and detail["lines"][0]["rate"] is None
    assert detail["credits"] == []
    assert kerr.get(f"{BASE}/{MISSING}").json()["code"] == "INVOICE_NOT_FOUND"


def test_send_rules(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    daniel = sign_in("Daniel Okafor")
    target = f"{BASE}/{world['issued']}/send"
    assert daniel.post(target, json={"via": "EMAIL"}).json()["code"] == "PERMISSION_DENIED"
    kerr = sign_in("Hannah Kerr")
    assert kerr.post(target, json={"via": "CARRIER_PIGEON"}).json()["code"] == "INVALID_VIA"
    again = kerr.post(f"{BASE}/{world['sent']}/send", json={"via": "PRINT"})
    assert again.status_code == 400 and again.json()["code"] == "ALREADY_SENT"


def test_void_credit_and_send_flow(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    engine: Engine = world["engine"]
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Invoice test setup', true)"))
        firm_id = conn.execute(text("SELECT firm_id FROM firms LIMIT 1")).scalar_one()
        flow = _insert_invoice(
            conn, firm_id, world["mine"], "2026-12-04", [("TIME", "400.00", "A"), ("TIME", "100.00", "B")]
        )
        doomed = _insert_invoice(conn, firm_id, world["mine"], "2026-12-05", [("TIME", "80.00", "C")])
    kerr = sign_in("Hannah Kerr")
    daniel = sign_in("Daniel Okafor")

    # credit memo by amount: permissions, reason, size, then success
    credit_url = f"{BASE}/{flow}/credit"
    assert daniel.post(credit_url, json={"reason": "x", "amount": "10"}).json()["code"] == "PERMISSION_DENIED"
    assert kerr.post(credit_url, json={"reason": " ", "amount": "10"}).json()["code"] == "REASON_REQUIRED"
    too_big = kerr.post(credit_url, json={"reason": "Overbilled", "amount": "500.01"})
    assert too_big.status_code == 400 and too_big.json()["code"] == "CREDIT_TOO_LARGE"
    ok = kerr.post(credit_url, json={"reason": "Overbilled", "amount": "125.50"})
    assert ok.status_code == 200, ok.text
    memo = ok.json()
    assert memo["total"] == "-125.50" and memo["fees_total"] == "-125.50" and memo["status"] == "ISSUED"
    assert memo["credit_of_invoice_number"] == kerr.get(f"{BASE}/{flow}").json()["invoice_number"]
    assert memo["invoice_number"].startswith("INV-")

    # the remaining credit is what is left after earlier credit memos
    rest = kerr.post(credit_url, json={"reason": "More", "amount": "374.51"})
    assert rest.json()["code"] == "CREDIT_TOO_LARGE"

    # credit memo by lines
    lines = kerr.get(f"{BASE}/{flow}").json()["lines"]
    line_b = next(ln["invoice_line_id"] for ln in lines if ln["description"] == "B")
    by_line = kerr.post(credit_url, json={"reason": "Call not owed", "line_ids": [line_b]})
    assert by_line.status_code == 200, by_line.text
    assert by_line.json()["total"] == "-100.00"
    memo_detail = kerr.get(f"{BASE}/{by_line.json()['invoice_id']}").json()
    assert [ln["amount"] for ln in memo_detail["lines"]] == ["-100.00"]
    assert len(kerr.get(f"{BASE}/{flow}").json()["credits"]) == 2
    assert kerr.post(credit_url, json={"reason": "r"}).json()["code"] == "INVALID_CREDIT"

    # send, then a sent invoice can still be voided; a void one cannot change again
    sent = kerr.post(f"{BASE}/{flow}/send", json={"via": "portal"})
    assert sent.status_code == 200 and sent.json()["status"] == "SENT"
    assert sent.json()["sent_via"] == "PORTAL" and sent.json()["sent_at"] is not None

    void_url = f"{BASE}/{doomed}/void"
    assert daniel.post(void_url, json={"reason": "Mistake"}).json()["code"] == "PERMISSION_DENIED"
    assert kerr.post(void_url, json={"reason": ""}).json()["code"] == "REASON_REQUIRED"
    voided = kerr.post(void_url, json={"reason": "Wrong client"})
    assert voided.status_code == 200 and voided.json()["status"] == "VOID"
    assert kerr.post(void_url, json={"reason": "Again"}).json()["code"] == "ALREADY_VOID"
    assert kerr.post(f"{BASE}/{doomed}/send", json={"via": "EMAIL"}).json()["code"] == "ALREADY_VOID"
    assert kerr.post(f"{BASE}/{doomed}/credit", json={"reason": "r", "amount": "1"}).json()["code"] == (
        "ALREADY_VOID"
    )
    assert kerr.post(f"{BASE}/{flow}/void", json={"reason": "Closed"}).json()["status"] == "VOID"
