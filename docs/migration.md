# Migrating a firm from Timeslips

This document specifies how Aegis imports a firm's history from Timeslips: the CSV files the
firm provides, how each file maps to Aegis tables, the cutover rules, the validation issues
and the tie-out report that proves the balances match. Batch 8a builds the parser and
validator (files to a staged model with row-level issues); batch 8b builds the importer, the
tie-out report and the import screens from this document.

**About the format.** This is not Sage's official Timeslips export format. It is the CSV
layout Aegis accepts, modelled on the lists and reports a firm can export from Timeslips to
CSV. A firm may need to rename or reorder columns in its exports to match it. The sample
files in the repository are synthetic data for a fictional firm (rule R3).

## Files

The firm supplies nine files, one CSV per list. All nine are required; a file may hold only
its header row (for example `trust.csv` for a firm without trust money).

| File | One row per | Key column |
|------|-------------|------------|
| `clients.csv` | client | `client_nickname` |
| `matters.csv` | matter | `matter_nickname` |
| `timekeepers.csv` | timekeeper | `timekeeper_nickname` |
| `activities.csv` | activity code | `activity_code` |
| `slips.csv` | time or expense slip | `slip_id` |
| `invoices.csv` | invoice | `invoice_number` |
| `payments.csv` | application of a payment to an invoice | `payment_id` (repeats, see below) |
| `trust.csv` | trust transaction | `transaction_id` |
| `balances.csv` | matter (control totals) | `matter_nickname` |

Every imported row gets `legacy_source = 'TIMESLIPS'` and `legacy_id` = the Timeslips key of
the row it came from, exactly as written in the file after trimming spaces. `legacy_id`
values are unique per Aegis table and firm, and the key is used as it is, with no prefix. So
a `slip_id` must not repeat anywhere in `slips.csv`, also not between a Time slip and an
Expense slip (`DUPLICATE_KEY`).

Some target tables have no `legacy_source` and `legacy_id` columns (`parties`,
`matter_team`, `rate_rules`, `invoice_lines`, `payments`, `payment_applications`,
`trust_ledger_entries`, `accounting_periods`). For every row it creates, in every table, the
importer also writes one row to the import's row map (`import_row_map`, added by the importer
in batch 8b) with the import id, the table name, the Aegis primary key, the file, the row
number and the Timeslips key. The row map is how those rows are matched back to Timeslips.

### Common format

| Aspect | Rule |
|--------|------|
| Encoding | UTF-8, with or without a byte order mark. A file that is not valid UTF-8 is read as Windows-1252. |
| Layout | Comma separated, RFC 4180 quoting (double quotes around fields with commas, quotes or line breaks; `""` for a quote). Line ends `CRLF` or `LF`. |
| Header | The first row is the header. Names are matched without regard to case, spaces at the ends or the difference between a space and `_` (`Client Nickname` matches `client_nickname`). A missing required column is an error (`MISSING_COLUMN`); an extra column is a warning (`UNKNOWN_COLUMN`) and is ignored. |
| Row numbers | The header is row 1 and the first data row is row 2, as in a spreadsheet. A record with a quoted line break keeps the number of the line it starts on. Fully blank rows are skipped. |
| Text | Spaces at both ends are trimmed. A blank cell means "no value". |
| Dates | `MM/DD/YYYY`. A one-digit month or day is accepted (`3/7/2026`); the year must have four digits. |
| Durations | `h:mm` (`1:30`, minutes `00` to `59`) or decimal hours (`1.5`, `0.25`). Decimal hours are converted to minutes as hours × 60, rounded `ROUND_HALF_UP` to a whole minute. Durations are stored as whole minutes (rule T1). |
| Money | Optional `$`, optional thousands separators (`,` between groups of three digits), at most two decimals. A negative is `-123.45`, `-$123.45`, `(123.45)` or `($123.45)`. Parsed straight to `Decimal`, never through `float` (rule M1). |
| Rates and unit prices | The money format with at most four decimals. |
| Quantities | A plain decimal with at most two decimals, more than 0. |
| Flags | `Y`, `N`, `Yes` or `No`, in any case. |
| Choice values | Matched without regard to case (`hourly` matches `Hourly`). |

