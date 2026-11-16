"""Timeslips importer: write a staged export into Aegis (docs/migration.md).

``write_import`` inserts every row of a ``StagedImport`` as the session user, in dependency order
and with bulk inserts, and then locks the months up to the cutover (Cutover rule 2). It neither
commits nor rolls back: the caller owns the transaction (a dry run rolls back, a commit commits).
Validation is the parser's job; a staged import that still has errors is refused with
``ValueError`` before anything is written, and so is an import that would collide with rows the
firm already has, take a trust balance below zero or touch a locked month.

The rows are written directly (the application role cannot insert trust ledger rows and the
normal posting path would hold large disbursements), the way ``aegis.demo.trust_history`` does.
"""

from __future__ import annotations

import calendar
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, insert, text, update
from sqlalchemy.orm import Session

from aegis.core.ids import uuid7
from aegis.core.money import amount_for_minutes, line_amount
from aegis.migration.timeslips import StagedImport, StagedMatter, StagedSlip, StagedTrustTransaction
from aegis.models import metadata

Row = dict[str, Any]

SOURCE = "TIMESLIPS"
ZERO = Decimal("0.00")
HOLD_NOTE = "Held in Timeslips at cutover; review before billing."
NO_DESCRIPTION = "(no description)"
TABLES = (
    "users",
    "rate_rules",
    "parties",
    "clients",
    "client_contacts",
    "matters",
    "matter_team",
    "matter_parties",
    "time_entries",
    "expenses",
    "invoices",
    "invoice_lines",
    "trust_ledger_entries",
    "trust_deposit_clearances",
    "matter_trust_balances",
    "payments",
    "payment_applications",
    "accounting_periods",
)
_CLASSES = {
    "partner": "PARTNER",
    "associate": "ASSOCIATE",
    "of counsel": "OF_COUNSEL",
    "paralegal": "PARALEGAL",
    "law clerk": "LAW_CLERK",
    "staff": "STAFF",
    "secretary": "STAFF",
}
_ARRANGEMENTS = {"hourly": "HOURLY", "flat fee": "FLAT_FEE", "contingency": "CONTINGENCY"}
_METHODS = {"check": "CHECK", "ach": "ACH", "wire": "WIRE", "card": "CARD", "cash": "CASH"}
_ENTRY_TYPES = {
    "deposit": "DEPOSIT",
    "disbursement": "DISBURSEMENT",
    "applied to invoice": "INVOICE_APPLICATION",
    "refund": "REFUND",
}


@dataclass(frozen=True)
class ImportSettings:
    cutover: date
    operating_bank_account_id: uuid.UUID | None
    trust_bank_account_id: uuid.UUID | None


@dataclass(frozen=True)
class WriteIssue:
    file: str
    row: int
    column: str
    severity: Literal["error", "warning"]
    code: str
    message: str


@dataclass(frozen=True)
class RowMapEntry:
    """One created row and the Timeslips row it came from (the import's row map)."""

    table: str
    row_id: str
    file: str
    row: int
    key: str


@dataclass
class WriteResult:
    counts: dict[str, int] = field(default_factory=dict)
    issues: list[WriteIssue] = field(default_factory=list)
    row_map: list[RowMapEntry] = field(default_factory=list)
    locked_months: list[date] = field(default_factory=list)


class ImportRefused(ValueError):
    """The import cannot be written; ``issues`` says why. Nothing has been written."""

    def __init__(self, issues: list[WriteIssue]) -> None:
        self.issues = issues
        shown = "; ".join(f"{i.code}: {i.message}" for i in issues[:6])
        more = f" (and {len(issues) - 6} more)" if len(issues) > 6 else ""
        super().__init__(f"The Timeslips import was refused. {shown}{more}")


@dataclass(frozen=True)
class _Posting:
    txn: StagedTrustTransaction
    row: int
    amount: Decimal
    running: Decimal


def _none(value: str) -> str | None:
    return value or None


def _month_end(day: date) -> date:
    return date(day.year, day.month, calendar.monthrange(day.year, day.month)[1])


def _months(first: date, last: date) -> list[date]:
    """First days of the months from the month of ``first`` through the month of ``last``."""
    months: list[date] = []
    current = date(first.year, first.month, 1)
    while current <= last:
        months.append(current)
        current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
    return months


def _imported_dates(staged: StagedImport) -> list[date]:
    dates = [s.date for s in staged.slips]
    dates += [i.invoice_date for i in staged.invoices]
    dates += [p.payment_date for p in staged.payments if p.method.lower() != "trust"]
    dates += [t.txn_date for t in staged.trust_transactions]
    return dates


def _lock_start(staged: StagedImport, cutover: date) -> date:
    return min([*_imported_dates(staged), cutover])


