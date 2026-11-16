# Standard reports

This document specifies the ten standard reports of Aegis. The report queries (batch 7b) and the
demo checks (batch 7c) are built from it. Who may run each report is in `docs/permissions.md`.
A/R terms and the aging rule come from `docs/ar-rules.md`; trust terms from `docs/trust-rules.md`.

## Conventions

- **Time** is stored in whole minutes. A column of kind `hours` shows minutes / 60 with two
  decimals (round half up); sums are taken on minutes first and converted once.
- **Money** is stored in cents. A column of kind `money` is exact to the cent. Where a formula
  multiplies minutes by an hourly rate, the amount is `round_half_up(minutes * rate_cents / 60)`
  per row, and totals add the rounded row amounts, never the unrounded ones.
- **Column kinds:** `text`, `date`, `minutes` (integer, shown as minutes in CSV/JSON),
  `hours` (minutes shown as hours, 2 decimals), `money`, `percent` (ratio shown as a percent
  with 2 decimals; the stored value is a ratio, e.g. 0.8125), `count`, `decimal` (a Decimal or
  integer shown with 1 decimal, round half up), `flag` (true/false).
- Each column has a stable `key` (snake_case, used in JSON/CSV headers), a `label` (screen and
  PDF header) and a `kind`.
- **Date filters** are inclusive: `date_from` and `date_to` (or `as_of` for point-in-time
  reports). Dates are firm-local calendar dates.
- **Ethical walls** always apply: rows for walled matters are left out of the report and out of
  every total. Totals are always the totals of the rows shown.
- **Empty ratios:** a percent whose denominator is 0 is `null` (shown as a dash), not 0.
- **Sort order** is the default; ties are broken by the row's ID so output is deterministic.
- Every report may carry a **totals row** with the columns named under *Totals*; other cells in
  it are blank.
- Report keys: `time_detail`, `time_summary`, `productivity`, `billing_register`, `realization`,
  `ar_aging`, `trust_ledger`, `trust_journal`, `trust_reconciliation_summary`, `collections`.

## 1. time_detail

**Purpose:** every released and billed time entry in a date range.

**Filters:** `date_from`, `date_to` (required); `timekeeper_ids`, `client_ids`, `matter_ids`,
`practice_areas` (optional lists). Only entries with status `RELEASED` or `BILLED`; drafts are
never included.

| key | label | kind |
|-----|-------|------|
| entry_date | Date | date |
| timekeeper | Timekeeper | text |
| client | Client | text |
| matter_number | Matter | text |
| narrative | Narrative | text |
| task_code | Task/activity code | text |
| billable_minutes | Hours | hours |
| rate | Rate | money |
| amount | Amount | money |
| status | Status | text |

**Formulas:** `billable_minutes` is the entry's billable minutes (0 for non-billable entries).
`rate` is the rate stored on the entry when it was released. `amount = round(billable_minutes *
rate / 60)`; 0 for non-billable entries. `status` is `RELEASED` or `BILLED`. `task_code` shows the
UTBMS task and activity code (e.g. `L110 A101`), blank when none.

**Sort:** entry_date, timekeeper, matter_number, entry ID.

**Totals:** `billable_minutes`, `amount`.

## 2. time_summary

**Purpose:** the same entries as time_detail, grouped.

**Filters:** as time_detail, plus `group_by`: one of `timekeeper`, `client`, `matter`,
`practice_area` (required).

| key | label | kind |
|-----|-------|------|
| group_label | Timekeeper, Client, Matter or Practice area (named after `group_by`) | text |
| worked_minutes | Worked | hours |
| billable_minutes | Billable | hours |
| non_billable_minutes | Non-billable | hours |
| standard_value | Value at standard rate | money |
| billed_value | Value at billed rate | money |

`group_label` is the group's display name (timekeeper name; client name; matter number and name;
practice area name). Rows also carry `group_key` (the ID or code) for the API, but it is not a
column and never appears on screen or in exports.

