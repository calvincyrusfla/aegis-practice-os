"""Pre-bill builder tests (pure: no database)."""

from __future__ import annotations

import random
import uuid
from datetime import date
from decimal import Decimal

import pytest

from aegis.billing.prebill import (
    DraftLine,
    ExpenseItem,
    MatterTerms,
    PrebillDraft,
    Split,
    TimeItem,
    apply_writedown,
    build_prebill,
    exclude_line,
    include_line,
    split_invoice,
)
from aegis.core.money import amount_for_minutes
from aegis.guidelines import GuidelineSet, MinNarrativeLength

START = date(2026, 10, 1)
CUT = date(2026, 10, 31)
D = Decimal


def time_item(minutes: int, day: int = 5, rate: str = "200.00", **kw: object) -> TimeItem:
    return TimeItem(
        entry_id=uuid.uuid4(),
        entry_date=date(2026, 10, day),
        timekeeper_id=uuid.uuid4(),
        timekeeper_name="A. Partner",
        timekeeper_class="PARTNER",
        billable_minutes=minutes,
        rate=D(rate),
        amount=amount_for_minutes(minutes, D(rate)),
        narrative=f"Worked {minutes} minutes on the matter",
        **kw,  # type: ignore[arg-type]
    )


def expense(amount: str = "25.00", day: int = 6, billable: bool = True) -> ExpenseItem:
    return ExpenseItem(
        expense_id=uuid.uuid4(),
        expense_date=date(2026, 10, day),
        description="Filing fee",
        quantity=D(1),
        unit_cost=D(amount),
        amount=D(amount),
        expense_code="E101",
        is_billable=billable,
    )


def build(terms: MatterTerms, times=(), expenses=(), **kw) -> PrebillDraft:  # type: ignore[no-untyped-def]
    return build_prebill(START, CUT, terms, list(times), list(expenses), **kw)


def assert_reconciles(draft: PrebillDraft) -> None:
    inc = [line for line in draft.lines if line.included]
    fees = sum((x.amount for x in inc if x.source != "EXPENSE"), D("0.00"))
    exps = sum((x.amount for x in inc if x.source == "EXPENSE"), D("0.00"))
    wd = sum((x.writedown_amount for x in inc), D("0.00"))
    assert draft.fees_total == fees
    assert draft.expenses_total == exps
    assert draft.adjustments_total == wd
    assert draft.total == fees + exps - wd


def test_hourly_lines_use_stored_amounts_and_skip_after_cutoff() -> None:
    late = TimeItem(
        uuid.uuid4(), date(2026, 11, 2), uuid.uuid4(), "X", "PARTNER", 60, D("100"), D("100.00"), "n"
    )
    items = [time_item(90), time_item(45, day=3), late, time_item(30, is_billable=False)]
    draft = build(MatterTerms("HOURLY"), items, [expense(), expense(billable=False)])
    times = [x for x in draft.lines if x.source == "TIME"]
    assert [x.line_date for x in times] == [date(2026, 10, 3), date(2026, 10, 5)]
    assert times[1].quantity == D("1.50")
    assert times[0].amount == D("150.00")
    assert draft.fees_total == D("450.00")
    assert draft.expenses_total == D("25.00")
    assert draft.total == D("475.00")
    assert [x.sort_order for x in draft.lines] == [1, 2, 3]
    assert_reconciles(draft)


def test_stored_amount_is_not_recomputed() -> None:
    item = time_item(60)
    item = TimeItem(**{**item.__dict__, "amount": D("199.99")})
    draft = build(MatterTerms("HOURLY"), [item])
    assert draft.fees_total == D("199.99")


