"""The firm, its 14 users, roles and bank accounts (docs/demo-edition.md sections 4 and 5)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.names import FIRM_NAME, person_email

Row = dict[str, Any]

BANK_NAME = "Bayview Harbor Bank"


@dataclass(frozen=True)
class PersonSpec:
    name: str
    initials: str
    role_key: str
    title: str
    is_timekeeper: bool
    rate: Decimal | None
    bar_number: str | None


def _tk(name: str, initials: str, role: str, title: str, rate: str, bar: str | None) -> PersonSpec:
    return PersonSpec(name, initials, role, title, True, Decimal(rate), bar)


PEOPLE: tuple[PersonSpec, ...] = (
    _tk("Eleanor Vance", "EV", "MANAGING_PARTNER", "Managing Partner", "450.0000", "WM-900001"),
    _tk("Thomas Whitcombe", "TW", "PARTNER", "Partner", "425.0000", "WM-900002"),
    _tk("Ruth Hale", "RH", "PARTNER", "Partner", "425.0000", "WM-900003"),
    _tk("Gerald Ashby", "GA", "OF_COUNSEL", "Of Counsel", "400.0000", "WM-900004"),
    _tk("Daniel Okafor", "DO", "ASSOCIATE", "Senior Associate", "300.0000", "WM-900005"),
    _tk("Priya Raman", "PR", "ASSOCIATE", "Associate", "275.0000", "WM-900006"),
    _tk("Samuel Brandt", "SB", "ASSOCIATE", "Associate", "250.0000", "WM-900007"),
    _tk("Lucia Ferreira", "LF", "ASSOCIATE", "Associate", "250.0000", "WM-900008"),
    _tk("Maya Chen", "MC", "PARALEGAL", "Senior Paralegal", "150.0000", None),
    _tk("Jordan Pike", "JP", "PARALEGAL", "Paralegal", "140.0000", None),
    _tk("Rosa Delgado", "RD", "PARALEGAL", "Paralegal", "140.0000", None),
    _tk("Owen Marsh", "OM", "LAW_CLERK", "Law Clerk", "95.0000", None),
    PersonSpec("Hannah Kerr", "HK", "BILLING_ADMIN", "Billing Administrator", False, None, None),
    PersonSpec("Victor Lund", "VL", "BOOKKEEPER", "Bookkeeper", False, None, None),
)

ROLE_NAMES: dict[str, str] = {
    "MANAGING_PARTNER": "Managing Partner",
    "PARTNER": "Partner",
    "OF_COUNSEL": "Of Counsel",
    "ASSOCIATE": "Associate",
    "PARALEGAL": "Paralegal",
    "LAW_CLERK": "Law Clerk",
    "BILLING_ADMIN": "Billing Administrator",
    "BOOKKEEPER": "Bookkeeper",
}

TIMEKEEPER_CLASS_BY_ROLE: dict[str, str] = {
    "MANAGING_PARTNER": "PARTNER",
    "PARTNER": "PARTNER",
    "OF_COUNSEL": "OF_COUNSEL",
    "ASSOCIATE": "ASSOCIATE",
    "PARALEGAL": "PARALEGAL",
    "LAW_CLERK": "LAW_CLERK",
}

# (kind, trust_type, display_name)
BANK_ACCOUNTS: tuple[tuple[str, str | None, str], ...] = (
    ("TRUST", "IOLTA", "Hale & Whitcombe IOLTA"),
    ("TRUST", "SEPARATE_INTEREST", "Hale & Whitcombe Estate Trust (Interest-Bearing)"),
    ("OPERATING", None, "Hale & Whitcombe Operating"),
)


@dataclass(frozen=True)
class PeopleData:
    firm_id: uuid.UUID
    firm: Row
    users: list[Row]
    roles: list[Row]
    user_roles: list[Row]
    bank_accounts: list[Row]
    user_ids: dict[str, uuid.UUID]  # by initials

    @property
    def managing_partner_id(self) -> uuid.UUID:
        return self.user_ids["EV"]


def build_people(seed: int, calendar: DemoCalendar) -> PeopleData:
    rng = module_rng(seed, "people")
    start = local_instant(calendar.H, 8, 0)

    def stamp(step: int) -> dict[str, Any]:
        moment = start + timedelta(minutes=step)
        return {"created_at": moment, "updated_at": moment}

    firm_id = deterministic_uuid7(start, rng)
    firm: Row = {
        "firm_id": firm_id,
        "name": FIRM_NAME,
        "timezone": "America/New_York",
        "currency": "USD",
        "disbursement_approval_threshold": Decimal("5000.00"),
        **stamp(0),
    }

    users: list[Row] = []
    user_ids: dict[str, uuid.UUID] = {}
    for position, person in enumerate(PEOPLE, start=1):
        moment = start + timedelta(minutes=position)
        user_id = deterministic_uuid7(moment, rng)
        user_ids[person.initials] = user_id
        users.append(
            {
                "user_id": user_id,
                "firm_id": firm_id,
                "email": person_email(person.name),
                "full_name": person.name,
                "status": "ACTIVE",
                "is_timekeeper": person.is_timekeeper,
                "timekeeper_class": TIMEKEEPER_CLASS_BY_ROLE.get(person.role_key, "STAFF"),
                "default_rate": person.rate,
                "bar_number": person.bar_number,
                **stamp(position),
            }
        )

    roles: list[Row] = []
    role_ids: dict[str, uuid.UUID] = {}
    for position, (role_key, role_name) in enumerate(ROLE_NAMES.items()):
        moment = start + timedelta(minutes=20 + position)
        role_id = deterministic_uuid7(moment, rng)
        role_ids[role_key] = role_id
        roles.append(
            {
                "role_id": role_id,
                "firm_id": firm_id,
                "role_key": role_key,
                "name": role_name,
                "created_at": moment,
            }
        )

    user_roles: list[Row] = [
        {"user_id": user_ids[person.initials], "role_id": role_ids[person.role_key], "firm_id": firm_id}
        for person in PEOPLE
    ]

    bank_accounts: list[Row] = []
    for position, (kind, trust_type, display_name) in enumerate(BANK_ACCOUNTS):
        moment = start + timedelta(minutes=30 + position)
        bank_accounts.append(
            {
                "bank_account_id": deterministic_uuid7(moment, rng),
                "firm_id": firm_id,
                "kind": kind,
                "trust_type": trust_type,
                "bank_name": BANK_NAME,
                "account_last4": f"{rng.randrange(10000):04d}",
                "display_name": display_name,
                "is_active": True,
                "created_at": moment,
                "updated_at": moment,
            }
        )

    return PeopleData(
        firm_id=firm_id,
        firm=firm,
        users=users,
        roles=roles,
        user_roles=user_roles,
        bank_accounts=bank_accounts,
        user_ids=user_ids,
    )
