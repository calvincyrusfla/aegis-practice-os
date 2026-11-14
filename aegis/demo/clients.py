"""Clients, contacts, matters, matter parties, teams and the ethical wall (docs/demo-edition.md section 6)."""

from __future__ import annotations

import random
import uuid
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.names import CITY, REGION, NameFactory, person_email, phone_number
from aegis.demo.people import PeopleData

Row = dict[str, Any]

CIVIL = "General civil litigation"
COMMERCIAL = "Commercial transactions"
ESTATE = "Estate and probate"
EMPLOYMENT = "Employment"
INSURANCE = "Insurance defense"
INJURY = "Personal injury"
PRO_BONO = "Pro bono"

HARBORLINE = "Harborline Mutual Insurance"
LINDEN_ROW = "Linden Row Properties"
OSTRANDER = "Ostrander Marine Supply"
PELLMONT = "Pellmont Builders, Inc."

# Responsible attorney initials and working team initials per practice area (section 6.1).
TEAMS: dict[str, tuple[str, tuple[str, ...]]] = {
    CIVIL: ("EV", ("DO", "PR", "MC", "JP", "OM")),
    COMMERCIAL: ("TW", ("SB", "LF", "RD")),
    ESTATE: ("RH", ("LF", "RD")),
    EMPLOYMENT: ("TW", ("PR", "JP", "GA")),
    INSURANCE: ("RH", ("DO", "SB", "MC")),
    INJURY: ("EV", ("PR", "MC")),
    PRO_BONO: ("GA", ("OM", "JP")),
}

# Billing arrangements per practice area (section 6.2).
ARRANGEMENTS: dict[str, dict[str, int]] = {
    CIVIL: {"HOURLY": 24},
    COMMERCIAL: {"HOURLY": 16, "FLAT_FEE": 2, "HYBRID": 2},
    ESTATE: {"HOURLY": 10, "FLAT_FEE": 4},
    EMPLOYMENT: {"HOURLY": 12, "HYBRID": 2},
    INSURANCE: {"HOURLY": 12},
    INJURY: {"CONTINGENCY": 4},
    PRO_BONO: {"PRO_BONO": 2},
}

# Matters closed on A minus this many days: civil litigation, estate, commercial (section 6.4).
CLOSED_MATTERS = ((CIVIL, 200), (ESTATE, 120), (COMMERCIAL, 35))

INITIAL_CLIENTS = 30
LITIGATION_AREAS = (CIVIL, EMPLOYMENT, INSURANCE)

CONTACT_TITLES = (
    "Owner",
    "General Counsel",
    "Operations Manager",
    "Chief Financial Officer",
    "Office Manager",
    "Managing Director",
)

TITLES: dict[tuple[str, str], tuple[str, ...]] = {
    (COMMERCIAL, "HOURLY"): (
        "Asset purchase",
        "Lease negotiation",
        "Vendor agreement",
        "Financing and loan documents",
        "Joint venture agreement",
    ),
    (COMMERCIAL, "FLAT_FEE"): ("Entity formation",),
    (COMMERCIAL, "HYBRID"): ("General counsel retainer",),
    (ESTATE, "HOURLY"): ("Probate administration", "Trust administration", "Guardianship petition"),
    (ESTATE, "FLAT_FEE"): ("Will and trust package",),
    (EMPLOYMENT, "HOURLY"): (
        "wage and hour claim",
        "discrimination charge",
        "wrongful termination claim",
        "non-compete dispute",
        "severance negotiation",
        "workplace investigation",
    ),
    (EMPLOYMENT, "HYBRID"): ("Employment counsel retainer",),
    (INJURY, "CONTINGENCY"): ("personal injury claim",),
    (PRO_BONO, "PRO_BONO"): ("pro bono representation",),
}


@dataclass(eq=False)
class _Matter:
    area: str
    position: int
    arrangement: str = ""
    opened: date = date.min
    closed: date | None = None
    special: str | None = None  # "fee_cap" or "wall"
    adverse: list[tuple[str, str]] = field(default_factory=list)
    counsel: str | None = None
    insured_client: _Client | None = None
    insured_party: tuple[str, str] | None = None
    title: str = ""
    number: str = ""
    claim_number: str | None = None