def test_flat_fee_opening_billed_once() -> None:
    terms = MatterTerms("FLAT_FEE", flat_fee_amount=D("5000"), flat_fee_bill_on="OPENING")
    draft = build(terms, [time_item(60)], [expense()])
    assert [x.source for x in draft.lines] == ["FLAT_FEE", "TIME", "EXPENSE"]
    assert draft.lines[1].amount == D("0.00") and not draft.lines[1].included
    assert draft.fees_total == D("5000.00")
    assert draft.total == D("5025.00")
    billed = MatterTerms(
        "FLAT_FEE", flat_fee_amount=D("5000"), flat_fee_bill_on="OPENING", flat_fee_already_billed=True
    )
    assert build(billed, [time_item(60)]).fees_total == D("0.00")


def test_flat_fee_milestones_and_completion() -> None:
    ms = ((uuid.uuid4(), "Complaint filed", D("1500")), ("m2", "Discovery done", D("2500.50")))
    draft = build(MatterTerms("FLAT_FEE", flat_fee_amount=D("9000"), flat_fee_bill_on="MILESTONES",
                              milestones_due=ms))
    assert [x.description for x in draft.lines] == ["Complaint filed", "Discovery done"]
    assert draft.fees_total == D("4000.50")
    completion = MatterTerms("FLAT_FEE", flat_fee_amount=D("9000"), flat_fee_bill_on="COMPLETION")
    assert build(completion, [time_item(60)]).total == D("0.00")
    done = MatterTerms("FLAT_FEE", flat_fee_bill_on="COMPLETION", milestones_due=ms[:1])
    assert build(done).fees_total == D("1500.00")


def test_hybrid_threshold_splits_the_crossing_entry() -> None:
    terms = MatterTerms(
        "HYBRID", hybrid_monthly_amount=D("3000"), hybrid_included_minutes=600
    )
    third = time_item(120, day=9, rate="250.00")
    draft = build(terms, [third, time_item(300, day=1), time_item(240, day=2)])
    times = [x for x in draft.lines if x.source == "TIME"]
    assert [x.included for x in times] == [False, False, True]
    assert times[0].amount == D("0.00")
    assert times[2].quantity == D("1.00")
    assert times[2].amount == amount_for_minutes(60, D("250.00")) == D("250.00")
    assert draft.fees_total == D("3250.00")
    assert draft.lines[0].source == "HYBRID_FEE"
    assert_reconciles(draft)


def test_hybrid_entry_fully_above_threshold_bills_stored_amount() -> None:
    terms = MatterTerms("HYBRID", hybrid_monthly_amount=D("1000"), hybrid_included_minutes=60)
    draft = build(terms, [time_item(60, day=1), time_item(30, day=2, rate="300.00")])
    assert draft.fees_total == D("1150.00")


def test_contingency_and_pro_bono() -> None:
    cont = build(MatterTerms("CONTINGENCY"), [time_item(60)], [expense()])
    assert cont.total == D("0.00") and not any(x.included for x in cont.lines)
    cont2 = build(MatterTerms("CONTINGENCY"), [time_item(60)], [expense()], bill_contingency_expenses=True)
    assert cont2.expenses_total == D("25.00") and cont2.fees_total == D("0.00")
    pro = build(MatterTerms("PRO_BONO"), [time_item(60)], [expense()], bill_contingency_expenses=True)
    assert pro.total == D("0.00") and len(pro.lines) == 2


def test_unknown_arrangement() -> None:
    with pytest.raises(ValueError):
        build(MatterTerms("BARTER"))  # type: ignore[arg-type]


def test_guideline_flags_and_flag_count() -> None:
    gs = GuidelineSet("g", "G", (MinNarrativeLength(min_chars=200),))
    draft = build(MatterTerms("HOURLY"), [time_item(60), time_item(30)], guideline_set=gs)
    assert draft.flag_count == 2
    assert all(x.flags for x in draft.lines)
    assert build(MatterTerms("HOURLY"), [time_item(60)]).flag_count == 0


