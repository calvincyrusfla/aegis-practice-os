"""Demo intake: Corvane Freight LLC with the open S6 conflict and Iris Calloway's unsigned letter.

docs/demo-edition.md sections 6.4 and 8 (S6).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, text

from aegis.demo.clients import build_clients
from aegis.demo.dates import FIRM_TIMEZONE, DemoCalendar
from aegis.demo.generate import generate
from aegis.demo.intake_history import CALLOWAY, CORVANE, IntakeData, build_intake_history
from aegis.demo.people import build_people
from tests.test_demo_generate import ANCHOR, fresh_engine

SEED = 2026
TABLES = (
    "prospects",
    "prospect_parties",
    "conflict_searches",
    "conflict_hits",
    "signature_requests",
    "outbox_messages",
)


def _build(seed: int = SEED) -> tuple[DemoCalendar, Any, IntakeData]:
    calendar = DemoCalendar(ANCHOR)
    people = build_people(seed, calendar)
    clients = build_clients(seed, calendar, people)
    return calendar, people, build_intake_history(seed, calendar, people, clients)


def _prospect(data: IntakeData, name: str) -> dict[str, Any]:
    return next(p for p in data.prospects if p["name"] == name)


def _local(moment: Any) -> Any:
    return moment.astimezone(ZoneInfo(FIRM_TIMEZONE))


# ------------------------------------------------------------ pure build


def test_build_is_deterministic() -> None:
    _, _, first = _build()
    _, _, second = _build()
    assert first == second
    ids = [p["prospect_id"] for p in first.prospects]
    ids += [p["prospect_party_id"] for p in first.prospect_parties]
    ids += [s["search_id"] for s in first.conflict_searches]
    ids += [h["hit_id"] for h in first.conflict_hits]
    ids += [r["request_id"] for r in first.signature_requests]
    ids += [m["message_id"] for m in first.outbox_messages]
    assert len(ids) == len(set(ids))


def test_corvane_has_open_current_client_hit() -> None:
    calendar, people, data = _build()
    corvane = _prospect(data, CORVANE)
    assert corvane["kind"] == "ORGANIZATION"
    assert corvane["practice_area"] == "Commercial transactions"
    assert corvane["billing_arrangement"] == "HOURLY"
    assert corvane["status"] == "CONFLICT_CHECK"
    assert corvane["responsible_attorney_id"] == people.user_ids["TW"]
    parties = [p for p in data.prospect_parties if p["prospect_id"] == corvane["prospect_id"]]
    assert ("Pellmont Builders, Inc.", "ADVERSE_PARTY") in {(p["name"], p["role"]) for p in parties}
    assert len(parties) == 2
    searches = [s for s in data.conflict_searches if s["prospect_id"] == corvane["prospect_id"]]
    assert len(searches) == 1
    search = searches[0]
    assert search["run_by"] == people.user_ids["HK"]
    assert _local(search["run_at"]).date() == calendar.offset(-2)
    hits = [h for h in data.conflict_hits if h["search_id"] == search["search_id"]]
    assert search["hit_count"] == len(hits)
    serious = [h for h in hits if h["kind"] == "CURRENT_CLIENT_ADVERSE"]
    assert len(serious) == 1
    hit = serious[0]
    assert hit["matched_name"] == "Pellmont Builders, Inc."
    assert hit["matched_client_id"] is not None
    assert hit["resolution"] == "OPEN"
    assert hit["score"] == Decimal("1.000")
    assert hits[0] is hit  # the most serious kind comes first


def test_calloway_is_clean_and_letter_sent() -> None:
    calendar, people, data = _build()
    calloway = _prospect(data, CALLOWAY)
    assert calloway["kind"] == "PERSON"
    assert calloway["practice_area"] == "Employment"
    assert calloway["billing_arrangement"] == "HOURLY"
    assert calloway["terms"]["retainer_amount"] == "5000.00"
    assert calloway["status"] == "ENGAGEMENT_SENT"
    assert calloway["responsible_attorney_id"] == people.user_ids["TW"]
    search = next(s for s in data.conflict_searches if s["prospect_id"] == calloway["prospect_id"])
    assert search["hit_count"] == 0
    assert _local(search["run_at"]).date() == calendar.offset(-3)
    assert not [h for h in data.conflict_hits if h["search_id"] == search["search_id"]]

    (request,) = data.signature_requests
    assert request["subject_id"] == calloway["prospect_id"]
    assert request["status"] == "SENT"
    assert request["method"] == "SIMULATED"
    assert request["completed_at"] is None
    sent = _local(request["sent_at"])
    assert sent.date() == calendar.offset(-1)
    assert (sent.hour, sent.minute) == (11, 0)
    assert request["document"].startswith(b"%PDF")
    assert request["document_sha256"] == hashlib.sha256(request["document"]).hexdigest()
    assert len(request["token"]) == 64

    (message,) = data.outbox_messages
    assert message["kind"] == "ENGAGEMENT_LETTER"
    assert message["to_addresses"] == [calloway["email"]]
    assert message["related_id"] == request["request_id"]
    assert message["created_at"] == request["sent_at"]
    assert message["attachments"][0]["sha256"] == request["document_sha256"]


def test_contact_details_are_fictional() -> None:
    _, _, data = _build()
    for prospect in data.prospects:
        assert prospect["email"].endswith("@example.com")
        assert prospect["phone"].startswith("(555) 555-01") and len(prospect["phone"]) == 14
    assert all(r["signer_email"].endswith("@example.com") for r in data.signature_requests)


def test_other_seed_still_has_the_showcases() -> None:
    _, _, data = _build(7)
    kinds = [h["kind"] for h in data.conflict_hits]
    assert kinds.count("CURRENT_CLIENT_ADVERSE") == 1
    calloway = _prospect(data, CALLOWAY)
    search = next(s for s in data.conflict_searches if s["prospect_id"] == calloway["prospect_id"])
    assert search["hit_count"] == 0


# ------------------------------------------------------------ generated data


def _dump(engine: Engine) -> dict[str, list[tuple[str, ...]]]:
    dump: dict[str, list[tuple[str, ...]]] = {}
    with engine.connect() as connection:
        for table in TABLES:
            columns = [
                name
                for (name,) in connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :t "
                        "AND column_name <> 'updated_at' ORDER BY column_name"
                    ),
                    {"t": table},
                )
            ]
            rows = connection.execute(text(f'SELECT {", ".join(columns)} FROM "{table}"')).all()
            dump[table] = sorted(tuple(str(value) for value in row) for row in rows)
    return dump


@pytest.fixture(scope="module")
def generated(pg_admin_url: str) -> Iterator[Engine]:
    with fresh_engine(pg_admin_url) as engine:
        generate(engine, seed=SEED, anchor=ANCHOR)
        yield engine


@pytest.mark.db
def test_generated_prospects(generated: Engine) -> None:
    with generated.connect() as connection:
        prospects = dict(
            connection.execute(text("SELECT name, status FROM prospects")).tuples().all()
        )
        assert prospects == {CORVANE: "CONFLICT_CHECK", CALLOWAY: "ENGAGEMENT_SENT"}
        hits = connection.execute(
            text(
                "SELECT h.matched_name, h.resolution, u.full_name, "
                "(s.run_at AT TIME ZONE 'America/New_York')::date "
                "FROM conflict_hits h JOIN conflict_searches s ON s.search_id = h.search_id "
                "JOIN users u ON u.user_id = s.run_by WHERE h.kind = 'CURRENT_CLIENT_ADVERSE'"
            )
        ).tuples().all()
        assert hits == [("Pellmont Builders, Inc.", "OPEN", "Hannah Kerr", ANCHOR - timedelta(days=2))]
        request = connection.execute(
            text(
                "SELECT r.status, r.signer_name, (r.sent_at AT TIME ZONE 'America/New_York')::text, "
                "substring(r.document from 1 for 4) FROM signature_requests r "
                "WHERE r.document_kind = 'ENGAGEMENT_LETTER'"
            )
        ).tuples().one()
        assert request[0] == "SENT" and request[1] == CALLOWAY
        assert request[2] == f"{ANCHOR - timedelta(days=1)} 11:00:00"
        assert bytes(request[3]) == b"%PDF"
        outbox = connection.execute(
            text("SELECT count(*) FROM outbox_messages WHERE kind = 'ENGAGEMENT_LETTER'")
        ).scalar_one()
        assert outbox == 1


@pytest.mark.db
def test_generated_intake_is_deterministic(pg_admin_url: str) -> None:
    with fresh_engine(pg_admin_url) as first, fresh_engine(pg_admin_url) as second:
        generate(first, seed=SEED, anchor=ANCHOR)
        generate(second, seed=SEED, anchor=ANCHOR)
        assert _dump(first) == _dump(second)
