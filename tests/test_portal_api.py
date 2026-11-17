"""Client portal JSON API with its own sign-in, driven through TestClient on a demo database.

All people and firms are fictional (the generated demo data).
"""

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
from aegis.portal.auth import PORTAL_COOKIE_NAME, sign_portal_session, verify_portal_session
from aegis.portal.service import PortalAdmin
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import deadlines as deadlines_router
from aegis.web.routers import portal as portal_router
from aegis.web.session import load_session_user, sign_session, verify_session
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

API = "/portal/api"
BILLING_ADMIN = "Hannah Kerr"

# Contacts with an email whose client has an issued invoice with a balance due.
CONTACT_WITH_OPEN_INVOICE = """
SELECT DISTINCT c.client_id, c.contact_id FROM client_contacts c
JOIN invoices i ON i.bill_to_client_id = c.client_id
WHERE c.email IS NOT NULL AND i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL
AND i.total
    - COALESCE((SELECT sum(pa.amount) FROM payment_applications pa
                WHERE pa.invoice_id = i.invoice_id), 0)
    - COALESCE((SELECT sum(ia.amount) FROM invoice_adjustments ia
                WHERE ia.invoice_id = i.invoice_id), 0)
    > 5
ORDER BY c.client_id, c.contact_id
"""

SIGN_IN_MESSAGE = """
SELECT body FROM outbox_messages
WHERE kind = 'PORTAL_INVITE' AND lower(:e) = ANY(SELECT lower(a) FROM unnest(to_addresses) a)
AND subject LIKE 'Your sign-in link%'
ORDER BY created_at DESC, message_id DESC
"""

Factory = Callable[[], TestClient]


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
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
        yield {"engine": engine, "firm_id": firm_id, "users": users}


