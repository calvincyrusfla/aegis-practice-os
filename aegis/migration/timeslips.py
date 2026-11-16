"""Timeslips CSV export parser and validator.

Pure module, no database. ``parse_export`` turns the nine export files into a staged model
plus row-level issues. It never raises on bad data: a bad row becomes an ``Issue`` and is
left out of the staged model. Row numbers count records in the file, the header being row 1
(row 0 means the whole file or a missing column).
"""

from __future__ import annotations

import codecs
import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date as Date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from aegis.core.money import amount_for_minutes, line_amount, to_money, to_rate

Severity = Literal["error", "warning"]

ZERO = Decimal("0.00")
_TOLERANCE = Decimal("0.01")

CLIENT_TYPES = ("Individual", "Organization")
ARRANGEMENTS = ("Hourly", "Flat fee", "Contingency")
SLIP_TYPES = ("Time", "Expense")
SLIP_STATUSES = ("Unbilled", "Billed", "Hold")
INVOICE_STATUSES = ("Open", "Paid", "Void")
PAYMENT_METHODS = ("Check", "ACH", "Wire", "Card", "Cash", "Trust")
TRUST_TYPES = ("Deposit", "Disbursement", "Applied to invoice", "Refund")


@dataclass(frozen=True)
class Issue:
    file: str
    row: int
    column: str
    severity: Severity
    message: str


@dataclass(frozen=True)
class StagedClient:
    nickname: str
    full_name: str
    client_type: str
    address_lines: tuple[str, ...]
    city: str
    state: str
    zip_code: str
    phone: str
    email: str
    payment_terms_days: int | None
    notes: str


@dataclass(frozen=True)
class StagedMatter:
    nickname: str
    client: str
    title: str
    practice_area: str
    responsible: str | None
    billing_arrangement: str
    open_date: Date
    close_date: Date | None
    fee_cap: Decimal | None


@dataclass(frozen=True)
class StagedTimekeeper:
    nickname: str
    full_name: str
    title: str
    hourly_rate: Decimal | None
    active: bool


@dataclass(frozen=True)
class StagedActivity:
    code: str
    description: str
    utbms_task_code: str
    utbms_activity_code: str


@dataclass(frozen=True)
class StagedSlip:
    slip_id: str
    kind: str
    date: Date
    timekeeper: str
    matter: str
    activity: str | None
    description: str
    minutes: int | None
    quantity: Decimal | None
    unit_price: Decimal | None
    rate: Decimal | None
    value: Decimal | None
    billable: bool
    status: str
    invoice_number: str | None


@dataclass(frozen=True)
class StagedInvoice:
    number: str
    invoice_date: Date
    matter: str
    fees: Decimal
    costs: Decimal
    adjustments: Decimal
    total: Decimal
    status: str


@dataclass(frozen=True)
class StagedPayment:
    """One application row: a payment may appear on several rows, one per invoice."""

    payment_id: str
    payment_date: Date
    client: str
    method: str
    reference: str
    amount: Decimal
    invoice_number: str | None
    amount_applied: Decimal | None


@dataclass(frozen=True)
class StagedTrustTransaction:
    transaction_id: str
    txn_date: Date
    matter: str
    kind: str
    method: str
    reference: str
    party: str
    amount: Decimal
    invoice_number: str | None
    memo: str


@dataclass(frozen=True)
class StagedBalance:
    matter: str
    unbilled_time: Decimal
    unbilled_expenses: Decimal
    ar_balance: Decimal
    trust_balance: Decimal
    as_of: Date


@dataclass(frozen=True)
class ImpliedBalance:
    unbilled_time: Decimal
    unbilled_expenses: Decimal
    ar_balance: Decimal
    trust_balance: Decimal


