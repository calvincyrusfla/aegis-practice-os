"""First-run setup routes under /api/setup: state, complete, refusals and the branding file.

Runs on a fresh database per test. The firm and people are fictional.
"""

from __future__ import annotations

import json
import secrets
import struct
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.branding.service import get_branding
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.technician.credentials import totp_now, verify_totp
from aegis.technician.session import TECHNICIAN_COOKIE_NAME
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import desktop_setup, technician_auth

pytestmark = pytest.mark.db

SECRET = "test-secret-key-for-the-setup-page"
TOKEN = "setup-token-for-tests-0123456789"
PASSPHRASE = "Quiet-Harbour-Lantern-27"
FIRM_NAME = "Larkspur & Venn LLP"

Factory = Callable[..., TestClient]


def _png(side: int = 128) -> bytes:
    header = struct.pack(">II", side, side) + b"\x08\x06\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + header + b"\x00\x00\x00\x00"


@pytest.fixture()
def engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_setup_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        built: Engine | None = None
        try:
            upgrade_head(url)
            built = make_engine(url)
            yield built
        finally:
            if built is not None:
                built.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AEGIS_SETUP_TOKEN", TOKEN)
    monkeypatch.delenv("AEGIS_BRANDING_FILE", raising=False)
    monkeypatch.delenv("AEGIS_DESKTOP_DATA_DIR", raising=False)


@pytest.fixture()
def make_client(engine: Engine) -> Iterator[Factory]:
    clients: list[TestClient] = []

    def _make(edition: str, host: str = "127.0.0.1") -> TestClient:
        settings = Settings(
            database_url=engine.url.render_as_string(hide_password=False),
            edition=edition,
            secret_key=SECRET,
        )
        app = FastAPI()
        app.state.settings = settings
        app.state.engine = engine
        auth_routes.install_error_handlers(app)
        app.include_router(desktop_setup.router)
        app.include_router(technician_auth.router)
        client = TestClient(app, client=(host, 50000))
        clients.append(client)
        return client

    yield _make
    for client in clients:
        client.close()


def _add_firm(engine: Engine) -> UUID:
    with engine.begin() as conn:
        firm_id = conn.execute(
            text("INSERT INTO firms (name) VALUES (:n) RETURNING firm_id"), {"n": FIRM_NAME}
        ).scalar_one()
    return UUID(str(firm_id))


def _technician() -> dict[str, str]:
    return {"username": "rowan", "display_name": "Rowan Ashby", "passphrase": PASSPHRASE}


def _write_branding(folder: Path) -> Path:
    (folder / "logo.png").write_bytes(_png())
    path = folder / "firm.json"
    path.write_text(
        json.dumps(
            {
                "app_name": "Larkspur Practice",
                "short_name": "Larkspur",
                "primary_color": "#1F3A5F",
                "accent_color": "#C9A227",
                "portal_name": "Larkspur Client Portal",
                "letterhead": {
                    "firm_name": FIRM_NAME,
                    "address_lines": ["12 Harbour Row"],
                    "phone": "555-0100",
                },
                "logo": "logo.png",
                "timezone": "America/Chicago",
            }
        ),
        encoding="utf-8",
    )
    return path


def test_demo_state_and_complete(
    engine: Engine,
    make_client: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    firm_id = _add_firm(engine)
    branding_dir = tmp_path / "branding"
    branding_dir.mkdir()
    monkeypatch.setenv("AEGIS_BRANDING_FILE", str(_write_branding(branding_dir)))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("AEGIS_DESKTOP_DATA_DIR", str(data_dir))
    client = make_client("demo")

    state = client.get("/api/setup/state", params={"token": TOKEN})
    assert state.status_code == 200
    assert state.json() == {
        "edition": "demo",
        "needs_firm": False,
        "firm_name": FIRM_NAME,
        "branding_file": {"app_name": "Larkspur Practice", "short_name": "Larkspur"},
    }

    done = client.post("/api/setup/complete", json={"token": TOKEN, "technician": _technician()})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    assert "Larkspur%20Practice" in body["otpauth_uri"]
    assert verify_totp(body["secret"], _code(body["secret"]), time.time())
    assert TECHNICIAN_COOKIE_NAME in done.cookies
    assert (data_dir / "setup_done").exists()

    with firm_session(engine, firm_id, None) as session:
        view = get_branding(session, firm_id)
    assert view.app_name == "Larkspur Practice"
    assert view.primary_color == "#1F3A5F"
    assert view.has_logo
    assert view.letterhead["phone"] == "555-0100"
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT technician_id, detail FROM technician_activity "
                "WHERE detail = 'Branding applied by the installer'"
            )
        ).all()
    assert rows
    assert all(row[0] is None for row in rows)

    again = client.post("/api/setup/complete", json={"token": TOKEN, "technician": _technician()})
    assert again.status_code == 404
    assert again.json()["code"] == "SETUP_NOT_AVAILABLE"
    assert client.get("/api/setup/state", params={"token": TOKEN}).status_code == 404


