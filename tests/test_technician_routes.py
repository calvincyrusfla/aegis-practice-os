"""The technician panel routes: branding, support sessions, health, firm setup and activity.

Runs on a fresh database as aegis_app through firm_session. The firm and people are fictional.
"""

from __future__ import annotations

import secrets
import struct
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.technician.accounts import create_account
from aegis.technician.credentials import totp_now
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import technician, technician_auth
from aegis.web.session import COOKIE_NAME, sign_session

pytestmark = pytest.mark.db

SECRET = "test-secret-key-for-the-technician-routes"
PASSPHRASE = "Quiet-Harbour-Lantern-27"
REASON = "The nightly import stopped; I need to read the import log."

Factory = Callable[[], TestClient]

ROUTES: tuple[tuple[str, str], ...] = (
    ("GET", "/api/technician/branding"),
    ("PUT", "/api/technician/branding"),
    ("POST", "/api/technician/branding/logo"),
    ("DELETE", "/api/technician/branding/logo"),
    ("POST", "/api/technician/branding/icon"),
    ("DELETE", "/api/technician/branding/icon"),
    ("GET", "/api/technician/support-sessions"),
    ("POST", "/api/technician/support-sessions"),
    ("GET", "/api/technician/support-sessions/active"),
    ("POST", f"/api/technician/support-sessions/{UUID(int=1)}/cancel"),
    ("GET", "/api/technician/health"),
    ("GET", "/api/technician/firm"),
    ("PUT", "/api/technician/firm"),
    ("GET", "/api/technician/activity"),
)


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_technician_routes_{secrets.token_hex(4)}"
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
            app.include_router(technician_auth.router)
            app.include_router(technician.router)
            return stack.enter_context(TestClient(app))

        yield _make


def _create(world: dict[str, Any]) -> tuple[str, UUID, str]:
    username = f"tech-{secrets.token_hex(3)}"
    with firm_session(world["engine"], world["firm_id"], None) as session:
        technician_id, secret, _uri = create_account(
            session, world["firm_id"], username, "Rowan Ashby", PASSPHRASE, secret_key=SECRET
        )
    return username, technician_id, secret


def _signed_in(world: dict[str, Any], new_client: Factory) -> tuple[TestClient, UUID]:
    """A client signed in through POST /api/technician/sign-in with the current code."""
    username, technician_id, secret = _create(world)
    client = new_client()
    code = totp_now(secret, datetime.now(UTC).timestamp())
    response = client.post(
        "/api/technician/sign-in", json={"username": username, "passphrase": PASSPHRASE, "code": code}
    )
    assert response.status_code == 200, response.text
    return client, technician_id


def _ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def _refused(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _png(width: int, height: int) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    ihdr = struct.pack(">I", 13) + b"IHDR" + header + struct.pack(">I", zlib.crc32(b"IHDR" + header))
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))
    return b"\x89PNG\r\n\x1a\n" + ihdr + iend


def _upload(client: TestClient, path: str, name: str, data: bytes, mime: str) -> Any:
    return client.post(path, files={"file": (name, data, mime)})


UNSAFE_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
    b"<script>alert(1)</script></svg>"
)


def _activity(world: dict[str, Any], technician_id: UUID) -> list[tuple[str, str]]:
    with world["engine"].connect() as conn:
        rows = conn.execute(
            text(
                "SELECT kind, detail FROM technician_activity WHERE technician_id = :t "
                "ORDER BY occurred_at, activity_id"
            ),
            {"t": technician_id},
        )
        return [(str(kind), str(detail)) for kind, detail in rows.tuples().all()]


# --------------------------------------------------------------------------- branding


