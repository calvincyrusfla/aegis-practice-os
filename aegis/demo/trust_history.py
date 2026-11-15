"""Demo trust history: deposits, applications, disbursements and refunds (docs/demo-edition.md 7.5, 8).

Evergreen retainers are drawn down by their run invoices (trust payments), hybrid matters hold a
security retainer, estates receive sale proceeds and pay creditors, the three closed matters end at
0.00 and the showcases S2, S3, S5 and the S10 settlement deposit are built to the exact numbers.
Rows are inserted directly as the owner, so each matter's running balance is computed here.
"""

from __future__ import annotations

import heapq
import itertools
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection

from aegis.demo.billing_history import BillingHistoryData
from aegis.demo.billing_setup_data import BillingSetupData
from aegis.demo.clients import CIVIL, COMMERCIAL, EMPLOYMENT, ESTATE, INJURY, ClientsData
from aegis.demo.dates import DemoCalendar, is_work_day, local_instant
from aegis.demo.ids import deterministic_uuid7, module_rng
from aegis.demo.names import FIRM_NAME
from aegis.demo.people import PeopleData
from aegis.models import metadata

Row = dict[str, Any]

BOOKKEEPER_INITIALS = "VL"
REQUESTER_INITIALS = "LF"
DECIDER_INITIALS = ("RH", "EV", "TW")
SEPARATE_INTEREST = "SEPARATE_INTEREST"
APPLY_DELAY_DAYS = 12
MINIMUM_BALANCE = Decimal("5000.00")
S2_TARGETS = (
    (CIVIL, Decimal("1850.00")),
    (EMPLOYMENT, Decimal("3200.00")),
    (COMMERCIAL, Decimal("640.00")),
)
S3_DEPOSIT = Decimal("7500.00")
S5_BALANCE = Decimal("48250.00")
S5_REQUEST = Decimal("12000.00")
S10_DEPOSIT = Decimal("150000.00")
S10_PAYOR = "Cormorant Casualty Insurance Co."
TITLE_COMPANY = "Bayview Title Co."
CREDITORS = (
    "Harbor County Tax Collector",
    "Bayview Medical Center",
    "Northgate Funeral Home",
    "Larkspur Utilities",
    "Mariner Credit Union",
)
BENEFICIARIES = (
    "Anneliese Brandvold",
    "Tobias Wrenfield",
    "Marguerite Okonjo",
    "Corwin Haldane",
    "Imogen Tarrant",
)
WRITE_ORDER = (
    "trust_ledger_entries",
    "trust_deposit_clearances",
    "trust_disbursement_requests",
    "matter_trust_balances",
    "payments",
    "payment_applications",
)
_ZERO = Decimal("0.00")
_DEPOSIT, _CLEAR, _APPLY = 0, 1, 2


@dataclass(frozen=True)
class TrustHistoryData:
    trust_ledger_entries: list[Row] = field(default_factory=list)
    trust_deposit_clearances: list[Row] = field(default_factory=list)
    matter_trust_balances: list[Row] = field(default_factory=list)
    trust_disbursement_requests: list[Row] = field(default_factory=list)
    payments: list[Row] = field(default_factory=list)  # method TRUST
    payment_applications: list[Row] = field(default_factory=list)
    trust_paid: dict[uuid.UUID, Decimal] = field(default_factory=dict)  # invoice_id -> paid from trust


def _add_work_days(day: date, count: int) -> date:
    current = day
    while count > 0:
        current += timedelta(days=1)
        if is_work_day(current):
            count -= 1
    return current


def _dollars(rng: random.Random, low: int, high: int, step: int = 500) -> Decimal:
    return Decimal(rng.randrange(low, high + 1, step)).quantize(Decimal("0.01"))


def _reference(rng: random.Random, method: str) -> str:
    if method == "CHECK":
        return f"CHK {rng.randint(10000, 99999)}"
    if method == "ACH":
        return f"ACH {rng.randint(1000, 9999)}"
    return f"WIRE {rng.randint(100000, 999999)}"


