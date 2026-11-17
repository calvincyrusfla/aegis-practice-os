"""Branding, technician accounts, support sessions and technician activity (migration 0018).

All data is synthetic and fictional.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from aegis.db import alembic_config, make_engine, upgrade_head
from aegis.models import metadata
from tests.test_ar_schema import run
from tests.test_portal_schema import insert, seeded
from tests.test_tenancy import Seed, as_admin, as_firm, rejected

TABLES = ("firm_branding", "technician_accounts", "support_sessions", "technician_activity")

KINDS = (
    "SIGN_IN",
    "SIGN_IN_FAILED",
    "SIGN_OUT",
    "SETTINGS_CHANGE",
    "SUPPORT_REQUESTED",
    "SUPPORT_APPROVED",
    "SUPPORT_DENIED",
    "SUPPORT_ENDED",
    "SUPPORT_EXPIRED",
    "DATA_VIEW",
)

REASON = "Import check after the upgrade"
START = "2026-11-17 09:00+00"
END_60 = "2026-11-17 10:00+00"


def partner(session: Session, seed: Seed, role_key: str = "MANAGING_PARTNER") -> uuid.UUID:
    """A user holding the given role. Call it while acting as the database owner."""
    user = insert(
        session,
        "users",
        "user_id",
        firm_id=seed.firm,
        email=f"{role_key.lower()}@example.com",
        full_name="Morgan Partner",
    )
    role = insert(session, "roles", "role_id", firm_id=seed.firm, role_key=role_key, name=role_key)
    run(
        session,
        "INSERT INTO user_roles (user_id, role_id, firm_id) VALUES (:u, :r, :f)",
        u=user,
        r=role,
        f=seed.firm,
    )
    return user


def technician(session: Session, seed: Seed, username: str = "tech.one", **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "username": username,
        "display_name": "Terry Technician",
        "passphrase_hash": "scrypt$16384$8$1$c2FsdA==$aGFzaA==",
        "totp_secret_encrypted": "v1.bm9uY2U.Y2lwaGVy",
        **over,
    }
    return insert(session, "technician_accounts", "technician_id", **values)


def branding(session: Session, seed: Seed, **over: object) -> uuid.UUID:
    return insert(session, "firm_branding", "firm_id", firm_id=seed.firm, **over)


def support(session: Session, seed: Seed, technician_id: uuid.UUID, **over: object) -> uuid.UUID:
    values: dict[str, object] = {
        "firm_id": seed.firm,
        "technician_id": technician_id,
        "reason": REASON,
        "requested_minutes": 60,
        **over,
    }
    return insert(session, "support_sessions", "session_id", **values)


def activity(session: Session, seed: Seed, kind: str = "SIGN_IN", **over: object) -> uuid.UUID:
    values: dict[str, object] = {"firm_id": seed.firm, "kind": kind, "detail": "Synthetic detail", **over}
    return insert(session, "technician_activity", "activity_id", **values)


def populate(session: Session, seed: Seed) -> None:
    """One row in every table, as the application role for the seed's firm."""
    as_admin(session)
    partner(session, seed)
    as_firm(session, seed.firm, seed.user)
    tech = technician(session, seed)
    branding(session, seed)
    opened = support(session, seed, tech)
    activity(session, seed, technician_id=tech, session_id=opened)


def test_metadata_has_every_technician_table() -> None:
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
            command.downgrade(alembic_config(url), "0017_settlement_payouts")
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert not set(inspect(connection).get_table_names()) & set(TABLES)
                    for function in ("aegis_support_session_guard()", "aegis_technician_activity_guard()"):
                        gone = connection.execute(text("SELECT to_regprocedure(:f)"), {"f": function})
                        assert gone.scalar_one() is None
                    head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    assert head == "0017_settlement_payouts"
            finally:
                engine.dispose()
            upgrade_head(url)
            engine = make_engine(url)
            try:
                with engine.connect() as connection:
                    assert set(TABLES) <= set(inspect(connection).get_table_names())
                    head = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                    assert head == ScriptDirectory.from_config(alembic_config(url)).get_current_head()
            finally:
                engine.dispose()
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