@pytest.fixture()
def new_client(world: dict[str, Any]) -> Iterator[Factory]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _make() -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = engine
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(deadlines_router.router)
            app.include_router(portal_router.router)
            return stack.enter_context(TestClient(app))

        yield _make


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _fails(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _rows(world: dict[str, Any], sql: str, **params: Any) -> list[Any]:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Portal API test setup', true)"))
        result = conn.execute(text(sql), params)
        return list(result.tuples().all()) if result.returns_rows else []


def _contacts(world: dict[str, Any]) -> list[tuple[UUID, UUID]]:
    rows = _rows(world, CONTACT_WITH_OPEN_INVOICE)
    assert len(rows) >= 4, "The demo data needs contacts of clients with open invoices."
    seen: set[UUID] = set()
    picked: list[tuple[UUID, UUID]] = []
    for client_id, contact_id in rows:
        if client_id not in seen:
            seen.add(client_id)
            picked.append((client_id, contact_id))
    return picked


def _invite(world: dict[str, Any], contact_id: UUID) -> tuple[UUID, str]:
    user_id = world["users"][BILLING_ADMIN]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        view = PortalAdmin(session, user).invite(contact_id)
    assert view.invite_token is not None
    return view.account_id, view.invite_token


def _disable(world: dict[str, Any], account_id: UUID) -> None:
    user_id = world["users"][BILLING_ADMIN]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        PortalAdmin(session, user).disable(account_id)


def _activated(world: dict[str, Any], new_client: Factory, contact_id: UUID) -> tuple[TestClient, Any]:
    _, token = _invite(world, contact_id)
    client = new_client()
    me = _ok(client.post(f"{API}/activate", json={"token": token}))
    return client, me


def _sign_in_token(world: dict[str, Any], email: str) -> str:
    rows = _rows(world, SIGN_IN_MESSAGE, e=email)
    assert rows, "No sign-in link in the outbox."
    body: str = rows[0][0]
    return body.split("/portal/#/signin/", 1)[1].split()[0]


def test_invite_activate_and_use_the_portal(world: dict[str, Any], new_client: Factory) -> None:
    client_id, contact_id = _contacts(world)[0]
    account_id, token = _invite(world, contact_id)
    client = new_client()
    _fails(client.get(f"{API}/me"), 401, "PORTAL_NOT_SIGNED_IN")
    _fails(client.post(f"{API}/activate", json={"token": "x" * 40}), 400, "INVITE_INVALID")

    activated = client.post(f"{API}/activate", json={"token": token})
    me = _ok(activated)
    cookie = activated.headers["set-cookie"]
    assert cookie.startswith(f"{PORTAL_COOKIE_NAME}=")
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower() and "Path=/portal" in cookie
    assert me["account_id"] == str(account_id) and me["client_id"] == str(client_id)
    assert me["firm_name"] == "Hale & Whitcombe LLP"
    assert me["display_name"] and me["client_name"]
    assert _ok(client.get(f"{API}/me")) == me
    # The invitation link works once.
    _fails(new_client().post(f"{API}/activate", json={"token": token}), 400, "INVITE_INVALID")

    open_rows = _ok(client.get(f"{API}/invoices", params={"status": "OPEN"}))
    every = _ok(client.get(f"{API}/invoices", params={"status": "ALL"}))
    paid = _ok(client.get(f"{API}/invoices", params={"status": "PAID"}))
    assert open_rows and len(open_rows) + len(paid) == len(every)
    _fails(client.get(f"{API}/invoices", params={"status": "DRAFT"}), 400, "INVALID_FILTER")
    first = open_rows[0]
    assert Decimal(first["balance"]) > 0 and first["status"] == "OPEN"

    detail = _ok(client.get(f"{API}/invoices/{first['invoice_id']}"))
    assert detail["invoice"]["invoice_id"] == first["invoice_id"]
    assert isinstance(detail["lines"], list)
    pdf = client.get(f"{API}/invoices/{first['invoice_id']}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF")
    _fails(client.get(f"{API}/invoices/{uuid4()}"), 404, "INVOICE_NOT_FOUND")

    assert isinstance(_ok(client.get(f"{API}/payments")), list)
    span = {"as_of": "2026-11-13", "from": "2020-01-01"}
    statement = _ok(client.get(f"{API}/trust-statement", params=span))
    assert statement["as_of"] == "2026-11-13" and statement["from"] == "2020-01-01"
    assert isinstance(statement["statements"], list)
    bad_range = {"as_of": "2026-01-01", "from": "2026-11-13"}
    _fails(client.get(f"{API}/trust-statement", params=bad_range), 400, "INVALID_DATE_RANGE")

    pay = {"method": "CARD", "allocations": [{"invoice_id": first["invoice_id"], "amount": "1.00"}]}
    started = _ok(client.post(f"{API}/checkout", json=pay))
    assert started["amount"] == "1.00" and Decimal(started["fee"]) > 0
    assert started["status"] == "PENDING"
    assert started["checkout_url"] == f"/portal/#/checkout/{started['checkout_id']}"
    assert _ok(client.get(f"{API}/checkout/{started['checkout_id']}")) == started
    huge = [{"invoice_id": first["invoice_id"], "amount": "99999999"}]
    too_much = {"method": "ACH", "allocations": huge}
    _fails(client.post(f"{API}/checkout", json=too_much), 400, "AMOUNT_TOO_HIGH")
    _fails(client.post(f"{API}/checkout", json={**pay, "method": "CASH"}), 400, "INVALID_METHOD")

    kinds = {
        row[0]
        for row in _rows(world, "SELECT kind FROM portal_activity WHERE account_id = :a", a=account_id)
    }
    assert kinds >= {
        "SIGN_IN",
        "VIEW_INVOICE",
        "DOWNLOAD_INVOICE",
        "VIEW_TRUST_STATEMENT",
        "START_PAYMENT",
    }

    signed_out = client.post(f"{API}/sign-out")
    assert _ok(signed_out) == {"signed_out": True}
    _fails(client.get(f"{API}/me"), 401, "PORTAL_NOT_SIGNED_IN")


def test_sign_in_link(world: dict[str, Any], new_client: Factory) -> None:
    _, contact_id = _contacts(world)[1]
    _, me = _activated(world, new_client, contact_id)
    visitor = new_client()
    answer = _ok(visitor.post(f"{API}/sign-in-link", json={"email": me["email"]}), 202)
    token = _sign_in_token(world, me["email"])
    assert len(token) >= 40
    _fails(visitor.get(f"{API}/me"), 401, "PORTAL_NOT_SIGNED_IN")
    signed_in = _ok(visitor.post(f"{API}/sign-in", json={"token": token}))
    assert signed_in["account_id"] == me["account_id"]
    assert _ok(visitor.get(f"{API}/me"))["account_id"] == me["account_id"]

    # The link works once.
    _fails(new_client().post(f"{API}/sign-in", json={"token": token}), 400, "SIGN_IN_INVALID")
    _fails(new_client().post(f"{API}/sign-in", json={"token": "short"}), 400, "SIGN_IN_INVALID")

    # An unknown email gets the very same answer, and no email is stored.
    unknown = "nobody-" + uuid4().hex + "@example.test"
    assert _ok(visitor.post(f"{API}/sign-in-link", json={"email": unknown}), 202) == answer
    assert _rows(world, SIGN_IN_MESSAGE, e=unknown) == []


def test_an_invitation_token_is_not_a_sign_in_token(world: dict[str, Any], new_client: Factory) -> None:
    _, contact_id = _contacts(world)[2]
    _, token = _invite(world, contact_id)
    _fails(new_client().post(f"{API}/sign-in", json={"token": token}), 400, "SIGN_IN_INVALID")
    _ok(new_client().post(f"{API}/activate", json={"token": token}))


def test_disabled_account_refused(world: dict[str, Any], new_client: Factory) -> None:
    _, contact_id = _contacts(world)[3]
    client, me = _activated(world, new_client, contact_id)
    _ok(new_client().post(f"{API}/sign-in-link", json={"email": me["email"]}), 202)
    token = _sign_in_token(world, me["email"])
    _disable(world, UUID(me["account_id"]))

    _fails(client.get(f"{API}/me"), 403, "ACCOUNT_DISABLED")
    _fails(client.get(f"{API}/invoices"), 403, "ACCOUNT_DISABLED")
    _fails(new_client().post(f"{API}/sign-in", json={"token": token}), 400, "SIGN_IN_INVALID")
    before = len(_rows(world, SIGN_IN_MESSAGE, e=me["email"]))
    _ok(new_client().post(f"{API}/sign-in-link", json={"email": me["email"]}), 202)
    assert len(_rows(world, SIGN_IN_MESSAGE, e=me["email"])) == before


def test_other_clients_records_are_not_found(world: dict[str, Any], new_client: Factory) -> None:
    picked = _contacts(world)
    (client_id, contact_id), (other_client_id, _) = picked[0], picked[1]
    client, me = _activated(world, new_client, contact_id)
    other_invoice = _rows(
        world,
        "SELECT invoice_id FROM invoices WHERE bill_to_client_id = :c AND status IN ('ISSUED', 'SENT') "
        "AND credit_of_invoice_id IS NULL ORDER BY invoice_id LIMIT 1",
        c=other_client_id,
    )[0][0]
    _fails(client.get(f"{API}/invoices/{other_invoice}"), 404, "INVOICE_NOT_FOUND")
    _fails(client.get(f"{API}/invoices/{other_invoice}/pdf"), 404, "INVOICE_NOT_FOUND")
    listed = {row["invoice_id"] for row in _ok(client.get(f"{API}/invoices", params={"status": "ALL"}))}
    assert str(other_invoice) not in listed

    other_checkout = _rows(
        world,
        "INSERT INTO checkout_payments (firm_id, client_id, method, amount) "
        "VALUES (:f, :c, 'CARD', 42.00) RETURNING checkout_id",
        f=world["firm_id"],
        c=other_client_id,
    )[0][0]
    _fails(client.get(f"{API}/checkout/{other_checkout}"), 404, "CHECKOUT_NOT_FOUND")
    _fails(client.get(f"{API}/checkout/{uuid4()}"), 404, "CHECKOUT_NOT_FOUND")
    pay = {"method": "CARD", "allocations": [{"invoice_id": str(other_invoice), "amount": "1.00"}]}
    _fails(client.post(f"{API}/checkout", json=pay), 400, "INVOICE_NOT_PAYABLE")
    assert me["client_id"] == str(client_id)


def test_staff_and_portal_cookies_are_separate(world: dict[str, Any], new_client: Factory) -> None:
    staff = new_client()
    options = _ok(staff.get("/api/demo/sign-in-options"))["options"]
    user_id = next(o["user_id"] for o in options if o["role_key"] == "MANAGING_PARTNER")
    _ok(staff.post("/api/session", json={"user_id": user_id}))
    assert _ok(staff.get("/api/me"))["user_id"] == user_id
    _fails(staff.get(f"{API}/me"), 401, "PORTAL_NOT_SIGNED_IN")
    _fails(staff.get(f"{API}/invoices"), 401, "PORTAL_NOT_SIGNED_IN")

    _, contact_id = _contacts(world)[0]
    portal, _ = _activated(world, new_client, contact_id)
    _fails(portal.get("/api/me"), 401, "NOT_SIGNED_IN")
    _fails(portal.get("/api/deadlines"), 401, "NOT_SIGNED_IN")

    # A staff cookie value put in the portal cookie (and the other way round) is refused.
    firm_id = UUID(str(world["firm_id"]))
    staff_value = sign_session(SECRET, UUID(user_id), firm_id)
    portal_value = sign_portal_session(SECRET, uuid4(), firm_id)
    assert verify_portal_session(SECRET, staff_value) is None
    assert verify_session(SECRET, portal_value) is None
    assert verify_portal_session("another-secret-key-entirely", portal_value) is None
    assert verify_portal_session(SECRET, portal_value) is not None
    forged = new_client()
    forged.cookies.set(PORTAL_COOKIE_NAME, staff_value)
    _fails(forged.get(f"{API}/me"), 401, "PORTAL_NOT_SIGNED_IN")


def test_portal_cookie_expires() -> None:
    issued = 1_800_000_000
    value = sign_portal_session(SECRET, uuid4(), uuid4(), issued_at=issued)
    assert verify_portal_session(SECRET, value, now=issued + 60) is not None
    assert verify_portal_session(SECRET, value, now=issued + 12 * 60 * 60) is None
    assert verify_portal_session(SECRET, value + "x", now=issued + 60) is None
