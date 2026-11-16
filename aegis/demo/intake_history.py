"""Demo intake: the two prospects mid-intake (docs/demo-edition.md sections 6.4 and 8, showcase S6).

- **Corvane Freight LLC** (commercial, Thomas Whitcombe, hourly) names Pellmont Builders, Inc. as the
  adverse party, plus its surety. Hannah Kerr runs the conflict search on A-2; it finds Pellmont, a
  current client (CURRENT_CLIENT_ADVERSE), and the hit stays open. The prospect is in CONFLICT_CHECK.
- **Iris Calloway** (employment, the employment partner, hourly with a $5,000.00 retainer) has a clean
  search on A-3 and was cleared; the engagement letter went out for simulated e-signature on A-1 at
  11:00 firm-local time and is not signed. The prospect is in ENGAGEMENT_SENT; the outbox holds the
  e-mail that carried the letter.

Hits come from the pure ``aegis.intake.conflicts.find_hits`` over candidates built from the in-memory
demo clients, matter parties and prior prospects, so they match what a live search would return.
"""

from __future__ import annotations

import hashlib
import itertools
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from reportlab import rl_config
from sqlalchemy import Connection

from aegis.billing.invoice_documents import DEMO_FIRM
from aegis.demo.clients import COMMERCIAL, EMPLOYMENT, PELLMONT, TEAMS, ClientsData
from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.names import CITY, FIRM_NAME, REGION, org_email, person_email, phone_number
from aegis.demo.people import PEOPLE, PeopleData
from aegis.intake.conflicts import (
    ADVERSE_ROLES,
    Candidate,
    Hit,
    SearchTerm,
    find_hits,
    normalize,
    variants,
)
from aegis.intake.engagement import EngagementLetter, RateLine, render_engagement_letter
from aegis.models import metadata

Row = dict[str, Any]

INTAKE_INITIALS = "HK"
CORVANE = "Corvane Freight LLC"
CORVANE_SURETY = "Marisco Surety Company"
CORVANE_TITLE = f"Terminal construction contract – {CORVANE}"
CALLOWAY = "Iris Calloway"
CALLOWAY_EMPLOYER = "Quenby Avionics Group"
CALLOWAY_TITLE = f"{CALLOWAY} – wrongful termination claim"
RETAINER = Decimal("5000.00")
PAYMENT_TERMS_DAYS = 30
CORVANE_SCOPE = (
    "Review and negotiation of the construction contract for the new freight terminal, including the "
    "builder's change orders and the performance bond."
)
CALLOWAY_SCOPE = (
    "Advice on and pursuit of a claim arising from the end of your employment, including any "
    "administrative charge and settlement negotiations."
)
_CENT = Decimal("0.01")
_SCORE = Decimal("0.001")


@dataclass(frozen=True)
class IntakeData:
    prospects: list[Row] = field(default_factory=list)
    prospect_parties: list[Row] = field(default_factory=list)
    conflict_searches: list[Row] = field(default_factory=list)
    conflict_hits: list[Row] = field(default_factory=list)
    signature_requests: list[Row] = field(default_factory=list)
    outbox_messages: list[Row] = field(default_factory=list)


