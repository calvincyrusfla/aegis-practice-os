"""Support sessions: request, decide, end, expiry and the technician activity log.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError, PermissionDenied
from aegis.models.technician import TechnicianAccount
from aegis.technician.credentials import encrypt_secret, hash_passphrase, new_totp_secret
from aegis.technician.support import (
    SupportAdmin,
    active_session,
    cancel_request,
    expire_due,
    request_session,
    technician_sessions,
)
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)
REASON = "Import failed on the second step; need to read the log."
KEY = "support-sessions-test-key"


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_support_sessions_{secrets.token_hex(4)}"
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
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            partners = conn.execute(
                text(
                    "SELECT u.user_id, u.email FROM users u "
                    "JOIN user_roles ur ON ur.user_id = u.user_id "
                    "JOIN roles r ON r.role_id = ur.role_id "
                    "WHERE r.role_key = 'MANAGING_PARTNER' AND u.status = 'ACTIVE' "
                    "ORDER BY u.email"
                )
            ).all()
            others = conn.execute(
                text(
                    "SELECT u.user_id FROM users u WHERE u.status = 'ACTIVE' AND NOT EXISTS ("
                    "SELECT 1 FROM user_roles ur JOIN roles r ON r.role_id = ur.role_id "
                    "WHERE ur.user_id = u.user_id AND r.role_key IN ('MANAGING_PARTNER', 'BOOKKEEPER')) "
                    "ORDER BY u.email"
                )
            ).all()
            bookkeeper = conn.execute(
                text(
                    "SELECT u.user_id FROM users u "
                    "JOIN user_roles ur ON ur.user_id = u.user_id "
                    "JOIN roles r ON r.role_id = ur.role_id "
                    "WHERE r.role_key = 'BOOKKEEPER' AND NOT EXISTS ("
                    "SELECT 1 FROM user_roles x JOIN roles y ON y.role_id = x.role_id "
                    "WHERE x.user_id = u.user_id AND y.role_key = 'MANAGING_PARTNER') "
                    "ORDER BY u.email LIMIT 1"
                )
            ).all()
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "partner": partners[0].user_id,
            "partner_emails": sorted(str(p.email).lower() for p in partners),
            "other": others[0].user_id,
            "bookkeeper": bookkeeper[0].user_id if bookkeeper else None,
        }


def _technician(world: dict[str, Any]) -> UUID:
    username = f"tech-{secrets.token_hex(4)}"
    with firm_session(world["engine"], world["firm_id"], None) as session:
        account = TechnicianAccount(
            firm_id=world["firm_id"],
            username=username,
            display_name=f"Sam Rivera ({username})",
            passphrase_hash=hash_passphrase("a long fictional passphrase 1"),
            totp_secret_encrypted=encrypt_secret(new_totp_secret(), KEY),
        )
        session.add(account)
        session.flush()
        technician_id: UUID = account.technician_id
    return technician_id


@contextmanager
def _admin(world: dict[str, Any], user_key: str = "partner", now: datetime = T0) -> Iterator[SupportAdmin]:
    user_id = world[user_key]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield SupportAdmin(session, user, now)


def _request(world: dict[str, Any], technician_id: UUID, now: datetime = T0, minutes: int = 60) -> UUID:
    with firm_session(world["engine"], world["firm_id"], None) as session:
        support = request_session(session, world["firm_id"], technician_id, REASON, minutes, now)
        session_id: UUID = support.session_id
    return session_id


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _kinds(world: dict[str, Any], session_id: UUID) -> list[str]:
    """The session's activity kinds in the order they were written (occurred_at, then the UUIDv7 id)."""
    with world["engine"].begin() as conn:
        rows = conn.execute(
            text(
                "SELECT kind FROM technician_activity WHERE session_id = :s "
                "ORDER BY occurred_at, activity_id"
            ),
            {"s": session_id},
        ).all()
    return [r.kind for r in rows]


def _status(world: dict[str, Any], session_id: UUID) -> str:
    with world["engine"].begin() as conn:
        value = conn.execute(
            text("SELECT status FROM support_sessions WHERE session_id = :s"), {"s": session_id}
        ).scalar_one()
    return str(value)


