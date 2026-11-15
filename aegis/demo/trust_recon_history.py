"""Demo trust reconciliations: simulated monthly statements, signed off (docs/demo-edition.md 7.2, 7.5).

For each trust account and each month from H's month through M1 the bank's view of the ledger is
simulated (aegis.trust.reconcile.simulate_statement), the statement lines are tied to the ledger
entries they came from, and the three-way reconciliation is computed with the pure function and
stored as signed off by the bookkeeper on the 10th of the next month. An entry the bank had not
posted by month end is outstanding that month and appears on the next statement.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from aegis.core.money import to_money
from aegis.demo.dates import DemoCalendar, add_months, local_instant, month_end
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.people import PeopleData
from aegis.demo.trust_history import BOOKKEEPER_INITIALS, TrustHistoryData
from aegis.models import metadata
from aegis.trust.reconcile import (
    _LINE_NAMESPACE,
    LedgerItem,
    Matching,
    simulate_statement,
    three_way,
)

Row = dict[str, Any]

WRITE_ORDER = ("bank_statements", "bank_statement_lines", "trust_reconciliations")
SIGN_OFF_DAY = 10
_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class TrustReconData:
    bank_statements: list[Row] = field(default_factory=list)
    bank_statement_lines: list[Row] = field(default_factory=list)
    trust_reconciliations: list[Row] = field(default_factory=list)


def _months(calendar: DemoCalendar) -> list[date]:
    months: list[date] = []
    current = calendar.H
    while current <= calendar.M1:
        months.append(current)
        current = add_months(current, 1)
    return months


def build_trust_recon_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    trust_history: TrustHistoryData,
) -> TrustReconData:
    """Statements, lines and signed-off reconciliations. Deterministic for a seed and anchor."""
    id_rng = module_rng(seed, "trust_recon")
    ticks = itertools.count()
    firm_id = people.firm_id
    bookkeeper_id = people.user_ids[BOOKKEEPER_INITIALS]

    def new_id(instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(ticks)), id_rng)

    cleared_on = {
        c["entry_id"]: c["cleared_at"].date() for c in trust_history.trust_deposit_clearances
    }
    statements: list[Row] = []
    lines: list[Row] = []
    reconciliations: list[Row] = []

    accounts = sorted(
        (b["bank_account_id"] for b in people.bank_accounts if b["kind"] == "TRUST"), key=str
    )
    for bank_id in accounts:
        ledger = [
            LedgerItem(
                entry_id=e["entry_id"],
                matter_id=e["matter_id"],
                client_id=e["client_id"],
                entry_type=e["entry_type"],
                amount=e["amount"],
                transaction_date=e["transaction_date"],
                cleared_on=cleared_on.get(e["entry_id"]),
                reference=e["reference_number"],
                payor_payee=e["payor_payee"],
            )
            for e in trust_history.trust_ledger_entries
            if e["bank_account_id"] == bank_id
        ]
        entry_of_line = {uuid.uuid5(_LINE_NAMESPACE, str(item.entry_id)): item.entry_id for item in ledger}
        opening = _ZERO
        matched: list[tuple[uuid.UUID, uuid.UUID]] = []
        for first in _months(calendar):
            last = month_end(first)
            simulated, closing = simulate_statement(ledger, first, last, opening, {})
            statement_at = local_instant(last + timedelta(days=1), 6, 0)
            statement_id = new_id(statement_at)
            statements.append(
                {
                    "statement_id": statement_id,
                    "firm_id": firm_id,
                    "bank_account_id": bank_id,
                    "period_start": first,
                    "period_end": last,
                    "opening_balance": opening,
                    "closing_balance": closing,
                    "source": "SIMULATED",
                    "created_by": bookkeeper_id,
                    "created_at": statement_at,
                }
            )
            for line in simulated:
                entry_id = entry_of_line[line.line_id]
                matched.append((line.line_id, entry_id))
                lines.append(
                    {
                        "line_id": new_id(local_instant(line.posted_on, 6, 0)),
                        "firm_id": firm_id,
                        "statement_id": statement_id,
                        "posted_on": line.posted_on,
                        "amount": line.amount,
                        "description": line.description,
                        "reference": line.reference,
                        "matched_entry_id": entry_id,
                        "created_at": statement_at,
                    }
                )

            result = three_way(last, closing, ledger, Matching(list(matched), [], []))
            if result.difference != 0:
                raise ValueError(
                    f"Demo trust reconciliation for {first:%Y-%m} is off by {result.difference}"
                )
            sign_day = add_months(first, 1).replace(day=SIGN_OFF_DAY)
            if first == calendar.M1 and calendar.A < sign_day:
                sign_day = calendar.A
            signed_at = local_instant(sign_day, 16, 0)
            created_at = signed_at - timedelta(hours=1)
            reconciliations.append(
                {
                    "reconciliation_id": new_id(created_at),
                    "firm_id": firm_id,
                    "bank_account_id": bank_id,
                    "period_end": last,
                    "statement_id": statement_id,
                    "bank_balance": result.bank_balance,
                    "outstanding_deposits": result.outstanding_deposits,
                    "outstanding_checks": result.outstanding_checks,
                    "adjusted_bank_balance": result.adjusted_bank_balance,
                    "journal_balance": result.journal_balance,
                    "client_ledger_total": result.client_ledger_total,
                    "difference": to_money(result.difference),
                    "status": "SIGNED_OFF",
                    "signed_off_by": bookkeeper_id,
                    "signed_off_at": signed_at,
                    "supersedes_id": None,
                    "created_by": bookkeeper_id,
                    "created_at": created_at,
                    "updated_at": signed_at,
                }
            )
            opening = closing
    return TrustReconData(statements, lines, reconciliations)


def write_trust_recon_history(connection: Connection, counts: dict[str, int], data: TrustReconData) -> None:
    """Write the statements, lines and reconciliations on the generator's open transaction."""
    for table in WRITE_ORDER:
        rows: list[Row] = getattr(data, table)
        if rows:
            connection.execute(metadata.tables[table].insert(), rows)
        counts[table] = counts.get(table, 0) + len(rows)


__all__ = ["TrustReconData", "build_trust_recon_history", "write_trust_recon_history"]
