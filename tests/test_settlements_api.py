"""Closing statements JSON API, driven through TestClient on a demo database (the S10 numbers)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.intake.service import SigningService
from aegis.web import auth_routes
from aegis.web.routers import settlements as settlements_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

SIGNED_IN = Callable[[str | None], TestClient]
PAYEES = [
    {"kind": "COST", "payee": "Redwood Court Reporting", "description": "Filing and records costs",
     "amount": "2418.60"},
    {"kind": "LIEN", "payee": "Bayview Regional Clinic", "description": "Medical lien", "amount": "6200.00"},
]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[SIGNED_IN]:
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
            app.include_router(settlements_router.router)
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


def _deposit(world: Engine) -> dict[str, str]:
    sql = (
        "SELECT matter_id, bank_account_id, entry_id FROM trust_ledger_entries "
        "WHERE entry_type = 'DEPOSIT' AND amount = 150000.00"
    )
    with world.connect() as conn:
        row = conn.execute(text(sql)).one()
    return {
        "matter_id": str(row.matter_id),
        "bank_account_id": str(row.bank_account_id),
        "deposit_entry_id": str(row.entry_id),
    }


def _hourly_matter(world: Engine) -> str:
    sql = "SELECT matter_id FROM matters WHERE billing_arrangement = 'HOURLY' ORDER BY matter_number LIMIT 1"
    with world.connect() as conn:
        return str(conn.execute(text(sql)).scalar_one())


def _body(deposit: dict[str, str]) -> dict[str, Any]:
    return {
        "matter_id": deposit["matter_id"],
        "gross": "150000.00",
        "fee_percent": "33.3333",
        "payees": PAYEES,
        "deposit_entry_id": deposit["deposit_entry_id"],
    }


def test_requires_a_session(sign_in: SIGNED_IN) -> None:
    client = sign_in(None)
    assert client.get("/api/settlements").status_code == 401
    assert client.post("/api/settlements", json={}).status_code == 401
    assert client.get(f"/api/settlements/{uuid4()}/pdf").status_code == 401
    assert client.post(f"/api/settlement-lines/{uuid4()}/payout", json={}).status_code == 401


def test_role_without_permission(world: Engine, sign_in: SIGNED_IN) -> None:
    clerk = sign_in("LAW_CLERK")
    deposit = _deposit(world)
    _fails(clerk.get("/api/settlements"), 403, "PERMISSION_DENIED")
    _fails(clerk.get(f"/api/settlements/{uuid4()}"), 403, "PERMISSION_DENIED")
    _fails(clerk.post("/api/settlements", json=_body(deposit)), 403, "PERMISSION_DENIED")
    payout = {"bank_account_id": deposit["bank_account_id"], "amount": "1.00", "memo": "x"}
    _fails(clerk.post(f"/api/settlement-lines/{uuid4()}/payout", json=payout), 403, "PERMISSION_DENIED")


def test_s10_statement_end_to_end(world: Engine, sign_in: SIGNED_IN) -> None:
    client = sign_in("MANAGING_PARTNER")
    deposit = _deposit(world)

    draft = _ok(client.post("/api/settlements", json=_body(deposit)))
    statement_id = draft["statement_id"]
    assert draft["status"] == "DRAFT" and draft["matter_id"] == deposit["matter_id"]
    assert (draft["gross_amount"], draft["fee_amount"], draft["client_net"]) == (
        "150000.00",
        "49999.95",
        "91381.45",
    )
    assert draft["fee_basis"] == "PERCENT" and draft["fee_percent"] == "33.3333"
    assert [line["kind"] for line in draft["lines"]] == ["FEE", "COST", "LIEN", "CLIENT_NET"]
    assert [line["amount"] for line in draft["lines"]] == ["49999.95", "2418.60", "6200.00", "91381.45"]
    assert all(line["remaining"] == line["amount"] for line in draft["lines"])
    assert all(line["paid"] == "0.00" and line["pending"] == "0.00" for line in draft["lines"])

    again = {**_body(deposit), "gross": "150000"}
    replaced = _ok(client.put(f"/api/settlements/{statement_id}", json=again))
    assert replaced["statement_id"] == statement_id and len(replaced["lines"]) == 4
    lien_id = next(line["line_id"] for line in replaced["lines"] if line["kind"] == "LIEN")
    assert _ok(client.get(f"/api/settlements/{statement_id}"))["client_net"] == "91381.45"
    listed = _ok(client.get(f"/api/settlements?matter_id={deposit['matter_id']}"))
    # The demo may already hold a statement on this matter (aegis/demo/settlement_history.py).
    assert statement_id in {s["statement_id"] for s in listed}
    assert all(s["matter_id"] == deposit["matter_id"] for s in listed)
    assert statement_id in {s["statement_id"] for s in _ok(client.get("/api/settlements"))}

    pdf = client.get(f"/api/settlements/{statement_id}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")

    payout = {"bank_account_id": deposit["bank_account_id"], "amount": "6200.00", "memo": "Pay lien"}
    path = f"/api/settlement-lines/{lien_id}/payout"
    _fails(client.post(path, json=payout), 400, "SETTLEMENT_NOT_SIGNED")

    send = {"signer_name": "Marguerite Dunleavy", "signer_email": "m.dunleavy@example.com"}
    sent = _ok(client.post(f"/api/settlements/{statement_id}/send", json=send))
    assert sent["statement"]["status"] == "SENT" and sent["statement"]["sent_at"].endswith("Z")
    assert sent["statement"]["signature_request_id"]
    assert sent["signing_url"].startswith("/sign/")
    _fails(client.put(f"/api/settlements/{statement_id}", json=_body(deposit)), 400, "STATEMENT_LOCKED")
    _fails(client.post(f"/api/settlements/{statement_id}/send", json=send), 400, "STATEMENT_LOCKED")
    _fails(client.post(path, json=payout), 400, "SETTLEMENT_NOT_SIGNED")
    sent_pdf = client.get(f"/api/settlements/{statement_id}/pdf")
    assert sent_pdf.status_code == 200 and sent_pdf.content.startswith(b"%PDF")

    token = sent["signing_url"].removeprefix("/sign/")
    assert SigningService(world).sign(token, "Marguerite Dunleavy").status == "SIGNED"
    signed = _ok(client.get(f"/api/settlements/{statement_id}"))
    assert signed["status"] == "SIGNED" and signed["signed_at"].endswith("Z")

    result = _ok(client.post(path, json=payout))
    assert result["status"] == "PENDING" and result["request_id"]
    after = _ok(client.get(f"/api/settlements/{statement_id}"))
    line = next(x for x in after["lines"] if x["kind"] == "LIEN")
    assert (line["paid"], line["pending"], line["remaining"]) == ("0.00", "6200.00", "0.00")
    over = {**payout, "amount": "0.01"}
    _fails(client.post(path, json=over), 400, "SETTLEMENT_LINE_EXCEEDED")


def test_refusals_void_and_not_found(world: Engine, sign_in: SIGNED_IN) -> None:
    client = sign_in("MANAGING_PARTNER")
    deposit = _deposit(world)
    hourly = {**_body(deposit), "matter_id": _hourly_matter(world)}
    _fails(client.post("/api/settlements", json=hourly), 400, "NOT_CONTINGENCY")
    too_much = {**_body(deposit), "fee_percent": "99"}
    _fails(client.post("/api/settlements", json=too_much), 400, "NEGATIVE_NET")
    not_money = {**_body(deposit), "gross": "lots"}
    _fails(client.post("/api/settlements", json=not_money), 400, "INVALID_AMOUNT")
    bad_kind = {**_body(deposit), "payees": [{**PAYEES[0], "kind": "GIFT"}]}
    _fails(client.post("/api/settlements", json=bad_kind), 400, "INVALID_PAYEE_KIND")
    both = {**_body(deposit), "fee_amount": "100.00"}
    _fails(client.post("/api/settlements", json=both), 400, "FEE_BASIS")
    unknown_matter = {**_body(deposit), "matter_id": str(uuid4())}
    _fails(client.post("/api/settlements", json=unknown_matter), 404, "MATTER_NOT_FOUND")

    fixed = {"matter_id": deposit["matter_id"], "gross": "20000.00", "fee_amount": "5000.00"}
    draft = _ok(client.post("/api/settlements", json=fixed))
    assert draft["fee_basis"] == "FIXED" and draft["fee_percent"] is None
    assert [line["amount"] for line in draft["lines"]] == ["5000.00", "15000.00"]
    base = f"/api/settlements/{draft['statement_id']}"
    _fails(client.post(f"{base}/void", json={"reason": "  "}), 400, "REASON_REQUIRED")
    voided = _ok(client.post(f"{base}/void", json={"reason": "Settlement fell through"}))
    assert voided["status"] == "VOID" and voided["void_reason"] == "Settlement fell through"

    _fails(client.get(f"/api/settlements/{uuid4()}"), 404, "STATEMENT_NOT_FOUND")
    _fails(client.get(f"/api/settlements/{uuid4()}/pdf"), 404, "STATEMENT_NOT_FOUND")
    assert _ok(client.get(f"/api/settlements?matter_id={uuid4()}")) == []
    payout = {"bank_account_id": deposit["bank_account_id"], "amount": "1.00", "memo": "x"}
    _fails(client.post(f"/api/settlement-lines/{uuid4()}/payout", json=payout), 404, "LINE_NOT_FOUND")
