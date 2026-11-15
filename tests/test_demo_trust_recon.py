"""Demo trust reconciliations: simulated statements and signed-off three-way reconciliations."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.demo.dates import DemoCalendar, add_months, local_instant, month_end
from aegis.demo.generate import generate
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
LATE_ANCHOR = date(2026, 11, 30)


def _rows(engine: Engine, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params or {}).all())


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


@pytest.fixture(scope="module")
def generated_late(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=LATE_ANCHOR)
        yield engine


def _months(calendar: DemoCalendar) -> list[date]:
    months = []
    current = calendar.H
    while current <= calendar.M1:
        months.append(current)
        current = add_months(current, 1)
    return months


def _check_statements(engine: Engine, calendar: DemoCalendar) -> None:
    accounts = [r[0] for r in _rows(engine, "SELECT bank_account_id FROM bank_accounts WHERE kind = 'TRUST'")]
    assert accounts
    months = _months(calendar)
    for account in accounts:
        statements = _rows(
            engine,
            "SELECT statement_id, period_start, period_end, opening_balance, closing_balance, source "
            "FROM bank_statements WHERE bank_account_id = :a ORDER BY period_start",
            {"a": account},
        )
        assert [s.period_start for s in statements] == months
        previous = Decimal("0.00")
        for s in statements:
            assert s.source == "SIMULATED"
            assert s.period_end == month_end(s.period_start)
            assert s.opening_balance == previous
            total = _rows(
                engine,
                "SELECT COALESCE(sum(amount), 0) FROM bank_statement_lines WHERE statement_id = :s",
                {"s": s.statement_id},
            )[0][0]
            assert s.opening_balance + total == s.closing_balance
            previous = s.closing_balance


def _check_reconciliations(engine: Engine, calendar: DemoCalendar) -> None:
    recs = _rows(
        engine,
        "SELECT r.*, v.full_name AS signer, s.closing_balance "
        "FROM trust_reconciliations r JOIN bank_statements s USING (statement_id) "
        "JOIN users v ON v.user_id = r.signed_off_by ORDER BY r.bank_account_id, r.period_end",
    )
    statements = _rows(engine, "SELECT count(*) FROM bank_statements")[0][0]
    assert len(recs) == statements == len(_months(calendar)) * len(
        _rows(engine, "SELECT 1 FROM bank_accounts WHERE kind = 'TRUST'")
    )
    for r in recs:
        assert r.status == "SIGNED_OFF"
        assert r.difference == Decimal("0.00")
        assert r.signer == "Victor Lund"
        assert r.bank_balance == r.closing_balance
        first = r.period_end.replace(day=1)
        sign_day = add_months(first, 1).replace(day=10)
        if first == calendar.M1 and calendar.A < sign_day:
            sign_day = calendar.A
        assert r.signed_off_at == local_instant(sign_day, 16, 0)
        assert r.created_at == local_instant(sign_day, 15, 0)
        journal = _rows(
            engine,
            "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries "
            "WHERE bank_account_id = :a AND transaction_date <= :e",
            {"a": r.bank_account_id, "e": r.period_end},
        )[0][0]
        assert r.journal_balance == journal
        per_matter = _rows(
            engine,
            "SELECT sum(amount) FROM trust_ledger_entries "
            "WHERE bank_account_id = :a AND transaction_date <= :e GROUP BY matter_id",
            {"a": r.bank_account_id, "e": r.period_end},
        )
        assert r.client_ledger_total == sum((p[0] for p in per_matter), Decimal("0.00"))
        assert r.adjusted_bank_balance == r.bank_balance + r.outstanding_deposits - r.outstanding_checks


def _check_matching(engine: Engine, calendar: DemoCalendar) -> None:
    # Every ledger entry the bank posted is matched exactly once, to a line of the right amount.
    bad = _rows(
        engine,
        "SELECT l.line_id FROM bank_statement_lines l JOIN trust_ledger_entries e "
        "ON e.entry_id = l.matched_entry_id WHERE e.amount <> l.amount OR l.posted_on < e.transaction_date",
    )
    assert bad == []
    unmatched = _rows(engine, "SELECT 1 FROM bank_statement_lines WHERE matched_entry_id IS NULL")
    assert unmatched == []
    # Entries the bank had not posted by a month end are outstanding there and matched later.
    outstanding = _rows(
        engine,
        "SELECT 1 FROM trust_reconciliations WHERE outstanding_deposits <> 0 OR outstanding_checks <> 0",
    )
    assert outstanding
    # The latest month shows a deposit and a check in transit on the IOLTA account.
    latest = _rows(
        engine,
        "SELECT r.outstanding_deposits, r.outstanding_checks, r.difference, r.status "
        "FROM trust_reconciliations r JOIN bank_accounts k USING (bank_account_id) "
        "WHERE k.trust_type = 'IOLTA' AND r.period_end = :e",
        {"e": month_end(calendar.M1)},
    )
    assert len(latest) == 1
    assert latest[0].outstanding_deposits > 0 and latest[0].outstanding_checks > 0
    assert latest[0].difference == Decimal("0.00") and latest[0].status == "SIGNED_OFF"


@pytest.mark.parametrize("which", ["generated", "generated_late"])
def test_trust_recon(which: str, request: pytest.FixtureRequest) -> None:
    engine: Engine = request.getfixturevalue(which)
    calendar = DemoCalendar(ANCHOR if which == "generated" else LATE_ANCHOR)
    _check_statements(engine, calendar)
    _check_reconciliations(engine, calendar)
    _check_matching(engine, calendar)


def _table(engine: Engine, table: str) -> list[tuple[str, ...]]:
    columns = [
        name
        for (name,) in _rows(
            engine,
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
            "AND table_name = :table AND column_name <> 'updated_at' ORDER BY column_name",
            {"table": table},
        )
    ]
    rows = _rows(engine, f"SELECT {', '.join(columns)} FROM {table}")
    return sorted(tuple(str(value) for value in row) for row in rows)


def test_determinism(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        for table in ("bank_statements", "bank_statement_lines", "trust_reconciliations"):
            assert _table(first, table) == _table(second, table), table
            assert _table(first, table), table