Required columns are marked *required* below; a blank required cell is an error
(`REQUIRED_VALUE`).

## File layouts and mapping

The tables below give each file's columns, their format and the Aegis column each fills.
"Import setting" means a value chosen on the import screen before the dry run.

Import settings: the cutover date, the firm's operating bank account (the only active
`OPERATING` account, or the one chosen), the firm's trust bank account (the only active
`TRUST` account, or the one chosen; required only when `trust.csv` has rows) and the
importing user (the signed-in user, who must hold the `manage_firm_settings` permission). Every
`created_by`, `released_by`, `issued_by` and `locked_by` set by the import is the importing
user, and every instant the import sets (`released_at`, `void_at`, `locked_at`) is the commit
time, unless a row below says otherwise.

### clients.csv → parties, clients, client_contacts

| Column | Format | Aegis |
|--------|--------|-------|
| `client_nickname` | text, *required*, unique | `clients.legacy_id`, `client_contacts.legacy_id` |
| `full_name` | text, *required* | `parties.name`, `clients.legal_name`, `client_contacts.full_name` |
| `client_type` | `Individual` or `Organization`, *required* | `clients.client_type` = `INDIVIDUAL` or `CORPORATE`; `parties.kind` = `PERSON` or `ORGANIZATION` |
| `address_line1`, `address_line2` | text | `client_contacts.address_line1`, `address_line2` |
| `city` | text | `client_contacts.city` |
| `state` | text (two-letter code) | `client_contacts.region` |
| `zip` | text (kept as text so leading zeros stay) | `client_contacts.postal_code` |
| `phone` | text | `client_contacts.phone` |
| `email` | text | `client_contacts.email` |
| `payment_terms_days` | whole number 0 or more; blank means 30 | `clients.payment_terms_days` |
| `notes` | text | `clients.notes` |

Per row the importer creates:

- one `parties` row (`name`, `kind`);
- one `clients` row: `client_number` assigned in Aegis format `CL-YYYY-NNNN`, where `YYYY`
  is the year of the cutover date and `NNNN` counts up from the highest number the firm
  already has for that year (from `0001` when it has none), in order of `client_nickname`;
  `status` = `ACTIVE` when the client has an open matter, otherwise `INACTIVE`;
  `originating_attorney_id` = the responsible timekeeper of the client's earliest opened
  matter (the importing user when the client has no matter); `display_name` empty;
- one `client_contacts` row with `is_primary = true`, `receives_invoices = true`, `country =
  'US'`;
- one `matter_parties` row with role `CLIENT` for each of the client's matters.

Tax IDs are not imported (rule R1).

### matters.csv → matters, matter_team

| Column | Format | Aegis |
|--------|--------|-------|
| `matter_nickname` | text, *required*, unique | `matters.legacy_id` |
| `client_nickname` | text, *required*, a client in `clients.csv` | `matters.client_id` |
| `matter_title` | text, *required* | `matters.title` |
| `practice_area` | text; blank becomes `General` with a warning (`DEFAULTED_VALUE`) | `matters.practice_area` |
| `responsible_timekeeper` | timekeeper nickname, *required* | `matters.responsible_attorney_id`; a `matter_team` row with `team_role = 'RESPONSIBLE'` |
| `billing_arrangement` | `Hourly`, `Flat fee` or `Contingency`, *required* | `matters.billing_arrangement` = `HOURLY`, `FLAT_FEE`, `CONTINGENCY` |
| `open_date` | date, *required* | `matters.opened_date` |
| `close_date` | date, blank while open; not before `open_date` | `matters.closed_date`; `status` = `CLOSED` when set, else `OPEN` |
| `fee_cap` | money more than 0; blank means none | `matters.fee_cap_amount` |

