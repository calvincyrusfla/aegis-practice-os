"""Settlement service: the S10 closing statement end to end on the demo personal injury matter.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError
from aegis.intake.service import SigningService
from aegis.settlements.calc import Payee, PayeeKind
from aegis.settlements.service import SettlementService
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
FIRM_NAME = "Hale & Whitcombe LLP"
GROSS = Decimal("150000.00")
FEE = Decimal("49999.95")
COSTS = Decimal("2418.60")
LIEN = Decimal("6200.00")
NET = Decimal("91381.45")
PAYEES = (
    Payee(PayeeKind.COST, "Redwood Court Reporting", "Filing and records costs", COSTS),
    Payee(PayeeKind.LIEN, "Bayview Regional Clinic", "Medical lien", LIEN),
)


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_settlement_service_{secrets.token_hex(4)}"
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
            firm_sql = text("SELECT firm_id FROM firms WHERE name = :n")
            firm_id = conn.execute(firm_sql, {"n": FIRM_NAME}).scalar_one()
            user_rows = conn.execute(text("SELECT user_id, full_name FROM users"))
            users = {row.full_name: row.user_id for row in user_rows}
            deposit = conn.execute(
                text(
                    "SELECT matter_id, bank_account_id, entry_id FROM trust_ledger_entries "
                    "WHERE entry_type = 'DEPOSIT' AND amount = 150000.00"
                )
            ).one()
            hourly = conn.execute(
                text(
                    "SELECT matter_id FROM matters WHERE billing_arrangement = 'HOURLY' "
                    "AND status = 'OPEN' ORDER BY matter_number LIMIT 1"
                )
            ).scalar_one()
        yield {
            "engine": engine,
            "firm_id": firm_id,
            "users": users,
            "matter_id": deposit.matter_id,
            "bank_account_id": deposit.bank_account_id,
            "deposit_entry_id": deposit.entry_id,
            "hourly_matter_id": hourly,
            "statements": {},
        }


@contextmanager
def _as(world: dict[str, Any], name: str = "Eleanor Vance") -> Iterator[SettlementService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield SettlementService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _draft(world: dict[str, Any], svc: SettlementService) -> UUID:
    statement = svc.draft(
        world["matter_id"],
        GROSS,
        fee_percent=Decimal("33.3333"),
        payees=PAYEES,
        deposit_entry_id=world["deposit_entry_id"],
    )
    return statement.statement_id


def _line_id(world: dict[str, Any], statement_id: UUID, kind: str) -> UUID:
    with _as(world) as svc:
        view = svc.get(statement_id)
        return next(v.line.line_id for v in view.lines if v.line.kind == kind)


def test_s10_numbers_end_to_end(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        statement_id = _draft(world, svc)
    with _as(world) as svc:
        view = svc.get(statement_id)
        statement = view.statement
        assert statement.status == "DRAFT"
        assert (statement.gross_amount, statement.fee_amount, statement.client_net) == (GROSS, FEE, NET)
        assert statement.fee_percent == Decimal("33.3333")
        kinds = [v.line.kind for v in view.lines]
        assert kinds == ["FEE", "COST", "LIEN", "CLIENT_NET"]
        fee_line = view.lines[0].line
        assert fee_line.payee == FIRM_NAME
        assert fee_line.amount == FEE
        assert sum((v.line.amount for v in view.lines), Decimal("0.00")) == GROSS
        assert all(v.remaining == v.line.amount for v in view.lines)

    # A draft is replaced as a whole while it is a draft.
    with _as(world) as svc:
        svc.update_draft(
            statement_id,
            GROSS,
            fee_percent=Decimal("33.3333"),
            payees=PAYEES,
            deposit_entry_id=world["deposit_entry_id"],
        )
    lien_id = _line_id(world, statement_id, "LIEN")

    with _as(world) as svc:
        assert _code(lambda: svc.request_payout(lien_id, world["bank_account_id"], LIEN, "Pay lien")) == (
            "SETTLEMENT_NOT_SIGNED"
        )

    with _as(world) as svc:
        sent = svc.send(statement_id, "Marguerite Dunleavy", "m.dunleavy@example.com")
    with _as(world) as svc:
        view = svc.get(statement_id)
        assert view.statement.status == "SENT"
        assert view.statement.signature_request_id == sent.request_id
        assert _code(lambda: svc.update_draft(statement_id, GROSS, fee_percent=Decimal("30"))) == (
            "STATEMENT_LOCKED"
        )
    with world["engine"].connect() as conn:
        row = conn.execute(
            text("SELECT document_kind, status, document FROM signature_requests WHERE request_id = :r"),
            {"r": sent.request_id},
        ).one()
    assert (row.document_kind, row.status) == ("CLOSING_STATEMENT", "SENT")
    assert bytes(row.document).startswith(b"%PDF")

    with _as(world) as svc:
        assert _code(lambda: svc.request_payout(lien_id, world["bank_account_id"], LIEN, "Pay lien")) == (
            "SETTLEMENT_NOT_SIGNED"
        )

    page = SigningService(world["engine"]).signing_request(sent.token)
    assert page.title.startswith("Closing statement")
    assert page.can_sign
    signed = SigningService(world["engine"]).sign(sent.token, "Marguerite Dunleavy")
    assert signed.status == "SIGNED"
    with _as(world) as svc:
        statement = svc.get(statement_id).statement
        assert statement.status == "SIGNED"
        assert statement.signed_at is not None

    with _as(world) as svc:
        result = svc.request_payout(lien_id, world["bank_account_id"], LIEN, "Pay Bayview Regional Clinic")
        assert result.status == "PENDING"
        line = next(v for v in svc.get(statement_id).lines if v.line.line_id == lien_id)
        assert (line.paid, line.pending, line.remaining) == (Decimal("0.00"), LIEN, Decimal("0.00"))
    with _as(world) as svc:
        code = _code(lambda: svc.request_payout(lien_id, world["bank_account_id"], "0.01", "One cent more"))
        assert code == "SETTLEMENT_LINE_EXCEEDED"
        listed = [s.statement.statement_id for s in svc.list(world["matter_id"])]
        assert statement_id in listed

    with world["engine"].connect() as conn:
        used = conn.execute(
            text(
                "SELECT count(*), sum(amount) FROM trust_disbursement_requests WHERE settlement_line_id = :l"
            ),
            {"l": lien_id},
        ).one()
    assert (used[0], used[1]) == (1, LIEN)
    world["statements"]["signed"] = statement_id


def test_declined_statement_stays_sent_and_can_be_voided(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        statement_id = svc.draft(
            world["matter_id"], "10000.00", fee_percent=Decimal("30"), payees=()
        ).statement_id
    with _as(world) as svc:
        sent = svc.send(statement_id, "Marguerite Dunleavy", "m.dunleavy@example.com")
    declined = SigningService(world["engine"]).decline(sent.token, "The costs look wrong")
    assert declined.status == "DECLINED"
    assert declined.decline_reason == "The costs look wrong"
    with _as(world) as svc:
        assert svc.get(statement_id).statement.status == "SENT"
        svc.void(statement_id, "Client declined; preparing a new statement")
        assert svc.get(statement_id).statement.status == "VOID"


def test_non_contingency_matter_is_refused(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        code = _code(lambda: svc.draft(world["hourly_matter_id"], GROSS, fee_percent=Decimal("33")))
        assert code == "NOT_CONTINGENCY"


def test_drafting_needs_permission(world: dict[str, Any]) -> None:
    with _as(world, "Daniel Okafor") as svc:
        code = _code(lambda: svc.draft(world["matter_id"], GROSS, fee_percent=Decimal("33")))
        assert code == "PERMISSION_DENIED"


def test_negative_net_is_refused(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        code = _code(
            lambda: svc.draft(world["matter_id"], "1000.00", fee_percent=Decimal("33"), payees=PAYEES)
        )
        assert code == "NEGATIVE_NET"
