"""Finalizing a bill run: pre-bills become numbered, split, issued invoices in one transaction."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, bindparam, insert, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from aegis.billing.prebill import Split, build_prebill
from aegis.billing.rows import due_date_for, invoice_rows, prebill_inputs_from_rows, prebill_rows
from aegis.config import Settings
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.models.billing import BillRun, Expense, MatterSplitPayer, Prebill, PrebillLine
from aegis.periods import lock_period, unlock_period
from aegis.tenancy import firm_session
from aegis.web import auth_routes
from aegis.web.routers import bill_run_finalize

pytestmark = pytest.mark.db

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
PERIOD_START = date(2026, 11, 1)
CUT_OFF = ANCHOR
PAYMENT_TERMS = 45
OTHER_PAYER_TERMS = 75
MATTER_COUNT = 6
HALF_SPLIT = (Decimal("80.00"), Decimal("20.00"))
EQUIV_SPLIT = (Decimal("60.00"), Decimal("40.00"))


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_finalize_{secrets.token_hex(4)}"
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


def _user_id(connection: Any, full_name: str) -> UUID:
    value = connection.execute(
        text("SELECT user_id FROM users WHERE full_name = :n"), {"n": full_name}
    ).scalar_one()
    assert isinstance(value, UUID)
    return value


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[dict[str, Any]]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        with engine.begin() as connection:
            connection.execute(text("SELECT set_config('app.reason', 'Finalize test setup', true)"))
            firm_id = connection.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            eleanor = _user_id(connection, "Eleanor Vance")
            matters = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT m.matter_id, m.client_id, m.matter_number FROM matters m "
                        "WHERE m.status = 'OPEN' AND m.billing_arrangement = 'HOURLY' "
                        "AND (SELECT count(*) FROM time_entries t WHERE t.matter_id = m.matter_id "
                        "AND t.status = 'RELEASED' AND t.is_billable AND t.entry_date <= :cut_off) >= 2 "
                        "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
                        "ORDER BY m.matter_number LIMIT :n"
                    ),
                    {"cut_off": CUT_OFF, "n": MATTER_COUNT},
                ).mappings()
            ]
            assert len(matters) == MATTER_COUNT
            # The first matter's client pays on longer terms.
            connection.execute(
                text("UPDATE clients SET payment_terms_days = :d WHERE client_id = :c"),
                {"d": PAYMENT_TERMS, "c": matters[0]["client_id"]},
            )
            # One released expense per matter, so expenses are billed too.
            connection.execute(
                insert(Expense.__table__),
                [
                    {
                        "expense_id": uuid4(),
                        "firm_id": firm_id,
                        "matter_id": m["matter_id"],
                        "incurred_by": eleanor,
                        "expense_date": date(2026, 11, 2),
                        "description": "Copies of the deposition exhibits",
                        "quantity": Decimal("2.00"),
                        "unit_cost": Decimal("12.5000"),
                        "amount": Decimal("25.00"),
                        "expense_code": "E101",
                        "kind": "HARD",
                        "is_billable": True,
                        "status": "RELEASED",
                        "created_by": eleanor,
                    }
                    for m in matters
                ],
            )
            # Matter 1 splits 80/20 and matter 5 splits 60/40, each with its own client that is not
            # the client of any test matter.
            others = (
                connection.execute(
                    text(
                        "SELECT client_id FROM clients WHERE firm_id = :f AND client_id NOT IN :cs "
                        "ORDER BY client_id LIMIT 2"
                    ).bindparams(bindparam("cs", expanding=True)),
                    {"f": firm_id, "cs": sorted({m["client_id"] for m in matters})},
                )
                .scalars()
                .all()
            )
            assert len(others) == 2
            # Matter 1's second payer pays on its own terms, so its 80/20 split has two due dates.
            connection.execute(
                text("UPDATE clients SET payment_terms_days = :d WHERE client_id = :c"),
                {"d": OTHER_PAYER_TERMS, "c": others[0]},
            )
            first_payer_terms = connection.execute(
                text("SELECT payment_terms_days FROM clients WHERE client_id = :c"),
                {"c": matters[1]["client_id"]},
            ).scalar_one()
            assert first_payer_terms != OTHER_PAYER_TERMS
            for index, (first, second), other in ((1, HALF_SPLIT, others[0]), (5, EQUIV_SPLIT, others[1])):
                matter = matters[index]
                matter["other_client_id"] = other
                connection.execute(
                    insert(MatterSplitPayer.__table__),
                    [
                        {
                            "matter_id": matter["matter_id"],
                            "client_id": client_id,
                            "firm_id": firm_id,
                            "percent": percent,
                            "is_primary": primary,
                        }
                        for client_id, percent, primary in (
                            (matter["client_id"], first, True),
                            (other, second, False),
                        )
                    ],
                )
        yield {"engine": engine, "firm_id": firm_id, "eleanor": eleanor, "matters": matters}


def _app(settings: Settings, engine: Engine) -> FastAPI:
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine
    auth_routes.install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(bill_run_finalize.router)
    return app


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(full_name: str) -> TestClient:
            client = stack.enter_context(TestClient(_app(settings, engine)))
            # The sign-in options list only the first person per role, so look the user up directly.
            with engine.connect() as connection:
                user_id = _user_id(connection, full_name)
            response = client.post("/api/session", json={"user_id": str(user_id)})
            assert response.status_code == 200, response.text
            return client

        yield _sign_in


_TIME_SQL = (
    "SELECT t.*, u.full_name AS timekeeper_name, u.timekeeper_class FROM time_entries t "
    "JOIN users u ON u.user_id = t.timekeeper_id WHERE t.matter_id = :m AND t.status = 'RELEASED' "
    "AND t.entry_date <= :cut_off ORDER BY t.entry_date, t.entry_id"
)
_EXPENSE_SQL = "SELECT * FROM expenses WHERE matter_id = :m AND status = 'RELEASED' ORDER BY expense_id"


def _build_run(
    world: dict[str, Any],
    matters: list[dict[str, Any]],
    state: str = "READY",
    period_start: date = PERIOD_START,
) -> dict[str, Any]:
    """A bill run with one pre-bill per matter, built from the matter's released time (as the owner).

    The pre-bills are inserted in reverse matter order to show that finalize sorts by matter number.
    """
    engine: Engine = world["engine"]
    run_id = uuid4()
    prebills: dict[UUID, UUID] = {}
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Finalize test setup', true)"))
        connection.execute(
            insert(BillRun.__table__),
            [
                {
                    "bill_run_id": run_id,
                    "firm_id": world["firm_id"],
                    "name": f"Test run {run_id}",
                    "period_start": period_start,
                    "cut_off": CUT_OFF,
                    "status": "OPEN",
                    "created_by": world["eleanor"],
                }
            ],
        )
        for matter in reversed(matters):
            params = {"m": matter["matter_id"], "cut_off": CUT_OFF}
            matter_row = dict(
                connection.execute(
                    text("SELECT * FROM matters WHERE matter_id = :m"), {"m": matter["matter_id"]}
                )
                .mappings()
                .one()
            )
            time_rows = [dict(r) for r in connection.execute(text(_TIME_SQL), params).mappings()]
            expense_rows = [dict(r) for r in connection.execute(text(_EXPENSE_SQL), params).mappings()]
            terms, time_items, expense_items = prebill_inputs_from_rows(
                matter_row, None, time_rows, expense_rows, [], Decimal(0)
            )
            draft = build_prebill(period_start, CUT_OFF, terms, time_items, expense_items)
            prebill, lines = prebill_rows(
                world["firm_id"], run_id, matter["matter_id"], None, draft, state, uuid4
            )
            connection.execute(insert(Prebill.__table__), [prebill])
            connection.execute(insert(PrebillLine.__table__), lines)
            prebills[matter["matter_id"]] = prebill["prebill_id"]
    return {"run_id": run_id, "prebills": prebills}


def _rows(engine: Engine, sql: str, **params: Any) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(r) for r in connection.execute(text(sql), params).mappings()]


def _scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one_or_none()


def _post(client: TestClient, run_id: UUID, body: dict[str, Any] | None = None) -> Any:
    return client.post(f"/api/billing/runs/{run_id}/finalize", json=body or {})


def _entry_status(engine: Engine, entry_id: UUID) -> Any:
    return _scalar(engine, "SELECT status FROM time_entries WHERE entry_id = :i", i=entry_id)


def _expense_status(engine: Engine, expense_id: UUID) -> Any:
    return _scalar(engine, "SELECT status FROM expenses WHERE expense_id = :i", i=expense_id)


def _prebill_state(engine: Engine, prebill_id: UUID) -> Any:
    return _scalar(engine, "SELECT state FROM prebills WHERE prebill_id = :i", i=prebill_id)


def _billed_refs(engine: Engine, prebill_id: UUID) -> tuple[list[UUID], list[UUID]]:
    lines = _rows(
        engine,
        "SELECT time_entry_id, expense_id FROM prebill_lines WHERE prebill_id = :p AND included",
        p=prebill_id,
    )
    return (
        [r["time_entry_id"] for r in lines if r["time_entry_id"] is not None],
        [r["expense_id"] for r in lines if r["expense_id"] is not None],
    )


def test_hourly_and_split_matters_finalize_into_numbered_invoices(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    engine: Engine = world["engine"]
    plain, split = world["matters"][0], world["matters"][1]
    built = _build_run(world, [plain, split])
    plain_prebill = built["prebills"][plain["matter_id"]]
    split_prebill = built["prebills"][split["matter_id"]]
    # The demo billing history already used numbers up to the counter for the invoice year.
    last = _scalar(
        engine,
        "SELECT last_number FROM invoice_number_counters WHERE firm_id = :f AND year = :y",
        f=world["firm_id"],
        y=CUT_OFF.year,
    )
    assert last is not None

    response = _post(sign_in("Hannah Kerr"), built["run_id"])
    assert response.status_code == 200, response.text
    invoices = response.json()["invoices"]

    assert [i["invoice_number"] for i in invoices] == [
        f"INV-{CUT_OFF.year % 100:02d}-{last + offset:04d}" for offset in (1, 2, 3)
    ]
    assert [i["matter_number"] for i in invoices] == [
        plain["matter_number"],
        split["matter_number"],
        split["matter_number"],
    ]
    assert [i["split_percent"] for i in invoices] == ["100.00", "80.00", "20.00"]
    assert invoices[1]["bill_to_name"] != invoices[2]["bill_to_name"]
    assert set(invoices[0]) == {
        "invoice_id",
        "invoice_number",
        "matter_number",
        "bill_to_name",
        "total",
        "split_percent",
    }

    plain_total = _scalar(engine, "SELECT total FROM prebills WHERE prebill_id = :p", p=plain_prebill)
    split_total = _scalar(engine, "SELECT total FROM prebills WHERE prebill_id = :p", p=split_prebill)
    assert plain_total > 0
    assert Decimal(invoices[0]["total"]) == plain_total
    assert Decimal(invoices[1]["total"]) + Decimal(invoices[2]["total"]) == split_total
    assert Decimal(invoices[1]["total"]) > Decimal(invoices[2]["total"])

    stored = _rows(
        engine, "SELECT * FROM invoices WHERE bill_run_id = :r ORDER BY invoice_number", r=built["run_id"]
    )
    assert [r["status"] for r in stored] == ["ISSUED"] * 3
    assert {r["invoice_date"] for r in stored} == {CUT_OFF}
    for row in stored:
        days = _scalar(
            engine,
            "SELECT payment_terms_days FROM clients WHERE client_id = :c",
            c=row["bill_to_client_id"],
        )
        assert row["due_date"] == CUT_OFF + timedelta(days=days)
    assert stored[0]["due_date"] == CUT_OFF + timedelta(days=PAYMENT_TERMS)
    assert stored[1]["bill_to_client_id"] == split["client_id"]
    assert stored[2]["bill_to_client_id"] == split["other_client_id"]
    # Each payer of the split is due on its own terms.
    assert stored[2]["due_date"] == CUT_OFF + timedelta(days=OTHER_PAYER_TERMS)
    assert stored[1]["due_date"] != stored[2]["due_date"]
    assert all(row["invoice_id"].version == 7 for row in stored)
    line_total = _scalar(
        engine,
        "SELECT sum(l.amount - l.writedown_amount) FROM invoice_lines l "
        "JOIN invoices i ON i.invoice_id = l.invoice_id WHERE i.bill_run_id = :r",
        r=built["run_id"],
    )
    assert line_total == plain_total + split_total

    states = _rows(engine, "SELECT state FROM prebills WHERE bill_run_id = :r", r=built["run_id"])
    assert {r["state"] for r in states} == {"FINALIZED"}
    for prebill_id in (plain_prebill, split_prebill):
        time_ids, expense_ids = _billed_refs(engine, prebill_id)
        assert time_ids and expense_ids
        assert {_entry_status(engine, entry_id) for entry_id in time_ids} == {"BILLED"}
        assert {_expense_status(engine, expense_id) for expense_id in expense_ids} == {"BILLED"}

    with pytest.raises(DBAPIError, match="ENTRY_BILLED"), engine.begin() as connection:
        connection.execute(
            text("UPDATE time_entries SET narrative = 'Changed' WHERE entry_id = :e"),
            {"e": _billed_refs(engine, plain_prebill)[0][0]},
        )


def test_finalizing_again_finds_nothing_to_do(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    built = _build_run(world, [world["matters"][2]], state="FINALIZED")
    response = _post(sign_in("Hannah Kerr"), built["run_id"])
    assert response.status_code == 400
    assert response.json()["code"] == "NOTHING_TO_FINALIZE"
    unknown = _post(sign_in("Hannah Kerr"), uuid4())
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "RUN_NOT_FOUND"


def test_prebill_in_attorney_review_is_refused(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    engine: Engine = world["engine"]
    matter = world["matters"][2]
    built = _build_run(world, [matter], state="ATTORNEY_REVIEW")
    prebill_id = built["prebills"][matter["matter_id"]]
    client = sign_in("Hannah Kerr")

    listed = _post(client, built["run_id"], {"prebill_ids": [str(prebill_id)]})
    assert listed.status_code == 400
    assert listed.json()["code"] == "WRONG_STATE"
    everything = _post(client, built["run_id"])
    assert everything.status_code == 400
    assert everything.json()["code"] == "NOTHING_TO_FINALIZE"

    assert _prebill_state(engine, prebill_id) == "ATTORNEY_REVIEW"
    assert _scalar(engine, "SELECT count(*) FROM invoices WHERE bill_run_id = :r", r=built["run_id"]) == 0


def test_an_associate_cannot_finalize(world: dict[str, Any], sign_in: Callable[[str], TestClient]) -> None:
    engine: Engine = world["engine"]
    built = _build_run(world, [world["matters"][3]])
    response = _post(sign_in("Priya Raman"), built["run_id"])
    assert response.status_code == 403
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert _scalar(engine, "SELECT count(*) FROM invoices WHERE bill_run_id = :r", r=built["run_id"]) == 0
    states = _rows(engine, "SELECT state FROM prebills WHERE bill_run_id = :r", r=built["run_id"])
    assert {r["state"] for r in states} == {"READY"}


def _sign_off_trust_through(world: dict[str, Any], start: date, end: date) -> None:
    """Sign off a reconciliation for the month for every trust account with ledger activity up to its end.

    Trust rule 15 refuses to lock a month otherwise. The statement carries every ledger entry not yet on
    an earlier statement, posted the same day (or the first day of the month, for older ones).
    """
    engine: Engine = world["engine"]
    params = {"f": world["firm_id"], "start": start, "end": end}
    with engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Finalize test setup', true)"))
        accounts = (
            connection.execute(
                text(
                    "SELECT b.bank_account_id FROM bank_accounts b WHERE b.firm_id = :f AND b.kind = 'TRUST' "
                    "AND EXISTS (SELECT 1 FROM trust_ledger_entries e WHERE e.bank_account_id = "
                    "b.bank_account_id AND e.transaction_date <= :end)"
                ),
                params,
            )
            .scalars()
            .all()
        )
        for account in accounts:
            opening = connection.execute(
                text(
                    "SELECT closing_balance FROM bank_statements WHERE bank_account_id = :b "
                    "AND period_end < :start ORDER BY period_end DESC LIMIT 1"
                ),
                {"b": account, "start": start},
            ).scalar_one_or_none() or Decimal("0.00")
            entries = (
                connection.execute(
                    text(
                        "SELECT e.entry_id, e.amount, e.transaction_date FROM trust_ledger_entries e "
                        "WHERE e.bank_account_id = :b AND e.transaction_date <= :end AND e.amount <> 0 "
                        "AND NOT EXISTS (SELECT 1 FROM bank_statement_lines l "
                        "WHERE l.matched_entry_id = e.entry_id) ORDER BY e.transaction_date, e.entry_id"
                    ),
                    {"b": account, "end": end},
                )
                .mappings()
                .all()
            )
            closing = opening + sum((e["amount"] for e in entries), Decimal("0.00"))
            statement = connection.execute(
                text(
                    "INSERT INTO bank_statements (firm_id, bank_account_id, period_start, period_end, "
                    "opening_balance, closing_balance, source, created_by) "
                    "VALUES (:f, :b, :start, :end, :o, :c, 'SIMULATED', :u) RETURNING statement_id"
                ),
                {**params, "b": account, "o": opening, "c": closing, "u": world["eleanor"]},
            ).scalar_one()
            if entries:
                connection.execute(
                    text(
                        "INSERT INTO bank_statement_lines (firm_id, statement_id, posted_on, amount, "
                        "description, matched_entry_id) VALUES (:f, :s, :on, :a, 'Synthetic line', :e)"
                    ),
                    [
                        {
                            "f": world["firm_id"],
                            "s": statement,
                            "on": max(e["transaction_date"], start),
                            "a": e["amount"],
                            "e": e["entry_id"],
                        }
                        for e in entries
                    ],
                )
            journal = connection.execute(
                text(
                    "SELECT COALESCE(sum(amount), 0) FROM trust_ledger_entries "
                    "WHERE bank_account_id = :b AND transaction_date <= :end"
                ),
                {"b": account, "end": end},
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO trust_reconciliations (firm_id, bank_account_id, period_end, statement_id, "
                    "bank_balance, outstanding_deposits, outstanding_checks, adjusted_bank_balance, "
                    "journal_balance, client_ledger_total, difference, status, signed_off_by, "
                    "signed_off_at, created_by) VALUES (:f, :b, :end, :s, :c, 0, 0, :c, :j, :j, :d, "
                    "'SIGNED_OFF', :u, now(), :u)"
                ),
                {
                    **params,
                    "b": account,
                    "s": statement,
                    "c": closing,
                    "j": journal,
                    "d": abs(closing - journal),
                    "u": world["eleanor"],
                },
            )


def test_a_locked_cut_off_month_refuses_and_changes_nothing(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    engine: Engine = world["engine"]
    matter = world["matters"][4]
    built = _build_run(world, [matter])
    prebill_id = built["prebills"][matter["matter_id"]]
    time_ids, expense_ids = _billed_refs(engine, prebill_id)
    counter_sql = "SELECT last_number FROM invoice_number_counters WHERE firm_id = :f AND year = 2026"
    counter_before = _scalar(engine, counter_sql, f=world["firm_id"])
    client = sign_in("Hannah Kerr")

    _sign_off_trust_through(world, PERIOD_START, date(2026, 11, 30))
    with firm_session(engine, world["firm_id"], world["eleanor"]) as session:
        lock_period(session, world["eleanor"], 2026, 11, "Month end close for the test", True)
    try:
        response = _post(client, built["run_id"])
    finally:
        with firm_session(engine, world["firm_id"], world["eleanor"]) as session:
            unlock_period(session, world["eleanor"], 2026, 11, "Reopened after the test", True)

    assert response.status_code == 400
    assert response.json()["code"] == "PERIOD_LOCKED"
    assert _scalar(engine, "SELECT count(*) FROM invoices WHERE bill_run_id = :r", r=built["run_id"]) == 0
    assert _prebill_state(engine, prebill_id) == "READY"
    assert time_ids and expense_ids
    assert {_entry_status(engine, entry_id) for entry_id in time_ids} == {"RELEASED"}
    assert {_expense_status(engine, expense_id) for expense_id in expense_ids} == {"RELEASED"}
    assert _scalar(engine, counter_sql, f=world["firm_id"]) == counter_before


_IGNORED_INVOICE = {"invoice_id", "invoice_number", "issued_at"}
_IGNORED_LINE = {"invoice_line_id", "invoice_id"}


def test_stored_invoices_equal_invoice_rows(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    engine: Engine = world["engine"]
    matter = world["matters"][5]
    built = _build_run(world, [matter])
    prebill_id = built["prebills"][matter["matter_id"]]
    hannah = _scalar(engine, "SELECT user_id FROM users WHERE full_name = 'Hannah Kerr'")

    prebill_row = _rows(engine, "SELECT * FROM prebills WHERE prebill_id = :p", p=prebill_id)[0]
    line_rows = _rows(
        engine,
        "SELECT * FROM prebill_lines WHERE prebill_id = :p AND included ORDER BY sort_order",
        p=prebill_id,
    )
    matter_row = _rows(engine, "SELECT * FROM matters WHERE matter_id = :m", m=matter["matter_id"])[0]
    terms_days = _scalar(
        engine, "SELECT payment_terms_days FROM clients WHERE client_id = :c", c=matter["client_id"]
    )
    ledes = _scalar(
        engine, "SELECT ledes_format FROM client_billing_settings WHERE client_id = :c", c=matter["client_id"]
    )
    details: dict[UUID, dict[str, Any]] = {
        r["entry_id"]: r
        for r in _rows(
            engine,
            "SELECT entry_id, timekeeper_id, task_code, activity_code FROM time_entries WHERE matter_id = :m",
            m=matter["matter_id"],
        )
    }
    details.update(
        {
            r["expense_id"]: r
            for r in _rows(
                engine,
                "SELECT expense_id, expense_code FROM expenses WHERE matter_id = :m",
                m=matter["matter_id"],
            )
        }
    )
    timekeepers = {
        r["user_id"]: (r["full_name"], r["timekeeper_class"])
        for r in _rows(engine, "SELECT user_id, full_name, timekeeper_class FROM users")
    }
    expected = invoice_rows(
        world["firm_id"],
        prebill_row,
        line_rows,
        [
            Split(matter["client_id"], EQUIV_SPLIT[0], True),
            Split(matter["other_client_id"], EQUIV_SPLIT[1]),
        ],
        ["INV-X-1", "INV-X-2"],
        CUT_OFF,
        due_date_for(CUT_OFF, terms_days),
        matter_row,
        built["run_id"],
        timekeepers,
        hannah,
        datetime.now(UTC),
        uuid4,
        ledes_format=ledes,
        period_start=min(PERIOD_START, *(r["line_date"] for r in line_rows)),
        period_end=CUT_OFF,
        line_details=details,
    )
    for want_invoice, _ in expected:
        payer_days = _scalar(
            engine,
            "SELECT payment_terms_days FROM clients WHERE client_id = :c",
            c=want_invoice["bill_to_client_id"],
        )
        want_invoice["due_date"] = due_date_for(CUT_OFF, payer_days)

    response = _post(sign_in("Hannah Kerr"), built["run_id"])
    assert response.status_code == 200, response.text

    stored = _rows(
        engine, "SELECT * FROM invoices WHERE bill_run_id = :r ORDER BY split_percent DESC", r=built["run_id"]
    )
    assert len(stored) == len(expected) == 2
    for (want_invoice, want_lines), got_invoice in zip(expected, stored, strict=True):
        assert {k: got_invoice[k] for k in want_invoice if k not in _IGNORED_INVOICE} == {
            k: v for k, v in want_invoice.items() if k not in _IGNORED_INVOICE
        }
        got_lines = _rows(
            engine,
            "SELECT * FROM invoice_lines WHERE invoice_id = :i ORDER BY sort_order",
            i=got_invoice["invoice_id"],
        )
        want_sorted = sorted(want_lines, key=lambda line: int(line["sort_order"]))
        assert len(got_lines) == len(want_sorted) > 0
        for want, got in zip(want_sorted, got_lines, strict=True):
            assert {k: got[k] for k in want if k not in _IGNORED_LINE} == {
                k: v for k, v in want.items() if k not in _IGNORED_LINE
            }
            assert got["invoice_line_id"].version == 7


def test_invoice_period_starts_at_the_earliest_billed_line(
    world: dict[str, Any], sign_in: Callable[[str], TestClient]
) -> None:
    engine: Engine = world["engine"]
    matter = world["matters"][2]
    # The run's period starts on the cut-off, so the released time and the Nov 2 expense are older.
    built = _build_run(world, [matter], period_start=CUT_OFF)
    prebill_id = built["prebills"][matter["matter_id"]]
    earliest = _scalar(
        engine, "SELECT min(line_date) FROM prebill_lines WHERE prebill_id = :p AND included", p=prebill_id
    )
    assert earliest < CUT_OFF

    response = _post(sign_in("Hannah Kerr"), built["run_id"])
    assert response.status_code == 200, response.text

    stored = _rows(engine, "SELECT * FROM invoices WHERE bill_run_id = :r", r=built["run_id"])
    assert stored
    assert {r["period_start"] for r in stored} == {earliest}
    assert {r["period_end"] for r in stored} == {CUT_OFF}
