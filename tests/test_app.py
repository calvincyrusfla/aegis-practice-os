from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

import aegis
from aegis.app import create_app
from aegis.config import MISSING_DATABASE_URL, ConfigError, Settings, load_settings
from aegis.models.platform import Firm
from aegis.web.auth_routes import firm_today, me_payload
from aegis.web.session import SessionUser

UNREACHABLE_URL = "postgresql+psycopg://aegis:wrong@127.0.0.1:1/aegis"


@pytest.mark.db
def test_health_with_database(db_engine: Engine) -> None:
    url = db_engine.url.render_as_string(hide_password=False)
    with TestClient(create_app(Settings(database_url=url))) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "version": aegis.__version__, "edition": "demo"}


def test_health_with_unreachable_database() -> None:
    settings = Settings(database_url=UNREACHABLE_URL, edition="production")
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["db"] == "unreachable"
    assert body["edition"] == "production"


def test_health_without_database_url() -> None:
    with TestClient(create_app(Settings())) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["db"] == "unreachable"


def test_non_postgres_url_is_refused() -> None:
    with pytest.raises(ValueError, match="only works with PostgreSQL"):
        create_app(Settings(database_url="sqlite:///aegis.db"))


def test_settings_defaults() -> None:
    settings = load_settings(environ={}, config_path=None)
    assert settings.host == "127.0.0.1"
    assert settings.port == 8700
    assert settings.default_firm_timezone == "America/New_York"
    assert settings.environment == "development"
    assert settings.edition == "demo"
    assert settings.is_demo


def test_missing_database_url_message() -> None:
    with pytest.raises(ConfigError) as info:
        Settings().require_database_url()
    assert str(info.value) == MISSING_DATABASE_URL


def test_environment_wins_over_config_file(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('host = "0.0.0.0"\nport = 9000\nedition = "production"\n', encoding="utf-8")
    settings = load_settings(environ={"AEGIS_PORT": "9100"}, config_path=config)
    assert settings.host == "0.0.0.0"
    assert settings.port == 9100
    assert settings.edition == "production"
    assert not settings.is_demo


def test_invalid_edition_is_an_error() -> None:
    with pytest.raises(ConfigError, match="AEGIS_EDITION"):
        load_settings(environ={"AEGIS_EDITION": "trial"})


def test_invalid_timezone_is_an_error() -> None:
    with pytest.raises(ConfigError, match="time zone"):
        load_settings(environ={"AEGIS_DEFAULT_FIRM_TIMEZONE": "Mars/Olympus"})


def test_firm_today_follows_the_firm_zone() -> None:
    moment = datetime(2026, 11, 17, 3, 30, tzinfo=UTC)
    assert firm_today("America/New_York", "America/New_York", moment) == "2026-11-16"
    assert firm_today("Europe/London", "America/New_York", moment) == "2026-11-17"
    assert firm_today("Mars/Olympus", "America/Los_Angeles", moment) == "2026-11-16"


@pytest.mark.db
def test_me_payload_has_the_firm_time_zone(db_session: Session) -> None:
    firm = Firm(name="Brightwater Test Partners", timezone="America/Los_Angeles")
    db_session.add(firm)
    db_session.flush()
    user = SessionUser(
        user_id=uuid4(),
        firm_id=firm.firm_id,
        full_name="Test Person",
        firm_name=firm.name,
        role_keys=(),
        permissions=frozenset(),
    )
    payload = me_payload(user, Settings(), db_session)
    assert payload["firm_timezone"] == "America/Los_Angeles"
    assert payload["firm_today"] == datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
