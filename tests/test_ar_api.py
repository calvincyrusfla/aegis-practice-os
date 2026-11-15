"""A/R JSON API under /api/ar, driven through TestClient as signed-in demo users."""

from __future__ import annotations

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
from aegis.web import auth_routes
from aegis.web.routers import ar as ar_router
from tests.test_invoices import ANCHOR, MISSING, SECRET, _fresh_engine, _insert_invoice

pytestmark = pytest.mark.db

BASE = "/api/ar"
AS_OF = "2027-01-31"


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.reason', 'A/R API test setup', true)"))
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            matter = conn.execute(
                text("SELECT matter_id, client_id, matter_number FROM matters ORDER BY matter_number LIMIT 1")
            ).one()
            other = conn.execute(
                text(
                    "SELECT matter_id, client_id, matter_number FROM matters "
                    "WHERE client_id <> :c ORDER BY matter_number LIMIT 1"
                ),
                {"c": matter.client_id},
            ).one()
            pay = _insert_invoice(conn, firm_id, other, "2026-12-01", [("TIME", "300.00", "Research")])
            credit = _insert_invoice(conn, firm_id, matter, "2026-12-02", [("TIME", "550.00", "Motion")])
            wipe = _insert_invoice(conn, firm_id, matter, "2026-12-03", [("TIME", "80.00", "Call")])
        yield {"engine": engine, "matter": matter, "other": other, "pay": pay, "credit": credit, "wipe": wipe}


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
            app.include_router(ar_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["full_name"] == full_name)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _bank(client: TestClient) -> str:
    response = client.get(f"{BASE}/bank-accounts")
    assert response.status_code == 200, response.text
    accounts = response.json()
    assert accounts and set(accounts[0]) == {"bank_account_id", "name"}
    return str(accounts[0]["bank_account_id"])