@dataclass(frozen=True)
class StagedImport:
    clients: tuple[StagedClient, ...] = ()
    matters: tuple[StagedMatter, ...] = ()
    timekeepers: tuple[StagedTimekeeper, ...] = ()
    activities: tuple[StagedActivity, ...] = ()
    slips: tuple[StagedSlip, ...] = ()
    invoices: tuple[StagedInvoice, ...] = ()
    payments: tuple[StagedPayment, ...] = ()
    trust_transactions: tuple[StagedTrustTransaction, ...] = ()
    balances: tuple[StagedBalance, ...] = ()
    issues: list[Issue] = field(default_factory=list)

    def implied_balances(self, cutover: Date) -> dict[str, ImpliedBalance]:
        """Per matter, the balances the files imply on the cutover date.

        Unbilled values: billable slips with status Unbilled or Hold dated on or before the cutover.
        A/R: non-void invoices dated on or before the cutover, less payments applied to them
        on or before it (payments.csv only; trust applications are not counted twice).
        Trust: deposits less disbursements, applications and refunds on or before the cutover.
        """
        time_value: dict[str, Decimal] = {m.nickname: ZERO for m in self.matters}
        expense_value = dict(time_value)
        receivable = dict(time_value)
        trust = dict(time_value)

        for slip in self.slips:
            if slip.matter not in time_value or slip.date > cutover:
                continue
            if not slip.billable or slip.status not in ("Unbilled", "Hold"):
                continue
            value = _slip_value(slip) or ZERO
            if slip.kind == "Time":
                time_value[slip.matter] += value
            else:
                expense_value[slip.matter] += value

        counted: dict[str, str] = {}
        for inv in self.invoices:
            if inv.status != "Void" and inv.invoice_date <= cutover and inv.matter in receivable:
                receivable[inv.matter] += inv.total
                counted[inv.number] = inv.matter
        for pay in self.payments:
            number = pay.invoice_number
            if number is None or number not in counted or pay.amount_applied is None:
                continue
            if pay.payment_date <= cutover:
                receivable[counted[number]] -= pay.amount_applied

        for txn in self.trust_transactions:
            if txn.matter in trust and txn.txn_date <= cutover:
                trust[txn.matter] += txn.amount if txn.kind == "Deposit" else -txn.amount

        return {
            m.nickname: ImpliedBalance(
                time_value[m.nickname],
                expense_value[m.nickname],
                receivable[m.nickname],
                trust[m.nickname],
            )
            for m in self.matters
        }


def _slip_value(slip: StagedSlip) -> Decimal | None:
    if slip.value is not None:
        return slip.value
    if slip.kind == "Time":
        if slip.minutes is not None and slip.rate is not None:
            return amount_for_minutes(slip.minutes, slip.rate)
        return None
    if slip.quantity is not None and slip.unit_price is not None:
        return line_amount(slip.quantity, slip.unit_price)
    return None


# --- reading ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Col:
    key: str
    label: str
    required: bool = False
    aliases: tuple[str, ...] = ()


def _c(key: str, label: str, required: bool = False, *aliases: str) -> _Col:
    return _Col(key, label, required, aliases)


def _norm(name: str) -> str:
    return re.sub(r"[^0-9a-z]", "", name.casefold())


_MONEY_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)$")
_DECIMAL_RE = re.compile(r"^(\d+(\.\d*)?|\.\d+)$")
_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


class _Bad(Exception):
    pass


def _parse_money(text: str, rate: bool = False) -> Decimal:
    s = text.replace("$", "").replace(",", "").replace(" ", "")
    negative = s.startswith("(") and s.endswith(")")
    if negative:
        s = s[1:-1]
        if s[:1] in ("+", "-"):
            raise _Bad("is not a valid amount")
    if not _MONEY_RE.match(s):
        raise _Bad("is not a valid amount; use a number such as 1,234.50 or (12.00)")
    value = Decimal(s)
    if negative:
        value = -value
    try:
        return to_rate(value) if rate else to_money(value)
    except ValueError as exc:
        raise _Bad(str(exc)) from None


def _parse_date(text: str) -> Date:
    match = _DATE_RE.match(text)
    if not match:
        raise _Bad("is not a valid date; use MM/DD/YYYY")
    try:
        return Date(int(match.group(3)), int(match.group(1)), int(match.group(2)))
    except ValueError:
        raise _Bad("is not a real calendar date; use MM/DD/YYYY") from None


