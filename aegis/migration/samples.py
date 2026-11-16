"""Synthetic Timeslips export files for the fictional firm Marlow & Pierce of Bayview, Westmark.

Everything is invented (docs/demo-edition.md section 3): names come from ``aegis.demo.names``,
e-mail addresses are on example.com and phone numbers are 555-01xx. The files are deterministic
for a seed.

Formats: dates are ``MM/DD/YYYY``, money has two decimals and no currency sign, time spent is
``h:mm``, Y/N flags are ``Y`` or ``N``. The nine files and their columns are the ``*_COLUMNS``
tuples below.

History: 23 months of slips from November 2024 to September 2026. Invoices are dated the last day
of the month for the unbilled billable slips of that month and earlier. ``CUTOVER`` (2026-09-30)
is the last day of the history: no slip, invoice, payment or trust row is dated after it
(docs/migration.md, cutover rule 1). A month after it (October 2026, ending on ``EXPORT_DATE``) is
generated to shape the history and then dropped. ``balances.csv`` holds the control totals per
matter as of the cutover:

- unbilled time (expense) value: billable time (expense) slips dated on or before the cutover
  that are not on an invoice dated on or before it (status Unbilled or Hold);
- A/R balance: totals of the invoices that are not void dated on or before the cutover, minus
  the payment applications to them dated on or before it (trust applications included);
- trust balance: deposits minus disbursements, applications and refunds dated on or before it.

Other rules the files follow: a time slip's value is ``round(hours x rate, 2)`` and an expense
slip's value is ``quantity x unit price``. An invoice's fees are the values of the billable time
slips billed on it, its costs those of the billable expense slips; the opening invoice of a
Flat fee matter also carries the flat fee (its time slips are not billable). Adjustments are
zero or negative (courtesy discounts and fee caps); total = fees + costs + adjustments. A void
invoice has no slips and no payments; its work is on the next invoice number. Every Trust
payment matches an "Applied to invoice" trust transaction (the payment reference is the trust
transaction id). Trust balances never go below zero.

``with_errors=True`` adds the bad rows listed in ``SAMPLE_ERRORS``.
"""

from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from aegis.core.money import amount_for_minutes, line_amount, percent_of, to_money
from aegis.demo.names import NameFactory, org_email, person_email, phone_number

FIRM_NAME = "Marlow & Pierce"
STATE = "WM"
CITIES = ("Bayview", "Port Ellery", "Westmark Falls")

FIRST_MONTH = date(2024, 11, 1)
MONTH_COUNT = 24
DATE_FORMAT = "%m/%d/%Y"

CLIENTS_COLUMNS = (
    "Client Nickname", "Full Name", "Client Type", "Address 1", "Address 2", "City", "State",
    "ZIP", "Phone", "Email", "Payment Terms Days", "Notes",
)
MATTERS_COLUMNS = (
    "Matter Nickname", "Client Nickname", "Matter Title", "Practice Area", "Responsible Timekeeper",
    "Billing Arrangement", "Open Date", "Close Date", "Fee Cap",
)
TIMEKEEPERS_COLUMNS = ("Timekeeper Nickname", "Full Name", "Title", "Default Hourly Rate", "Active")
ACTIVITIES_COLUMNS = ("Activity Code", "Description", "UTBMS Task Code", "UTBMS Activity Code")
SLIPS_COLUMNS = (
    "Slip ID", "Type", "Date", "Timekeeper Nickname", "Matter Nickname", "Activity Code",
    "Description", "Time Spent", "Quantity", "Unit Price", "Rate", "Value", "Billable", "Status",
    "Invoice Number",
)
INVOICES_COLUMNS = (
    "Invoice Number", "Invoice Date", "Matter Nickname", "Fees", "Costs", "Adjustments", "Total",
    "Status",
)
PAYMENTS_COLUMNS = (
    "Payment ID", "Date", "Client Nickname", "Method", "Reference", "Amount", "Invoice Number",
    "Amount Applied",
)
TRUST_COLUMNS = (
    "Transaction ID", "Date", "Matter Nickname", "Type", "Method", "Reference", "Payor/Payee",
    "Amount", "Invoice Number", "Memo",
)
BALANCES_COLUMNS = (
    "Matter Nickname", "Unbilled Time Value", "Unbilled Expense Value", "A/R Balance",
    "Trust Balance", "As Of Date",
)

