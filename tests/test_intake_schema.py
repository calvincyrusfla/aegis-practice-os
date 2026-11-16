"""The intake tables (migration 0012). All data here is synthetic."""

from __future__ import annotations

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

TABLES = (
    "prospects",
    "prospect_parties",
    "conflict_searches",
    "conflict_hits",
    "signature_requests",
    "outbox_messages",
)


def _uuid(session: Session, sql: str, **params: object) -> uuid.UUID:
    value = session.execute(text(sql), params).scalar_one()
    assert isinstance(value, uuid.UUID)
    return value


def seeded(session: Session, name: str = "Firm A") -> Seed:
    seed = seed_firm(session, name)
    owner_reason(session)
    return seed


def insert_prospect(
    session: Session, seed: Seed, *, name: str = "Iris Calloway", status: str = "DRAFT", **extra: object
) -> uuid.UUID:
    params: dict[str, object] = {"f": seed.firm, "n": name, "s": status, "u": seed.user, **extra}
    columns = "firm_id, kind, name, status, created_by"
    values = ":f, 'PERSON', :n, :s, :u"
    for key in extra:
        columns += f", {key}"
        values += f", :{key}"
    return _uuid(
        session,
        f"INSERT INTO prospects ({columns}) VALUES ({values}) RETURNING prospect_id",
        **params,
    )


def insert_search(session: Session, seed: Seed, prospect: uuid.UUID) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO conflict_searches (firm_id, prospect_id, run_by) VALUES (:f, :p, :u) "
        "RETURNING search_id",
        f=seed.firm,
        p=prospect,
        u=seed.user,
    )