class _Book:
    """The rows written so far and each matter's running state."""

    def __init__(self, seed: int, people: PeopleData, clients: ClientsData) -> None:
        self.id_rng = module_rng(seed, "trust_history.ids")
        self.ticks = itertools.count()
        self.firm_id = people.firm_id
        self.bookkeeper_id = people.user_ids[BOOKKEEPER_INITIALS]
        self.partner_ids = [people.user_ids[i] for i in DECIDER_INITIALS]
        self.threshold: Decimal = people.firm["disbursement_approval_threshold"]
        self.client_rows = {c["client_id"]: c for c in clients.clients}
        self.entries: list[Row] = []
        self.clearances: list[Row] = []
        self.requests: list[Row] = []
        self.payments: list[Row] = []
        self.applications: list[Row] = []
        self.trust_paid: dict[uuid.UUID, Decimal] = {}
        self.balance: dict[uuid.UUID, Decimal] = {}
        self.cleared: dict[uuid.UUID, Decimal] = {}
        self.pending: dict[uuid.UUID, Decimal] = {}
        self.bank: dict[uuid.UUID, uuid.UUID] = {}
        self.last_day: dict[uuid.UUID, date] = {}
        self.updated: dict[uuid.UUID, datetime] = {}
        self.per_day: dict[tuple[uuid.UUID, date], int] = {}

    def new_id(self, instant: datetime) -> uuid.UUID:
        return deterministic_uuid7(instant + timedelta(milliseconds=next(self.ticks)), self.id_rng)

    def client_name(self, matter: Row) -> str:
        row = self.client_rows[matter["client_id"]]
        return str(row["display_name"] or row["legal_name"])

    def _clearance(self, entry: Row, at: datetime) -> None:
        self.clearances.append(
            {
                "clearance_id": self.new_id(at),
                "firm_id": self.firm_id,
                "entry_id": entry["entry_id"],
                "cleared_at": at,
                "cleared_by": self.bookkeeper_id,
                "created_at": at,
            }
        )
        matter_id = entry["matter_id"]
        self.cleared[matter_id] = self.cleared.get(matter_id, _ZERO) + entry["amount"]

    def clear(self, entry: Row, day: date) -> None:
        self._clearance(entry, local_instant(day, 9, 0))

    def post(
        self,
        matter: Row,
        bank_id: uuid.UUID,
        entry_type: str,
        amount: Decimal,
        day: date,
        *,
        method: str | None,
        reference: str | None,
        party: str,
        memo: str,
        user_id: uuid.UUID,
        cleared: bool = False,
    ) -> Row:
        matter_id = matter["matter_id"]
        running = self.balance.get(matter_id, _ZERO) + amount
        if running < 0:
            raise ValueError(f"Trust history would overdraw matter {matter['matter_number']}")
        count = self.per_day.get((matter_id, day), 0)
        self.per_day[(matter_id, day)] = count + 1
        created_at = local_instant(day, 11, 0) + timedelta(seconds=count)
        is_cleared = cleared and amount > 0
        row: Row = {
            "entry_id": self.new_id(created_at),
            "firm_id": self.firm_id,
            "matter_id": matter_id,
            "client_id": matter["client_id"],
            "bank_account_id": bank_id,
            "entry_type": entry_type,
            "amount": amount,
            "running_balance": running,
            "transaction_date": day,
            "cleared_at": created_at if is_cleared else None,
            "payment_method": method,
            "reference_number": reference,
            "payor_payee": party,
            "memo": memo,
            "reverses_entry_id": None,
            "created_by": user_id,
            "created_at": created_at,
        }
        self.entries.append(row)
        self.balance[matter_id] = running
        self.bank[matter_id] = bank_id
        self.last_day[matter_id] = max(day, self.last_day.get(matter_id, day))
        self.updated[matter_id] = created_at
        if amount < 0:
            cleared_now = self.cleared.get(matter_id, _ZERO) + amount
            if cleared_now < 0:
                raise ValueError(f"Trust history pays uncleared money on {matter['matter_number']}")
            self.cleared[matter_id] = cleared_now
        elif is_cleared:
            self._clearance(row, created_at)
        return row

    def payout(
        self,
        matter: Row,
        bank_id: uuid.UUID,
        entry_type: str,
        amount: Decimal,
        day: date,
        payee: str,
        memo: str,
        rng: random.Random,
    ) -> Row:
        """A check out of trust with its APPROVED request (a second partner decides large ones)."""
        requester = matter["responsible_attorney_id"]
        decider = None
        if amount >= self.threshold:
            decider = next(p for p in self.partner_ids if p != requester)
        reference = _reference(rng, "CHECK")
        entry = self.post(
            matter,
            bank_id,
            entry_type,
            -amount,
            day,
            method="CHECK",
            reference=reference,
            party=payee,
            memo=memo,
            user_id=decider or requester,
        )
        decided_at: datetime = entry["created_at"]
        self.requests.append(
            {
                "request_id": self.new_id(decided_at),
                "firm_id": self.firm_id,
                "matter_id": matter["matter_id"],
                "bank_account_id": bank_id,
                "amount": amount,
                "entry_type": entry_type,
                "payee": payee,
                "memo": memo,
                "reference_number": reference,
                "requested_by": requester,
                "requested_at": decided_at - timedelta(hours=1),
                "status": "APPROVED",
                "decided_by": decider,
                "decided_at": decided_at,
                "decision_note": "Approved by a second partner."
                if decider
                else "Below the approval threshold; posted at once.",
                "posted_entry_id": entry["entry_id"],
            }
        )
        return entry

    def deposit(
        self,
        matter: Row,
        bank_id: uuid.UUID,
        amount: Decimal,
        day: date,
        method: str,
        rng: random.Random,
        payor: str,
        memo: str,
    ) -> Row:
        return self.post(
            matter,
            bank_id,
            "DEPOSIT",
            amount,
            day,
            method=method,
            reference=_reference(rng, method),
            party=payor,
            memo=memo,
            user_id=self.bookkeeper_id,
            cleared=method == "WIRE",
        )

    def apply_invoice(
        self, matter: Row, bank_id: uuid.UUID, invoice: Row, amount: Decimal, day: date
    ) -> None:
        number = invoice["invoice_number"]
        entry = self.post(
            matter,
            bank_id,
            "INVOICE_APPLICATION",
            -amount,
            day,
            method="INTERNAL",
            reference=number,
            party=FIRM_NAME,
            memo=f"Applied to invoice {number}",
            user_id=self.bookkeeper_id,
        )
        at: datetime = entry["created_at"]
        payment_id = self.new_id(at)
        self.payments.append(
            {
                "payment_id": payment_id,
                "firm_id": self.firm_id,
                "client_id": invoice["bill_to_client_id"],
                "received_on": day,
                "method": "TRUST",
                "reference_number": number,
                "amount": amount,
                "bank_account_id": bank_id,
                "trust_entry_id": entry["entry_id"],
                "status": "RECEIVED",
                "returned_on": None,
                "return_reason": None,
                "memo": None,
                "created_by": self.bookkeeper_id,
                "created_at": at,
                "updated_at": at,
            }
        )
        self.applications.append(
            {
                "application_id": self.new_id(at),
                "firm_id": self.firm_id,
                "payment_id": payment_id,
                "invoice_id": invoice["invoice_id"],
                "amount": amount,
                "applied_on": day,
                "reverses_application_id": None,
                "created_by": self.bookkeeper_id,
                "created_at": at,
            }
        )
        self.trust_paid[invoice["invoice_id"]] = amount


