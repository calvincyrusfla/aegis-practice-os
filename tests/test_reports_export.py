"""Report model and CSV/PDF export tests. Synthetic data only (fictional firm and people)."""

from __future__ import annotations

import base64
import csv
import io
import re
import zlib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from aegis.reports import Column, ReportFilters, ReportResult, format_cell, raw_cell, to_csv, to_pdf

D = Decimal
TK_ID = UUID("01923456-7890-7abc-8def-0123456789ab")
FIRM = "Harrow & Finch LLP"

COLUMNS = (
    Column("entry_date", "Entry date", "date"),
    Column("matter", "Matter number", "text"),
    Column("narrative", "Work narrative", "text"),
    Column("minutes", "Hours billed", "minutes"),
    Column("realization", "Realization", "percent"),
    Column("entries", "Entry count", "count"),
    Column("amount", "Fee amount", "money"),
)


def _result(count: int, *, totals: bool = True) -> ReportResult:
    rows = tuple(
        {
            "entry_date": date(2026, 10, 1) + timedelta(days=i % 31),
            "matter": f"2026-0042-{i % 7 + 1:03d}",
            "narrative": f"Draft motion, item {i + 1}",
            "minutes": 30 + i % 4 * 6,
            "realization": D("87.5"),
            "entries": 1,
            "amount": D("175.00"),
        }
        for i in range(count)
    )
    total_row = {
        "minutes": sum(int(str(r["minutes"])) for r in rows),
        "entries": count,
        "amount": D("175.00") * count,
    }
    return ReportResult(
        key="time_detail",
        title="Time detail report",
        filters=ReportFilters(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31),
                              timekeeper_ids=(TK_ID,)),
        columns=COLUMNS,
        rows=rows,
        totals=total_row if totals else None,
        generated_at=datetime(2026, 11, 15, 22, 30, tzinfo=UTC),
        labels={TK_ID: "Eleanor Vance"},
    )


# ---------- formatting ----------


def test_column_align_follows_kind() -> None:
    assert Column("a", "A", "text").align == "left"
    assert Column("a", "A", "date").align == "left"
    for kind in ("money", "hours", "minutes", "percent", "count"):
        assert Column("a", "A", kind).align == "right"


def test_format_every_kind() -> None:
    assert format_cell(Column("m", "M", "money"), D("1234.5")) == "$1,234.50"
    assert format_cell(Column("m", "M", "money"), D("-1234.5")) == "-$1,234.50"
    assert format_cell(Column("h", "H", "hours"), 738) == "12.30"
    assert format_cell(Column("h", "H", "hours"), D("1.5")) == "1.50"
    assert format_cell(Column("n", "N", "minutes"), 90) == "1.50"
    assert format_cell(Column("n", "N", "minutes"), 1) == "0.02"
    assert format_cell(Column("p", "P", "percent"), D("87.5")) == "87.5%"
    assert format_cell(Column("p", "P", "percent"), 100) == "100.0%"
    assert format_cell(Column("c", "C", "count"), 1234) == "1,234"
    assert format_cell(Column("d", "D", "date"), date(2026, 10, 1)) == "1 Oct 2026"
    assert format_cell(Column("t", "T", "text"), "Smith, Jones") == "Smith, Jones"


@pytest.mark.parametrize("kind", ["text", "date", "money", "hours", "minutes", "percent", "count"])
def test_none_is_empty(kind: str) -> None:
    col = Column("x", "X", kind)  # type: ignore[arg-type]
    assert format_cell(col, None) == ""
    assert raw_cell(col, None) == ""


def test_float_money_rejected() -> None:
    with pytest.raises(TypeError):
        format_cell(Column("m", "M", "money"), 1.5)


def test_raw_cells() -> None:
    assert raw_cell(Column("m", "M", "money"), D("1234.5")) == "1234.50"
    assert raw_cell(Column("n", "N", "minutes"), 738) == "12.30"
    assert raw_cell(Column("d", "D", "date"), date(2026, 10, 1)) == "2026-10-01"
    assert raw_cell(Column("p", "P", "percent"), D("87.5")) == "87.5"
    assert raw_cell(Column("c", "C", "count"), 1234) == "1234"
    assert raw_cell(Column("v", "V", "decimal"), D("2.25")) == "2.3"


def test_decimal_kind() -> None:
    col = Column("v", "V", "decimal")
    assert col.align == "right"
    assert format_cell(col, D("3.14")) == "3.1"
    assert format_cell(col, D("2.25")) == "2.3"
    assert format_cell(col, 4) == "4.0"
    assert format_cell(col, None) == ""
    with pytest.raises(TypeError):
        format_cell(col, 1.5)


