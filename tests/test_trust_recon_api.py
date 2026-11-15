"""Reconciliation and accounting-period JSON API, driven through TestClient as signed-in demo users.

Each user is the first user of a role in /api/demo/sign-in-options. The demo database has every past
month reconciled and signed off by the bookkeeper (Victor Lund); the current month is still open.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import periods as periods_router
from aegis.web.routers import trust as trust_router
from aegis.web.routers import trust_recon as recon_router
from tests.test_invoices import ANCHOR, MISSING, SECRET, _fresh_engine

pytestmark = pytest.mark.db

BASE = "/api/trust"
CURRENT_MONTH = ANCHOR.strftime("%Y-%m")
CURRENT_MONTH_END = f"{CURRENT_MONTH}-30"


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
            app.include_router(trust_router.router)
            app.include_router(recon_router.router)
            app.include_router(periods_router.router)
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


def _status(client: TestClient) -> list[dict[str, Any]]:
    accounts: list[dict[str, Any]] = _ok(
        client.get(f"{BASE}/reconciliations/status", params={"as_of": ANCHOR.isoformat()})
    )["accounts"]
    return accounts


def _check_adds_up(detail: dict[str, Any]) -> None:
    money = {k: Decimal(detail[k]) for k in detail if k.endswith(("_balance", "_total", "difference"))}
    money["outstanding_deposits"] = Decimal(detail["outstanding_deposits"])
    money["outstanding_checks"] = Decimal(detail["outstanding_checks"])
    assert money["adjusted_bank_balance"] == (
        money["bank_balance"] + money["outstanding_deposits"] - money["outstanding_checks"]
    )
    assert money["adjusted_bank_balance"] == money["journal_balance"] == money["client_ledger_total"]
    assert money["difference"] == Decimal("0.00")
    assert sum((Decimal(r["balance"]) for r in detail["per_matter"]), Decimal("0")) == money[
        "client_ledger_total"
    ]
    items = detail["outstanding"]
    deposits = sum((Decimal(o["amount"]) for o in items if o["kind"] == "deposit"), Decimal("0"))
    checks = sum((-Decimal(o["amount"]) for o in items if o["kind"] == "check"), Decimal("0"))
    assert deposits == money["outstanding_deposits"] and checks == money["outstanding_checks"]
    lines = detail["statement"]["lines"]
    assert Decimal(detail["statement"]["opening_balance"]) + sum(
        (Decimal(ln["amount"]) for ln in lines), Decimal("0")
    ) == Decimal(detail["statement"]["closing_balance"])
    assert Decimal(detail["statement"]["closing_balance"]) == money["bank_balance"]


def test_status_shows_every_past_month_reconciled(sign_in: Callable[[str], TestClient]) -> None:
    bookkeeper = sign_in("BOOKKEEPER")
    accounts = _status(bookkeeper)
    assert accounts
    for account in accounts:
        assert account["name"] and account["months"]
        past = [m for m in account["months"] if m["month"] < CURRENT_MONTH]
        assert past
        for month in past:
            assert month["state"] == "reconciled", (account["name"], month)
            assert month["reconciliation_id"] is not None
            assert month["period_end"].startswith(month["month"])
        current = [m for m in account["months"] if m["month"] == CURRENT_MONTH]
        assert [m["state"] for m in current] == ["missing"]
        assert current[0]["reconciliation_id"] is None


def test_latest_iolta_month_detail_adds_up(sign_in: Callable[[str], TestClient]) -> None:
    bookkeeper = sign_in("BOOKKEEPER")
    iolta = next(a for a in _ok(bookkeeper.get(f"{BASE}/accounts")) if a["trust_type"] == "IOLTA")
    account = next(a for a in _status(bookkeeper) if a["bank_account_id"] == iolta["bank_account_id"])
    latest = [m for m in account["months"] if m["state"] == "reconciled"][-1]
    detail = _ok(bookkeeper.get(f"{BASE}/reconciliations/{latest['reconciliation_id']}"))
    assert detail["reconciliation_id"] == latest["reconciliation_id"]
    assert detail["account_name"] == account["name"] and detail["period_end"] == latest["period_end"]
    assert detail["status"] == "SIGNED_OFF"
    assert detail["signed_off_by_name"] == "Victor Lund" and detail["signed_off_at"]
    assert detail["supersedes_id"] is None
    _check_adds_up(detail)
    assert Decimal(detail["outstanding_deposits"]) > 0 and Decimal(detail["outstanding_checks"]) > 0
    assert detail["per_matter"] and all(
        r["matter_number"] and r["client_name"] for r in detail["per_matter"]
    )
    assert detail["statement"]["lines"] and all(ln["matched"] for ln in detail["statement"]["lines"])
    assert {"posted_on", "amount", "description", "reference"} <= set(detail["statement"]["lines"][0])
    assert detail["explanations"]
    first = detail["outstanding"][0]
    assert set(first) == {"kind", "entry_id", "date", "matter_number", "amount", "reference", "payor_payee"}

    _error(bookkeeper.get(f"{BASE}/reconciliations/{MISSING}"), 404, "RECONCILIATION_NOT_FOUND")


def test_permissions(sign_in: Callable[[str], TestClient]) -> None:
    clerk = sign_in("LAW_CLERK")
    _error(
        clerk.get(f"{BASE}/reconciliations/status", params={"as_of": ANCHOR.isoformat()}),
        403,
        "PERMISSION_DENIED",
    )
    _error(clerk.get(f"{BASE}/reconciliations/{MISSING}"), 403, "PERMISSION_DENIED")

    associate = sign_in("ASSOCIATE")
    accounts = _status(associate)
    bank = accounts[0]["bank_account_id"]
    statement = {
        "bank_account_id": bank,
        "period_start": f"{CURRENT_MONTH}-01",
        "period_end": CURRENT_MONTH_END,
        "opening_balance": "0.00",
        "closing_balance": "0.00",
        "lines": [],
    }
    _error(associate.post(f"{BASE}/statements", json=statement), 403, "PERMISSION_DENIED")
    recon = {"bank_account_id": bank, "period_end": CURRENT_MONTH_END}
    _error(associate.post(f"{BASE}/reconciliations", json=recon), 403, "PERMISSION_DENIED")
    _error(associate.post(f"{BASE}/reconciliations/{MISSING}/sign-off"), 403, "PERMISSION_DENIED")
    _error(associate.post(f"{BASE}/reconciliations/{MISSING}/supersede"), 403, "PERMISSION_DENIED")
    year, month = CURRENT_MONTH.split("-")
    reason = {"reason": "Month end close is done"}
    _error(associate.post(f"/api/periods/{year}/{int(month)}/lock", json=reason), 403, "PERMISSION_DENIED")
    _error(associate.post(f"/api/periods/{year}/{int(month)}/unlock", json=reason), 403, "PERMISSION_DENIED")

    bookkeeper = sign_in("BOOKKEEPER")
    _error(bookkeeper.post(f"/api/periods/{year}/{int(month)}/lock", json=reason), 403, "PERMISSION_DENIED")


def test_reconcile_sign_off_lock_and_supersede(sign_in: Callable[[str], TestClient]) -> None:
    bookkeeper = sign_in("BOOKKEEPER")
    partner = sign_in("MANAGING_PARTNER")
    year, month = (int(part) for part in CURRENT_MONTH.split("-"))
    lock_url = f"/api/periods/{year}/{month}/lock"
    reason = {"reason": "Month end close is done"}

    listing = _ok(partner.get("/api/periods", params={"year": year}))
    assert len(listing) == 12
    row = listing[month - 1]
    assert row["year"] == year and row["month"] == month
    assert row["period_start"] == f"{CURRENT_MONTH}-01" and row["period_end"] == CURRENT_MONTH_END
    assert row["locked"] is False and row["locked_at"] is None and row["locked_by_name"] is None

    # Trust activity of the open month is not reconciled yet, so the month cannot be locked.
    _error(partner.post(lock_url, json=reason), 400, "TRUST_NOT_RECONCILED")
    _error(partner.post(lock_url, json={"reason": "short"}), 400, "REASON_REQUIRED")
    assert _ok(partner.get("/api/periods", params={"year": year}))[month - 1]["locked"] is False

    # Record the statement, reconcile and sign off every trust account for the month.
    drafts: list[dict[str, Any]] = []
    for account in _status(bookkeeper):
        previous = [m for m in account["months"] if m["state"] == "reconciled"][-1]
        before = _ok(bookkeeper.get(f"{BASE}/reconciliations/{previous['reconciliation_id']}"))
        closing = before["statement"]["closing_balance"]
        statement = {
            "bank_account_id": account["bank_account_id"],
            "period_start": f"{CURRENT_MONTH}-01",
            "period_end": CURRENT_MONTH_END,
            "opening_balance": closing,
            "closing_balance": closing,
            "lines": [],
        }
        assert _ok(bookkeeper.post(f"{BASE}/statements", json=statement))["statement_id"]
        draft = _ok(
            bookkeeper.post(
                f"{BASE}/reconciliations",
                json={"bank_account_id": account["bank_account_id"], "period_end": CURRENT_MONTH_END},
            )
        )
        assert draft["status"] == "DRAFT" and draft["signed_off_by_name"] is None
        _check_adds_up(draft)
        drafts.append(draft)

    after_draft = _status(bookkeeper)
    assert all(
        [m["state"] for m in a["months"] if m["month"] == CURRENT_MONTH] == ["draft"] for a in after_draft
    )
    _error(partner.post(lock_url, json=reason), 400, "TRUST_NOT_RECONCILED")

    for draft in drafts:
        signed = _ok(bookkeeper.post(f"{BASE}/reconciliations/{draft['reconciliation_id']}/sign-off"))
        assert signed["status"] == "SIGNED_OFF" and signed["signed_off_by_name"] == "Victor Lund"
        assert signed["signed_off_at"] and signed["reconciliation_id"] == draft["reconciliation_id"]
    # A second reconcile of a signed-off month is refused; superseding it is the way.
    first = drafts[0]
    _error(
        bookkeeper.post(
            f"{BASE}/reconciliations",
            json={"bank_account_id": first["bank_account_id"], "period_end": CURRENT_MONTH_END},
        ),
        400,
        "RECONCILIATION_EXISTS",
    )
    _error(bookkeeper.post(f"{BASE}/reconciliations/{MISSING}/sign-off"), 404, "RECONCILIATION_NOT_FOUND")

    locked = _ok(partner.post(lock_url, json=reason))
    assert locked["locked"] is True and locked["locked_by_name"] and locked["locked_at"]
    assert _ok(partner.get("/api/periods", params={"year": year}))[month - 1]["locked"] is True

    unlocked = _ok(partner.post(f"/api/periods/{year}/{month}/unlock", json=reason))
    assert unlocked["locked"] is False and unlocked["locked_by_name"] is None

    superseded = _ok(bookkeeper.post(f"{BASE}/reconciliations/{first['reconciliation_id']}/supersede"))
    assert superseded["status"] == "DRAFT" and superseded["supersedes_id"] == first["reconciliation_id"]
    assert superseded["reconciliation_id"] != first["reconciliation_id"]
    _check_adds_up(superseded)
