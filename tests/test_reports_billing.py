"""billing_register, realization and collections against a demo-generated database."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from aegis.auth.permissions import Permission
from aegis.demo.generate import generate
from aegis.errors import AegisError, PermissionDenied
from aegis.reports.billing_reports import billing_register, collections, realization
from aegis.reports.model import ReportFilters
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser, load_session_user
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

SEED = 2026
WIDE = ReportFilters(date_from=date(2000, 1, 1), date_to=date(2100, 1, 1))


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        with engine.begin() as conn:
            firm_id = conn.execute(text("SELECT firm_id FROM firms LIMIT 1")).scalar_one()
            ids = [r.user_id for r in conn.execute(text("SELECT user_id FROM users ORDER BY full_name"))]
        yield {"engine": engine, "firm_id": firm_id, "user_ids": ids}


def _user(world: dict[str, Any], *, want: bool = True) -> SessionUser:
    with world["engine"].connect() as conn:
        walled = {r.user_id for r in conn.execute(text("SELECT user_id FROM ethical_walls"))}
    for user_id in world["user_ids"]:
        if want and user_id in walled:
            continue
        with firm_session(world["engine"], world["firm_id"], user_id) as session:
            user = load_session_user(session, user_id, world["firm_id"], True)
        if user is not None and (Permission.run_reports in user.permissions) == want:
            return user
    raise AssertionError("no matching user")


def _run(world: dict[str, Any], fn: Any, filters: ReportFilters, **kwargs: Any) -> Any:
    user = _user(world)
    with firm_session(world["engine"], world["firm_id"], user.user_id) as session:
        return fn(session, user, filters, **kwargs)


def _scalar(world: dict[str, Any], sql: str, **params: Any) -> Any:
    with world["engine"].connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def test_billing_register_totals(world: dict[str, Any]) -> None:
    result = _run(world, billing_register, WIDE)
    assert [c.key for c in result.columns][:2] == ["invoice_number", "invoice_date"]
    assert result.rows
    expected = _scalar(
        world, "SELECT COALESCE(SUM(total), 0) FROM invoices WHERE status NOT IN ('DRAFT', 'VOID')"
    )
    assert result.totals is not None
    assert result.totals["total"] == expected
    for row in result.rows:
        if row["status"] != "VOID":
            assert row["total"] == row["fees"] + row["expenses"] + row["adjustments"]
    dates = [(r["invoice_date"], r["invoice_number"]) for r in result.rows]
    assert dates == sorted(dates)


def test_billing_register_one_month(world: dict[str, Any]) -> None:
    first = _scalar(world, "SELECT MIN(invoice_date) FROM invoices WHERE status <> 'DRAFT'")
    start = first.replace(day=1)
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    last = date.fromordinal(end.toordinal() - 1)
    result = _run(world, billing_register, ReportFilters(date_from=start, date_to=last))
    expected = _scalar(
        world,
        "SELECT COALESCE(SUM(total), 0) FROM invoices WHERE status NOT IN ('DRAFT', 'VOID') "
        "AND invoice_date BETWEEN :a AND :b",
        a=start,
        b=last,
    )
    assert result.totals is not None
    assert result.totals["total"] == expected


def test_realization_by_timekeeper_and_matter(world: dict[str, Any]) -> None:
    for group_by in ("timekeeper", "matter"):
        result = _run(world, realization, ReportFilters(**{**WIDE.__dict__, "group_by": group_by}))
        assert result.rows
        assert result.totals is not None
        for key in ("standard_value", "billed_value", "collected_value"):
            assert result.totals[key] == sum((r[key] for r in result.rows), Decimal(0))
        for row in result.rows:
            pct = row["billing_realization"]
            if pct is not None:
                assert isinstance(pct, Decimal)
                assert pct == pct.quantize(Decimal("0.1"))
            assert row["collected_value"] <= row["billed_value"]
        labels = [r["group_label"] for r in result.rows]
        assert labels == sorted(labels)
    billed = _scalar(
        world,
        "SELECT COALESCE(SUM(l.amount - l.writedown_amount), 0) FROM invoice_lines l "
        "JOIN invoices i ON i.invoice_id = l.invoice_id JOIN time_entries t ON t.entry_id = l.time_entry_id "
        "WHERE i.status IN ('ISSUED', 'SENT') AND i.credit_of_invoice_id IS NULL "
        "AND t.status IN ('RELEASED', 'BILLED') AND t.is_billable",
    )
    assert result.totals["billed_value"] == billed
    assert [c.key for c in result.columns][1:3] == ["standard_value", "unbilled_value"]
    assert result.totals["unbilled_value"] == sum((r["unbilled_value"] for r in result.rows), Decimal(0))
    assert result.totals["unbilled_value"] >= 0


def test_collections_totals(world: dict[str, Any]) -> None:
    result = _run(world, collections, WIDE)
    assert result.totals is not None
    expected = _scalar(
        world,
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status IN ('RECEIVED', 'RETURNED')",
    ) - _scalar(
        world,
        "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status = 'RETURNED'",
    )
    assert result.totals["amount"] == expected
    subtotals = [r for r in result.rows if str(r["method"]).endswith(" subtotal")]
    assert sum((r["amount"] for r in subtotals), Decimal(0)) == expected
    only = _run(world, collections, WIDE, methods=["TRUST"])
    assert {str(r["method"]).split(" ")[0] for r in only.rows} <= {"TRUST"}


def test_requires_dates_and_permission(world: dict[str, Any]) -> None:
    with pytest.raises(AegisError):
        _run(world, billing_register, ReportFilters())
    with pytest.raises(AegisError):
        _run(world, realization, WIDE)
    try:
        denied = _user(world, want=False)
    except AssertionError:
        return
    with firm_session(world["engine"], world["firm_id"], denied.user_id) as session:
        with pytest.raises(PermissionDenied):
            collections(session, denied, WIDE)
