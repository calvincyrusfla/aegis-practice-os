"""The demo generator, part 1 (docs/demo-edition.md sections 4 to 6 and 10)."""

from __future__ import annotations

import secrets
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.__main__ import main
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.demo.names import RESERVED_NAMES

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)

GENERATED_TABLES = (
    "firms",
    "users",
    "roles",
    "user_roles",
    "bank_accounts",
    "parties",
    "clients",
    "client_contacts",
    "matters",
    "matter_parties",
    "matter_team",
    "ethical_walls",
    "matter_events",
    "deadlines",
    "deadline_verifications",
    "deadline_changes",
    "calendar_events",
    "calendar_sync_log",
    "portal_accounts",
    "portal_activity",
    "filed_emails",
    "settlement_statements",
    "settlement_lines",
    "signature_requests",
    "ebilling_submissions",
)

RATES = {
    "Eleanor Vance": ("450.0000", "WM-900001"),
    "Thomas Whitcombe": ("425.0000", "WM-900002"),
    "Ruth Hale": ("425.0000", "WM-900003"),
    "Gerald Ashby": ("400.0000", "WM-900004"),
    "Daniel Okafor": ("300.0000", "WM-900005"),
    "Priya Raman": ("275.0000", "WM-900006"),
    "Samuel Brandt": ("250.0000", "WM-900007"),
    "Lucia Ferreira": ("250.0000", "WM-900008"),
    "Maya Chen": ("150.0000", None),
    "Jordan Pike": ("140.0000", None),
    "Rosa Delgado": ("140.0000", None),
    "Owen Marsh": ("95.0000", None),
}


@contextmanager
def fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_demo_{secrets.token_hex(4)}"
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
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


def _rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql)).all())


def _scalar(engine: Engine, sql: str) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql)).scalar_one()


def test_row_counts(generated: Engine) -> None:
    assert _scalar(generated, "SELECT count(*) FROM firms") == 1
    assert _scalar(generated, "SELECT count(*) FROM users") == 14
    assert _scalar(generated, "SELECT count(*) FROM clients") == 45
    assert _scalar(generated, "SELECT count(*) FROM matters") == 90
    assert _scalar(generated, "SELECT count(*) FROM bank_accounts") == 3


def test_deadline_tables_are_filled(generated: Engine) -> None:
    assert _scalar(generated, "SELECT count(*) FROM deadlines") == 155
    assert _scalar(generated, "SELECT count(*) FROM deadlines WHERE status = 'COMPLETE'") == 122
    assert _scalar(generated, "SELECT count(*) FROM matter_events WHERE event_type = 'TRIAL_DATE'") == 1
    assert _scalar(generated, "SELECT count(*) FROM deadline_changes") == 1
    assert _scalar(generated, "SELECT count(*) FROM calendar_events") >= 30
    total = _scalar(
        generated,
        "SELECT (SELECT count(*) FROM deadlines) + (SELECT count(*) FROM matter_events) "
        "+ (SELECT count(*) FROM calendar_events)",
    )
    assert _scalar(generated, "SELECT count(*) FROM calendar_sync_log") == total


def test_portal_tables_are_filled(generated: Engine) -> None:
    statuses = dict(_rows(generated, "SELECT status, count(*) FROM portal_accounts GROUP BY 1"))
    assert statuses == {"ACTIVE": 9, "INVITED": 3}
    assert _scalar(generated, "SELECT count(*) FROM portal_activity") > 9
    assert _scalar(generated, "SELECT count(*) FROM checkout_payments") == 0
    signals = _scalar(
        generated,
        "SELECT count(*) FROM activity_signals WHERE source = 'EMAIL' AND status = 'OPEN' "
        "AND (occurred_at AT TIME ZONE 'America/New_York')::date = "
        f"DATE '{ANCHOR.isoformat()}'",
    )
    assert signals > 0
    assert _scalar(generated, "SELECT count(*) FROM filed_emails WHERE signal_id IS NOT NULL") == signals
    assert _scalar(generated, "SELECT count(*) FROM filed_emails WHERE signal_id IS NULL") == 60
    addresses = [a for (a,) in _rows(generated, "SELECT from_address FROM filed_emails")]
    addresses += [a for (a,) in _rows(generated, "SELECT email FROM portal_accounts")]
    assert all(address.endswith("@example.com") for address in addresses)


