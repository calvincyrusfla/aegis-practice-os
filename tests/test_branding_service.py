"""Branding service and the public theme routes. Runs against a fresh database as aegis_app.

All firms and people are fictional.
"""

from __future__ import annotations

import secrets
import struct
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.app import create_app
from aegis.branding.service import (
    clear_logo,
    get_branding,
    letterhead_for,
    set_logo,
    stored_image,
    update_branding,
)
from aegis.branding.theme import DEFAULT_ACCENT, DEFAULT_PRIMARY
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.web.session import COOKIE_NAME, sign_session

pytestmark = pytest.mark.db

SECRET = "branding-test-secret-key"
_SVG_OPEN = b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="80">'
SVG_OK = _SVG_OPEN + b'<rect width="9" height="9"/></svg>'
SVG_BAD = _SVG_OPEN + b"<script>1</script></svg>"


def _png(width: int = 128, height: int = 128) -> bytes:
    header = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + header + b"\x00\x00\x00\x00"


@pytest.fixture(scope="module")
def engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_branding_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        upgrade_head(url)
        built = make_engine(url)
        try:
            yield built
        finally:
            built.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture
def firm(engine: Engine) -> tuple[UUID, UUID]:
    """A new fictional firm and one of its technicians: ``(firm_id, technician_id)``."""
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Branding test setup', true)"))
        firm_id = conn.execute(
            text("INSERT INTO firms (name) VALUES (:n) RETURNING firm_id"),
            {"n": f"Harbor Example {secrets.token_hex(3)} LLP"},
        ).scalar_one()
        tech = conn.execute(
            text(
                "INSERT INTO technician_accounts (firm_id, username, display_name, passphrase_hash, "
                "totp_secret_encrypted) VALUES (:f, 'tech.one', 'Terry Technician', 'x', 'y') "
                "RETURNING technician_id"
            ),
            {"f": firm_id},
        ).scalar_one()
    return UUID(str(firm_id)), UUID(str(tech))


@contextmanager
def _session(engine: Engine, firm_id: UUID) -> Iterator[Any]:
    with firm_session(engine, firm_id, None) as session:
        yield session


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def test_defaults_without_a_row(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, _tech = firm
    with _session(engine, firm_id) as session:
        view = get_branding(session, firm_id)
    assert view.app_name == "Aegis"
    assert (view.primary_color, view.accent_color) == (DEFAULT_PRIMARY, DEFAULT_ACCENT)
    assert view.show_powered_by is True
    assert (view.has_logo, view.has_icon) == (False, False)
    assert view.letterhead["firm_name"].startswith("Harbor Example")
    assert view.portal_name.endswith("Client Portal")


def test_update_and_read_back(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        before = get_branding(session, firm_id).version
        result = update_branding(
            session,
            firm_id,
            tech,
            app_name="Harbor Practice",
            short_name="Harbor",
            primary_color="#14532d",
            hide_powered_by=True,
            letterhead={
                "firm_name": "Harbor Example LLP",
                "address_lines": ["1 Quay St"],
                "phone": "555-0100",
            },
        )
        assert result.warnings == []
    with _session(engine, firm_id) as session:
        view = get_branding(session, firm_id)
        assert letterhead_for(session, firm_id) == view.letterhead
    assert (view.app_name, view.short_name, view.primary_color) == ("Harbor Practice", "Harbor", "#14532D")
    assert view.show_powered_by is False
    assert view.letterhead["address_lines"] == ["1 Quay St"]
    assert view.letterhead["phone"] == "555-0100"
    assert view.version != before


def test_low_contrast_pair_returns_warnings(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        result = update_branding(session, firm_id, tech, primary_color="#777777", accent_color="#787878")
    assert result.warnings
    assert result.view.primary_color == "#777777"


def test_bad_values_are_refused(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        def attempt(**fields: Any) -> str:
            return _code(lambda: update_branding(session, firm_id, tech, **fields))

        assert attempt(primary_color="blue") == "BAD_COLOR"
        assert attempt(app_name="x" * 41) == "BAD_BRANDING"
        assert attempt(nope="x") == "BAD_BRANDING"


def test_png_logo_stored_and_unsafe_svg_refused(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        set_logo(session, firm_id, tech, _png(), "image/png")
        assert stored_image(session, firm_id, "logo") == (_png(), "image/png")
        assert get_branding(session, firm_id).has_logo is True
        assert _code(lambda: set_logo(session, firm_id, tech, SVG_BAD, "image/svg+xml")) == "BAD_LOGO"
        set_logo(session, firm_id, tech, SVG_OK, "image/svg+xml")
        assert stored_image(session, firm_id, "logo") == (SVG_OK, "image/svg+xml")
        clear_logo(session, firm_id, tech)
        assert stored_image(session, firm_id, "logo") is None


def test_change_writes_one_activity_row(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        update_branding(session, firm_id, tech, app_name="Harbor Practice", portal_name="Harbor Portal")
    with _session(engine, firm_id) as session:
        rows = session.execute(
            text("SELECT kind, technician_id, detail FROM technician_activity")
        ).tuples().all()
        updater = session.execute(text("SELECT updated_by_technician FROM firm_branding")).scalar_one()
    assert len(rows) == 1
    assert rows[0][0] == "SETTINGS_CHANGE" and rows[0][1] == tech
    assert "app_name" in rows[0][2] and "portal_name" in rows[0][2]
    assert updater == tech


def test_public_routes(engine: Engine, firm: tuple[UUID, UUID]) -> None:
    firm_id, tech = firm
    with _session(engine, firm_id) as session:
        update_branding(session, firm_id, tech, app_name="Harbor Practice", primary_color="#14532D")
        set_logo(session, firm_id, tech, _png(), "image/png")
    url = engine.url.render_as_string(hide_password=False)
    settings = Settings(database_url=url, secret_key=SECRET)
    with TestClient(create_app(settings)) as client:
        client.cookies.set(COOKIE_NAME, sign_session(SECRET, tech, firm_id))
        info = client.get("/api/branding")
        css = client.get("/branding/theme.css")
        logo = client.get("/branding/logo")
        icon = client.get("/branding/icon")
    assert info.status_code == 200
    body = info.json()
    assert body["app_name"] == "Harbor Practice" and body["has_logo"] is True
    assert "logo" not in body
    assert css.headers["content-type"].startswith("text/css")
    assert css.headers["cache-control"] == "no-cache"
    assert css.headers["etag"] == f'"{body["version"]}"'
    assert "#14532D" in css.text
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png"
    assert logo.content == _png()
    assert icon.status_code == 404