**Formulas:** `worked_minutes` = sum of all entry minutes; `billable_minutes` = sum of billable
minutes; `non_billable_minutes = worked_minutes - billable_minutes`. `standard_value` = sum over
billable entries of `round(billable_minutes * standard_rate / 60)`, where the standard rate is the
rate the rate engine resolves for the entry's timekeeper, matter and date, ignoring any
client-specific or matter-specific override below the firm standard (the same figure used by
realization). `billed_value` = sum of the entry amounts as in time_detail (the rate stored on the
entry).

**Sort:** `group_label`, then `group_key`.

**Totals:** all five numeric columns.

## 3. productivity

**Purpose:** how each timekeeper's time compares with the firm target.

**Filters:** `date_from`, `date_to` (required); `timekeeper_ids` (optional). Only active
timekeepers, or timekeepers with entries in the range.

| key | label | kind |
|-----|-------|------|
| timekeeper | Timekeeper | text |
| work_days | Work days | count |
| target_hours | Target hours | hours |
| worked_hours | Worked | hours |
| billable_hours | Billable | hours |
| billable_pct | Billable % | percent |
| target_pct | % of target | percent |
| avg_days_to_release | Avg days to release | decimal |

**Formulas:** `work_days` = weekdays (Monday to Friday) in the range that are not firm holidays
and on which the timekeeper was employed. `target_hours` = `work_days * 7.50` (firm default
`daily_target_minutes = 450`; stored as minutes, `work_days * 450`). `worked_hours` and
`billable_hours` come from the timekeeper's `RELEASED` and `BILLED` entries in the range.
`billable_pct = billable_minutes / worked_minutes`. `target_pct = billable_minutes /
target_minutes`. `avg_days_to_release` = average over those entries of (release date - entry
date) in whole days, shown with one decimal (kind `decimal`); `null` when the timekeeper has no released entries.

**Sort:** `timekeeper` name.

**Totals:** `work_days` is not summed; `target_hours`, `worked_hours`, `billable_hours` are, and
the two percents are recomputed from the totals.

## 4. billing_register

**Purpose:** every invoice dated in a range.

**Filters:** `date_from`, `date_to` (required); `client_ids`, `matter_ids`, `status` (optional).
Invoices with status `DRAFT` are excluded; `VOID` invoices are included and show their amounts
(they are excluded from totals).

| key | label | kind |
|-----|-------|------|
| invoice_number | Invoice | text |
| invoice_date | Date | date |
| client | Client | text |
| matter_number | Matter | text |
| fees | Fees | money |
| expenses | Expenses | money |
| adjustments | Adjustments | money |
| total | Total | money |
| status | Status | text |
| split_percent | Split % | percent |

**Formulas:** `total = fees + expenses + adjustments` (adjustments are usually negative: billing
discounts and write-downs on the invoice). A credit memo has negative fees, expenses and total
and appears as a negative line. For a split-billed matter there is one line per payor invoice,
with `split_percent` that payor's share (blank when the matter is not split).

**Sort:** invoice_date, invoice_number.

**Totals:** `fees`, `expenses`, `adjustments`, `total` over non-void invoices, credit memos
included as negatives.

## 5. realization

**Purpose:** how much of the value of time is billed and collected.

**Filters:** `date_from`, `date_to` (required; the dates of the time entries); `group_by`:
`timekeeper` or `matter` (required); `timekeeper_ids`, `client_ids`, `matter_ids` (optional).

| key | label | kind |
|-----|-------|------|
| group_label | Timekeeper or Matter (named after `group_by`) | text |
| standard_value | Standard value | money |
| unbilled_value | Unbilled value | money |
| billed_value | Billed value | money |
| collected_value | Collected value | money |
| billing_realization | Billing realization | percent |
| collection_realization | Collection realization | percent |
| overall_realization | Overall realization | percent |

**Formulas:**

- `standard_value` = sum over billable `BILLED` entries that appear on an `ISSUED` or `SENT`
  (not void) invoice of `billable_minutes * standard_rate`, as in time_summary. Realization is
  measured on billed work only.
- `unbilled_value` = sum over billable `RELEASED` (not yet billed) entries in the range of
  `billable_minutes * standard_rate`. It is shown for information and used in no ratio.