def _deposit_and_clear(
    book: _Book,
    calendar: DemoCalendar,
    rng: random.Random,
    matter: Row,
    bank_id: uuid.UUID,
    amount: Decimal,
    day: date,
    method: str,
    payor: str,
    memo: str,
) -> Row:
    entry = book.deposit(matter, bank_id, amount, day, method, rng, payor, memo)
    if method != "WIRE":
        clear_day = _add_work_days(day, 3 if method == "CHECK" else 1)
        if clear_day <= calendar.anchor:
            book.clear(entry, clear_day)
    return entry


def _run_evergreen(
    book: _Book,
    calendar: DemoCalendar,
    rng: random.Random,
    matter: Row,
    bank_id: uuid.UUID,
    invoices: list[Row],
    no_replenish_from: date | None,
) -> date:
    """Opening deposit, payment of each run invoice from trust and replenishments. Returns first day."""
    matter_id = matter["matter_id"]
    horizon = calendar.offset(-2)
    client_name = book.client_name(matter)
    first_day: date = max(matter["opened_date"], calendar.H)
    heap: list[tuple[date, int, int, str, Any]] = []
    seq = itertools.count()

    def push(day: date, priority: int, kind: str, payload: Any) -> None:
        heapq.heappush(heap, (day, priority, next(seq), kind, payload))

    push(first_day, _DEPOSIT, "deposit", (_dollars(rng, 10000, 25000), "CHECK", "Initial retainer deposit"))
    for invoice in invoices:
        push(invoice["invoice_date"] + timedelta(days=APPLY_DELAY_DAYS), _APPLY, "apply", invoice)

    replenishing = False
    while heap:
        day, _, _, kind, payload = heapq.heappop(heap)
        if day > horizon:
            continue
        if kind == "deposit":
            amount, method, memo = payload
            entry = book.deposit(matter, bank_id, amount, day, method, rng, client_name, memo)
            replenishing = False
            if method != "WIRE":
                push(_add_work_days(day, 3 if method == "CHECK" else 1), _CLEAR, "clear", entry)
        elif kind == "clear":
            book.clear(payload, day)
        else:
            amount = min(payload["total"], book.cleared.get(matter_id, _ZERO))
            if amount <= 0:
                continue
            book.apply_invoice(matter, bank_id, payload, amount, day)
            if (
                book.balance[matter_id] < MINIMUM_BALANCE
                and not replenishing
                and (no_replenish_from is None or day < no_replenish_from)
            ):
                replenishing = True
                target = _dollars(rng, 10000, 20000)
                push(
                    day + timedelta(days=rng.randint(5, 15)),
                    _DEPOSIT,
                    "deposit",
                    (
                        target - book.balance[matter_id],
                        rng.choice(("CHECK", "ACH")),
                        "Retainer replenishment",
                    ),
                )
    return first_day


