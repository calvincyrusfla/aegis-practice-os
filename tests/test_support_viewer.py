"""The read-only support viewer: a technician views client data during an approved support session.

Runs on a demo database through TestClient. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.models.technician import TechnicianAccount
from aegis.technician.credentials import encrypt_secret, hash_passphrase, new_totp_secret
from aegis.technician.session import TECHNICIAN_COOKIE_NAME, sign_technician_session
from aegis.technician.support import SupportAdmin, request_session
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import matters as matters_router
from aegis.web.routers import time_entries as time_router
from aegis.web.session import load_session_user
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

REASON = "Import failed on the second step; need to read the log."
KEY = "support-viewer-test-key"


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            partner = conn.execute(
                text(
                    "SELECT u.user_id FROM users u "
                    "JOIN user_roles ur ON ur.user_id = u.user_id "
                    "JOIN roles r ON r.role_id = ur.role_id "
                    "WHERE r.role_key = 'MANAGING_PARTNER' AND u.status = 'ACTIVE' ORDER BY u.email LIMIT 1"
                )
            ).scalar_one()
        yield {"engine": engine, "firm_id": firm_id, "partner": partner}


def _client(world: dict[str, Any]) -> TestClient:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(matters_router.router)
    app.include_router(time_router.router)
    return TestClient(app)


def _technician(world: dict[str, Any]) -> UUID:
    username = f"tech-{secrets.token_hex(4)}"
    with firm_session(world["engine"], world["firm_id"], None) as session:
        account = TechnicianAccount(
            firm_id=world["firm_id"],
            username=username,
            display_name=f"Sam Rivera ({username})",
            passphrase_hash=hash_passphrase("a long fictional passphrase 1"),
            totp_secret_encrypted=encrypt_secret(new_totp_secret(), KEY),
        )
        session.add(account)
        session.flush()
        technician_id: UUID = account.technician_id
    return technician_id


def _with_cookie(client: TestClient, world: dict[str, Any], technician_id: UUID) -> TestClient:
    client.cookies.set(
        TECHNICIAN_COOKIE_NAME, sign_technician_session(SECRET, technician_id, world["firm_id"])
    )
    return client


def _request(world: dict[str, Any], technician_id: UUID) -> UUID:
    from datetime import UTC, datetime

    with firm_session(world["engine"], world["firm_id"], None) as session:
        support = request_session(session, world["firm_id"], technician_id, REASON, 60, datetime.now(UTC))
        session_id: UUID = support.session_id
    return session_id


def _admin_do(world: dict[str, Any], action: str, session_id: UUID) -> None:
    user_id = world["partner"]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        admin = SupportAdmin(session, user)
        if action == "approve":
            admin.approve(session_id)
        else:
            admin.end(session_id)


def _views(world: dict[str, Any], session_id: UUID) -> list[str]:
    with world["engine"].begin() as conn:
        rows = conn.execute(
            text(
                "SELECT path FROM technician_activity "
                "WHERE session_id = :s AND kind = 'DATA_VIEW' ORDER BY occurred_at, activity_id"
            ),
            {"s": session_id},
        ).all()
    return [str(r.path) for r in rows]


def test_viewer_lifecycle(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    client = _with_cookie(_client(world), world, technician_id)

    assert client.get("/api/matters").status_code == 401
    session_id = _request(world, technician_id)
    assert client.get("/api/matters").status_code == 401

    _admin_do(world, "approve", session_id)
    response = client.get("/api/matters")
    assert response.status_code == 200, response.text
    assert client.get("/api/matters").status_code == 200
    assert _views(world, session_id) == ["/api/matters"]

    me = client.get("/api/me").json()
    assert me["full_name"].startswith("Support: Sam Rivera")
    assert me["role_keys"] == ["SUPPORT_VIEWER"]
    assert set(me["support_session"]) == {"expires_at", "approved_by"}

    refused = client.post("/api/time/entries", json={})
    assert refused.status_code == 403
    assert refused.json()["code"] == "SUPPORT_READ_ONLY"
    assert _views(world, session_id) == ["/api/matters", "/api/me"]

    options = client.get("/api/demo/sign-in-options").json()["options"]
    assert not any(o["full_name"].startswith("Support:") for o in options)
    with world["engine"].begin() as conn:
        support_users = conn.execute(
            text("SELECT is_support, support_technician_id FROM users WHERE support_technician_id = :t"),
            {"t": technician_id},
        ).all()
        roles = conn.execute(
            text(
                "SELECT count(*) FROM user_roles ur JOIN users u ON u.user_id = ur.user_id "
                "WHERE u.support_technician_id = :t"
            ),
            {"t": technician_id},
        ).scalar_one()
    assert len(support_users) == 1 and support_users[0].is_support is True
    assert roles == 0

    _admin_do(world, "end", session_id)
    assert client.get("/api/matters").status_code == 401
