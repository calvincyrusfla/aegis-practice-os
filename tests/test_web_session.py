"""The app shell's demo sign-in, signed session cookie and /api/me."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.app import create_app
from aegis.auth.permissions import Permission
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.tenancy import current_firm_id
from aegis.web.session import COOKIE_NAME, SESSION_LIFETIME_SECONDS, DbSession, sign_session, verify_session

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)

EXPECTED_OPTIONS = [
    ("MANAGING_PARTNER", "Eleanor Vance", "Managing Partner"),
    ("PARTNER", "Thomas Whitcombe", "Partner"),
    ("OF_COUNSEL", "Gerald Ashby", "Of Counsel"),
    ("ASSOCIATE", "Daniel Okafor", "Senior Associate"),
    ("PARALEGAL", "Maya Chen", "Senior Paralegal"),
    ("LAW_CLERK", "Owen Marsh", "Law Clerk"),
    ("BILLING_ADMIN", "Hannah Kerr", "Billing Administrator"),
    ("BOOKKEEPER", "Victor Lund", "Bookkeeper"),
]


# --- cookie signing (no database) ---


def test_signed_cookie_round_trips() -> None:
    user_id, firm_id = UUID(int=1), UUID(int=2)
    token = sign_session(SECRET, user_id, firm_id, issued_at=1_000_000)
    parsed = verify_session(SECRET, token, now=1_000_000 + 60)
    assert parsed is not None
    assert (parsed.user_id, parsed.firm_id, parsed.issued_at) == (user_id, firm_id, 1_000_000)


def test_cookie_with_other_key_or_edits_is_rejected() -> None:
    token = sign_session(SECRET, UUID(int=1), UUID(int=2), issued_at=1_000_000)
    assert verify_session("another-key", token, now=1_000_000) is None
    payload, _, signature = token.partition(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    assert verify_session(SECRET, f"{payload}.{flipped}", now=1_000_000) is None
    other = sign_session(SECRET, UUID(int=3), UUID(int=2), issued_at=1_000_000).partition(".")[0]
    assert verify_session(SECRET, other + "." + signature, now=1_000_000) is None
    assert verify_session(SECRET, "garbage", now=1_000_000) is None
    assert verify_session(SECRET, "", now=1_000_000) is None


def test_cookie_expires_after_twelve_hours() -> None:
    token = sign_session(SECRET, UUID(int=1), UUID(int=2), issued_at=1_000_000)
    assert verify_session(SECRET, token, now=1_000_000 + SESSION_LIFETIME_SECONDS - 1) is not None
    assert verify_session(SECRET, token, now=1_000_000 + SESSION_LIFETIME_SECONDS) is None


# --- against a freshly generated demo database ---


@contextmanager
def fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    """An isolated database: other test modules commit their own firms into the shared one."""
    name = f"aegis_web_{secrets.token_hex(4)}"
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


@pytest.fixture(scope="module")
def demo_engine(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        # A second firm that must never be offered for demo sign-in.
        with engine.begin() as connection:
            connection.execute(text("SELECT set_config('app.reason', 'Web session test', true)"))
            firm_id = connection.execute(
                text("INSERT INTO firms (name) VALUES ('Synthetic Firm') RETURNING firm_id")
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO users (firm_id, email, full_name) "
                    "VALUES (:firm_id, 'outsider@example.com', 'Outside Person')"
                ),
                {"firm_id": firm_id},
            )
        yield engine


def _url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _settings(engine: Engine, edition: str = "demo") -> Settings:
    return Settings(database_url=_url(engine), edition=edition, secret_key=SECRET)


@pytest.fixture()
def client(demo_engine: Engine) -> Iterator[TestClient]:
    with TestClient(create_app(_settings(demo_engine))) as test_client:
        yield test_client


def _options(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/demo/sign-in-options")
    assert response.status_code == 200, response.text
    options: list[dict[str, Any]] = response.json()["options"]
    return options


def _user_id(client: TestClient, full_name: str) -> str:
    for option in _options(client):
        if option["full_name"] == full_name:
            return str(option["user_id"])
    raise AssertionError(f"{full_name} is not a sign-in option")


def _sign_in(client: TestClient, full_name: str) -> dict[str, Any]:
    response = client.post("/api/session", json={"user_id": _user_id(client, full_name)})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.mark.db
def test_sign_in_options_follow_the_demo_role_order(client: TestClient) -> None:
    options = _options(client)
    assert [(o["role_key"], o["full_name"], o["title"]) for o in options] == EXPECTED_OPTIONS
    assert all(o["role_label"] for o in options)
    assert "Outside Person" not in {o["full_name"] for o in options}


@pytest.mark.db
def test_get_root_serves_the_app(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "/js/app.js" in response.text
    assert client.get("/js/format.js").status_code == 200
    assert client.get("/css/tokens.css").status_code == 200


@pytest.mark.db
def test_me_without_a_cookie_is_not_signed_in(client: TestClient) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["code"] == "NOT_SIGNED_IN"


@pytest.mark.db
def test_sign_in_as_eleanor_vance_has_every_permission(client: TestClient) -> None:
    signed_in = _sign_in(client, "Eleanor Vance")
    set_cookie = client.cookies.get(COOKIE_NAME)
    assert set_cookie
    me = client.get("/api/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body == signed_in
    assert body["full_name"] == "Eleanor Vance"
    assert body["firm_name"] == "Hale & Whitcombe LLP"
    assert body["role_keys"] == ["MANAGING_PARTNER"]
    assert set(body["permissions"]) == {p.value for p in Permission}
    assert body["edition"] == "demo"
    assert body["is_demo"] is True


@pytest.mark.db
def test_session_cookie_flags(client: TestClient) -> None:
    response = client.post("/api/session", json={"user_id": _user_id(client, "Eleanor Vance")})
    header = response.headers["set-cookie"].lower()
    assert header.startswith(COOKIE_NAME + "=")
    assert "httponly" in header
    assert "samesite=strict" in header
    assert "path=/" in header


@pytest.mark.db
def test_sign_in_as_owen_marsh_sees_only_law_clerk_permissions(client: TestClient) -> None:
    _sign_in(client, "Owen Marsh")
    body = client.get("/api/me").json()
    assert body["role_keys"] == ["LAW_CLERK"]
    assert set(body["permissions"]) == {"record_time", "release_own_time", "reset_demo"}


@pytest.mark.db
def test_sign_out_clears_the_session(client: TestClient) -> None:
    _sign_in(client, "Maya Chen")
    assert client.get("/api/me").status_code == 200
    assert client.delete("/api/session").status_code == 200
    assert client.get("/api/me").status_code == 401


@pytest.mark.db
def test_tampered_cookie_is_rejected(client: TestClient) -> None:
    _sign_in(client, "Owen Marsh")
    token = client.cookies.get(COOKIE_NAME)
    assert token
    payload, _, signature = token.partition(".")
    eleanor = _user_id(client, "Eleanor Vance")
    parsed = verify_session(SECRET, token)
    assert parsed is not None
    forged = sign_session("not-the-key", UUID(eleanor), parsed.firm_id)
    for bad in (payload + "." + signature[::-1], forged, forged.partition(".")[0] + "." + signature):
        client.cookies.clear()
        client.cookies.set(COOKIE_NAME, bad)
        response = client.get("/api/me")
        assert response.status_code == 401
        assert response.json()["code"] == "NOT_SIGNED_IN"


@pytest.mark.db
def test_expired_cookie_is_rejected(client: TestClient) -> None:
    _sign_in(client, "Owen Marsh")
    token = client.cookies.get(COOKIE_NAME)
    assert token
    parsed = verify_session(SECRET, token)
    assert parsed is not None
    old = sign_session(
        SECRET, parsed.user_id, parsed.firm_id, issued_at=int(time.time()) - SESSION_LIFETIME_SECONDS - 5
    )
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, old)
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.json()["code"] == "NOT_SIGNED_IN"


@pytest.mark.db
def test_users_of_other_firms_cannot_sign_in(client: TestClient, demo_engine: Engine) -> None:
    with demo_engine.connect() as connection:
        outsider = connection.execute(
            text("SELECT user_id FROM users WHERE full_name = 'Outside Person'")
        ).scalar_one()
    response = client.post("/api/session", json={"user_id": str(outsider)})
    assert response.status_code == 404
    assert response.json()["code"] == "USER_NOT_FOUND"
    unknown = client.post("/api/session", json={"user_id": str(UUID(int=7))})
    assert unknown.status_code == 404


@pytest.mark.db
def test_db_session_runs_in_the_users_firm(demo_engine: Engine) -> None:
    app = create_app(_settings(demo_engine))

    @app.get("/api/test/firm")
    def firm(session: DbSession) -> dict[str, str]:
        return {"firm_id": str(current_firm_id(session))}

    # The test route must win over the static mount, which is registered last.
    app.router.routes.insert(0, app.router.routes.pop())
    with TestClient(app) as test_client:
        assert test_client.get("/api/test/firm").status_code == 401
        _sign_in(test_client, "Eleanor Vance")
        token = test_client.cookies.get(COOKIE_NAME)
        assert token
        parsed = verify_session(SECRET, token)
        assert parsed is not None
        response = test_client.get("/api/test/firm")
    assert response.status_code == 200, response.text
    assert response.json() == {"firm_id": str(parsed.firm_id)}


@pytest.mark.db
def test_production_edition_hides_the_demo_endpoints(demo_engine: Engine) -> None:
    with TestClient(create_app(_settings(demo_engine, edition="production"))) as test_client:
        options = test_client.get("/api/demo/sign-in-options")
        assert options.status_code == 404
        assert options.json()["code"] == "NOT_FOUND"
        sign_in = test_client.post("/api/session", json={"user_id": str(UUID(int=1))})
        assert sign_in.status_code == 404
        assert test_client.get("/api/me").status_code == 401
        assert test_client.get("/").status_code == 200
