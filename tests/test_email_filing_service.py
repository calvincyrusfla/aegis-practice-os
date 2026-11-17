"""Email filing service: preview, file, duplicates, walls and permissions.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.auth.permissions import Permission
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.email_filing.service import EmailFiling
from aegis.errors import AegisError
from aegis.tenancy import firm_session
from aegis.time.review import ReviewService
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
SENT_ON = date(2026, 11, 9)


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_email_filing_{secrets.token_hex(4)}"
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
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
            rows = conn.execute(
                text(
                    "SELECT m.matter_id, m.matter_number, coalesce(c.display_name, c.legal_name) AS client, "
                    "(SELECT min(cc.email::text) FROM client_contacts cc WHERE cc.client_id = c.client_id "
                    "AND cc.email IS NOT NULL) AS email "
                    "FROM matters m JOIN clients c ON c.client_id = m.client_id "
                    "WHERE NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
                    "ORDER BY m.matter_number"
                )
            ).all()
        usable = [r for r in rows if r.email]
        yield {"engine": engine, "firm_id": firm_id, "users": users, "rows": usable}


@contextmanager
def _as(world: dict[str, Any], name: str = "Eleanor Vance") -> Iterator[EmailFiling]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield EmailFiling(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _eml(
    subject: str,
    *,
    sender: str = "someone@example.invalid",
    message_id: str = "<m1@example.invalid>",
    body: str = "Please see the attached draft and let me know.",
) -> bytes:
    return (
        f"From: Pat Sender <{sender}>\r\n"
        "To: Eleanor Vance <eleanor@example.invalid>\r\n"
        f"Subject: {subject}\r\n"
        "Date: Mon, 09 Nov 2026 10:00:00 -0500\r\n"
        f"Message-ID: {message_id}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n\r\n"
        f"{body}\r\n"
    ).encode()


def test_preview_by_number_address_and_client_name(world: dict[str, Any]) -> None:
    target = world["rows"][0]
    with _as(world) as svc:
        _, by_number = svc.preview(_eml(f"Update [{target.matter_number}]"))
        assert by_number[0].matter_id == target.matter_id
        assert by_number[0].reason == "MATTER_NUMBER"

        _, by_address = svc.preview(_eml("Hello", sender=target.email))
        assert target.matter_id in {m.matter_id for m in by_address}
        assert {m.reason for m in by_address} == {"ADDRESS"}

        parsed, by_name = svc.preview(_eml(f"Question from {target.client}"))
        assert parsed.subject == f"Question from {target.client}"
        assert target.matter_id in {m.matter_id for m in by_name}
        assert {m.reason for m in by_name} == {"CLIENT_NAME"}


def test_file_creates_email_and_review_signal(world: dict[str, Any]) -> None:
    target = world["rows"][0]
    subject = f"Filing check [{target.matter_number}]"
    with _as(world) as svc:
        view = svc.file(target.matter_id, _eml(subject, message_id="<file1@example.invalid>"))
        assert view.subject == subject
        assert view.signal_id is not None
        assert [e.email_id for e in svc.list_for_matter(target.matter_id)] == [view.email_id]
        assert svc.get(view.email_id).body_text.startswith("Please see")

        review = ReviewService(svc.session, svc.user).day(SENT_ON)
        mine = [s for s in review.suggestions if s.signal_id == view.signal_id]
        assert len(mine) == 1
        assert mine[0].source == "EMAIL"
        assert mine[0].title == f"Email: {subject}"
        assert mine[0].measured_minutes == 6
        assert mine[0].suggested_narrative == f"Review email from Pat Sender re: {subject}"
        assert mine[0].matter_id == target.matter_id


def test_duplicate_refused(world: dict[str, Any]) -> None:
    target = world["rows"][0]
    data = _eml("Duplicate", message_id="<dup@example.invalid>")
    with _as(world) as svc:
        svc.file(target.matter_id, data)
        assert _code(lambda: svc.file(target.matter_id, data)) == "EMAIL_ALREADY_FILED"


def test_unreadable_refused(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        assert _code(lambda: svc.preview(b"not an email")) == "EMAIL_UNREADABLE"


def test_walled_matter_refused(world: dict[str, Any]) -> None:
    walled = world["rows"][1]
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Email filing test setup', true)"))
        conn.execute(
            text(
                "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                "VALUES (:f, :m, :u, 'Test wall', :u)"
            ),
            {"f": world["firm_id"], "m": walled.matter_id, "u": world["users"]["Eleanor Vance"]},
        )
    with _as(world) as svc:
        assert _code(lambda: svc.file(walled.matter_id, _eml("Walled", message_id="<w@x.invalid>"))) == (
            "PERMISSION_DENIED"
        )
        _, matches = svc.preview(_eml(f"Re [{walled.matter_number}]"))
        assert walled.matter_id not in {m.matter_id for m in matches}


def test_role_without_record_time_refused(world: dict[str, Any]) -> None:
    target = world["rows"][0]
    with _as(world) as svc:
        svc.user = replace(svc.user, permissions=svc.user.permissions - {Permission.record_time})
        assert _code(lambda: svc.preview(_eml("Hi"))) == "PERMISSION_DENIED"
        data = _eml("Hi", message_id="<np@example.invalid>")
        assert _code(lambda: svc.file(target.matter_id, data)) == "PERMISSION_DENIED"
