"""Demo settlement: the S10 closing statement, sent and not signed (docs/demo-edition.md 7.5.1, 8)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text

from aegis.demo.billing_history import build_billing_history
from aegis.demo.billing_setup_data import build_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.people import build_people
from aegis.demo.settlement_history import SettlementData, build_settlement_history
from aegis.demo.time_data import build_time
from aegis.demo.trust_history import S10_DEPOSIT, build_trust_history
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
ANCHORS = (date(2026, 11, 13), date(2026, 11, 30), date(2026, 12, 1), date(2027, 1, 4))


def _build(anchor: date = ANCHOR, seed: int = SEED) -> tuple[DemoCalendar, Any, Any, SettlementData]:
    calendar = DemoCalendar(anchor)
    people = build_people(seed, calendar)
    clients = build_clients(seed, calendar, people)
    time_data = build_time(seed, calendar, people, clients)
    setup = build_billing_setup(seed, calendar, people, clients)
    history = build_billing_history(seed, calendar, people, clients, time_data, setup)
    trust = build_trust_history(seed, calendar, people, clients, setup, history)
    return calendar, people, clients, build_settlement_history(seed, calendar, people, clients, trust)


def _local(moment: Any) -> Any:
    return moment.astimezone(ZoneInfo(FIRM_TIMEZONE))


def _check(calendar: DemoCalendar, data: SettlementData) -> None:
    (statement,) = data.settlement_statements
    assert statement["status"] == "SENT"
    assert statement["gross_amount"] == S10_DEPOSIT == Decimal("150000.00")
    assert statement["fee_basis"] == "PERCENT"
    assert statement["fee_percent"] == Decimal("33.3333")
    assert statement["fee_amount"] == Decimal("49999.95")
    assert statement["client_net"] == Decimal("91381.45")
    assert statement["signed_at"] is None
    assert sum(line["amount"] for line in data.settlement_lines) == statement["gross_amount"]
    by_kind = {line["kind"]: line for line in data.settlement_lines}
    assert [line["kind"] for line in data.settlement_lines] == ["FEE", "COST", "LIEN", "CLIENT_NET"]
    assert by_kind["FEE"]["payee"] == "Hale & Whitcombe LLP"
    assert by_kind["FEE"]["amount"] == Decimal("49999.95")
    assert by_kind["COST"]["amount"] == Decimal("2418.60")
    assert by_kind["COST"]["description"] == "Case costs advanced by the firm"
    assert by_kind["COST"]["payee"] == "Hale & Whitcombe LLP"
    assert by_kind["LIEN"]["amount"] == Decimal("6200.00")
    assert by_kind["LIEN"]["payee"] == "Bayview Regional Clinic"
    assert by_kind["LIEN"]["description"] == "Medical lien"
    assert by_kind["CLIENT_NET"]["amount"] == Decimal("91381.45")
    assert _local(statement["created_at"]).date() == calendar.offset(-2)
    assert _local(statement["sent_at"]).date() == calendar.offset(-1)
    assert _local(statement["sent_at"]).hour == 10

    (request,) = data.signature_requests
    assert request["request_id"] == statement["signature_request_id"]
    assert request["subject_id"] == statement["statement_id"]
    assert request["document_kind"] == "CLOSING_STATEMENT"
    assert request["method"] == "SIMULATED"
    assert request["status"] == "SENT"
    assert request["completed_at"] is None
    assert request["document"].startswith(b"%PDF")
    assert request["document_sha256"] == hashlib.sha256(request["document"]).hexdigest()
    assert len(request["token"]) >= 43
    assert request["signer_email"].endswith("@example.com")
    assert by_kind["CLIENT_NET"]["payee"] == request["signer_name"]
    assert request["sent_by"] == statement["prepared_by"]


def test_s10_statement_amounts_and_status() -> None:
    calendar, _, clients, data = _build()
    _check(calendar, data)
    (statement,) = data.settlement_statements
    matter = next(m for m in clients.matters if m["matter_id"] == statement["matter_id"])
    assert matter["practice_area"] == "Personal injury"
    assert statement["prepared_by"] == matter["responsible_attorney_id"]


def test_build_is_deterministic() -> None:
    _, _, _, first = _build()
    _, _, _, second = _build()
    assert first == second
    ids = [r["line_id"] for r in first.settlement_lines]
    ids += [r["statement_id"] for r in first.settlement_statements]
    ids += [r["request_id"] for r in first.signature_requests]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("anchor", ANCHORS)
def test_every_anchor(anchor: date) -> None:
    calendar, _, _, data = _build(anchor)
    _check(calendar, data)


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


@pytest.mark.db
def test_database_rows(generated: Engine) -> None:
    with generated.connect() as connection:
        statement = connection.execute(
            text(
                "SELECT s.status, s.signed_at, s.signature_request_id, s.deposit_entry_id, r.status, "
                "r.subject_id, s.statement_id, e.amount "
                "FROM settlement_statements s JOIN signature_requests r "
                "ON r.request_id = s.signature_request_id "
                "JOIN trust_ledger_entries e ON e.entry_id = s.deposit_entry_id"
            )
        ).one()
        lines = connection.execute(text("SELECT count(*), sum(amount) FROM settlement_lines")).one()
        payouts = connection.execute(
            text("SELECT count(*) FROM trust_disbursement_requests WHERE settlement_line_id IS NOT NULL")
        ).scalar_one()
    assert statement[0] == "SENT"
    assert statement[1] is None
    assert statement[4] == "SENT"
    assert statement[5] == statement[6]
    assert statement[7] == Decimal("150000.00")
    assert lines[0] == 4
    assert lines[1] == Decimal("150000.00")
    assert payouts == 0
