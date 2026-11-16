"""Synthetic Timeslips sample files: shape, internal consistency and determinism."""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path

import pytest

from aegis.core.money import amount_for_minutes, line_amount
from aegis.demo.names import RESERVED_NAMES
from aegis.migration.samples import (
    BAD_DATE,
    CUTOVER,
    FILE_COLUMNS,
    FILENAMES,
    UNKNOWN_MATTER,
    build_sample,
)

Row = dict[str, str]


@cache
def _sample(seed: int = 2026, with_errors: bool = False) -> dict[str, str]:
    return build_sample(seed, with_errors)


def _rows(name: str, seed: int = 2026, with_errors: bool = False) -> list[Row]:
    return list(csv.DictReader(io.StringIO(_sample(seed, with_errors)[name])))


def _day(text: str) -> date:
    return datetime.strptime(text, "%m/%d/%Y").date()


def _minutes(text: str) -> int:
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def test_files_and_headers() -> None:
    files = _sample()
    assert tuple(files) == FILENAMES
    assert len(FILENAMES) == 9
    for name, text in files.items():
        header = next(csv.reader(io.StringIO(text)))
        assert tuple(header) == FILE_COLUMNS[name]


def test_counts_and_fictional_data() -> None:
    assert len(_rows("timekeepers.csv")) == 6
    clients = _rows("clients.csv")
    assert len(clients) == 25
    assert len(_rows("matters.csv")) == 40
    assert 4500 <= len(_rows("slips.csv")) <= 7500
    reserved = {name.casefold() for name in RESERVED_NAMES}
    for client in clients:
        assert client["Email"].endswith("@example.com")
        assert client["Phone"].startswith("(555) 555-01")
        assert client["State"] == "WM"
        assert client["Full Name"].casefold() not in reserved
    for timekeeper in _rows("timekeepers.csv"):
        assert timekeeper["Full Name"].casefold() not in reserved
    for name in ("clients.csv", "matters.csv", "timekeepers.csv", "slips.csv", "invoices.csv"):
        keys = [row[FILE_COLUMNS[name][0]] for row in _rows(name)]
        assert len(keys) == len(set(keys)), name


def test_deterministic_for_a_seed() -> None:
    assert build_sample(7) == build_sample(7)
    assert build_sample(7) != build_sample(8)


@pytest.mark.parametrize("seed", [1, 2, 3, 42, 99])
def test_other_seeds_build(seed: int) -> None:
    files = build_sample(seed)
    slips = list(csv.DictReader(io.StringIO(files["slips.csv"])))
    assert 4500 <= len(slips) <= 7500
    for row in csv.DictReader(io.StringIO(files["balances.csv"])):
        assert Decimal(row["A/R Balance"]) >= 0 and Decimal(row["Trust Balance"]) >= 0


def test_references_and_slip_values() -> None:
    clients = {row["Client Nickname"] for row in _rows("clients.csv")}
    matters = {row["Matter Nickname"]: row for row in _rows("matters.csv")}
    timekeepers = {row["Timekeeper Nickname"] for row in _rows("timekeepers.csv")}
    activities = {row["Activity Code"] for row in _rows("activities.csv")}
    invoices = {row["Invoice Number"]: row for row in _rows("invoices.csv")}
    assert all(row["Client Nickname"] in clients for row in matters.values())
    statuses: Counter[str] = Counter()
    latest = max(_day(row["Date"]) for row in _rows("slips.csv"))
    for slip in _rows("slips.csv"):
        assert slip["Matter Nickname"] in matters
        assert slip["Timekeeper Nickname"] in timekeepers
        assert slip["Activity Code"] in activities
        value = Decimal(slip["Value"])
        if slip["Type"] == "Time":
            assert value == amount_for_minutes(_minutes(slip["Time Spent"]), Decimal(slip["Rate"]))
        else:
            assert slip["Type"] == "Expense"
            assert value == line_amount(slip["Quantity"], slip["Unit Price"])
        statuses[slip["Status"]] += 1
        if slip["Status"] == "Billed":
            invoice = invoices[slip["Invoice Number"]]
            assert invoice["Matter Nickname"] == slip["Matter Nickname"]
            assert invoice["Status"] != "Void"
            assert _day(invoice["Invoice Date"]) >= _day(slip["Date"])
        else:
            assert slip["Invoice Number"] == ""
    assert statuses["Hold"] > 0 and statuses["Unbilled"] > 0 and statuses["Billed"] > 0
    assert latest <= CUTOVER
    assert (latest.year, latest.month) == (2026, 9)