FILE_COLUMNS: dict[str, tuple[str, ...]] = {
    "clients.csv": CLIENTS_COLUMNS,
    "matters.csv": MATTERS_COLUMNS,
    "timekeepers.csv": TIMEKEEPERS_COLUMNS,
    "activities.csv": ACTIVITIES_COLUMNS,
    "slips.csv": SLIPS_COLUMNS,
    "invoices.csv": INVOICES_COLUMNS,
    "payments.csv": PAYMENTS_COLUMNS,
    "trust.csv": TRUST_COLUMNS,
    "balances.csv": BALANCES_COLUMNS,
}
FILENAMES = tuple(FILE_COLUMNS)

UNKNOWN_MATTER = "NOSUCH-001"
BAD_DATE = "02/30/2026"
MISMATCH_EXTRA = Decimal("10.00")

SAMPLE_ERRORS: tuple[tuple[str, str, str], ...] = (
    ("slips.csv", "unknown matter", f"A time slip for matter {UNKNOWN_MATTER}, not in matters.csv."),
    ("slips.csv", "bad date", f"A time slip dated {BAD_DATE}."),
    ("slips.csv", "value mismatch", "A time slip whose value is $10.00 more than time spent x rate."),
    ("clients.csv", "duplicate key", "A second row with the nickname of the first client."),
)


def _month_start(index: int) -> date:
    months = FIRST_MONTH.month - 1 + index
    return date(FIRST_MONTH.year + months // 12, months % 12 + 1, 1)


def _month_end(index: int) -> date:
    return _month_start(index + 1) - timedelta(days=1)


def _month_index(day: date) -> int:
    return (day.year - FIRST_MONTH.year) * 12 + day.month - FIRST_MONTH.month


CUTOVER = _month_end(MONTH_COUNT - 2)
EXPORT_DATE = _month_end(MONTH_COUNT - 1)
_RATE_CHANGE = date(2026, 1, 1)


# Activity code, description, UTBMS task, UTBMS activity, slip descriptions.
_TIME_ACTIVITIES: tuple[tuple[str, str, str, str, tuple[str, ...]], ...] = (
    ("CONF", "Client conference", "L120", "A106", ("Conference with client", "Meeting with client")),
    ("CALL", "Telephone call", "L120", "A108", ("Call with opposing counsel", "Call with client")),
    ("CORR", "Correspondence", "L120", "A106", ("Correspondence to client", "E-mail to client")),
    ("RES", "Legal research", "L120", "A102", ("Research case law", "Research statutes")),
    ("DRAFT", "Draft or revise documents", "L250", "A103", ("Draft agreement", "Revise draft")),
    ("REV", "Review documents", "L110", "A104", ("Review documents", "Review file")),
    ("DISC", "Discovery", "L310", "A103", ("Draft interrogatories", "Review discovery responses")),
    ("DEPO", "Deposition", "L330", "A109", ("Attend deposition", "Prepare for deposition")),
    ("HEAR", "Court appearance", "L450", "A109", ("Attend hearing", "Attend status conference")),
    ("FILE", "File management", "L110", "A110", ("Organize file", "Update case calendar")),
)
_LITIGATION_ONLY = frozenset({"DISC", "DEPO", "HEAR"})
_LITIGATION_AREAS = frozenset({"Litigation", "Employment", "Family Law", "Personal Injury"})

# Activity code, description, UTBMS expense code, unit prices.
_EXPENSE_ACTIVITIES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("COPY", "Photocopies", "E101", ("0.15",)),
    ("POST", "Postage", "E108", ("0.73", "1.46", "8.95", "12.40")),
    ("FILEFEE", "Court filing fee", "E112", ("225.00", "350.00", "435.00")),
    ("MILE", "Mileage", "E109", ("0.70",)),
    ("WLAW", "Online legal research", "E106", ("45.00", "89.00", "120.00")),
)

_MINUTES = (6, 12, 18, 24, 30, 36, 42, 48, 60, 72, 90, 102, 120, 150, 180, 240, 300, 360)
_MINUTE_WEIGHTS = (6, 8, 8, 7, 9, 6, 5, 5, 9, 6, 6, 4, 5, 3, 3, 2, 1, 1)

_TIMEKEEPER_PLAN: tuple[tuple[str, str], ...] = (
    ("Partner", "425.00"),
    ("Partner", "395.00"),
    ("Senior Associate", "310.00"),
    ("Associate", "260.00"),
    ("Paralegal", "165.00"),
    ("Law Clerk", "125.00"),
)

