"""Timeslips export parser and validator: one small inline CSV set per rule. Synthetic data only."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from aegis.migration.samples import CUTOVER, build_sample
from aegis.migration.timeslips import Issue, StagedImport, parse_export

CLIENTS = "Client Nickname,Full Name,Client Type\nACME,Acme Supply Co.,Organization\n"
MATTERS = (
    "Matter Nickname,Client Nickname,Matter Title,Billing Arrangement,Open Date,"
    "Responsible Timekeeper\nACME-1,ACME,Contract dispute,Hourly,01/05/2026,AB\n"
)
TIMEKEEPERS = "Timekeeper Nickname,Full Name,Default Hourly Rate,Active\nAB,Alex Brook,$250.00,Y\n"
ACTIVITIES = "Activity Code,Description\nRES,Research\n"
SLIP_HEAD = (
    "Slip ID,Type,Date,Timekeeper Nickname,Matter Nickname,Activity Code,Time Spent,Quantity,"
    "Unit Price,Rate,Value,Billable,Status,Invoice Number\n"
)
SLIPS = (
    SLIP_HEAD
    + "S1,Time,01/10/2026,AB,ACME-1,RES,1:30,,,250.00,375.00,Y,Billed,INV-1\n"
    + "S2,Expense,01/11/2026,AB,ACME-1,,,2,12.50,,25.00,Y,Unbilled,\n"
    + "S3,Time,02/01/2026,AB,ACME-1,RES,0.5,,,250,125.00,Y,Unbilled,\n"
)
INVOICE_HEAD = "Invoice Number,Invoice Date,Matter Nickname,Fees,Costs,Adjustments,Total,Status\n"
INVOICES = INVOICE_HEAD + "INV-1,01/31/2026,ACME-1,375.00,0.00,0.00,375.00,Open\n"
PAYMENT_HEAD = "Payment ID,Date,Client Nickname,Method,Reference,Amount,Invoice Number,Amount Applied\n"
PAYMENTS = PAYMENT_HEAD + 'P1,02/10/2026,ACME,Check,1001,"$100.00",INV-1,100.00\n'
TRUST_HEAD = (
    "Transaction ID,Date,Matter Nickname,Type,Method,Reference,Payor or Payee,Amount,"
    "Invoice Number,Memo\n"
)
TRUST = (
    TRUST_HEAD
    + 'T1,01/06/2026,ACME-1,Deposit,Wire,W1,Acme,"1,000.00",,Retainer\n'
    + "T2,02/20/2026,ACME-1,Disbursement,Check,C1,Court,200.00,,Filing\n"
)
BAL_HEAD = "Matter Nickname,Unbilled Time Value,Unbilled Expense Value,A/R Balance,Trust Balance,As Of Date\n"
BALANCES = BAL_HEAD + "ACME-1,125.00,25.00,275.00,800.00,03/01/2026\n"


def export(**overrides: str | bytes | None) -> dict[str, bytes]:
    texts: dict[str, str | bytes | None] = {
        "clients": CLIENTS, "matters": MATTERS, "timekeepers": TIMEKEEPERS,
        "activities": ACTIVITIES, "slips": SLIPS, "invoices": INVOICES,
        "payments": PAYMENTS, "trust": TRUST, "balances": BALANCES,
    }
    texts.update(overrides)
    files: dict[str, bytes] = {}
    for key, value in texts.items():
        if value is None:
            continue
        files[f"{key}.csv"] = value if isinstance(value, bytes) else value.encode("utf-8")
    return files


def find(result: StagedImport, file: str, text: str = "", severity: str = "error") -> list[Issue]:
    return [
        i for i in result.issues
        if i.file == file and i.severity == severity and text.casefold() in i.message.casefold()
    ]


def test_clean_export_has_no_issues_and_stages_everything() -> None:
    result = parse_export(export())
    assert result.issues == []
    assert len(result.clients) == 1
    assert len(result.matters) == 1
    assert len(result.timekeepers) == 1
    assert len(result.activities) == 1
    assert len(result.slips) == 3
    assert len(result.invoices) == 1
    assert len(result.payments) == 1
    assert len(result.trust_transactions) == 2
    assert len(result.balances) == 1
    assert result.trust_transactions[0].amount == Decimal("1000.00")
    assert result.timekeepers[0].hourly_rate == Decimal("250.0000")


def test_durations_become_integer_minutes() -> None:
    result = parse_export(export())
    assert [s.minutes for s in result.slips] == [90, None, 30]
    assert result.slips[0].date == date(2026, 1, 10)


def test_decimal_hours_round_half_up_to_minutes() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,RES,0.0125,,,250,,Y,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert result.slips[0].minutes == 1  # 0.75 minutes rounds to 1


def test_bad_duration_is_an_issue() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,RES,1:75,,,250,,Y,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert find(result, "slips.csv", "duration")
    assert result.slips == ()


def test_time_slip_without_time_is_an_issue() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,RES,,,,250,,Y,Unbilled,\n"
    assert find(parse_export(export(slips=slips)), "slips.csv", "needs time spent")


def test_money_formats() -> None:
    inv = INVOICE_HEAD + 'INV-1,01/31/2026,ACME-1,"$1,000.00",$0,"($50.00)","$950.00",Open\n'
    result = parse_export(export(invoices=inv, slips=SLIP_HEAD, payments=PAYMENT_HEAD))
    assert [i for i in result.issues if i.file == "invoices.csv"] == []
    assert result.invoices[0].adjustments == Decimal("-50.00")
    assert result.invoices[0].fees == Decimal("1000.00")


def test_bad_money_is_an_issue() -> None:
    inv = INVOICE_HEAD + "INV-1,01/31/2026,ACME-1,abc,0,0,10.00,Open\n"
    result = parse_export(export(invoices=inv))
    assert find(result, "invoices.csv", "valid amount")
    assert result.invoices == ()


def test_bad_dates_are_issues() -> None:
    slips = SLIP_HEAD + "S1,Time,2026-01-10,AB,ACME-1,RES,1:00,,,250,,Y,Unbilled,\n"
    slips += "S2,Time,02/30/2026,AB,ACME-1,RES,1:00,,,250,,Y,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert len(find(result, "slips.csv", "date")) == 2


def test_bad_flag_is_an_issue_and_blank_optional_fields_are_fine() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,,1:00,,,250,,maybe,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert find(result, "slips.csv", "Y or N")
    ok = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,,1:00,,,250,,,,\n"
    good = parse_export(export(slips=ok, invoices=INVOICE_HEAD, payments=PAYMENT_HEAD))
    assert good.slips[0].billable is True
    assert good.slips[0].status == "Unbilled"
    assert good.slips[0].activity is None
    assert good.slips[0].value == Decimal("250.00")


def test_utf8_bom_and_windows_1252() -> None:
    bom = ("﻿" + CLIENTS).encode("utf-8")
    assert parse_export(export(clients=bom)).clients[0].nickname == "ACME"
    cp = "Client Nickname,Full Name,Client Type\nACME,Café Rondé,Organization\n"
    result = parse_export(export(clients=cp.encode("cp1252")))
    assert result.clients[0].full_name == "Café Rondé"
    assert result.issues == []


def test_header_names_ignore_case_spaces_and_punctuation() -> None:
    clients = "client_nickname,FULL NAME,client-type\nACME,Acme,Individual\n"
    result = parse_export(export(clients=clients))
    assert result.clients[0].client_type == "Individual"


def test_missing_file_and_column() -> None:
    result = parse_export(export(trust=None, clients="Full Name,Client Type\nAcme,Individual\n"))
    assert find(result, "trust.csv", "missing")
    assert find(result, "clients.csv", "Client Nickname")


def test_garbage_never_raises() -> None:
    result = parse_export({"slips.csv": b"\x00\xff\xfe\n,,,\n", "clients.csv": b""})
    assert result.issues


def test_duplicate_keys() -> None:
    clients = CLIENTS + "ACME,Acme Again,Individual\n"
    result = parse_export(export(clients=clients))
    assert find(result, "clients.csv", "more than once")
    assert len(result.clients) == 1
    trust = TRUST + "T1,03/01/2026,ACME-1,Deposit,Wire,W2,Acme,5.00,,\n"
    assert find(parse_export(export(trust=trust)), "trust.csv", "more than once")


def test_unknown_references() -> None:
    matters = MATTERS + "X-1,NOBODY,Title,Hourly,01/05/2026,ZZ\n"
    result = parse_export(export(matters=matters))
    assert find(result, "matters.csv", "Client 'NOBODY'")
    assert find(result, "matters.csv", "Timekeeper 'ZZ'")
    slips = SLIP_HEAD + "S1,Time,01/10/2026,QQ,NOPE,XXX,1:00,,,250,,Y,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert find(result, "slips.csv", "Timekeeper 'QQ'")
    assert find(result, "slips.csv", "Matter 'NOPE'")
    assert find(result, "slips.csv", "Activity code 'XXX'")
    pay = PAYMENT_HEAD + "P1,02/10/2026,NOBODY,Check,1,10.00,INV-9,10.00\n"
    result = parse_export(export(payments=pay))
    assert find(result, "payments.csv", "Client 'NOBODY'")
    assert find(result, "payments.csv", "Invoice 'INV-9'")


def test_slip_value_mismatch_is_a_warning() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,RES,1:00,,,250,251.00,Y,Unbilled,\n"
    slips += "S2,Time,01/11/2026,AB,ACME-1,RES,1:00,,,250,250.01,Y,Unbilled,\n"
    result = parse_export(export(slips=slips))
    assert len(find(result, "slips.csv", "differs", "warning")) == 1
    assert len(result.slips) == 2


def test_billed_slip_needs_invoice_number() -> None:
    slips = SLIP_HEAD + "S1,Time,01/10/2026,AB,ACME-1,RES,1:00,,,250,250.00,Y,Billed,\n"
    assert find(parse_export(export(slips=slips)), "slips.csv", "needs an invoice number")


def test_invoice_total_must_match_parts() -> None:
    inv = INVOICE_HEAD + "INV-1,01/31/2026,ACME-1,375.00,10.00,0.00,375.00,Open\n"
    result = parse_export(export(invoices=inv))
    assert find(result, "invoices.csv", "does not equal")


def test_payment_applications_cannot_exceed_invoice_total() -> None:
    pay = PAYMENT_HEAD + "P1,02/10/2026,ACME,Check,1,300.00,INV-1,300.00\n"
    pay += "P2,02/11/2026,ACME,ACH,2,100.00,INV-1,100.00\n"
    result = parse_export(export(payments=pay))
    errors = find(result, "payments.csv", "exceed")
    assert len(errors) == 1
    assert errors[0].row == 3


def test_split_payment_across_invoices() -> None:
    inv = INVOICES + "INV-2,02/01/2026,ACME-1,50.00,0,0,50.00,Open\n"
    pay = PAYMENT_HEAD + "P1,02/10/2026,ACME,Check,1,150.00,INV-1,100.00\n"
    pay += "P1,02/10/2026,ACME,Check,1,150.00,INV-2,50.00\n"
    result = parse_export(export(invoices=inv, payments=pay))
    assert result.issues == []
    assert len(result.payments) == 2


def test_trust_balance_cannot_go_below_zero_in_date_order() -> None:
    trust = TRUST_HEAD
    trust += "T1,01/06/2026,ACME-1,Deposit,Wire,,Acme,100.00,,\n"
    trust += "T2,01/20/2026,ACME-1,Disbursement,Check,,Court,150.00,,\n"
    trust += "T3,01/10/2026,ACME-1,Deposit,Wire,,Acme,100.00,,\n"
    result = parse_export(export(trust=trust))
    assert result.issues == []  # in date order: 100, 200, then 50
    trust += "T4,01/25/2026,ACME-1,Refund,Check,,Acme,60.00,,\n"
    errors = find(parse_export(export(trust=trust)), "trust.csv", "below zero")
    assert len(errors) == 1
    assert errors[0].row == 5


def test_trust_application_needs_invoice_and_amount_positive() -> None:
    trust = TRUST_HEAD
    trust += "T1,01/06/2026,ACME-1,Deposit,Wire,,Acme,100.00,,\n"
    trust += "T2,01/07/2026,ACME-1,Applied to invoice,Trust,,,10.00,,\n"
    trust += "T3,01/08/2026,ACME-1,Disbursement,Check,,Court,-5.00,,\n"
    result = parse_export(export(trust=trust))
    assert find(result, "trust.csv", "needs the invoice number")
    assert find(result, "trust.csv", "always positive")


def test_balances_row_for_unknown_matter() -> None:
    bal = BALANCES + "GHOST,0,0,0,0,03/01/2026\n"
    result = parse_export(export(balances=bal))
    assert find(result, "balances.csv", "Matter 'GHOST'")
    assert len(result.balances) == 1


def test_implied_balances_tie_out_with_balances_file() -> None:
    result = parse_export(export())
    implied = result.implied_balances(date(2026, 3, 1))["ACME-1"]
    control = result.balances[0]
    assert implied.unbilled_time == control.unbilled_time == Decimal("125.00")
    assert implied.unbilled_expenses == control.unbilled_expenses == Decimal("25.00")
    assert implied.ar_balance == control.ar_balance == Decimal("275.00")
    assert implied.trust_balance == control.trust_balance == Decimal("800.00")


def test_implied_balances_respect_cutover_date() -> None:
    result = parse_export(export())
    early = result.implied_balances(date(2026, 1, 31))["ACME-1"]
    assert early.unbilled_time == Decimal("0.00")
    assert early.unbilled_expenses == Decimal("25.00")
    assert early.ar_balance == Decimal("375.00")
    assert early.trust_balance == Decimal("1000.00")


def test_hold_slips_count_as_unbilled() -> None:
    slips = SLIPS.replace("S3,Time,02/01/2026,AB,ACME-1,RES,0.5,,,250,125.00,Y,Unbilled,",
                          "S3,Time,02/01/2026,AB,ACME-1,RES,0.5,,,250,125.00,Y,Hold,")
    result = parse_export(export(slips=slips))
    assert result.slips[2].status == "Hold"
    assert result.implied_balances(date(2026, 3, 1))["ACME-1"].unbilled_time == Decimal("125.00")


@pytest.mark.parametrize("seed", [7, 11, 2026])
def test_sample_implied_balances_equal_balances_file(seed: int) -> None:
    files = {name: text.encode("utf-8") for name, text in build_sample(seed).items()}
    result = parse_export(files)
    implied = result.implied_balances(CUTOVER)
    assert result.balances
    for control in result.balances:
        got = implied[control.matter]
        assert control.as_of == CUTOVER
        assert (got.unbilled_time, got.unbilled_expenses, got.ar_balance, got.trust_balance) == (
            control.unbilled_time, control.unbilled_expenses, control.ar_balance, control.trust_balance
        ), control.matter