def test_no_rows_after_the_cutover() -> None:
    dated = (
        ("slips.csv", "Date"),
        ("invoices.csv", "Invoice Date"),
        ("payments.csv", "Date"),
        ("trust.csv", "Date"),
    )
    for seed in (7, 2026):
        for name, column in dated:
            rows = _rows(name, seed)
            assert rows, name
            assert all(_day(row[column]) <= CUTOVER for row in rows), (seed, name)


def test_invoices_add_up() -> None:
    matters = {row["Matter Nickname"]: row for row in _rows("matters.csv")}
    fees: defaultdict[str, Decimal] = defaultdict(Decimal)
    costs: defaultdict[str, Decimal] = defaultdict(Decimal)
    for slip in _rows("slips.csv"):
        if slip["Status"] == "Billed" and slip["Billable"] == "Y":
            target = fees if slip["Type"] == "Time" else costs
            target[slip["Invoice Number"]] += Decimal(slip["Value"])
    applied: defaultdict[str, Decimal] = defaultdict(Decimal)
    for payment in _rows("payments.csv"):
        applied[payment["Invoice Number"]] += Decimal(payment["Amount Applied"])
    voids = 0
    for invoice in _rows("invoices.csv"):
        number = invoice["Invoice Number"]
        total = Decimal(invoice["Total"])
        adjustments = Decimal(invoice["Adjustments"])
        assert total == Decimal(invoice["Fees"]) + Decimal(invoice["Costs"]) + adjustments
        assert adjustments <= 0
        if invoice["Status"] == "Void":
            voids += 1
            assert fees[number] == 0 and costs[number] == 0 and applied[number] == 0
            continue
        assert Decimal(invoice["Costs"]) == costs[number]
        if matters[invoice["Matter Nickname"]]["Billing Arrangement"] == "Flat fee":
            assert Decimal(invoice["Fees"]) >= fees[number]
        else:
            assert Decimal(invoice["Fees"]) == fees[number]
        assert applied[number] <= total
        assert (invoice["Status"] == "Paid") == (applied[number] == total)
    assert voids == 1
    statuses = Counter(row["Status"] for row in _rows("invoices.csv"))
    assert statuses["Open"] > 0 and statuses["Paid"] > 0


def test_payments_and_trust_are_consistent() -> None:
    clients_by_matter = {row["Matter Nickname"]: row["Client Nickname"] for row in _rows("matters.csv")}
    invoices = {row["Invoice Number"]: row for row in _rows("invoices.csv")}
    trust = {row["Transaction ID"]: row for row in _rows("trust.csv")}
    totals: dict[str, Decimal] = {}
    for payment in _rows("payments.csv"):
        invoice = invoices[payment["Invoice Number"]]
        assert clients_by_matter[invoice["Matter Nickname"]] == payment["Client Nickname"]
        days = (_day(payment["Date"]) - _day(invoice["Invoice Date"])).days
        assert days >= 3
        totals[payment["Payment ID"]] = totals.get(payment["Payment ID"], Decimal(0)) + Decimal(
            payment["Amount Applied"]
        )
        if payment["Method"] == "Trust":
            txn = trust[payment["Reference"]]
            assert txn["Type"] == "Applied to invoice"
            assert txn["Invoice Number"] == payment["Invoice Number"]
            assert Decimal(txn["Amount"]) == Decimal(payment["Amount Applied"])
    for payment in _rows("payments.csv"):
        assert Decimal(payment["Amount"]) == totals[payment["Payment ID"]]
    applications = [t for t in trust.values() if t["Type"] == "Applied to invoice"]
    trust_payments = [p for p in _rows("payments.csv") if p["Method"] == "Trust"]
    assert applications and len(applications) == len(trust_payments)

    balances: dict[str, Decimal] = {}
    for txn in sorted(trust.values(), key=lambda t: (_day(t["Date"]), t["Transaction ID"])):
        amount = Decimal(txn["Amount"])
        assert amount > 0
        sign = 1 if txn["Type"] == "Deposit" else -1
        balance = balances.get(txn["Matter Nickname"], Decimal(0)) + sign * amount
        assert balance >= 0
        balances[txn["Matter Nickname"]] = balance