_PAYEES = (
    ("Westmark Superior Court Clerk", "Filing fee"),
    ("Bayview Title Services", "Title search"),
    ("Port Ellery Appraisal Group", "Appraisal fee"),
    ("Westmark Process Servers", "Service of process"),
)


@dataclass
class _Timekeeper:
    nickname: str
    name: str
    title: str
    rate: Decimal
    last_day: date | None

    def rate_on(self, day: date) -> Decimal:
        if day >= _RATE_CHANGE:
            return self.rate
        return self.rate - (Decimal(25) if self.rate >= 200 else Decimal(10))


@dataclass
class _Client:
    nickname: str
    name: str
    kind: str
    address1: str
    address2: str
    city: str
    zip_code: str
    phone: str
    email: str
    terms: int
    notes: str

    @property
    def short_name(self) -> str:
        return self.name.split()[-1] if self.kind == "Individual" else self.name


@dataclass
class _Matter:
    nickname: str
    client: _Client
    title: str
    area: str
    responsible: _Timekeeper
    arrangement: str
    opened: date
    closed: date | None = None
    fee_cap: Decimal | None = None
    flat_fee: Decimal | None = None
    trust: bool = False
    intensity: int = 8


@dataclass
class _Invoice:
    number: int
    day: date
    matter: _Matter
    fees: Decimal
    costs: Decimal
    adjustments: Decimal
    void: bool = False
    applied: Decimal = Decimal(0)

    @property
    def total(self) -> Decimal:
        return self.fees + self.costs + self.adjustments

    @property
    def status(self) -> str:
        if self.void:
            return "Void"
        return "Paid" if self.applied == self.total else "Open"


@dataclass
class _Slip:
    seq: int
    kind: str
    day: date
    timekeeper: _Timekeeper
    matter: _Matter
    activity: str
    description: str
    minutes: int
    quantity: int | None
    unit_price: Decimal | None
    rate: Decimal | None
    value: Decimal
    billable: bool
    status: str = "Unbilled"
    invoice: _Invoice | None = None
    slip_id: int = 0


@dataclass
class _TrustTxn:
    seq: int
    day: date
    matter: _Matter
    kind: str
    method: str
    reference: str
    party: str
    amount: Decimal
    invoice: _Invoice | None
    memo: str
    txn_id: str = ""


@dataclass
class _Payment:
    seq: int
    day: date
    client: _Client
    method: str
    reference: str
    applications: list[tuple[_Invoice, Decimal]] = field(default_factory=list)
    trust_txn: _TrustTxn | None = None
    payment_id: str = ""


def _weekday(rng: random.Random, start: date, end: date) -> date:
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    weekdays = [day for day in days if day.weekday() < 5]
    return rng.choice(weekdays or days)


def _money(value: Decimal) -> str:
    return f"{to_money(value):.2f}"


def _date(day: date) -> str:
    return day.strftime(DATE_FORMAT)