def test_aging_matches_open_items(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    items = kerr.get(f"{BASE}/open-items")
    assert items.status_code == 200, items.text
    rows = items.json()
    ids = {r["invoice_id"] for r in rows}
    assert {world["pay"], world["credit"], world["wipe"]} <= ids
    sample = next(r for r in rows if r["invoice_id"] == world["pay"])
    assert sample["total"] == "300.00" and sample["balance"] == "300.00" and sample["paid"] == "0.00"
    assert sample["invoice_date"] == "2026-12-01" and sample["disputed"] is False
    assert set(sample) >= {"matter_number", "bucket", "days_overdue", "due_date", "adjusted", "client_id"}

    aging = kerr.get(f"{BASE}/aging", params={"as_of": AS_OF})
    assert aging.status_code == 200, aging.text
    report = aging.json()
    assert report["as_of"] == AS_OF and report["buckets"][0] == "0-30"
    total = sum(Decimal(r["balance"]) for r in rows)
    assert Decimal(report["grand_total"]) == total
    assert sum(Decimal(v) for v in report["bucket_totals"].values()) == total
    for row in report["rows"]:
        mine = sum(Decimal(r["balance"]) for r in rows if r["client_id"] == row["client_id"])
        assert Decimal(row["total"]) == mine
        assert set(row["buckets"]) == set(report["buckets"])

    by_client = kerr.get(f"{BASE}/open-items", params={"client_id": str(world["matter"].client_id)})
    assert {r["client_id"] for r in by_client.json()} == {str(world["matter"].client_id)}
    by_matter = kerr.get(f"{BASE}/open-items", params={"matter_id": str(world["matter"].matter_id)})
    assert {r["matter_id"] for r in by_matter.json()} == {str(world["matter"].matter_id)}
    assert kerr.get(f"{BASE}/aging", params={"as_of": "not-a-date"}).status_code == 422
    assert kerr.get(f"{BASE}/aging").status_code == 200


def test_check_payment_auto_applies(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    body = {
        "client_id": str(world["other"].client_id),
        "received_on": "2026-12-10",
        "method": "CHECK",
        "amount": "100.00",
        "bank_account_id": _bank(kerr),
        "reference": "1042",
    }
    response = kerr.post(f"{BASE}/payments", json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["unapplied"] == "0.00"
    assert sum(Decimal(a["amount"]) for a in result["applications"]) == Decimal("100.00")

    # Explicit split to a chosen invoice; the rest stays unapplied and can be applied later.
    split = {
        **body,
        "amount": "40.00",
        "reference": "1043",
        "allocations": [{"invoice_id": world["pay"], "amount": "15.00"}],
    }
    partial = kerr.post(f"{BASE}/payments", json=split)
    assert partial.status_code == 200, partial.text
    assert partial.json()["applications"] == [{"invoice_id": world["pay"], "amount": "15.00"}]
    assert partial.json()["unapplied"] == "25.00"
    payment_id = partial.json()["payment_id"]
    unapplied = kerr.get(f"{BASE}/payments/unapplied", params={"client_id": body["client_id"]})
    assert unapplied.status_code == 200, unapplied.text
    entry = next(p for p in unapplied.json() if p["payment_id"] == payment_id)
    assert entry["amount"] == "40.00" and entry["unapplied"] == "25.00"
    assert entry["received_on"] == "2026-12-10"

    applied = kerr.post(f"{BASE}/payments/{payment_id}/apply", json={"applied_on": "2026-12-11"})
    assert applied.status_code == 200, applied.text
    assert applied.json()["unapplied"] == "0.00"
    again = kerr.post(f"{BASE}/payments/{payment_id}/apply", json={"applied_on": "2026-12-11"})
    assert again.status_code == 400 and again.json()["code"] == "NOTHING_TO_APPLY"

    returned = kerr.post(
        f"{BASE}/payments/{payment_id}/return", json={"returned_on": "2026-12-12", "reason": "Bounced"}
    )
    assert returned.status_code == 200, returned.text
    no_reason = kerr.post(
        f"{BASE}/payments/{payment_id}/return", json={"returned_on": "2026-12-12", "reason": " "}
    )
    assert no_reason.status_code == 400 and no_reason.json()["code"] == "REASON_REQUIRED"


def test_associate_is_refused(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    brandt = sign_in("Daniel Okafor")
    payment = {
        "client_id": str(world["matter"].client_id),
        "received_on": "2026-12-10",
        "method": "CHECK",
        "amount": "10.00",
        "bank_account_id": MISSING,
    }
    for response in (
        brandt.post(f"{BASE}/payments", json=payment),
        brandt.get(f"{BASE}/payments/unapplied"),
        brandt.post(f"{BASE}/payments/{MISSING}/apply", json={"applied_on": "2026-12-10"}),
        brandt.post(f"{BASE}/payments/{MISSING}/return", json={"returned_on": "2026-12-10", "reason": "x"}),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "PERMISSION_DENIED"
    write_off = {
        "amount": "10.00",
        "adjusted_on": "2026-12-10",
        "reason_code": "SMALL_BALANCE",
        "note": "Tiny balance",
    }
    refused = brandt.post(f"{BASE}/invoices/{world['wipe']}/write-off", json=write_off)
    assert refused.status_code == 403 and refused.json()["code"] == "PERMISSION_DENIED"
    credit = brandt.post(
        f"{BASE}/invoices/{world['credit']}/credit", json={**write_off, "reason_code": "OTHER"}
    )
    assert credit.status_code == 403 and credit.json()["code"] == "PERMISSION_DENIED"


def test_credit_write_off_and_dispute_round_trip(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    kerr = sign_in("Hannah Kerr")
    invoice = world["credit"]
    account = f"{BASE}/invoices/{invoice}/account"
    start = kerr.get(account, params={"as_of": AS_OF})
    assert start.status_code == 200, start.text
    assert start.json()["total"] == "550.00" and start.json()["balance"] == "550.00"
    assert start.json()["bucket"] == "31-60" and start.json()["applications"] == []

    credit = kerr.post(
        f"{BASE}/invoices/{invoice}/credit",
        json={"amount": "50.00", "adjusted_on": "2026-12-05", "reason_code": "COURTESY", "note": "Goodwill"},
    )
    assert credit.status_code == 200, credit.text
    bad_reason = kerr.post(
        f"{BASE}/invoices/{invoice}/credit",
        json={"amount": "5.00", "adjusted_on": "2026-12-05", "reason_code": "NOPE", "note": "x"},
    )
    assert bad_reason.status_code == 400 and bad_reason.json()["code"] == "WRONG_REASON_CODE"

    opened = kerr.post(
        f"{BASE}/invoices/{invoice}/disputes", json={"opened_on": "2026-12-06", "reason": "Hours too high"}
    )
    assert opened.status_code == 200, opened.text
    dispute_id = opened.json()["dispute_id"]
    twice = kerr.post(
        f"{BASE}/invoices/{invoice}/disputes", json={"opened_on": "2026-12-07", "reason": "Again"}
    )
    assert twice.status_code == 400 and twice.json()["code"] == "DISPUTE_ALREADY_OPEN"
    assert next(r for r in kerr.get(f"{BASE}/open-items").json() if r["invoice_id"] == invoice)["disputed"]

    mid = kerr.get(account, params={"as_of": AS_OF}).json()
    assert mid["balance"] == "500.00" and mid["adjusted"] == "50.00"
    assert mid["adjustments"][0]["kind"] == "CREDIT" and mid["adjustments"][0]["amount"] == "50.00"
    assert mid["disputes"][0]["status"] == "OPEN" and mid["disputes"][0]["resolved_on"] is None

    early = kerr.post(
        f"{BASE}/disputes/{dispute_id}/resolve", json={"resolved_on": "2026-12-01", "resolution": "Fixed"}
    )
    assert early.status_code == 400 and early.json()["code"] == "RESOLVED_TOO_EARLY"
    resolved = kerr.post(
        f"{BASE}/disputes/{dispute_id}/resolve", json={"resolved_on": "2026-12-08", "resolution": "Agreed"}
    )
    assert resolved.status_code == 200, resolved.text
    end = kerr.get(account, params={"as_of": AS_OF}).json()
    assert end["disputes"][0]["status"] == "RESOLVED" and end["disputes"][0]["resolution"] == "Agreed"

    reminder = kerr.post(
        f"{BASE}/invoices/{invoice}/reminders", json={"sent_on": "2026-12-20", "level": 1, "channel": "EMAIL"}
    )
    assert reminder.status_code == 200, reminder.text
    assert reminder.json()["level"] == 1
    dup = kerr.post(f"{BASE}/invoices/{invoice}/reminders", json={"sent_on": "2026-12-21", "level": 1})
    assert dup.status_code == 400 and dup.json()["code"] == "REMINDER_ALREADY_SENT"
    assert kerr.get(account).json()["reminders"][0]["level"] == 1

    wipe = kerr.post(
        f"{BASE}/invoices/{world['wipe']}/write-off",
        json={"amount": "80.00", "adjusted_on": "2026-12-09", "reason_code": "UNCOLLECTIBLE", "note": "Gone"},
    )
    assert wipe.status_code == 200, wipe.text
    assert kerr.get(f"{BASE}/invoices/{world['wipe']}/account").json()["balance"] == "0.00"


def test_validation_and_missing(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    kerr = sign_in("Hannah Kerr")
    body = {
        "client_id": str(world["matter"].client_id),
        "received_on": "2026-12-10",
        "method": "CHECK",
        "amount": "10.00",
        "bank_account_id": _bank(kerr),
    }
    bad_method = kerr.post(f"{BASE}/payments", json={**body, "method": "BARTER"})
    assert bad_method.status_code == 400 and bad_method.json()["code"] == "INVALID_METHOD"
    trust_method = kerr.post(f"{BASE}/payments", json={**body, "method": "TRUST"})
    assert trust_method.json()["code"] == "TRUST_PAYMENT_HERE"
    for amount in ("abc", "0.00", "-5.00"):
        response = kerr.post(f"{BASE}/payments", json={**body, "amount": amount})
        assert response.status_code == 400 and response.json()["code"] == "INVALID_AMOUNT"
    missing_field = kerr.post(f"{BASE}/payments", json={"client_id": body["client_id"]})
    assert missing_field.status_code == 422
    bad_date = kerr.post(f"{BASE}/payments", json={**body, "received_on": "yesterday"})
    assert bad_date.status_code == 422
    no_client = kerr.post(f"{BASE}/payments", json={**body, "client_id": MISSING})
    assert no_client.status_code == 404 and no_client.json()["code"] == "CLIENT_NOT_FOUND"
    no_invoice = kerr.get(f"{BASE}/invoices/{MISSING}/account")
    assert no_invoice.status_code == 404 and no_invoice.json()["code"] == "INVOICE_NOT_FOUND"
    no_dispute = kerr.post(
        f"{BASE}/disputes/{MISSING}/resolve", json={"resolved_on": "2026-12-10", "resolution": "x"}
    )
    assert no_dispute.status_code == 404 and no_dispute.json()["code"] == "DISPUTE_NOT_FOUND"
    no_payment = kerr.post(f"{BASE}/payments/{MISSING}/apply", json={"applied_on": "2026-12-10"})
    assert no_payment.status_code == 404 and no_payment.json()["code"] == "PAYMENT_NOT_FOUND"


def test_trust_application_errors(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    brandt = sign_in("Daniel Okafor")
    refused = brandt.post(
        f"{BASE}/invoices/{world['pay']}/trust-application",
        json={"amount": "10.00", "applied_on": "2026-12-10"},
    )
    assert refused.status_code == 403 and refused.json()["code"] == "PERMISSION_DENIED"
    kerr = sign_in("Hannah Kerr")
    missing = kerr.post(
        f"{BASE}/invoices/{MISSING}/trust-application", json={"amount": "10.00", "applied_on": "2026-12-10"}
    )
    assert missing.status_code == 404 and missing.json()["code"] == "INVOICE_NOT_FOUND"
    bad = kerr.post(
        f"{BASE}/invoices/{world['pay']}/trust-application",
        json={"amount": "abc", "applied_on": "2026-12-10"},
    )
    assert bad.status_code == 400 and bad.json()["code"] == "INVALID_AMOUNT"
    unknown = kerr.post(f"{BASE}/trust-requests/{MISSING}/settle")
    assert unknown.status_code == 404 and unknown.json()["code"] == "REQUEST_NOT_FOUND"
    assert brandt.post(f"{BASE}/trust-requests/{MISSING}/settle").status_code == 403
