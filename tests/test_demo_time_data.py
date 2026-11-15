"""Demo time data (docs/demo-edition.md section 7.3)."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.core.money import amount_for_minutes
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.people import PEOPLE, build_people
from aegis.demo.time_data import (
    FIRM_STANDARD_SET,
    HARBORLINE_SET,
    S4_OVERRIDE_REASON,
    TIMER_NARRATIVE,
    _matter_infos,
    _timekeepers,
)
from aegis.demo.time_patterns import plan_suggestions, plan_time
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

SEED = 2026
CALENDAR = DemoCalendar(ANCHOR)


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


def _rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql)).all())


def _plans() -> tuple[list[Any], list[Any]]:
    people = build_people(SEED, CALENDAR)
    clients = build_clients(SEED, CALENDAR, people)
    infos, _ = _matter_infos(people, clients)
    keepers = _timekeepers()
    return plan_time(SEED, CALENDAR, keepers, infos), plan_suggestions(SEED, CALENDAR, keepers, infos)


def test_entries_match_plan(generated: Engine) -> None:
    plans, _ = _plans()
    initials = {user_id: init for init, user_id in build_people(SEED, CALENDAR).user_ids.items()}
    # The fee-cap matter is thinned on purpose, so its count differs from the plan's.
    cap_number = _rows(generated, "SELECT matter_number FROM matters WHERE fee_cap_amount IS NOT NULL")[0][0]
    plans = [p for p in plans if p.matter != cap_number]
    expected = Counter((p.timekeeper, p.entry_date) for p in plans)
    actual = Counter(
        (initials[user_id], day)
        for user_id, day in _rows(
            generated,
            "SELECT t.timekeeper_id, t.entry_date FROM time_entries t JOIN matters m USING (matter_id)"
            f" WHERE m.matter_number <> '{cap_number}'",
        )
    )
    assert actual == expected
    released_sql = (
        "SELECT count(*) FROM time_entries t JOIN matters m USING (matter_id)"
        f" WHERE m.matter_number <> '{cap_number}' AND t.status IN ('RELEASED', 'BILLED')"
    )
    released = _rows(generated, released_sql)[0][0]
    assert released == sum(1 for p in plans if p.released)
    drafts_sql = (
        "SELECT count(*) FROM time_entries t JOIN matters m USING (matter_id)"
        f" WHERE m.matter_number <> '{cap_number}' AND t.status = 'DRAFT'"
    )
    drafts = _rows(generated, drafts_sql)[0][0]
    assert drafts == sum(1 for p in plans if not p.released)


def test_fee_cap_released_fees(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT sum(t.amount) FROM time_entries t JOIN matters m USING (matter_id)"
        " WHERE m.fee_cap_amount IS NOT NULL AND t.status IN ('RELEASED', 'BILLED')",
    )
    assert rows == [(Decimal("23500.00"),)]


def test_amount_consistency(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT billable_minutes, rate, amount, rate_source, rounding, is_billable FROM time_entries"
        " WHERE status IN ('RELEASED', 'BILLED')",
    )
    assert rows
    non_billable_minutes: list[int] = []
    for minutes, rate, amount, source, rounding, is_billable in rows:
        assert rate is not None and source is not None and rounding is not None
        if is_billable:
            assert amount == amount_for_minutes(minutes, rate)
        else:
            # Non-billable time keeps its rounded minutes (hours worked); only the amount is zero.
            assert amount == Decimal("0.00")
            non_billable_minutes.append(minutes)
    assert non_billable_minutes and any(m > 0 for m in non_billable_minutes)


def test_drafts_and_suggestions(generated: Engine) -> None:
    _, suggestions = _plans()
    draft_days = {
        d for (d,) in _rows(generated, "SELECT DISTINCT entry_date FROM time_entries WHERE status = 'DRAFT'")
    }
    assert draft_days == {CALENDAR.offset(-1), CALENDAR.A}
    priced = "SELECT count(*) FROM time_entries WHERE status = 'DRAFT' AND amount IS NOT NULL"
    assert _rows(generated, priced)[0][0] == 0
    signals = _rows(generated, "SELECT title, status FROM activity_signals")
    assert Counter(t for t, _ in signals) == Counter(s.title for s in suggestions)
    assert {s for _, s in signals} == {"OPEN"}


def test_billing_settings(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT s.rounding_increment_minutes, s.minimum_minutes, s.ledes_format, g.name, c.legal_name"
        " FROM client_billing_settings s JOIN guideline_sets g ON g.set_id = s.guideline_set_id"
        " JOIN clients c ON c.client_id = s.client_id",
    )
    assert len(rows) == _rows(generated, "SELECT count(*) FROM clients")[0][0]
    harborline = [r for r in rows if r[3] == HARBORLINE_SET]
    assert len(harborline) == 5
    assert all(r[0] == 6 and r[2] == "LEDES_1998B" for r in harborline)
    longer = [r for r in rows if r[0] == 15]
    assert len(longer) == 8
    assert sum(1 for r in longer if r[1] == 15) == 2
    others = [r for r in rows if r[0] == 6 and r[3] == FIRM_STANDARD_SET]
    assert len(others) == len(rows) - 5 - 8


def test_rate_rules(generated: Engine) -> None:
    rows = _rows(generated, "SELECT scope, timekeeper_id FROM rate_rules")
    assert {s for s, _ in rows} == {"FIRM"}
    assert len(rows) == sum(1 for p in PEOPLE if p.is_timekeeper)


def test_s4_entries(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT status, override_reason, guideline_flags FROM time_entries"
        " WHERE override_reason IS NOT NULL",
    )
    assert len(rows) == 4
    for status, reason, flags in rows:
        assert status in ("RELEASED", "BILLED")
        assert reason == S4_OVERRIDE_REASON
        assert any(f["severity"] == "BLOCK" for f in flags)


def test_running_timer(generated: Engine) -> None:
    rows = _rows(
        generated,
        "SELECT t.state, t.narrative, u.full_name FROM timers t JOIN users u USING (user_id)",
    )
    assert rows == [("RUNNING", TIMER_NARRATIVE, "Eleanor Vance")]


def test_determinism_and_reset_time(pg_admin_url: str) -> None:
    dump = (
        "SELECT entry_id, matter_id, entry_date, billable_minutes, rate, amount, narrative, status"
        " FROM time_entries ORDER BY entry_id"
    )
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        started = time.perf_counter()
        generate(first, seed=SEED, anchor=ANCHOR)
        elapsed = time.perf_counter() - started
        generate(second, seed=SEED, anchor=ANCHOR)
        print(f"demo generate took {elapsed:.1f} seconds")
        assert elapsed < 60
        assert _rows(first, dump) == _rows(second, dump)
        for table in ("activity_signals", "timers", "rate_rules", "client_billing_settings"):
            sql = f"SELECT * FROM {table} ORDER BY 1"
            assert _rows(first, sql) == _rows(second, sql)