`matter_number` is assigned in Aegis format `YYYY-NNNN-SSS`: `YYYY-NNNN` from the client's
number and `SSS` the matter's place among the client's matters ordered by `open_date`, then
`matter_nickname`, from `001`. The Timeslips nickname is kept only as `legacy_id`. Flat fee
amounts and contingency percents are not in the export; they stay empty and are set in
Aegis before the first bill run.

### timekeepers.csv → users, rate_rules

| Column | Format | Aegis |
|--------|--------|-------|
| `timekeeper_nickname` | text, *required*, unique (usually initials) | `users.legacy_id` |
| `full_name` | text, *required* | `users.full_name` |
| `title` | text | `users.timekeeper_class`: `Partner` → `PARTNER`, `Associate` → `ASSOCIATE`, `Of Counsel` → `OF_COUNSEL`, `Paralegal` → `PARALEGAL`, `Law Clerk` → `LAW_CLERK`, `Staff` or `Secretary` → `STAFF`; any other or blank title leaves it empty with a warning (`UNKNOWN_TITLE`) |
| `default_rate` | rate, 0 or more, *required* | `users.default_rate`; the rate of the `FIRM` rate rule |
| `active` | flag, *required* | `users.status` = `ACTIVE` or `INACTIVE` |

Each timekeeper becomes a `users` row with `is_timekeeper = true`, no roles and no way to sign
in until invited. `email` is required and unique per firm, and the export has none, so it is
the placeholder `<nickname in lower case>@timeslips-import.invalid`; the invitation replaces
it with the real address. A timekeeper whose nickname matches the `legacy_id` of an existing
user of the firm with `legacy_source = 'TIMESLIPS'` is an error (`DUPLICATE_KEY`).

Each timekeeper also gets one `rate_rules` row: `scope = 'FIRM'`, `timekeeper_id` = the user,
no client, matter, class or task code, `rate = default_rate`, `effective_from` = the day after
the cutover date, `effective_to` empty. History is not re-priced, so the rule only prices
new work.

### activities.csv → activity code list (no table of its own)

| Column | Format | Aegis |
|--------|--------|-------|
| `activity_code` | text, *required*, unique | key used by `slips.csv` |
| `description` | text, *required* | not stored |
| `utbms_task_code` | text up to 10 characters, for example `L110` | `time_entries.task_code` of slips with this activity |
| `utbms_activity_code` | text up to 10 characters, for example `A103` or `E101` | `time_entries.activity_code` of time slips; `expenses.expense_code` of expense slips when it starts with `E` |

The list lives only in the staged model and is used to fill the codes on entries and
expenses. The Timeslips activity code itself is not stored.

### slips.csv → time_entries, expenses

| Column | Format | Aegis |
|--------|--------|-------|
| `slip_id` | text, *required*, unique across the whole file | `time_entries.legacy_id` or `expenses.legacy_id` |
| `type` | `Time` or `Expense`, *required* | which table |
| `date` | date, *required* | `time_entries.entry_date` / `expenses.expense_date` |
| `timekeeper_nickname` | *required* for Time; optional for Expense | `time_entries.timekeeper_id` / `expenses.incurred_by` |
| `matter_nickname` | *required* | `matter_id` |
| `activity_code` | optional; when set, a code in `activities.csv` | codes, see activities.csv |
| `description` | text; blank becomes `(no description)` with a warning (`DEFAULTED_VALUE`) | `time_entries.narrative` / `expenses.description` |
| `time_spent` | duration, *required* for Time, blank for Expense | `actual_minutes` and `billable_minutes` (both the same value) |
| `quantity` | quantity, *required* for Expense, blank for Time | `expenses.quantity` |
| `unit_price` | rate, *required* for Expense, blank for Time | `expenses.unit_cost` |
| `rate` | rate, *required* for Time, blank for Expense | `time_entries.rate` |
| `value` | money, 0 or more, *required* | `time_entries.amount` / `expenses.amount` |
| `billable` | flag, *required* | `is_billable` |
| `status` | `Unbilled`, `Billed` or `Hold`, *required* | `status`, see below |
| `invoice_number` | *required* when `status` is `Billed`, blank otherwise | not stored on the entry, see below |