def _plan_trust(staged: StagedImport) -> tuple[list[_Posting], list[WriteIssue]]:
    """Order the trust rows per matter (date, then transaction id) and compute running balances."""
    numeric = all(t.transaction_id.isdigit() for t in staged.trust_transactions)

    def order(item: tuple[int, StagedTrustTransaction]) -> tuple[date, int, str]:
        txn = item[1]
        if numeric:
            return (txn.txn_date, int(txn.transaction_id), "")
        return (txn.txn_date, 0, txn.transaction_id)

    postings: list[_Posting] = []
    issues: list[WriteIssue] = []
    balance: dict[str, Decimal] = {}
    for index, txn in sorted(enumerate(staged.trust_transactions), key=order):
        signed = txn.amount if txn.kind.lower() == "deposit" else -txn.amount
        running = balance.get(txn.matter, ZERO) + signed
        if running < 0:
            issues.append(
                WriteIssue(
                    "trust.csv",
                    index + 2,
                    "amount",
                    "error",
                    "TRUST_NEGATIVE",
                    f"Transaction {txn.transaction_id} takes the trust balance of matter {txn.matter} "
                    "below zero. Check the amount and the order of the matter's trust rows.",
                )
            )
            continue
        balance[txn.matter] = running
        postings.append(_Posting(txn, index + 2, signed, running))
    return postings, issues