def _code(secret: str) -> str:
    return totp_now(secret, time.time())


def test_live_creates_the_firm(
    engine: Engine,
    make_client: Factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AEGIS_BRANDING_FILE", str(_write_branding(tmp_path)))
    client = make_client("production")

    state = client.get("/api/setup/state", params={"token": TOKEN}).json()
    assert state["edition"] == "live"
    assert state["needs_firm"] is True
    assert state["firm_name"] == FIRM_NAME

    missing = client.post("/api/setup/complete", json={"token": TOKEN, "technician": _technician()})
    assert missing.status_code == 400
    bad_zone = client.post(
        "/api/setup/complete",
        json={
            "token": TOKEN,
            "firm": {"name": FIRM_NAME, "timezone": "Mars/Olympus"},
            "technician": _technician(),
        },
    )
    assert bad_zone.status_code == 400
    assert bad_zone.json()["code"] == "INVALID_TIMEZONE"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM firms")).scalar_one() == 0

    done = client.post(
        "/api/setup/complete",
        json={
            "token": TOKEN,
            "firm": {"name": FIRM_NAME, "timezone": "America/Chicago"},
            "technician": _technician(),
        },
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["edition"] == "live"
    assert verify_totp(body["secret"], _code(body["secret"]), time.time())
    with engine.connect() as conn:
        firm = conn.execute(text("SELECT name, timezone FROM firms")).one()
        demo_rows = conn.execute(text("SELECT count(*) FROM users")).scalar_one()
    assert (firm[0], firm[1]) == (FIRM_NAME, "America/Chicago")
    assert demo_rows == 0


def test_weak_passphrase_is_refused_and_setup_stays_open(engine: Engine, make_client: Factory) -> None:
    _add_firm(engine)
    client = make_client("demo")
    weak = {**_technician(), "passphrase": "short"}
    refused = client.post("/api/setup/complete", json={"token": TOKEN, "technician": weak})
    assert refused.status_code == 400
    assert refused.json()["code"] == "WEAK_PASSPHRASE"
    assert client.get("/api/setup/state", params={"token": TOKEN}).status_code == 200


@pytest.mark.parametrize("token", [None, "", "wrong-token"])
def test_wrong_or_missing_token_is_404(engine: Engine, make_client: Factory, token: str | None) -> None:
    _add_firm(engine)
    client = make_client("demo")
    params = {} if token is None else {"token": token}
    state = client.get("/api/setup/state", params=params)
    assert state.status_code == 404
    assert state.json()["code"] == "SETUP_NOT_AVAILABLE"
    body: dict[str, Any] = {"technician": _technician()}
    if token is not None:
        body["token"] = token
    assert client.post("/api/setup/complete", json=body).status_code == 404


def test_empty_token_variable_refuses_everything(
    engine: Engine, make_client: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_firm(engine)
    monkeypatch.setenv("AEGIS_SETUP_TOKEN", "")
    client = make_client("demo")
    assert client.get("/api/setup/state", params={"token": ""}).status_code == 404
    assert client.get("/api/setup/state", params={"token": TOKEN}).status_code == 404


def test_other_addresses_are_refused(engine: Engine, make_client: Factory) -> None:
    _add_firm(engine)
    remote = make_client("demo", host="192.0.2.10")
    assert remote.get("/api/setup/state", params={"token": TOKEN}).status_code == 404
    done = remote.post("/api/setup/complete", json={"token": TOKEN, "technician": _technician()})
    assert done.status_code == 404
    assert make_client("demo", host="::1").get("/api/setup/state", params={"token": TOKEN}).status_code == 200