def test_branding_read_and_update_with_warnings(world: dict[str, Any], new_client: Factory) -> None:
    client, technician_id = _signed_in(world, new_client)
    current = _ok(client.get("/api/technician/branding"))
    expected = {"app_name", "primary_color", "accent_color", "letterhead", "version", "warnings"}
    assert expected <= set(current)
    assert "logo" not in current

    body = {
        "app_name": "Larkspur Desk",
        "primary_color": "#1e3a5f",
        "accent_color": "#1E3A5F",
        "letterhead": {"firm_name": "Larkspur & Venn LLP", "address_lines": ["12 Orchard Row"]},
    }
    saved = _ok(client.put("/api/technician/branding", json=body))
    assert saved["branding"]["app_name"] == "Larkspur Desk"
    assert saved["branding"]["primary_color"] == "#1E3A5F"
    assert saved["branding"]["letterhead"]["address_lines"] == ["12 Orchard Row"]
    assert saved["warnings"], "identical primary and accent colours must warn"
    assert _ok(client.get("/api/technician/branding"))["warnings"] == saved["warnings"]
    trail = _activity(world, technician_id)
    assert any(kind == "SETTINGS_CHANGE" and "branding" in detail for kind, detail in trail)

    bad = client.put("/api/technician/branding", json={"primary_color": "#12345"})
    _refused(bad, 400, "BAD_COLOR")
    fixed = _ok(client.put("/api/technician/branding", json={"accent_color": "#C8A464"}))
    assert fixed["branding"]["accent_color"] == "#C8A464"


def test_logo_upload_png_and_unsafe_svg(world: dict[str, Any], new_client: Factory) -> None:
    client, _technician_id = _signed_in(world, new_client)
    logo = "/api/technician/branding/logo"
    icon = "/api/technician/branding/icon"
    png = _png(120, 80)
    assert _ok(_upload(client, logo, "logo.png", png, "image/png"))["has_logo"] is True

    _refused(_upload(client, logo, "logo.svg", UNSAFE_SVG, "image/svg+xml"), 400, "BAD_LOGO")
    _refused(_upload(client, logo, "tiny.png", _png(8, 8), "image/png"), 400, "BAD_LOGO")
    assert _ok(client.get("/api/technician/branding"))["has_logo"] is True

    assert _ok(client.delete(logo))["has_logo"] is False

    assert _ok(_upload(client, icon, "icon.png", _png(256, 256), "image/png"))["has_icon"] is True
    _refused(_upload(client, icon, "icon.png", png, "image/png"), 400, "BAD_ICON")
    assert _ok(client.delete(icon))["has_icon"] is False
    _refused(client.post("/api/technician/branding/logo", content=b"x"), 400, "UPLOAD_NOT_MULTIPART")


# --------------------------------------------------------------------------- support sessions


def test_support_request_then_a_second_is_refused(world: dict[str, Any], new_client: Factory) -> None:
    client, technician_id = _signed_in(world, new_client)
    assert _ok(client.get("/api/technician/support-sessions")) == {"sessions": []}
    assert _ok(client.get("/api/technician/support-sessions/active")) is None

    view = _ok(client.post("/api/technician/support-sessions", json={"reason": REASON, "minutes": 60}))
    assert view["status"] == "REQUESTED"
    assert view["technician_id"] == str(technician_id)
    assert view["requested_minutes"] == 60
    again = client.post("/api/technician/support-sessions", json={"reason": REASON, "minutes": 60})
    _refused(again, 400, "SESSION_ALREADY_OPEN")
    short = client.post("/api/technician/support-sessions", json={"reason": "short", "minutes": 60})
    _refused(short, 400, "REASON_TOO_SHORT")

    listed = _ok(client.get("/api/technician/support-sessions"))["sessions"]
    assert [s["session_id"] for s in listed] == [view["session_id"]]
    assert _ok(client.get("/api/technician/support-sessions/active")) is None

    cancelled = _ok(client.post(f"/api/technician/support-sessions/{view['session_id']}/cancel"))
    assert cancelled["status"] == "EXPIRED"
    _refused(
        client.post(f"/api/technician/support-sessions/{view['session_id']}/cancel"),
        400,
        "SESSION_NOT_REQUESTED",
    )
    _refused(
        client.post(f"/api/technician/support-sessions/{UUID(int=7)}/cancel"),
        404,
        "SUPPORT_SESSION_NOT_FOUND",
    )
    kinds = [kind for kind, _d in _activity(world, technician_id)]
    assert kinds[-2:] == ["SUPPORT_REQUESTED", "SUPPORT_EXPIRED"]

    trail = _ok(client.get("/api/technician/activity", params={"limit": 2}))["activity"]
    assert [row["kind"] for row in trail] == ["SUPPORT_EXPIRED", "SUPPORT_REQUESTED"]
    assert trail[0]["session_id"] == view["session_id"]
    assert client.get("/api/technician/activity", params={"limit": 0}).status_code == 422


