"""Demo data generator, part 1 (docs/demo-edition.md sections 4 to 6 and 10).

Creates the firm, its 14 users with roles, the bank accounts, 45 clients with contacts, 90
matters with teams, parties and the ethical wall, then the time data (aegis.demo.time_data):
guideline sets, client billing settings, rate rules, time entries, suggestions and a timer, the
billing setup with expenses (aegis.demo.billing_setup_data) and the billing history
(aegis.demo.billing_history): 17 completed monthly bill runs with sent invoices.

Added in later batches:
- prospects and the conflict-search data of section 6.4 (intake)
- evergreen retainer balances and all trust history
- the M1 bill run, off-cycle invoices and payments
- deadlines and the trial-date cascade
- showcase situations S1 to S10 (section 8)
- the single-row demo state (section 11)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Engine, text

from aegis.demo.billing_history import build_billing_history, write_billing_history
from aegis.demo.billing_setup_data import build_billing_setup, write_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar, default_anchor
from aegis.demo.people import build_people
from aegis.demo.time_data import build_time, write_time
from aegis.models import metadata

DEFAULT_SEED = 2026
GENERATOR_VERSION = 1
GENERATION_REASON = "Demo data generation"


@dataclass(frozen=True)
class GenerationSummary:
    seed: int
    anchor: date
    counts: dict[str, int]


def _insert(connection: Any, counts: dict[str, int], table: str, rows: list[dict[str, Any]]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = len(rows)


def generate(engine: Engine, seed: int = DEFAULT_SEED, anchor: date | None = None) -> GenerationSummary:
    """Fill an empty, migrated database. Runs as the owner in one transaction."""
    anchor = anchor or default_anchor()
    calendar = DemoCalendar(anchor)
    people = build_people(seed, calendar)
    clients = build_clients(seed, calendar, people)
    time_data = build_time(seed, calendar, people, clients)
    billing_setup = build_billing_setup(seed, calendar, people, clients)
    billing_history = build_billing_history(seed, calendar, people, clients, time_data, billing_setup)
    counts: dict[str, int] = {}

    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.reason', :reason, true)"), {"reason": GENERATION_REASON}
        )
        _insert(connection, counts, "firms", [people.firm])
        _insert(connection, counts, "users", people.users)
        connection.execute(
            text("SELECT set_config('app.user_id', :user_id, true)"),
            {"user_id": str(people.managing_partner_id)},
        )
        _insert(connection, counts, "roles", people.roles)
        _insert(connection, counts, "user_roles", people.user_roles)
        _insert(connection, counts, "bank_accounts", people.bank_accounts)
        _insert(connection, counts, "parties", clients.parties)
        _insert(connection, counts, "clients", clients.clients)
        _insert(connection, counts, "client_contacts", clients.client_contacts)
        _insert(connection, counts, "matters", clients.matters)
        _insert(connection, counts, "matter_parties", clients.matter_parties)
        _insert(connection, counts, "matter_team", clients.matter_team)
        _insert(connection, counts, "ethical_walls", clients.ethical_walls)
        write_time(connection, counts, time_data)
        write_billing_setup(connection, counts, billing_setup)
        write_billing_history(connection, counts, billing_history)
    return GenerationSummary(seed=seed, anchor=anchor, counts=counts)
