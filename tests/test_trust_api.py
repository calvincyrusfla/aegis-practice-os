"""Trust JSON API under /api/trust, driven through TestClient as signed-in demo users.

Each user is the first user of a role in /api/demo/sign-in-options.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import trust as trust_router
from tests.test_invoices import ANCHOR, MISSING, SECRET, _fresh_engine

pytestmark = pytest.mark.db

BASE = "/api/trust"


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.reason', 'Trust API test setup', true)"))
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            bank = conn.execute(
                text(
                    "SELECT bank_account_id FROM bank_accounts WHERE firm_id = :f AND kind = 'TRUST' "
                    "AND is_active ORDER BY display_name, bank_account_id LIMIT 1"
                ),
                {"f": firm_id},
            ).scalar_one()
            fresh = conn.execute(
                text(
                    "SELECT m.matter_id FROM matters m WHERE m.firm_id = :f AND NOT EXISTS "
                    "(SELECT 1 FROM matter_trust_balances b WHERE b.matter_id = m.matter_id) "
                    "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
                    "ORDER BY m.matter_number LIMIT 2"
                ),
                {"f": firm_id},
            ).scalars().all()
            assert len(fresh) == 2
            bookkeeper = conn.execute(
                text(
                    "SELECT u.user_id FROM users u JOIN user_roles ur ON ur.user_id = u.user_id "
                    "JOIN roles r ON r.role_id = ur.role_id WHERE r.role_key = 'BOOKKEEPER' "
                    "AND u.firm_id = :f ORDER BY u.full_name LIMIT 1"
                ),
                {"f": firm_id},
            ).scalar_one()
            partner = conn.execute(
                text(
                    "SELECT u.user_id FROM users u JOIN user_roles ur ON ur.user_id = u.user_id "
                    "JOIN roles r ON r.role_id = ur.role_id WHERE r.role_key = 'MANAGING_PARTNER' "
                    "AND u.firm_id = :f ORDER BY u.full_name LIMIT 1"
                ),
                {"f": firm_id},
            ).scalar_one()
            # The second fresh matter is screened from the bookkeeper by an ethical wall.
            conn.execute(
                text(
                    "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                    "VALUES (:f, :m, :u, 'Trust API test wall', :p)"
                ),
                {"f": firm_id, "m": fresh[1], "u": bookkeeper, "p": partner},
            )
        yield {"engine": engine, "bank": str(bank), "matter": str(fresh[0]), "walled": str(fresh[1])}


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = engine
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(trust_router.router)
            client = stack.enter_context(TestClient(app))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _error(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code, response.text


def _deposit(world: dict[str, Any], amount: str, method: str = "CHECK", **extra: Any) -> dict[str, Any]:
    return {
        "matter_id": world["matter"],
        "bank_account_id": world["bank"],
        "amount": amount,
        "received_on": date.today().isoformat(),
        "method": method,
        "reference": "TEST-1",
        "payor": "Test Client",
        "memo": "Retainer",
        **extra,
    }


def _request(world: dict[str, Any], amount: str, **extra: Any) -> dict[str, Any]:
    return {
        "matter_id": world["matter"],
        "bank_account_id": world["bank"],
        "entry_type": "DISBURSEMENT",
        "amount": amount,
        "payee": "County Court Clerk",
        "memo": "Filing fee",
        **extra,
    }


def test_accounts_and_matters(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    partner = sign_in("MANAGING_PARTNER")
    accounts = _ok(partner.get(f"{BASE}/accounts"))
    assert accounts and world["bank"] in {a["bank_account_id"] for a in accounts}
    matters = _ok(partner.get(f"{BASE}/matters"))
    assert matters
    for account in accounts:
        mine = [m for m in matters if m["bank_account_id"] == account["bank_account_id"]]
        assert Decimal(account["balance"]) == sum((Decimal(m["balance"]) for m in mine), Decimal("0"))
        assert Decimal(account["cleared_balance"]) == sum(
            (Decimal(m["cleared_balance"]) for m in mine), Decimal("0")
        )
        assert Decimal(account["pending_amount"]) == sum(
            (Decimal(m["pending_amount"]) for m in mine), Decimal("0")
        )
    for row in matters:
        expected = Decimal(row["cleared_balance"]) - Decimal(row["pending_amount"])
        assert Decimal(row["available"]) == expected
        assert row["balance"].count(".") == 1 and len(row["balance"].split(".")[1]) == 2
        if row["evergreen"]:
            assert row["minimum"] == "5000.00"
            assert row["below_minimum"] is (Decimal(row["balance"]) < Decimal("5000.00"))
        else:
            assert row["minimum"] is None and row["below_minimum"] is None
    assert any(r["evergreen"] for r in matters)
    assert set(matters[0]) >= {"matter_number", "title", "client_id", "client_name", "account_name"}

    filtered = _ok(partner.get(f"{BASE}/matters", params={"bank_account_id": world["bank"]}))
    assert {r["bank_account_id"] for r in filtered} == {world["bank"]}

    sample = matters[0]
    book = _ok(partner.get(f"{BASE}/matters/{sample['matter_id']}/ledger"))
    assert book["balance"] == sample["balance"] and book["matter_number"] == sample["matter_number"]
    assert sum((Decimal(e["amount"]) for e in book["entries"]), Decimal("0")) == Decimal(sample["balance"])


def test_permissions(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    clerk = sign_in("LAW_CLERK")
    for response in (
        clerk.get(f"{BASE}/accounts"),
        clerk.get(f"{BASE}/matters"),
        clerk.get(f"{BASE}/matters/{world['matter']}/ledger"),
        clerk.get(f"{BASE}/requests"),
    ):
        _error(response, 403, "PERMISSION_DENIED")

    associate = sign_in("ASSOCIATE")
    _ok(associate.get(f"{BASE}/accounts"))
    _error(associate.post(f"{BASE}/deposits", json=_deposit(world, "10.00")), 403, "PERMISSION_DENIED")
    _error(associate.post(f"{BASE}/requests", json=_request(world, "10.00")), 403, "PERMISSION_DENIED")
    _error(associate.post(f"{BASE}/entries/{MISSING}/clear", json={}), 403, "PERMISSION_DENIED")
    _error(
        associate.post(f"{BASE}/entries/{MISSING}/reverse", json={"reason": "Wrong matter entirely"}),
        403,
        "PERMISSION_DENIED",
    )

    paralegal = sign_in("PARALEGAL")
    _error(paralegal.post(f"{BASE}/deposits", json=_deposit(world, "10.00")), 403, "PERMISSION_DENIED")
    _error(paralegal.post(f"{BASE}/requests/{MISSING}/approve", json={}), 403, "PERMISSION_DENIED")
    refused = paralegal.post(f"{BASE}/requests/{MISSING}/reject", json={"note": "No"})
    _error(refused, 403, "PERMISSION_DENIED")


def test_ethical_wall(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    partner = sign_in("MANAGING_PARTNER")
    _ok(partner.post(f"{BASE}/deposits", json=_deposit(world, "300.00", "WIRE", matter_id=world["walled"])))
    assert world["walled"] in {m["matter_id"] for m in _ok(partner.get(f"{BASE}/matters"))}
    entry = _ok(partner.get(f"{BASE}/matters/{world['walled']}/ledger"))["entries"][0]

    bookkeeper = sign_in("BOOKKEEPER")
    assert world["walled"] not in {m["matter_id"] for m in _ok(bookkeeper.get(f"{BASE}/matters"))}
    _error(bookkeeper.get(f"{BASE}/matters/{world['walled']}/ledger"), 403, "PERMISSION_DENIED")
    walled_deposit = _deposit(world, "10.00", matter_id=world["walled"])
    _error(bookkeeper.post(f"{BASE}/deposits", json=walled_deposit), 403, "PERMISSION_DENIED")
    walled_request = _request(world, "10.00", matter_id=world["walled"])
    _error(bookkeeper.post(f"{BASE}/requests", json=walled_request), 403, "PERMISSION_DENIED")
    reverse_url = f"{BASE}/entries/{entry['entry_id']}/reverse"
    _error(bookkeeper.post(reverse_url, json={"reason": "Posted to wrong matter"}), 403, "PERMISSION_DENIED")


def test_deposit_request_approve_reverse(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    bookkeeper = sign_in("BOOKKEEPER")
    partner = sign_in("MANAGING_PARTNER")
    paralegal = sign_in("PARALEGAL")
    ledger_url = f"{BASE}/matters/{world['matter']}/ledger"

    deposited = _ok(bookkeeper.post(f"{BASE}/deposits", json=_deposit(world, "20000.00")))
    assert deposited["cleared"] is False and deposited["expected_cleared"] is not None
    entry_id = deposited["entry_id"]
    first = _ok(bookkeeper.get(ledger_url))
    assert first["balance"] == "20000.00" and first["cleared_balance"] == "0.00"
    row = first["entries"][0]
    assert row["entry_type"] == "DEPOSIT" and row["amount"] == "20000.00" and row["cleared"] is None
    assert row["expected_cleared"] == deposited["expected_cleared"] and row["method"] == "CHECK"
    assert row["payor_payee"] == "Test Client" and row["reference"] == "TEST-1"

    # Uncleared money cannot be paid out.
    _error(bookkeeper.post(f"{BASE}/requests", json=_request(world, "100.00")), 400, "FUNDS_NOT_CLEARED")
    _ok(bookkeeper.post(f"{BASE}/entries/{entry_id}/clear", json={}))
    _error(bookkeeper.post(f"{BASE}/entries/{entry_id}/clear", json={}), 400, "ALREADY_CLEARED")
    cleared = _ok(bookkeeper.get(ledger_url))["entries"][0]
    assert cleared["cleared"] is not None and cleared["expected_cleared"] is None

    # Below the threshold: posted at once.
    small = _ok(bookkeeper.post(f"{BASE}/requests", json=_request(world, "100.00")))
    assert small["status"] == "APPROVED" and small["posted_entry_id"] is not None

    # At or above the threshold: pending, and nobody approves their own request (rule 11).
    big = _ok(bookkeeper.post(f"{BASE}/requests", json=_request(world, "6000.00", entry_type="REFUND")))
    assert big["status"] == "PENDING" and big["posted_entry_id"] is None
    mine = {"matter_id": world["matter"]}
    pending = _ok(bookkeeper.get(f"{BASE}/requests", params={"status": "PENDING", **mine}))
    assert [r["request_id"] for r in pending] == [big["request_id"]]
    assert pending[0]["amount"] == "6000.00" and pending[0]["entry_type"] == "REFUND"
    balances = _ok(bookkeeper.get(ledger_url))
    assert balances["pending_amount"] == "6000.00" and balances["available"] == "13900.00"
    _error(bookkeeper.post(f"{BASE}/requests/{big['request_id']}/approve", json={}), 400, "SELF_APPROVAL")
    approved = _ok(partner.post(f"{BASE}/requests/{big['request_id']}/approve", json={"note": "Checked"}))
    assert approved["status"] == "APPROVED" and approved["posted_entry_id"] is not None
    _error(partner.post(f"{BASE}/requests/{big['request_id']}/approve", json={}), 400, "NOT_PENDING")

    # A paralegal may request; the bookkeeper rejects it with a note.
    asked = _ok(paralegal.post(f"{BASE}/requests", json=_request(world, "7000.00")))
    assert asked["status"] == "PENDING"
    reject_url = f"{BASE}/requests/{asked['request_id']}/reject"
    _error(bookkeeper.post(reject_url, json={"note": " "}), 400, "NOTE_REQUIRED")
    rejected = _ok(bookkeeper.post(reject_url, json={"note": "Not authorised"}))
    assert rejected == {"request_id": asked["request_id"], "status": "REJECTED", "posted_entry_id": None}
    done = _ok(bookkeeper.get(f"{BASE}/requests", params={"status": "REJECTED", **mine}))
    assert done[0]["decision_note"] == "Not authorised"

    # Overdraft: more than the matter holds.
    _error(bookkeeper.post(f"{BASE}/requests", json=_request(world, "50000.00")), 400, "TRUST_OVERDRAFT")

    # Reverse the small disbursement.
    reverse_url = f"{BASE}/entries/{small['posted_entry_id']}/reverse"
    _error(bookkeeper.post(reverse_url, json={"reason": "oops"}), 400, "REASON_REQUIRED")
    reason = {"reason": "Fee was paid by the firm instead"}
    reversal = _ok(bookkeeper.post(reverse_url, json=reason))
    assert reversal["reverses_entry_id"] == small["posted_entry_id"]
    _error(bookkeeper.post(reverse_url, json=reason), 400, "ALREADY_REVERSED")

    final = _ok(bookkeeper.get(ledger_url))
    assert [e["entry_type"] for e in final["entries"]] == ["DEPOSIT", "DISBURSEMENT", "REFUND", "REVERSAL"]
    by_id = {e["entry_id"]: e for e in final["entries"]}
    assert by_id[small["posted_entry_id"]]["reversed_by_entry_id"] == reversal["entry_id"]
    assert by_id[reversal["entry_id"]]["reverses_entry_id"] == small["posted_entry_id"]
    assert by_id[reversal["entry_id"]]["amount"] == "100.00"
    assert final["balance"] == "14000.00" and final["entries"][-1]["running_balance"] == "14000.00"
    assert final["pending_amount"] == "0.00" and final["available"] == "14000.00"


def test_validation_and_missing(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    bookkeeper = sign_in("BOOKKEEPER")
    deposits = f"{BASE}/deposits"
    _error(bookkeeper.post(deposits, json=_deposit(world, "abc")), 400, "INVALID_AMOUNT")
    _error(bookkeeper.post(deposits, json=_deposit(world, "-5.00")), 400, "INVALID_AMOUNT")
    _error(bookkeeper.post(deposits, json=_deposit(world, "5.00", "BARTER")), 400, "INVALID_METHOD")
    _error(bookkeeper.post(deposits, json=_deposit(world, "5.00", payor=" ")), 400, "PAYOR_REQUIRED")
    no_bank = _deposit(world, "5.00", bank_account_id=MISSING)
    _error(bookkeeper.post(deposits, json=no_bank), 400, "BANK_ACCOUNT_INVALID")
    no_matter = _deposit(world, "5.00", matter_id=MISSING)
    _error(bookkeeper.post(deposits, json=no_matter), 404, "MATTER_NOT_FOUND")
    assert bookkeeper.post(f"{BASE}/deposits", json={"matter_id": world["matter"]}).status_code == 422
    bad_date = _deposit(world, "5.00", received_on="yesterday")
    assert bookkeeper.post(f"{BASE}/deposits", json=bad_date).status_code == 422
    _error(
        bookkeeper.post(f"{BASE}/requests", json=_request(world, "5.00", entry_type="INVOICE_APPLICATION")),
        400,
        "INVALID_ENTRY_TYPE",
    )
    _error(bookkeeper.post(f"{BASE}/requests", json=_request(world, "5.00", memo=" ")), 400, "MEMO_REQUIRED")
    _error(bookkeeper.get(f"{BASE}/requests", params={"status": "LOST"}), 400, "INVALID_STATUS")
    _error(bookkeeper.get(f"{BASE}/matters/{MISSING}/ledger"), 404, "MATTER_NOT_FOUND")
    _error(bookkeeper.post(f"{BASE}/entries/{MISSING}/clear", json={}), 404, "ENTRY_NOT_FOUND")
    unknown = bookkeeper.post(f"{BASE}/entries/{MISSING}/reverse", json={"reason": "Long enough reason"})
    _error(unknown, 404, "ENTRY_NOT_FOUND")
    _error(bookkeeper.post(f"{BASE}/requests/{MISSING}/approve", json={}), 404, "REQUEST_NOT_FOUND")
    missing_reject = bookkeeper.post(f"{BASE}/requests/{MISSING}/reject", json={"note": "No"})
    _error(missing_reject, 404, "REQUEST_NOT_FOUND")

    # An instant (wire) deposit clears at once and has no expected date; a second clear is refused.
    wire = _ok(bookkeeper.post(f"{BASE}/deposits", json=_deposit(world, "25.00", "WIRE")))
    assert wire["cleared"] is True and wire["expected_cleared"] is None
    _error(bookkeeper.post(f"{BASE}/entries/{wire['entry_id']}/clear"), 400, "ALREADY_CLEARED")