def test_matters_by_practice_area_and_arrangement(generated: Engine) -> None:
    areas = dict(_rows(generated, "SELECT practice_area, count(*) FROM matters GROUP BY 1"))
    assert areas == {
        "General civil litigation": 24,
        "Commercial transactions": 20,
        "Estate and probate": 14,
        "Employment": 14,
        "Insurance defense": 12,
        "Personal injury": 4,
        "Pro bono": 2,
    }
    arrangements = dict(_rows(generated, "SELECT billing_arrangement, count(*) FROM matters GROUP BY 1"))
    assert arrangements == {"HOURLY": 74, "FLAT_FEE": 6, "HYBRID": 4, "CONTINGENCY": 4, "PRO_BONO": 2}


def test_users_rates_and_bar_numbers(generated: Engine) -> None:
    rows = {
        name: (rate, bar)
        for name, rate, bar in _rows(generated, "SELECT full_name, default_rate, bar_number FROM users")
    }
    for name, (rate, bar) in RATES.items():
        assert rows[name] == (Decimal(rate), bar)
    assert _scalar(generated, "SELECT count(*) FROM users WHERE is_timekeeper") == 12
    assert rows["Hannah Kerr"] == (None, None)
    assert rows["Victor Lund"] == (None, None)


def test_every_role_key_is_held(generated: Engine) -> None:
    held = {
        key
        for (key,) in _rows(
            generated,
            "SELECT r.role_key FROM user_roles ur JOIN roles r ON r.role_id = ur.role_id",
        )
    }
    assert held == {
        "MANAGING_PARTNER",
        "PARTNER",
        "OF_COUNSEL",
        "ASSOCIATE",
        "PARALEGAL",
        "LAW_CLERK",
        "BILLING_ADMIN",
        "BOOKKEEPER",
    }
    assert _scalar(generated, "SELECT count(*) FROM user_roles") == 14


def test_harborline_group(generated: Engine) -> None:
    sql = """
        SELECT count(*) FROM matters m
        JOIN clients c ON c.client_id = m.client_id
        WHERE c.legal_name = 'Harborline Mutual Insurance' AND m.practice_area = 'Insurance defense'
    """
    assert _scalar(generated, sql) == 12
    insurer = """
        SELECT count(DISTINCT mp.matter_id) FROM matter_parties mp
        JOIN parties p ON p.party_id = mp.party_id
        WHERE mp.role = 'INSURER' AND p.name = 'Harborline Mutual Insurance'
    """
    assert _scalar(generated, insurer) == 12
    insureds = """
        SELECT count(DISTINCT c.client_id) FROM matter_parties mp
        JOIN matters m ON m.matter_id = mp.matter_id
        JOIN parties p ON p.party_id = mp.party_id
        JOIN clients c ON c.legal_name = p.name
        WHERE mp.role = 'RELATED_ENTITY' AND m.practice_area = 'Insurance defense'
    """
    assert _scalar(generated, insureds) == 4
    claims = _rows(
        generated, "SELECT claim_number FROM matters WHERE practice_area = 'Insurance defense'"
    )
    assert all(claim.startswith("HM-") for (claim,) in claims)
    ap = """
        SELECT count(*) FROM client_contacts cc JOIN clients c ON c.client_id = cc.client_id
        WHERE c.legal_name = 'Harborline Mutual Insurance' AND cc.receives_invoices
    """
    assert _scalar(generated, ap) == 1


def test_ethical_wall(generated: Engine) -> None:
    rows = _rows(
        generated,
        """
        SELECT u.full_name, c.legal_name FROM ethical_walls w
        JOIN users u ON u.user_id = w.user_id
        JOIN matters m ON m.matter_id = w.matter_id
        JOIN clients c ON c.client_id = m.client_id
        """,
    )
    assert rows == [("Samuel Brandt", "Ostrander Marine Supply")]


def test_closed_matters(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT practice_area, closed_date FROM matters WHERE status = 'CLOSED' ORDER BY closed_date",
    )
    assert [(area, (ANCHOR - closed).days) for area, closed in rows] == [
        ("General civil litigation", 200),
        ("Estate and probate", 120),
        ("Commercial transactions", 35),
    ]
    assert _scalar(generated, "SELECT count(*) FROM matters WHERE closed_date IS NOT NULL") == 3


