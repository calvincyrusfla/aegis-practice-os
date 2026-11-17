"""Demo data generator, part 1 (docs/demo-edition.md sections 4 to 6 and 10).

Creates the firm, its 14 users with roles, the bank accounts, 45 clients with contacts, 90
matters with teams, parties and the ethical wall, then the time data (aegis.demo.time_data):
guideline sets, client billing settings, rate rules, time entries, suggestions and a timer, the
billing setup with expenses (aegis.demo.billing_setup_data) and the billing history
(aegis.demo.billing_history): 17 completed monthly bill runs with sent invoices, their e-billing
submissions with showcase S8 (aegis.demo.ebilling_history), then the open
M1 bill run (aegis.demo.billing_current), the A/R history of sections 7.2 and 7.4: payments, the
off-cycle invoice states, the late and returned payments and the courtesy credit
(aegis.demo.ar_history), the trust history of section 7.5 (aegis.demo.trust_history: deposits,
evergreen invoices paid from trust, disbursements, refunds, showcases S2, S3, S5 and the S10
deposit), the simulated bank statements and signed-off monthly three-way reconciliations of every
trust account (aegis.demo.trust_recon_history), the two prospects of section 6.4 with their
conflict searches, the open S6 hit, the sent engagement letter and its outbox e-mail
(aegis.demo.intake_history), the deadlines of section 7.3 with their trigger events,
verifications, the S7 trial date and its cascade, the calendar events and the simulated calendar
sync log (aegis.demo.deadline_history), the portal accounts and activity with the S9 invoice view
and the filed emails behind the email suggestions (aegis.demo.portal_history), the S10 closing
statement sent for e-signature (aegis.demo.settlement_history), and last the accounting periods,
H..M2 locked.

Added in later batches:
- showcase situations S1 to S10 (section 8)
- the single-row demo state (section 11)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Engine, text

from aegis.accounting.sync import AccountingSyncService
from aegis.demo.ar_history import build_ar_history, write_ar_history
from aegis.demo.billing_current import (
    build_current_run,
    build_period_locks,
    write_current_run,
    write_period_locks,
)
from aegis.demo.billing_history import build_billing_history, write_billing_history
from aegis.demo.billing_setup_data import build_billing_setup, write_billing_setup
from aegis.demo.clients import build_clients
from aegis.demo.dates import DemoCalendar, add_months, default_anchor, local_instant
from aegis.demo.deadline_history import build_deadline_history, write_deadline_history
from aegis.demo.ebilling_history import build_ebilling_history, write_ebilling_history
from aegis.demo.intake_history import build_intake_history, write_intake_history
from aegis.demo.people import PeopleData, build_people
from aegis.demo.portal_history import build_portal_history, write_portal_history
from aegis.demo.settlement_history import build_settlement_history, write_settlement_history
from aegis.demo.time_data import build_time, write_time
from aegis.demo.trust_history import build_trust_history, write_trust_history
from aegis.demo.trust_recon_history import build_trust_recon_history, write_trust_recon_history
from aegis.models import metadata
from aegis.tenancy import firm_session
from aegis.web.session import load_session_user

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


def _post_past_months(engine: Engine, people: PeopleData, calendar: DemoCalendar) -> int:
    """Post the simulated QBO summary journal of every month H..M2, as the bookkeeper.

    Victor Lund (BOOKKEEPER) holds view_firm_financials, so he posts; no fallback is needed.
    Each post is dated the 12th of the next month at 17:00 firm-local time. M1 and M0 stay open.
    """
    victor_id = people.user_ids["VL"]
    posted = 0
    with firm_session(engine, people.firm_id, victor_id) as session:
        user = load_session_user(session, victor_id, people.firm_id, True)
        if user is None:
            raise RuntimeError("The demo bookkeeper could not be loaded")
        service = AccountingSyncService(session, user)
        month = calendar.H
        while month <= calendar.M2:
            when = local_instant(add_months(month, 1).replace(day=12), 17, 0)
            service.post("QBO", month.year, month.month, posted_at=when)
            posted += 1
            month = add_months(month, 1)
    return posted


def generate(engine: Engine, seed: int = DEFAULT_SEED, anchor: date | None = None) -> GenerationSummary:
    """Fill an empty, migrated database. Runs as the owner in one transaction."""
    anchor = anchor or default_anchor()
    calendar = DemoCalendar(anchor)
    people = build_people(seed, calendar)
    clients = build_clients(seed, calendar, people)
    time_data = build_time(seed, calendar, people, clients)
    billing_setup = build_billing_setup(seed, calendar, people, clients)
    billing_history = build_billing_history(seed, calendar, people, clients, time_data, billing_setup)
    # Right after the billing history: it sets the rate of the one S8 line before anything reads it.
    ebilling = build_ebilling_history(seed, calendar, people, clients, time_data, billing_history)
    current_run = build_current_run(
        seed, calendar, people, clients, time_data, billing_setup, billing_history
    )
    trust_history = build_trust_history(
        seed, calendar, people, clients, billing_setup, billing_history
    )
    trust_recon = build_trust_recon_history(seed, calendar, people, trust_history)
    ar_history = build_ar_history(
        seed, calendar, people, clients, billing_history, trust_history.trust_paid
    )
    intake = build_intake_history(seed, calendar, people, clients)
    deadlines = build_deadline_history(seed, calendar, people, clients, time_data)
    portal = build_portal_history(
        seed, calendar, people, clients, time_data, billing_history, trust_history
    )
    settlement = build_settlement_history(seed, calendar, people, clients, trust_history)
    period_locks = build_period_locks(calendar, people, people.firm_id)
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
        write_ebilling_history(connection, counts, ebilling)
        write_current_run(connection, counts, current_run)
        write_ar_history(connection, counts, ar_history)
        # After the A/R history: its checks pay the part of an invoice that trust did not.
        write_trust_history(connection, counts, trust_history)
        write_trust_recon_history(connection, counts, trust_recon)
        write_intake_history(connection, counts, intake)
        write_deadline_history(connection, counts, deadlines)
        write_portal_history(connection, counts, portal)
        write_settlement_history(connection, counts, settlement)
        # Last: the database refuses writes dated in a locked period.
        write_period_locks(connection, counts, period_locks)
    counts["accounting_sync_runs"] = _post_past_months(engine, people, calendar)
    return GenerationSummary(seed=seed, anchor=anchor, counts=counts)
