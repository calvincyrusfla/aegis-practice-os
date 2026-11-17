"""Demo e-billing submissions and showcase S8 (docs/demo-edition.md sections 7.2.2 and 8)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text

from aegis.billing.ledes import parse_ledes_1998b
from aegis.demo.dates import DemoCalendar, month_end
from aegis.demo.generate import generate
from tests.test_demo_generate import ANCHOR, fresh_engine

pytestmark = pytest.mark.db

REASON = "Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00."
ZONE = "America/New_York"


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


def _all(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), params).all())


SUBMISSIONS = (
    "SELECT s.submission_id, s.invoice_id, s.status, s.reason, s.portal_name, s.ledes_text, "
    "s.line_results, u.full_name AS submitter, i.invoice_date, i.bill_run_id, i.ledes_format, "
    "c.legal_name, (s.submitted_at AT TIME ZONE :zone)::date AS submitted_on, "
    "(s.decided_at AT TIME ZONE :zone)::date AS decided_on "
    "FROM ebilling_submissions s JOIN invoices i USING (invoice_id) "
    "JOIN clients c ON c.client_id = i.bill_to_client_id LEFT JOIN users u ON u.user_id = s.submitted_by"
)


def test_showcase_s8(generated: Engine) -> None:
    calendar = DemoCalendar(ANCHOR)
    rows = _all(generated, SUBMISSIONS + " WHERE s.status = 'REJECTED'", zone=ZONE)
    assert len(rows) == 1
    s8 = rows[0]
    assert s8.reason == REASON
    assert s8.legal_name == "Harborline Mutual Insurance"
    assert s8.ledes_format != "NONE" and s8.bill_run_id is not None
    assert s8.invoice_date == month_end(calendar.M2)
    assert s8.submitted_on == ANCHOR - timedelta(days=6)
    assert s8.decided_on == ANCHOR - timedelta(days=5)
    assert s8.submitter == "Hannah Kerr"
    assert s8.portal_name == "Simulated LEDES portal"

    failed = [r for r in s8.line_results if r["status"] == "FAILED"]
    assert failed[0]["messages"][0] == REASON
    assert failed[0]["timekeeper"] == "RH" and failed[0]["rate"] == "425.00"

    # The stored LEDES file carries the RH line at 425.00, and the invoice line matches.
    lines = [ln for inv in parse_ledes_1998b(s8.ledes_text) for ln in inv.lines]
    assert any(ln.timekeeper_id == "RH" and ln.unit_cost == Decimal("425.00") for ln in lines)
    stored = _all(
        generated,
        "SELECT l.rate, l.timekeeper_class, u.full_name FROM invoice_lines l "
        "JOIN users u ON u.user_id = l.timekeeper_id WHERE l.invoice_id = :i AND l.rate = 425.0000",
        i=s8.invoice_id,
    )
    assert [(r.full_name, r.timekeeper_class) for r in stored] == [("Ruth Hale", "PARTNER")]


def test_other_harborline_run_invoices_are_accepted(generated: Engine) -> None:
    rows = _all(generated, SUBMISSIONS, zone=ZONE)
    accepted = [r for r in rows if r.status == "ACCEPTED"]
    assert accepted
    assert {r.status for r in rows} == {"ACCEPTED", "REJECTED"}
    assert all(r.legal_name == "Harborline Mutual Insurance" for r in rows)
    assert all(r.bill_run_id is not None and r.ledes_format != "NONE" for r in rows)
    assert all(r.reason is None for r in accepted)
    assert all(row["status"] == "PASSED" for r in accepted for row in r.line_results)
    assert len({r.invoice_id for r in rows}) == len(rows)
    assert max(r.invoice_date for r in accepted) <= month_end(DemoCalendar(ANCHOR).M2)

    expected = _all(
        generated,
        "SELECT i.invoice_id FROM invoices i JOIN clients c ON c.client_id = i.bill_to_client_id "
        "WHERE c.legal_name = 'Harborline Mutual Insurance' AND i.bill_run_id IS NOT NULL "
        "AND i.ledes_format <> 'NONE' AND i.status = 'SENT' AND i.invoice_date <= :m2",
        m2=month_end(DemoCalendar(ANCHOR).M2),
    )
    assert {r.invoice_id for r in rows} == {r.invoice_id for r in expected}


def test_second_anchor_keeps_s8(pg_admin_url: str) -> None:
    anchor = date(2027, 3, 4)
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=7, anchor=anchor)
        rows = _all(engine, SUBMISSIONS + " WHERE s.status = 'REJECTED'", zone=ZONE)
    assert len(rows) == 1
    assert rows[0].reason == REASON
    assert rows[0].submitted_on == anchor - timedelta(days=6)
    assert rows[0].decided_on == anchor - timedelta(days=5)
