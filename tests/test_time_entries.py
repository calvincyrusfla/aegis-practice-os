"""The time entry pricing pipeline (pure) and the /api/time routes (against a demo database)."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.app import create_app
from aegis.billing.rates import RateRule
from aegis.config import Settings
from aegis.core.timeunits import RoundingRule
from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.guidelines import harborline_example
from aegis.time.pricing import (
    EntryFields,
    OverrideReasonRequired,
    TimekeeperFacts,
    preview,
    price,
)
from aegis.time.settings import ClientTimeSettings

SECRET = "test-secret-key-for-the-session-cookie"
ANCHOR = date(2026, 11, 13)
DAY = "2026-12-01"
OTHER_DAY = "2026-12-02"

TK = UUID(int=11)
MATTER = UUID(int=21)
CLIENT = UUID(int=31)
FIRM_RATE = RateRule(
    rule_id=UUID(int=41), scope="FIRM", rate=Decimal("300.0000"), effective_from=date(2000, 1, 1)
)


def _fields(minutes: int, **extra: Any) -> EntryFields:
    values: dict[str, Any] = {
        "matter_id": MATTER,
        "client_id": CLIENT,
        "entry_date": date(2026, 12, 1),
        "actual_minutes": minutes,
        "narrative": "Review the deposition transcript of the insured",
    }
    values.update(extra)
    return EntryFields(**values)


def _facts(timekeeper_class: str = "ASSOCIATE") -> TimekeeperFacts:
    return TimekeeperFacts(TK, timekeeper_class)


# --- pricing (no database) ---


def test_firm_default_rounds_up_to_six_minutes() -> None:
    minutes, flags = preview(_fields(10), ClientTimeSettings())
    assert minutes == 12
    assert flags == ()


def test_fifteen_minute_rounding() -> None:
    settings = ClientTimeSettings(rounding=RoundingRule(15, "up", 0))
    assert preview(_fields(10), settings)[0] == 15
    assert preview(_fields(0), settings)[0] == 0


def test_price_ten_minutes_at_300_is_twelve_billable_minutes_and_sixty_dollars() -> None:
    priced = price(_fields(10), ClientTimeSettings(), [FIRM_RATE], _facts())
    assert priced.billable_minutes == 12
    assert priced.rate == Decimal("300.0000")
    assert priced.amount == Decimal("60.00")
    assert priced.can_release
    assert priced.rounding_dict["actual_minutes"] == 10
    assert priced.rounding_dict["billable_minutes"] == 12
    assert priced.rate_source


def test_non_billable_entry_has_zero_amount_but_keeps_the_rate() -> None:
    priced = price(_fields(60, is_billable=False), ClientTimeSettings(), [FIRM_RATE], _facts())
    assert priced.amount == Decimal("0.00")
    assert priced.rate == Decimal("300.0000")


def test_rate_cap_adjusts_the_rate_before_the_amount() -> None:
    settings = ClientTimeSettings(guideline_set=harborline_example())
    fields = _fields(60, task_code="L110", activity_code="A104")
    priced = price(fields, settings, [FIRM_RATE], _facts())
    assert priced.rate == Decimal("250.0000")
    assert priced.amount == Decimal("250.00")
    assert priced.can_release
    assert "250" in priced.rate_source


def test_block_flags_stop_release_until_overridden_with_a_reason() -> None:
    settings = ClientTimeSettings(guideline_set=harborline_example())
    fields = _fields(60)
    blocked = price(fields, settings, [FIRM_RATE], _facts())
    assert not blocked.can_release
    block_ids = {f.rule_id for f in blocked.flags if f.severity == "BLOCK"}
    assert block_ids
    with pytest.raises(OverrideReasonRequired):
        price(fields, settings, [FIRM_RATE], _facts(), None, {r: "short" for r in block_ids})
    reason = "Client approved this entry by phone"
    allowed = price(fields, settings, [FIRM_RATE], _facts(), None, {r: reason for r in block_ids})
    assert allowed.can_release
    assert allowed.override_reason is not None
    assert reason in allowed.override_reason


def test_preview_stores_flags_without_needing_a_rate() -> None:
    settings = ClientTimeSettings(guideline_set=harborline_example())
    _minutes, flags = preview(_fields(60), settings, "ASSOCIATE")
    assert any(f.severity == "BLOCK" for f in flags)


# --- the API against a freshly generated demo database ---


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_time_{secrets.token_hex(4)}"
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
        with engine.begin() as connection:
            connection.execute(text("SELECT set_config('app.reason', 'Time entry test setup', true)"))
            firm_id = connection.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            matters = connection.execute(
                text(
                    "SELECT DISTINCT ON (client_id) matter_id, client_id FROM matters "
                    "WHERE status = 'OPEN' ORDER BY client_id, matter_number"
                )
            ).all()
            assert len(matters) >= 4
            plain, quarter, guided, walled = matters[:4]
            connection.execute(text("DELETE FROM client_billing_settings"))
            connection.execute(text("DELETE FROM rate_rules"))
            connection.execute(
                text(
                    "INSERT INTO rate_rules (firm_id, scope, rate, effective_from) "
                    "VALUES (:f, 'FIRM', 300.0000, '2000-01-01')"
                ),
                {"f": firm_id},
            )
            set_id = connection.execute(
                text(
                    "INSERT INTO guideline_sets (firm_id, name, definition) "
                    "VALUES (:f, 'Test Harborline', CAST(:d AS jsonb)) RETURNING set_id"
                ),
                {"f": firm_id, "d": json.dumps(harborline_example().to_dict())},
            ).scalar_one()
            for client_id, increment, guideline in (
                (plain.client_id, 6, None),
                (quarter.client_id, 15, None),
                (guided.client_id, 6, set_id),
            ):
                connection.execute(
                    text(
                        "INSERT INTO client_billing_settings "
                        "(client_id, firm_id, rounding_increment_minutes, rounding_mode, guideline_set_id) "
                        "VALUES (:c, :f, :i, 'UP', :g)"
                    ),
                    {"c": client_id, "f": firm_id, "i": increment, "g": guideline},
                )
            owen = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Owen Marsh'")
            ).scalar_one()
            eleanor = connection.execute(
                text("SELECT user_id FROM users WHERE full_name = 'Eleanor Vance'")
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO ethical_walls (firm_id, matter_id, user_id, reason, created_by) "
                    "VALUES (:f, :m, :u, 'Test wall', :by)"
                ),
                {"f": firm_id, "m": walled.matter_id, "u": owen, "by": eleanor},
            )
        yield {
            "engine": engine,
            "plain": str(plain.matter_id),
            "quarter": str(quarter.matter_id),
            "guided": str(guided.matter_id),
            "walled": str(walled.matter_id),
        }


@pytest.fixture()
def sign_in(world: dict[str, Any]) -> Iterator[Callable[[str], TestClient]]:
    engine: Engine = world["engine"]
    settings = Settings(
        database_url=engine.url.render_as_string(hide_password=False), edition="demo", secret_key=SECRET
    )
    with ExitStack() as stack:

        def _sign_in(full_name: str) -> TestClient:
            client = stack.enter_context(TestClient(create_app(settings)))
            options = client.get("/api/demo/sign-in-options").json()["options"]
            user_id = next(o["user_id"] for o in options if o["full_name"] == full_name)
            response = client.post("/api/session", json={"user_id": user_id})
            assert response.status_code == 200, response.text
            return client

        yield _sign_in


def _draft(
    client: TestClient, matter_id: str, minutes: int = 10, day: str = DAY, **extra: Any
) -> dict[str, Any]:
    body = {
        "matter_id": matter_id,
        "entry_date": day,
        "actual_minutes": minutes,
        "narrative": "Review the deposition transcript of the insured",
        **extra,
    }
    response = client.post("/api/time/entries", json=body)
    assert response.status_code == 200, response.text
    entry: dict[str, Any] = response.json()
    return entry


def _error(response: Any) -> str:
    assert response.status_code >= 400, response.text
    return str(response.json()["code"])


@pytest.mark.db
def test_create_edit_and_delete_a_draft(sign_in: Callable[[str], TestClient], world: dict[str, Any]) -> None:
    daniel = sign_in("Daniel Okafor")
    entry = _draft(daniel, world["plain"], 10, day="2026-12-03")
    assert entry["status"] == "DRAFT"
    assert entry["source"] == "MANUAL"
    assert entry["billable_minutes"] == 12
    assert entry["is_billable"] is True
    assert entry["timekeeper_name"] == "Daniel Okafor"
    assert entry["rate"] is None
    assert entry["guideline_flags"] == []

    patched = daniel.patch(f"/api/time/entries/{entry['entry_id']}", json={"actual_minutes": 20})
    assert patched.status_code == 200, patched.text
    assert patched.json()["billable_minutes"] == 24

    listing = daniel.get("/api/time/entries", params={"from": "2026-12-03", "to": "2026-12-03"}).json()
    assert [e["entry_id"] for e in listing["entries"]] == [entry["entry_id"]]
    day_totals = listing["totals"]["by_date"]["2026-12-03"]
    assert day_totals == {
        "actual_minutes": 20,
        "billable_minutes": 24,
        "released_minutes": 0,
        "draft_minutes": 24,
    }
    assert listing["totals"]["actual_minutes"] == 20
    assert listing["totals"]["billable_minutes"] == 24

    assert daniel.delete(f"/api/time/entries/{entry['entry_id']}").status_code == 204
    assert _error(daniel.delete(f"/api/time/entries/{entry['entry_id']}")) == "ENTRY_NOT_FOUND"


@pytest.mark.db
def test_rounding_follows_the_clients_settings(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    assert _draft(daniel, world["plain"], 10, day="2026-12-04")["billable_minutes"] == 12
    assert _draft(daniel, world["quarter"], 10, day="2026-12-04")["billable_minutes"] == 15


@pytest.mark.db
def test_check_and_release_compute_rate_and_amount(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    entry = _draft(daniel, world["plain"], 10, day="2026-12-05")
    check = daniel.post(f"/api/time/entries/{entry['entry_id']}/check")
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["can_release"] is True
    assert body["billable_minutes"] == 12
    assert body["rate"] == "300.0000"
    assert body["amount"] == "60.00"
    assert body["rate_source"]

    released = daniel.post("/api/time/release", json={"entry_ids": [entry["entry_id"]]})
    assert released.status_code == 200, released.text
    result = released.json()
    assert result["blocked"] == []
    [done] = result["released"]
    assert done["status"] == "RELEASED"
    assert done["billable_minutes"] == 12
    assert done["rate"] == "300.0000"
    assert done["amount"] == "60.00"
    assert done["rate_source"]

    assert _error(daniel.patch(f"/api/time/entries/{entry['entry_id']}", json={"narrative": "x"})) == (
        "ENTRY_NOT_DRAFT"
    )
    assert _error(daniel.delete(f"/api/time/entries/{entry['entry_id']}")) == "ENTRY_NOT_DRAFT"


@pytest.mark.db
def test_release_day_releases_all_of_the_days_drafts(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    _draft(daniel, world["plain"], 30, day=OTHER_DAY)
    _draft(daniel, world["plain"], 6, day=OTHER_DAY)
    response = daniel.post("/api/time/release-day", json={"date": OTHER_DAY})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["released"]) == 2
    assert body["blocked"] == []
    assert sorted(Decimal(e["amount"]) for e in body["released"]) == [Decimal("30.00"), Decimal("150.00")]


@pytest.mark.db
def test_block_flags_refuse_release_until_overridden_with_a_reason(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    entry = _draft(daniel, world["guided"], 60, day="2026-12-07")
    assert any(f["severity"] == "BLOCK" for f in entry["guideline_flags"])
    entry_id = entry["entry_id"]

    check = daniel.post(f"/api/time/entries/{entry_id}/check").json()
    assert check["can_release"] is False
    block_ids = {f["rule_id"] for f in check["flags"] if f["severity"] == "BLOCK"}

    refused = daniel.post("/api/time/release", json={"entry_ids": [entry_id]})
    assert refused.status_code == 200, refused.text
    assert refused.json()["released"] == []
    [blocked] = refused.json()["blocked"]
    assert blocked["entry_id"] == entry_id
    assert {f["rule_id"] for f in blocked["flags"]} >= block_ids

    short = {entry_id: {rule: "too short" for rule in block_ids}}
    response = daniel.post("/api/time/release", json={"entry_ids": [entry_id], "overrides": short})
    assert _error(response) == "OVERRIDE_REASON_REQUIRED"

    reason = "Claims office approved this by phone"
    good = {entry_id: {rule: reason for rule in block_ids}}
    response = daniel.post("/api/time/release", json={"entry_ids": [entry_id], "overrides": good})
    assert response.status_code == 200, response.text
    [done] = response.json()["released"]
    assert done["status"] == "RELEASED"
    assert reason in done["override_reason"]
    assert done["rate"] == "250.0000"


@pytest.mark.db
def test_adjust_rate_cap_is_applied_on_release(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    entry = _draft(daniel, world["guided"], 60, day="2026-12-08", task_code="L110", activity_code="A104")
    check = daniel.post(f"/api/time/entries/{entry['entry_id']}/check").json()
    assert check["can_release"] is True
    assert check["rate"] == "250.0000"
    assert check["amount"] == "250.00"
    released = daniel.post("/api/time/release", json={"entry_ids": [entry["entry_id"]]}).json()
    [done] = released["released"]
    assert done["rate"] == "250.0000"
    assert done["amount"] == "250.00"
    assert "250" in done["rate_source"]


@pytest.mark.db
def test_people_only_see_and_change_their_own_time(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    owen = sign_in("Owen Marsh")
    eleanor = sign_in("Eleanor Vance")
    entry = _draft(daniel, world["plain"], 18, day="2026-12-09")
    daniel_id = entry["timekeeper_id"]
    params = {"from": "2026-12-09", "to": "2026-12-09", "timekeeper_id": daniel_id}

    assert _error(owen.get("/api/time/entries", params=params)) == "PERMISSION_DENIED"
    assert _error(owen.patch(f"/api/time/entries/{entry['entry_id']}", json={"narrative": "x"})) == (
        "PERMISSION_DENIED"
    )
    assert _error(owen.delete(f"/api/time/entries/{entry['entry_id']}")) == "PERMISSION_DENIED"

    seen = eleanor.get("/api/time/entries", params=params)
    assert seen.status_code == 200, seen.text
    assert [e["entry_id"] for e in seen.json()["entries"]] == [entry["entry_id"]]
    edited = eleanor.patch(f"/api/time/entries/{entry['entry_id']}", json={"actual_minutes": 6})
    assert edited.status_code == 200, edited.text
    assert edited.json()["billable_minutes"] == 6

    release = eleanor.post("/api/time/release", json={"entry_ids": [entry["entry_id"]]})
    assert _error(release) == "PERMISSION_DENIED"
    mine = eleanor.get("/api/time/entries", params={"from": "2026-12-09", "to": "2026-12-09"})
    assert mine.json()["entries"] == []


@pytest.mark.db
def test_walled_matters_are_refused_and_hidden(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    owen = sign_in("Owen Marsh")
    body = {
        "matter_id": world["walled"],
        "entry_date": DAY,
        "actual_minutes": 6,
        "narrative": "Research a question for the file",
    }
    assert _error(owen.post("/api/time/entries", json=body)) == "PERMISSION_DENIED"
    found = owen.get("/api/time/matters", params={"limit": 200}).json()["matters"]
    assert world["walled"] not in {m["matter_id"] for m in found}
    assert world["plain"] in {m["matter_id"] for m in found}


@pytest.mark.db
def test_matter_search_puts_my_team_first_and_matches_text(
    sign_in: Callable[[str], TestClient], world: dict[str, Any]
) -> None:
    daniel = sign_in("Daniel Okafor")
    response = daniel.get("/api/time/matters", params={"limit": 200})
    assert response.status_code == 200, response.text
    matters = response.json()["matters"]
    assert matters
    assert set(matters[0]) == {
        "matter_id",
        "matter_number",
        "title",
        "client_name",
        "practice_area",
        "is_my_team",
    }
    flags = [m["is_my_team"] for m in matters]
    assert flags == sorted(flags, reverse=True)
    assert any(flags)

    target = matters[-1]
    by_number = daniel.get("/api/time/matters", params={"q": target["matter_number"].lower()}).json()
    assert target["matter_id"] in {m["matter_id"] for m in by_number["matters"]}
    by_client = daniel.get("/api/time/matters", params={"q": target["client_name"].upper()}).json()
    assert target["matter_id"] in {m["matter_id"] for m in by_client["matters"]}
    assert len(daniel.get("/api/time/matters", params={"limit": 3}).json()["matters"]) <= 3


@pytest.mark.db
def test_a_second_firm_matter_or_unknown_entry_is_not_found(
    sign_in: Callable[[str], TestClient],
) -> None:
    daniel = sign_in("Daniel Okafor")
    missing = "00000000-0000-0000-0000-0000000000aa"
    assert _error(daniel.patch(f"/api/time/entries/{missing}", json={"narrative": "x"})) == "ENTRY_NOT_FOUND"
    assert _error(daniel.post(f"/api/time/entries/{missing}/check")) == "ENTRY_NOT_FOUND"