def test_request_logs_and_tells_the_managing_partners(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id, minutes=90)
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED"]
    with world["engine"].begin() as conn:
        message = conn.execute(
            text(
                "SELECT to_addresses, kind, body FROM outbox_messages "
                "WHERE related_id = :s AND subject = 'Support access requested'"
            ),
            {"s": session_id},
        ).one()
    assert message.kind == "OTHER"
    assert sorted(a.lower() for a in message.to_addresses) == world["partner_emails"]
    assert REASON in message.body
    with _admin(world) as admin:
        rows = admin.list("REQUESTED")
    ours = [r for r in rows if r.session_id == session_id]
    assert len(ours) == 1
    assert ours[0].requested_minutes == 90
    assert ours[0].technician_name.startswith("Sam Rivera")
    assert ours[0].reason == REASON


def test_request_checks_reason_and_minutes(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    with firm_session(world["engine"], world["firm_id"], None) as session:
        firm_id = world["firm_id"]
        assert _code(lambda: request_session(session, firm_id, technician_id, "too short", 60, T0)) == (
            "REASON_TOO_SHORT"
        )
        assert _code(lambda: request_session(session, firm_id, technician_id, REASON, 29, T0)) == (
            "INVALID_MINUTES"
        )
        assert _code(lambda: request_session(session, firm_id, technician_id, REASON, 481, T0)) == (
            "INVALID_MINUTES"
        )


def test_approve_by_a_managing_partner(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id, minutes=120)
    later = T0 + timedelta(minutes=5)
    with _admin(world, now=later) as admin:
        view = admin.approve(session_id, "Go ahead")
    assert view.status == "APPROVED"
    assert view.decided_by == world["partner"]
    assert view.decided_by_name
    assert view.starts_at == later
    assert view.expires_at == later + timedelta(minutes=120)
    assert view.decision_note == "Go ahead"
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED", "SUPPORT_APPROVED"]
    with firm_session(world["engine"], world["firm_id"], None) as session:
        found = active_session(session, world["firm_id"], technician_id, later + timedelta(minutes=1))
        assert found is not None
        assert found.session_id == session_id


def test_a_user_who_is_not_a_managing_partner_is_refused(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with _admin(world, "other") as admin:
        with pytest.raises(PermissionDenied) as caught:
            admin.approve(session_id)
        assert caught.value.code == "PERMISSION_DENIED"
        assert _code(lambda: admin.list()) == "PERMISSION_DENIED"
        assert _code(lambda: admin.deny(session_id, "no")) == "PERMISSION_DENIED"
        assert _code(lambda: admin.end(session_id)) == "PERMISSION_DENIED"
        assert _code(lambda: admin.activity()) == "PERMISSION_DENIED"
    assert _status(world, session_id) == "REQUESTED"


def test_view_audit_log_users_can_read_the_activity(world: dict[str, Any]) -> None:
    if world["bookkeeper"] is None:
        pytest.skip("no bookkeeper in the demo data")
    technician_id = _technician(world)
    _request(world, technician_id)
    with _admin(world, "bookkeeper") as admin:
        rows = admin.activity(limit=500, kind="SUPPORT_REQUESTED")
        assert rows
        assert all(r.kind == "SUPPORT_REQUESTED" for r in rows)
        assert _code(lambda: admin.approve(rows[0].session_id or UUID(int=0))) == "PERMISSION_DENIED"


def test_deny(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with _admin(world) as admin:
        assert _code(lambda: admin.deny(session_id, "  ")) == "NOTE_REQUIRED"
        view = admin.deny(session_id, "Not today")
        assert view.status == "DENIED"
        assert view.decision_note == "Not today"
        assert view.starts_at is None
        assert _code(lambda: admin.approve(session_id)) == "SESSION_NOT_REQUESTED"
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED", "SUPPORT_DENIED"]
    # A denied request no longer blocks a new one.
    assert _request(world, technician_id, T0 + timedelta(minutes=1)) != session_id


def test_end(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with _admin(world) as admin:
        assert _code(lambda: admin.end(session_id)) == "SESSION_NOT_APPROVED"
        admin.approve(session_id)
    ended_at = T0 + timedelta(minutes=10)
    with _admin(world, now=ended_at) as admin:
        view = admin.end(session_id)
        assert view.status == "ENDED"
        assert view.ended_at == ended_at
        assert view.ended_by == world["partner"]
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED", "SUPPORT_APPROVED", "SUPPORT_ENDED"]
    with firm_session(world["engine"], world["firm_id"], None) as session:
        assert active_session(session, world["firm_id"], technician_id, ended_at) is None


def test_an_approved_session_expires(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id, minutes=30)
    with _admin(world) as admin:
        admin.approve(session_id)
    with firm_session(world["engine"], world["firm_id"], None) as session:
        assert expire_due(session, world["firm_id"], T0 + timedelta(minutes=29)) == 0
    with firm_session(world["engine"], world["firm_id"], None) as session:
        found = active_session(session, world["firm_id"], technician_id, T0 + timedelta(minutes=29))
        assert found is not None
        assert active_session(session, world["firm_id"], technician_id, T0 + timedelta(minutes=31)) is None
    assert _status(world, session_id) == "EXPIRED"
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED", "SUPPORT_APPROVED", "SUPPORT_EXPIRED"]


def test_a_stale_request_expires_after_24_hours(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with firm_session(world["engine"], world["firm_id"], None) as session:
        assert expire_due(session, world["firm_id"], T0 + timedelta(hours=23)) == 0
    assert _status(world, session_id) == "REQUESTED"
    with _admin(world, now=T0 + timedelta(hours=25)) as admin:
        assert _code(lambda: admin.approve(session_id)) == "SESSION_NOT_REQUESTED"
    assert _status(world, session_id) == "EXPIRED"
    assert _kinds(world, session_id) == ["SUPPORT_REQUESTED", "SUPPORT_EXPIRED"]


def test_only_one_open_session_at_a_time(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    later = T0 + timedelta(minutes=1)
    firm_id = world["firm_id"]
    with firm_session(world["engine"], firm_id, None) as session:
        assert _code(lambda: request_session(session, firm_id, technician_id, REASON, 60, later)) == (
            "SESSION_ALREADY_OPEN"
        )
    with _admin(world) as admin:
        admin.approve(session_id)
    with firm_session(world["engine"], firm_id, None) as session:
        assert _code(lambda: request_session(session, firm_id, technician_id, REASON, 60, later)) == (
            "SESSION_ALREADY_OPEN"
        )
    # Another technician is not blocked.
    assert _request(world, _technician(world), later)


def test_activity_newest_first_with_filter(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with _admin(world, now=T0 + timedelta(minutes=2)) as admin:
        admin.approve(session_id)
    with _admin(world, now=T0 + timedelta(minutes=3)) as admin:
        admin.end(session_id)
    with _admin(world) as admin:
        rows = [r for r in admin.activity(limit=1000) if r.session_id == session_id]
        assert [r.kind for r in rows] == ["SUPPORT_ENDED", "SUPPORT_APPROVED", "SUPPORT_REQUESTED"]
        assert all(r.technician_id == technician_id for r in rows)
        assert rows[0].technician_name is not None
        only = admin.activity(limit=1000, kind="SUPPORT_APPROVED")
        assert only
        assert {r.kind for r in only} == {"SUPPORT_APPROVED"}
        assert len(admin.activity(limit=1)) == 1
        assert _code(lambda: admin.activity(kind="NOPE")) == "INVALID_KIND"


def test_activity_with_equal_timestamps_keeps_the_written_order(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    session_id = _request(world, technician_id)
    with _admin(world) as admin:
        admin.deny(session_id, "Not this week")
        rows = [r for r in admin.activity(limit=1000) if r.session_id == session_id]
    assert [r.kind for r in rows] == ["SUPPORT_DENIED", "SUPPORT_REQUESTED"]


def test_the_technician_lists_and_cancels_its_own_requests(world: dict[str, Any]) -> None:
    technician_id = _technician(world)
    first = _request(world, technician_id)
    firm_id = world["firm_id"]
    later = T0 + timedelta(minutes=1)
    other = _technician(world)
    with firm_session(world["engine"], firm_id, None) as session:
        assert _code(lambda: cancel_request(session, firm_id, other, first, later)) == (
            "SUPPORT_SESSION_NOT_FOUND"
        )
    with firm_session(world["engine"], firm_id, None) as session:
        view = cancel_request(session, firm_id, technician_id, first, later)
        assert view.status == "EXPIRED"
        assert _code(lambda: cancel_request(session, firm_id, technician_id, first, later)) == (
            "SESSION_NOT_REQUESTED"
        )
    assert _kinds(world, first) == ["SUPPORT_REQUESTED", "SUPPORT_EXPIRED"]
    second = _request(world, technician_id, T0 + timedelta(minutes=2))
    with firm_session(world["engine"], firm_id, None) as session:
        views = technician_sessions(session, firm_id, technician_id, T0 + timedelta(minutes=3))
    assert [v.session_id for v in views] == [second, first]
    assert all(v.technician_id == technician_id for v in views)
