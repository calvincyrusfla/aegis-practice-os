"""LEDES 1998B writer, parser and validator tests. Pure Python: no database needed."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from aegis.billing.ledes import (
    FIELD_NAMES,
    LedesInvoice,
    LedesLine,
    clean_text,
    parse_ledes_1998b,
    validate_ledes_1998b,
    write_ledes_1998b,
)


def _fee(**kw: object) -> LedesLine:
    base: dict[str, object] = {
        "line_type": "F",
        "units": Decimal("1.5"),
        "unit_cost": Decimal("400.00"),
        "adjustment": Decimal("-60.00"),
        "total": Decimal("540.00"),
        "line_date": date(2026, 3, 4),
        "task_code": "L110",
        "activity_code": "A101",
        "timekeeper_id": "TW",
        "timekeeper_name": "Whitcombe, Thomas",
        "timekeeper_class": "PARTNER",
        "description": "Review the lease",
    }
    base.update(kw)
    return LedesLine(**base)  # type: ignore[arg-type]


def _invoices() -> list[LedesInvoice]:
    first = LedesInvoice(
        invoice_date=date(2026, 3, 31),
        invoice_number="INV-26-1187",
        client_id="CL-2026-0042",
        law_firm_matter_id="2026-0042-001",
        client_matter_id="CM-7",
        billing_start=date(2026, 3, 1),
        billing_end=date(2026, 3, 31),
        description="March services",
        law_firm_id="HW-LLP",
        lines=[
            _fee(),
            _fee(
                units=Decimal("2"),
                unit_cost=Decimal("250.00"),
                adjustment=Decimal("0.00"),
                total=Decimal("500.00"),
                timekeeper_id="DO",
                timekeeper_name="Okafor, Daniel",
                timekeeper_class="ASSOCIATE",
            ),
            LedesLine(
                line_type="E",
                units=Decimal("3"),
                unit_cost=Decimal("1.00"),
                adjustment=Decimal("0.00"),
                total=Decimal("3.00"),
                line_date=date(2026, 3, 5),
                expense_code="E101",
                description="Copies",
            ),
        ],
    )
    second = LedesInvoice(
        invoice_date=date(2026, 3, 31),
        invoice_number="INV-26-1188",
        client_id="CL-2026-0043",
        law_firm_matter_id="2026-0043-001",
        client_matter_id="",
        billing_start=date(2026, 3, 1),
        billing_end=date(2026, 3, 31),
        description="March services",
        law_firm_id="HW-LLP",
        lines=[
            _fee(
                units=Decimal("1"),
                unit_cost=Decimal("300.00"),
                adjustment=Decimal("0.00"),
                total=Decimal("300.00"),
                timekeeper_class="PARALEGAL",
            ),
            LedesLine(
                line_type="IF",
                units=Decimal("1"),
                unit_cost=Decimal("-30.00"),
                adjustment=Decimal("0.00"),
                total=Decimal("-30.00"),
                description="Courtesy discount",
            ),
        ],
    )
    return [first, second]


def _problems(text: str, **kw: bool) -> set[tuple[int, str]]:
    return {(p.line, p.field) for p in validate_ledes_1998b(text, **kw)}


def test_layout() -> None:
    text = write_ledes_1998b(_invoices())
    lines = text.split("\r\n")
    assert lines[0] == "LEDES1998B[]"
    assert lines[1] == "|".join(FIELD_NAMES) + "[]"
    assert len(FIELD_NAMES) == 24
    assert lines[-1] == ""
    data = lines[2:-1]
    assert len(data) == 5
    for row in data:
        assert row.endswith("[]")
        assert len(row[:-2].split("|")) == 24
    first = data[0][:-2].split("|")
    assert first[0] == "20260331"
    assert first[4] == "1043.00"
    assert first[10] == "1.5"
    assert first[11] == "-60.00"
    assert first[12] == "540.00"
    assert first[9] == "F"
    assert data[4][:-2].split("|")[4] == "270.00"


def test_two_invoice_file_round_trips_and_validates_clean() -> None:
    invoices = _invoices()
    text = write_ledes_1998b(invoices)
    assert validate_ledes_1998b(text) == []
    assert parse_ledes_1998b(text) == invoices


def test_unsupported_float_is_refused() -> None:
    inv = _invoices()[0]
    inv.lines[0].total = 540.0  # type: ignore[assignment]
    with pytest.raises(TypeError):
        write_ledes_1998b([inv])


def test_wrong_header_and_field_names() -> None:
    text = write_ledes_1998b(_invoices())
    bad = text.replace("LEDES1998B[]", "LEDES1998BI[]", 1)
    assert (1, "HEADER") in _problems(bad)
    bad = text.replace("CLIENT_ID", "CLIENT", 1)
    assert (2, "FIELD_NAMES") in _problems(bad)


def test_wrong_field_count_and_pipe_in_value() -> None:
    lines = write_ledes_1998b(_invoices()).split("\r\n")
    lines[3] = lines[3].replace("Review the lease", "Review|the lease")
    assert (4, "FIELD_COUNT") in _problems("\r\n".join(lines))


def test_brackets_in_value_and_missing_terminator() -> None:
    lines = write_ledes_1998b(_invoices()).split("\r\n")
    lines[2] = lines[2].replace("Review the lease", "Review [] lease")
    lines[3] = lines[3][:-2]
    found = _problems("\r\n".join(lines))
    assert (3, "[]") in found
    assert (4, "[]") in found


def test_bad_dates() -> None:
    lines = write_ledes_1998b(_invoices()).split("\r\n")
    lines[2] = lines[2].replace("20260331", "2026-03-31", 1)
    lines[3] = lines[3].replace("20260304", "20260230", 1)
    found = _problems("\r\n".join(lines))
    assert (3, "INVOICE_DATE") in found
    assert (4, "LINE_ITEM_DATE") in found


def test_totals_that_do_not_add_up() -> None:
    lines = write_ledes_1998b(_invoices()).split("\r\n")
    lines[2] = lines[2].replace("|1043.00|", "|1000.00|")
    found = validate_ledes_1998b("\r\n".join(lines))
    assert [(p.line, p.field) for p in found] == [(3, "INVOICE_TOTAL")]
    assert "1043.00" in found[0].message


def test_missing_codes_on_fee_lines() -> None:
    invoices = _invoices()
    invoices[0].lines[0].task_code = ""
    invoices[0].lines[1].activity_code = ""
    text = write_ledes_1998b(invoices)
    assert _problems(text) == {(3, "LINE_ITEM_TASK_CODE"), (4, "LINE_ITEM_ACTIVITY_CODE")}
    assert _problems(text, require_codes=False) == set()


def test_bad_amount_and_type() -> None:
    lines = write_ledes_1998b(_invoices()).split("\r\n")
    lines[2] = lines[2].replace("|540.00|", "|540|")
    lines[3] = lines[3].replace("|F|", "|X|", 1)
    found = _problems("\r\n".join(lines))
    assert (3, "LINE_ITEM_TOTAL") in found
    assert (4, "EXP/FEE/INV_ADJ_TYPE") in found


def test_classification_mapping() -> None:
    expected = {
        "PARTNER": "PT",
        "ASSOCIATE": "AS",
        "OF_COUNSEL": "OC",
        "PARALEGAL": "LA",
        "LAW_CLERK": "OT",
    }
    for name, code in expected.items():
        inv = _invoices()[1]
        inv.lines = [_fee(timekeeper_class=name, adjustment=Decimal("0.00"), total=Decimal("600.00"))]
        row = write_ledes_1998b([inv]).split("\r\n")[2][:-2].split("|")
        assert row[22] == code
        assert parse_ledes_1998b(write_ledes_1998b([inv]))[0].lines[0].timekeeper_class == name


def test_description_cleaning() -> None:
    assert clean_text("  a|b\r\nc\nd [] e[]  ") == "ab c d e"
    assert (
        clean_text("Draft motion | for judgment []\nsecond line")
        == "Draft motion for judgment second line"
    )
    inv = _invoices()[1]
    inv.description = "Line one\nLine | two []"
    text = write_ledes_1998b([inv])
    assert validate_ledes_1998b(text) == []
    assert parse_ledes_1998b(text)[0].description == "Line one Line two"


def test_parse_rejects_malformed_file() -> None:
    with pytest.raises(ValueError, match="Line 1"):
        parse_ledes_1998b("nonsense\r\n")