def _estate_payouts(
    book: _Book,
    calendar: DemoCalendar,
    rng: random.Random,
    matter: Row,
    bank_id: uuid.UUID,
    separate: bool,
) -> None:
    horizon = calendar.offset(-2)
    count = rng.randint(3, 5)
    amounts = [_dollars(rng, 1000, 25000, 250) for _ in range(count)]
    if separate:
        amounts = [max(a, Decimal("2000.00")) for a in amounts]
        deposit_amount = S5_BALANCE + sum(amounts, _ZERO)
    else:
        deposit_amount = _dollars(rng, 40000, 250000)
        while sum(amounts, _ZERO) > deposit_amount * Decimal("0.7") and len(amounts) > 1:
            amounts.pop()
    opened = max(matter["opened_date"], calendar.H)
    day = max(min(opened + timedelta(days=rng.randint(7, 21)), calendar.offset(-10)), opened)
    book.deposit(
        matter,
        bank_id,
        deposit_amount,
        day,
        "WIRE",
        rng,
        TITLE_COMPANY,
        f"Proceeds of the sale of the house, {matter['matter_number']}",
    )
    day += timedelta(days=5)
    for position, amount in enumerate(amounts):
        day = min(day + timedelta(days=rng.randint(7, 40)), horizon)
        if position % 2 == 0:
            payee, memo = rng.choice(CREDITORS), "Payment of an estate creditor claim"
        else:
            payee, memo = rng.choice(BENEFICIARIES), "Distribution to a beneficiary"
        book.payout(matter, bank_id, "DISBURSEMENT", amount, day, payee, memo, rng)


def _last_work_day(month_last: date, skip: int = 0) -> date:
    """The last work day of a month, or the one ``skip`` work days before it."""
    current = month_last
    while True:
        if is_work_day(current):
            if skip == 0:
                return current
            skip -= 1
        current -= timedelta(days=1)


