"""Matters JSON API, driven through TestClient on a demo database."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text

from aegis.config import Settings
from aegis.core.firm_time import firm_today
from aegis.demo.generate import generate
from aegis.matters import queries as matters_queries
from aegis.web import auth_routes
from aegis.web.routers import matters as matters_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

SignIn = Callable[[str | None], TestClient]
SignInAs = Callable[[str], TestClient]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def apps(world: Engine) -> Iterator[tuple[SignIn, SignInAs]]:
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _client() -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(matters_router.router)
            return stack.enter_context(TestClient(app))

        def _sign_in(role_key: str | None) -> TestClient:
            client = _client()
            if role_key is not None:
                options = client.get("/api/demo/sign-in-options").json()["options"]
                user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
                assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        def _sign_in_as(full_name: str) -> TestClient:
            client = _client()
            user_id = str(_scalar(world, "SELECT user_id FROM users WHERE full_name = :n", n=full_name))
            assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in, _sign_in_as


def _scalar(world: Engine, sql: str, **params: Any) -> Any:
    with world.connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def _rows(world: Engine, sql: str, **params: Any) -> list[Any]:
    with world.connect() as conn:
        return list(conn.execute(text(sql), params).all())


def _ok(response: Any) -> Any:
    assert response.status_code == 200, response.text
    return response.json()


def _fails(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["code"] == code


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def firm_today_for(world: Engine) -> date:
    """The firm's calendar day, the way the server reads it."""
    zone = _scalar(world, "SELECT timezone FROM firms LIMIT 1")
    return datetime.now(ZoneInfo(zone)).date()


def _get_all(client: TestClient, query: str = "") -> list[dict[str, Any]]:
    found = _ok(client.get(f"/api/matters?status=ALL&limit=1000{query}"))
    rows: list[dict[str, Any]] = found["matters"]
    return rows


def test_requires_a_session(apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0](None)
    assert client.get("/api/matters").status_code == 401
    assert client.get(f"/api/matters/{uuid4()}").status_code == 401
    assert client.get(f"/api/matters/{uuid4()}/time").status_code == 401
    assert client.get(f"/api/matters/{uuid4()}/invoices").status_code == 401


