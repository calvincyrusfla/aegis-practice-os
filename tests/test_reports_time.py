"""Time reports on the demo data: time_detail, time_summary and productivity (docs/reports.md 1-3)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text

from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.reports.model import ReportFilters, ReportResult
from aegis.reports.time_reports import (
    DAILY_TARGET_MINUTES,
    GROUP_BY_CHOICES,
    PRODUCTIVITY_COLUMNS,
    TIME_DETAIL_COLUMNS,
    TIME_SUMMARY_COLUMNS,
    firm_work_days,
    productivity,
    time_detail,
    time_summary,
)
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser, load_session_user
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

OCT_FROM = date(2026, 10, 1)
OCT_TO = date(2026, 10, 31)
OCTOBER = ReportFilters(date_from=OCT_FROM, date_to=OCT_TO)
PARTNER = "Eleanor Vance"
ASSOCIATE = "Samuel Brandt"
WALLED_CLIENT = "Ostrander Marine Supply"

# Independent SQL: released and billed October entries outside the walls of :viewer.
_BASE = """
    FROM time_entries te
    JOIN matters m ON m.matter_id = te.matter_id
    JOIN users u ON u.user_id = te.timekeeper_id
    WHERE te.status IN ('RELEASED', 'BILLED')
      AND te.entry_date BETWEEN :date_from AND :date_to
      AND NOT EXISTS (
          SELECT 1 FROM ethical_walls w WHERE w.matter_id = te.matter_id AND w.user_id = :viewer
      )
      AND (CAST(:only AS uuid) IS NULL OR te.timekeeper_id = CAST(:only AS uuid))
