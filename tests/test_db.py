from __future__ import annotations

import pytest
from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, String, Table, inspect, text
from sqlalchemy.orm import Session

from aegis.db import Base, make_engine

pytestmark = pytest.mark.db


def test_migration_creates_extensions(db_session: Session) -> None:
    rows = db_session.execute(text("SELECT extname FROM pg_extension")).scalars().all()
    assert {"pgcrypto", "citext", "pg_trgm"} <= set(rows)


@pytest.mark.parametrize(
    "url",
    [
        "sqlite:///aegis.db",
        "mysql+pymysql://aegis:aegis@localhost/aegis",
        "postgresql+psycopg2://aegis:aegis@localhost/aegis",
        "not a url",
    ],
)
def test_non_postgres_url_raises_value_error(url: str) -> None:
    with pytest.raises(ValueError):
        make_engine(url)


def test_naming_convention_applied(db_session: Session) -> None:
    table = Table(
        "nc_probe",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("code", String(20), unique=True),
        Column("name", String(50), index=True),
        Column("parent_id", Integer, ForeignKey("nc_probe.id")),
        Column("amount", Integer),
        CheckConstraint("amount >= 0", name="amount_positive"),
    )
    try:
        connection = db_session.connection()
        table.create(bind=connection)
        inspector = inspect(connection)
        assert inspector.get_pk_constraint("nc_probe")["name"] == "nc_probe_pkey"
        assert [uq["name"] for uq in inspector.get_unique_constraints("nc_probe")] == ["nc_probe_code_key"]
        assert [fk["name"] for fk in inspector.get_foreign_keys("nc_probe")] == ["nc_probe_parent_id_fkey"]
        assert [ck["name"] for ck in inspector.get_check_constraints("nc_probe")] == [
            "nc_probe_amount_positive_check"
        ]
        index_names = {ix["name"] for ix in inspector.get_indexes("nc_probe")}
        assert "nc_probe_name_idx" in index_names
    finally:
        Base.metadata.remove(table)
