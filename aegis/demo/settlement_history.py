"""Demo settlement: the showcase S10 closing statement (docs/demo-edition.md sections 7.5.1 and 8).

On the personal injury matter that holds the $150,000.00 settlement deposit from Cormorant Casualty
Insurance Co., the responsible attorney prepared a closing statement on A-2 and sent it for simulated
e-signature on A-1 at 10:00 firm-local time. It is not signed and has no payouts. The lines come from
the pure ``aegis.settlements.calc.build_statement``, so they match what the app would build.

The database guards of migration 0016 are respected: the statement and its lines are inserted while
the statement is a draft, then the signature request is written and the statement moves to SENT.
"""

from __future__ import annotations

import hashlib
import itertools
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from reportlab import rl_config
from sqlalchemy import Connection, text

from aegis.billing.invoice_documents import DEMO_FIRM
from aegis.demo.clients import ClientsData
from aegis.demo.dates import DemoCalendar, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.names import FIRM_NAME
from aegis.demo.people import PeopleData
from aegis.demo.trust_history import S10_DEPOSIT, S10_PAYOR, TrustHistoryData
from aegis.models import metadata
from aegis.settlements.calc import Payee, PayeeKind, build_statement
from aegis.settlements.pdf import ClosingLine, ClosingStatementDoc, render_closing_statement

Row = dict[str, Any]

FEE_PERCENT = Decimal("33.3333")
COSTS = Decimal("2418.60")
LIEN = Decimal("6200.00")
LIEN_PAYEE = "Bayview Regional Clinic"
COSTS_DESCRIPTION = "Case costs advanced by the firm"
LIEN_DESCRIPTION = "Medical lien"
PREPARED_OFFSET = -2
SENT_OFFSET = -1
SENT_HOUR = 10


@dataclass(frozen=True)
class SettlementData:
    settlement_statements: list[Row] = field(default_factory=list)
    settlement_lines: list[Row] = field(default_factory=list)
    signature_requests: list[Row] = field(default_factory=list)


def _render(doc: ClosingStatementDoc) -> bytes:
    """Render with reportlab's invariant mode so the PDF bytes are the same for a seed and anchor."""
    previous = rl_config.invariant
    rl_config.invariant = 1
    try:
        return render_closing_statement(doc)
    finally:
        rl_config.invariant = previous