@pytest.mark.parametrize(
    ("billed", "code", "percent"),
    [
        ("18500.00", None, 74),
        ("18750.00", "FEE_CAP_75", 75),
        ("22500.00", "FEE_CAP_90", 90),
        ("23500.00", "FEE_CAP_90", 94),
        ("25000.00", "FEE_CAP_REACHED", 100),
        ("26250.00", "FEE_CAP_REACHED", 105),
    ],
)
def test_cap_thresholds(billed: str, code: str | None, percent: int) -> None:
    terms = MatterTerms("HOURLY", fee_cap=D("25000"), billed_fees_to_date=D(billed) - D("100.00"))
    draft = build(terms, [time_item(30)])  # 100.00 on this pre-bill
    assert draft.cap_status is not None
    assert draft.cap_status.percent == percent
    assert draft.cap_status.this_prebill_fees == D("100.00")
    assert [w.code for w in draft.warnings] == ([code] if code else [])
    assert draft.cap_status.over_amount == max(D(billed) - D("25000"), D("0.00"))


def test_cap_message_and_budget() -> None:
    terms = MatterTerms(
        "HOURLY", fee_cap=D("25000"), billed_fees_to_date=D("23400"), budget_amount=D("30000")
    )
    draft = build(terms, [time_item(30)])
    assert draft.warnings[0].message == (
        "Fees billed and on this pre-bill total $23,500.00, 94% of the $25,000.00 cap."
    )
    over = build(MatterTerms("HOURLY", fee_cap=D("1000"), billed_fees_to_date=D("950")), [time_item(60)])
    assert "$150.00 over the cap" in over.warnings[0].message
    b = build(MatterTerms("HOURLY", budget_amount=D("1000"), billed_fees_to_date=D("700")), [time_item(60)])
    assert [w.code for w in b.warnings] == ["BUDGET_90"]
    assert b.cap_status is None and b.budget_status is not None
    with pytest.raises(ValueError):
        build(MatterTerms("HOURLY", fee_cap=D("0")))


def test_writedown_reduces_total_and_cap() -> None:
    terms = MatterTerms("HOURLY", fee_cap=D("1000"), billed_fees_to_date=D("700"))
    item = time_item(90)  # 300.00 -> 100% of the cap
    draft = build(terms, [item], [expense()])
    assert draft.warnings[0].code == "FEE_CAP_REACHED"
    out = apply_writedown(draft, item.entry_id, "50", "COURTESY")
    assert out.adjustments_total == D("50.00")
    assert out.total == D("275.00")
    assert out.cap_status is not None and out.cap_status.percent == 95
    assert [w.code for w in out.warnings] == ["FEE_CAP_90"]
    assert draft.adjustments_total == D("0.00")
    assert_reconciles(out)
    again = apply_writedown(out, 1, D("10"), "OTHER", note="rounding")
    assert again.adjustments_total == D("10.00")


def test_writedown_validation() -> None:
    item = time_item(60)
    draft = build(MatterTerms("HOURLY"), [item])
    with pytest.raises(ValueError):
        apply_writedown(draft, item.entry_id, "10", "BECAUSE")
    with pytest.raises(ValueError):
        apply_writedown(draft, item.entry_id, "10", "OTHER")
    with pytest.raises(ValueError):
        apply_writedown(draft, item.entry_id, "200.01", "COURTESY")
    with pytest.raises(ValueError):
        apply_writedown(draft, item.entry_id, "0", "COURTESY")
    with pytest.raises(ValueError):
        apply_writedown(draft, uuid.uuid4(), "1", "COURTESY")
    with pytest.raises(TypeError):
        apply_writedown(draft, item.entry_id, 1.5, "COURTESY")  # type: ignore[arg-type]
    full = apply_writedown(draft, item.entry_id, "200.00", "CLIENT_REQUEST")
    assert full.total == D("0.00")
    assert full.lines[0].writedown_reason == "CLIENT_REQUEST"


