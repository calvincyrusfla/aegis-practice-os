"""Demo billing setup (docs/demo-edition.md sections 6.2, 6.3 and 7).

Matter billing terms for every matter, flat-fee milestones, the 80/20 split payers of the
Harborline insureds and 18 months of released expenses. The fee cap of the Linden Row Properties
matter (showcase S1) is already set on the matter row by ``aegis.demo.clients``. No invoices or
bill runs are created here.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from aegis.demo.clients import HARBORLINE, ClientsData
from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.expense_patterns import cents, plan_expenses
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.time_data import _matter_infos
from aegis.demo.time_patterns import CIVIL, COMMERCIAL, EMPLOYMENT, ESTATE, INSURANCE
from aegis.models import metadata

Row = dict[str, Any]

EVERGREEN_COUNTS = ((CIVIL, 3), (EMPLOYMENT, 3), (COMMERCIAL, 2))
BUDGET_MATTERS = 6
WRITE_ORDER = ("matter_billing_terms", "matter_fee_milestones", "matter_split_payers", "expenses")
ESTATE_MILESTONES = (
    "Signing meeting completed",
    "Documents recorded",
    "Final documents delivered",
)


@dataclass(frozen=True)
class BillingSetupData:
    matter_billing_terms: list[Row] = field(default_factory=list)
    matter_fee_milestones: list[Row] = field(default_factory=list)
    matter_split_payers: list[Row] = field(default_factory=list)
    expenses: list[Row] = field(default_factory=list)


def _money(rng: random.Random, low: int, high: int) -> Decimal:
    """A whole-dollar amount between ``low`` and ``high`` (step 50), with cents .00."""
    return Decimal(rng.randrange(low, high + 1, 50)).quantize(Decimal("0.01"))


def _milestones(
    rng: random.Random,
    calendar: DemoCalendar,
    matter: Row,
    total: Decimal,
    firm_id: uuid.UUID,
    id_rng: random.Random,
) -> list[Row]:
    count = rng.randint(2, 3)
    share = cents(total / count)
    amounts = [share] * (count - 1)
    amounts.append(total - sum(amounts, Decimal("0.00")))
    last_day = calendar.offset(-2)
    rows: list[Row] = []
    for position, amount in enumerate(amounts):
        done = matter["opened_date"] + timedelta(days=21 * (position + 1))
        completed = done if done <= last_day and matter["status"] == "OPEN" and position == 0 else None
        moment = local_instant(matter["opened_date"], 11, position)
        rows.append(
            {
                "milestone_id": deterministic_uuid7(moment, id_rng),
                "firm_id": firm_id,
                "matter_id": matter["matter_id"],
                "description": ESTATE_MILESTONES[position],
                "amount": amount,
                "sequence": position + 1,
                "completed_on": completed,
                "billed_invoice_id": None,
            }
        )
    return rows


def _terms_rows(
    rng: random.Random,
    calendar: DemoCalendar,
    clients: ClientsData,
    firm_id: uuid.UUID,
    id_rng: random.Random,
) -> tuple[list[Row], list[Row]]:
    matters = sorted(clients.matters, key=lambda m: m["matter_number"])
    evergreen: set[uuid.UUID] = set()
    for area, count in EVERGREEN_COUNTS:
        pool = [
            m
            for m in matters
            if m["practice_area"] == area
            and m["billing_arrangement"] == "HOURLY"
            and m["status"] == "OPEN"
            and m["fee_cap_amount"] is None
        ]
        evergreen.update(m["matter_id"] for m in rng.sample(pool, count))
    litigation = [
        m
        for m in matters
        if m["practice_area"] == CIVIL
        and m["billing_arrangement"] == "HOURLY"
        and m["status"] == "OPEN"
        and m["fee_cap_amount"] is None
    ]
    budgeted = {m["matter_id"] for m in rng.sample(litigation, BUDGET_MATTERS)}

    terms: list[Row] = []
    milestones: list[Row] = []
    for matter in matters:
        arrangement = matter["billing_arrangement"]
        row: Row = {
            "matter_id": matter["matter_id"],
            "firm_id": firm_id,
            "flat_fee_amount": None,
            "flat_fee_bill_on": None,
            "hybrid_monthly_amount": None,
            "hybrid_included_minutes": None,
            "budget_amount": None,
            "invoice_layout": "STANDARD_DETAIL",
            "trust_apply_consent": "YES" if matter["matter_id"] in evergreen else "NO",
            "updated_at": local_instant(calendar.H, 8, 45),
        }
        if arrangement == "FLAT_FEE":
            if matter["practice_area"] == ESTATE:
                row["flat_fee_amount"] = _money(rng, 3500, 6500)
                row["flat_fee_bill_on"] = "MILESTONES"
                milestones.extend(
                    _milestones(rng, calendar, matter, row["flat_fee_amount"], firm_id, id_rng)
                )
            else:
                row["flat_fee_amount"] = _money(rng, 2500, 4000)
                row["flat_fee_bill_on"] = "OPENING"
        elif arrangement == "HYBRID":
            row["hybrid_monthly_amount"] = _money(rng, 2500, 6000)
            row["hybrid_included_minutes"] = rng.randrange(600, 1201, 60)
        if matter["matter_id"] in budgeted:
            row["budget_amount"] = _money(rng, 40000, 120000)
        terms.append(row)
    return terms, milestones


def _split_rows(clients: ClientsData, firm_id: uuid.UUID) -> list[Row]:
    party_names = {p["party_id"]: p["name"] for p in clients.parties}
    client_by_name = {c["legal_name"]: c["client_id"] for c in clients.clients}
    harborline_id = client_by_name[HARBORLINE]
    rows: list[Row] = []
    for matter in sorted(clients.matters, key=lambda m: m["matter_number"]):
        if matter["practice_area"] != INSURANCE or matter["client_id"] != harborline_id:
            continue
        for link in clients.matter_parties:
            if link["matter_id"] != matter["matter_id"] or link["role"] != "RELATED_ENTITY":
                continue
            insured_id = client_by_name.get(party_names[link["party_id"]])
            if insured_id is None:
                continue
            rows.append(_split(matter["matter_id"], harborline_id, firm_id, "80.00", True))
            rows.append(_split(matter["matter_id"], insured_id, firm_id, "20.00", False))
    return rows


def _split(
    matter_id: uuid.UUID, client_id: uuid.UUID, firm_id: uuid.UUID, percent: str, primary: bool
) -> Row:
    return {
        "matter_id": matter_id,
        "client_id": client_id,
        "firm_id": firm_id,
        "percent": Decimal(percent),
        "is_primary": primary,
    }


def _expense_rows(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    id_rng: random.Random,
) -> list[Row]:
    infos, refs = _matter_infos(people, clients)
    responsible = {
        row["matter_id"]: row["user_id"] for row in clients.matter_team if row["team_role"] == "RESPONSIBLE"
    }
    rows: list[Row] = []
    for position, plan in enumerate(plan_expenses(seed, calendar, infos)):
        matter_id = refs[plan.matter].matter_id
        user_id = responsible[matter_id]
        moment = local_instant(plan.expense_date, 17, 0) + timedelta(milliseconds=position)
        rows.append(
            {
                "expense_id": deterministic_uuid7(moment, id_rng),
                "firm_id": people.firm_id,
                "matter_id": matter_id,
                "incurred_by": user_id,
                "expense_date": plan.expense_date,
                "description": plan.description,
                "quantity": plan.quantity,
                "unit_cost": plan.unit_cost,
                "amount": plan.amount,
                "expense_code": plan.expense_code,
                "kind": plan.kind,
                "is_billable": plan.is_billable,
                "status": "RELEASED",
                "receipt_ref": None,
                "created_by": user_id,
                "created_at": moment,
                "updated_at": moment,
            }
        )
    return rows


def build_billing_setup(
    seed: int, calendar: DemoCalendar, people: PeopleData, clients: ClientsData
) -> BillingSetupData:
    """All billing-setup rows. Deterministic for a seed and anchor."""
    rng = module_rng(seed, "billing_setup")
    id_rng = module_rng(seed, "billing_setup.ids")
    terms, milestones = _terms_rows(rng, calendar, clients, people.firm_id, id_rng)
    return BillingSetupData(
        matter_billing_terms=terms,
        matter_fee_milestones=milestones,
        matter_split_payers=_split_rows(clients, people.firm_id),
        expenses=_expense_rows(seed, calendar, people, clients, id_rng),
    )


def write_billing_setup(connection: Connection, counts: dict[str, int], data: BillingSetupData) -> None:
    """Bulk-insert the billing-setup rows (tables in foreign-key order)."""
    for table in WRITE_ORDER:
        rows: list[Row] = getattr(data, table)
        if rows:
            connection.execute(metadata.tables[table].insert(), rows)
        counts[table] = len(rows)


__all__ = ["BillingSetupData", "build_billing_setup", "write_billing_setup"]