def _candidates(clients: ClientsData, prior_prospects: Sequence[Row]) -> list[Candidate]:
    """Everything the firm knows: clients, non-client matter parties and prior prospects."""
    party_names = {p["party_id"]: p["name"] for p in clients.parties}
    party_by_name: dict[str, uuid.UUID] = {}
    for party in clients.parties:
        party_by_name.setdefault(party["name"], party["party_id"])
    matters = {m["matter_id"]: m for m in clients.matters}
    client_party: dict[uuid.UUID, uuid.UUID] = {}
    for link in clients.matter_parties:
        if link["role"] == "CLIENT":
            client_party.setdefault(matters[link["matter_id"]]["client_id"], link["party_id"])

    out: list[Candidate] = []
    for client in clients.clients:
        name = client["legal_name"]
        current = client["status"] == "ACTIVE"
        out.append(
            Candidate(
                name=name,
                normalized_name=normalize(name),
                party_id=client_party.get(client["client_id"], party_by_name.get(name)),
                client_id=client["client_id"],
                is_current_client=current,
                is_former_client=not current,
            )
        )
    for link in clients.matter_parties:
        if link["role"] == "CLIENT":
            continue  # the client itself is matched through its client row above
        matter = matters[link["matter_id"]]
        name = party_names[link["party_id"]]
        out.append(
            Candidate(
                name=name,
                normalized_name=normalize(name),
                party_id=link["party_id"],
                matter_id=matter["matter_id"],
                role=link["role"],
                matter_status=matter["status"],
            )
        )
    for prospect in prior_prospects:
        out.append(
            Candidate(
                name=prospect["name"],
                normalized_name=normalize(prospect["name"]),
                prospect_id=prospect["prospect_id"],
            )
        )
    return out


def _terms(prospect: Row, parties: Sequence[Row]) -> list[SearchTerm]:
    person = prospect["kind"] == "PERSON"
    terms = [
        SearchTerm(name=prospect["name"], normalized=form, side="PROSPECT")
        for form in sorted(variants(prospect["name"], prospect["aliases"], person=person))
    ]
    for party in parties:
        side = "ADVERSE" if party["role"] in ADVERSE_ROLES else "OTHER"
        terms += [
            SearchTerm(name=party["name"], normalized=form, side=side, role=party["role"])
            for form in sorted(variants(party["name"], party["aliases"]))
        ]
    return terms


def _term_json(term: SearchTerm) -> dict[str, Any]:
    return {"name": term.name, "normalized": term.normalized, "side": term.side, "role": term.role}


def _hit_row(hit: Hit, hit_id: uuid.UUID, firm_id: uuid.UUID, search_id: uuid.UUID, when: datetime) -> Row:
    candidate = hit.candidate
    return {
        "hit_id": hit_id,
        "firm_id": firm_id,
        "search_id": search_id,
        "searched_name": hit.term.name,
        "matched_name": candidate.name,
        "matched_party_id": candidate.party_id,
        "matched_client_id": candidate.client_id,
        "matched_matter_id": candidate.matter_id,
        "matched_prospect_id": candidate.prospect_id,
        "existing_role": candidate.role,
        "kind": hit.kind,
        "score": Decimal(hit.score).quantize(_SCORE),
        "resolution": "OPEN",
        "resolution_reason": None,
        "consent_by": None,
        "consent_on": None,
        "resolved_by": None,
        "resolved_at": None,
        "created_at": when,
        "updated_at": when,
    }


def _rates(responsible: str, team: Sequence[str]) -> tuple[RateLine, ...]:
    specs = {spec.initials: spec for spec in PEOPLE}
    lines: list[RateLine] = []
    for initials in (responsible, *team):
        spec = specs[initials]
        if spec.rate is not None:
            lines.append(RateLine(f"{spec.name}, {spec.title}", spec.rate.quantize(_CENT)))
    return tuple(lines)


def render_demo_letter(letter: EngagementLetter) -> bytes:
    """The letter PDF with reportlab's invariant mode on, so the bytes are the same on every run."""
    previous = rl_config.invariant
    rl_config.invariant = 1
    try:
        return render_engagement_letter(letter)
    finally:
        rl_config.invariant = previous