- `billed_value` = sum of the invoice fee-line amounts that bill those entries (after write-downs
  on the line, before any invoice-level adjustment).
- `collected_value` = for each invoice, `billed_value of those entries * paid_share`, where
  `paid_share = (applications - reversed applications, including TRUST payments) / invoice
  total`, capped at 1 and never below 0. Credits and write-offs are not collections.
- `billing_realization = billed_value / standard_value`.
- `collection_realization = collected_value / billed_value`.
- `overall_realization = collected_value / standard_value`.
- Each collected amount is rounded to the cent per invoice line before summing.

**Sort:** `group_label`.

**Totals:** the four money columns; the percents are recomputed from the totals.

## 6. ar_aging

**Purpose:** what clients owe, by age, as of a date (A/R Rules 1 and 2).

**Filters:** `as_of` (required, default today); `client_ids`, `matter_ids` (optional). Only open
items (`ISSUED` or `SENT`, not credit memos) with a balance above 0 as of `as_of`; the balance
counts applications, reversals and adjustments dated on or before `as_of`.

| key | label | kind |
|-----|-------|------|
| client | Client | text |
| invoice_number | Invoice | text |
| invoice_date | Invoice date | date |
| matter_number | Matter | text |
| age_days | Days | count |
| bucket_0_30 | 0-30 | money |
| bucket_31_60 | 31-60 | money |
| bucket_61_90 | 61-90 | money |
| bucket_91_120 | 91-120 | money |
| bucket_over_120 | Over 120 | money |
| balance | Balance | money |
| disputed | Disputed | flag |

**Formulas:** `age_days = as_of - invoice_date`. The whole balance sits in exactly one bucket:
0-30, 31-60, 61-90, 91-120, or over 120 days. `balance` is the sum of the buckets and equals
`aegis_invoice_balance` as of `as_of`. `disputed` is true when a dispute was open on `as_of`.

**Sort:** client name, invoice_date, invoice_number. A subtotal row per client precedes the next
client.

**Totals:** all five buckets and `balance` (grand total, excluding the client subtotals).

## 7. trust_ledger

**Purpose:** one matter's trust ledger for a date range.

**Filters:** `matter_id` (required), `date_from`, `date_to` (required).

| key | label | kind |
|-----|-------|------|
| entry_date | Date | date |
| entry_type | Type | text |
| description | Description | text |
| reference | Reference | text |
| deposits | Deposits | money |
| withdrawals | Withdrawals | money |
| balance | Balance | money |

**Formulas:** the first row is the *opening balance* (the ledger balance after all entries dated
before `date_from`). Each entry follows with its amount in `deposits` (money in) or `withdrawals`
(money out, shown as a positive number). `balance` is the running balance after that entry. The
last row is the *closing balance*: `opening + sum(deposits) - sum(withdrawals)`. Reversals appear
as their own entries. Uncleared deposits are included and marked in `description`; the report
states the matter's cleared and available balances as of `date_to` in its header.

**Sort:** entry_date, then posting order.

**Totals:** `deposits`, `withdrawals`; the closing balance row is the last `balance`.

## 8. trust_journal

**Purpose:** one trust account's journal for a date range, and who the money belongs to.

**Filters:** `trust_account_id`, `date_from`, `date_to` (required).

The report has two parts.

**Part A. Journal.**

| key | label | kind |
|-----|-------|------|
| entry_date | Date | date |
| entry_type | Type | text |
| client | Client | text |
| matter_number | Matter | text |
| description | Description | text |
| reference | Reference | text |
| deposits | Deposits | money |
| withdrawals | Withdrawals | money |
| balance | Balance | money |

Rows are the journal entries in posting order, with opening and closing balance rows as in
trust_ledger and a per-day total row (`deposits`, `withdrawals`, end-of-day `balance`) after the
last entry of each day that has entries. `balance` is the account's running journal balance.

**Part B. Client ledger listing as of `date_to`.**

| key | label | kind |
|-----|-------|------|
| client | Client | text |
| matter_number | Matter | text |
| ledger_balance | Ledger balance | money |

