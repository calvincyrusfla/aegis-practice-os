"""Intake service: prospects, engagement letter, signing simulator, outbox, opening the matter.

Runs on a demo database as aegis_app through firm_session. All people and firms are fictional.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from aegis.db import make_engine, upgrade_head
from aegis.demo.generate import generate
from aegis.errors import AegisError, NotFound, PermissionDenied
from aegis.intake.conflicts import normalize
from aegis.intake.outbox import Attachment, record_message
from aegis.intake.service import IntakeService, SigningService
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

pytestmark = pytest.mark.db

ANCHOR = date(2026, 11, 13)
HOURLY_TERMS = {
    "scope": "Advice on the lease dispute.",
    "hourly_rates": [{"title": "Partner", "rate": "425.00"}],
    "retainer_amount": "5000.00",
}


@contextmanager
def _fresh_engine(pg_admin_url: str) -> Iterator[Engine]:
    name = f"aegis_intake_service_{secrets.token_hex(4)}"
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
            firm_id = conn.execute(
                text("SELECT firm_id FROM firms WHERE name = 'Hale & Whitcombe LLP'")
            ).scalar_one()
            users = {
                row.full_name: row.user_id
                for row in conn.execute(text("SELECT user_id, full_name FROM users"))
            }
        yield {"engine": engine, "firm_id": firm_id, "users": users}


@contextmanager
def _as(world: dict[str, Any], name: str = "Eleanor Vance") -> Iterator[IntakeService]:
    user_id = world["users"][name]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        user = load_session_user(session, user_id, world["firm_id"], True)
        assert user is not None
        yield IntakeService(session, user)


def _code(call: Callable[[], object]) -> str:
    with pytest.raises(AegisError) as caught:
        call()
    return caught.value.code


def _owner(world: dict[str, Any], sql: str, **params: Any) -> Any:
    with world["engine"].begin() as conn:
        conn.execute(text("SELECT set_config('app.reason', 'Intake test setup', true)"))
        result = conn.execute(text(sql), params)
        return result.scalars().all() if result.returns_rows else []


def _set_status(world: dict[str, Any], prospect_id: UUID, status: str) -> None:
    _owner(world, "UPDATE prospects SET status = :s WHERE prospect_id = :p", s=status, p=prospect_id)


def _search(world: dict[str, Any], prospect_id: UUID, *, resolution: str = "OPEN") -> UUID:
    """Simulate a conflict search with one hit in the given resolution.

    Its terms are every current name and alias of the prospect and its parties, as a real search stores.
    """
    names = _owner(
        world,
        "SELECT n.name FROM prospects pr CROSS JOIN LATERAL unnest(ARRAY[pr.name::text] || pr.aliases) "
        "AS n(name) WHERE pr.prospect_id = :p UNION ALL SELECT n.name FROM prospect_parties pp "
        "CROSS JOIN LATERAL unnest(ARRAY[pp.name::text] || pp.aliases) AS n(name) WHERE pp.prospect_id = :p",
        p=prospect_id,
    )
    terms = [{"name": n, "normalized": normalize(n), "side": "PROSPECT", "role": None} for n in names]
    search_id: UUID = _owner(
        world,
        "INSERT INTO conflict_searches (firm_id, prospect_id, terms, run_by, hit_count) "
        "VALUES (:f, :p, CAST(:t AS jsonb), :u, 1) RETURNING search_id",
        f=world["firm_id"],
        p=prospect_id,
        t=json.dumps(terms),
        u=world["users"]["Gerald Ashby"],
    )[0]
    extra = ""
    if resolution != "OPEN":
        extra = ", resolution_reason, resolution, resolved_by, resolved_at"
    values = ""
    if resolution != "OPEN":
        values = ", 'Reviewed', :r, :u, now()"
    if resolution == "WAIVED":
        extra += ", consent_by, consent_on"
        values += ", 'Client counsel', current_date"
    _owner(
        world,
        "INSERT INTO conflict_hits (firm_id, search_id, searched_name, matched_name, kind, score"
        f"{extra}) VALUES (:f, :s, 'Name', 'Similar Name', 'NAME_SIMILAR', 0.800{values})",
        f=world["firm_id"],
        s=search_id,
        r=resolution,
        u=world["users"]["Gerald Ashby"],
    )
    return search_id


def _resolve(world: dict[str, Any], search_id: UUID) -> None:
    _owner(
        world,
        "UPDATE conflict_hits SET resolution = 'CLEARED', resolution_reason = 'Different person' "
        "WHERE search_id = :s",
        s=search_id,
    )


def _draft(world: dict[str, Any], name: str, **extra: Any) -> UUID:
    details: dict[str, Any] = {
        "email": "contact@example.com",
        "practice_area": "Litigation",
        "matter_title": "Lease dispute",
        "billing_arrangement": "HOURLY",
        "terms": HOURLY_TERMS,
        "responsible_attorney_id": world["users"]["Thomas Whitcombe"],
        **extra,
    }
    with _as(world) as svc:
        prospect = svc.create_prospect(kind="ORGANIZATION", name=name, **details)
        return prospect.prospect_id


def _cleared(world: dict[str, Any], name: str) -> UUID:
    prospect_id = _draft(world, name)
    _resolve(world, _search(world, prospect_id))
    _set_status(world, prospect_id, "CLEARED")
    return prospect_id


def _status(world: dict[str, Any], prospect_id: UUID) -> str:
    with _as(world) as svc:
        return svc.get_prospect(prospect_id).status


def test_full_path_draft_to_opened_matter(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        prospect = svc.create_prospect(
            kind="ORGANIZATION",
            name="Larkspur Lantern Works LLC",
            aliases=["Larkspur Lanterns", " "],
            email="owner@example.com",
            practice_area="Litigation",
            matter_title="Supplier contract dispute",
            billing_arrangement="HOURLY",
            responsible_attorney_id=world["users"]["Thomas Whitcombe"],
            terms=HOURLY_TERMS,
        )
        prospect_id = prospect.prospect_id
        assert prospect.status == "DRAFT"
        assert prospect.aliases == ["Larkspur Lanterns"]
        assert prospect.normalized_name
        svc.add_party(prospect_id, name="Quillon Freight Inc", role="ADVERSE_PARTY")
        svc.add_party(prospect_id, name="Mara Penhallow", role="WITNESS")
        assert len(svc.parties(prospect_id)) == 2

    # Not searched, not cleared: no letter.
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "NOT_CLEARED"

    # A search with an open hit blocks the letter even when the status says cleared.
    search_id = _search(world, prospect_id)
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "UNRESOLVED_HITS"
    _resolve(world, search_id)

    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
        assert len(sent.token) >= 32
        assert re.fullmatch(r"[A-Za-z0-9_-]+", sent.token)
        assert svc.get_prospect(prospect_id).status == "ENGAGEMENT_SENT"
        assert _code(lambda: svc.update_prospect(prospect_id, name="Other")) == "PROSPECT_LOCKED"
        assert _code(lambda: svc.send_engagement(prospect_id)) == "NOT_CLEARED"

    with world["engine"].begin() as conn:
        row = conn.execute(
            text(
                "SELECT document_kind, method, status, signer_email, "
                "left(encode(document, 'escape'), 5) AS head FROM signature_requests WHERE token = :t"
            ),
            {"t": sent.token},
        ).one()
        assert (row.document_kind, row.method, row.status) == ("ENGAGEMENT_LETTER", "SIMULATED", "SENT")
        assert row.signer_email == "owner@example.com"
        assert row.head == "%PDF-"
        message = conn.execute(
            text(
                "SELECT kind, to_addresses, attachments, related_id FROM outbox_messages "
                "WHERE message_id = :m"
            ),
            {"m": sent.message_id},
        ).one()
        assert message.kind == "ENGAGEMENT_LETTER"
        assert message.to_addresses == ["owner@example.com"]
        assert message.attachments[0]["filename"] == "engagement-letter.pdf"
        assert message.related_id == sent.request_id

    signing = SigningService(world["engine"])
    page = signing.signing_request(sent.token)
    assert page.can_sign and page.status == "SENT"
    assert page.document.startswith(b"%PDF-")
    assert page.firm_name == "Hale & Whitcombe LLP"

    with _as(world) as svc:
        assert _code(lambda: svc.open_matter(prospect_id)) == "NOT_ENGAGED"

    signed = signing.sign(sent.token, "  Larkspur Owner ")
    assert signed.status == "SIGNED" and signed.signer_name == "Larkspur Owner"
    assert signed.completed_at is not None and not signed.can_sign
    with _as(world) as svc:
        assert svc.get_prospect(prospect_id).status == "ENGAGED"

    # The link works once.
    assert _code(lambda: signing.sign(sent.token, "Someone Else")) == "SIGNATURE_ALREADY_COMPLETED"
    assert _code(lambda: signing.decline(sent.token, "Changed my mind")) == "SIGNATURE_ALREADY_COMPLETED"

    with _as(world) as svc:
        opened = svc.open_matter(prospect_id)
        assert opened.new_client
        assert re.fullmatch(r"\d{4}-\d{4}-001", opened.matter_number)
        assert re.fullmatch(r"CL-\d{4}-\d{4}", opened.client_number)
        assert opened.matter_number.split("-")[1] == opened.client_number.split("-")[2]
        assert svc.get_prospect(prospect_id).status == "OPENED"
        assert svc.get_prospect(prospect_id).opened_matter_id == opened.matter_id
        assert _code(lambda: svc.open_matter(prospect_id)) == "NOT_ENGAGED"

    with world["engine"].begin() as conn:
        matter = conn.execute(
            text(
                "SELECT status, billing_arrangement, responsible_attorney_id, engagement_signed_at, title "
                "FROM matters WHERE matter_id = :m"
            ),
            {"m": opened.matter_id},
        ).one()
        assert matter.status == "OPEN" and matter.billing_arrangement == "HOURLY"
        assert matter.responsible_attorney_id == world["users"]["Thomas Whitcombe"]
        assert matter.engagement_signed_at is not None
        team = conn.execute(
            text("SELECT user_id, team_role FROM matter_team WHERE matter_id = :m"), {"m": opened.matter_id}
        ).all()
        attorney = world["users"]["Thomas Whitcombe"]
        assert [(t.user_id, t.team_role) for t in team] == [(attorney, "RESPONSIBLE")]
        roles = conn.execute(
            text(
                "SELECT mp.role, p.name FROM matter_parties mp JOIN parties p USING (party_id) "
                "WHERE mp.matter_id = :m ORDER BY mp.role"
            ),
            {"m": opened.matter_id},
        ).all()
        assert [(r.role, r.name) for r in roles] == [
            ("ADVERSE_PARTY", "Quillon Freight Inc"),
            ("CLIENT", "Larkspur Lantern Works LLC"),
            ("WITNESS", "Mara Penhallow"),
        ]
        assert conn.execute(
            text("SELECT trust_apply_consent FROM matter_billing_terms WHERE matter_id = :m"),
            {"m": opened.matter_id},
        ).scalar_one() == "YES"
        assert conn.execute(
            text("SELECT status FROM clients WHERE client_id = :c"), {"c": opened.client_id}
        ).scalar_one() == "ACTIVE"


def test_flat_fee_terms_become_matter_billing_terms(world: dict[str, Any]) -> None:
    terms = {
        "scope": "Draft a shareholder agreement.",
        "flat_fee_amount": "8000.00",
        "milestones": [
            {"description": "First draft", "amount": "5000.00"},
            {"description": "Signed agreement", "amount": "3000.00"},
        ],
    }
    prospect_id = _draft(world, "Fennimore Orchard Holdings Inc", billing_arrangement="FLAT_FEE", terms=terms)
    _resolve(world, _search(world, prospect_id))
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
    SigningService(world["engine"]).sign(sent.token, "Orchard Owner")
    with _as(world) as svc:
        opened = svc.open_matter(prospect_id)
    with world["engine"].begin() as conn:
        terms_row = conn.execute(
            text("SELECT flat_fee_amount, flat_fee_bill_on FROM matter_billing_terms WHERE matter_id = :m"),
            {"m": opened.matter_id},
        ).one()
        assert (str(terms_row.flat_fee_amount), terms_row.flat_fee_bill_on) == ("8000.00", "MILESTONES")
        steps = conn.execute(
            text("SELECT description FROM matter_fee_milestones WHERE matter_id = :m ORDER BY sequence"),
            {"m": opened.matter_id},
        ).scalars().all()
        assert steps == ["First draft", "Signed agreement"]


def test_decline_returns_to_waived_with_reason_and_token_is_used_up(world: dict[str, Any]) -> None:
    prospect_id = _draft(world, "Marlowe Tidewater Partners")
    _search(world, prospect_id, resolution="WAIVED")
    _set_status(world, prospect_id, "WAIVED")
    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
    signing = SigningService(world["engine"])
    assert _code(lambda: signing.decline(sent.token, "  ")) == "REASON_REQUIRED"
    assert _code(lambda: signing.sign(sent.token, " ")) == "SIGNER_NAME_REQUIRED"
    declined = signing.decline(sent.token, "Found another firm")
    assert declined.status == "DECLINED" and declined.decline_reason == "Found another firm"
    with _as(world) as svc:
        prospect = svc.get_prospect(prospect_id)
        assert prospect.status == "WAIVED"
        assert prospect.declined_reason == "Found another firm"
    assert _code(lambda: signing.sign(sent.token, "Late Signer")) == "SIGNATURE_ALREADY_COMPLETED"
    assert _code(lambda: signing.decline(sent.token, "Again")) == "SIGNATURE_ALREADY_COMPLETED"


def test_decline_returns_to_cleared_and_a_void_token_is_refused(world: dict[str, Any]) -> None:
    prospect_id = _cleared(world, "Ostrander Reed Supply Co")
    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
    signing = SigningService(world["engine"])
    signing.decline(sent.token, "Too expensive")
    assert _status(world, prospect_id) == "CLEARED"

    second_id = _cleared(world, "Pellam Quarry Works LLC")
    with _as(world) as svc:
        second = svc.send_engagement(second_id)
    _owner(world, "UPDATE signature_requests SET status = 'VOID' WHERE token = :t", t=second.token)
    assert signing.signing_request(second.token).status == "VOID"
    assert _code(lambda: signing.sign(second.token, "Pellam Owner")) == "SIGNATURE_ALREADY_COMPLETED"
    assert _status(world, second_id) == "ENGAGEMENT_SENT"


def test_unknown_or_short_tokens_are_not_found(world: dict[str, Any]) -> None:
    signing = SigningService(world["engine"])
    for token in ("short", secrets.token_urlsafe(32)):
        with pytest.raises(NotFound):
            signing.signing_request(token)
        with pytest.raises(NotFound):
            signing.sign(token, "Nobody")
        with pytest.raises(NotFound):
            signing.decline(token, "No reason")


def test_changed_intake_goes_back_to_draft(world: dict[str, Any]) -> None:
    prospect_id = _cleared(world, "Quennell Harbor Tours LLC")
    with _as(world) as svc:
        svc.update_prospect(prospect_id, phone="555-0100", practice_area="Corporate")
        assert svc.get_prospect(prospect_id).status == "CLEARED"

    def searched_again() -> None:
        _resolve(world, _search(world, prospect_id))
        _set_status(world, prospect_id, "CLEARED")

    # Rule 5: each new name needs a new search, even when the status is forced back to CLEARED.
    with _as(world) as svc:
        party = svc.add_party(prospect_id, name="Rook Salvage Ltd", role="ADVERSE_PARTY")
        party_id = party.prospect_party_id
        assert svc.get_prospect(prospect_id).status == "DRAFT"
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "SEARCH_REQUIRED"
    searched_again()

    with _as(world) as svc:
        svc.update_prospect(prospect_id, name="Quennell Harbour Tours LLC")
        assert svc.get_prospect(prospect_id).status == "DRAFT"
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "SEARCH_REQUIRED"
    searched_again()

    with _as(world) as svc:
        svc.update_prospect(prospect_id, aliases=["Quennell Tours"])
        assert svc.get_prospect(prospect_id).status == "DRAFT"
    _set_status(world, prospect_id, "WAIVED")
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "SEARCH_REQUIRED"
    searched_again()

    # Removing a party leaves nothing unsearched: the letter can go.
    with _as(world) as svc:
        svc.remove_party(prospect_id, party_id)
        assert svc.get_prospect(prospect_id).status == "CLEARED"
        assert svc.parties(prospect_id) == []
        svc.send_engagement(prospect_id)
        assert svc.get_prospect(prospect_id).status == "ENGAGEMENT_SENT"


def test_contact_person_signs_for_an_organization(world: dict[str, Any]) -> None:
    def signer(prospect_id: UUID) -> str:
        with _as(world) as svc:
            sent = svc.send_engagement(prospect_id)
        return str(
            _owner(world, "SELECT signer_name FROM signature_requests WHERE token = :t", t=sent.token)[0]
        )

    organization = _draft(world, "Corvane Freight LLC", contact_name=" Dana Mercer ")
    with _as(world) as svc:
        assert svc.get_prospect(organization).contact_name == "Dana Mercer"
    _resolve(world, _search(world, organization))
    _set_status(world, organization, "CLEARED")
    assert signer(organization) == "Dana Mercer"

    no_contact = _cleared(world, "Wrenfield Cartage Co")
    assert signer(no_contact) == "Wrenfield Cartage Co"

    with _as(world) as svc:
        person = svc.create_prospect(
            kind="PERSON",
            name="Iris Calloway",
            contact_name="Someone Else",
            email="iris@example.com",
            practice_area="Litigation",
            matter_title="Lease dispute",
            billing_arrangement="HOURLY",
            terms=HOURLY_TERMS,
            responsible_attorney_id=world["users"]["Thomas Whitcombe"],
        ).prospect_id
        svc.update_prospect(person, contact_name=None)
        assert svc.get_prospect(person).contact_name is None
        svc.update_prospect(person, contact_name="Someone Else")
    _resolve(world, _search(world, person))
    _set_status(world, person, "CLEARED")
    assert signer(person) == "Iris Calloway"


def test_validation(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        assert _code(lambda: svc.create_prospect(kind="ROBOT", name="X")) == "INVALID_KIND"
        assert _code(lambda: svc.create_prospect(kind="PERSON", name="  ")) == "NAME_REQUIRED"
        assert _code(lambda: svc.create_prospect(kind="PERSON", name="A", email="nope")) == "INVALID_EMAIL"
        assert _code(lambda: svc.create_prospect(kind="PERSON", name="A", color="red")) == "UNKNOWN_FIELD"
        assert (
            _code(lambda: svc.create_prospect(kind="PERSON", name="A", billing_arrangement="BARTER"))
            == "INVALID_ARRANGEMENT"
        )
        assert (
            _code(lambda: svc.create_prospect(kind="PERSON", name="A", terms={"retainer_amount": "-5"}))
            == "INVALID_TERMS"
        )
        assert (
            _code(lambda: svc.create_prospect(kind="PERSON", name="A", terms={"wat": 1})) == "INVALID_TERMS"
        )
        assert (
            _code(lambda: svc.create_prospect(kind="PERSON", name="A", responsible_attorney_id=UUID(int=1)))
            == "ATTORNEY_NOT_FOUND"
        )
        prospect = svc.create_prospect(kind="PERSON", name="Sorrel Vane")
        assert _code(lambda: svc.add_party(prospect.prospect_id, name="Z", role="CLIENT")) == "INVALID_ROLE"
        svc.add_party(prospect.prospect_id, name="Tarn Moss", role="ADVERSE_PARTY")
        assert (
            _code(lambda: svc.add_party(prospect.prospect_id, name="tarn moss", role="ADVERSE_PARTY"))
            == "PARTY_EXISTS"
        )
        assert _code(lambda: svc.remove_party(prospect.prospect_id, UUID(int=2))) == "PARTY_NOT_FOUND"
        assert _code(lambda: svc.send_engagement(prospect.prospect_id)) == "NOT_CLEARED"
        with pytest.raises(NotFound):
            svc.get_prospect(UUID(int=3))


def test_incomplete_prospect_cannot_be_sent(world: dict[str, Any]) -> None:
    with _as(world) as svc:
        prospect_id = svc.create_prospect(kind="PERSON", name="Ulla Brandt").prospect_id
    _resolve(world, _search(world, prospect_id))
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        assert _code(lambda: svc.send_engagement(prospect_id)) == "PROSPECT_INCOMPLETE"
        svc.update_prospect(
            prospect_id,
            email="ulla@example.com",
            practice_area="Family",
            matter_title="Custody",
            billing_arrangement="FLAT_FEE",
            responsible_attorney_id=world["users"]["Ruth Hale"],
        )
        assert _code(lambda: svc.send_engagement(prospect_id)) == "TERMS_INCOMPLETE"
        svc.update_prospect(prospect_id, billing_arrangement="PRO_BONO")
        assert _code(lambda: svc.send_engagement(prospect_id)) == "ENGAGEMENT_UNSUPPORTED"


def test_permissions(world: dict[str, Any]) -> None:
    with _as(world, "Priya Raman") as svc:
        with pytest.raises(PermissionDenied):
            svc.create_prospect(kind="PERSON", name="Not Allowed")
    prospect_id = _cleared(world, "Vesper Glassworks LLC")
    with _as(world, "Priya Raman") as svc:
        with pytest.raises(PermissionDenied):
            svc.send_engagement(prospect_id)
        with pytest.raises(PermissionDenied):
            svc.update_prospect(prospect_id, phone="555-0101")
        with pytest.raises(PermissionDenied):
            svc.open_matter(prospect_id)
    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
    SigningService(world["engine"]).sign(sent.token, "Vesper Owner")
    with _as(world, "Daniel Okafor") as svc:
        with pytest.raises(PermissionDenied):
            svc.open_matter(prospect_id)


def test_open_matter_for_an_existing_client_and_an_ethical_wall(world: dict[str, Any]) -> None:
    client = _owner(
        world,
        "SELECT client_id || '|' || legal_name || '|' || client_number FROM clients "
        "WHERE client_number ~ '^CL-[0-9]{4}-[0-9]{4}$' ORDER BY client_number LIMIT 1",
    )[0]
    client_id, legal_name, client_number = client.split("|")
    prospect_id = _draft(world, legal_name, billing_arrangement="HOURLY")
    _resolve(world, _search(world, prospect_id))
    _set_status(world, prospect_id, "CLEARED")
    with _as(world) as svc:
        sent = svc.send_engagement(prospect_id)
    SigningService(world["engine"]).sign(sent.token, "Existing Client Rep")
    walled = world["users"]["Samuel Brandt"]
    with _as(world) as svc:
        assert _code(lambda: svc.open_matter(prospect_id, wall_user_ids=[walled])) == "WALL_REASON_REQUIRED"
        opened = svc.open_matter(prospect_id, wall_user_ids=[walled], wall_reason="Screened for a prior role")
        assert not opened.new_client
        assert str(opened.client_id) == client_id
        year, sequence = client_number.split("-")[1:]
        assert opened.matter_number.startswith(f"{year}-{sequence}-")
    with _as(world, "Samuel Brandt") as svc:
        with pytest.raises(PermissionDenied):
            svc.get_prospect(prospect_id)
        assert prospect_id not in [p.prospect_id for p in svc.list_prospects()]
    with _as(world) as svc:
        assert prospect_id in [p.prospect_id for p in svc.list_prospects(status="OPENED")]


def test_record_message_validates_and_stores_attachments(world: dict[str, Any]) -> None:
    user_id = world["users"]["Eleanor Vance"]
    with firm_session(world["engine"], world["firm_id"], user_id) as session:
        message_id = record_message(
            session,
            firm_id=world["firm_id"],
            created_by=user_id,
            kind="REMINDER",
            to=[" a@example.com ", ""],
            cc=["b@example.com"],
            subject=" Reminder ",
            body="Please pay.",
            attachments=[Attachment("note.txt", "text/plain", b"hello")],
        )
        base: dict[str, Any] = {
            "firm_id": world["firm_id"],
            "created_by": user_id,
            "kind": "OTHER",
            "to": ["a@b.co"],
            "subject": "S",
            "body": "",
        }
        assert _code(lambda: record_message(session, **{**base, "to": []})) == "RECIPIENT_REQUIRED"
        assert _code(lambda: record_message(session, **{**base, "kind": "BAD"})) == "INVALID_OUTBOX_KIND"
        assert _code(lambda: record_message(session, **{**base, "subject": " "})) == "SUBJECT_REQUIRED"
    with world["engine"].begin() as conn:
        row = conn.execute(
            text(
                "SELECT to_addresses, cc_addresses, subject, attachments FROM outbox_messages "
                "WHERE message_id = :m"
            ),
            {"m": message_id},
        ).one()
    assert row.to_addresses == ["a@example.com"] and row.cc_addresses == ["b@example.com"]
    assert row.subject == "Reminder"
    assert row.attachments[0]["size"] == 5 and row.attachments[0]["content_base64"] == "aGVsbG8="
