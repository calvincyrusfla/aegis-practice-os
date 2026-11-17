"""The dashboard JSON API, driven through TestClient on a demo database (docs/api-dashboard.md)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from aegis.config import Settings
from aegis.demo.generate import generate
from aegis.web import auth_routes
from aegis.web.routers import dashboard as dashboard_router
from aegis.web.routers import reports as reports_router
from tests.test_invoices import ANCHOR, SECRET, _fresh_engine

pytestmark = pytest.mark.db

MONEY = re.compile(r"^-?\d+\.\d{2}$")
ALL_TILES = {
    "ar_aging",
    "unbilled",
    "realization",
    "trust",
    "bill_run",
    "deadlines",
    "conflicts",
    "portal",
    "my_day",
}
BUCKETS = ["0-30", "31-60", "61-90", "91-120", "120+"]


@pytest.fixture(scope="module")
def world(pg_admin_url: str) -> Iterator[Engine]:
    with _fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=2026, anchor=ANCHOR)
        yield engine


@pytest.fixture()
def sign_in(world: Engine) -> Iterator[Callable[[str | None, str | None], TestClient]]:
    """Sign in by role key (the first demo user of that role) or by full name."""
    settings = Settings(
        database_url=world.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(role_key: str | None, full_name: str | None = None) -> TestClient:
            app = FastAPI()
            app.state.settings = settings
            app.state.engine = world
            auth_routes.install_error_handlers(app)
            app.include_router(auth_routes.router)
            app.include_router(dashboard_router.router)
            app.include_router(reports_router.router)
            client = stack.enter_context(TestClient(app))
            user_id: str | None = None
            if full_name is not None:
                with world.connect() as conn:
                    user_id = str(
                        conn.execute(
                            text("SELECT user_id FROM users WHERE full_name = :n"), {"n": full_name}
                        ).scalar_one()
                    )
            elif role_key is not None:
                options = client.get("/api/demo/sign-in-options").json()["options"]
                user_id = next(o["user_id"] for o in options if o["role_key"] == role_key)
            if user_id is not None:
                assert client.post("/api/session", json={"user_id": user_id}).status_code == 200
            return client

        yield _sign_in


def _tiles(client: TestClient, as_of: date = ANCHOR) -> dict[str, Any]:
    response = client.get("/api/dashboard", params={"as_of": as_of.isoformat()})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["as_of"] == as_of.isoformat()
    assert body["firm_name"]
    tiles: dict[str, Any] = body["tiles"]
    return tiles


def test_requires_a_session(sign_in: Callable[[str | None, str | None], TestClient]) -> None:
    assert sign_in(None, None).get("/api/dashboard").status_code == 401


def test_bad_date_is_refused(sign_in: Callable[[str | None, str | None], TestClient]) -> None:
    response = sign_in("MANAGING_PARTNER", None).get("/api/dashboard", params={"as_of": "13/11/2026"})
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_DATE"


def test_default_as_of_is_a_date(sign_in: Callable[[str | None, str | None], TestClient]) -> None:
    body = sign_in("MANAGING_PARTNER", None).get("/api/dashboard").json()
    date.fromisoformat(body["as_of"])


def test_managing_partner_sees_every_tile(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    tiles = _tiles(sign_in("MANAGING_PARTNER", None))
    assert set(tiles) == ALL_TILES
    ar = tiles["ar_aging"]
    assert [b["bucket"] for b in ar["buckets"]] == BUCKETS
    assert all(MONEY.match(b["amount"]) and b["count"] >= 0 for b in ar["buckets"])
    assert MONEY.match(ar["total"]) and MONEY.match(ar["overdue_total"])
    assert sum(Decimal(b["amount"]) for b in ar["buckets"]) == Decimal(ar["total"])
    assert Decimal(ar["overdue_total"]) <= Decimal(ar["total"])
    unbilled = tiles["unbilled"]
    assert unbilled["minutes"] > 0 and MONEY.match(unbilled["amount"])
    assert 0 < len(unbilled["by_timekeeper"]) <= 8
    assert unbilled["oldest_entry_date"] is not None
    realization = tiles["realization"]
    assert realization["period_to"] == "2026-10-31" and realization["period_from"] == "2025-11-01"
    assert all(MONEY.match(realization[k]) for k in ("standard_value", "billed", "collected"))
    trust = tiles["trust"]
    assert MONEY.match(trust["total_balance"]) and trust["accounts"]
    assert sum(Decimal(a["balance"]) for a in trust["accounts"]) == Decimal(trust["total_balance"])
    assert isinstance(trust["pending_approvals"], int)
    assert set(tiles["deadlines"]) == {"overdue", "next_7_days"}
    assert set(tiles["conflicts"]) == {"unresolved_hits", "prospects"}
    conflicts = tiles["conflicts"]
    assert sum(p["open_hits"] for p in conflicts["prospects"]) == conflicts["unresolved_hits"]
    assert set(tiles["portal"]) == {"recent", "pending_checkouts"}
    assert set(tiles["my_day"]) == {
        "draft_minutes_today",
        "draft_minutes_yesterday",
        "open_suggestions",
        "running_timer",
    }
    run = tiles["bill_run"]
    assert run is None or {"run_id", "period", "status", "prebills_total", "by_state"} <= set(run)


def test_associate_sees_deadlines_my_day_and_own_unbilled(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    tiles = _tiles(sign_in("ASSOCIATE", None))
    assert {"deadlines", "my_day", "unbilled"} <= set(tiles)
    for hidden in ("ar_aging", "realization", "bill_run", "conflicts", "portal"):
        assert hidden not in tiles
    assert "by_timekeeper" in tiles["unbilled"]
    assert len(tiles["unbilled"]["by_timekeeper"]) <= 1


def test_unbilled_counts_only_hourly_matters_and_tracks_the_rest(
    world: Engine, sign_in: Callable[[str | None, str | None], TestClient]
) -> None:
    sql = (
        "SELECT m.billing_arrangement IN ('HOURLY', 'HYBRID') AS hourly, "
        "coalesce(sum(t.billable_minutes), 0) AS minutes, min(t.entry_date) AS oldest "
        "FROM time_entries t JOIN matters m ON m.matter_id = t.matter_id "
        "WHERE t.status = 'RELEASED' AND t.is_billable GROUP BY 1"
    )
    contingency = (
        "SELECT coalesce(sum(t.billable_minutes), 0) FROM time_entries t "
        "JOIN matters m ON m.matter_id = t.matter_id "
        "WHERE m.billing_arrangement = 'CONTINGENCY' AND t.status = 'RELEASED' AND t.is_billable"
    )
    with world.connect() as conn:
        found = {bool(r.hourly): (int(r.minutes), r.oldest) for r in conn.execute(text(sql))}
        on_contingency = int(conn.execute(text(contingency)).scalar_one())
    assert on_contingency > 0
    unbilled = _tiles(sign_in("MANAGING_PARTNER", None))["unbilled"]
    assert set(unbilled) == {"minutes", "amount", "by_timekeeper", "oldest_entry_date", "tracked_minutes"}
    hourly_minutes, hourly_oldest = found.get(True, (0, None))
    other_minutes = found.get(False, (0, None))[0]
    # Walls may hide a few matters from the user, so the tile is at most the firm-wide figure.
    assert 0 < unbilled["minutes"] <= hourly_minutes
    assert 0 < unbilled["tracked_minutes"] <= other_minutes
    assert hourly_oldest is not None and unbilled["oldest_entry_date"] >= hourly_oldest.isoformat()
    assert sum(p["minutes"] for p in unbilled["by_timekeeper"]) <= unbilled["minutes"]


def test_bookkeeper_sees_ar_aging_and_trust_but_not_conflicts(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    tiles = _tiles(sign_in("BOOKKEEPER", None))
    assert {"ar_aging", "trust"} <= set(tiles)
    assert "conflicts" not in tiles and "bill_run" not in tiles and "my_day" not in tiles


def test_portal_recent_has_the_s9_invoice_view(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    portal = _tiles(sign_in("MANAGING_PARTNER", None))["portal"]
    recent = portal["recent"]
    assert 0 < len(recent) <= 10
    assert any(r["label"].startswith("Viewed invoice") and r["client_name"] for r in recent)
    assert [r["occurred_at"] for r in recent] == sorted((r["occurred_at"] for r in recent), reverse=True)
    assert all(r["occurred_at"].endswith("Z") for r in recent)


def test_demo_deadlines_a_a3_and_a6_are_listed(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    coming = _tiles(sign_in("MANAGING_PARTNER", None))["deadlines"]["next_7_days"]
    by_title = {d["title"]: d for d in coming}
    for offset, title in (
        (0, "Response to motion to compel due"),
        (3, "Expert witness disclosure due"),
        (6, "Answer to amended complaint due"),
    ):
        assert by_title[title]["due_date"] == (ANCHOR + timedelta(days=offset)).isoformat()
    row = coming[0]
    assert set(row) == {
        "deadline_id",
        "due_date",
        "title",
        "matter_number",
        "assigned_to_name",
        "verification_status",
    }
    overdue = _tiles(sign_in("MANAGING_PARTNER", None))["deadlines"]["overdue"]
    assert all(d["due_date"] < ANCHOR.isoformat() for d in overdue)


def test_deadlines_list_the_users_own_first(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    coming = _tiles(sign_in(None, "Samuel Brandt"))["deadlines"]["next_7_days"]
    names = [d["assigned_to_name"] for d in coming]
    first_other = next((i for i, n in enumerate(names) if n != "Samuel Brandt"), len(names))
    assert "Samuel Brandt" in names
    assert all(n != "Samuel Brandt" for n in names[first_other:])


def test_low_retainers_match_the_demo(
    world: Engine, sign_in: Callable[[str | None, str | None], TestClient]
) -> None:
    sql = (
        "SELECT m.matter_number, b.cleared_balance FROM matter_trust_balances b "
        "JOIN matters m ON m.matter_id = b.matter_id "
        "JOIN matter_billing_terms t ON t.matter_id = m.matter_id "
        "WHERE t.trust_apply_consent = 'YES' AND b.cleared_balance < 5000 "
        "AND NOT EXISTS (SELECT 1 FROM ethical_walls w WHERE w.matter_id = m.matter_id) "
        "ORDER BY m.matter_number"
    )
    with world.connect() as conn:
        expected = [(r.matter_number, f"{r.cleared_balance:.2f}") for r in conn.execute(text(sql))]
    low = _tiles(sign_in("MANAGING_PARTNER", None))["trust"]["low_retainers"]
    assert [(r["matter_number"], r["cleared_balance"]) for r in low] == expected
    assert all(r["minimum"] == "5000.00" and r["client_name"] for r in low)


def test_ar_total_equals_the_aging_report(
    sign_in: Callable[[str | None, str | None], TestClient],
) -> None:
    client = sign_in("MANAGING_PARTNER", None)
    for as_of in (ANCHOR, ANCHOR - timedelta(days=45)):
        ar = _tiles(client, as_of)["ar_aging"]
        report = client.get("/api/reports/ar_aging", params={"as_of": as_of.isoformat()}).json()
        assert report["totals"]["balance"] == ar["total"]
        for bucket, key in zip(
            BUCKETS,
            ("bucket_0_30", "bucket_31_60", "bucket_61_90", "bucket_91_120", "bucket_over_120"),
            strict=True,
        ):
            row = next(b for b in ar["buckets"] if b["bucket"] == bucket)
            assert row["amount"] == report["totals"][key]


def test_walled_matters_add_nothing_for_samuel_brandt(
    world: Engine, sign_in: Callable[[str | None, str | None], TestClient]
) -> None:
    with world.begin() as conn:
        walled, number = conn.execute(
            text(
                "SELECT m.matter_id, m.matter_number FROM ethical_walls w "
                "JOIN matters m ON m.matter_id = w.matter_id "
                "JOIN users u ON u.user_id = w.user_id WHERE u.full_name = 'Samuel Brandt'"
            )
        ).one()
        conn.execute(
            text(
                "INSERT INTO deadlines (firm_id, matter_id, title, due_date, source, calculated_by) "
                "SELECT m.firm_id, m.matter_id, 'Wall test filing', :d, 'MANUAL', u.user_id "
                "FROM matters m, users u WHERE m.matter_id = :m AND u.full_name = 'Eleanor Vance'"
            ),
            {"d": ANCHOR + timedelta(days=1), "m": walled},
        )
    partner = _tiles(sign_in("MANAGING_PARTNER", None))
    assert "Wall test filing" in {d["title"] for d in partner["deadlines"]["next_7_days"]}
    samuel = _tiles(sign_in(None, "Samuel Brandt"))
    assert samuel["deadlines"]["next_7_days"]
    for key in ("overdue", "next_7_days"):
        assert all(d["matter_number"] != number for d in samuel["deadlines"][key])
    assert all(r["matter_number"] != number for r in samuel.get("trust", {}).get("low_retainers", []))