@dataclass(eq=False)
class _Client:
    name: str
    kind: str  # PERSON or ORGANIZATION
    client_type: str
    area: str
    matter_count: int
    fixed: bool = False
    opened: date = date.min
    closed_offset: int | None = None
    matters: list[_Matter] = field(default_factory=list)
    index: int = 0
    year: int = 0
    seq: int = 0
    party_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ClientsData:
    parties: list[Row]
    clients: list[Row]
    client_contacts: list[Row]
    matters: list[Row]
    matter_parties: list[Row]
    matter_team: list[Row]
    ethical_walls: list[Row]


def _plan_clients(rng: random.Random, names: NameFactory) -> list[_Client]:
    plans: list[_Client] = []

    def fixed(name: str, area: str, count: int) -> None:
        plans.append(_Client(name, "ORGANIZATION", "CORPORATE", area, count, fixed=True))

    def generated(area: str, counts: list[int], kinds: list[str]) -> None:
        counts = list(counts)
        kinds = list(kinds)
        rng.shuffle(counts)
        rng.shuffle(kinds)
        for count, kind in zip(counts, kinds, strict=True):
            if kind == "person":
                plans.append(_Client(names.person(), "PERSON", "INDIVIDUAL", area, count))
            elif kind == "trust":
                plans.append(_Client(names.trust(), "ORGANIZATION", "ESTATE_TRUST", area, count))
            else:
                plans.append(_Client(names.company(), "ORGANIZATION", "CORPORATE", area, count))

    fixed(LINDEN_ROW, CIVIL, 3)
    generated(CIVIL, [1, 1, 1, 1, 3, 3, 3, 4, 4], ["org"] * 5 + ["person"] * 4)
    fixed(OSTRANDER, COMMERCIAL, 2)
    fixed(PELLMONT, COMMERCIAL, 2)
    generated(COMMERCIAL, [1, 1, 1, 2, 2, 4, 5], ["org"] * 7)
    generated(ESTATE, [1] * 5 + [2] * 3 + [3], ["person"] * 5 + ["trust"] * 4)
    generated(EMPLOYMENT, [1, 1, 2, 2, 3, 5], ["org"] * 6)
    fixed(HARBORLINE, INSURANCE, 12)
    generated(INSURANCE, [0, 0, 0, 0], ["person", "person", "org", "org"])
    generated(INJURY, [1, 1, 1, 1], ["person"] * 4)
    generated(PRO_BONO, [1, 1], ["person", "org"])
    for index, plan in enumerate(plans):
        plan.index = index
        plan.matters = [_Matter(plan.area, position) for position in range(plan.matter_count)]
    return plans


def _pick_day(rng: random.Random, work: list[date], low: date, high: date) -> date:
    first = bisect_left(work, low)
    last = bisect_right(work, high)
    if first >= last:
        return work[min(first, len(work) - 1)]
    return work[rng.randrange(first, last)]


def _schedule(rng: random.Random, calendar: DemoCalendar, plans: list[_Client]) -> None:
    """Opening dates for clients and matters, closed matters, and the special matters."""
    work = calendar.history_work_days()
    first_day = work[0]
    latest_matter = calendar.offset(-7)

    closed_clients: list[_Client] = []
    for area, offset in CLOSED_MATTERS:
        candidates = [p for p in plans if p.area == area and not p.fixed and p.matter_count >= 2]
        chosen = rng.choice(candidates)
        chosen.closed_offset = offset
        closed_clients.append(chosen)

    forced = [p for p in plans if p.fixed or p in closed_clients]
    others = [p for p in plans if p not in forced]
    initial = set(forced) | set(rng.sample(others, INITIAL_CLIENTS - len(forced)))
    for plan in plans:
        if plan in initial:
            plan.opened = first_day
        else:
            plan.opened = _pick_day(rng, work, first_day, calendar.offset(-40))

    for plan in plans:
        for matter in plan.matters:
            if plan.closed_offset is not None and matter.position == plan.matter_count - 1:
                matter.closed = calendar.offset(-plan.closed_offset)
                matter.opened = _pick_day(rng, work, plan.opened, matter.closed - timedelta(days=90))
            elif matter.position == 0:
                matter.opened = plan.opened
            else:
                matter.opened = _pick_day(rng, work, plan.opened, latest_matter)
        plan.matters.sort(key=lambda m: (m.opened, m.position))
        if plan.name == LINDEN_ROW:
            plan.matters[0].special = "fee_cap"
        elif plan.name == OSTRANDER:
            plan.matters[0].special = "wall"

    # Numbering: one run across the firm in opening order (section 6.5).
    for sequence, plan in enumerate(sorted(plans, key=lambda p: (p.opened, p.index)), start=1):
        plan.seq = sequence
        plan.year = plan.opened.year
        for number, matter in enumerate(plan.matters, start=1):
            matter.number = f"{plan.year}-{plan.seq:04d}-{number:03d}"