def _parse_minutes(text: str) -> int:
    if ":" in text:
        hours, _, mins = text.partition(":")
        if not (hours.isdigit() and mins.isdigit() and len(mins) == 2 and int(mins) < 60):
            raise _Bad("is not a valid duration; use h:mm or decimal hours")
        return int(hours) * 60 + int(mins)
    if not _DECIMAL_RE.match(text):
        raise _Bad("is not a valid duration; use h:mm or decimal hours")
    return int((Decimal(text) * 60).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _parse_flag(text: str) -> bool:
    lowered = text.casefold()
    if lowered in ("y", "yes"):
        return True
    if lowered in ("n", "no"):
        return False
    raise _Bad("must be Y or N")


class _Row:
    def __init__(
        self, name: str, number: int, cells: dict[str, str], cols: Mapping[str, _Col],
        present: set[str], issues: list[Issue],
    ) -> None:
        self.name = name
        self.number = number
        self.cells = cells
        self.cols = cols
        self.present = present
        self.issues = issues
        self.failed = False

    def problem(self, key: str, message: str, severity: Severity = "error") -> None:
        if severity == "error":
            self.failed = True
        label = self.cols[key].label if key in self.cols else key
        self.issues.append(Issue(self.name, self.number, label, severity, message))

    def text(self, key: str) -> str:
        return self.cells.get(key, "").strip()

    def req(self, key: str) -> str:
        value = self.text(key)
        if not value and key in self.present:
            self.problem(key, "is required but blank; fill it in")
        return value

    def _convert(self, key: str, required: bool, convert: object) -> object:
        value = self.req(key) if required else self.text(key)
        if not value:
            return None
        assert callable(convert)
        try:
            return convert(value)
        except _Bad as exc:
            self.problem(key, f"'{value}' {exc}")
            return None

    def day(self, key: str, required: bool = False) -> Date | None:
        result = self._convert(key, required, _parse_date)
        return result if isinstance(result, Date) else None

    def money(self, key: str, required: bool = False, rate: bool = False) -> Decimal | None:
        result = self._convert(key, required, lambda t: _parse_money(t, rate))
        return result if isinstance(result, Decimal) else None

    def minutes(self, key: str, required: bool = False) -> int | None:
        result = self._convert(key, required, _parse_minutes)
        return result if isinstance(result, int) else None

    def flag(self, key: str, default: bool) -> bool:
        result = self._convert(key, False, _parse_flag)
        return result if isinstance(result, bool) else default

    def whole(self, key: str) -> int | None:
        def conv(t: str) -> int:
            if not t.isdigit():
                raise _Bad("is not a whole number")
            return int(t)

        result = self._convert(key, False, conv)
        return result if isinstance(result, int) else None

    def choice(self, key: str, options: tuple[str, ...], required: bool = True) -> str | None:
        value = self.req(key) if required else self.text(key)
        if not value:
            return None
        for option in options:
            if option.casefold() == value.casefold():
                return option
        self.problem(key, f"'{value}' is not one of: {', '.join(options)}")
        return None


def _decode(data: bytes) -> str:
    if data.startswith(codecs.BOM_UTF8):
        data = data[len(codecs.BOM_UTF8):]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _load(name: str, cols: tuple[_Col, ...], files: Mapping[str, bytes], issues: list[Issue]) -> list[_Row]:
    lookup = {k.replace("\\", "/").rsplit("/", 1)[-1].casefold(): v for k, v in files.items()}
    data = lookup.get(name)
    if data is None:
        message = f"The required file {name} is missing; add it to the export"
        issues.append(Issue(name, 0, "", "error", message))
        return []
    records: list[list[str]] = []
    try:
        for record in csv.reader(io.StringIO(_decode(data), newline="")):
            records.append(record)
    except csv.Error as exc:
        issues.append(Issue(name, len(records) + 1, "", "error", f"The file could not be read as CSV: {exc}"))
    if not records:
        issues.append(Issue(name, 0, "", "error", "The file is empty; it needs a header row"))
        records = [[]]

    by_key = {col.key: col for col in cols}
    index: dict[str, int] = {}
    for position, header in enumerate(records[0]):
        wanted = _norm(header)
        for col in cols:
            if col.key not in index and wanted in {_norm(col.label), *map(_norm, col.aliases)}:
                index[col.key] = position
    for col in cols:
        if col.required and col.key not in index:
            issues.append(Issue(name, 0, col.label, "error", f"Required column '{col.label}' is missing"))

    rows: list[_Row] = []
    present = set(index)
    for number, record in enumerate(records[1:], start=2):
        if not any(cell.strip() for cell in record):
            continue
        cells = {key: record[pos].strip() if pos < len(record) else "" for key, pos in index.items()}
        rows.append(_Row(name, number, cells, by_key, present, issues))
    return rows


class _Keys:
    """Tracks unique keys for one file."""

    def __init__(self) -> None:
        self.seen: set[str] = set()

    def claim(self, row: _Row, key: str, value: str) -> bool:
        if not value:
            return False
        if value in self.seen:
            row.problem(key, f"'{value}' appears more than once; each must be unique")
            return False
        self.seen.add(value)
        return True


def _check_ref(row: _Row, key: str, value: str | None, known: set[str], what: str) -> None:
    if value and value not in known:
        row.problem(key, f"{what} '{value}' is not in the export; fix the name or add it")


# --- columns per file ---------------------------------------------------------------------

_CLIENTS = (
    _c("nick", "Client Nickname", True, "nickname", "client"),
    _c("name", "Full Name", True),
    _c("type", "Client Type", True, "type"),
    _c("addr1", "Address 1", False, "address", "address line 1"),
    _c("addr2", "Address 2", False, "address line 2"),
    _c("addr3", "Address 3", False, "address line 3"),
    _c("city", "City"),
    _c("state", "State"),
    _c("zip", "ZIP", False, "zip code", "postal code"),
    _c("phone", "Phone"),
    _c("email", "Email"),
    _c("terms", "Payment Terms Days", False, "terms", "payment terms"),
    _c("notes", "Notes"),
)
_MATTERS = (
    _c("nick", "Matter Nickname", True, "nickname", "matter"),
    _c("client", "Client Nickname", True, "client"),
    _c("title", "Matter Title", True, "title", "description"),
    _c("area", "Practice Area"),
    _c("resp", "Responsible Timekeeper Nickname", False, "responsible timekeeper", "responsible"),
    _c("arr", "Billing Arrangement", True, "arrangement"),
    _c("open", "Open Date", True),
    _c("close", "Close Date"),
    _c("cap", "Fee Cap"),
)
_TIMEKEEPERS = (
    _c("nick", "Timekeeper Nickname", True, "nickname", "timekeeper"),
    _c("name", "Full Name", True),
    _c("title", "Title"),
    _c("rate", "Default Hourly Rate", False, "hourly rate", "rate"),
    _c("active", "Active"),
)
_ACTIVITIES = (
    _c("code", "Activity Code", True, "code"),
    _c("desc", "Description"),
    _c("task", "UTBMS Task Code", False, "task code"),
    _c("act", "UTBMS Activity Code"),
)
_SLIPS = (
    _c("id", "Slip ID", True, "slip"),
    _c("type", "Type", True, "slip type"),
    _c("date", "Date", True),
    _c("tk", "Timekeeper Nickname", True, "timekeeper"),
    _c("matter", "Matter Nickname", True, "matter"),
    _c("activity", "Activity Code", False, "activity"),
    _c("desc", "Description"),
    _c("time", "Time Spent", False, "duration", "hours"),
    _c("qty", "Quantity"),
    _c("price", "Unit Price"),
    _c("rate", "Rate"),
    _c("value", "Value", False, "amount"),
    _c("billable", "Billable"),
    _c("status", "Status"),
    _c("invoice", "Invoice Number", False, "invoice"),
)
_INVOICES = (
    _c("number", "Invoice Number", True, "invoice"),
    _c("date", "Invoice Date", True, "date"),
    _c("matter", "Matter Nickname", True, "matter"),
    _c("fees", "Fees"),
    _c("costs", "Costs"),
    _c("adj", "Adjustments"),
    _c("total", "Total", True),
    _c("status", "Status", True),
)
_PAYMENTS = (
    _c("id", "Payment ID", True, "payment"),
    _c("date", "Date", True, "payment date"),
    _c("client", "Client Nickname", True, "client"),
    _c("method", "Method", True),
    _c("ref", "Reference"),
    _c("amount", "Amount", True),
    _c("invoice", "Invoice Number", False, "invoice", "applied to invoice"),
    _c("applied", "Amount Applied", False, "applied"),
)
_TRUST = (
    _c("id", "Transaction ID", True, "transaction"),
    _c("date", "Date", True),
    _c("matter", "Matter Nickname", True, "matter"),
    _c("type", "Type", True),
    _c("method", "Method"),
    _c("ref", "Reference"),
    _c("party", "Payor or Payee", False, "payor", "payee"),
    _c("amount", "Amount", True),
    _c("invoice", "Invoice Number", False, "invoice"),
    _c("memo", "Memo"),
)
_BALANCES = (
    _c("matter", "Matter Nickname", True, "matter"),
    _c("time", "Unbilled Time Value", True),
    _c("exp", "Unbilled Expense Value", True, "unbilled expenses value"),
    _c("ar", "A/R Balance", True, "accounts receivable balance"),
    _c("trust", "Trust Balance", True),
    _c("asof", "As-Of Date", True, "as of"),
)


# --- parsing ------------------------------------------------------------------------------


def parse_export(files: Mapping[str, bytes]) -> StagedImport:
    """Parse and validate a Timeslips export. Bad rows become issues; nothing is raised."""
    issues: list[Issue] = []

    clients: list[StagedClient] = []
    client_keys = _Keys()
    for row in _load("clients.csv", _CLIENTS, files, issues):
        nick = row.req("nick")
        unique = client_keys.claim(row, "nick", nick)
        name = row.req("name")
        ctype = row.choice("type", CLIENT_TYPES)
        terms = row.whole("terms")
        if not row.failed and unique and ctype:
            lines = tuple(v for v in (row.text("addr1"), row.text("addr2"), row.text("addr3")) if v)
            clients.append(StagedClient(
                nick, name, ctype, lines, row.text("city"), row.text("state"), row.text("zip"),
                row.text("phone"), row.text("email"), terms, row.text("notes"),
            ))

    timekeepers: list[StagedTimekeeper] = []
    tk_keys = _Keys()
    for row in _load("timekeepers.csv", _TIMEKEEPERS, files, issues):
        nick = row.req("nick")
        unique = tk_keys.claim(row, "nick", nick)
        name = row.req("name")
        rate = row.money("rate", rate=True)
        active = row.flag("active", True)
        if not row.failed and unique:
            timekeepers.append(StagedTimekeeper(nick, name, row.text("title"), rate, active))

    activities: list[StagedActivity] = []
    activity_keys = _Keys()
    for row in _load("activities.csv", _ACTIVITIES, files, issues):
        code = row.req("code")
        unique = activity_keys.claim(row, "code", code)
        if not row.failed and unique:
            activities.append(StagedActivity(
                code, row.text("desc"), row.text("task"), row.text("act"),
            ))

    matters: list[StagedMatter] = []
    matter_keys = _Keys()
    for row in _load("matters.csv", _MATTERS, files, issues):
        nick = row.req("nick")
        unique = matter_keys.claim(row, "nick", nick)
        client = row.req("client")
        _check_ref(row, "client", client, client_keys.seen, "Client")
        title = row.req("title")
        resp = row.text("resp") or None
        _check_ref(row, "resp", resp, tk_keys.seen, "Timekeeper")
        arrangement = row.choice("arr", ARRANGEMENTS)
        opened = row.day("open", required=True)
        closed = row.day("close")
        cap = row.money("cap")
        if opened and closed and closed < opened:
            row.problem("close", "The close date is before the open date; correct one of them")
        if not row.failed and unique and arrangement and opened:
            matters.append(StagedMatter(
                nick, client, title, row.text("area"), resp, arrangement, opened, closed, cap,
            ))

    invoices: list[StagedInvoice] = []
    invoice_keys = _Keys()
    invoice_totals: dict[str, Decimal] = {}
    for row in _load("invoices.csv", _INVOICES, files, issues):
        number = row.req("number")
        unique = invoice_keys.claim(row, "number", number)
        inv_date = row.day("date", required=True)
        matter = row.req("matter")
        _check_ref(row, "matter", matter, matter_keys.seen, "Matter")
        fees = row.money("fees") or ZERO
        costs = row.money("costs") or ZERO
        adjustments = row.money("adj") or ZERO
        total = row.money("total", required=True)
        status = row.choice("status", INVOICE_STATUSES)
        if total is not None and not row.failed and total != fees + costs + adjustments:
            row.problem("total", f"The total {total} does not equal fees + costs + adjustments "
                        f"({fees + costs + adjustments}); correct the figures")
        if total is not None and unique:
            invoice_totals[number] = total
        if not row.failed and unique and inv_date and total is not None and status:
            invoices.append(StagedInvoice(number, inv_date, matter, fees, costs, adjustments, total, status))

    slips: list[StagedSlip] = []
    slip_keys = _Keys()
    for row in _load("slips.csv", _SLIPS, files, issues):
        slip_id = row.req("id")
        unique = slip_keys.claim(row, "id", slip_id)
        kind = row.choice("type", SLIP_TYPES)
        when = row.day("date", required=True)
        tk = row.req("tk")
        _check_ref(row, "tk", tk, tk_keys.seen, "Timekeeper")
        matter = row.req("matter")
        _check_ref(row, "matter", matter, matter_keys.seen, "Matter")
        activity = row.text("activity") or None
        _check_ref(row, "activity", activity, activity_keys.seen, "Activity code")
        minutes = row.minutes("time")
        qty = row.money("qty")
        price = row.money("price")
        rate = row.money("rate", rate=True)
        value = row.money("value")
        billable = row.flag("billable", True)
        status = row.choice("status", SLIP_STATUSES, required=False) or "Unbilled"
        invoice = row.text("invoice") or None
        if kind == "Time" and minutes is None and "time" in row.present and not row.text("time"):
            row.problem("time", "A time slip needs time spent; enter h:mm or decimal hours")
        if status == "Billed" and not invoice:
            row.problem("invoice", "A billed slip needs an invoice number; add it or change the status")
        _check_ref(row, "invoice", invoice, invoice_keys.seen, "Invoice")
        if not row.failed and unique and kind and when:
            slip = StagedSlip(
                slip_id, kind, when, tk, matter, activity, row.text("desc"), minutes,
                qty, price, rate, value, billable, status, invoice,
            )
            computed = _computed_value(slip)
            if slip.value is None:
                if kind == "Expense" and computed is None:
                    row.problem("value", "An expense slip needs a value, or quantity and unit price")
                slip = _with_value(slip, computed)
            elif computed is not None and abs(computed - slip.value) > _TOLERANCE:
                row.problem(
                    "value",
                    f"The value {slip.value} differs from the calculated {computed}; check it",
                    "warning",
                )
            if not row.failed:
                slips.append(slip)

    payments: list[StagedPayment] = []
    payment_heads: dict[str, tuple[Date, str, Decimal]] = {}
    payment_pairs: set[tuple[str, str]] = set()
    applied_so_far: dict[str, Decimal] = {}
    for row in _load("payments.csv", _PAYMENTS, files, issues):
        pid = row.req("id")
        pdate = row.day("date", required=True)
        client = row.req("client")
        _check_ref(row, "client", client, client_keys.seen, "Client")
        method = row.choice("method", PAYMENT_METHODS)
        amount = row.money("amount", required=True)
        invoice = row.text("invoice") or None
        applied = row.money("applied")
        _check_ref(row, "invoice", invoice, invoice_keys.seen, "Invoice")
        if invoice and applied is None and not row.failed:
            row.problem("applied", "An application needs the amount applied")
        if applied is not None and not invoice:
            row.problem("invoice", "An amount applied needs the invoice number it was applied to")
        if pid and pdate and amount is not None:
            head = payment_heads.setdefault(pid, (pdate, client, amount))
            if head != (pdate, client, amount):
                row.problem("id", f"Payment '{pid}' has different date, client or amount on another row")
        if pid and invoice:
            if (pid, invoice) in payment_pairs:
                row.problem("invoice", f"Payment '{pid}' is applied to invoice '{invoice}' more than once")
            payment_pairs.add((pid, invoice))
        if invoice and applied is not None and invoice in invoice_totals and not row.failed:
            running = applied_so_far.get(invoice, ZERO) + applied
            applied_so_far[invoice] = running
            if running > invoice_totals[invoice]:
                row.problem(
                    "applied",
                    f"Payments applied to invoice '{invoice}' ({running}) exceed its total "
                    f"({invoice_totals[invoice]}); correct the amounts",
                )
        if not row.failed and pdate and method and amount is not None:
            payments.append(StagedPayment(
                pid, pdate, client, method, row.text("ref"), amount, invoice, applied,
            ))

    trust: list[StagedTrustTransaction] = []
    trust_keys = _Keys()
    trust_rows: list[tuple[StagedTrustTransaction, _Row]] = []
    for row in _load("trust.csv", _TRUST, files, issues):
        tid = row.req("id")
        unique = trust_keys.claim(row, "id", tid)
        tdate = row.day("date", required=True)
        matter = row.req("matter")
        _check_ref(row, "matter", matter, matter_keys.seen, "Matter")
        kind = row.choice("type", TRUST_TYPES)
        amount = row.money("amount", required=True)
        invoice = row.text("invoice") or None
        _check_ref(row, "invoice", invoice, invoice_keys.seen, "Invoice")
        if amount is not None and amount <= 0:
            row.problem("amount", "Trust amounts are always positive; the type sets the direction")
        if kind == "Applied to invoice" and not invoice:
            row.problem("invoice", "A trust application needs the invoice number it paid")
        if not row.failed and unique and tdate and kind and amount is not None:
            txn = StagedTrustTransaction(
                tid, tdate, matter, kind, row.text("method"), row.text("ref"), row.text("party"),
                amount, invoice, row.text("memo"),
            )
            trust.append(txn)
            trust_rows.append((txn, row))
    _check_trust_balances(trust_rows, issues)

    balances: list[StagedBalance] = []
    balance_keys = _Keys()
    for row in _load("balances.csv", _BALANCES, files, issues):
        matter = row.req("matter")
        unique = balance_keys.claim(row, "matter", matter)
        _check_ref(row, "matter", matter, matter_keys.seen, "Matter")
        t = row.money("time", required=True)
        e = row.money("exp", required=True)
        ar = row.money("ar", required=True)
        tr = row.money("trust", required=True)
        as_of = row.day("asof", required=True)
        figures = (t, e, ar, tr)
        if not row.failed and unique and as_of and None not in figures:
            assert t is not None and e is not None and ar is not None and tr is not None
            balances.append(StagedBalance(matter, t, e, ar, tr, as_of))

    return StagedImport(
        tuple(clients), tuple(matters), tuple(timekeepers), tuple(activities), tuple(slips),
        tuple(invoices), tuple(payments), tuple(trust), tuple(balances), issues,
    )


def _computed_value(slip: StagedSlip) -> Decimal | None:
    return _slip_value(_with_value(slip, None))


def _with_value(slip: StagedSlip, value: Decimal | None) -> StagedSlip:
    return StagedSlip(
        slip.slip_id, slip.kind, slip.date, slip.timekeeper, slip.matter, slip.activity,
        slip.description, slip.minutes, slip.quantity, slip.unit_price, slip.rate, value,
        slip.billable, slip.status, slip.invoice_number,
    )


def _check_trust_balances(
    entries: list[tuple[StagedTrustTransaction, _Row]], issues: list[Issue]
) -> None:
    """Walk each matter's trust account in date order (deposits first on a day)."""
    ordered = sorted(
        enumerate(entries),
        key=lambda item: (item[1][0].txn_date, 0 if item[1][0].kind == "Deposit" else 1, item[0]),
    )
    balances: dict[str, Decimal] = {}
    for _, (txn, row) in ordered:
        before = balances.get(txn.matter, ZERO)
        after = before + (txn.amount if txn.kind == "Deposit" else -txn.amount)
        balances[txn.matter] = after
        if before >= 0 > after:
            issues.append(Issue(
                row.name, row.number, "Amount", "error",
                f"This takes the trust balance of matter {txn.matter} below zero ({after}) "
                "on this date; check the amount, type and date",
            ))