class _Writer:
    def __init__(
        self,
        session: Session,
        firm_id: uuid.UUID,
        user_id: uuid.UUID,
        staged: StagedImport,
        settings: ImportSettings,
        postings: list[_Posting],
        tz: ZoneInfo,
    ) -> None:
        self.session = session
        self.firm_id = firm_id
        self.user_id = user_id
        self.staged = staged
        self.settings = settings
        self.postings = postings
        self.tz = tz
        self.now = datetime.now(UTC)
        self.result = WriteResult(counts=dict.fromkeys(TABLES, 0))
        self.user_ids: dict[str, uuid.UUID] = {}
        self.party_ids: dict[str, uuid.UUID] = {}
        self.client_ids: dict[str, uuid.UUID] = {}
        self.client_numbers: dict[str, str] = {}
        self.client_terms: dict[str, int] = {}
        self.matter_ids: dict[str, uuid.UUID] = {}
        self.matter_clients: dict[str, str] = {}
        self.invoice_ids: dict[str, uuid.UUID] = {}

    # helpers --------------------------------------------------------------------------------

    def _insert(self, table: str, rows: list[Row]) -> None:
        if rows:
            self.session.execute(insert(metadata.tables[table]), rows)
        self.result.counts[table] += len(rows)

    def _map(self, table: str, row_id: object, file: str, row: int, key: str) -> None:
        self.result.row_map.append(RowMapEntry(table, str(row_id), file, row, key))

    def _start_of_day(self, day: date) -> datetime:
        return datetime.combine(day, time.min, tzinfo=self.tz).astimezone(UTC)

    def _user(self, nickname: str | None) -> uuid.UUID:
        if nickname is None:
            return self.user_id
        try:
            return self.user_ids[nickname]
        except KeyError:
            raise ValueError(f"Timekeeper {nickname} is not in the staged import") from None

    # stages ---------------------------------------------------------------------------------

    def run(self) -> WriteResult:
        self.timekeepers()
        self.clients()
        self.matters()
        self.slips()
        self.invoices()
        self.trust_and_payments()
        self.lock_months()
        return self.result

    def timekeepers(self) -> None:
        users: list[Row] = []
        rules: list[Row] = []
        rule_from = self.settings.cutover + timedelta(days=1)
        for index, tk in enumerate(self.staged.timekeepers):
            user_id = uuid7()
            self.user_ids[tk.nickname] = user_id
            users.append(
                {
                    "user_id": user_id,
                    "firm_id": self.firm_id,
                    "email": f"{tk.nickname.lower()}@timeslips-import.invalid",
                    "full_name": tk.full_name,
                    "status": "ACTIVE" if tk.active else "INACTIVE",
                    "is_timekeeper": True,
                    "timekeeper_class": _CLASSES.get(tk.title.strip().lower()),
                    "default_rate": tk.hourly_rate,
                    "legacy_source": SOURCE,
                    "legacy_id": tk.nickname,
                }
            )
            self._map("users", user_id, "timekeepers.csv", index + 2, tk.nickname)
            if tk.hourly_rate is not None:
                rule_id = uuid7()
                rules.append(
                    {
                        "rule_id": rule_id,
                        "firm_id": self.firm_id,
                        "scope": "FIRM",
                        "client_id": None,
                        "matter_id": None,
                        "timekeeper_id": user_id,
                        "timekeeper_class": None,
                        "task_code": None,
                        "rate": tk.hourly_rate,
                        "effective_from": rule_from,
                        "effective_to": None,
                    }
                )
                self._map("rate_rules", rule_id, "timekeepers.csv", index + 2, tk.nickname)
        self._insert("users", users)
        self._insert("rate_rules", rules)

    def _highest_client_number(self, prefix: str) -> int:
        numbers = self.session.execute(
            text("SELECT client_number FROM clients WHERE firm_id = :f AND client_number LIKE :p"),
            {"f": self.firm_id, "p": prefix + "%"},
        ).scalars().all()
        highest = 0
        for number in numbers:
            suffix = str(number)[len(prefix) :]
            if suffix.isdigit():
                highest = max(highest, int(suffix))
        return highest

    def _attorney(self, matter: StagedMatter) -> uuid.UUID:
        return self._user(matter.responsible)

    def clients(self) -> None:
        by_client: dict[str, list[StagedMatter]] = {}
        for matter in self.staged.matters:
            by_client.setdefault(matter.client, []).append(matter)
        prefix = f"CL-{self.settings.cutover.year}-"
        counter = self._highest_client_number(prefix)

        parties: list[Row] = []
        clients: list[Row] = []
        contacts: list[Row] = []
        ordered = sorted(enumerate(self.staged.clients), key=lambda item: item[1].nickname)
        for index, client in ordered:
            counter += 1
            number = f"{prefix}{counter:04d}"
            matters = by_client.get(client.nickname, [])
            earliest = min(matters, key=lambda m: (m.open_date, m.nickname)) if matters else None
            party_id, client_id, contact_id = uuid7(), uuid7(), uuid7()
            terms = 30 if client.payment_terms_days is None else client.payment_terms_days
            self.party_ids[client.nickname] = party_id
            self.client_ids[client.nickname] = client_id
            self.client_numbers[client.nickname] = number
            self.client_terms[client.nickname] = terms
            individual = client.client_type.lower() == "individual"
            parties.append(
                {
                    "party_id": party_id,
                    "firm_id": self.firm_id,
                    "name": client.full_name,
                    "normalized_name": client.full_name.lower(),
                    "kind": "PERSON" if individual else "ORGANIZATION",
                }
            )
            clients.append(
                {
                    "client_id": client_id,
                    "firm_id": self.firm_id,
                    "client_number": number,
                    "client_type": "INDIVIDUAL" if individual else "CORPORATE",
                    "legal_name": client.full_name,
                    "display_name": None,
                    "status": "ACTIVE" if any(m.close_date is None for m in matters) else "INACTIVE",
                    "originating_attorney_id": self._attorney(earliest) if earliest else self.user_id,
                    "payment_terms_days": terms,
                    "notes": _none(client.notes),
                    "legacy_source": SOURCE,
                    "legacy_id": client.nickname,
                }
            )
            lines = [*client.address_lines, "", ""]
            contacts.append(
                {
                    "contact_id": contact_id,
                    "firm_id": self.firm_id,
                    "client_id": client_id,
                    "full_name": client.full_name,
                    "email": _none(client.email),
                    "phone": _none(client.phone),
                    "address_line1": _none(lines[0]),
                    "address_line2": _none(lines[1]),
                    "city": _none(client.city),
                    "region": _none(client.state),
                    "postal_code": _none(client.zip_code),
                    "country": "US",
                    "is_primary": True,
                    "receives_invoices": True,
                    "legacy_source": SOURCE,
                    "legacy_id": client.nickname,
                }
            )
            created = (("parties", party_id), ("clients", client_id), ("client_contacts", contact_id))
            for table, row_id in created:
                self._map(table, row_id, "clients.csv", index + 2, client.nickname)
        self._insert("parties", parties)
        self._insert("clients", clients)
        self._insert("client_contacts", contacts)

    def matters(self) -> None:
        position = {m.nickname: i for i, m in enumerate(self.staged.matters)}
        sequence: dict[str, int] = {}
        taken: dict[str, int] = {}
        for matter in sorted(self.staged.matters, key=lambda m: (m.client, m.open_date, m.nickname)):
            taken[matter.client] = taken.get(matter.client, 0) + 1
            sequence[matter.nickname] = taken[matter.client]
            self.matter_clients[matter.nickname] = matter.client

        rows: list[Row] = []
        team: list[Row] = []
        links: list[Row] = []
        for matter in self.staged.matters:
            if matter.client not in self.client_ids:
                raise ValueError(f"Client {matter.client} of matter {matter.nickname} is not staged")
            matter_id = uuid7()
            self.matter_ids[matter.nickname] = matter_id
            attorney = self._attorney(matter)
            number = f"{self.client_numbers[matter.client][3:]}-{sequence[matter.nickname]:03d}"
            row = position[matter.nickname] + 2
            rows.append(
                {
                    "matter_id": matter_id,
                    "firm_id": self.firm_id,
                    "client_id": self.client_ids[matter.client],
                    "matter_number": number,
                    "title": matter.title,
                    "practice_area": matter.practice_area or "General",
                    "billing_arrangement": _ARRANGEMENTS[matter.billing_arrangement.lower()],
                    "status": "CLOSED" if matter.close_date else "OPEN",
                    "responsible_attorney_id": attorney,
                    "opened_date": matter.open_date,
                    "closed_date": matter.close_date,
                    "fee_cap_amount": matter.fee_cap,
                    "legacy_source": SOURCE,
                    "legacy_id": matter.nickname,
                }
            )
            team.append(
                {
                    "matter_id": matter_id,
                    "user_id": attorney,
                    "firm_id": self.firm_id,
                    "team_role": "RESPONSIBLE",
                }
            )
            party_id = self.party_ids[matter.client]
            links.append(
                {"matter_id": matter_id, "party_id": party_id, "firm_id": self.firm_id, "role": "CLIENT"}
            )
            self._map("matters", matter_id, "matters.csv", row, matter.nickname)
            self._map("matter_team", f"{matter_id}:{attorney}", "matters.csv", row, matter.nickname)
            self._map("matter_parties", f"{matter_id}:{party_id}:CLIENT", "matters.csv", row, matter.nickname)
        self._insert("matters", rows)
        self._insert("matter_team", team)
        self._insert("matter_parties", links)

    def _hold_warning(self, slip: StagedSlip, row: int) -> None:
        if slip.kind.lower() == "time":
            message = (
                f"Slip {slip.slip_id} was on Hold in Timeslips; it was imported as RELEASED with the note "
                "'Held in Timeslips at cutover; review before billing.'"
            )
        else:
            message = (
                f"Expense slip {slip.slip_id} was on Hold in Timeslips; it was imported as RELEASED. "
                "Expenses have no note column, so review it on the first pre-bill."
            )
        self.result.issues.append(WriteIssue("slips.csv", row, "status", "warning", "HOLD_SLIP", message))

    def slips(self) -> None:
        activities = {a.code: a for a in self.staged.activities}
        entries: list[Row] = []
        expenses: list[Row] = []
        for index, slip in enumerate(self.staged.slips):
            row = index + 2
            if slip.matter not in self.matter_ids:
                raise ValueError(f"Matter {slip.matter} of slip {slip.slip_id} is not in the staged import")
            matter_id = self.matter_ids[slip.matter]
            activity = activities.get(slip.activity) if slip.activity else None
            held = slip.status.lower() == "hold"
            status = "BILLED" if slip.status.lower() == "billed" else "RELEASED"
            description = slip.description or NO_DESCRIPTION
            new_id = uuid7()
            if held:
                self._hold_warning(slip, row)
            if slip.kind.lower() == "time":
                minutes = slip.minutes or 0
                rate = slip.rate if slip.rate is not None else Decimal("0.0000")
                entries.append(
                    {
                        "entry_id": new_id,
                        "firm_id": self.firm_id,
                        "matter_id": matter_id,
                        "timekeeper_id": self._user(slip.timekeeper),
                        "entry_date": slip.date,
                        "actual_minutes": minutes,
                        "billable_minutes": minutes,
                        "narrative": description,
                        "task_code": _none(activity.utbms_task_code) if activity else None,
                        "activity_code": _none(activity.utbms_activity_code) if activity else None,
                        "is_billable": slip.billable,
                        "is_travel": False,
                        "status": status,
                        "rate": rate,
                        "amount": slip.value if slip.value is not None else amount_for_minutes(minutes, rate),
                        "rate_source": "TIMESLIPS",
                        "guideline_flags": [],
                        "override_reason": HOLD_NOTE if held else None,
                        "source": "IMPORT",
                        "released_at": self.now,
                        "released_by": self.user_id,
                        "created_by": self.user_id,
                        "legacy_source": SOURCE,
                        "legacy_id": slip.slip_id,
                    }
                )
                self._map("time_entries", new_id, "slips.csv", row, slip.slip_id)
            else:
                quantity = slip.quantity if slip.quantity is not None else Decimal("1.00")
                code = activity.utbms_activity_code if activity else ""
                expenses.append(
                    {
                        "expense_id": new_id,
                        "firm_id": self.firm_id,
                        "matter_id": matter_id,
                        "incurred_by": self._user(slip.timekeeper) if slip.timekeeper else None,
                        "expense_date": slip.date,
                        "description": description,
                        "quantity": quantity,
                        "unit_cost": slip.unit_price,
                        "amount": slip.value
                        if slip.value is not None
                        else line_amount(quantity, slip.unit_price or ZERO),
                        "expense_code": code if code.upper().startswith("E") else None,
                        "kind": "HARD",
                        "is_billable": slip.billable,
                        "status": status,
                        "created_by": self.user_id,
                        "legacy_source": SOURCE,
                        "legacy_id": slip.slip_id,
                    }
                )
                self._map("expenses", new_id, "slips.csv", row, slip.slip_id)
        self._insert("time_entries", entries)
        self._insert("expenses", expenses)

    def invoices(self) -> None:
        invoices: list[Row] = []
        lines: list[Row] = []
        finals: list[Row] = []
        for index, inv in enumerate(self.staged.invoices):
            if inv.matter not in self.matter_ids:
                raise ValueError(f"Matter {inv.matter} of invoice {inv.number} is not in the staged import")
            invoice_id = uuid7()
            self.invoice_ids[inv.number] = invoice_id
            client = self.matter_clients[inv.matter]
            invoices.append(
                {
                    "invoice_id": invoice_id,
                    "firm_id": self.firm_id,
                    "invoice_number": inv.number,
                    "matter_id": self.matter_ids[inv.matter],
                    "bill_to_client_id": self.client_ids[client],
                    "split_percent": Decimal("100"),
                    "invoice_date": inv.invoice_date,
                    "due_date": inv.invoice_date + timedelta(days=self.client_terms[client]),
                    "status": "DRAFT",
                    "fees_total": inv.fees,
                    "expenses_total": inv.costs,
                    "adjustments_total": inv.adjustments,
                    "total": inv.total,
                    "layout": "STANDARD_DETAIL",
                    "ledes_format": "NONE",
                    "legacy_source": SOURCE,
                    "legacy_id": inv.number,
                }
            )
            self._map("invoices", invoice_id, "invoices.csv", index + 2, inv.number)
            parts = [
                ("TIME", "Professional services (imported from Timeslips)", inv.fees),
                ("EXPENSE", "Costs (imported from Timeslips)", inv.costs),
            ]
            if inv.adjustments != 0:
                parts.append(("ADJUSTMENT", "Adjustments (imported from Timeslips)", inv.adjustments))
            for order, (source, description, amount) in enumerate(parts, start=1):
                line_id = uuid7()
                lines.append(
                    {
                        "invoice_line_id": line_id,
                        "firm_id": self.firm_id,
                        "invoice_id": invoice_id,
                        "source": source,
                        "line_date": inv.invoice_date,
                        "description": description,
                        "quantity": Decimal("1.00"),
                        "amount": amount,
                        "sort_order": order,
                    }
                )
                self._map("invoice_lines", line_id, "invoices.csv", index + 2, inv.number)
            void = inv.status.lower() == "void"
            finals.append(
                {
                    "b_invoice_id": invoice_id,
                    "b_status": "VOID" if void else "ISSUED",
                    "b_issued_at": self._start_of_day(inv.invoice_date),
                    "b_issued_by": self.user_id,
                    "b_void_at": self.now if void else None,
                    "b_void_reason": "Void in Timeslips" if void else None,
                }
            )
        self._insert("invoices", invoices)
        self._insert("invoice_lines", lines)
        if finals:
            # The invoice guard refuses lines on a non-draft invoice, so the final status comes last.
            table = metadata.tables["invoices"]
            self.session.execute(
                update(table)
                .where(table.c.invoice_id == bindparam("b_invoice_id"))
                .values(
                    status=bindparam("b_status"),
                    issued_at=bindparam("b_issued_at"),
                    issued_by=bindparam("b_issued_by"),
                    void_at=bindparam("b_void_at"),
                    void_reason=bindparam("b_void_reason"),
                ),
                finals,
            )

    def _method(self, txn: StagedTrustTransaction) -> str | None:
        method = _METHODS.get(txn.method.strip().lower())
        if method is None and txn.kind.lower() == "applied to invoice":
            return "INTERNAL"
        return method

    def trust_and_payments(self) -> None:
        trust_account = self.settings.trust_bank_account_id
        rows: list[Row] = []
        planned: list[tuple[_Posting, uuid.UUID, bool]] = []
        payments: list[Row] = []
        applications: list[Row] = []
        balances: dict[str, tuple[Decimal, datetime, int]] = {}
        per_day: dict[tuple[str, date], int] = {}

        for posting in self.postings:
            txn = posting.txn
            if txn.matter not in self.matter_ids:
                raise ValueError(f"Matter {txn.matter} of trust row {txn.transaction_id} is not staged")
            matter_id = self.matter_ids[txn.matter]
            client_id = self.client_ids[self.matter_clients[txn.matter]]
            count = per_day.get((txn.matter, txn.txn_date), 0)
            per_day[(txn.matter, txn.txn_date)] = count + 1
            # Created at 11:00 local plus a second per row, so the (matter, created_at) order is the
            # posting order.
            posted = datetime.combine(txn.txn_date, time(11, 0), tzinfo=self.tz)
            created_at = posted + timedelta(seconds=count)
            deposit = txn.kind.lower() == "deposit"
            cleared_at = self._start_of_day(txn.txn_date + timedelta(days=1)) if deposit else None
            rows.append(
                {
                    "matter_id": str(matter_id),
                    "entry_type": _ENTRY_TYPES[txn.kind.lower()],
                    "amount": str(posting.amount),
                    "transaction_date": txn.txn_date.isoformat(),
                    "payment_method": self._method(txn),
                    "reference_number": _none(txn.reference),
                    "payor_payee": _none(txn.party),
                    "memo": txn.memo or f"Imported from Timeslips trust transaction {txn.transaction_id}",
                    "cleared_at": cleared_at.isoformat() if cleared_at else None,
                    "created_at": created_at.isoformat(),
                }
            )
            planned.append((posting, client_id, deposit))
            first_row = balances[txn.matter][2] if txn.matter in balances else posting.row
            balances[txn.matter] = (posting.running, created_at, first_row)

        entry_ids: list[uuid.UUID] = []
        if rows:
            entry_ids = [
                uuid.UUID(str(value))
                for value in self.session.execute(
                    text("SELECT * FROM aegis_trust_import_history(:bank, CAST(:rows AS jsonb))"),
                    {"bank": trust_account, "rows": json.dumps(rows)},
                ).scalars()
            ]
            if len(entry_ids) != len(rows):
                raise ValueError("The trust posting function returned the wrong number of entries")
        self.result.counts["trust_ledger_entries"] += len(entry_ids)
        clearance_ids: dict[uuid.UUID, uuid.UUID] = {}
        if entry_ids:
            clearance_ids = {
                uuid.UUID(str(entry)): uuid.UUID(str(clearance))
                for entry, clearance in self.session.execute(
                    text(
                        "SELECT entry_id, clearance_id FROM trust_deposit_clearances "
                        "WHERE firm_id = :firm AND entry_id = ANY(CAST(:ids AS uuid[]))"
                    ),
                    {"firm": self.firm_id, "ids": [str(e) for e in entry_ids]},
                ).tuples()
            }
        self.result.counts["trust_deposit_clearances"] += len(clearance_ids)

        for (posting, client_id, deposit), entry_id in zip(planned, entry_ids, strict=True):
            txn = posting.txn
            self._map("trust_ledger_entries", entry_id, "trust.csv", posting.row, txn.transaction_id)
            if deposit and entry_id in clearance_ids:
                self._map(
                    "trust_deposit_clearances",
                    clearance_ids[entry_id],
                    "trust.csv",
                    posting.row,
                    txn.transaction_id,
                )
            if txn.kind.lower() == "applied to invoice":
                number = txn.invoice_number or ""
                if number not in self.invoice_ids:
                    raise ValueError(f"Invoice {number} of trust row {txn.transaction_id} is not staged")
                payment_id = uuid7()
                memo = f"Imported from Timeslips trust transaction {txn.transaction_id}"
                payments.append(
                    self._payment_row(
                        payment_id, client_id, txn.txn_date, "TRUST", None, -posting.amount, trust_account,
                        entry_id, memo, f"trust:{txn.transaction_id}",
                    )
                )
                self._map("payments", payment_id, "trust.csv", posting.row, txn.transaction_id)
                application_id = uuid7()
                applications.append(
                    self._application_row(
                        application_id, payment_id, self.invoice_ids[number], -posting.amount, txn.txn_date
                    )
                )
                self._map(
                    "payment_applications", application_id, "trust.csv", posting.row, txn.transaction_id
                )

        trust_payments = len(payments)

        groups: dict[str, list[int]] = {}
        for index, pay in enumerate(self.staged.payments):
            if pay.method.lower() != "trust":
                groups.setdefault(pay.payment_id, []).append(index)
        for payment_key, indexes in groups.items():
            pay = self.staged.payments[indexes[0]]
            if pay.client not in self.client_ids:
                raise ValueError(f"Client {pay.client} of payment {payment_key} is not in the staged import")
            payment_id = uuid7()
            payments.append(
                self._payment_row(
                    payment_id,
                    self.client_ids[pay.client],
                    pay.payment_date,
                    _METHODS[pay.method.lower()],
                    _none(pay.reference),
                    pay.amount,
                    self.settings.operating_bank_account_id,
                    None,
                    f"Imported from Timeslips payment {payment_key}",
                    payment_key,
                )
            )
            self._map("payments", payment_id, "payments.csv", indexes[0] + 2, payment_key)
            for index in indexes:
                applied = self.staged.payments[index]
                if applied.invoice_number is None or applied.amount_applied is None:
                    continue
                if applied.invoice_number not in self.invoice_ids:
                    raise ValueError(
                        f"Invoice {applied.invoice_number} of payment {payment_key} is not staged"
                    )
                application_id = uuid7()
                applications.append(
                    self._application_row(
                        application_id,
                        payment_id,
                        self.invoice_ids[applied.invoice_number],
                        applied.amount_applied,
                        applied.payment_date,
                    )
                )
                self._map("payment_applications", application_id, "payments.csv", index + 2, payment_key)
        self._insert("payments", payments)
        self._insert("payment_applications", applications)
        self.result.counts["trust_payments"] = trust_payments

        self.result.counts["matter_trust_balances"] += len(balances)
        for nickname, (_, _, first_row) in balances.items():
            self._map("matter_trust_balances", self.matter_ids[nickname], "trust.csv", first_row, nickname)

    def _payment_row(
        self,
        payment_id: uuid.UUID,
        client_id: uuid.UUID,
        received_on: date,
        method: str,
        reference: str | None,
        amount: Decimal,
        bank_account_id: uuid.UUID | None,
        trust_entry_id: uuid.UUID | None,
        memo: str,
        legacy_id: str,
    ) -> Row:
        return {
            "payment_id": payment_id,
            "firm_id": self.firm_id,
            "client_id": client_id,
            "received_on": received_on,
            "method": method,
            "reference_number": reference,
            "amount": amount,
            "bank_account_id": bank_account_id,
            "trust_entry_id": trust_entry_id,
            "status": "RECEIVED",
            "memo": memo,
            "legacy_source": SOURCE,
            "legacy_id": legacy_id,
            "created_by": self.user_id,
        }

    def _application_row(
        self,
        application_id: uuid.UUID,
        payment_id: uuid.UUID,
        invoice_id: uuid.UUID,
        amount: Decimal,
        day: date,
    ) -> Row:
        return {
            "application_id": application_id,
            "firm_id": self.firm_id,
            "payment_id": payment_id,
            "invoice_id": invoice_id,
            "amount": amount,
            "applied_on": day,
            "reverses_application_id": None,
            "created_by": self.user_id,
        }

    def lock_months(self) -> None:
        """Lock every month from the earliest imported date through the cutover month (rule 2).

        This is a direct write, not ``aegis.periods.lock_period``, which also demands signed-off trust
        reconciliations; imported history has none.
        """
        cutover = self.settings.cutover
        months = _months(_lock_start(self.staged, cutover), cutover)
        existing: dict[date, uuid.UUID] = {}
        found = self.session.execute(
            text(
                "SELECT period_start, period_id FROM accounting_periods "
                "WHERE firm_id = :f AND period_start BETWEEN :a AND :b"
            ),
            {"f": self.firm_id, "a": months[0], "b": months[-1]},
        ).tuples().all()
        for start, period_id in found:
            existing[start] = period_id

        created: list[Row] = []
        locked: list[Row] = []
        for first in months:
            if first in existing:
                locked.append({"p": existing[first], "at": self.now, "u": self.user_id})
                continue
            period_id = uuid7()
            created.append(
                {
                    "period_id": period_id,
                    "firm_id": self.firm_id,
                    "period_start": first,
                    "period_end": _month_end(first),
                    "locked_at": self.now,
                    "locked_by": self.user_id,
                }
            )
            self._map("accounting_periods", period_id, "", 0, "")
        if locked:
            self.session.execute(
                text("UPDATE accounting_periods SET locked_at = :at, locked_by = :u WHERE period_id = :p"),
                locked,
            )
        self._insert("accounting_periods", created)
        self.result.locked_months = months