`value` is kept as Timeslips computed it; the importer does not re-price or re-round. The
client's rounding rule is not applied to imported minutes.

Status: `Unbilled` → `RELEASED`, `Billed` → `BILLED`, `Hold` → `RELEASED`. Every imported time
entry has `source = 'IMPORT'`, `rate_source = 'TIMESLIPS'`, `released_at` and `released_by`
set, `is_travel = false` and `guideline_flags = []`. Every imported expense has `kind =
'HARD'` (the export has no hard or soft flag).

Hold slips: a held time entry gets `override_reason` = `Held in Timeslips at cutover; review
before billing.` Expenses have no note column, so a held expense gets no note on the row; the
note is kept only in the import log as a `HOLD_SLIP` warning for that row. Every held slip,
time or expense, gets that `HOLD_SLIP` warning.

Invoice link: the link from a billed slip to its invoice is held only in the staged model and
in the import log. It is not written to `time_entries`, `expenses` or `invoice_lines`, because
imported invoices carry summary lines only (see invoices.csv). The staged model uses the link
for the checks `BILLED_WITHOUT_INVOICE`, `UNKNOWN_INVOICE` and `BILLED_SLIPS_DIFFER`.

### invoices.csv → invoices, invoice_lines

| Column | Format | Aegis |
|--------|--------|-------|
| `invoice_number` | text up to 20 characters, *required*, unique | `invoices.invoice_number` and `invoices.legacy_id` |
| `invoice_date` | date, *required* | `invoice_date`; `due_date` = `invoice_date` + the client's `payment_terms_days` |
| `matter_nickname` | *required* | `matter_id`; `bill_to_client_id` = the matter's client |
| `fees` | money, 0 or more, *required* | `fees_total` |
| `costs` | money, 0 or more, *required* | `expenses_total` |
| `adjustments` | money, may be negative; blank means 0 | `adjustments_total` |
| `total` | money, 0 or more, *required*; must equal `fees + costs + adjustments` | `total` |
| `status` | `Open`, `Paid` or `Void`, *required* | `status`, see below |

The Timeslips number is kept as the invoice number because clients have it on paper. An
invoice number already used by an invoice of the firm is an error (`DUPLICATE_KEY`).
`split_percent = 100`, `layout = 'STANDARD_DETAIL'`, `ledes_format = 'NONE'`, no bill run and
no credit memo link. `period_start` and `period_end` are empty.

History is kept as totals, not re-priced. Each invoice gets:

- one `invoice_lines` row with `source = 'TIME'`, `description = 'Professional services
  (imported from Timeslips)'`, `quantity = 1`, `amount = fees`, no `time_entry_id`;
- one with `source = 'EXPENSE'`, `description = 'Costs (imported from Timeslips)'`,
  `quantity = 1`, `amount = costs`, no `expense_id`;
- when `adjustments` is not 0, one with `source = 'ADJUSTMENT'`, `description =
  'Adjustments (imported from Timeslips)'`, `quantity = 1`, `amount = adjustments`.

All lines have `line_date = invoice_date`, `sort_order` 1, 2, 3 and `rate`, timekeeper and
code columns empty. Billed slips are not copied onto lines.

Status: `Open` and `Paid` → `ISSUED` with `issued_at` = the start of `invoice_date` in the
firm's time zone, stored in UTC (rule D2). Whether it is paid follows from its applications
(A/R rule 1). `Void` → `VOID` with `issued_at` as above, `void_at` = the commit time and
`void_reason` = `Void in Timeslips`. The invoice guard refuses lines on a non-draft invoice,
so the importer inserts each invoice as `DRAFT`, adds its lines, then sets the final status.