def _in_transit(
    book: _Book,
    calendar: DemoCalendar,
    rng: random.Random,
    candidates: list[Row],
    bank_id: uuid.UUID,
) -> None:
    """A check out and a check deposit still in transit at the end of M1 on an IOLTA estate matter."""
    month_last = calendar.M0 - timedelta(days=1)
    check_day = _last_work_day(month_last, 1)
    deposit_day = _last_work_day(month_last)
    for matter in candidates:
        matter_id = matter["matter_id"]
        rows = [e for e in book.entries if e["matter_id"] == matter_id]
        if not rows or min(e["transaction_date"] for e in rows) >= check_day:
            continue
        payee = rng.choice(CREDITORS)
        book.payout(
            matter,
            bank_id,
            "DISBURSEMENT",
            _dollars(rng, 2000, 6000),
            check_day,
            payee,
            "Payment of an estate creditor claim",
            rng,
        )
        entry = book.deposit(
            matter,
            bank_id,
            _dollars(rng, 3000, 8000),
            deposit_day,
            "CHECK",
            rng,
            TITLE_COMPANY,
            f"Sale proceeds held by the title company, {matter['matter_number']}",
        )
        clear_day = _add_work_days(deposit_day, 3)
        if clear_day <= calendar.anchor:
            book.clear(entry, clear_day)
        # Later entries of the matter may predate these two: restore date order and running balances.
        positions = [i for i, e in enumerate(book.entries) if e["matter_id"] == matter_id]
        ordered = sorted((book.entries[i] for i in positions), key=lambda e: e["created_at"])
        running = _ZERO
        for position, row in zip(positions, ordered, strict=True):
            running += row["amount"]
            if running < 0:
                raise ValueError(f"Trust history would overdraw matter {matter['matter_number']}")
            row["running_balance"] = running
            book.entries[position] = row
        book.updated[matter_id] = ordered[-1]["created_at"]
        book.last_day[matter_id] = max(e["transaction_date"] for e in ordered)
        return
    raise ValueError("No IOLTA estate matter can carry the in-transit items")