def build_intake_history(
    seed: int, calendar: DemoCalendar, people: PeopleData, clients: ClientsData
) -> IntakeData:
    """The two demo prospects with their searches, hits, letter and outbox message. Deterministic."""
    rng = module_rng(seed, "intake_history")
    firm_id = people.firm_id
    intake_id = people.user_ids[INTAKE_INITIALS]
    ticks = itertools.count()

    def new_id(instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(ticks)), rng)

    data = IntakeData()

    def prospect_row(
        *,
        when: datetime,
        updated: datetime,
        kind: str,
        name: str,
        email: str,
        address: tuple[str, str],
        area: str,
        title: str,
        status: str,
        terms: dict[str, Any],
    ) -> Row:
        return {
            "prospect_id": new_id(when),
            "firm_id": firm_id,
            "kind": kind,
            "name": name,
            "normalized_name": normalize(name),
            "aliases": [],
            "email": email,
            "phone": phone_number(rng),
            "address_line1": address[0],
            "address_line2": None,
            "city": CITY,
            "region": REGION,
            "postal_code": address[1],
            "country": "US",
            "practice_area": area,
            "matter_title": title,
            "responsible_attorney_id": people.user_ids[TEAMS[area][0]],
            "billing_arrangement": "HOURLY",
            "terms": terms,
            "status": status,
            "declined_reason": None,
            "opened_matter_id": None,
            "created_by": intake_id,
            "created_at": when,
            "updated_at": updated,
        }

    def add_parties(prospect: Row, named: Sequence[tuple[str, str]]) -> list[Row]:
        rows = [
            {
                "prospect_party_id": new_id(prospect["created_at"]),
                "firm_id": firm_id,
                "prospect_id": prospect["prospect_id"],
                "name": name,
                "normalized_name": normalize(name),
                "aliases": [],
                "role": role,
                "created_at": prospect["created_at"],
            }
            for name, role in named
        ]
        data.prospect_parties.extend(rows)
        return rows

    def run_search(prospect: Row, parties: list[Row], when: datetime) -> list[Hit]:
        prior = [p for p in data.prospects if p["prospect_id"] != prospect["prospect_id"]]
        terms = _terms(prospect, parties)
        hits = find_hits(terms, _candidates(clients, prior))
        search_id = new_id(when)
        data.conflict_searches.append(
            {
                "search_id": search_id,
                "firm_id": firm_id,
                "prospect_id": prospect["prospect_id"],
                "terms": [_term_json(t) for t in terms],
                "run_by": intake_id,
                "run_at": when,
                "hit_count": len(hits),
            }
        )
        data.conflict_hits.extend(_hit_row(h, new_id(when), firm_id, search_id, when) for h in hits)
        return hits

    # Iris Calloway: opened first, cleared on A-3, letter sent on A-1 at 11:00.
    calloway_created = local_instant(calendar.offset(-5), 10, 0)
    calloway_searched = local_instant(calendar.offset(-3), 14, 0)
    letter_day: date = calendar.offset(-1)
    sent_at = local_instant(letter_day, 11, 0)
    calloway = prospect_row(
        when=calloway_created,
        updated=sent_at,
        kind="PERSON",
        name=CALLOWAY,
        email=person_email(CALLOWAY),
        address=("57 Gull Lane", "99996"),
        area=EMPLOYMENT,
        title=CALLOWAY_TITLE,
        status="ENGAGEMENT_SENT",
        terms={
            "scope": CALLOWAY_SCOPE,
            "retainer_amount": str(RETAINER),
            "payment_terms_days": PAYMENT_TERMS_DAYS,
        },
    )
    data.prospects.append(calloway)
    calloway_parties = add_parties(calloway, [(CALLOWAY_EMPLOYER, "ADVERSE_PARTY")])
    run_search(calloway, calloway_parties, calloway_searched)

    # Corvane Freight LLC: showcase S6, searched on A-2, the current-client hit stays open.
    corvane_created = local_instant(calendar.offset(-3), 15, 0)
    corvane_searched = local_instant(calendar.offset(-2), 10, 30)
    corvane = prospect_row(
        when=corvane_created,
        updated=corvane_searched,
        kind="ORGANIZATION",
        name=CORVANE,
        email=org_email("corvanefreight"),
        address=("212 Wharf Road", "99994"),
        area=COMMERCIAL,
        title=CORVANE_TITLE,
        status="CONFLICT_CHECK",
        terms={"scope": CORVANE_SCOPE, "payment_terms_days": PAYMENT_TERMS_DAYS},
    )
    data.prospects.append(corvane)
    corvane_parties = add_parties(
        corvane, [(PELLMONT, "ADVERSE_PARTY"), (CORVANE_SURETY, "RELATED_ENTITY")]
    )
    run_search(corvane, corvane_parties, corvane_searched)

    # The engagement letter of Iris Calloway, its signature request and the outbox e-mail.
    responsible, team = TEAMS[EMPLOYMENT]
    attorney = next(spec for spec in PEOPLE if spec.initials == responsible)
    letter = EngagementLetter(
        firm_name=FIRM_NAME,
        firm_address_lines=tuple(DEMO_FIRM.address_lines),
        firm_phone=DEMO_FIRM.phone,
        letter_date=letter_day,
        client_name=CALLOWAY,
        client_address_lines=("57 Gull Lane", f"{CITY}, {REGION} 99996"),
        matter_title=CALLOWAY_TITLE,
        practice_area=EMPLOYMENT,
        attorney_name=attorney.name,
        attorney_title=attorney.title,
        arrangement="HOURLY",
        scope=CALLOWAY_SCOPE,
        hourly_rates=_rates(responsible, team),
        retainer_amount=RETAINER,
        payment_terms_days=PAYMENT_TERMS_DAYS,
        demo=True,
    )
    document = render_demo_letter(letter)
    digest = hashlib.sha256(document).hexdigest()
    request_id = new_id(sent_at)
    title = f"Engagement letter - {CALLOWAY_TITLE}"
    data.signature_requests.append(
        {
            "request_id": request_id,
            "firm_id": firm_id,
            "document_kind": "ENGAGEMENT_LETTER",
            "subject_id": calloway["prospect_id"],
            "title": title,
            "document": document,
            "document_sha256": digest,
            "signer_name": CALLOWAY,
            "signer_email": calloway["email"],
            "status": "SENT",
            "method": "SIMULATED",
            "sent_by": people.user_ids[responsible],
            "sent_at": sent_at,
            "completed_at": None,
            "decline_reason": None,
            "token": f"{rng.getrandbits(256):064x}",
            "created_at": sent_at,
            "updated_at": sent_at,
        }
    )
    data.outbox_messages.append(
        {
            "message_id": new_id(sent_at),
            "firm_id": firm_id,
            "kind": "ENGAGEMENT_LETTER",
            "to_addresses": [calloway["email"]],
            "cc_addresses": [],
            "subject": f"{FIRM_NAME}: engagement letter for your signature",
            "body": (
                f"Dear {CALLOWAY},\n\n"
                f"Thank you for choosing {FIRM_NAME}. Our engagement letter for {CALLOWAY_TITLE} is "
                "attached. Please read it and sign it on the signing page, or let us know if you have "
                "any questions. We ask for a retainer of $5,000.00 before we begin.\n\n"
                f"{attorney.name}\n{attorney.title}, {FIRM_NAME}\n{DEMO_FIRM.phone}"
            ),
            "attachments": [
                {
                    "filename": "engagement-letter.pdf",
                    "content_type": "application/pdf",
                    "size": len(document),
                    "sha256": digest,
                    "signature_request_id": str(request_id),
                }
            ],
            "related_kind": "SIGNATURE_REQUEST",
            "related_id": request_id,
            "created_by": people.user_ids[responsible],
            "created_at": sent_at,
        }
    )
    return data


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = counts.get(table, 0) + len(rows)


def write_intake_history(connection: Connection, counts: dict[str, int], data: IntakeData) -> None:
    """Write the intake history on the generator's open transaction, before the period locks."""
    _insert(connection, counts, "prospects", data.prospects)
    _insert(connection, counts, "prospect_parties", data.prospect_parties)
    _insert(connection, counts, "conflict_searches", data.conflict_searches)
    _insert(connection, counts, "conflict_hits", data.conflict_hits)
    _insert(connection, counts, "signature_requests", data.signature_requests)
    _insert(connection, counts, "outbox_messages", data.outbox_messages)


__all__ = ["IntakeData", "build_intake_history", "render_demo_letter", "write_intake_history"]