def _existing_legacy_ids(session: Session, firm_id: uuid.UUID, table: str) -> set[str]:
    rows = session.execute(
        text(
            f"SELECT legacy_id FROM {table} "
            "WHERE firm_id = :f AND legacy_source = :s AND legacy_id IS NOT NULL"
        ),
        {"f": firm_id, "s": SOURCE},
    ).scalars().all()
    return {str(r) for r in rows}


def _duplicate_issue(file: str, label: str, keys: set[str]) -> WriteIssue:
    example = sorted(keys)[0]
    return WriteIssue(
        file,
        0,
        "",
        "error",
        "DUPLICATE_KEY",
        f"{len(keys)} {label} already exist in this firm with the same Timeslips key (for example "
        f"{example}). A Timeslips export can be imported only once; remove the earlier import first.",
    )


def _database_problems(
    session: Session, firm_id: uuid.UUID, staged: StagedImport, cutover: date
) -> list[WriteIssue]:
    problems: list[WriteIssue] = []
    time_ids = {s.slip_id for s in staged.slips if s.kind.lower() == "time"}
    expense_ids = {s.slip_id for s in staged.slips if s.kind.lower() != "time"}
    checks: tuple[tuple[str, str, str, set[str]], ...] = (
        ("users", "timekeepers.csv", "timekeepers", {t.nickname for t in staged.timekeepers}),
        ("clients", "clients.csv", "clients", {c.nickname for c in staged.clients}),
        ("matters", "matters.csv", "matters", {m.nickname for m in staged.matters}),
        ("time_entries", "slips.csv", "time slips", time_ids),
        ("expenses", "slips.csv", "expense slips", expense_ids),
    )
    for table, file, label, keys in checks:
        clash = keys & _existing_legacy_ids(session, firm_id, table)
        if clash:
            problems.append(_duplicate_issue(file, label, clash))
    numbers = session.execute(
        text("SELECT invoice_number FROM invoices WHERE firm_id = :f AND invoice_number IS NOT NULL"),
        {"f": firm_id},
    ).scalars().all()
    clash = {i.number for i in staged.invoices} & {str(n) for n in numbers}
    if clash:
        problems.append(_duplicate_issue("invoices.csv", "invoice numbers", clash))

    first = _lock_start(staged, cutover)
    months = _months(first, cutover)
    locked = session.execute(
        text(
            "SELECT period_start FROM accounting_periods WHERE firm_id = :f AND locked_at IS NOT NULL "
            "AND period_start <= :last AND period_end >= :first ORDER BY period_start"
        ),
        {"f": firm_id, "first": months[0], "last": _month_end(months[-1])},
    ).scalars().all()
    for start in locked:
        problems.append(
            WriteIssue(
                "",
                0,
                "",
                "error",
                "PERIOD_ALREADY_LOCKED",
                f"The month starting {start} is already locked, so history dated in it cannot be imported.",
            )
        )
    return problems


