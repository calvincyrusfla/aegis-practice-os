"""Pure A/R logic: aging buckets, allocation and reminders."""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from aegis.ar import (
    BUCKETS,
    REMINDER_DAYS,
    OpenItem,
    aging_rows,
    aging_totals,
    allocate_explicit,
    allocate_payment,
    bucket_for,
    days_overdue,
    reminder_due,
)

D = Decimal
AS_OF = date(2026, 6, 30)


def item(
    number: str = "INV-1",
    invoice_date: date = date(2026, 5, 1),
    total: str = "100.00",
    paid: str = "0.00",
    adjusted: str = "0.00",
    client: UUID | None = None,
    invoice_id: UUID | None = None,
) -> OpenItem:
    return OpenItem(
        invoice_id=invoice_id or uuid4(),
        client_id=client or uuid4(),
        matter_id=uuid4(),
        invoice_number=number,
        invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=30),
        total=D(total),
        paid=D(paid),
        adjusted=D(adjusted),
    )


@pytest.mark.parametrize(
    ("days", "bucket"),
    [
        (0, "0-30"),
        (30, "0-30"),
        (31, "31-60"),
        (60, "31-60"),
        (61, "61-90"),
        (90, "61-90"),
        (91, "91-120"),
        (120, "91-120"),
        (121, "over 120"),
        (1000, "over 120"),
    ],
)
def test_bucket_edges(days: int, bucket: str) -> None:
    assert bucket_for(AS_OF - timedelta(days=days), AS_OF) == bucket


def test_bucket_in_leap_year() -> None:
    assert bucket_for(date(2024, 1, 31), date(2024, 3, 1)) == "0-30"  # 30 days
    assert bucket_for(date(2024, 1, 30), date(2024, 3, 1)) == "31-60"  # 31 days
    assert bucket_for(date(2023, 1, 30), date(2023, 3, 1)) == "0-30"  # 30 days, non-leap


def test_bucket_future_invoice_raises() -> None:
    with pytest.raises(ValueError, match="after the as-of date"):
        bucket_for(date(2026, 7, 1), AS_OF)


def test_days_overdue() -> None:
    assert days_overdue(date(2026, 7, 1), AS_OF) == 0
    assert days_overdue(AS_OF, AS_OF) == 0
    assert days_overdue(date(2026, 6, 20), AS_OF) == 10


def test_balance_property() -> None:
    assert item(total="100.00", paid="30.00", adjusted="5.50").balance == D("64.50")


def test_aging_rows_and_totals() -> None:
    c1, c2 = uuid4(), uuid4()
    items = [
        item("A", AS_OF - timedelta(days=5), "100.00", client=c1),
        item("B", AS_OF - timedelta(days=40), "50.00", "10.00", client=c1),
        item("C", AS_OF - timedelta(days=200), "25.00", client=c2),
        item("Z", AS_OF - timedelta(days=10), "80.00", "80.00", client=uuid4()),
    ]
    rows = aging_rows(items, AS_OF)
    assert [r.client_id for r in rows] == [c1, c2]
    assert rows[0].buckets["0-30"] == D("100.00")
    assert rows[0].buckets["31-60"] == D("40.00")
    assert rows[0].total == D("140.00")
    assert rows[1].buckets["over 120"] == D("25.00")
    totals, grand = aging_totals(rows)
    assert tuple(totals) == BUCKETS
    assert grand == D("165.00")
    assert sum(totals.values(), D("0")) == grand


def test_aging_rejects_overpaid() -> None:
    with pytest.raises(ValueError, match="INV-9"):
        aging_rows([item("INV-9", total="10.00", paid="12.00")], AS_OF)


def test_allocation_oldest_first_with_ties() -> None:
    newer = item("B", date(2026, 3, 1), "100.00")
    older = item("Z", date(2026, 1, 1), "100.00")
    tie_a = item("A", date(2026, 2, 1), "100.00")
    tie_b = item("B2", date(2026, 2, 1), "100.00")
    allocs, rest = allocate_payment("250.00", [newer, tie_b, older, tie_a])
    assert [a.invoice_id for a in allocs] == [older.invoice_id, tie_a.invoice_id, tie_b.invoice_id]
    assert [a.amount for a in allocs] == [D("100.00"), D("100.00"), D("50.00")]
    assert rest == D("0.00")


