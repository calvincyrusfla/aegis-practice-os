"""PostgreSQL access: engine factory, declarative base, sessions and migrations."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session

REPO_ROOT = Path(__file__).resolve().parent.parent
ALEMBIC_INI = REPO_ROOT / "alembic.ini"
MIGRATIONS_DIR = REPO_ROOT / "migrations"

_EXAMPLE_URL = "postgresql+psycopg://aegis:aegis@localhost:5432/aegis"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "%(column_0_label)s_idx",
            "uq": "%(table_name)s_%(column_0_name)s_key",
            "ck": "%(table_name)s_%(constraint_name)s_check",
            "fk": "%(table_name)s_%(column_0_name)s_fkey",
            "pk": "%(table_name)s_pkey",
        }
    )


def postgres_url(url: str | URL) -> URL:
    """Parse a database URL and make sure it points at PostgreSQL through psycopg 3."""
    try:
        parsed = make_url(url)
    except ArgumentError as exc:
        raise ValueError(
            f"The database URL could not be read. Use a PostgreSQL URL like {_EXAMPLE_URL}."
        ) from exc
    backend, _, driver = parsed.drivername.partition("+")
    if backend not in ("postgresql", "postgres"):
        raise ValueError(
            f"Aegis only works with PostgreSQL, but the database URL is for '{backend}'. "
            f"Use a PostgreSQL URL like {_EXAMPLE_URL}."
        )
    if driver and driver != "psycopg":
        raise ValueError(
            f"Aegis connects to PostgreSQL with psycopg 3, but the database URL asks for '{driver}'. "
            f"Start the URL with postgresql+psycopg://, for example {_EXAMPLE_URL}."
        )
    return parsed.set(drivername="postgresql+psycopg")


def make_engine(url: str | URL, **kwargs: Any) -> Engine:
    """Create a SQLAlchemy engine for PostgreSQL. Any other database raises ValueError."""
    pg_url = postgres_url(url)
    connect_args: dict[str, Any] = {"connect_timeout": 10}
    connect_args.update(kwargs.pop("connect_args", {}))
    return create_engine(pg_url, pool_pre_ping=True, connect_args=connect_args, **kwargs)


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """Yield a session that commits on success and rolls back on any error."""
    session = Session(engine)
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def check_connection(engine: Engine) -> bool:
    """Return True if the database answers a trivial query."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError):
        return False
    return True


def alembic_config(url: str | None = None) -> Config:
    """Alembic configuration for the repo's alembic.ini, optionally pinned to a database URL."""
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(MIGRATIONS_DIR).replace("%", "%%"))
    config.attributes["configure_logger"] = False
    if url is not None:
        config.attributes["url"] = url
    return config


def upgrade_head(url: str | None = None) -> None:
    """Apply every migration up to the latest revision."""
    command.upgrade(alembic_config(url), "head")