def insert_hit(
    session: Session,
    seed: Seed,
    search: uuid.UUID,
    *,
    kind: str = "NAME_SIMILAR",
    score: str = "0.800",
    resolution: str = "OPEN",
    reason: str | None = None,
    consent_by: str | None = None,
    consent_on: date | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO conflict_hits (firm_id, search_id, searched_name, matched_name, kind, score, "
        "resolution, resolution_reason, consent_by, consent_on) "
        "VALUES (:f, :s, 'Apex Logistics', 'Apex Logistics Holdings', :k, :sc, :r, :why, :cb, :co) "
        "RETURNING hit_id",
        f=seed.firm,
        s=search,
        k=kind,
        sc=score,
        r=resolution,
        why=reason,
        cb=consent_by,
        co=consent_on,
    )


def insert_signature(
    session: Session,
    seed: Seed,
    subject: uuid.UUID,
    *,
    status: str = "SENT",
    completed: bool = False,
    token: str | None = None,
) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO signature_requests (firm_id, document_kind, subject_id, title, document, "
        "document_sha256, signer_name, signer_email, status, sent_by, completed_at, token) "
        "VALUES (:f, 'ENGAGEMENT_LETTER', :sub, 'Engagement letter', :doc, repeat('a', 64), "
        "'Iris Calloway', 'iris@example.test', :st, :u, CASE WHEN :c THEN now() END, :t) "
        "RETURNING request_id",
        f=seed.firm,
        sub=subject,
        doc=b"%PDF-synthetic",
        st=status,
        u=seed.user,
        c=completed,
        t=token or secrets.token_hex(16),
    )


def insert_message(session: Session, seed: Seed) -> uuid.UUID:
    return _uuid(
        session,
        "INSERT INTO outbox_messages (firm_id, kind, to_addresses, subject, body, created_by) "
        "VALUES (:f, 'ENGAGEMENT_LETTER', ARRAY['iris@example.test'], 'Engagement', 'Hello', :u) "
        "RETURNING message_id",
        f=seed.firm,
        u=seed.user,
    )


def test_metadata_has_every_intake_table() -> None:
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
            command.downgrade(alembic_config(url), "0011_trust_import_posting")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert not set(inspect(connection).get_table_names()) & set(TABLES)
                    gone = connection.execute(
                        text("SELECT to_regprocedure('aegis_outbox_guard()')")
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
def test_intake_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_intake_rows(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    for seed in (a, b):
        prospect = insert_prospect(db_session, seed)
        db_session.execute(
            text(
                "INSERT INTO prospect_parties (firm_id, prospect_id, name, role) "
                "VALUES (:f, :p, 'Apex Logistics', 'ADVERSE_PARTY')"
            ),
            {"f": seed.firm, "p": prospect},
        )
        insert_hit(db_session, seed, insert_search(db_session, seed, prospect))
        insert_signature(db_session, seed, prospect)
        insert_message(db_session, seed)
    as_firm(db_session, a.firm, a.user, reason="Synthetic intake review")
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        insert_prospect(db_session, b, name="Other Firm Prospect")
    run(db_session, "UPDATE prospects SET status = 'CONFLICT_CHECK'")
    audited = db_session.execute(
        text(
            "SELECT count(*) FROM audit_log "
            "WHERE table_name = 'prospects' AND reason = 'Synthetic intake review'"
        )
    ).scalar_one()
    assert audited == 1


@pytest.mark.db
def test_prospect_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    row = db_session.execute(
        text("SELECT aliases, terms, status, normalized_name FROM prospects WHERE prospect_id = :p"),
        {"p": insert_prospect(db_session, seed, name="Apex Logistics Holdings, L.L.C.")},
    ).one()
    assert row.aliases == []
    assert row.terms == {}
    assert row.status == "DRAFT"
    assert row.normalized_name == "apex logistics holdings"
    with rejected(db_session, "prospects_status_check"):
        insert_prospect(db_session, seed, status="MAYBE")
    with rejected(db_session, "prospects_billing_arrangement_check"):
        insert_prospect(db_session, seed, billing_arrangement="BARTER")
    with rejected(db_session, "prospects_opened_matter_id_check"):
        insert_prospect(db_session, seed, status="OPENED")
    with rejected(db_session, "prospects_opened_matter_id_check"):
        insert_prospect(db_session, seed, status="ENGAGED", opened_matter_id=seed.matter)
    insert_prospect(db_session, seed, status="OPENED", opened_matter_id=seed.matter)


@pytest.mark.db
def test_prospect_party_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    prospect = insert_prospect(db_session, seed)
    insert = "INSERT INTO prospect_parties (firm_id, prospect_id, name, role) VALUES (:f, :p, :n, :r)"
    params = {"f": seed.firm, "p": prospect, "n": "Smith & Jones, P.A."}
    with rejected(db_session, "prospect_parties_role_check"):
        run(db_session, insert, r="CLIENT", **params)
    run(db_session, insert, r="OPPOSING_COUNSEL", **params)
    normalized = db_session.execute(text("SELECT normalized_name FROM prospect_parties")).scalar_one()
    assert normalized == "smith jones"
    run(db_session, "DELETE FROM prospects WHERE prospect_id = :p", p=prospect)
    assert db_session.execute(text("SELECT count(*) FROM prospect_parties")).scalar_one() == 0


@pytest.mark.db
def test_hit_resolution_guards(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    search = insert_search(db_session, seed, insert_prospect(db_session, seed))
    with rejected(db_session, "conflict_hits_score_check"):
        insert_hit(db_session, seed, search, score="1.500")
    with rejected(db_session, "conflict_hits_kind_check"):
        insert_hit(db_session, seed, search, kind="HUNCH")
    with rejected(db_session, "RESOLUTION_REASON_REQUIRED:"):
        insert_hit(db_session, seed, search, resolution="CLEARED")
    with rejected(db_session, "RESOLUTION_REASON_REQUIRED:"):
        insert_hit(db_session, seed, search, resolution="CLEARED", reason="  ")

    hit = insert_hit(db_session, seed, search)
    update = "UPDATE conflict_hits SET resolution = :r, resolution_reason = :why{} WHERE hit_id = :h"
    with rejected(db_session, "RESOLUTION_REASON_REQUIRED:"):
        run(db_session, "UPDATE conflict_hits SET resolution = 'CLEARED' WHERE hit_id = :h", h=hit)
    with rejected(db_session, "CONSENT_REQUIRED:"):
        run(db_session, update.format(""), r="WAIVED", why="Client agreed", h=hit)
    with rejected(db_session, "CONSENT_REQUIRED:"):
        run(db_session, update.format(", consent_by = 'Dana Reyes'"), r="WAIVED", why="Agreed", h=hit)
    waiver = update.format(", consent_by = 'Dana Reyes', consent_on = '2026-11-10'")
    run(db_session, waiver, r="WAIVED", why="Informed consent in writing", h=hit)
    with rejected(db_session, "HIT_ALREADY_RESOLVED:"):
        run(db_session, "UPDATE conflict_hits SET resolution = 'OPEN' WHERE hit_id = :h", h=hit)

    cleared = insert_hit(db_session, seed, search)
    run(db_session, update.format(""), r="CLEARED", why="Different company", h=cleared)


@pytest.mark.db
def test_current_client_conflict_cannot_be_cleared(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    search = insert_search(db_session, seed, insert_prospect(db_session, seed))
    with rejected(db_session, "CLEAR_NOT_ALLOWED:"):
        insert_hit(db_session, seed, search, kind="CURRENT_CLIENT_ADVERSE", resolution="CLEARED", reason="x")
    hit = insert_hit(db_session, seed, search, kind="CURRENT_CLIENT_ADVERSE")
    with rejected(db_session, "CLEAR_NOT_ALLOWED:"):
        run(
            db_session,
            "UPDATE conflict_hits SET resolution = 'CLEARED', resolution_reason = 'Looks fine' "
            "WHERE hit_id = :h",
            h=hit,
        )
    run(
        db_session,
        "UPDATE conflict_hits SET resolution = 'WAIVED', resolution_reason = 'Consent', "
        "consent_by = 'Apex Logistics', consent_on = '2026-11-10' WHERE hit_id = :h",
        h=hit,
    )


@pytest.mark.db
def test_signature_request_rules(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    prospect = insert_prospect(db_session, seed)
    row = db_session.execute(
        text("SELECT status, method, completed_at FROM signature_requests WHERE request_id = :r"),
        {"r": insert_signature(db_session, seed, prospect, token="tok-one")},
    ).one()
    assert (row.status, row.method, row.completed_at) == ("SENT", "SIMULATED", None)
    with rejected(db_session, "signature_requests_token_key"):
        insert_signature(db_session, seed, prospect, token="tok-one")
    with rejected(db_session, "signature_requests_completed_at_check"):
        insert_signature(db_session, seed, prospect, status="SIGNED")
    with rejected(db_session, "signature_requests_completed_at_check"):
        insert_signature(db_session, seed, prospect, status="SENT", completed=True)
    with rejected(db_session, "signature_requests_status_check"):
        insert_signature(db_session, seed, prospect, status="PENDING")


@pytest.mark.db
def test_signature_request_leaves_sent_once(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    prospect = insert_prospect(db_session, seed)
    signed = insert_signature(db_session, seed, prospect)
    voided = insert_signature(db_session, seed, prospect)
    run(
        db_session,
        "UPDATE signature_requests SET status = 'SIGNED', completed_at = now() WHERE request_id = :r",
        r=signed,
    )
    run(db_session, "UPDATE signature_requests SET status = 'VOID' WHERE request_id = :r", r=voided)
    void = "UPDATE signature_requests SET status = 'VOID' WHERE request_id = :r"
    for request in (signed, voided):
        with rejected(db_session, "SIGNATURE_ALREADY_COMPLETED:"):
            run(db_session, void, r=request)
        with rejected(db_session, "SIGNATURE_ALREADY_COMPLETED:"):
            run(
                db_session,
                "UPDATE signature_requests SET status = 'DECLINED', completed_at = now() "
                "WHERE request_id = :r",
                r=request,
            )


@pytest.mark.db
def test_outbox_is_insert_only(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    message = insert_message(db_session, seed)
    row = db_session.execute(
        text("SELECT cc_addresses, attachments FROM outbox_messages WHERE message_id = :m"), {"m": message}
    ).one()
    assert row.cc_addresses == []
    assert row.attachments == []
    with rejected(db_session, "OUTBOX_IMMUTABLE:"):
        run(db_session, "UPDATE outbox_messages SET subject = 'Changed' WHERE message_id = :m", m=message)
    with rejected(db_session, "OUTBOX_IMMUTABLE:"):
        run(db_session, "DELETE FROM outbox_messages WHERE message_id = :m", m=message)
    with rejected(db_session, "outbox_messages_kind_check"):
        run(
            db_session,
            "INSERT INTO outbox_messages (firm_id, kind, subject, body, created_by) "
            "VALUES (:f, 'SPAM', 's', 'b', :u)",
            f=seed.firm,
            u=seed.user,
        )