@pytest.mark.db
def test_technician_tables_have_row_level_security(db_session: Session) -> None:
    found = db_session.execute(
        text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:names)"),
        {"names": list(TABLES)},
    ).all()
    assert {row.relname: row.relrowsecurity for row in found} == dict.fromkeys(TABLES, True)


@pytest.mark.db
def test_firm_sees_only_its_own_technician_rows(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    populate(db_session, a)
    populate(db_session, b)
    as_firm(db_session, a.firm, a.user)
    for table in TABLES:
        firms = db_session.execute(text(f"SELECT DISTINCT firm_id FROM {table}")).scalars().all()
        assert firms == [a.firm], table
    with rejected(db_session, "row-level security"):
        technician(db_session, b, "tech.two")
    with rejected(db_session, "row-level security"):
        branding(db_session, b)
    with rejected(db_session, "row-level security"):
        activity(db_session, b)
    hidden = db_session.execute(
        text("SELECT count(*) FROM technician_accounts WHERE firm_id = :f"), {"f": b.firm}
    ).scalar_one()
    assert hidden == 0


@pytest.mark.db
def test_audit_trigger_records_rows_without_secrets(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user, reason="Synthetic technician audit")
    tech = technician(db_session, seed)
    branding(db_session, seed, logo=b"\x89PNG-synthetic", logo_mime="image/png")
    opened = support(db_session, seed, tech)
    activity(db_session, seed, session_id=opened)
    for table in TABLES:
        audited = db_session.execute(
            text(
                "SELECT count(*) FROM audit_log "
                "WHERE table_name = :t AND reason = 'Synthetic technician audit'"
            ),
            {"t": table},
        ).scalar_one()
        assert audited == 1, table
    row = db_session.execute(
        text(
            "SELECT \"after\" ->> 'username' AS username, "
            "\"after\" -> 'passphrase_hash' IS NULL AS no_hash, "
            "\"after\" -> 'totp_secret_encrypted' IS NULL AS no_secret "
            "FROM audit_log WHERE table_name = 'technician_accounts'"
        )
    ).one()
    assert (row.username, row.no_hash, row.no_secret) == ("tech.one", True, True)
    no_logo = db_session.execute(
        text("SELECT \"after\" -> 'logo' IS NULL FROM audit_log WHERE table_name = 'firm_branding'")
    ).scalar_one()
    assert no_logo is True


@pytest.mark.db
def test_branding_defaults_and_checks(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    branding(db_session, seed)
    row = db_session.execute(
        text(
            "SELECT app_name, short_name, logo, icon, letterhead::text AS letterhead, hide_powered_by, "
            "updated_by_technician FROM firm_branding"
        )
    ).one()
    assert (row.app_name, row.short_name, row.logo, row.icon) == ("Aegis", None, None, None)
    assert (row.letterhead, row.hide_powered_by, row.updated_by_technician) == ("{}", False, None)
    with rejected(db_session, "firm_branding_pkey"):
        branding(db_session, seed)
    with rejected(db_session, "permission denied"):
        run(db_session, "DELETE FROM firm_branding")


@pytest.mark.db
def test_branding_colors_mime_and_logo_size(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    branding(db_session, seed)
    update = "UPDATE firm_branding SET {} WHERE firm_id = :f"
    for column in ("primary_color", "accent_color"):
        for bad in ("123456", "#12345", "#12345G", "blue"):
            with rejected(db_session, f"firm_branding_{column}_check"):
                run(db_session, update.format(f"{column} = :v"), f=seed.firm, v=bad)
        # Eight characters never reach the CHECK: char(7) itself refuses them.
        with pytest.raises(DataError), db_session.begin_nested():
            run(db_session, update.format(f"{column} = :v"), f=seed.firm, v="#1234567")
        run(db_session, update.format(f"{column} = :v"), f=seed.firm, v="#1a2B3c")
    with rejected(db_session, "firm_branding_logo_mime_check"):
        run(db_session, update.format("logo = :b, logo_mime = 'image/gif'"), f=seed.firm, b=b"gif")
    with rejected(db_session, "firm_branding_logo_mime_pair_check"):
        run(db_session, update.format("logo = :b"), f=seed.firm, b=b"png")
    with rejected(db_session, "firm_branding_logo_mime_pair_check"):
        run(db_session, update.format("logo_mime = 'image/png'"), f=seed.firm)
    with rejected(db_session, "firm_branding_icon_mime_check"):
        run(db_session, update.format("icon = :b, icon_mime = 'image/svg+xml'"), f=seed.firm, b=b"x")
    with rejected(db_session, "firm_branding_icon_mime_pair_check"):
        run(db_session, update.format("icon = :b"), f=seed.firm, b=b"x")
    with rejected(db_session, "firm_branding_logo_size_check"):
        run(
            db_session,
            update.format("logo = :b, logo_mime = 'image/png'"),
            f=seed.firm,
            b=b"x" * 524289,
        )
    run(
        db_session,
        update.format("logo = :b, logo_mime = 'image/svg+xml', icon = :i, icon_mime = 'image/png'"),
        f=seed.firm,
        b=b"x" * 524288,
        i=b"png",
    )
    run(
        db_session,
        update.format("letterhead = CAST(:l AS jsonb), updated_by_technician = NULL"),
        f=seed.firm,
        l='{"firm_name": "Harbor Example LLP", "phone": "555-0100"}',
    )


@pytest.mark.db
def test_technician_account_rules(db_session: Session) -> None:
    a = seeded(db_session, "Firm A")
    b = seeded(db_session, "Firm B")
    as_firm(db_session, a.firm, a.user)
    first = technician(db_session, a)
    row = db_session.execute(
        text(
            "SELECT status, failed_attempts, locked_until, last_sign_in_at FROM technician_accounts "
            "WHERE technician_id = :t"
        ),
        {"t": first},
    ).one()
    assert (row.status, row.failed_attempts) == ("ACTIVE", 0)
    assert (row.locked_until, row.last_sign_in_at) == (None, None)
    with rejected(db_session, "technician_accounts_firm_id_username_key"):
        technician(db_session, a, "Tech.One")
    with rejected(db_session, "technician_accounts_status_check"):
        technician(db_session, a, "tech.two", status="PAUSED")
    with rejected(db_session, "technician_accounts_failed_attempts_check"):
        technician(db_session, a, "tech.two", failed_attempts=-1)
    with rejected(db_session, "not-null constraint"):
        technician(db_session, a, "tech.two", passphrase_hash=None)
    with rejected(db_session, "not-null constraint"):
        technician(db_session, a, "tech.two", totp_secret_encrypted=None)
    run(
        db_session,
        "UPDATE technician_accounts SET failed_attempts = 5, locked_until = now() WHERE technician_id = :t",
        t=first,
    )
    as_admin(db_session)
    technician(db_session, b)  # the same username is fine in another firm


@pytest.mark.db
def test_support_session_checks(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    with rejected(db_session, "support_sessions_reason_check"):
        support(db_session, seed, tech, reason="too short")
    for minutes in (29, 481):
        with rejected(db_session, "support_sessions_requested_minutes_check"):
            support(db_session, seed, tech, requested_minutes=minutes)
    with rejected(db_session, "support_sessions_window_check"):
        support(db_session, seed, tech, starts_at=START)
    with rejected(db_session, "support_sessions_window_check"):
        support(db_session, seed, tech, expires_at=END_60)
    with rejected(db_session, "SUPPORT_SESSION_STATUS:"):
        support(db_session, seed, tech, status="APPROVED")
    for minutes in (30, 480):
        opened = support(db_session, seed, tech, requested_minutes=minutes)
        run(db_session, "UPDATE support_sessions SET status = 'DENIED' WHERE session_id = :s", s=opened)
    row = db_session.execute(text("SELECT status, decided_by, starts_at FROM support_sessions LIMIT 1")).one()
    assert row.status == "DENIED"


@pytest.mark.db
def test_support_session_default_length(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = insert(
        db_session,
        "support_sessions",
        "session_id",
        firm_id=seed.firm,
        technician_id=tech,
        reason=REASON,
    )
    row = db_session.execute(
        text("SELECT status, requested_minutes FROM support_sessions WHERE session_id = :s"), {"s": opened}
    ).one()
    assert (row.status, row.requested_minutes) == ("REQUESTED", 240)


APPROVE = (
    "UPDATE support_sessions SET status = 'APPROVED', decided_by = :d, decided_at = now(), "
    "starts_at = :s, expires_at = :e WHERE session_id = :id"
)


@pytest.mark.db
def test_support_session_status_guard(db_session: Session) -> None:
    seed = seeded(db_session)
    as_admin(db_session)
    boss = partner(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = support(db_session, seed, tech)
    pending = {"id": opened}
    with rejected(db_session, "SUPPORT_SESSION_STATUS:"):
        run(db_session, "UPDATE support_sessions SET status = 'ENDED' WHERE session_id = :id", **pending)
    with rejected(db_session, "SUPPORT_SESSION_STATUS:"):
        run(db_session, "UPDATE support_sessions SET status = 'PAUSED' WHERE session_id = :id", **pending)
    run(db_session, APPROVE, id=opened, d=boss, s=START, e=END_60)
    row = db_session.execute(
        text("SELECT status, starts_at, expires_at FROM support_sessions WHERE session_id = :s"),
        {"s": opened},
    ).one()
    assert row.status == "APPROVED"
    assert row.expires_at - row.starts_at == timedelta(hours=1)
    move = "UPDATE support_sessions SET status = :t WHERE session_id = :id"
    for target in ("DENIED", "REQUESTED"):
        with rejected(db_session, "SUPPORT_SESSION_STATUS:"):
            run(db_session, move, t=target, **pending)
    run(
        db_session,
        "UPDATE support_sessions SET status = 'ENDED', ended_by = :u, ended_at = now() "
        "WHERE session_id = :id",
        u=boss,
        **pending,
    )
    for target in ("APPROVED", "EXPIRED", "REQUESTED", "DENIED"):
        with rejected(db_session, "SUPPORT_SESSION_STATUS:"):
            run(db_session, move, t=target, **pending)


@pytest.mark.db
def test_support_session_expiry_and_denial_paths(db_session: Session) -> None:
    seed = seeded(db_session)
    as_admin(db_session)
    boss = partner(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    waiting = support(db_session, seed, tech)
    run(db_session, "UPDATE support_sessions SET status = 'EXPIRED' WHERE session_id = :id", id=waiting)
    denied = support(db_session, seed, tech)
    run(
        db_session,
        "UPDATE support_sessions SET status = 'DENIED', decided_by = :d, decided_at = now(), "
        "decision_note = 'Not needed' WHERE session_id = :id",
        id=denied,
        d=boss,
    )
    approved = support(db_session, seed, tech)
    run(db_session, APPROVE, id=approved, d=boss, s=START, e=END_60)
    run(db_session, "UPDATE support_sessions SET status = 'EXPIRED' WHERE session_id = :id", id=approved)
    statuses = db_session.execute(text("SELECT status FROM support_sessions ORDER BY status")).scalars().all()
    assert statuses == ["DENIED", "EXPIRED", "EXPIRED"]


@pytest.mark.db
def test_only_a_managing_partner_approves(db_session: Session) -> None:
    seed = seeded(db_session)
    other = seeded(db_session, "Firm B")
    as_admin(db_session)
    boss = partner(db_session, seed)
    associate = partner(db_session, seed, "ASSOCIATE")
    outsider = partner(db_session, other)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = support(db_session, seed, tech)
    for who in (None, seed.user, associate, outsider):
        with rejected(db_session, "SUPPORT_APPROVER:"):
            run(db_session, APPROVE, id=opened, d=who, s=START, e=END_60)
    run(db_session, APPROVE, id=opened, d=boss, s=START, e=END_60)


@pytest.mark.db
def test_approval_needs_a_matching_window(db_session: Session) -> None:
    seed = seeded(db_session)
    as_admin(db_session)
    boss = partner(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = support(db_session, seed, tech)
    with rejected(db_session, "SUPPORT_SESSION_WINDOW:"):
        run(
            db_session,
            "UPDATE support_sessions SET status = 'APPROVED', decided_by = :d WHERE session_id = :id",
            id=opened,
            d=boss,
        )
    with rejected(db_session, "SUPPORT_SESSION_WINDOW:"):
        run(db_session, APPROVE, id=opened, d=boss, s=START, e="2026-11-17 12:00+00")
    run(db_session, APPROVE, id=opened, d=boss, s=START, e=END_60)


@pytest.mark.db
def test_a_decided_session_keeps_its_request(db_session: Session) -> None:
    seed = seeded(db_session)
    as_admin(db_session)
    boss = partner(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = support(db_session, seed, tech)
    change = "UPDATE support_sessions SET reason = :r WHERE session_id = :id"
    run(db_session, change, id=opened, r="A new reason here")
    run(db_session, APPROVE, id=opened, d=boss, s=START, e=END_60)
    with rejected(db_session, "SUPPORT_SESSION_LOCKED:"):
        run(db_session, change, id=opened, r="Changed later on")
    with rejected(db_session, "SUPPORT_SESSION_LOCKED:"):
        run(
            db_session,
            "UPDATE support_sessions SET requested_minutes = 120 WHERE session_id = :id",
            id=opened,
        )


@pytest.mark.db
def test_one_open_session_per_technician(db_session: Session) -> None:
    seed = seeded(db_session)
    as_admin(db_session)
    boss = partner(db_session, seed)
    as_firm(db_session, seed.firm, seed.user)
    first = technician(db_session, seed)
    second = technician(db_session, seed, "tech.two")
    opened = support(db_session, seed, first)
    with rejected(db_session, "support_sessions_open_key"):
        support(db_session, seed, first)
    support(db_session, seed, second)
    run(db_session, APPROVE, id=opened, d=boss, s=START, e=END_60)
    with rejected(db_session, "support_sessions_open_key"):
        support(db_session, seed, first)
    run(db_session, "UPDATE support_sessions SET status = 'ENDED' WHERE session_id = :id", id=opened)
    support(db_session, seed, first)
    open_rows = db_session.execute(
        text("SELECT count(*) FROM support_sessions WHERE technician_id = :t"), {"t": first}
    ).scalar_one()
    assert open_rows == 2


@pytest.mark.db
def test_technician_activity_is_insert_only(db_session: Session) -> None:
    seed = seeded(db_session)
    as_firm(db_session, seed.firm, seed.user)
    tech = technician(db_session, seed)
    opened = support(db_session, seed, tech)
    for kind in KINDS:
        activity(db_session, seed, kind, technician_id=tech, session_id=opened, path="/support/overview")
    unknown = activity(db_session, seed, "SIGN_IN_FAILED", detail="Unknown username")
    row = db_session.execute(
        text("SELECT technician_id, session_id, path FROM technician_activity WHERE activity_id = :a"),
        {"a": unknown},
    ).one()
    assert (row.technician_id, row.session_id, row.path) == (None, None, None)
    with rejected(db_session, "technician_activity_kind_check"):
        activity(db_session, seed, "BROWSE")
    with rejected(db_session, "not-null constraint"):
        activity(db_session, seed, detail=None)
    with rejected(db_session, "permission denied"):
        run(db_session, "UPDATE technician_activity SET kind = 'SIGN_OUT' WHERE activity_id = :a", a=unknown)
    with rejected(db_session, "permission denied"):
        run(db_session, "DELETE FROM technician_activity WHERE activity_id = :a", a=unknown)
    as_admin(db_session)
    with rejected(db_session, "TECHNICIAN_ACTIVITY_IMMUTABLE:"):
        run(db_session, "UPDATE technician_activity SET kind = 'SIGN_OUT' WHERE activity_id = :a", a=unknown)
    with rejected(db_session, "TECHNICIAN_ACTIVITY_IMMUTABLE:"):
        run(db_session, "DELETE FROM technician_activity WHERE activity_id = :a", a=unknown)