def test_allocation_remainder_and_zero_balances() -> None:
    paid_up = item("P", date(2026, 1, 1), "50.00", "50.00")
    open_one = item("O", date(2026, 2, 1), "40.00")
    allocs, rest = allocate_payment(D("100"), [paid_up, open_one])
    assert [(a.invoice_id, a.amount) for a in allocs] == [(open_one.invoice_id, D("40.00"))]
    assert rest == D("60.00")


def test_allocation_rounds_to_cents() -> None:
    allocs, rest = allocate_payment(D("10.005"), [item(total="100.00")])
    assert allocs[0].amount == D("10.01")
    assert rest == D("0.00")


@pytest.mark.parametrize("bad", ["0", "-5.00"])
def test_allocation_rejects_non_positive(bad: str) -> None:
    with pytest.raises(ValueError, match="more than zero"):
        allocate_payment(bad, [item()])


def test_allocation_unknown_order() -> None:
    with pytest.raises(ValueError, match="oldest"):
        allocate_payment("5.00", [item()], order="newest")


def test_explicit_ok() -> None:
    a, b = item("A", total="100.00"), item("B", total="50.00")
    allocs, rest = allocate_explicit("120.00", {a.invoice_id: D("70.00"), b.invoice_id: D("50")}, [a, b])
    assert [x.amount for x in allocs] == [D("70.00"), D("50.00")]
    assert rest == D("0.00")


def test_explicit_errors_name_the_invoice() -> None:
    a = item("INV-A", total="100.00")
    closed = item("INV-C", total="10.00", paid="10.00")
    with pytest.raises(ValueError, match="not one of"):
        allocate_explicit("10.00", {uuid4(): D("5.00")}, [a])
    with pytest.raises(ValueError, match="INV-C"):
        allocate_explicit("10.00", {closed.invoice_id: D("5.00")}, [closed])
    with pytest.raises(ValueError, match="INV-A"):
        allocate_explicit("10.00", {a.invoice_id: D("0")}, [a])
    with pytest.raises(ValueError, match="INV-A"):
        allocate_explicit("500.00", {a.invoice_id: D("100.01")}, [a])
    with pytest.raises(ValueError, match="more than the payment"):
        allocate_explicit("50.00", {a.invoice_id: D("60.00")}, [a])
    with pytest.raises(ValueError, match="more than zero"):
        allocate_explicit("0", {}, [a])


def test_explicit_remainder() -> None:
    a = item("A", total="100.00")
    _, rest = allocate_explicit("100.00", {a.invoice_id: D("40.00")}, [a])
    assert rest == D("60.00")


def test_reminder_levels() -> None:
    due = date(2026, 1, 1)

    def at(days: int, sent: set[int] | None = None, disputed: bool = False) -> int | None:
        return reminder_due(due, due + timedelta(days=days), sent or set(), disputed)

    assert REMINDER_DAYS == {1: 15, 2: 45, 3: 75}
    assert at(-5) is None
    assert at(14) is None
    assert at(15) == 1
    assert at(44) == 1
    assert at(45) == 1  # lowest unsent level first
    assert at(45, {1}) == 2
    assert at(75, {1}) == 2
    assert at(75, {1, 2}) == 3
    assert at(200, {1, 2, 3}) is None
    assert at(30, {1}) is None
    assert at(80, disputed=True) is None
    assert at(80, {2}) == 1


def test_random_allocations_sum_exactly_and_never_exceed() -> None:
    rng = random.Random(20261115)
    for _ in range(2000):
        items = []
        for n in range(rng.randint(0, 8)):
            total = D(rng.randint(0, 500_000)) / 100
            paid = D(rng.randint(0, int(total * 100))) / 100
            items.append(
                item(f"INV-{n}", date(2026, 1, 1) + timedelta(days=rng.randint(0, 60)), str(total), str(paid))
            )
        amount = D(rng.randint(1, 1_500_000)) / 100
        allocs, rest = allocate_payment(amount, items)
        balances = {i.invoice_id: i.balance for i in items}
        assert sum((a.amount for a in allocs), D("0")) == amount - rest
        assert rest >= 0
        assert len({a.invoice_id for a in allocs}) == len(allocs)
        for a in allocs:
            assert 0 < a.amount <= balances[a.invoice_id]
            assert a.amount == a.amount.quantize(D("0.01"))
        if rest > 0:
            allocated = {a.invoice_id for a in allocs}
            assert all(balances[i.invoice_id] == 0 or i.invoice_id in allocated for i in items)