def _assign_arrangements(rng: random.Random, plans: list[_Client]) -> None:
    for area, counts in ARRANGEMENTS.items():
        matters = [m for p in plans if p.area == area for m in p.matters]
        pool = [name for name, count in counts.items() for _ in range(count)]
        rng.shuffle(pool)
        for matter, arrangement in zip(matters, pool, strict=True):
            matter.arrangement = arrangement
        for matter in matters:
            if matter.special and matter.arrangement != "HOURLY":
                swap = next(m for m in matters if not m.special and m.arrangement == "HOURLY")
                swap.arrangement, matter.arrangement = matter.arrangement, "HOURLY"


def _invent_party(rng: random.Random, names: NameFactory, org_share: float) -> tuple[str, str]:
    if rng.random() < org_share:
        return names.company(), "ORGANIZATION"
    return names.person(), "PERSON"


def _assign_parties_and_titles(rng: random.Random, names: NameFactory, plans: list[_Client]) -> None:
    insureds = [p for p in plans if p.area == INSURANCE and p.matter_count == 0]
    harborline = [m for p in plans if p.name == HARBORLINE for m in p.matters]
    insured_slots = dict(zip(rng.sample(range(len(harborline)), len(insureds)), insureds, strict=True))
    claim_numbers: set[str] = set()

    for plan in plans:
        used_titles: set[str] = set()
        templates_seen: dict[tuple[str, str], int] = {}
        for matter in plan.matters:
            if plan.area in LITIGATION_AREAS:
                share = 0.2 if plan.area == EMPLOYMENT else 0.5
                count = rng.choice((1, 2))
                matter.adverse = [_invent_party(rng, names, share) for _ in range(count)]
                matter.counsel = names.law_firm()
            if plan.area == INSURANCE:
                slot = harborline.index(matter)
                if slot in insured_slots:
                    matter.insured_client = insured_slots[slot]
                else:
                    matter.insured_party = _invent_party(rng, names, 0.3)
                while True:
                    claim = f"HM-{matter.opened.year}-{rng.randrange(10000, 100000)}"
                    if claim not in claim_numbers:
                        claim_numbers.add(claim)
                        break
                matter.claim_number = claim

            title = _title(rng, plan, matter, templates_seen)
            suffix = 2
            candidate = title
            while candidate in used_titles:
                candidate = f"{title} ({suffix})"
                suffix += 1
            used_titles.add(candidate)
            matter.title = candidate


def _title(rng: random.Random, plan: _Client, matter: _Matter, seen: dict[tuple[str, str], int]) -> str:
    area = matter.area
    if area == CIVIL:
        adverse = matter.adverse[0][0]
        return f"{plan.name} v. {adverse}" if rng.random() < 0.5 else f"{adverse} v. {plan.name}"
    if area == INSURANCE:
        insured = (
            matter.insured_client.name if matter.insured_client else (matter.insured_party or ("", ""))[0]
        )
        return f"{matter.adverse[0][0]} v. {insured}"
    templates = TITLES[(area, matter.arrangement)]
    key = (area, matter.arrangement)
    turn = seen.get(key, 0)
    seen[key] = turn + 1
    text = templates[turn % len(templates)]
    if area in (EMPLOYMENT, INJURY, PRO_BONO) and matter.arrangement != "HYBRID":
        return f"{plan.name} – {text}"
    return f"{text} – {plan.name}"