def build_settlement_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    trust_history: TrustHistoryData,
) -> SettlementData:
    """The S10 closing statement, sent and not signed. Deterministic for a seed and anchor."""
    rng = module_rng(seed, "settlement_history")
    ticks = itertools.count()

    def new_id(instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(ticks)), rng)

    deposits = [
        e
        for e in trust_history.trust_ledger_entries
        if e["entry_type"] == "DEPOSIT" and e["amount"] == S10_DEPOSIT and e["payor_payee"] == S10_PAYOR
    ]
    if len(deposits) != 1:
        raise ValueError("The settlement deposit of showcase S10 is missing")
    deposit = deposits[0]
    matter = next(m for m in clients.matters if m["matter_id"] == deposit["matter_id"])
    client = next(c for c in clients.clients if c["client_id"] == matter["client_id"])
    client_name = str(client["display_name"] or client["legal_name"])
    contacts = sorted(
        (c for c in clients.client_contacts if c["client_id"] == client["client_id"] and c["email"]),
        key=lambda c: (not c["is_primary"], c["created_at"], str(c["contact_id"])),
    )
    if not contacts:
        raise ValueError("The S10 client has no contact with an email address")
    signer_email = contacts[0]["email"]
    attorney_id = matter["responsible_attorney_id"]

    prepared_at = local_instant(calendar.offset(PREPARED_OFFSET), 14, 0)
    sent_at = local_instant(calendar.offset(SENT_OFFSET), SENT_HOUR, 0)

    statement = build_statement(
        S10_DEPOSIT,
        fee_percent=FEE_PERCENT,
        payees=[
            Payee(PayeeKind.COST, FIRM_NAME, COSTS_DESCRIPTION, COSTS),
            Payee(PayeeKind.LIEN, LIEN_PAYEE, LIEN_DESCRIPTION, LIEN),
        ],
        client_name=client_name,
    )
    lines = [replace(line, payee=FIRM_NAME) if line.kind == "FEE" else line for line in statement.lines]

    document = _render(
        ClosingStatementDoc(
            firm_name=FIRM_NAME,
            firm_address_lines=tuple(DEMO_FIRM.address_lines),
            firm_phone=DEMO_FIRM.phone,
            statement_date=calendar.offset(SENT_OFFSET),
            client_name=client_name,
            matter_number=matter["matter_number"],
            matter_title=matter["title"],
            gross_amount=statement.gross,
            lines=tuple(
                ClosingLine(line.kind.value, line.payee, line.description, line.amount) for line in lines
            ),
            signer_name=client_name,
            demo=True,
        )
    )

    statement_id = new_id(prepared_at)
    request_id = new_id(sent_at)
    data = SettlementData()
    data.settlement_statements.append(
        {
            "statement_id": statement_id,
            "firm_id": people.firm_id,
            "matter_id": matter["matter_id"],
            "status": "SENT",
            "gross_amount": statement.gross,
            "fee_basis": statement.fee_basis,
            "fee_percent": statement.fee_percent,
            "fee_amount": statement.fee_amount,
            "client_net": statement.client_net,
            "deposit_entry_id": deposit["entry_id"],
            "signature_request_id": request_id,
            "prepared_by": attorney_id,
            "sent_at": sent_at,
            "signed_at": None,
            "void_reason": None,
            "created_at": prepared_at,
            "updated_at": sent_at,
        }
    )
    for line in lines:
        data.settlement_lines.append(
            {
                "line_id": new_id(prepared_at),
                "firm_id": people.firm_id,
                "statement_id": statement_id,
                "kind": line.kind.value,
                "payee": line.payee,
                "description": line.description,
                "amount": line.amount,
                "sort_order": line.sort_order,
                "created_at": prepared_at,
                "updated_at": prepared_at,
            }
        )
    data.signature_requests.append(
        {
            "request_id": request_id,
            "firm_id": people.firm_id,
            "document_kind": "CLOSING_STATEMENT",
            "subject_id": statement_id,
            "title": f"Closing statement - {matter['title']}",
            "document": document,
            "document_sha256": hashlib.sha256(document).hexdigest(),
            "signer_name": client_name,
            "signer_email": signer_email,
            "status": "SENT",
            "method": "SIMULATED",
            "sent_by": attorney_id,
            "sent_at": sent_at,
            "completed_at": None,
            "decline_reason": None,
            "token": f"{rng.getrandbits(256):064x}",
            "created_at": sent_at,
            "updated_at": sent_at,
        }
    )
    return data


def _insert(connection: Connection, counts: dict[str, int], table: str, rows: list[Row]) -> None:
    if rows:
        connection.execute(metadata.tables[table].insert(), rows)
    counts[table] = counts.get(table, 0) + len(rows)


def write_settlement_history(connection: Connection, counts: dict[str, int], data: SettlementData) -> None:
    """Write the statement as a draft with its lines, add the request, then send it (migration 0016)."""
    drafts = [
        {**row, "status": "DRAFT", "signature_request_id": None, "sent_at": None}
        for row in data.settlement_statements
    ]
    _insert(connection, counts, "settlement_statements", drafts)
    _insert(connection, counts, "settlement_lines", data.settlement_lines)
    _insert(connection, counts, "signature_requests", data.signature_requests)
    for row in data.settlement_statements:
        connection.execute(
            text(
                "UPDATE settlement_statements SET status = :status, "
                "signature_request_id = :request_id, sent_at = :sent_at WHERE statement_id = :statement_id"
            ),
            {
                "status": row["status"],
                "request_id": row["signature_request_id"],
                "sent_at": row["sent_at"],
                "statement_id": row["statement_id"],
            },
        )


__all__ = [
    "SettlementData",
    "build_settlement_history",
    "write_settlement_history",
]
