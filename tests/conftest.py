"""Shared fixtures. Only tests that ask for a database fixture (or carry the db marker) need PostgreSQL."""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.db import make_engine, upgrade_head

MISSING_TEST_DATABASE = (
    "PostgreSQL is required for db tests: set AEGIS_TEST_DATABASE_URL (see docs/dev-setup.md)"
)


def _test_database_url() -> str | None:
    value = os.environ.get("AEGIS_TEST_DATABASE_URL", "").strip()
    return value or None


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.get_closest_marker("db") is not None and _test_database_url() is None:
        pytest.fail(MISSING_TEST_DATABASE, pytrace=False)


@pytest.fixture(scope="session")
def pg_admin_url() -> str:
    url = _test_database_url()
    if url is None:
        pytest.fail(MISSING_TEST_DATABASE, pytrace=False)
    return url


@pytest.fixture(scope="session")
def db_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_test_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        test_url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        engine: Engine | None = None
        try:
            upgrade_head(test_url)
            engine = make_engine(test_url)
            yield engine
        finally:
            if engine is not None:
                engine.dispose()
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Iterator[Session]:
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()