def _address(names: NameFactory) -> dict[str, Any]:
    line, postal = names.street_address()
    return {
        "address_line1": line,
        "address_line2": None,
        "city": CITY,
        "region": REGION,
        "postal_code": postal,
        "country": "US",
    }


def build_clients(seed: int, calendar: DemoCalendar, people: PeopleData) -> ClientsData:
    name_rng = module_rng(seed, "names")
    names = NameFactory(name_rng)
    rng = module_rng(seed, "clients")
    id_rng = module_rng(seed, "clients.ids")
    firm_id = people.firm_id

    plans = _plan_clients(name_rng, names)
    _schedule(rng, calendar, plans)
    _assign_arrangements(rng, plans)
    _assign_parties_and_titles(rng, names, plans)

    parties: list[Row] = []
    clients: list[Row] = []
    contacts: list[Row] = []
    matters: list[Row] = []
    matter_parties: list[Row] = []
    matter_team: list[Row] = []
    walls: list[Row] = []

    def new_party(name: str, kind: str, moment: Any) -> uuid.UUID:
        party_id = deterministic_uuid7(moment, id_rng)
        parties.append(
            {
                "party_id": party_id,
                "firm_id": firm_id,
                "name": name,
                "kind": kind,
                "created_at": moment,
                "updated_at": moment,
            }
        )
        return party_id

    def link(matter_id: uuid.UUID, party_id: uuid.UUID, role: str) -> None:
        matter_parties.append(
            {"matter_id": matter_id, "party_id": party_id, "firm_id": firm_id, "role": role}
        )

    by_number = sorted(plans, key=lambda p: p.seq)
    client_ids: dict[int, uuid.UUID] = {}
    created: dict[int, Any] = {}
    for plan in by_number:
        moment = local_instant(plan.opened, 9, 0) + timedelta(minutes=plan.seq)
        created[plan.index] = moment
        client_id = deterministic_uuid7(moment, id_rng)
        client_ids[plan.index] = client_id
        plan.party_id = new_party(plan.name, plan.kind, moment)
        responsible = TEAMS[plan.area][0]
        clients.append(
            {
                "client_id": client_id,
                "firm_id": firm_id,
                "client_number": f"CL-{plan.year}-{plan.seq:04d}",
                "client_type": plan.client_type,
                "legal_name": plan.name,
                "display_name": None,
                "status": "ACTIVE",
                "originating_attorney_id": people.user_ids[responsible],
                "payment_terms_days": 30,
                "created_at": moment,
                "updated_at": moment,
            }
        )
        contacts.extend(_contacts(plan, client_id, firm_id, names, name_rng, id_rng, moment))

    wall_user = people.user_ids["SB"]
    for plan in by_number:
        responsible_id = people.user_ids[TEAMS[plan.area][0]]
        team = TEAMS[plan.area][1]
        for index, matter in enumerate(plan.matters):
            moment = local_instant(matter.opened, 10, 0) + timedelta(minutes=plan.seq + index)
            matter_id = deterministic_uuid7(moment, id_rng)
            matters.append(
                {
                    "matter_id": matter_id,
                    "firm_id": firm_id,
                    "client_id": client_ids[plan.index],
                    "matter_number": matter.number,
                    "title": matter.title,
                    "practice_area": matter.area,
                    "billing_arrangement": matter.arrangement,
                    "status": "CLOSED" if matter.closed else "OPEN",
                    "responsible_attorney_id": responsible_id,
                    "opened_date": matter.opened,
                    "closed_date": matter.closed,
                    "engagement_signed_at": moment - timedelta(minutes=15),
                    "fee_cap_amount": Decimal("25000.00") if matter.special == "fee_cap" else None,
                    "contingency_percent": Decimal("33.33") if matter.arrangement == "CONTINGENCY" else None,
                    "claim_number": matter.claim_number,
                    "jurisdiction_code": REGION,
                    "created_at": moment,
                    "updated_at": moment,
                }
            )
            matter_team.append(_team_row(matter_id, responsible_id, firm_id, "RESPONSIBLE"))
            for initials in team:
                user_id = people.user_ids[initials]
                if matter.special == "wall" and user_id == wall_user:
                    continue
                matter_team.append(_team_row(matter_id, user_id, firm_id, "MEMBER"))
            if matter.special == "wall":
                walls.append(
                    {
                        "wall_id": deterministic_uuid7(moment + timedelta(minutes=5), id_rng),
                        "firm_id": firm_id,
                        "matter_id": matter_id,
                        "user_id": wall_user,
                        "reason": "Screened from this matter at the firm's direction (demo ethical wall).",
                        "created_by": people.managing_partner_id,
                        "created_at": moment + timedelta(minutes=5),
                    }
                )

            assert plan.party_id is not None
            link(matter_id, plan.party_id, "CLIENT")
            if matter.area == INSURANCE:
                link(matter_id, plan.party_id, "INSURER")
                if matter.insured_client is not None:
                    assert matter.insured_client.party_id is not None
                    link(matter_id, matter.insured_client.party_id, "RELATED_ENTITY")
                elif matter.insured_party is not None:
                    link(matter_id, new_party(*matter.insured_party, moment), "RELATED_ENTITY")
            for adverse_name, adverse_kind in matter.adverse:
                link(matter_id, new_party(adverse_name, adverse_kind, moment), "ADVERSE_PARTY")
            if matter.counsel is not None:
                link(matter_id, new_party(matter.counsel, "ORGANIZATION", moment), "OPPOSING_COUNSEL")

    return ClientsData(
        parties=parties,
        clients=clients,
        client_contacts=contacts,
        matters=matters,
        matter_parties=matter_parties,
        matter_team=matter_team,
        ethical_walls=walls,
    )