def test_balances_equal_what_the_files_imply() -> None:
    invoices = {row["Invoice Number"]: row for row in _rows("invoices.csv")}
    unbilled_time: defaultdict[str, Decimal] = defaultdict(Decimal)
    unbilled_expense: defaultdict[str, Decimal] = defaultdict(Decimal)
    for slip in _rows("slips.csv"):
        if slip["Billable"] != "Y" or _day(slip["Date"]) > CUTOVER:
            continue
        number = slip["Invoice Number"]
        if number and _day(invoices[number]["Invoice Date"]) <= CUTOVER:
            continue
        target = unbilled_time if slip["Type"] == "Time" else unbilled_expense
        target[slip["Matter Nickname"]] += Decimal(slip["Value"])
    ar: defaultdict[str, Decimal] = defaultdict(Decimal)
    for invoice in invoices.values():
        if invoice["Status"] != "Void" and _day(invoice["Invoice Date"]) <= CUTOVER:
            ar[invoice["Matter Nickname"]] += Decimal(invoice["Total"])
    for payment in _rows("payments.csv"):
        if _day(payment["Date"]) <= CUTOVER:
            matter = invoices[payment["Invoice Number"]]["Matter Nickname"]
            ar[matter] -= Decimal(payment["Amount Applied"])
    trust: defaultdict[str, Decimal] = defaultdict(Decimal)
    for txn in _rows("trust.csv"):
        if _day(txn["Date"]) <= CUTOVER:
            sign = 1 if txn["Type"] == "Deposit" else -1
            trust[txn["Matter Nickname"]] += sign * Decimal(txn["Amount"])

    balances = _rows("balances.csv")
    assert [row["Matter Nickname"] for row in balances] == [
        row["Matter Nickname"] for row in _rows("matters.csv")
    ]
    for row in balances:
        matter = row["Matter Nickname"]
        assert _day(row["As Of Date"]) == CUTOVER == date(2026, 9, 30)
        assert Decimal(row["Unbilled Time Value"]) == unbilled_time[matter]
        assert Decimal(row["Unbilled Expense Value"]) == unbilled_expense[matter]
        assert Decimal(row["A/R Balance"]) == ar[matter]
        assert Decimal(row["Trust Balance"]) == trust[matter]
        assert Decimal(row["A/R Balance"]) >= 0 and Decimal(row["Trust Balance"]) >= 0
    assert sum(1 for row in balances if Decimal(row["A/R Balance"]) > 0) > 0
    assert sum(1 for row in balances if Decimal(row["Trust Balance"]) > 0) > 0
    assert sum(1 for row in balances if Decimal(row["Unbilled Time Value"]) > 0) > 0


def test_with_errors_adds_the_documented_rows() -> None:
    clean = _sample()
    dirty = _sample(2026, True)
    for name in FILENAMES:
        if name not in ("slips.csv", "clients.csv"):
            assert dirty[name] == clean[name]
    assert dirty["slips.csv"].startswith(clean["slips.csv"])
    assert dirty["clients.csv"].startswith(clean["clients.csv"])
    extra = _rows("slips.csv", 2026, True)[len(_rows("slips.csv")) :]
    assert len(extra) == 3
    assert extra[0]["Matter Nickname"] == UNKNOWN_MATTER
    assert extra[1]["Date"] == BAD_DATE
    mismatch = extra[2]
    expected = amount_for_minutes(_minutes(mismatch["Time Spent"]), Decimal(mismatch["Rate"]))
    assert Decimal(mismatch["Value"]) != expected
    keys = Counter(row["Client Nickname"] for row in _rows("clients.csv", 2026, True))
    assert [key for key, count in keys.items() if count > 1] == [_rows("clients.csv")[0]["Client Nickname"]]


def test_command_writes_the_files(tmp_path: Path) -> None:
    pytest.importorskip("sqlalchemy")
    from aegis.__main__ import main

    target = tmp_path / "out"
    assert main(["migration", "sample", str(target), "--seed", "11", "--with-errors"]) == 0
    assert sorted(path.name for path in target.iterdir()) == sorted(FILENAMES)
    expected = build_sample(11, with_errors=True)
    for name in FILENAMES:
        assert (target / name).read_bytes().decode("utf-8") == expected[name]