def test_exclude_and_include() -> None:
    item = time_item(60)
    draft = apply_writedown(build(MatterTerms("HOURLY"), [item]), item.entry_id, "20", "COURTESY")
    out = exclude_line(draft, item.entry_id)
    assert out.total == D("0.00") and out.adjustments_total == D("0.00")
    with pytest.raises(ValueError):
        apply_writedown(out, item.entry_id, "1", "COURTESY")
    back = include_line(out, item.entry_id)
    assert back.total == D("200.00")
    flat = build(MatterTerms("PRO_BONO"), [item])
    with pytest.raises(ValueError):
        include_line(flat, item.entry_id)


def test_split_80_20_of_1000_01() -> None:
    line = DraftLine("EXPENSE", "e", START, "Fee", D(1), D("1000.01"), D("1000.01"), True)
    a, b = uuid.uuid4(), uuid.uuid4()
    shares = split_invoice([line], [Split(a, D(80), True), Split(b, D(20))])
    assert [s.total for s in shares] == [D("800.01"), D("200.00")]
    assert shares[0].is_primary and shares[0].lines[0].amount == D("800.01")
    assert shares[1].expenses_total == D("200.00")


def test_split_validation() -> None:
    draft = build(MatterTerms("HOURLY"), [time_item(60)])
    with pytest.raises(ValueError):
        split_invoice(draft, [Split("a", D(60)), Split("b", D(30))])
    with pytest.raises(ValueError):
        split_invoice(draft, [])
    with pytest.raises(ValueError):
        split_invoice(draft, [Split("a", D(100)), Split("b", D(0))])


def test_split_with_writedown_reconciles() -> None:
    item = time_item(70, rate="333.33")
    draft = apply_writedown(build(MatterTerms("HOURLY"), [item], [expense("10.01")]),
                            item.entry_id, "33.33", "COURTESY")
    shares = split_invoice(draft, [Split("a", D("33.33"), True), Split("b", D("66.67"))])
    assert sum(s.total for s in shares) == draft.total
    assert sum(s.fees_total for s in shares) == draft.fees_total
    assert sum(s.adjustments_total for s in shares) == draft.adjustments_total
    for s in shares:
        assert_reconciles_share(s)


def assert_reconciles_share(share) -> None:  # type: ignore[no-untyped-def]
    inc = [x for x in share.lines if x.included]
    assert share.total == sum((x.amount - x.writedown_amount for x in inc), D("0.00"))


def test_random_amounts_always_reconcile() -> None:
    rng = random.Random(278)
    for _ in range(200):
        times = [time_item(rng.randint(1, 600), day=rng.randint(1, 28),
                           rate=f"{rng.randint(50, 900)}.{rng.randint(0, 99):02d}")
                 for _ in range(rng.randint(0, 6))]
        exps = [expense(f"{rng.randint(1, 5000)}.{rng.randint(0, 99):02d}") for _ in range(rng.randint(0, 4))]
        terms = MatterTerms(
            rng.choice(["HOURLY", "HYBRID", "FLAT_FEE"]),
            hybrid_monthly_amount=D("1234.56"),
            hybrid_included_minutes=rng.randint(0, 500),
            flat_fee_amount=D("777.77"),
            flat_fee_bill_on="OPENING",
            fee_cap=D("5000"),
        )
        draft = build(terms, times, exps)
        for line in list(draft.lines):
            if line.included and line.amount > 0 and rng.random() < 0.5:
                cents = rng.randint(1, int(line.amount * 100))
                draft = apply_writedown(draft, line.sort_order, D(cents) / 100, "COURTESY")
        assert_reconciles(draft)
        pct = [D(p) for p in rng.choice([("100",), ("50", "50"), ("33.33", "33.33", "33.34"), ("1", "99")])]
        shares = split_invoice(draft, [Split(f"c{i}", p) for i, p in enumerate(pct)])
        assert sum(s.total for s in shares) == draft.total
        assert sum(s.fees_total for s in shares) == draft.fees_total
        assert sum(s.expenses_total for s in shares) == draft.expenses_total
        assert sum(s.adjustments_total for s in shares) == draft.adjustments_total
        for s in shares:
            assert_reconciles_share(s)