# --------------------------------------------------------------------------- health and firm


def test_health_has_every_key(world: dict[str, Any], new_client: Factory) -> None:
    client, _technician_id = _signed_in(world, new_client)
    health = _ok(client.get("/api/technician/health"))
    assert set(health) == {
        "version",
        "edition",
        "database",
        "migrations",
        "disk",
        "uptime_seconds",
        "recent_errors",
    }
    assert health["edition"] == "demo"
    assert set(health["database"]) == {"ok", "server_version", "size_bytes"}
    assert health["database"]["ok"] is True
    assert set(health["migrations"]) == {"current", "head", "up_to_date"}
    assert set(health["disk"]) == {"free_bytes", "total_bytes"}
    assert isinstance(health["uptime_seconds"], int)
    assert isinstance(health["recent_errors"], list)


def test_firm_setup_and_timezone_validation(world: dict[str, Any], new_client: Factory) -> None:
    client, technician_id = _signed_in(world, new_client)
    firm = _ok(client.get("/api/technician/firm"))
    assert set(firm) == {"name", "address_lines", "phone", "timezone", "edition"}
    assert firm["edition"] == "demo"

    path = "/api/technician/firm"
    _refused(client.put(path, json={"timezone": "Mars/Olympus"}), 400, "INVALID_TIMEZONE")
    _refused(client.put(path, json={"timezone": "../../etc/passwd"}), 400, "INVALID_TIMEZONE")
    _refused(client.put(path, json={"timezone": "  "}), 400, "INVALID_TIMEZONE")
    _refused(client.put(path, json={"name": " "}), 400, "INVALID_FIRM_NAME")

    body = {
        "name": "Larkspur & Venn LLP",
        "timezone": "America/Chicago",
        "address_lines": ["12 Orchard Row", "Springfield, IL 62701"],
        "phone": "(555) 010-0199",
    }
    saved = _ok(client.put("/api/technician/firm", json=body))
    assert saved["timezone"] == "America/Chicago"
    assert saved["address_lines"] == ["12 Orchard Row", "Springfield, IL 62701"]
    assert saved["phone"] == "(555) 010-0199"
    assert _ok(client.get("/api/technician/firm")) == saved
    assert ("SETTINGS_CHANGE", "Changed firm setup: name, timezone") in _activity(world, technician_id)
    with world["engine"].connect() as conn:
        zone = conn.execute(
            text("SELECT timezone FROM firms WHERE firm_id = :f"), {"f": world["firm_id"]}
        ).scalar_one()
    assert zone == "America/Chicago"


# --------------------------------------------------------------------------- cookies


def test_a_staff_cookie_is_refused_on_every_route(world: dict[str, Any], new_client: Factory) -> None:
    _username, technician_id, _secret = _create(world)
    client = new_client()
    staff = sign_session(SECRET, technician_id, world["firm_id"])
    client.cookies.set(COOKIE_NAME, staff)
    for method, path in ROUTES:
        _refused(client.request(method, path), 401, "TECHNICIAN_NOT_SIGNED_IN")


def test_no_cookie_is_refused_on_every_route(new_client: Factory) -> None:
    client = new_client()
    for method, path in ROUTES:
        _refused(client.request(method, path), 401, "TECHNICIAN_NOT_SIGNED_IN")
