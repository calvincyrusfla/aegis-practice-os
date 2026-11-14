"""Invoice PDF and LEDES downloads against a freshly generated demo database."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, text
from sqlalchemy.engine import make_url

from aegis.billing.invoice_documents import initials, invoice_doc, pdf_bytes
from aegis.billing.ledes import parse_ledes_1998b, validate_ledes_1998b
from aegis.billing.pdf import DEMO_FOOTER
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import invoice_documents as invoice_documents_router

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
INVOICE_DATE = date(2026, 12, 1)
DUE_DATE = date(2026, 12, 31)
PERIOD_START = date(2026, 11, 1)
PERIOD_END = date(2026, 11, 30)
D = Decimal


def test_initials() -> None:
    assert initials("Eleanor Vance") == "EV"
    assert initials("Daniel Okafor") == "DO"
    assert initials("A. Tester") == "AT"
    assert initials("Cher") == "CH"
    assert initials(None) == ""


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_invdocs_{secrets.token_hex(4)}"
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


def _user(connection: Connection, full_name: str) -> Any:
    return connection.execute(
        text("SELECT user_id FROM users WHERE full_name = :n"), {"n": full_name}
    ).scalar_one()


def _invoice(
    connection: Connection,
    firm_id: Any,
    matter_id: Any,
    client_id: Any,
    percent: str,
    lines: list[dict[str, Any]],
) -> tuple[Any, str]:
    number = connection.execute(
        text("SELECT aegis_next_invoice_number(:f, CAST(:d AS date))"), {"f": firm_id, "d": INVOICE_DATE}
    ).scalar_one()
    fees = sum((ln["amount"] for ln in lines if ln["source"] == "TIME"), D("0.00"))
    expenses = sum((ln["amount"] for ln in lines if ln["source"] == "EXPENSE"), D("0.00"))
    adjustments = sum((ln.get("writedown", D("0.00")) for ln in lines), D("0.00"))
    invoice_id = connection.execute(
        text(
            "INSERT INTO invoices (firm_id, invoice_number, matter_id, bill_to_client_id, split_percent, "
            "invoice_date, due_date, period_start, period_end, status, fees_total, expenses_total, "
            "adjustments_total, total, layout, ledes_format) VALUES (:f, :n, :m, :c, CAST(:p AS numeric), "
            ":d, :due, :ps, :pe, 'DRAFT', :fees, :exp, :adj, :total, 'STANDARD_DETAIL', 'LEDES_1998B') "
            "RETURNING invoice_id"
        ),
        {
            "f": firm_id, "n": number, "m": matter_id, "c": client_id, "p": percent,
            "d": INVOICE_DATE, "due": DUE_DATE, "ps": PERIOD_START, "pe": PERIOD_END,
            "fees": fees, "exp": expenses, "adj": adjustments, "total": fees + expenses - adjustments,
        },
    ).scalar_one()
    for order, ln in enumerate(lines):
        connection.execute(
            text(
                "INSERT INTO invoice_lines (firm_id, invoice_id, source, line_date, timekeeper_id, "
                "timekeeper_name, timekeeper_class, description, task_code, activity_code, expense_code, "
                "quantity, rate, amount, writedown_amount, sort_order) VALUES (:f, :i, :source, :d, :tk, "
                ":tkn, :tkc, :desc, :task, :act, :exp, :qty, :rate, :amount, :wd, :o)"
            ),
            {
                "f": firm_id, "i": invoice_id, "source": ln["source"], "d": ln["date"],
                "tk": ln.get("tk"), "tkn": ln.get("tk_name"), "tkc": ln.get("tk_class"),
                "desc": ln["description"], "task": ln.get("task"), "act": ln.get("activity"),
                "exp": ln.get("expense_code"), "qty": ln["qty"], "rate": ln["rate"],
                "amount": ln["amount"], "wd": ln.get("writedown", D("0.00")), "o": order,
            },
        )
    connection.execute(
        text("UPDATE invoices SET status = 'ISSUED', issued_at = now() WHERE invoice_id = :i"),
        {"i": invoice_id},
    )
    return invoice_id, number


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as connection:
            connection.execute(text("SELECT set_config('app.reason', 'Invoice document test setup', true)"))
            firm_id = connection.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            eleanor = _user(connection, "Eleanor Vance")
            daniel = _user(connection, "Daniel Okafor")
            owen = _user(connection, "Owen Marsh")
            matter = connection.execute(
                text(
                    "SELECT m.matter_id, m.matter_number, m.claim_number, c.client_id, c.client_number, "
                    "COALESCE(c.display_name, c.legal_name) AS client_name FROM matters m "
                    "JOIN clients c ON c.client_id = m.client_id "
                    "WHERE c.legal_name = 'Harborline Mutual Insurance' AND m.claim_number IS NOT NULL "
                    "AND EXISTS (SELECT 1 FROM matter_team t WHERE t.matter_id = m.matter_id "
                    "AND t.user_id = :d) "
                    "AND NOT EXISTS (SELECT 1 FROM matter_team t WHERE t.matter_id = m.matter_id "
                    "AND t.user_id = :o) AND m.responsible_attorney_id <> :o "
                    "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
                    "ORDER BY m.matter_number LIMIT 1"
                ),
                {"d": daniel, "o": owen},
            ).one()
            insured = connection.execute(
                text(
                    "SELECT client_id, COALESCE(display_name, legal_name) AS name FROM clients "
                    "WHERE client_id <> :c AND status = 'ACTIVE' AND NOT EXISTS ("
                    "SELECT 1 FROM matter_split_payers s WHERE s.client_id = clients.client_id) "
                    "ORDER BY client_number LIMIT 1"
                ),
                {"c": matter.client_id},
            ).one()
            connection.execute(
                text("DELETE FROM matter_split_payers WHERE matter_id = :m"), {"m": matter.matter_id}
            )
            connection.execute(
                text(
                    "INSERT INTO matter_split_payers (matter_id, client_id, firm_id, percent, is_primary) "
                    "VALUES (:m, :a, :f, 80, true), (:m, :b, :f, 20, false)"
                ),
                {"m": matter.matter_id, "a": matter.client_id, "b": insured.client_id, "f": firm_id},
            )
            main_lines = [
                {
                    "source": "TIME", "date": date(2026, 11, 2), "tk": eleanor, "tk_name": "Eleanor Vance",
                    "tk_class": "PARTNER", "description": "Review coverage position letter",
                    "task": "L120", "activity": "A104", "qty": D("1.50"), "rate": D("395.0000"),
                    "amount": D("592.50"),
                },
                {
                    "source": "TIME", "date": date(2026, 11, 3), "tk": daniel, "tk_name": "Daniel Okafor",
                    "tk_class": "ASSOCIATE", "description": "Draft answer and affirmative defenses",
                    "task": "L210", "activity": "A103", "qty": D("2.00"), "rate": D("250.0000"),
                    "amount": D("500.00"), "writedown": D("50.00"),
                },
                {
                    "source": "EXPENSE", "date": date(2026, 11, 4), "description": "Court filing fee",
                    "expense_code": "E112", "qty": D("1.00"), "rate": D("85.0000"), "amount": D("85.00"),
                },
            ]
            main_id, main_number = _invoice(
                connection, firm_id, matter.matter_id, matter.client_id, "80", main_lines
            )
            share_lines = [
                {
                    "source": "TIME", "date": date(2026, 11, 3), "tk": daniel, "tk_name": "Daniel Okafor",
                    "tk_class": "ASSOCIATE", "description": "Draft answer and affirmative defenses",
                    "task": "L210", "activity": "A103", "qty": D("0.50"), "rate": D("250.0000"),
                    "amount": D("125.00"),
                },
            ]
            share_id, share_number = _invoice(
                connection, firm_id, matter.matter_id, insured.client_id, "20", share_lines
            )
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "eleanor": eleanor,
            "matter": matter,
            "insured_name": insured.name,
            "main_id": str(main_id),
            "main_number": main_number,
            "share_id": str(share_id),
            "share_number": share_number,
        }


def _app(settings: Settings, engine: Engine) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(invoice_documents_router.router)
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


def _error(response: Any) -> str:
    assert response.status_code >= 400, response.text
    return str(response.json()["code"])


@pytest.mark.db
def test_pdf_from_the_service(world: dict[str, Any]) -> None:
    engine: Engine = world["engine"]
    with firm_session(engine, world["firm_id"], world["eleanor"]) as session:
        doc = invoice_doc(session, UUID(world["main_id"]), True)
        data = pdf_bytes(session, UUID(world["main_id"]), True, compress=False)
    expected_note = (
        "This invoice is 80% of the fees and costs for this matter; "
        f"the balance is billed to {world['insured_name']}."
    )
    assert doc.split_note == expected_note
    assert doc.invoice_number == world["main_number"]
    assert doc.bill_to.name == world["matter"].client_name
    assert doc.bill_to.attention == "Harborline Claims Office"
    assert doc.bill_to.address_lines
    assert doc.claim_number == world["matter"].claim_number
    assert doc.firm.name == "Hale & Whitcombe LLP"
    assert doc.firm.phone == "(555) 555-0100"
    assert doc.remittance_lines and doc.is_demo
    assert [ln.kind for ln in doc.lines] == ["FEE", "FEE", "EXPENSE"]
    assert [ln.timekeeper_initials for ln in doc.lines[:2]] == ["EV", "DO"]
    assert str(doc.total) == "1127.50"

    assert data.startswith(b"%PDF")
    assert world["main_number"].encode() in data
    assert b"Harborline Mutual Insurance" in data
    assert b"Harborline Claims Office" in data
    assert b"This invoice is 80% of the fees" in data
    assert DEMO_FOOTER.encode() in data

    with firm_session(engine, world["firm_id"], world["eleanor"]) as session:
        share = invoice_doc(session, UUID(world["share_id"]), False)
    assert share.split_note is not None and share.split_note.startswith("This invoice is 20% ")
    assert share.split_note.endswith(f"billed to {world['matter'].client_name}.")
    assert share.is_demo is False


@pytest.mark.db
def test_pdf_route(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    response = daniel.get(f"/api/billing/invoices/{world['main_id']}/pdf")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("inline")
    assert f'filename="{world["main_number"]}.pdf"' in disposition
    assert response.content.startswith(b"%PDF")

    victor = sign_in("Victor Lund")
    assert victor.get(f"/api/billing/invoices/{world['main_id']}/pdf").status_code == 200

    missing = "00000000-0000-0000-0000-000000000000"
    assert _error(daniel.get(f"/api/billing/invoices/{missing}/pdf")) == "INVOICE_NOT_FOUND"


@pytest.mark.db
def test_ledes_routes(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    response = daniel.get(f"/api/billing/invoices/{world['main_id']}/ledes")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert validate_ledes_1998b(body) == []
    assert "|PT|" in body and "|AS|" in body
    assert world["matter"].claim_number in body
    [invoice] = parse_ledes_1998b(body)
    assert invoice.invoice_number == world["main_number"]
    assert invoice.client_id == world["matter"].client_number
    assert invoice.law_firm_matter_id == world["matter"].matter_number
    assert invoice.client_matter_id == world["matter"].claim_number
    assert invoice.law_firm_id == "99-9999999"
    assert [ln.timekeeper_id for ln in invoice.lines] == ["EV", "DO", ""]
    assert [ln.line_type for ln in invoice.lines] == ["F", "F", "E"]
    assert str(invoice.lines[1].adjustment) == "-50.00"
    assert str(invoice.lines[1].total) == "450.00"

    both = daniel.post("/api/billing/ledes", json={"invoice_ids": [world["main_id"], world["share_id"]]})
    assert both.status_code == 200, both.text
    assert validate_ledes_1998b(both.text) == []
    numbers = [inv.invoice_number for inv in parse_ledes_1998b(both.text)]
    assert numbers == [world["main_number"], world["share_number"]]


@pytest.mark.db
def test_timekeeper_not_on_the_matter_is_refused(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    owen = sign_in("Owen Marsh")
    assert _error(owen.get(f"/api/billing/invoices/{world['main_id']}/pdf")) == "PERMISSION_DENIED"
    assert _error(owen.get(f"/api/billing/invoices/{world['main_id']}/ledes")) == "PERMISSION_DENIED"
    refused = owen.post("/api/billing/ledes", json={"invoice_ids": [world["main_id"]]})
    assert _error(refused) == "PERMISSION_DENIED"