def _time(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


def _flag(value: bool) -> str:
    return "Y" if value else "N"


def _unique(base: str, taken: set[str]) -> str:
    nickname = base
    n = 2
    while nickname in taken:
        nickname = f"{base}{n}"
        n += 1
    taken.add(nickname)
    return nickname


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(f"{seed}:migration-sample")
        self.names = NameFactory(self.rng)
        self.timekeepers: list[_Timekeeper] = []
        self.clients: list[_Client] = []
        self.matters: list[_Matter] = []
        self.slips: list[_Slip] = []
        self.invoices: list[_Invoice] = []
        self.payments: list[_Payment] = []
        self.trust: list[_TrustTxn] = []
        self._seq = 0

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    # People and matters -------------------------------------------------------------------

    def build_timekeepers(self) -> None:
        taken: set[str] = set()
        for index, (title, rate) in enumerate(_TIMEKEEPER_PLAN):
            name = self.names.person()
            first, last = name.split()[0], name.split()[-1]
            nickname = _unique((first[0] + last[0]).upper(), taken)
            last_day = _month_end(11) if index == len(_TIMEKEEPER_PLAN) - 1 else None
            self.timekeepers.append(_Timekeeper(nickname, name, title, Decimal(rate), last_day))

    def build_clients(self) -> None:
        rng = self.rng
        taken: set[str] = set()
        notes = ("", "", "", "Prefers e-mail statements", "Send invoices to accounts payable",
                 "Referred by an existing client")
        for index in range(25):
            if index < 15:
                kind = "Individual"
                name = self.names.person()
                base = name.split()[-1].upper()
                email = person_email(name)
                terms = 30
            elif index < 23:
                kind = "Organization"
                name = self.names.company()
                base = name.split()[0].upper()
                email = org_email(name.split()[0])
                terms = rng.choice((15, 30, 45))
            else:
                kind = "Organization"
                name = self.names.trust()
                base = name.split()[0].upper() + "TRUST"
                email = org_email(name.split()[0] + "trust")
                terms = 30
            line, zip_code = self.names.street_address()
            has_suite = kind == "Organization" and rng.random() < 0.5
            suite = f"Suite {rng.randrange(100, 500)}" if has_suite else ""
            self.clients.append(
                _Client(
                    nickname=_unique(base, taken), name=name, kind=kind, address1=line, address2=suite,
                    city=rng.choice(CITIES), zip_code=zip_code, phone=phone_number(rng), email=email,
                    terms=terms, notes=rng.choice(notes),
                )
            )

    def _title(self, client: _Client, area: str) -> str:
        rng = self.rng
        if area == "Litigation":
            return f"{client.short_name} v. {self.names.company()}"
        options = {
            "Family Law": ("Dissolution of marriage", "Custody modification"),
            "Personal Injury": ("Auto accident claim", "Premises injury claim"),
            "Estate Planning": ("Estate plan", "Trust administration"),
            "Real Estate": ("Purchase of commercial property", "Lease negotiation"),
            "Corporate": ("General corporate matters", "Asset purchase"),
            "Employment": ("Wrongful termination claim", "Employment policies review"),
        }
        return rng.choice(options[area])

    def build_matters(self) -> None:
        rng = self.rng
        second = set(rng.sample(range(len(self.clients)), 15))
        plan: list[tuple[_Client, int]] = [(client, 1) for client in self.clients]
        plan += [(self.clients[i], 2) for i in sorted(second)]
        individual = [i for i, (client, _) in enumerate(plan) if client.kind == "Individual"]
        contingency = set(rng.sample(individual, 4))
        flat = set(rng.sample([i for i in range(len(plan)) if i not in contingency], 5))
        lawyers = self.timekeepers[:4]
        for index, (client, n) in enumerate(plan):
            if index in contingency:
                arrangement, area = "Contingency", "Personal Injury"
            elif index in flat:
                arrangement, area = "Flat fee", rng.choice(("Estate Planning", "Real Estate"))
            else:
                arrangement = "Hourly"
                if client.kind == "Individual":
                    area = rng.choice(("Litigation", "Family Law", "Employment", "Estate Planning"))
                else:
                    area = rng.choice(("Corporate", "Litigation", "Employment", "Real Estate"))
            in_period = n == 2 or arrangement == "Flat fee" or rng.random() < 0.15
            if in_period:
                month = rng.randint(0, 18)
                opened = _weekday(rng, _month_start(month), _month_end(month))
            else:
                opened = _weekday(rng, date(2023, 1, 2), FIRST_MONTH - timedelta(days=1))
            matter = _Matter(
                nickname=f"{client.nickname}-{n:03d}", client=client, title=self._title(client, area),
                area=area, responsible=rng.choice(lawyers), arrangement=arrangement, opened=opened,
            )
            if arrangement == "Flat fee":
                matter.flat_fee = Decimal(rng.choice((1500, 2500, 3500, 5000)))
                matter.intensity = rng.randint(3, 6)
            elif arrangement == "Contingency":
                matter.intensity = rng.randint(4, 8)
            else:
                matter.intensity = rng.randint(6, 12)
            self.matters.append(matter)

        def open_index(matter: _Matter) -> int:
            return max(0, _month_index(matter.opened))

        closable = [m for m in self.matters if m.arrangement != "Contingency" and open_index(m) <= 14]
        for matter in rng.sample(closable, 8):
            matter.closed = _month_end(rng.randint(max(open_index(matter) + 5, 6), 21))
        hourly = [m for m in self.matters if m.arrangement == "Hourly"]
        for matter in rng.sample(hourly, 6):
            matter.trust = True
        for matter in rng.sample([m for m in hourly if m.closed is None], 3):
            matter.fee_cap = Decimal(rng.randrange(25, 46) * 1000)

    # Slips --------------------------------------------------------------------------------

    def _make_slip(self, matter: _Matter, start: date, end: date) -> _Slip:
        rng = self.rng
        day = _weekday(rng, start, end)
        available = [tk for tk in self.timekeepers if tk.last_day is None or tk.last_day >= day]
        responsible = matter.responsible
        timekeeper = responsible if rng.random() < 0.5 or not available else rng.choice(available)
        if rng.random() < 0.08:
            expenses = [e for e in _EXPENSE_ACTIVITIES
                        if e[0] != "FILEFEE" or matter.area in _LITIGATION_AREAS]
            code, description, _, prices = rng.choice(expenses)
            price = Decimal(rng.choice(prices))
            quantity = 1
            if code == "COPY":
                quantity = rng.randint(20, 400)
            elif code == "MILE":
                quantity = rng.randint(8, 120)
            return _Slip(
                seq=self.next_seq(), kind="Expense", day=day, timekeeper=responsible, matter=matter,
                activity=code, description=description, minutes=0, quantity=quantity, unit_price=price,
                rate=None, value=line_amount(quantity, price), billable=True,
            )
        activities = [a for a in _TIME_ACTIVITIES
                      if a[0] not in _LITIGATION_ONLY or matter.area in _LITIGATION_AREAS]
        code, _, _, _, texts = rng.choice(activities)
        minutes = rng.choices(_MINUTES, weights=_MINUTE_WEIGHTS)[0]
        rate = timekeeper.rate_on(day)
        billable = matter.arrangement == "Hourly" and rng.random() >= 0.04
        return _Slip(
            seq=self.next_seq(), kind="Time", day=day, timekeeper=timekeeper, matter=matter,
            activity=code, description=rng.choice(texts), minutes=minutes, quantity=None, unit_price=None,
            rate=rate, value=amount_for_minutes(minutes, rate), billable=billable,
        )

    def build_slips(self) -> None:
        rng = self.rng
        for month in range(MONTH_COUNT):
            first, last = _month_start(month), _month_end(month)
            for matter in self.matters:
                start = max(first, matter.opened)
                end = min(last, matter.closed or last)
                if start > end:
                    continue
                count = rng.randint(matter.intensity - 2, matter.intensity + 2)
                share = Decimal((end - start).days + 1) / Decimal((last - first).days + 1)
                count = max(1, int(to_money(count * share)))
                for _ in range(count):
                    slip = self._make_slip(matter, start, end)
                    if slip.billable and month < MONTH_COUNT - 1 and rng.random() < 0.012:
                        slip.status = "Hold"
                    self.slips.append(slip)
        self.slips.sort(key=lambda s: (s.day, s.seq))
        for number, slip in enumerate(self.slips, start=1):
            slip.slip_id = number

    # Invoices and payments ----------------------------------------------------------------

    def build_invoices(self) -> None:
        rng = self.rng
        by_matter: dict[str, list[_Slip]] = {m.nickname: [] for m in self.matters}
        for slip in self.slips:
            by_matter[slip.matter.nickname].append(slip)
        billed_net: dict[str, Decimal] = {m.nickname: Decimal(0) for m in self.matters}
        number = 1001
        voided = False
        for month in range(MONTH_COUNT - 1):
            day = _month_end(month)
            for matter in self.matters:
                if matter.arrangement == "Contingency":
                    continue
                pending = [s for s in by_matter[matter.nickname]
                           if s.billable and s.status == "Unbilled" and s.day <= day]
                opening_fee = matter.flat_fee is not None and _month_index(matter.opened) == month
                if not pending and not opening_fee:
                    continue
                skip = 0.3 if month == MONTH_COUNT - 2 else 0.08
                if not opening_fee and matter.closed != day and rng.random() < skip:
                    continue
                fees = sum((s.value for s in pending if s.kind == "Time"), Decimal(0))
                costs = sum((s.value for s in pending if s.kind == "Expense"), Decimal(0))
                if opening_fee and matter.flat_fee is not None:
                    fees += matter.flat_fee
                adjustments = Decimal(0)
                if fees > 0 and rng.random() < 0.08:
                    adjustments = -percent_of(fees, Decimal("5"))
                if matter.fee_cap is not None:
                    over = billed_net[matter.nickname] + fees + adjustments - matter.fee_cap
                    if over > 0:
                        adjustments -= over
                billed_net[matter.nickname] += fees + adjustments
                if (not voided and month >= 9 and matter.arrangement == "Hourly" and not matter.trust
                        and fees > 0):
                    voided = True
                    self.invoices.append(_Invoice(number, day, matter, fees, costs, adjustments, void=True))
                    number += 1
                invoice = _Invoice(number, day, matter, fees, costs, adjustments)
                number += 1
                self.invoices.append(invoice)
                for slip in pending:
                    slip.status = "Billed"
                    slip.invoice = invoice

    def _method(self, client: _Client) -> tuple[str, str]:
        rng = self.rng
        if client.kind == "Individual":
            method = rng.choices(("Check", "Card", "ACH", "Cash"), weights=(5, 3, 2, 1))[0]
        else:
            method = rng.choices(("Check", "ACH", "Wire"), weights=(4, 4, 2))[0]
        reference = {
            "Check": str(rng.randrange(1001, 9999)),
            "ACH": f"ACH{rng.randrange(10**6, 10**7)}",
            "Wire": f"WIRE{rng.randrange(10**6, 10**7)}",
            "Card": f"CARD-{rng.randrange(1000, 10000)}",
            "Cash": "",
        }[method]
        return method, reference

    def _pay(self, day: date, client: _Client, items: list[tuple[_Invoice, Decimal]]) -> None:
        if day > EXPORT_DATE or not items:
            return
        method, reference = self._method(client)
        payment = _Payment(self.next_seq(), day, client, method, reference)
        for invoice, amount in items:
            invoice.applied += amount
            payment.applications.append((invoice, amount))
        self.payments.append(payment)

    def build_payments(self) -> None:
        rng = self.rng
        groups: dict[tuple[str, date], list[_Invoice]] = {}
        for invoice in self.invoices:
            if invoice.void or invoice.matter.trust or invoice.total <= 0:
                continue
            groups.setdefault((invoice.matter.client.nickname, invoice.day), []).append(invoice)
        for (_, day), invoices in groups.items():
            client = invoices[0].matter.client
            full: list[tuple[_Invoice, Decimal]] = []
            for invoice in invoices:
                fate = rng.random()
                if fate < 0.85:
                    full.append((invoice, invoice.total))
                elif fate < 0.93:
                    first_day = day + timedelta(days=rng.randint(10, 60))
                    part = percent_of(invoice.total, Decimal("50"))
                    self._pay(first_day, client, [(invoice, part)])
                    if rng.random() < 0.6:
                        later = first_day + timedelta(days=rng.randint(20, 60))
                        self._pay(later, client, [(invoice, invoice.total - part)])
            self._pay(day + timedelta(days=rng.randint(10, 60)), client, full)

    # Trust --------------------------------------------------------------------------------

    def _trust_txn(
        self, day: date, matter: _Matter, kind: str, method: str, reference: str, party: str,
        amount: Decimal, invoice: _Invoice | None, memo: str,
    ) -> _TrustTxn:
        txn = _TrustTxn(self.next_seq(), day, matter, kind, method, reference, party, amount, invoice, memo)
        self.trust.append(txn)
        return txn

    def _deposit(self, day: date, matter: _Matter, amount: Decimal, memo: str) -> None:
        method = self.rng.choice(("Check", "Wire", "ACH"))
        number = self.rng.randrange(10**6, 10**7)
        reference = str(number % 9000 + 1000) if method == "Check" else f"{method.upper()}{number}"
        self._trust_txn(day, matter, "Deposit", method, reference, matter.client.name, amount, None, memo)

    def build_trust(self) -> None:
        rng = self.rng
        for matter in self.matters:
            if not matter.trust:
                continue
            retainer = Decimal(rng.choice((5000, 7500, 10000)))
            start = max(matter.opened, FIRST_MONTH)
            end = min(matter.closed or EXPORT_DATE, EXPORT_DATE)
            self._deposit(start, matter, retainer, "Retainer")
            balance = retainer
            events: list[tuple[date, int, _Invoice | None, Decimal]] = []
            for billed in self.invoices:
                if billed.matter is matter and not billed.void and billed.total > 0:
                    apply_day = billed.day + timedelta(days=rng.randint(3, 10))
                    events.append((apply_day, len(events), billed, billed.total))
            for _ in range(rng.randint(1, 2)):
                if end > start + timedelta(days=7):
                    day = _weekday(rng, start + timedelta(days=7), end)
                    events.append((day, len(events), None, Decimal(rng.choice((250, 435, 600, 1200)))))
            events.sort(key=lambda event: (event[0], event[1]))
            for day, _, invoice, amount in events:
                if day > EXPORT_DATE:
                    continue
                if invoice is None:
                    if amount > balance:
                        continue
                    payee, memo = rng.choice(_PAYEES)
                    check = str(rng.randrange(5001, 9999))
                    self._trust_txn(day, matter, "Disbursement", "Check", check, payee, amount, None, memo)
                    balance -= amount
                    continue
                if amount > balance:
                    shortfall = amount - balance
                    blocks = (shortfall / 500).to_integral_value(rounding=ROUND_CEILING)
                    top_up = max(retainer, blocks * 500)
                    self._deposit(day, matter, top_up, "Replenish retainer")
                    balance += top_up
                txn = self._trust_txn(
                    day, matter, "Applied to invoice", "Transfer", f"INV {invoice.number}", FIRM_NAME,
                    amount, invoice, f"Applied to invoice {invoice.number}",
                )
                balance -= amount
                invoice.applied += amount
                payment = _Payment(self.next_seq(), day, matter.client, "Trust", "", trust_txn=txn)
                payment.applications.append((invoice, amount))
                self.payments.append(payment)
            if matter.closed is not None and balance > 0:
                refund_day = matter.closed + timedelta(days=14)
                if refund_day <= EXPORT_DATE:
                    check = str(rng.randrange(5001, 9999))
                    self._trust_txn(
                        refund_day, matter, "Refund", "Check", check, matter.client.name, balance, None,
                        "Refund of unused retainer",
                    )

    def finish(self) -> None:
        # The month after the cutover is only built to shape the history; the files stop at the cutover.
        self.slips = [s for s in self.slips if s.day <= CUTOVER]
        self.invoices = [i for i in self.invoices if i.day <= CUTOVER]
        self.payments = [p for p in self.payments if p.day <= CUTOVER]
        self.trust = [t for t in self.trust if t.day <= CUTOVER]
        for invoice in self.invoices:
            invoice.applied = Decimal(0)
        for payment in self.payments:
            for invoice, amount in payment.applications:
                invoice.applied += amount
        self.trust.sort(key=lambda t: (t.day, t.seq))
        for number, txn in enumerate(self.trust, start=1):
            txn.txn_id = f"T{number:05d}"
        self.payments.sort(key=lambda p: (p.day, p.seq))
        for number, payment in enumerate(self.payments, start=1):
            payment.payment_id = f"P{number:05d}"
            if payment.trust_txn is not None:
                payment.reference = payment.trust_txn.txn_id

    # Balances -----------------------------------------------------------------------------

    def balances(self) -> list[tuple[_Matter, Decimal, Decimal, Decimal, Decimal]]:
        unbilled: dict[tuple[str, str], Decimal] = {}
        for slip in self.slips:
            if not slip.billable or slip.day > CUTOVER:
                continue
            if slip.invoice is not None and slip.invoice.day <= CUTOVER:
                continue
            key = (slip.matter.nickname, slip.kind)
            unbilled[key] = unbilled.get(key, Decimal(0)) + slip.value
        ar: dict[str, Decimal] = {}
        for invoice in self.invoices:
            if not invoice.void and invoice.day <= CUTOVER:
                ar[invoice.matter.nickname] = ar.get(invoice.matter.nickname, Decimal(0)) + invoice.total
        for payment in self.payments:
            if payment.day <= CUTOVER:
                for invoice, amount in payment.applications:
                    ar[invoice.matter.nickname] -= amount
        trust: dict[str, Decimal] = {}
        for txn in self.trust:
            if txn.day <= CUTOVER:
                sign = 1 if txn.kind == "Deposit" else -1
                trust[txn.matter.nickname] = trust.get(txn.matter.nickname, Decimal(0)) + sign * txn.amount
        zero = Decimal(0)
        return [
            (
                m,
                unbilled.get((m.nickname, "Time"), zero),
                unbilled.get((m.nickname, "Expense"), zero),
                ar.get(m.nickname, zero),
                trust.get(m.nickname, zero),
            )
            for m in self.matters
        ]


def _slip_row(slip: _Slip) -> list[str]:
    is_time = slip.kind == "Time"
    return [
        str(slip.slip_id), slip.kind, _date(slip.day), slip.timekeeper.nickname, slip.matter.nickname,
        slip.activity, slip.description,
        _time(slip.minutes) if is_time else "",
        "" if slip.quantity is None else str(slip.quantity),
        "" if slip.unit_price is None else _money(slip.unit_price),
        "" if slip.rate is None else _money(slip.rate),
        _money(slip.value), _flag(slip.billable), slip.status,
        "" if slip.invoice is None else str(slip.invoice.number),
    ]


def _csv(columns: tuple[str, ...], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue()


def _error_rows(builder: _Builder) -> tuple[list[str], list[list[str]]]:
    """The bad client row and the bad slip rows of SAMPLE_ERRORS."""
    client = builder.clients[0]
    duplicate = [client.nickname, f"{client.name} (duplicate)", client.kind, client.address1,
                 client.address2, client.city, STATE, client.zip_code, client.phone, client.email,
                 str(client.terms), "Duplicate entry"]
    timekeeper = builder.timekeepers[0]
    matter = next(m for m in builder.matters if m.closed is None and m.arrangement == "Hourly")
    rate = timekeeper.rate
    value = amount_for_minutes(60, rate)
    next_id = len(builder.slips) + 1
    day = _date(CUTOVER - timedelta(days=3))
    base = ["Time", day, timekeeper.nickname, matter.nickname, "RES", "Research case law", "1:00", "", "",
            _money(rate), _money(value), "Y", "Unbilled", ""]
    unknown = [str(next_id), *base]
    unknown[4] = UNKNOWN_MATTER
    bad_date = [str(next_id + 1), *base]
    bad_date[2] = BAD_DATE
    mismatch = [str(next_id + 2), *base]
    mismatch[11] = _money(value + MISMATCH_EXTRA)
    return duplicate, [unknown, bad_date, mismatch]


def build_sample(seed: int = 2026, with_errors: bool = False) -> dict[str, str]:
    """The nine Timeslips export files as CSV text, keyed by file name."""
    builder = _Builder(seed)
    builder.build_timekeepers()
    builder.build_clients()
    builder.build_matters()
    builder.build_slips()
    builder.build_invoices()
    builder.build_payments()
    builder.build_trust()
    builder.finish()

    clients = [
        [c.nickname, c.name, c.kind, c.address1, c.address2, c.city, STATE, c.zip_code, c.phone, c.email,
         str(c.terms), c.notes]
        for c in builder.clients
    ]
    matters = [
        [m.nickname, m.client.nickname, m.title, m.area, m.responsible.nickname, m.arrangement,
         _date(m.opened), "" if m.closed is None else _date(m.closed),
         "" if m.fee_cap is None else _money(m.fee_cap)]
        for m in builder.matters
    ]
    timekeepers = [
        [t.nickname, t.name, t.title, _money(t.rate), _flag(t.last_day is None)] for t in builder.timekeepers
    ]
    activities = [[code, text, task, act] for code, text, task, act, _ in _TIME_ACTIVITIES]
    activities += [[code, text, "", act] for code, text, act, _ in _EXPENSE_ACTIVITIES]
    slips = [_slip_row(s) for s in builder.slips]
    invoices = [
        [str(i.number), _date(i.day), i.matter.nickname, _money(i.fees), _money(i.costs),
         _money(i.adjustments), _money(i.total), i.status]
        for i in builder.invoices
    ]
    payments = [
        [p.payment_id, _date(p.day), p.client.nickname, p.method, p.reference,
         _money(sum((amount for _, amount in p.applications), Decimal(0))), str(invoice.number),
         _money(amount)]
        for p in builder.payments
        for invoice, amount in p.applications
    ]
    trust = [
        [t.txn_id, _date(t.day), t.matter.nickname, t.kind, t.method, t.reference, t.party, _money(t.amount),
         "" if t.invoice is None else str(t.invoice.number), t.memo]
        for t in builder.trust
    ]
    balances = [
        [m.nickname, _money(time), _money(expense), _money(ar), _money(held), _date(CUTOVER)]
        for m, time, expense, ar, held in builder.balances()
    ]
    if with_errors:
        duplicate, bad_slips = _error_rows(builder)
        clients.append(duplicate)
        slips.extend(bad_slips)

    rows = {
        "clients.csv": clients,
        "matters.csv": matters,
        "timekeepers.csv": timekeepers,
        "activities.csv": activities,
        "slips.csv": slips,
        "invoices.csv": invoices,
        "payments.csv": payments,
        "trust.csv": trust,
        "balances.csv": balances,
    }
    return {name: _csv(FILE_COLUMNS[name], rows[name]) for name in FILENAMES}


def write_sample(directory: Path | str, seed: int = 2026, with_errors: bool = False) -> list[Path]:
    """Write the nine files into ``directory`` (created if missing); returns their paths."""
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for name, text in build_sample(seed, with_errors).items():
        path = target / name
        path.write_text(text, encoding="utf-8", newline="")
        paths.append(path)
    return paths