def test_numbers_and_dates(generated: Engine) -> None:
    assert _scalar(generated, "SELECT count(DISTINCT client_number) FROM clients") == 45
    assert _scalar(generated, "SELECT count(DISTINCT matter_number) FROM matters") == 90
    assert _scalar(generated, "SELECT count(*) FROM matters WHERE opened_date > DATE '2026-11-13'") == 0
    assert _scalar(generated, "SELECT count(*) FROM matters WHERE extract(isodow FROM opened_date) > 5") == 0
    day_one = _scalar(
        generated, "SELECT count(*) FROM clients WHERE created_at < TIMESTAMPTZ '2025-05-02 00:00-04'"
    )
    assert day_one >= 30


def test_unique_client_names_and_fictional_contact_data(generated: Engine) -> None:
    names = [name for (name,) in _rows(generated, "SELECT legal_name FROM clients")]
    assert len(names) == len(set(names))
    emails = [e for (e,) in _rows(generated, "SELECT email FROM client_contacts")]
    emails += [e for (e,) in _rows(generated, "SELECT email FROM users")]
    assert emails
    assert all(email.endswith("@example.com") for email in emails)
    phones = [p for (p,) in _rows(generated, "SELECT phone FROM client_contacts")]
    assert phones
    assert all(phone.startswith("(555) 555-01") and len(phone) == 14 for phone in phones)


def test_reserved_names_not_generated_twice(generated: Engine) -> None:
    party_names = Counter(name for (name,) in _rows(generated, "SELECT name FROM parties"))
    client_names = Counter(name for (name,) in _rows(generated, "SELECT legal_name FROM clients"))
    for name in RESERVED_NAMES:
        assert client_names[name] <= 1
    fixed_clients = {
        "Harborline Mutual Insurance",
        "Linden Row Properties",
        "Ostrander Marine Supply",
        "Pellmont Builders, Inc.",
    }
    for name in fixed_clients:
        assert client_names[name] == 1
        assert party_names[name] == 1
    # Reserved names that are not fixed clients never appear as generated parties or clients.
    for name in set(RESERVED_NAMES) - fixed_clients:
        assert party_names[name] == 0
        assert client_names[name] == 0


def test_second_anchor_generates(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as engine:
        summary = generate(engine, seed=2026, anchor=date(2026, 11, 30))
        assert summary.counts["clients"] == 45
        assert summary.counts["matters"] == 90
        assert summary.counts["deadlines"] == 155
        assert summary.counts["calendar_sync_log"] == (
            summary.counts["deadlines"]
            + summary.counts["matter_events"]
            + summary.counts["calendar_events"]
        )
        latest = _scalar(engine, "SELECT max(opened_date) FROM matters")
        assert latest <= date(2026, 11, 30)


def _dump(engine: Engine) -> dict[str, list[tuple[Any, ...]]]:
    dump: dict[str, list[tuple[Any, ...]]] = {}
    with engine.connect() as connection:
        for table in GENERATED_TABLES:
            columns = [
                name
                for (name,) in connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :t "
                        "AND column_name NOT IN ('created_at', 'updated_at') ORDER BY column_name"
                    ),
                    {"t": table},
                )
            ]
            rows = connection.execute(text(f'SELECT {", ".join(columns)} FROM "{table}"')).all()
            dump[table] = sorted(tuple(str(value) for value in row) for row in rows)
    return dump


def test_determinism_and_seed_changes_names(pg_admin_url: str) -> None:
    with (
        fresh_engine(pg_admin_url) as first,
        fresh_engine(pg_admin_url) as second,
        fresh_engine(pg_admin_url) as third,
    ):
        generate(first, seed=2026, anchor=ANCHOR)
        generate(second, seed=2026, anchor=ANCHOR)
        generate(third, seed=7, anchor=ANCHOR)
        assert _dump(first) == _dump(second)
        names_first = {name for (name,) in _rows(first, "SELECT legal_name FROM clients")}
        names_third = {name for (name,) in _rows(third, "SELECT legal_name FROM clients")}
        assert names_first != names_third


def test_reset_refuses_in_production(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AEGIS_EDITION", "production")
    monkeypatch.setenv("AEGIS_DATABASE_URL", "postgresql+psycopg://aegis:aegis@localhost:1/none")
    code = main(["demo", "reset", "--seed", "2026", "--anchor", "2026-11-13"])
    assert code == 2
    assert "DEMO_ONLY" in capsys.readouterr().err