def _team_row(matter_id: uuid.UUID, user_id: uuid.UUID, firm_id: uuid.UUID, role: str) -> Row:
    return {
        "matter_id": matter_id,
        "user_id": user_id,
        "firm_id": firm_id,
        "team_role": role,
        "rate_override": None,
    }


def _contact_row(
    client_id: uuid.UUID,
    firm_id: uuid.UUID,
    moment: Any,
    id_rng: random.Random,
    *,
    full_name: str,
    role_title: str | None,
    email: str,
    phone: str,
    address: dict[str, Any],
    is_primary: bool,
    receives_invoices: bool,
) -> Row:
    return {
        "contact_id": deterministic_uuid7(moment, id_rng),
        "firm_id": firm_id,
        "client_id": client_id,
        "full_name": full_name,
        "role_title": role_title,
        "email": email,
        "phone": phone,
        "is_primary": is_primary,
        "receives_invoices": receives_invoices,
        "created_at": moment,
        "updated_at": moment,
        **address,
    }


def _contacts(
    plan: _Client,
    client_id: uuid.UUID,
    firm_id: uuid.UUID,
    names: NameFactory,
    rng: random.Random,
    id_rng: random.Random,
    moment: Any,
) -> list[Row]:
    address = _address(names)
    if plan.name == HARBORLINE:
        return [
            _contact_row(
                client_id, firm_id, moment, id_rng,
                full_name="Harborline Claims Office", role_title="Claims", email="harborline@example.com",
                phone=phone_number(rng), address=address, is_primary=True, receives_invoices=False,
            ),
            _contact_row(
                client_id, firm_id, moment + timedelta(minutes=1), id_rng,
                full_name="Harborline Accounts Payable", role_title="Accounts Payable",
                email="harborline.ap@example.com", phone=phone_number(rng), address=address,
                is_primary=False, receives_invoices=True,
            ),
        ]
    if plan.client_type == "INDIVIDUAL":
        return [
            _contact_row(
                client_id, firm_id, moment, id_rng,
                full_name=plan.name, role_title=None, email=person_email(plan.name),
                phone=phone_number(rng), address=address, is_primary=True, receives_invoices=True,
            )
        ]
    person = names.person()
    title = "Trustee" if plan.client_type == "ESTATE_TRUST" else rng.choice(CONTACT_TITLES)
    return [
        _contact_row(
            client_id, firm_id, moment, id_rng,
            full_name=person, role_title=title, email=person_email(person),
            phone=phone_number(rng), address=address, is_primary=True, receives_invoices=True,
        )
    ]