def write_import(
    session: Session,
    firm_id: uuid.UUID,
    user_id: uuid.UUID,
    staged: StagedImport,
    settings: ImportSettings,
    import_id: uuid.UUID | str,
) -> WriteResult:
    """Write a staged Timeslips export into the firm's tables and lock the months up to the cutover.

    Does not commit or roll back. Raises ``ImportRefused`` (a ``ValueError``) before writing anything
    when the staged import has errors or cannot be written; the result holds warnings only.
    """
    staged_errors = [i for i in staged.issues if i.severity == "error"]
    if staged_errors:
        raise ImportRefused(
            [WriteIssue(i.file, i.row, i.column, "error", "STAGED_ERROR", i.message) for i in staged_errors]
        )

    problems: list[WriteIssue] = []
    cutover = settings.cutover
    if cutover != _month_end(cutover):
        problems.append(
            WriteIssue(
                "", 0, "", "error", "CUTOVER_NOT_MONTH_END",
                f"The cutover date {cutover} is not the last day of a month. Choose a month end.",
            )
        )
    if staged.trust_transactions and settings.trust_bank_account_id is None:
        problems.append(
            WriteIssue(
                "trust.csv", 0, "", "error", "TRUST_ACCOUNT_REQUIRED",
                "trust.csv has rows, so a trust bank account must be chosen for the import.",
            )
        )
    if settings.operating_bank_account_id is None and any(
        p.method.lower() != "trust" for p in staged.payments
    ):
        problems.append(
            WriteIssue(
                "payments.csv", 0, "", "error", "OPERATING_ACCOUNT_REQUIRED",
                "payments.csv has payments, so an operating bank account must be chosen for the import.",
            )
        )
    postings, trust_issues = _plan_trust(staged)
    problems += trust_issues

    session.execute(
        text("SELECT set_config('app.reason', :r, true), set_config('app.user_id', :u, true)"),
        {"r": f"Timeslips import {import_id}", "u": str(user_id)},
    )
    zone = session.execute(text("SELECT timezone FROM firms WHERE firm_id = :f"), {"f": firm_id}).scalar_one()
    if not problems:
        problems += _database_problems(session, firm_id, staged, cutover)
    if problems:
        raise ImportRefused(problems)

    return _Writer(session, firm_id, user_id, staged, settings, postings, ZoneInfo(str(zone))).run()