def test_list_shape_and_status_filters(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    everything = _get_all(client)
    expected_total = _scalar(world, "SELECT count(*) FROM matters")
    assert len(everything) == expected_total
    first = everything[0]
    assert set(first) == {
        "matter_id", "matter_number", "title", "client_id", "client_name", "practice_area",
        "billing_arrangement", "status", "responsible_attorney_id", "responsible_attorney_name",
        "opened_date", "unbilled_minutes", "unbilled_amount", "tracked_minutes", "ar_balance",
        "trust_balance", "next_deadline_date", "next_deadline_title",
    }  # fmt: skip
    assert [m["matter_number"] for m in everything] == sorted(m["matter_number"] for m in everything)

    default = _ok(client.get("/api/matters"))
    assert all(m["status"] != "CLOSED" for m in default["matters"])
    open_count = _scalar(world, "SELECT count(*) FROM matters WHERE status <> 'CLOSED'")
    assert len(default["matters"]) == min(open_count, 200)
    closed = _ok(client.get("/api/matters?status=CLOSED"))["matters"]
    assert len(closed) == _scalar(world, "SELECT count(*) FROM matters WHERE status = 'CLOSED'")
    assert all(m["status"] == "CLOSED" for m in closed)
    assert default["practice_areas"] == sorted(set(default["practice_areas"]))
    assert set(default["practice_areas"]) == {m["practice_area"] for m in everything}
    assert len(_ok(client.get("/api/matters?status=ALL&limit=3"))["matters"]) == 3
    _fails(client.get("/api/matters?status=SOON"), 400, "INVALID_FILTER")
    _fails(client.get("/api/matters?responsible=nobody"), 400, "INVALID_FILTER")
    _fails(client.get("/api/matters?client_id=nobody"), 400, "INVALID_FILTER")
    assert client.get("/api/matters?limit=0").status_code == 422


def test_list_filters(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    everything = _get_all(client)
    sample = everything[0]

    by_number = _get_all(client, f"&q={sample['matter_number'].lower()}")
    assert sample["matter_id"] in {m["matter_id"] for m in by_number}
    word = quote(sample["client_name"].split()[0].upper())
    by_client_name = _get_all(client, f"&q={word}")
    assert by_client_name and sample["matter_id"] in {m["matter_id"] for m in by_client_name}
    assert _get_all(client, "&q=%25zzz-no-such-matter") == []

    area = sample["practice_area"]
    in_area = _get_all(client, f"&practice_area={area}")
    assert in_area == [m for m in everything if m["practice_area"] == area]

    attorney = sample["responsible_attorney_id"]
    by_attorney = _get_all(client, f"&responsible={attorney}")
    assert by_attorney == [m for m in everything if m["responsible_attorney_id"] == attorney]

    by_client = _get_all(client, f"&client_id={sample['client_id']}")
    assert by_client == [m for m in everything if m["client_id"] == sample["client_id"]]

    mine = _get_all(apps[1]("Daniel Okafor"), "&responsible=me")
    assert all(m["responsible_attorney_name"] == "Daniel Okafor" for m in mine)


def test_totals_for_one_matter_equal_the_sums_computed_here(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    client = apps[0]("MANAGING_PARTNER")
    candidates = [
        m
        for m in _get_all(client)
        if Decimal(m["unbilled_amount"]) > 0 and Decimal(m["ar_balance"]) > 0 and m["trust_balance"] != "0.00"
    ]
    assert candidates
    row = candidates[0]
    matter_id = row["matter_id"]

    time_rows = _rows(
        world,
        "SELECT billable_minutes, amount FROM time_entries WHERE matter_id = :m "
        "AND status = 'RELEASED' AND is_billable",
        m=matter_id,
    )
    unbilled_minutes = sum(r[0] for r in time_rows)
    unbilled_amount = sum((r[1] for r in time_rows), Decimal("0"))

    today = firm_today_for(world)
    invoices = _rows(
        world,
        "SELECT i.total, i.due_date, "
        "(SELECT coalesce(sum(a.amount), 0) FROM payment_applications a WHERE a.invoice_id = i.invoice_id), "
        "(SELECT coalesce(sum(j.amount), 0) FROM invoice_adjustments j WHERE j.invoice_id = i.invoice_id), "
        "(SELECT coalesce(sum(j.amount), 0) FROM invoice_adjustments j "
        " WHERE j.invoice_id = i.invoice_id AND j.kind = 'WRITE_OFF') "
        "FROM invoices i WHERE i.matter_id = :m AND i.status IN ('ISSUED', 'SENT') "
        "AND i.credit_of_invoice_id IS NULL",
        m=matter_id,
    )
    billed = sum((r[0] for r in invoices), Decimal("0"))
    collected = sum((r[2] for r in invoices), Decimal("0"))
    written_off = sum((r[4] for r in invoices), Decimal("0"))
    balances = [(r[0] - r[2] - r[3], r[1]) for r in invoices]
    open_balance = sum((b for b, _ in balances), Decimal("0"))
    overdue = sum((b for b, due in balances if due < today), Decimal("0"))
    open_invoices = sum(1 for b, _ in balances if b != 0)
    trust = _rows(
        world, "SELECT balance, cleared_balance FROM matter_trust_balances WHERE matter_id = :m", m=matter_id
    )
    trust_balance = sum((r[0] for r in trust), Decimal("0"))
    trust_cleared = sum((r[1] for r in trust), Decimal("0"))
    upcoming = _rows(
        world,
        "SELECT due_date, title FROM deadlines WHERE matter_id = :m AND status = 'OPEN' "
        "AND due_date >= :today ORDER BY due_date, title LIMIT 1",
        m=matter_id,
        today=today,
    )

    detail = _ok(client.get(f"/api/matters/{matter_id}"))
    assert {k: detail[k] for k in row} == row
    assert row["billing_arrangement"] in ("HOURLY", "HYBRID")
    assert row["unbilled_minutes"] == unbilled_minutes
    assert row["unbilled_amount"] == _money(unbilled_amount)
    assert row["tracked_minutes"] == 0
    assert row["ar_balance"] == _money(open_balance)
    assert row["trust_balance"] == _money(trust_balance)
    if upcoming:
        assert row["next_deadline_date"] == upcoming[0][0].isoformat()
        assert row["next_deadline_title"] == upcoming[0][1]
    else:
        assert row["next_deadline_date"] is None and row["next_deadline_title"] is None
    assert detail["totals"] == {
        "billed_to_date": _money(billed),
        "collected_to_date": _money(collected),
        "written_off": _money(written_off),
        "unbilled_amount": _money(unbilled_amount),
        "ar_balance": _money(open_balance),
        "ar_overdue": _money(overdue),
        "trust_balance": _money(trust_balance),
        "trust_cleared_balance": _money(trust_cleared),
        "trust_minimum": detail["totals"]["trust_minimum"],
    }
    assert detail["totals"]["trust_minimum"] in (None, "5000.00")
    assert detail["counts"]["open_invoices"] == open_invoices
    assert detail["counts"]["open_deadlines"] == _scalar(
        world, "SELECT count(*) FROM deadlines WHERE matter_id = :m AND status = 'OPEN'", m=matter_id
    )
    assert detail["counts"]["filed_emails"] == _scalar(
        world, "SELECT count(*) FROM filed_emails WHERE matter_id = :m", m=matter_id
    )
    assert detail["counts"]["settlements"] == _scalar(
        world,
        "SELECT count(*) FROM settlement_statements WHERE matter_id = :m AND status <> 'VOID'",
        m=matter_id,
    )


def test_next_deadline_due_on_the_firms_today_shows_when_utc_is_already_tomorrow(
    world: Engine, apps: tuple[SignIn, SignInAs], monkeypatch: pytest.MonkeyPatch
) -> None:
    # 2026-11-21 02:00 UTC is still 2026-11-20 in New York: a deadline due the 20th is still ahead.
    instant = datetime(2026, 11, 21, 2, 0, tzinfo=UTC)
    monkeypatch.setattr(
        matters_queries, "firm_today", lambda session, firm_id: firm_today(session, firm_id, now=instant)
    )
    assert _scalar(world, "SELECT timezone FROM firms LIMIT 1") == "America/New_York"
    title = "000 Firm-day filing"
    with world.begin() as conn:
        matter_id = conn.execute(
            text(
                "INSERT INTO deadlines (firm_id, matter_id, title, due_date, source, calculated_by) "
                "SELECT m.firm_id, m.matter_id, :t, DATE '2026-11-20', 'MANUAL', u.user_id "
                "FROM matters m, users u WHERE u.full_name = 'Eleanor Vance' "
                "AND m.status <> 'CLOSED' ORDER BY m.matter_number LIMIT 1 RETURNING matter_id"
            ),
            {"t": title},
        ).scalar_one()
    try:
        client = apps[0]("MANAGING_PARTNER")
        detail = _ok(client.get(f"/api/matters/{matter_id}"))
        assert detail["next_deadline_date"] == "2026-11-20"
        assert detail["next_deadline_title"] == title
        row = next(m for m in _get_all(client) if m["matter_id"] == str(matter_id))
        assert row["next_deadline_date"] == "2026-11-20"
    finally:
        with world.begin() as conn:
            conn.execute(text("DELETE FROM deadlines WHERE title = :t"), {"t": title})


def test_time_on_a_contingency_matter_is_tracked_not_unbilled(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    released = (
        "SELECT t.matter_id, sum(t.billable_minutes) FROM time_entries t "
        "JOIN matters m ON m.matter_id = t.matter_id "
        "WHERE m.billing_arrangement = :a AND t.status = 'RELEASED' AND t.is_billable "
        "GROUP BY t.matter_id HAVING sum(t.billable_minutes) > 0 ORDER BY t.matter_id LIMIT 1"
    )
    found = _rows(world, released, a="CONTINGENCY")
    assert found, "the demo has a contingency matter with released, billable time"
    matter_id, minutes = str(found[0][0]), int(found[0][1])
    client = apps[0]("MANAGING_PARTNER")
    row = next(m for m in _get_all(client) if m["matter_id"] == matter_id)
    assert row["billing_arrangement"] == "CONTINGENCY"
    assert row["unbilled_minutes"] == 0 and row["unbilled_amount"] == "0.00"
    assert row["tracked_minutes"] == minutes > 0
    detail = _ok(client.get(f"/api/matters/{matter_id}"))
    assert detail["unbilled_minutes"] == 0 and detail["tracked_minutes"] == minutes
    assert detail["totals"]["unbilled_amount"] == "0.00"

    everything = _get_all(client)
    hourly = [m for m in everything if m["billing_arrangement"] in ("HOURLY", "HYBRID")]
    others = [m for m in everything if m["billing_arrangement"] not in ("HOURLY", "HYBRID")]
    assert all(m["tracked_minutes"] == 0 for m in hourly)
    assert all(m["unbilled_minutes"] == 0 and m["unbilled_amount"] == "0.00" for m in others)


def test_detail_shape(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    row = _get_all(client)[0]
    detail = _ok(client.get(f"/api/matters/{row['matter_id']}"))
    assert detail["walled"] is False
    assert {"closed_date", "claim_number", "fee_cap_amount", "contingency_percent", "team", "parties"} <= set(
        detail
    )
    assert set(detail["billing_terms"]) == {
        "arrangement", "rates_source", "payment_terms_days", "split_payers",
    }  # fmt: skip
    assert detail["billing_terms"]["arrangement"] == row["billing_arrangement"]
    assert detail["billing_terms"]["rates_source"] in {"MATTER", "CLIENT", "FIRM"}
    assert set(detail["counts"]) == {"open_deadlines", "filed_emails", "open_invoices", "settlements"}
    team_size = _scalar(world, "SELECT count(*) FROM matter_team WHERE matter_id = :m", m=row["matter_id"])
    assert len(detail["team"]) == team_size
    if detail["team"]:
        assert set(detail["team"][0]) == {"user_id", "name", "team_role", "rate"}
        assert detail["team"][0]["team_role"] == "RESPONSIBLE"
    party_count = _scalar(
        world, "SELECT count(*) FROM matter_parties WHERE matter_id = :m", m=row["matter_id"]
    )
    assert len(detail["parties"]) == party_count
    _fails(client.get(f"/api/matters/{uuid4()}"), 404, "MATTER_NOT_FOUND")
    assert client.get("/api/matters/not-an-id").status_code == 422


def test_time_route(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    matter_id = _scalar(
        world,
        "SELECT matter_id FROM time_entries WHERE status = 'BILLED' "
        "GROUP BY matter_id ORDER BY count(*) DESC, matter_id LIMIT 1",
    )
    base = f"/api/matters/{matter_id}/time"
    wide = f"{base}?from=2000-01-01&to=2100-01-01"
    everything = _ok(client.get(wide))
    expected = _rows(
        world,
        "SELECT actual_minutes, billable_minutes, amount FROM time_entries WHERE matter_id = :m",
        m=str(matter_id),
    )
    assert len(everything["entries"]) == len(expected)
    assert everything["totals"]["minutes"] == sum(r[0] for r in expected)
    assert everything["totals"]["billable_minutes"] == sum(r[1] for r in expected)
    amounts = sum((r[2] or Decimal("0") for r in expected), Decimal("0"))
    assert everything["totals"]["amount"] == _money(amounts)
    entry = everything["entries"][0]
    assert set(entry) == {
        "entry_id", "entry_date", "timekeeper_name", "minutes", "billable_minutes", "narrative",
        "status", "rate", "amount", "invoice_number",
    }  # fmt: skip
    dates = [e["entry_date"] for e in everything["entries"]]
    assert dates == sorted(dates, reverse=True)

    billed = _ok(client.get(f"{wide}&status=BILLED"))["entries"]
    assert billed and all(e["status"] == "BILLED" and e["invoice_number"] for e in billed)
    assert {e["entry_id"] for e in billed} <= {e["entry_id"] for e in everything["entries"]}
    released = _ok(client.get(f"{wide}&status=RELEASED"))["entries"]
    assert all(e["status"] == "RELEASED" and e["invoice_number"] is None for e in released)

    window = _ok(client.get(base))["entries"]
    firm_day = firm_today_for(world)
    cutoff = (firm_day - timedelta(days=90)).isoformat()
    assert all(cutoff <= e["entry_date"] <= firm_day.isoformat() for e in window)
    one_day = billed[0]["entry_date"]
    narrow = _ok(client.get(f"{base}?from={one_day}&to={one_day}"))["entries"]
    assert narrow and all(e["entry_date"] == one_day for e in narrow)

    _fails(client.get(f"{base}?status=NOPE"), 400, "INVALID_FILTER")
    _fails(client.get(f"{base}?from=yesterday"), 400, "INVALID_DATE")
    _fails(client.get(f"{base}?from=2026-02-01&to=2026-01-01"), 400, "INVALID_FILTER")
    _fails(client.get(f"/api/matters/{uuid4()}/time"), 404, "MATTER_NOT_FOUND")


def test_invoices_route(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    matter_id = _scalar(
        world,
        "SELECT matter_id FROM invoices WHERE status IN ('ISSUED', 'SENT') "
        "GROUP BY matter_id ORDER BY count(*) DESC, matter_id LIMIT 1",
    )
    found = _ok(client.get(f"/api/matters/{matter_id}/invoices"))
    invoices = found["invoices"]
    assert invoices
    assert set(invoices[0]) == {
        "invoice_id", "invoice_number", "invoice_date", "due_date", "total", "paid", "adjusted",
        "balance", "status", "days_past_due",
    }  # fmt: skip
    dates = [i["invoice_date"] for i in invoices]
    assert dates == sorted(dates, reverse=True)
    for invoice in invoices:
        total, paid, adjusted = (Decimal(invoice[k]) for k in ("total", "paid", "adjusted"))
        if invoice["status"] == "VOID":
            assert invoice["balance"] == "0.00"
        else:
            assert Decimal(invoice["balance"]) == total - paid - adjusted
        late = (firm_today_for(world) - date.fromisoformat(invoice["due_date"])).days
        expected_late = max(late, 0) if Decimal(invoice["balance"]) > 0 else 0
        assert invoice["days_past_due"] == expected_late
    live = [i for i in invoices if i["status"] != "VOID"]
    assert found["totals"] == {
        "total": _money(sum((Decimal(i["total"]) for i in live), Decimal("0"))),
        "paid": _money(sum((Decimal(i["paid"]) for i in live), Decimal("0"))),
        "adjusted": _money(sum((Decimal(i["adjusted"]) for i in live), Decimal("0"))),
        "balance": _money(sum((Decimal(i["balance"]) for i in live), Decimal("0"))),
    }
    detail = _ok(client.get(f"/api/matters/{matter_id}"))
    memo_sql = "SELECT credit_of_invoice_id IS NULL FROM invoices WHERE invoice_id = :i"
    credit_free = [i for i in live if _scalar(world, memo_sql, i=i["invoice_id"])]
    open_balance = sum((Decimal(i["balance"]) for i in credit_free), Decimal("0"))
    assert detail["totals"]["ar_balance"] == _money(open_balance)
    _fails(client.get(f"/api/matters/{uuid4()}/invoices"), 404, "MATTER_NOT_FOUND")


def test_the_list_does_not_query_per_matter(world: Engine, apps: tuple[SignIn, SignInAs]) -> None:
    client = apps[0]("MANAGING_PARTNER")
    statements: list[str] = []

    def _count(conn: Any, cursor: Any, statement: str, *rest: Any) -> None:
        statements.append(statement)

    def _statements_for(limit: int) -> int:
        statements.clear()
        event.listen(world, "before_cursor_execute", _count)
        try:
            found = _ok(client.get(f"/api/matters?status=ALL&limit={limit}"))["matters"]
        finally:
            event.remove(world, "before_cursor_execute", _count)
        assert len(found) == min(limit, _scalar(world, "SELECT count(*) FROM matters"))
        return len(statements)

    assert _scalar(world, "SELECT count(*) FROM matters") > 5
    assert _statements_for(1000) == _statements_for(2)


def test_the_wall_hides_the_ostrander_matter_from_samuel_brandt(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    walled = str(
        _scalar(
            world,
            "SELECT w.matter_id FROM ethical_walls w JOIN users u ON u.user_id = w.user_id "
            "WHERE u.full_name = 'Samuel Brandt'",
        )
    )
    manager = apps[0]("MANAGING_PARTNER")
    seen = _ok(manager.get(f"/api/matters/{walled}"))
    assert seen["client_name"] == "Ostrander Marine Supply" and seen["walled"] is False
    assert walled in {m["matter_id"] for m in _get_all(manager)}

    samuel = apps[1]("Samuel Brandt")
    assert walled not in {m["matter_id"] for m in _get_all(samuel)}
    _fails(samuel.get(f"/api/matters/{walled}"), 404, "MATTER_NOT_FOUND")
    _fails(samuel.get(f"/api/matters/{walled}/time"), 404, "MATTER_NOT_FOUND")
    _fails(samuel.get(f"/api/matters/{walled}/invoices"), 404, "MATTER_NOT_FOUND")
    assert walled not in {m["matter_id"] for m in _get_all(samuel, "&q=Ostrander")}


def test_a_role_without_view_all_matters_sees_only_its_matters(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    mine = {
        str(r[0])
        for r in _rows(
            world,
            "SELECT t.matter_id FROM matter_team t JOIN users u ON u.user_id = t.user_id "
            "WHERE u.full_name = 'Daniel Okafor' "
            "UNION SELECT m.matter_id FROM matters m JOIN users u ON u.user_id = m.responsible_attorney_id "
            "WHERE u.full_name = 'Daniel Okafor'",
        )
    }
    everyone = _get_all(apps[0]("MANAGING_PARTNER"))
    outside = next(m for m in everyone if m["matter_id"] not in mine)
    daniel = apps[1]("Daniel Okafor")
    visible = _get_all(daniel)
    assert visible and {m["matter_id"] for m in visible} == mine & {m["matter_id"] for m in everyone}
    assert all(m["unbilled_amount"] is not None and m["ar_balance"] is not None for m in visible)
    assert [m["practice_area"] for m in visible] == [
        m["practice_area"] for m in everyone if m["matter_id"] in mine
    ]
    areas = _ok(daniel.get("/api/matters?status=ALL"))["practice_areas"]
    assert set(areas) == {m["practice_area"] for m in visible}
    _fails(daniel.get(f"/api/matters/{outside['matter_id']}"), 404, "MATTER_NOT_FOUND")
    _fails(daniel.get(f"/api/matters/{outside['matter_id']}/time"), 404, "MATTER_NOT_FOUND")
    _fails(daniel.get(f"/api/matters/{outside['matter_id']}/invoices"), 404, "MATTER_NOT_FOUND")
    own = _ok(daniel.get(f"/api/matters/{next(iter(mine & {m['matter_id'] for m in everyone}))}"))
    assert own["totals"]["ar_balance"] is not None


def test_money_is_hidden_from_someone_off_the_team_without_financials(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    gerald = apps[1]("Gerald Ashby")  # Of Counsel: sees every matter, no view_firm_financials
    mine = {
        str(r[0])
        for r in _rows(
            world,
            "SELECT t.matter_id FROM matter_team t JOIN users u ON u.user_id = t.user_id "
            "WHERE u.full_name = 'Gerald Ashby' "
            "UNION SELECT m.matter_id FROM matters m JOIN users u ON u.user_id = m.responsible_attorney_id "
            "WHERE u.full_name = 'Gerald Ashby'",
        )
    }
    rows = _get_all(gerald)
    others = [m for m in rows if m["matter_id"] not in mine]
    assert others
    for m in others:
        assert m["unbilled_amount"] is None and m["ar_balance"] is None
    assert any(m["trust_balance"] is not None for m in others)
    assert all(isinstance(m["unbilled_minutes"], int) for m in others)
    target = others[0]["matter_id"]
    detail = _ok(gerald.get(f"/api/matters/{target}"))
    money = ("billed_to_date", "collected_to_date", "written_off", "unbilled_amount", "ar_balance")
    assert all(detail["totals"][k] is None for k in (*money, "ar_overdue"))
    assert detail["fee_cap_amount"] is None
    assert all(member["rate"] is None for member in detail["team"])
    invoices = _ok(gerald.get(f"/api/matters/{target}/invoices"))
    assert all(i["total"] is None and i["balance"] is None for i in invoices["invoices"])
    assert all(v is None for v in invoices["totals"].values())
    time = _ok(gerald.get(f"/api/matters/{target}/time?from=2000-01-01&to=2100-01-01"))
    assert all(e["rate"] is None and e["amount"] is None for e in time["entries"])
    assert time["totals"]["amount"] is None

    on_team = [m for m in rows if m["matter_id"] in mine and m["unbilled_amount"] is not None]
    assert len(on_team) == len([m for m in rows if m["matter_id"] in mine])


def test_time_for_a_role_without_view_all_time_is_only_their_own(
    world: Engine, apps: tuple[SignIn, SignInAs]
) -> None:
    daniel = apps[1]("Daniel Okafor")  # Associate: no view_all_time
    matter_id = _get_all(daniel)[0]["matter_id"]
    window = "?from=2000-01-01&to=2100-01-01"
    found = _ok(daniel.get(f"/api/matters/{matter_id}/time{window}"))
    everyone = _ok(apps[0]("MANAGING_PARTNER").get(f"/api/matters/{matter_id}/time{window}"))
    assert all(e["timekeeper_name"] == "Daniel Okafor" for e in found["entries"])
    assert len(found["entries"]) <= len(everyone["entries"])
    own = [e for e in everyone["entries"] if e["timekeeper_name"] == "Daniel Okafor"]
    assert [e["entry_id"] for e in found["entries"]] == [e["entry_id"] for e in own]
