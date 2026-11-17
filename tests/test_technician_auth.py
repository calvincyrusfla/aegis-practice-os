"""Technician accounts and sign-in: the service, the /api/technician routes, the cookie and the CLI.

Runs on a fresh database as aegis_app through firm_session. The firm and people are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.__main__ import main
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.errors import AegisError
from aegis.portal.auth import PORTAL_COOKIE_NAME, verify_portal_session
from aegis.technician.accounts import (
    SIGN_IN_FAILED_MESSAGE,
    TechnicianLocked,
    create_account,
    reset_code,
    sign_in,
)
from aegis.technician.credentials import decrypt_secret, totp_now, verify_totp
from aegis.technician.session import (
    TECHNICIAN_COOKIE_NAME,
    TECHNICIAN_SESSION_LIFETIME_SECONDS,
    sign_technician_session,
    verify_technician_session,
)
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import matters as matters_router
from aegis.web.routers import portal as portal_router
from aegis.web.routers import technician_auth
from aegis.web.session import COOKIE_NAME, sign_session, verify_session

pytestmark = pytest.mark.db

SECRET = "test-secret-key-for-the-technician-cookie"
PASSPHRASE = "Quiet-Harbour-Lantern-27"
NOW = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)

Factory = Callable[[], TestClient]


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_technician_auth_{secrets.token_hex(4)}"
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
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("INSERT INTO firms (name) VALUES ('Larkspur & Venn LLP') RETURNING firm_id")
            ).scalar_one()
        yield {"engine": engine, "firm_id": UUID(str(firm_id))}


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
            app.include_router(matters_router.router)
            app.include_router(portal_router.router)
            app.include_router(technician_auth.router)
            return stack.enter_context(TestClient(app))

        yield _make


@contextmanager
def _session(world: dict[str, Any]) -> Iterator[Session]:
    with firm_session(world["engine"], world["firm_id"], None) as session:
        yield session


def _create(world: dict[str, Any], username: str | None = None) -> tuple[str, UUID, str]:
    name = username or f"tech-{secrets.token_hex(3)}"
    with _session(world) as session:
        technician_id, secret, _uri = create_account(
            session, world["firm_id"], name, "Rowan Ashby", PASSPHRASE, secret_key=SECRET
        )
    return name, technician_id, secret


def _sign_in(world: dict[str, Any], username: str, code: str, now: datetime = NOW, **kw: Any) -> UUID:
    passphrase = kw.get("passphrase", PASSPHRASE)
    with _session(world) as session:
        return sign_in(session, world["firm_id"], username, passphrase, code, now, secret_key=SECRET)


def _fails(world: dict[str, Any], username: str, code: str, now: datetime = NOW, **kw: Any) -> AegisError:
    """Run a sign-in that must fail, catching the error inside the session so its records are kept."""
    passphrase = kw.get("passphrase", PASSPHRASE)
    with _session(world) as session:
        with pytest.raises(AegisError) as caught:
            sign_in(session, world["firm_id"], username, passphrase, code, now, secret_key=SECRET)
    return caught.value


def _wrong(code: str) -> str:
    return f"{(int(code) + 500000) % 1000000:06d}"


def _account(world: dict[str, Any], technician_id: UUID) -> Any:
    with world["engine"].connect() as conn:
        return conn.execute(
            text("SELECT * FROM technician_accounts WHERE technician_id = :t"), {"t": technician_id}
        ).one()


def _activity(world: dict[str, Any], technician_id: UUID | None) -> list[tuple[str, str]]:
    with world["engine"].connect() as conn:
        if technician_id is None:
            rows = conn.execute(
                text(
                    "SELECT kind, detail FROM technician_activity WHERE technician_id IS NULL "
                    "ORDER BY occurred_at, activity_id"
                )
            )
        else:
            rows = conn.execute(
                text(
                    "SELECT kind, detail FROM technician_activity WHERE technician_id = :t "
                    "ORDER BY occurred_at, activity_id"
                ),
                {"t": technician_id},
            )
        return [(str(kind), str(detail)) for kind, detail in rows.tuples().all()]


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _refused(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


# --------------------------------------------------------------------------- service


def test_create_account_stores_hash_and_encrypted_secret(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    row = _account(world, technician_id)
    assert row.status == "ACTIVE"
    assert row.passphrase_hash.startswith("scrypt$")
    assert PASSPHRASE not in row.passphrase_hash
    assert secret not in row.totp_secret_encrypted
    assert decrypt_secret(row.totp_secret_encrypted, SECRET) == secret
    assert _activity(world, technician_id) == [("SETTINGS_CHANGE", "Technician account created")]
    with _session(world) as session:
        with pytest.raises(AegisError) as dup:
            create_account(
                session, world["firm_id"], username, "Rowan Ashby", PASSPHRASE, secret_key=SECRET
            )
    assert dup.value.code == "TECHNICIAN_EXISTS"


def test_create_account_refuses_weak_passphrase(world: dict[str, Any]) -> None:
    with _session(world) as session:
        with pytest.raises(AegisError) as caught:
            create_account(
                session, world["firm_id"], "short-pass", "Rowan Ashby", "tooshort", secret_key=SECRET
            )
    assert caught.value.code == "WEAK_PASSPHRASE"


def test_otpauth_uri_carries_the_secret(world: dict[str, Any]) -> None:
    with _session(world) as session:
        created = create_account(
            session, world["firm_id"], "uri-check", "Rowan Ashby", PASSPHRASE, secret_key=SECRET
        )
    assert created.otpauth_uri.startswith("otpauth://totp/")
    assert f"secret={created.totp_secret}" in created.otpauth_uri


def test_sign_in_with_a_current_code(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    assert _sign_in(world, username, totp_now(secret, NOW.timestamp())) == technician_id
    row = _account(world, technician_id)
    assert row.failed_attempts == 0
    assert row.last_sign_in_at == NOW
    assert _activity(world, technician_id)[-1] == ("SIGN_IN", "Signed in")


def test_code_from_the_previous_step_is_accepted(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    code = totp_now(secret, NOW.timestamp() - 30)
    assert _sign_in(world, username, code) == technician_id


def test_wrong_code_wrong_passphrase_and_unknown_user_fail_alike(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    good = totp_now(secret, NOW.timestamp())
    bad_code = _fails(world, username, _wrong(good))
    bad_pass = _fails(world, username, good, passphrase="Another-Long-Phrase-99")
    unknown = _fails(world, "nobody-here", good)
    for error in (bad_code, bad_pass, unknown):
        assert error.code == "SIGN_IN_FAILED"
        assert error.message == SIGN_IN_FAILED_MESSAGE
    assert _account(world, technician_id).failed_attempts == 2
    kinds = [kind for kind, _detail in _activity(world, technician_id)]
    assert kinds.count("SIGN_IN_FAILED") == 2
    assert any("nobody-here" in detail for _k, detail in _activity(world, None))


def test_lockout_after_five_failures_and_unlock_after_fifteen_minutes(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    for _ in range(5):
        wrong = _wrong(totp_now(secret, NOW.timestamp()))
        assert _fails(world, username, wrong).code == "SIGN_IN_FAILED"
    row = _account(world, technician_id)
    assert row.failed_attempts == 5
    assert row.locked_until == NOW + timedelta(minutes=15)

    later = NOW + timedelta(minutes=14)
    locked = _fails(world, username, totp_now(secret, later.timestamp()), later)
    assert locked.code == "SIGN_IN_LOCKED"
    assert isinstance(locked, TechnicianLocked)
    assert locked.locked_until == NOW + timedelta(minutes=15)
    assert "09:15" in locked.message

    unlocked = NOW + timedelta(minutes=15, seconds=1)
    assert _sign_in(world, username, totp_now(secret, unlocked.timestamp()), unlocked) == technician_id
    row = _account(world, technician_id)
    assert row.failed_attempts == 0
    assert row.locked_until is None


def test_disabled_account_is_refused(world: dict[str, Any]) -> None:
    username, technician_id, secret = _create(world)
    with world["engine"].begin() as conn:
        conn.execute(
            text("UPDATE technician_accounts SET status = 'DISABLED' WHERE technician_id = :t"),
            {"t": technician_id},
        )
    error = _fails(world, username, totp_now(secret, NOW.timestamp()))
    assert error.code == "TECHNICIAN_DISABLED"
    assert _account(world, technician_id).last_sign_in_at is None


def test_reset_code_replaces_the_secret(world: dict[str, Any]) -> None:
    username, technician_id, old = _create(world)
    with _session(world) as session:
        renewed = reset_code(session, world["firm_id"], username, secret_key=SECRET)
    assert renewed.technician_id == technician_id
    assert renewed.totp_secret != old
    assert _fails(world, username, totp_now(old, NOW.timestamp())).code == "SIGN_IN_FAILED"
    assert _sign_in(world, username, totp_now(renewed.totp_secret, NOW.timestamp())) == technician_id


# --------------------------------------------------------------------------- cookie


def test_cookie_round_trip_and_expiry() -> None:
    technician_id, firm_id = uuid4(), uuid4()
    token = sign_technician_session(SECRET, technician_id, firm_id, issued_at=1_000_000)
    parsed = verify_technician_session(SECRET, token, now=1_000_100)
    assert parsed is not None and parsed.technician_id == technician_id and parsed.firm_id == firm_id
    late = 1_000_000 + TECHNICIAN_SESSION_LIFETIME_SECONDS
    assert verify_technician_session(SECRET, token, now=late) is None
    assert verify_technician_session("another-secret-key", token, now=1_000_100) is None


def test_cookies_are_not_interchangeable() -> None:
    user_id, firm_id = uuid4(), uuid4()
    staff = sign_session(SECRET, user_id, firm_id)
    tech = sign_technician_session(SECRET, user_id, firm_id)
    assert verify_technician_session(SECRET, staff) is None
    assert verify_session(SECRET, tech) is None
    assert verify_portal_session(SECRET, tech) is None


# --------------------------------------------------------------------------- routes


def test_sign_in_route_sets_the_cookie_and_me_works(world: dict[str, Any], new_client: Factory) -> None:
    username, technician_id, secret = _create(world)
    client = new_client()
    code = totp_now(secret, datetime.now(UTC).timestamp())
    response = client.post(
        "/api/technician/sign-in", json={"username": username, "passphrase": PASSPHRASE, "code": code}
    )
    body = _ok(response)
    assert body["technician_id"] == str(technician_id)
    header = response.headers["set-cookie"]
    assert header.startswith(f"{TECHNICIAN_COOKIE_NAME}=")
    assert "HttpOnly" in header
    assert "samesite=strict" in header.lower()
    assert "Max-Age=7200" in header
    me = _ok(client.get("/api/technician/me"))
    assert me == {
        "technician_id": str(technician_id),
        "firm_id": str(world["firm_id"]),
        "username": username,
        "display_name": "Rowan Ashby",
    }
    _ok(client.post("/api/technician/sign-out"))
    assert _activity(world, technician_id)[-1] == ("SIGN_OUT", "Signed out")
    _refused(client.get("/api/technician/me"), 401, "TECHNICIAN_NOT_SIGNED_IN")


def test_sign_in_route_failure_is_401_and_counted(world: dict[str, Any], new_client: Factory) -> None:
    username, technician_id, secret = _create(world)
    client = new_client()
    wrong = _wrong(totp_now(secret, datetime.now(UTC).timestamp()))
    response = client.post(
        "/api/technician/sign-in", json={"username": username, "passphrase": PASSPHRASE, "code": wrong}
    )
    _refused(response, 401, "SIGN_IN_FAILED")
    assert response.json()["message"] == SIGN_IN_FAILED_MESSAGE
    assert _account(world, technician_id).failed_attempts == 1


def test_me_without_cookie_is_401(new_client: Factory) -> None:
    _refused(new_client().get("/api/technician/me"), 401, "TECHNICIAN_NOT_SIGNED_IN")


def test_staff_cookie_is_refused_on_technician_routes(world: dict[str, Any], new_client: Factory) -> None:
    _username, technician_id, _secret = _create(world)
    client = new_client()
    staff = sign_session(SECRET, technician_id, world["firm_id"])
    client.cookies.set(COOKIE_NAME, staff)
    _refused(client.get("/api/technician/me"), 401, "TECHNICIAN_NOT_SIGNED_IN")
    client.cookies.set(TECHNICIAN_COOKIE_NAME, staff)
    _refused(client.get("/api/technician/me"), 401, "TECHNICIAN_NOT_SIGNED_IN")


def test_technician_cookie_is_refused_on_staff_and_portal_routes(
    world: dict[str, Any], new_client: Factory
) -> None:
    _username, technician_id, _secret = _create(world)
    client = new_client()
    tech = sign_technician_session(SECRET, technician_id, world["firm_id"])
    client.cookies.set(TECHNICIAN_COOKIE_NAME, tech)
    _ok(client.get("/api/technician/me"))
    _refused(client.get("/api/matters"), 401, "NOT_SIGNED_IN")
    _refused(client.get("/portal/api/me"), 401, "PORTAL_NOT_SIGNED_IN")
    client.cookies.set(COOKIE_NAME, tech)
    _refused(client.get("/api/matters"), 401, "NOT_SIGNED_IN")
    client.cookies.set(PORTAL_COOKIE_NAME, tech)
    _refused(client.get("/portal/api/me"), 401, "PORTAL_NOT_SIGNED_IN")


def test_sign_in_rate_limit(new_client: Factory) -> None:
    client = new_client()
    body = {"username": "no-such-tech", "passphrase": PASSPHRASE, "code": "000000"}
    for _ in range(10):
        _refused(client.post("/api/technician/sign-in", json=body), 401, "SIGN_IN_FAILED")
    _refused(client.post("/api/technician/sign-in", json=body), 429, "TOO_MANY_ATTEMPTS")


def test_rate_limiter_window() -> None:
    clock = [100.0]
    limiter = technician_auth.SignInLimiter(limit=2, window=60.0, clock=lambda: clock[0])
    assert limiter.allow("198.51.100.7") and limiter.allow("198.51.100.7")
    assert not limiter.allow("198.51.100.7")
    assert limiter.allow("198.51.100.8")
    clock[0] = 161.0
    assert limiter.allow("198.51.100.7")


# --------------------------------------------------------------------------- CLI


def test_cli_create_with_scripted_passphrase(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine: Engine = world["engine"]
    monkeypatch.setenv("AEGIS_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("AEGIS_SECRET_KEY", SECRET)
    monkeypatch.setenv("AEGIS_TECH_PASSPHRASE", PASSPHRASE)
    assert main(["technician", "create", "--username", "cli-tech", "--name", "Morgan Pell"]) == 0
    out = capsys.readouterr().out
    uri = next(line for line in out.splitlines() if line.startswith("otpauth URI: "))
    secret = next(line for line in out.splitlines() if line.startswith("Secret: ")).removeprefix("Secret: ")
    assert f"secret={secret}" in uri
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT technician_id, display_name, totp_secret_encrypted FROM technician_accounts "
                "WHERE username = 'cli-tech'"
            )
        ).one()
    assert row.display_name == "Morgan Pell"
    assert verify_totp(decrypt_secret(row.totp_secret_encrypted, SECRET), totp_now(secret, 1e9), 1e9)
    assert _sign_in(world, "cli-tech", totp_now(secret, NOW.timestamp())) == row.technician_id

    assert main(["technician", "reset-code", "--username", "cli-tech"]) == 0
    renewed = capsys.readouterr().out
    assert "Secret: " in renewed and secret not in renewed

    assert main(["technician", "create", "--username", "cli-tech", "--name", "Morgan Pell"]) == 2
    assert "TECHNICIAN_EXISTS" in capsys.readouterr().err


def test_cli_refuses_several_firms_without_firm_id(
    pg_admin_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with _fresh_engine(pg_admin_url) as engine:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO firms (name) VALUES ('Orchard Lane LLP'), ('Brightwater PC')"))
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Brightwater PC'")
            ).scalar_one()
        monkeypatch.setenv("AEGIS_DATABASE_URL", engine.url.render_as_string(hide_password=False))
        monkeypatch.setenv("AEGIS_SECRET_KEY", SECRET)
        monkeypatch.setenv("AEGIS_TECH_PASSPHRASE", PASSPHRASE)
        args = ["technician", "create", "--username", "multi", "--name", "Morgan Pell"]
        assert main(args) == 2
        assert "FIRM_REQUIRED" in capsys.readouterr().err
        assert main([*args, "--firm-id", str(firm_id)]) == 0
