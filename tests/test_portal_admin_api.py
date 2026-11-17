"""Staff portal access and checkout desk JSON API, driven through TestClient on a demo database."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.portal.service import hash_token
from aegis.web import auth_routes
from aegis.web.routers import portal_admin as portal_admin_router
from aegis.web.session import COOKIE_NAME, sign_session
from tests.test_checkout import _invoice, _new_client, _start
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

SignIn = Callable[..., TestClient]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users")).all()
            }
            matter = conn.execute(
                text("SELECT matter_id FROM matters ORDER BY matter_number LIMIT 1")
            ).scalar_one()
        yield {"engine": engine, "firm_id": firm_id, "users": users, "matter": matter}


def _app(world: dict[str, Any], edition: str) -> FastAPI:
    engine: Engine = world["engine"]
    app = FastAPI()
    app.state.settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition=edition, secret_key=SECRET
    )
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(portal_admin_router.router)
    return app


def _role_user(world: dict[str, Any], role_key: str) -> UUID:
    sql = (
        "SELECT u.user_id FROM users u JOIN user_roles ur ON ur.user_id = u.user_id "
        "JOIN roles r ON r.role_id = ur.role_id "
        "WHERE r.role_key = :k AND u.status = 'ACTIVE' AND u.firm_id = :f ORDER BY u.full_name LIMIT 1"
    )
    with world["engine"].connect() as conn:
        user_id: UUID = conn.execute(text(sql), {"k": role_key, "f": world["firm_id"]}).scalar_one()
    return user_id


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[SignIn]:
    with ExitStack() as stack:

        def _sign_in(role_key: str | None, edition: str = "demo") -> TestClient:
            client = stack.enter_context(TestClient(_app(world, edition)))
            if role_key is None:
                return client
            if edition == "demo":
                options = client.get("/api/demo/sign-in-options").json()["options"]
                user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
                assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            else:
                # No demo sign-in outside the demo edition: sign the session cookie directly.
                cookie = sign_session(SECRET, _role_user(world, role_key), world["firm_id"])
                client.cookies.set(COOKIE_NAME, cookie)
            return client

        yield _sign_in


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _fails(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _account_hash(world: dict[str, Any], account_id: str) -> str | None:
    with world["engine"].connect() as conn:
        found: str | None = conn.execute(
            text("SELECT invite_token_hash FROM portal_accounts WHERE account_id = :a"), {"a": account_id}
        ).scalar_one()
    return found


def _uninvited_contact(world: dict[str, Any]) -> str:
    sql = (
        "SELECT c.contact_id FROM client_contacts c WHERE c.email IS NOT NULL AND c.email <> '' "
        "AND NOT EXISTS (SELECT 1 FROM portal_accounts p WHERE p.contact_id = c.contact_id) "
        "ORDER BY c.full_name, c.contact_id"
    )
    with world["engine"].connect() as conn:
        return str(conn.execute(text(sql)).scalars().first())


def test_requires_a_session(sign_in: SignIn) -> None:
    client = sign_in(None)
    assert client.get("/api/portal-accounts").status_code == 401
    assert client.get("/api/portal-activity").status_code == 401
    assert client.get("/api/checkouts").status_code == 401
    assert client.post(f"/api/portal-accounts/{uuid4()}/open-as-client").status_code == 401


def test_role_without_permission(sign_in: SignIn) -> None:
    clerk = sign_in("LAW_CLERK")
    _fails(clerk.get("/api/portal-accounts"), 403, "PERMISSION_DENIED")
    _fails(clerk.get("/api/portal-activity"), 403, "PERMISSION_DENIED")
    _fails(clerk.get("/api/checkouts"), 403, "PERMISSION_DENIED")
    _fails(clerk.post(f"/api/portal-accounts/{uuid4()}/open-as-client"), 403, "PERMISSION_DENIED")


def test_accounts_invite_disable_and_activity(world: dict[str, Any], sign_in: SignIn) -> None:
    client = sign_in("MANAGING_PARTNER")
    accounts = _ok(client.get("/api/portal-accounts"))
    assert accounts and {"ACTIVE", "INVITED"} <= {a["status"] for a in accounts}
    assert all("invite_token" not in a and "invite_link" not in a for a in accounts)
    first = accounts[0]
    assert isinstance(first["account_id"], str) and first["invited_at"].endswith("Z")
    by_client = _ok(client.get(f"/api/portal-accounts?client_id={first['client_id']}"))
    assert by_client and {a["client_id"] for a in by_client} == {first["client_id"]}

    contact_id = _uninvited_contact(world)
    invited = _ok(client.post("/api/portal-accounts", json={"contact_id": contact_id}))
    assert invited["status"] == "INVITED" and invited["contact_id"] == contact_id
    assert invited["invite_link"].startswith("/portal/activate/") and "invite_token" not in invited
    token = invited["invite_link"].rsplit("/", 1)[1]
    assert _account_hash(world, invited["account_id"]) == hash_token(token)
    _fails(client.post("/api/portal-accounts", json={"contact_id": str(uuid4())}), 404, "CONTACT_NOT_FOUND")

    disabled = _ok(client.post(f"/api/portal-accounts/{invited['account_id']}/disable"))
    assert disabled["status"] == "DISABLED" and "invite_link" not in disabled
    assert _account_hash(world, invited["account_id"]) is None
    _fails(client.post(f"/api/portal-accounts/{uuid4()}/disable"), 404, "PORTAL_ACCOUNT_NOT_FOUND")

    activity = _ok(client.get("/api/portal-activity?limit=5"))
    assert 0 < len(activity) <= 5
    assert {"activity_id", "occurred_at", "account_name", "kind", "label"} <= set(activity[0])
    assert activity[0]["occurred_at"].endswith("Z")
    assert [a["occurred_at"] for a in activity] == sorted((a["occurred_at"] for a in activity), reverse=True)
    one_client = _ok(client.get(f"/api/portal-activity?client_id={activity[0]['client_id']}"))
    assert {a["client_id"] for a in one_client} == {activity[0]["client_id"]}


def test_invite_hides_the_link_outside_the_demo(world: dict[str, Any], sign_in: SignIn) -> None:
    client = sign_in("MANAGING_PARTNER", edition="production")
    invited = _ok(client.post("/api/portal-accounts", json={"contact_id": _uninvited_contact(world)}))
    assert invited["status"] == "INVITED"
    assert "invite_link" not in invited and "invite_token" not in invited


def test_open_as_client(world: dict[str, Any], sign_in: SignIn) -> None:
    client = sign_in("MANAGING_PARTNER")
    accounts = _ok(client.get("/api/portal-accounts"))
    active = next(a for a in accounts if a["status"] == "ACTIVE")
    opened = _ok(client.post(f"/api/portal-accounts/{active['account_id']}/open-as-client"))
    prefix = "/portal/#/signin/"
    assert opened["url"].startswith(prefix)
    token = opened["url"][len(prefix) :]
    assert len(token) >= 20 and _account_hash(world, active["account_id"]) == hash_token(token)
    again = _ok(client.post(f"/api/portal-accounts/{active['account_id']}/open-as-client"))
    assert again["url"] != opened["url"]

    invited = next(a for a in accounts if a["status"] == "INVITED")
    path = f"/api/portal-accounts/{invited['account_id']}/open-as-client"
    _fails(client.post(path), 400, "PORTAL_ACCOUNT_NOT_ACTIVE")
    _fails(client.post(f"/api/portal-accounts/{uuid4()}/open-as-client"), 404, "PORTAL_ACCOUNT_NOT_FOUND")


def test_open_as_client_is_demo_only(world: dict[str, Any], sign_in: SignIn) -> None:
    client = sign_in("MANAGING_PARTNER", edition="production")
    # Signed in for real: the list works, so a 404 below comes from the demo check, not from a 401.
    accounts = _ok(client.get("/api/portal-accounts"))
    active = next(a for a in accounts if a["status"] == "ACTIVE")
    before = _account_hash(world, active["account_id"])
    _fails(client.post(f"/api/portal-accounts/{active['account_id']}/open-as-client"), 404, "NOT_FOUND")
    assert _account_hash(world, active["account_id"]) == before


def test_checkout_desk(world: dict[str, Any], sign_in: SignIn) -> None:
    payer = _new_client(world)
    invoice = _invoice(world, payer, ANCHOR.isoformat(), "300.00")
    settled_id = str(_start(world, payer, "CARD", {invoice: Decimal("100.00")}))
    failed_id = str(_start(world, payer, "ACH", {invoice: Decimal("50.00")}))
    client = sign_in("MANAGING_PARTNER")

    pending = _ok(client.get("/api/checkouts?status=PENDING"))
    assert {settled_id, failed_id} <= {c["checkout_id"] for c in pending}
    assert all(c["status"] == "PENDING" for c in pending)
    detail = _ok(client.get(f"/api/checkouts/{settled_id}"))
    assert (detail["amount"], detail["fee_amount"], detail["method"]) == ("100.00", "3.20", "CARD")
    assert detail["started_at"].endswith("Z") and detail["invoices"][0]["invoice_id"] == str(invoice)
    assert detail["invoices"][0]["amount"] == "100.00"
    _fails(client.get(f"/api/checkouts/{uuid4()}"), 404, "CHECKOUT_NOT_FOUND")

    settled = _ok(client.post(f"/api/checkouts/{settled_id}/settle"))
    assert settled["status"] == "SETTLED" and settled["payment_id"] and settled["decided_by_name"]
    _fails(client.post(f"/api/checkouts/{settled_id}/settle"), 400, "CHECKOUT_STATUS")
    _fails(client.post(f"/api/checkouts/{settled_id}/return", json={"reason": " "}), 400, "REASON_REQUIRED")
    returned = _ok(client.post(f"/api/checkouts/{settled_id}/return", json={"reason": "Card chargeback"}))
    assert returned["status"] == "RETURNED"

    failed = _ok(client.post(f"/api/checkouts/{failed_id}/fail", json={"reason": "Bank declined"}))
    assert failed["status"] == "FAILED" and failed["failure_reason"] == "Bank declined"
    assert failed["decided_at"].endswith("Z")
    _fails(client.post(f"/api/checkouts/{failed_id}/fail", json={"reason": "Again"}), 400, "CHECKOUT_STATUS")
    _fails(client.post(f"/api/checkouts/{uuid4()}/settle"), 404, "CHECKOUT_NOT_FOUND")
    listed = _ok(client.get("/api/checkouts"))
    assert {settled_id, failed_id} <= {c["checkout_id"] for c in listed}
