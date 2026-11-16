"""The Timeslips import tables (migration 0010). All data here is synthetic."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_ar_schema import owner_reason, run
from tests.test_tenancy import Seed, as_firm, rejected, seed_firm

TABLES = ("timeslips_imports", "timeslips_import_files")
CUTOVER = date(2026, 10, 31)


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def insert_import(
    session: Session, seed: Seed, *, status: str = "STAGED", cutover: date = CUTOVER
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO timeslips_imports (firm_id, status, cutover, operating_bank_account_id, created_by) "
        "VALUES (:f, :s, :c, :b, :u) RETURNING import_id",
        f=seed.firm,
        s=status,
        c=cutover,
        b=seed.bank,
        u=seed.user,
    )


def insert_file(
    session: Session, seed: Seed, import_id: uuid.UUID, filename: str = "clients.csv"
) -> uuid.UUID:
    content = b"client_nickname,full_name\n"
    return _uuid(
        session,
        "INSERT INTO timeslips_import_files (firm_id, import_id, filename, sha256, size_bytes, content) "
        "VALUES (:f, :i, :n, :h, :z, :c) RETURNING file_id",
        f=seed.firm,
        i=import_id,
        n=filename,
        h=hashlib.sha256(content).hexdigest(),
        z=len(content),
        c=content,
    )


def seeded(session: Session, name: str = "Firm A") -> Seed:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed


def test_metadata_has_every_import_table() -> None:
    assert set(TABLES) <= set(metadata.tables)
    for name in TABLES:
        assert "firm_id" in metadata.tables[name].c, name


@pytest.mark.db
def test_upgrade_downgrade_upgrade(pg_admin_url: str) -> None:
    name = f"aegis_mig_{secrets.token_hex(4)}"
    admin = make_engine(pg_admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        url = make_url(pg_admin_url).set(database=name).render_as_string(hide_password=False)
        try:
            upgrade_head(url)
            command.downgrade(alembic_config(url), "0009_accounting_sync")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    tables = set(inspect(connection).get_table_names())
                    assert not tables & set(TABLES)
                    assert "accounting_sync_runs" in tables
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_timeslips_import_guard()')")
                    ).scalar_one()
                    assert gone is None
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(TABLES) <= set(inspect(connection).get_table_names())
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_import_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_imports(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    for seed in (a, b):
        insert_file(db_session, seed, insert_import(db_session, seed))
    as_firm(db_session, a.firm, a.user, reason="Synthetic import review")
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        insert_import(db_session, b, status="FAILED")
    run(db_session, "UPDATE timeslips_imports SET status = 'DRY_RUN_OK'")
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log "
            "WHERE table_name = 'timeslips_imports' AND reason = 'Synthetic import review'"
        )
    ).scalar_one()
    assert audited == 1


@pytest.mark.db
def test_import_constraints(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    with rejected(db_session, "timeslips_imports_status_check"):
        insert_import(db_session, seed, status="DONE")
    with rejected(db_session, "timeslips_imports_cutover_check"):
        insert_import(db_session, seed, cutover=date(2026, 10, 30))
    row = db_session.execute(
        text("SELECT counts, issues, tieout, updated_at FROM timeslips_imports WHERE import_id = :i"),
        {"i": insert_import(db_session, seed, cutover=date(2026, 2, 28))},
    ).one()
    assert row.counts == {}
    assert row.issues == []
    assert row.tieout is None


@pytest.mark.db
def test_at_most_one_unfinished_import_per_firm(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    first = insert_import(db_session, a)
    for status in ("STAGED", "DRY_RUN_OK", "DRY_RUN_FAILED", "FAILED"):
        with rejected(db_session, "timeslips_imports_unfinished_idx"):
            insert_import(db_session, a, status=status)
    # Another firm is independent, and a committed import does not count as unfinished.
    as_firm(db_session, b.firm, b.user)
    insert_import(db_session, b)
    as_firm(db_session, a.firm, a.user)
    run(
        db_session,
        "UPDATE timeslips_imports SET status = 'COMMITTED', committed_at = now() WHERE import_id = :i",
        i=first,
    )
    insert_import(db_session, a)


@pytest.mark.db
def test_committed_import_is_immutable(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    import_id = insert_import(db_session, seed)
    file_id = insert_file(db_session, seed, import_id)
    run(
        db_session,
        "UPDATE timeslips_imports SET status = 'COMMITTED', committed_at = now() WHERE import_id = :i",
        i=import_id,
    )
    with rejected(db_session, "IMPORT_ALREADY_COMMITTED:"):
        run(db_session, "UPDATE timeslips_imports SET status = 'FAILED' WHERE import_id = :i", i=import_id)
    with rejected(db_session, "IMPORT_ALREADY_COMMITTED:"):
        run(db_session, "DELETE FROM timeslips_imports WHERE import_id = :i", i=import_id)
    with rejected(db_session, "IMPORT_ALREADY_COMMITTED:"):
        run(db_session, "DELETE FROM timeslips_import_files WHERE file_id = :i", i=file_id)
    with rejected(db_session, "IMPORT_ALREADY_COMMITTED:"):
        insert_file(db_session, seed, import_id, "matters.csv")


@pytest.mark.db
def test_file_constraints(db_session: Session) -> None:
    seed = seeded(db_session)
    other = seeded(db_session, "Firm B")
    as_firm(db_session, seed.firm, seed.user)
    import_id = insert_import(db_session, seed)
    insert_file(db_session, seed, import_id)
    with rejected(db_session, "timeslips_import_files_import_id_filename_key"):
        insert_file(db_session, seed, import_id)
    with rejected(db_session, "timeslips_import_files_size_check"):
        run(db_session, "UPDATE timeslips_import_files SET size_bytes = -1")
    with rejected(db_session, "IMPORT_NOT_FOUND:"):
        insert_file(db_session, other, import_id, "matters.csv")
    # An unfinished import can be replaced: its files go with it.
    run(db_session, "DELETE FROM timeslips_imports WHERE import_id = :i", i=import_id)
    count = db_session.execute(text("SELECT count(*) FROM timeslips_import_files")).scalar_one()
    assert count == 0