def build_trust_history(
    seed: int,
    calendar: DemoCalendar,
    people: PeopleData,
    clients: ClientsData,
    billing_setup: BillingSetupData,
    history: BillingHistoryData,
) -> TrustHistoryData:
    """All trust rows and the trust payments of invoices. Deterministic for a seed and anchor."""
    rng = module_rng(seed, "trust_history")
    book = _Book(seed, people, clients)
    horizon = calendar.offset(-2)
    iolta_id = next(
        b["bank_account_id"]
        for b in people.bank_accounts
        if b["kind"] == "TRUST" and b["trust_type"] == "IOLTA"
    )
    separate_id = next(
        b["bank_account_id"]
        for b in people.bank_accounts
        if b["kind"] == "TRUST" and b["trust_type"] == SEPARATE_INTEREST
    )

    matters = sorted(clients.matters, key=lambda m: m["matter_number"])
    consent = {
        t["matter_id"] for t in billing_setup.matter_billing_terms if t["trust_apply_consent"] == "YES"
    }
    run_invoices: dict[uuid.UUID, list[Row]] = {}
    for invoice in sorted(
        history.invoices, key=lambda i: (i["invoice_date"], i["invoice_number"], str(i["invoice_id"]))
    ):
        if invoice["bill_run_id"] is not None and invoice["total"] > 0:
            run_invoices.setdefault(invoice["matter_id"], []).append(invoice)

    # Evergreen retainers (S2 and S3 on three of them).
    evergreen = [m for m in matters if m["matter_id"] in consent]
    s2: dict[uuid.UUID, Decimal] = {}
    s3_matter: uuid.UUID | None = None
    for area, target in S2_TARGETS:
        chosen = next(m for m in evergreen if m["practice_area"] == area)
        s2[chosen["matter_id"]] = target
        if area == CIVIL:
            s3_matter = chosen["matter_id"]
    for matter in evergreen:
        matter_id = matter["matter_id"]
        first_day = _run_evergreen(
            book,
            calendar,
            rng,
            matter,
            iolta_id,
            run_invoices.get(matter_id, []),
            calendar.M2 if matter_id in s2 else None,
        )
        if matter_id in s2:
            diff = s2[matter_id] - book.cleared.get(matter_id, _ZERO)
            day = book.last_day.get(matter_id, first_day)
            if diff > 0:
                book.deposit(
                    matter,
                    iolta_id,
                    diff,
                    day,
                    "WIRE",
                    rng,
                    book.client_name(matter),
                    "Retainer replenishment",
                )
            elif diff < 0:
                book.payout(
                    matter,
                    iolta_id,
                    "REFUND",
                    -diff,
                    day,
                    book.client_name(matter),
                    "Unused retainer returned to the client",
                    rng,
                )
        if matter_id == s3_matter:
            book.deposit(
                matter,
                iolta_id,
                S3_DEPOSIT,
                calendar.offset(-1),
                "CHECK",
                rng,
                book.client_name(matter),
                "Retainer replenishment (check not yet cleared)",
            )

    # Hybrid retainers: a security retainer held at opening.
    for matter in matters:
        if matter["billing_arrangement"] == "HYBRID" and matter["status"] == "OPEN":
            _deposit_and_clear(
                book,
                calendar,
                rng,
                matter,
                iolta_id,
                _dollars(rng, 5000, 15000),
                max(matter["opened_date"], calendar.H),
                "CHECK",
                book.client_name(matter),
                "Security retainer",
            )

    # Estates: the first of three is in the separate interest-bearing account (S5).
    estates = [
        m
        for m in matters
        if m["practice_area"] == ESTATE and m["billing_arrangement"] == "HOURLY" and m["status"] == "OPEN"
    ]
    iolta_estates: list[Row] = []
    for position, matter in enumerate(rng.sample(estates, 3)):
        separate = position == 0
        bank_id = separate_id if separate else iolta_id
        if not separate:
            iolta_estates.append(matter)
        _estate_payouts(book, calendar, rng, matter, bank_id, separate)
        if separate:
            requested_at = local_instant(calendar.A, 10, 30)
            book.requests.append(
                {
                    "request_id": book.new_id(requested_at),
                    "firm_id": book.firm_id,
                    "matter_id": matter["matter_id"],
                    "bank_account_id": bank_id,
                    "amount": S5_REQUEST,
                    "entry_type": "DISBURSEMENT",
                    "payee": rng.choice(BENEFICIARIES),
                    "memo": "Partial distribution to a beneficiary",
                    "reference_number": None,
                    "requested_by": people.user_ids[REQUESTER_INITIALS],
                    "requested_at": requested_at,
                    "status": "PENDING",
                    "decided_by": None,
                    "decided_at": None,
                    "decision_note": None,
                    "posted_entry_id": None,
                }
            )
            book.pending[matter["matter_id"]] = S5_REQUEST

    # S10: the settlement deposit of a personal injury matter.
    injury = [
        m
        for m in matters
        if m["practice_area"] == INJURY
        and m["status"] == "OPEN"
        and m["opened_date"] <= calendar.offset(-8)
    ]
    if not injury:
        raise ValueError("No personal injury matter can carry the settlement deposit")
    book.deposit(
        injury[0],
        iolta_id,
        S10_DEPOSIT,
        calendar.offset(-8),
        "WIRE",
        rng,
        S10_PAYOR,
        "Settlement proceeds",
    )

    # Closed matters: a deposit after opening, refunded in full before the matter closed.
    for matter in matters:
        if matter["status"] != "CLOSED":
            continue
        day = max(matter["opened_date"], calendar.H) + timedelta(days=rng.randint(3, 10))
        _deposit_and_clear(
            book,
            calendar,
            rng,
            matter,
            iolta_id,
            _dollars(rng, 2000, 8000, 100),
            day,
            "CHECK",
            book.client_name(matter),
            "Retainer deposit",
        )
        refund_day = min(matter["closed_date"] - timedelta(days=rng.randint(5, 14)), horizon)
        book.payout(
            matter,
            iolta_id,
            "REFUND",
            book.balance[matter["matter_id"]],
            refund_day,
            book.client_name(matter),
            "Unused retainer returned at the close of the matter",
            rng,
        )

    _in_transit(book, calendar, module_rng(seed, "trust_history.transit"), iolta_estates, iolta_id)

    balances = [
        {
            "matter_id": matter_id,
            "firm_id": book.firm_id,
            "bank_account_id": book.bank[matter_id],
            "balance": book.balance[matter_id],
            "cleared_balance": book.cleared.get(matter_id, _ZERO),
            "pending_amount": book.pending.get(matter_id, _ZERO),
            "updated_at": book.updated[matter_id],
        }
        for matter_id in sorted(book.balance, key=str)
    ]
    return TrustHistoryData(
        trust_ledger_entries=book.entries,
        trust_deposit_clearances=book.clearances,
        matter_trust_balances=balances,
        trust_disbursement_requests=book.requests,
        payments=book.payments,
        payment_applications=book.applications,
        trust_paid=book.trust_paid,
    )


def write_trust_history(connection: Connection, counts: dict[str, int], data: TrustHistoryData) -> None:
    """Write the trust rows on the generator's open transaction, before the period locks."""
    for table in WRITE_ORDER:
        rows: list[Row] = getattr(data, table)
        if rows:
            connection.execute(metadata.tables[table].insert(), rows)
        counts[table] = counts.get(table, 0) + len(rows)


__all__ = ["TrustHistoryData", "build_trust_history", "write_trust_history"]