def test_filters_describe() -> None:
    f = ReportFilters(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31), timekeeper_ids=(TK_ID,))
    assert f.describe({TK_ID: "Eleanor Vance"}) == "1 Oct 2026 to 31 Oct 2026, timekeeper Eleanor Vance"
    # Without a name the id is never shown.
    assert f.describe() == "1 Oct 2026 to 31 Oct 2026, 1 timekeeper"
    assert ReportFilters(as_of=date(2026, 10, 31)).describe() == "As of 31 Oct 2026"
    assert ReportFilters(group_by="practice_area").describe() == "Grouped by practice area"
    assert ReportFilters().describe() == "All records"


def test_duplicate_column_keys_rejected() -> None:
    with pytest.raises(ValueError, match="REPORT_COLUMNS_DUPLICATED"):
        ReportResult(key="k", title="T", filters=ReportFilters(), columns=(COLUMNS[0], COLUMNS[0]), rows=(),
                     generated_at=datetime(2026, 11, 15, tzinfo=UTC))


# ---------- CSV ----------


def test_csv_header_rows_and_totals() -> None:
    text = to_csv(_result(3))
    assert text.endswith("\r\n")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == [c.label for c in COLUMNS]
    assert rows[1] == ["2026-10-01", "2026-0042-001", "Draft motion, item 1", "0.50", "87.5", "1", "175.00"]
    assert len(rows) == 5
    assert rows[-1] == ["Totals", "", "", "1.80", "", "3", "525.00"]
    text.encode("utf-8")


def test_csv_quotes_commas_and_quotes() -> None:
    result = ReportResult(
        key="k", title="T", filters=ReportFilters(), columns=(Column("t", "Name, full", "text"),),
        rows=({"t": 'Say "hello", Ms. Vance'},), generated_at=datetime(2026, 11, 15, tzinfo=UTC),
    )
    text = to_csv(result)
    assert text == '"Name, full"\r\n"Say ""hello"", Ms. Vance"\r\n'


def test_csv_without_totals_has_no_totals_row() -> None:
    rows = list(csv.reader(io.StringIO(to_csv(_result(2, totals=False)))))
    assert len(rows) == 3
    assert rows[-1][0] != "Totals"


# ---------- PDF ----------


def _page_streams(data: bytes) -> dict[int, bytes]:
    """Decode every content stream (ASCII85 and Flate as declared) and key it by its page number."""
    pages: dict[int, bytes] = {}
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
        header = data[max(0, match.start() - 300):match.start()]
        header = header[header.rfind(b"<<"):]
        body = match.group(1).strip()
        if b"/ASCII85Decode" in header:
            body = base64.a85decode(body, adobe=True)
        if b"/FlateDecode" in header:
            body = zlib.decompress(body)
        found = re.search(rb"Page (\d+) of (\d+)", body)
        if found:
            pages[int(found.group(1))] = body
    return pages


def _text(stream: bytes) -> bytes:
    """Concatenated literal strings shown by Tj operators."""
    return b"\n".join(re.findall(rb"\(((?:\\.|[^\\)])*)\)\s*Tj", stream))


def test_pdf_has_header_filters_repeated_table_header_and_totals() -> None:
    data = to_pdf(_result(200), FIRM)
    assert data.startswith(b"%PDF")
    pages = _page_streams(data)
    count = len(pages)
    assert count > 1
    assert sorted(pages) == list(range(1, count + 1))

    first = _text(pages[1])
    assert b"Time detail report" in first
    assert FIRM.encode() in first
    assert b"1 Oct 2026 to 31 Oct 2026, timekeeper Eleanor Vance" in first
    assert b"Generated 15 Nov 2026, 22:30 UTC" in first

    for number, stream in pages.items():
        text = _text(stream)
        assert f"Page {number} of {count}".encode() in text
        for col in COLUMNS:
            assert col.label.encode() in text, f"header {col.label} missing on page {number}"

    last = _text(pages[count])
    assert b"Totals" in last
    assert b"$35,000.00" in last
    assert all(b"Totals" not in _text(pages[n]) for n in range(1, count))
    assert b"Helvetica-Bold" in data


def test_pdf_uncompressed_and_empty() -> None:
    empty = ReportResult(key="k", title="Empty report", filters=ReportFilters(), columns=COLUMNS, rows=(),
                         generated_at=datetime(2026, 11, 15, tzinfo=UTC))
    data = to_pdf(empty, FIRM, compress=False)
    assert data.startswith(b"%PDF")
    assert b"No records match these filters." in data
    assert b"Page 1 of 1" in data