One row per matter with a nonzero balance or an entry in the range; `ledger_balance` is the sum
of the matter's ledger rows through `date_to`. Sort: client name, matter_number.

**Totals:** Part A `deposits` and `withdrawals`; Part B `ledger_balance` (the *client ledger
total*).

## 9. trust_reconciliation_summary

**Purpose:** the state of every month's three-way reconciliation.

**Filters:** `date_from`, `date_to` (months overlapping the range); `trust_account_ids` (optional).

| key | label | kind |
|-----|-------|------|
| trust_account | Trust account | text |
| month | Month | text |
| bank_statement_balance | Bank statement balance | money |
| outstanding_deposits | Outstanding deposits | money |
| outstanding_checks | Outstanding checks | money |
| adjusted_bank_balance | Adjusted bank balance | money |
| journal_balance | Journal balance | money |
| client_ledger_total | Client ledger total | money |
| difference | Difference | money |
| status | Status | text |
| signed_off_by | Signed off by | text |
| signed_off_at | Signed off | date |

The six reconciliation amounts are the bank statement balance, outstanding deposits, outstanding
checks, adjusted bank balance, journal balance and client ledger total, as defined in
`docs/trust-rules.md` and `docs/api-trust-recon.md`. `adjusted_bank_balance = bank_statement_balance
+ outstanding_deposits - outstanding_checks`. `difference` is the largest absolute gap among the
adjusted bank balance, journal balance and client ledger total (0 when all three agree). `status`
is the reconciliation status as stored (e.g. `NOT_STARTED`, `IN_PROGRESS`, `SIGNED_OFF`); a month
with no reconciliation row shows `NOT_STARTED` and blank amounts. `signed_off_by` and
`signed_off_at` are blank until sign-off.

**Sort:** trust account name, month ascending.

**Totals:** none.

## 10. collections

**Purpose:** payments received in a range, by method.

**Filters:** `date_from`, `date_to` (required, dates received or returned); `client_ids`,
`methods` (optional).

| key | label | kind |
|-----|-------|------|
| method | Method | text |
| payment_date | Date | date |
| client | Client | text |
| reference | Reference | text |
| amount | Amount | money |

**Formulas:** one line per payment received in the range with its positive `amount`. A payment
returned in the range (A/R Rule 6) adds a second line dated the return date with the amount as a
negative; a payment received and returned in the range shows both lines. A method subtotal row
follows each method's lines. Methods: `CHECK`, `ACH`, `WIRE`, `CARD`, `CASH`, `TRUST`. Payments
that are `PENDING` (demo simulator) are not included.

**Sort:** method in the order above, then payment_date, reference.

**Totals:** `amount` per method and a grand total (returns netted).

## Tie-out

Each rule is a test that the demo data must pass in batch 7c, for every month of the demo and
for the demo's anchor date. All amounts must match to the cent.

1. **ar_aging:** the grand total `balance` as of a date = the sum of `aegis_invoice_balance` over
   open invoices as of that date = the accounting journal's A/R balance as of the same date.
2. **billing_register:** the `total` for a month = the sum of that month's invoice totals
   (non-void, credit memos negative).
3. **collections:** the grand total for a month = the cash and trust receipts applied in the
   accounting journal for that month.
4. **trust_journal:** the closing journal balance as of a month end = the client ledger total
   (Part B) = the journal balance of the reconciliation for that month end, for each trust
   account.
5. **time_summary:** the `billed_value` for billed entries = the fee lines on invoices for those
   entries, except on matters whose billing arrangement is `HYBRID`. On a hybrid matter, hours
   within the included hours are covered by the monthly flat amount (a `HYBRID_FEE` line), so the
   invoice fee line of such an entry is lower than the entry amount (e.g. 250.00 of time billed as
   25.00). For entries on hybrid matters the rule is instead: value at billed rate >= the invoice
   fee lines for those entries.
6. **Internal checks:** the groups of time_summary add up to the same totals as time_detail for
   the same filters; trust_ledger closing balances of all matters of an account add up to the
   trust_journal closing balance.
