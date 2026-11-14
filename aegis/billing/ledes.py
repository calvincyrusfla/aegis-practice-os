"""LEDES 1998B writer, parser and validator. Pure Python: no database, no float money."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from aegis.core.money import to_money

HEADER = "LEDES1998B[]"

FIELD_NAMES: tuple[str, ...] = (
    "INVOICE_DATE",
    "INVOICE_NUMBER",
    "CLIENT_ID",
    "LAW_FIRM_MATTER_ID",
    "INVOICE_TOTAL",
    "BILLING_START_DATE",
    "BILLING_END_DATE",
    "INVOICE_DESCRIPTION",
    "LINE_ITEM_NUMBER",
    "EXP/FEE/INV_ADJ_TYPE",
    "LINE_ITEM_NUMBER_OF_UNITS",
    "LINE_ITEM_ADJUSTMENT_AMOUNT",
    "LINE_ITEM_TOTAL",
    "LINE_ITEM_DATE",
    "LINE_ITEM_TASK_CODE",
    "LINE_ITEM_EXPENSE_CODE",
    "LINE_ITEM_ACTIVITY_CODE",
    "TIMEKEEPER_ID",
    "LINE_ITEM_DESCRIPTION",
    "LAW_FIRM_ID",
    "LINE_ITEM_UNIT_COST",
    "TIMEKEEPER_NAME",
    "TIMEKEEPER_CLASSIFICATION",
    "CLIENT_MATTER_ID",
)
FIELD_LINE = "|".join(FIELD_NAMES) + "[]"

LINE_TYPES = ("F", "E", "IF", "IE")

CLASS_CODES: dict[str, str] = {
    "PARTNER": "PT",
    "ASSOCIATE": "AS",
    "OF_COUNSEL": "OC",
    "PARALEGAL": "LA",
    "LAW_CLERK": "OT",
}
_CODE_TO_CLASS: dict[str, str] = {
    "PT": "PARTNER",
    "AS": "ASSOCIATE",
    "OC": "OF_COUNSEL",
    "LA": "PARALEGAL",
    "OT": "LAW_CLERK",
}

_AMOUNT_RE = re.compile(r"-?\d+\.\d{2}")
_UNITS_RE = re.compile(r"-?\d+(\.\d{1,2})?")
_DATE_RE = re.compile(r"\d{8}")
_UNIT_QUANTUM = Decimal("0.01")


@dataclass
class LedesLine:
    line_type: str  # F, E, IF or IE
    units: Decimal
    unit_cost: Decimal
    adjustment: Decimal  # the write-down as a negative number, 0.00 when none
    total: Decimal  # the amount after the adjustment
    line_date: date | None = None
    task_code: str = ""
    expense_code: str = ""
    activity_code: str = ""
    timekeeper_id: str = ""
    timekeeper_name: str = ""
    timekeeper_class: str = ""  # PARTNER, ASSOCIATE, OF_COUNSEL, PARALEGAL or LAW_CLERK
    description: str = ""


@dataclass
class LedesInvoice:
    invoice_date: date
    invoice_number: str
    client_id: str
    law_firm_matter_id: str
    client_matter_id: str
    billing_start: date
    billing_end: date
    description: str
    law_firm_id: str
    lines: list[LedesLine] = field(default_factory=list)


@dataclass(frozen=True)
class LedesProblem:
    line: int
    field: str
    message: str


def clean_text(value: str) -> str:
    """Make a value safe for a LEDES field: no '|' or '[]', newlines become spaces, trimmed."""
    text = re.sub(r"\r\n|\r|\n", " ", value or "")
    text = text.replace("|", "")
    while "[]" in text:
        text = text.replace("[]", "")
    return re.sub(r"\s+", " ", text).strip()


def _amount(value: Decimal | int | str) -> str:
    return f"{to_money(value):f}"


def _units(value: Decimal | int | str) -> str:
    if isinstance(value, float):
        raise TypeError("Use Decimal or str for units, never float")
    quantized = Decimal(value).quantize(_UNIT_QUANTUM, rounding=ROUND_HALF_UP)
    text = f"{quantized:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _date_text(value: date | None) -> str:
    return value.strftime("%Y%m%d") if value else ""


def _class_code(value: str) -> str:
    name = clean_text(value).upper()
    if not name:
        return ""
    if name in CLASS_CODES:
        return CLASS_CODES[name]
    if name in _CODE_TO_CLASS:
        return name
    return "OT"


def write_ledes_1998b(invoices: list[LedesInvoice]) -> str:
    """Write one or more invoices as a LEDES 1998B file with CRLF line endings."""
    out = [HEADER, FIELD_LINE]
    for inv in invoices:
        invoice_total = _amount(sum((to_money(ln.total) for ln in inv.lines), Decimal(0)))
        for number, ln in enumerate(inv.lines, start=1):
            values = [
                _date_text(inv.invoice_date),
                clean_text(inv.invoice_number),
                clean_text(inv.client_id),
                clean_text(inv.law_firm_matter_id),
                invoice_total,
                _date_text(inv.billing_start),
                _date_text(inv.billing_end),
                clean_text(inv.description),
                str(number),
                ln.line_type,
                _units(ln.units),
                _amount(ln.adjustment),
                _amount(ln.total),
                _date_text(ln.line_date),
                clean_text(ln.task_code),
                clean_text(ln.expense_code),
                clean_text(ln.activity_code),
                clean_text(ln.timekeeper_id),
                clean_text(ln.description),
                clean_text(inv.law_firm_id),
                _amount(ln.unit_cost),
                clean_text(ln.timekeeper_name),
                _class_code(ln.timekeeper_class),
                clean_text(inv.client_matter_id),
            ]
            out.append("|".join(values) + "[]")
    return "\r\n".join(out) + "\r\n"


def _split_lines(text: str) -> list[str]:
    lines = re.split(r"\r\n|\n", text)
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _valid_date(value: str) -> bool:
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError:
        return False
    return True


def validate_ledes_1998b(text: str, require_codes: bool = True) -> list[LedesProblem]:
    """Report every problem in a LEDES 1998B file, with line number and field name."""
    problems: list[LedesProblem] = []
    lines = _split_lines(text)

    def add(line: int, field_name: str, message: str) -> None:
        problems.append(LedesProblem(line, field_name, message))

    if not lines or lines[0] != HEADER:
        add(1, "HEADER", f"The first line must be exactly {HEADER}.")
    if len(lines) < 2 or lines[1] != FIELD_LINE:
        add(2, "FIELD_NAMES", "The second line must list the 24 field names in the standard order.")

    index = {name: i for i, name in enumerate(FIELD_NAMES)}
    rows: list[tuple[int, list[str]]] = []
    for number, raw in enumerate(lines[2:], start=3):
        if raw == "":
            add(number, "LINE", "This line is blank. Remove it.")
            continue
        if not raw.endswith("[]"):
            add(number, "[]", "The line must end with [].")
            body = raw
        else:
            body = raw[:-2]
        if "[]" in body:
            add(number, "[]", "A value contains [], which is not allowed. Remove it from the text.")
        parts = body.split("|")
        if len(parts) != len(FIELD_NAMES):
            add(
                number,
                "FIELD_COUNT",
                f"The line has {len(parts)} fields but 24 are required. "
                "A | inside a value can cause this.",
            )
            continue
        rows.append((number, parts))

    sums: dict[str, Decimal] = {}
    for _, parts in rows:
        total = parts[index["LINE_ITEM_TOTAL"]]
        if _AMOUNT_RE.fullmatch(total):
            number_key = parts[index["INVOICE_NUMBER"]]
            sums[number_key] = sums.get(number_key, Decimal(0)) + Decimal(total)

    for number, parts in rows:
        def get(name: str, parts: list[str] = parts) -> str:
            return parts[index[name]]

        for name in ("INVOICE_DATE", "BILLING_START_DATE", "BILLING_END_DATE"):
            if not _valid_date(get(name)):
                add(number, name, f"{name} must be a real date written as YYYYMMDD.")
        item_date = get("LINE_ITEM_DATE")
        line_type = get("EXP/FEE/INV_ADJ_TYPE")
        if item_date == "" and line_type in ("F", "E"):
            add(number, "LINE_ITEM_DATE", "LINE_ITEM_DATE is required on fee and expense lines.")
        elif item_date != "" and not _valid_date(item_date):
            add(number, "LINE_ITEM_DATE", "LINE_ITEM_DATE must be a real date written as YYYYMMDD.")

        for name in (
            "INVOICE_TOTAL",
            "LINE_ITEM_ADJUSTMENT_AMOUNT",
            "LINE_ITEM_TOTAL",
            "LINE_ITEM_UNIT_COST",
        ):
            if not _AMOUNT_RE.fullmatch(get(name)):
                add(number, name, f"{name} must be a number with two decimals, such as 125.00.")
        if not _UNITS_RE.fullmatch(get("LINE_ITEM_NUMBER_OF_UNITS")):
            add(
                number,
                "LINE_ITEM_NUMBER_OF_UNITS",
                "LINE_ITEM_NUMBER_OF_UNITS must be a number with at most two decimals.",
            )
        if not get("INVOICE_NUMBER"):
            add(number, "INVOICE_NUMBER", "INVOICE_NUMBER is required.")
        if line_type not in LINE_TYPES:
            add(number, "EXP/FEE/INV_ADJ_TYPE", "The type must be F, E, IF or IE.")

        classification = get("TIMEKEEPER_CLASSIFICATION")
        if classification and classification not in _CODE_TO_CLASS:
            add(number, "TIMEKEEPER_CLASSIFICATION", "The classification must be PT, AS, OC, LA or OT.")

        if require_codes:
            if line_type == "F":
                if not get("LINE_ITEM_TASK_CODE"):
                    add(number, "LINE_ITEM_TASK_CODE", "A fee line needs a task code.")
                if not get("LINE_ITEM_ACTIVITY_CODE"):
                    add(number, "LINE_ITEM_ACTIVITY_CODE", "A fee line needs an activity code.")
            elif line_type == "E" and not get("LINE_ITEM_EXPENSE_CODE"):
                add(number, "LINE_ITEM_EXPENSE_CODE", "An expense line needs an expense code.")

        invoice_total = get("INVOICE_TOTAL")
        expected = sums.get(get("INVOICE_NUMBER"))
        total_ok = _AMOUNT_RE.fullmatch(invoice_total) is not None
        if expected is not None and total_ok and Decimal(invoice_total) != expected:
            add(
                number,
                "INVOICE_TOTAL",
                f"INVOICE_TOTAL is {invoice_total} but the line totals add up to {expected:.2f}.",
            )
    return problems


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def parse_ledes_1998b(text: str) -> list[LedesInvoice]:
    """Read a LEDES 1998B file back into invoices. Raises ValueError if it is malformed."""
    problems = validate_ledes_1998b(text, require_codes=False)
    if problems:
        first = problems[0]
        raise ValueError(f"Line {first.line}, {first.field}: {first.message}")

    index = {name: i for i, name in enumerate(FIELD_NAMES)}
    invoices: dict[str, LedesInvoice] = {}
    for raw in _split_lines(text)[2:]:
        parts = raw[:-2].split("|")

        def get(name: str, parts: list[str] = parts) -> str:
            return parts[index[name]]

        key = get("INVOICE_NUMBER")
        invoice = invoices.get(key)
        if invoice is None:
            invoice = LedesInvoice(
                invoice_date=_parse_date(get("INVOICE_DATE")),
                invoice_number=key,
                client_id=get("CLIENT_ID"),
                law_firm_matter_id=get("LAW_FIRM_MATTER_ID"),
                client_matter_id=get("CLIENT_MATTER_ID"),
                billing_start=_parse_date(get("BILLING_START_DATE")),
                billing_end=_parse_date(get("BILLING_END_DATE")),
                description=get("INVOICE_DESCRIPTION"),
                law_firm_id=get("LAW_FIRM_ID"),
            )
            invoices[key] = invoice
        item_date = get("LINE_ITEM_DATE")
        invoice.lines.append(
            LedesLine(
                line_type=get("EXP/FEE/INV_ADJ_TYPE"),
                units=Decimal(get("LINE_ITEM_NUMBER_OF_UNITS")),
                unit_cost=Decimal(get("LINE_ITEM_UNIT_COST")),
                adjustment=Decimal(get("LINE_ITEM_ADJUSTMENT_AMOUNT")),
                total=Decimal(get("LINE_ITEM_TOTAL")),
                line_date=_parse_date(item_date) if item_date else None,
                task_code=get("LINE_ITEM_TASK_CODE"),
                expense_code=get("LINE_ITEM_EXPENSE_CODE"),
                activity_code=get("LINE_ITEM_ACTIVITY_CODE"),
                timekeeper_id=get("TIMEKEEPER_ID"),
                timekeeper_name=get("TIMEKEEPER_NAME"),
                timekeeper_class=_CODE_TO_CLASS.get(get("TIMEKEEPER_CLASSIFICATION"), ""),
                description=get("LINE_ITEM_DESCRIPTION"),
            )
        )
    return list(invoices.values())