"""
_TOTALS_SQL = (
    "SELECT count(*), "
    "COALESCE(sum(te.actual_minutes), 0), "
    "COALESCE(sum(CASE WHEN te.is_billable THEN te.billable_minutes ELSE 0 END), 0), "
    "COALESCE(sum(CASE WHEN te.is_billable THEN round(te.billable_minutes * te.rate / 60, 2) "
    "ELSE 0 END), 0), "
    "COALESCE(sum(CASE WHEN te.is_billable THEN round(te.billable_minutes * u.default_rate / 60, 2) "
    "ELSE 0 END), 0)" + _BASE
)


# ------------------------------------------------------------ typed cell helpers


def _int(value: object) -> int:
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _dec(value: object) -> Decimal:
    assert isinstance(value, Decimal)
    return value


def _str(value: object) -> str:
    assert isinstance(value, str)
    return value


def _date(value: object) -> date:
    assert isinstance(value, date)
    return value


def _ratio(numerator: int, denominator: int) -> Decimal:
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _totals(result: ReportResult) -> dict[str, object]:
    assert result.totals is not None
    return dict(result.totals)


# ------------------------------------------------------------ fixtures


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.connect() as conn:
            firm_id = conn.execute(text("SELECT firm_id FROM firms")).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
            walled = conn.execute(
                text(
                    "SELECT m.matter_id, m.matter_number FROM ethical_walls w "
                    "JOIN matters m ON m.matter_id = w.matter_id "
                    "JOIN clients c ON c.client_id = m.client_id "
                    "JOIN users u ON u.user_id = w.user_id "
                    "WHERE u.full_name = :name AND c.legal_name = :client"
                ),
                {"name": ASSOCIATE, "client": WALLED_CLIENT},
            ).all()
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "users": users,
            "walled_numbers": [row.matter_number for row in walled],
            "walled_ids": [row.matter_id for row in walled],
        }


@contextmanager
def _as(world: dict[str, Any], name: str) -> Iterator[tuple[Any, SessionUser]]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield session, user


def _sql_totals(world: dict[str, Any], viewer: str, only: str | None = None) -> tuple[Any, ...]:
    params = {
        "date_from": OCT_FROM,
        "date_to": OCT_TO,
        "viewer": world["users"][viewer],
        "only": str(world["users"][only]) if only else None,
    }
    with world["engine"].connect() as conn:
        return tuple(conn.execute(text(_TOTALS_SQL), params).one())


# ------------------------------------------------------------ pure helpers


def test_firm_work_days_october_2026() -> None:
    assert firm_work_days(OCT_FROM, OCT_TO) == 22
    # Thanksgiving 2026 is 26 Nov.
    assert firm_work_days(date(2026, 11, 23), date(2026, 11, 27)) == 4


# ------------------------------------------------------------ time_detail


def test_time_detail_columns_sort_and_totals(world: dict[str, Any]) -> None:
    with _as(world, PARTNER) as (session, user):
        result = time_detail(session, user, OCTOBER)
    assert result.key == "time_detail"
    assert result.columns == TIME_DETAIL_COLUMNS
    assert [c.key for c in result.columns] == [
        "entry_date", "timekeeper", "client", "matter_number", "narrative",
        "task_code", "billable_minutes", "rate", "amount", "status",
    ]
    count, _worked, billable, amount, _standard = _sql_totals(world, PARTNER)
    assert count > 0
    assert len(result.rows) == count
    totals = _totals(result)
    assert set(totals) == {"billable_minutes", "amount"}
    assert totals["billable_minutes"] == billable
    assert _dec(totals["amount"]) == Decimal(amount)
    assert sum(_int(r["billable_minutes"]) for r in result.rows) == billable
    assert sum((_dec(r["amount"]) for r in result.rows), Decimal(0)) == Decimal(amount)

    keys = [
        (_date(r["entry_date"]), _str(r["timekeeper"]), _str(r["matter_number"])) for r in result.rows
    ]
    assert keys == sorted(keys)
    for row in result.rows:
        assert row["status"] in ("RELEASED", "BILLED")
        assert OCT_FROM <= _date(row["entry_date"]) <= OCT_TO
        code = row["task_code"]
        assert code is None or (isinstance(code, str) and code.strip() == code and code)


def test_time_detail_associate_sees_only_own_rows(world: dict[str, Any]) -> None:
    with _as(world, ASSOCIATE) as (session, user):
        result = time_detail(session, user, OCTOBER)
    assert result.rows
    assert all(_str(r["timekeeper"]) == ASSOCIATE for r in result.rows)
    count, _worked, billable, amount, _standard = _sql_totals(world, ASSOCIATE, only=ASSOCIATE)
    assert len(result.rows) == count
    totals = _totals(result)
    assert totals["billable_minutes"] == billable
    assert _dec(totals["amount"]) == Decimal(amount)
    assert result.notes


def test_associate_never_sees_the_walled_matter(world: dict[str, Any]) -> None:
    walled = set(world["walled_numbers"])
    assert walled
    with _as(world, ASSOCIATE) as (session, user):
        detail = time_detail(session, user, OCTOBER)
        by_matter = time_summary(session, user, ReportFilters(OCT_FROM, OCT_TO, group_by="matter"))
        filtered = time_detail(
            session, user, ReportFilters(OCT_FROM, OCT_TO, matter_ids=tuple(world["walled_ids"]))
        )
    assert not {_str(r["matter_number"]) for r in detail.rows} & walled
    assert not {_str(r["group_key"]) for r in by_matter.rows} & walled
    assert filtered.rows == ()
    # The walled matter's number must not leak through the filter description either.
    assert not any(number in filtered.filters_text() for number in walled)


def test_permission_and_filter_errors(world: dict[str, Any]) -> None:
    with _as(world, "Maya Chen") as (session, user):
        with pytest.raises(AegisError) as caught:
            time_detail(session, user, OCTOBER)
    assert caught.value.code == "PERMISSION_DENIED"
    with _as(world, PARTNER) as (session, user):
        with pytest.raises(AegisError) as missing:
            time_detail(session, user, ReportFilters(date_from=OCT_FROM))
        with pytest.raises(AegisError) as group:
            time_summary(session, user, OCTOBER)
    assert missing.value.code == "REPORT_DATES_REQUIRED"
    assert group.value.code == "REPORT_GROUP_BY_INVALID"


def test_bookkeeper_without_own_time_sees_no_rows(world: dict[str, Any]) -> None:
    with _as(world, "Victor Lund") as (session, user):
        result = time_detail(session, user, OCTOBER)
    assert result.rows == ()
    assert _totals(result) == {"billable_minutes": 0, "amount": Decimal("0.00")}


# ------------------------------------------------------------ time_summary


@pytest.mark.parametrize("group_by", GROUP_BY_CHOICES)
def test_time_summary_totals_match_detail_and_sql(world: dict[str, Any], group_by: str) -> None:
    filters = ReportFilters(OCT_FROM, OCT_TO, group_by=group_by)
    with _as(world, PARTNER) as (session, user):
        result = time_summary(session, user, filters)
        detail = time_detail(session, user, OCTOBER)
    assert result.columns[1:] == TIME_SUMMARY_COLUMNS
    assert result.columns[0].key == "group_label"
    assert "group_key" not in {c.key for c in result.columns}
    _count, worked, billable, amount, standard = _sql_totals(world, PARTNER)
    totals = _totals(result)
    assert set(totals) == {
        "worked_minutes", "billable_minutes", "non_billable_minutes", "standard_value", "billed_value",
    }
    assert totals["worked_minutes"] == worked
    assert totals["billable_minutes"] == billable == _totals(detail)["billable_minutes"]
    assert totals["non_billable_minutes"] == worked - billable
    assert _dec(totals["billed_value"]) == Decimal(amount) == _dec(_totals(detail)["amount"])
    # The demo's firm rate rules equal each timekeeper's default rate.
    assert _dec(totals["standard_value"]) == Decimal(standard)

    assert sum(_int(r["worked_minutes"]) for r in result.rows) == worked
    assert sum((_dec(r["billed_value"]) for r in result.rows), Decimal(0)) == Decimal(amount)
    for row in result.rows:
        difference = _int(row["worked_minutes"]) - _int(row["billable_minutes"])
        assert _int(row["non_billable_minutes"]) == difference
    keys = [(_str(r["group_label"]), _str(r["group_key"])) for r in result.rows]
    assert keys == sorted(keys)
    assert len({k for _label, k in keys}) == len(keys)


def test_time_summary_matter_labels_and_own_rows(world: dict[str, Any]) -> None:
    with _as(world, ASSOCIATE) as (session, user):
        result = time_summary(session, user, ReportFilters(OCT_FROM, OCT_TO, group_by="timekeeper"))
        by_matter = time_summary(session, user, ReportFilters(OCT_FROM, OCT_TO, group_by="matter"))
    assert [_str(r["group_label"]) for r in result.rows] == [ASSOCIATE]
    assert result.rows[0]["group_key"] == str(world["users"][ASSOCIATE])
    for row in by_matter.rows:
        assert _str(row["group_label"]).startswith(_str(row["group_key"]) + " ")


def test_filters_describe_uses_names(world: dict[str, Any]) -> None:
    associate: UUID = world["users"][ASSOCIATE]
    filters = ReportFilters(OCT_FROM, OCT_TO, timekeeper_ids=(associate,))
    with _as(world, PARTNER) as (session, user):
        result = time_detail(session, user, filters)
    assert result.filters_text() == f"1 Oct 2026 to 31 Oct 2026, timekeeper {ASSOCIATE}"
    assert all(_str(r["timekeeper"]) == ASSOCIATE for r in result.rows)


# ------------------------------------------------------------ productivity


def test_productivity_rows_and_totals(world: dict[str, Any]) -> None:
    with _as(world, PARTNER) as (session, user):
        result = productivity(session, user, OCTOBER)
    assert result.columns == PRODUCTIVITY_COLUMNS
    target = 22 * DAILY_TARGET_MINUTES
    names = [_str(r["timekeeper"]) for r in result.rows]
    assert names == sorted(names)
    assert PARTNER in names and ASSOCIATE in names
    assert "Victor Lund" not in names
    for row in result.rows:
        assert row["work_days"] == 22
        assert row["target_hours"] == target
        worked = _int(row["worked_hours"])
        billable = _int(row["billable_hours"])
        if worked:
            assert _dec(row["billable_pct"]) == _ratio(billable, worked)
            assert _dec(row["avg_days_to_release"]) >= 0
        else:
            assert row["billable_pct"] is None
    _count, worked_sql, billable_sql, _amount, _standard = _sql_totals(world, PARTNER)
    totals = _totals(result)
    assert "work_days" not in totals
    assert totals["target_hours"] == target * len(result.rows)
    assert totals["worked_hours"] == worked_sql
    assert totals["billable_hours"] == billable_sql
    assert _dec(totals["target_pct"]) == _ratio(int(billable_sql), target * len(result.rows))
    assert _dec(totals["billable_pct"]) == _ratio(int(billable_sql), int(worked_sql))


def test_productivity_associate_sees_only_self(world: dict[str, Any]) -> None:
    with _as(world, ASSOCIATE) as (session, user):
        result = productivity(session, user, OCTOBER)
    assert [_str(r["timekeeper"]) for r in result.rows] == [ASSOCIATE]
    _count, worked, billable, _amount, _standard = _sql_totals(world, ASSOCIATE, only=ASSOCIATE)
    assert result.rows[0]["worked_hours"] == worked
    assert result.rows[0]["billable_hours"] == billable