### payments.csv → payments, payment_applications

One row per application of a payment to an invoice; a payment applied to three invoices has
three rows with the same `payment_id`. A payment with no applications (all unapplied cash)
has one row with `invoice_number` and `amount_applied` blank.

| Column | Format | Aegis |
|--------|--------|-------|
| `payment_id` | text, *required* | `import_row_map` key of the `payments` row |
| `date` | date, *required* | `payments.received_on`; `payment_applications.applied_on` |
| `client_nickname` | *required* | `payments.client_id` (the payer) |
| `method` | `Check`, `ACH`, `Wire`, `Card`, `Cash` or `Trust`, *required* | `payments.method` = `CHECK`, `ACH`, `WIRE`, `CARD`, `CASH`; `Trust`, see below |
| `reference` | text up to 100 characters | `payments.reference_number` |
| `amount` | money more than 0, *required* | `payments.amount` |
| `invoice_number` | an invoice in `invoices.csv`, or blank | `payment_applications.invoice_id` |
| `amount_applied` | money more than 0; required when `invoice_number` is set, blank otherwise | `payment_applications.amount` |

All rows of one `payment_id` must have the same `date`, `client_nickname`, `method`,
`reference` and `amount` (`PAYMENT_ROWS_DIFFER`), and no invoice may appear twice under one
payment (`DUPLICATE_KEY`). For each payment that is not `Trust` the importer creates one
`payments` row (`bank_account_id` = the operating account setting, `status = 'RECEIVED'`,
`memo` = `Imported from Timeslips payment <payment_id>`) and one `payment_applications` row
per application (`applied_on` = the payment date, no reversal). The part not applied stays
unapplied cash on the payment (A/R rule 3).

### trust.csv → trust_ledger_entries

| Column | Format | Aegis |
|--------|--------|-------|
| `transaction_id` | text, *required*, unique | `import_row_map` key of the ledger row |
| `date` | date, *required* | `transaction_date` |
| `matter_nickname` | *required* | `matter_id`; `client_id` = the matter's client |
| `type` | `Deposit`, `Disbursement`, `Applied to invoice` or `Refund`, *required* | `entry_type` = `DEPOSIT`, `DISBURSEMENT`, `INVOICE_APPLICATION`, `REFUND` |
| `method` | `Check`, `ACH`, `Wire`, `Card`, `Cash` or blank; *required* for `Deposit` | `payment_method` |
| `reference` | text | `reference_number` |
| `payor_payee` | text; *required* for `Deposit` | `payor_payee` |
| `amount` | money more than 0, always positive, *required* | `amount`: as written for `Deposit`, negated for the other types |
| `invoice_number` | *required* for `Applied to invoice`, blank otherwise; an invoice of the same matter | see the trust-paid invoices rule |
| `memo` | text; blank becomes `Imported from Timeslips trust transaction <transaction_id>` | `memo` |

`bank_account_id` is the trust account setting. Rows are posted per matter in date order,
then in `transaction_id` order (numeric order when every id in the file is digits, text order
otherwise), and every row's `running_balance` is the matter balance after it. Deposits are
history and count as cleared: each gets a `trust_deposit_clearances` row with `cleared_at` =
the start of the day after `date` in the firm's time zone, stored in UTC.

`aegis_app` cannot insert ledger rows, and the normal posting path would hold large
disbursements for approval, so batch 8b adds an import posting function that inserts these
rows in order, keeps `matter_trust_balances` (balance and cleared balance) in step, and
refuses a row that would take a matter below zero (`TRUST_NEGATIVE`). No
`trust_disbursement_requests` rows are created: the movements were approved in Timeslips.

### Trust-paid invoices: one path

Trust money applied to an invoice is imported from `trust.csv` only. For each `Applied to
invoice` row the importer creates, in this order:

1. the `trust_ledger_entries` row with `entry_type = 'INVOICE_APPLICATION'` and the negated
   amount (this reduces the matter's trust balance);
2. one `payments` row with `method = 'TRUST'`, `client_id` = the matter's client,
   `bank_account_id` = the trust account, `trust_entry_id` = that ledger row, `amount` = the
   trust amount, `received_on` = the trust date and `memo` = `Imported from Timeslips trust
   transaction <transaction_id>`;
3. one `payment_applications` row for the full amount to the named invoice, `applied_on` =
   the trust date (this reduces the invoice's A/R balance).

This matches A/R rule 5. Rows in `payments.csv` with method `Trust` are never imported as
payments. Each one must match an `Applied to invoice` row in `trust.csv` with the same invoice
number, date and amount equal to its `amount_applied`, each trust row matched at most once;
an unmatched row is an error (`TRUST_PAYMENT_UNMATCHED`). A trust application with no
`payments.csv` row is accepted. Either way the A/R reduction and the trust reduction come from
the same `trust.csv` row, so a trust-paid invoice is never counted twice.

### balances.csv → tie-out control totals (not imported)

| Column | Format | Meaning |
|--------|--------|---------|
| `matter_nickname` | *required*, unique, a matter in `matters.csv` | the matter |
| `unbilled_time_value` | money, *required* | Timeslips' value of the matter's unbilled billable time slips (including Hold) |
| `unbilled_expense_value` | money, *required* | the same for expense slips |
| `ar_balance` | money, *required* | the matter's open A/R (invoices less payments and adjustments; unapplied cash not deducted) |
| `trust_balance` | money, *required* | the matter's trust balance |
| `as_of_date` | date, *required*; must equal the cutover date | the date the report was run for |

These are the control totals the tie-out checks. Nothing from this file is written to Aegis
tables; it is kept with the import.

## Cutover rules

1. **Cutover date.** The cutover date is an import setting and must be the last day of a
   month (`CUTOVER_NOT_MONTH_END`). Everything dated on or before it is history. A slip,
   invoice, payment or trust row dated after it is an error (`DATED_AFTER_CUTOVER`); work
   after the cutover is entered in Aegis.
2. **Locked months.** After the import rows are written, in the same transaction, the
   importer locks every month from the month of the earliest imported date through the month
   that ends on the cutover date: it creates any missing `accounting_periods` row (first to
   last day of the month) and sets `locked_at` and `locked_by` on each. Locking comes last
   because the guards refuse inserts dated in a locked period (rule L4). If one of those months
   is already locked before the import, the dry run reports an error (`PERIOD_ALREADY_LOCKED`)
   and nothing is imported.
3. **Balances must tie out.** Open A/R and trust balances per matter must equal
   `balances.csv` to the cent, and so must every other figure in the tie-out report. Any
   difference refuses the commit.
4. **Unbilled slips.** `Unbilled` slips import as `RELEASED` and are picked up by the first
   Aegis bill run whose cut-off is on or after their date.
5. **Hold slips.** `Hold` slips import as `RELEASED` with the note described under
   slips.csv, so the reviewing attorney sees them on the first pre-bill.
6. **Void invoices.** `Void` invoices import as `VOID`. They count in no A/R balance and no
   billed fees total, and payments cannot be applied to them (`APPLIED_TO_VOID`).
7. **Dry run, then commit.** A dry run parses and validates the files, writes everything in
   a transaction, builds the tie-out report and rolls back. A commit does the same in one
   transaction and commits only when there are no error issues and every tie-out difference
   is 0; otherwise it rolls back and nothing is kept. Warnings never block. The audit reason
   (`app.reason`) for every row is `Timeslips import <import id>`.
8. **Reruns.** A firm has at most one unfinished import (staged, dry-run or failed). Starting
   a new one replaces it: its staged rows, issues and report are discarded. A committed import
   cannot be rerun (`IMPORT_ALREADY_COMMITTED`); its months are locked.

## Validation issues

Every issue has `file`, `row` (the row number defined above; 1 for a header problem, empty
for an issue about the whole file or the cutover), `column` (empty when not about one
column), `severity` (`error` or `warning`), `code` (stable, UPPER_SNAKE, rule E2) and a
plain-English `message` that says what is wrong and how to fix it (rule E1). Messages name
keys, numbers and amounts only; they never quote slip descriptions, trust memos or bank
details (rule R4). Any error blocks the commit.

| Code | Severity | When |
|------|----------|------|
| `MISSING_COLUMN` | error | A required column is not in the header. |
| `UNKNOWN_COLUMN` | warning | The header has a column this layout does not define. |
| `REQUIRED_VALUE` | error | A required cell is blank. |
| `DEFAULTED_VALUE` | warning | A blank optional cell was given the default named above. |
| `DUPLICATE_KEY` | error | A key repeats within its file (for `payments.csv`, an invoice repeats under one payment), or matches a key or invoice number the firm already has. |
| `UNKNOWN_CLIENT` | error | A `client_nickname` is not in `clients.csv`. |
| `UNKNOWN_MATTER` | error | A `matter_nickname` is not in `matters.csv`. |
| `UNKNOWN_TIMEKEEPER` | error | A timekeeper nickname is not in `timekeepers.csv`. |
| `UNKNOWN_ACTIVITY` | error | An `activity_code` is not in `activities.csv`. |
| `UNKNOWN_INVOICE` | error | An `invoice_number` is not in `invoices.csv`. |
| `BAD_DATE` | error | A date is not a real `MM/DD/YYYY` date, or a close date is before its open date. |
| `BAD_DURATION` | error | A duration is not `h:mm` or decimal hours, or is negative. |
| `BAD_MONEY` | error | A money, rate or quantity cell does not parse, has too many decimals, or is negative or zero where this document says it may not be. |
| `BAD_CHOICE` | error | A choice or flag cell holds a value not listed for that column. |
| `UNKNOWN_TITLE` | warning | A timekeeper title maps to no timekeeper class. |
| `WRONG_SLIP_FIELDS` | error | A Time slip has quantity or unit price, or an Expense slip has time spent or rate. |
| `VALUE_MISMATCH` | warning | A slip's value differs by more than $0.01 from time × rate (`amount_for_minutes`) or quantity × unit price (`line_amount`). |
| `BILLED_WITHOUT_INVOICE` | error | A `Billed` slip has no invoice number. |
| `INVOICE_ON_UNBILLED` | error | An `Unbilled` or `Hold` slip has an invoice number. |
| `BILLED_SLIPS_DIFFER` | warning | The billed time (or expense) slips of a non-void invoice add up to a value other than its `fees` (or `costs`); write-downs at billing explain most cases. |
| `BILLED_ON_VOID_INVOICE` | warning | A `Billed` slip names a `Void` invoice; it is still imported as `BILLED`. |
| `MATTER_MISMATCH` | error | A billed slip or trust application names an invoice of another matter. |
| `HOLD_SLIP` | warning | The slip was on Hold; it imports as `RELEASED` with the note above. |
| `INVOICE_TOTAL_MISMATCH` | error | An invoice's `fees + costs + adjustments` is not its `total`, or `fees`, `costs` or `total` is negative. |
| `INVOICE_STATUS_MISMATCH` | warning | A `Paid` invoice keeps a balance above 0 after its applications, or an `Open` one has none. |
| `PAYMENT_ROWS_DIFFER` | error | Rows of one payment disagree on date, client, method, reference or amount. |
| `PAYER_MISMATCH` | error | A payment is applied to an invoice billed to another client. |
| `OVER_APPLIED_INVOICE` | error | The applications to an invoice (from `payments.csv` and `trust.csv` together) exceed its total. |
| `OVER_APPLIED_PAYMENT` | error | The amounts applied under one payment exceed its amount. |
| `APPLIED_TO_VOID` | error | A payment or trust application names a `Void` invoice. |
| `APPLIED_TOO_EARLY` | error | A payment or trust application is dated before the invoice date. |
| `TRUST_PAYMENT_UNMATCHED` | error | A `Trust` row in `payments.csv` has no matching `Applied to invoice` row in `trust.csv`. |
| `TRUST_NEGATIVE` | error | Posting the matter's trust rows in order takes its balance below zero at this row. |
| `TRUST_ACCOUNT_REQUIRED` | error | `trust.csv` has rows and no trust bank account is set. |
| `MISSING_CONTROL_ROW` | warning | A matter in `matters.csv` has no row in `balances.csv`; its control totals are taken as 0. |
| `AS_OF_MISMATCH` | error | A `balances.csv` `as_of_date` is not the cutover date. |
| `CUTOVER_NOT_MONTH_END` | error | The cutover date is not the last day of a month. |
| `DATED_AFTER_CUTOVER` | error | A slip, invoice, payment or trust row is dated after the cutover date. |
| `PERIOD_ALREADY_LOCKED` | error | A month the import would lock is already locked. |
| `IMPORT_ALREADY_COMMITTED` | error | The firm already has a committed Timeslips import. |

A `balances.csv` row whose matter is not in `matters.csv` is reported as `UNKNOWN_MATTER`.

## Tie-out report

The report is built from the dry run and again at commit. The import is accepted only when
every difference in it is 0.

### Balances

One row per matter (every matter in `matters.csv`, ordered by Aegis matter number), then one
firm totals row that adds up the matter rows. Each measure has three columns: **Timeslips**,
**Aegis** and **Difference** (Aegis minus Timeslips). Money is compared to the cent; hours
are compared in whole minutes and shown as hours with two decimals (rule T3).

| Measure | Timeslips | Aegis |
|---------|-----------|-------|
| Unbilled time value | `balances.csv` `unbilled_time_value` | sum of `time_entries.amount` for the matter's imported entries with `status = 'RELEASED'` and `is_billable = true` |
| Unbilled expense value | `balances.csv` `unbilled_expense_value` | sum of `expenses.amount` for the matter's imported expenses with `status = 'RELEASED'` and `is_billable = true` |
| A/R balance | `balances.csv` `ar_balance` | sum of `aegis_invoice_balance` over the matter's imported invoices that are `ISSUED` or `SENT` |
| Trust balance | `balances.csv` `trust_balance` | `matter_trust_balances.balance` (0 when the matter has no trust rows) |
| Total hours | sum of `time_spent` of every Time slip of the matter in `slips.csv` (all statuses, billable or not) | sum of `actual_minutes` of the matter's imported time entries |
| Total billed fees | sum of `fees` of the matter's non-void invoices in `invoices.csv` | sum of `fees_total` of the matter's imported invoices that are not `VOID` |

### Counts

One row per file with the rows in the file, the rows imported and the difference, which must
be 0.

| File | In the file | Imported |
|------|-------------|----------|
| clients | data rows | `clients` rows created |
| matters | data rows | `matters` rows created |
| timekeepers | data rows | `users` rows created |
| slips | data rows (also shown split into Time and Expense) | `time_entries` plus `expenses` rows created |
| invoices | data rows | `invoices` rows created |
| payments | distinct `payment_id` values whose method is not `Trust` | `payments` rows created with a method other than `TRUST` |
| trust transactions | data rows | `trust_ledger_entries` rows created |

The payments row also shows, for information, the number of `Trust` payment ids matched to
`trust.csv` and the number of `TRUST` payments created from `trust.csv`.

### Accepting

The report header shows the firm, the cutover date, the import id, the time it was built and
the result: **Accepted** when every difference is 0 and there are no error issues, otherwise
**Not accepted** with the number of differing figures and the number of errors. The report
of the committed import is kept with it and can be downloaded as CSV.
