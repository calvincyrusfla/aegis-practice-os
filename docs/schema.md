# Aegis core schema (migrations 0002 to 0005)

This document describes the tables created by migration `0002_core_schema`, the trust
posting added by `0003_trust_posting` and the time capture tables added by
`0004_time_capture` and the billing tables added by `0005_billing`. The SQLAlchemy
models in `aegis/models/` mirror it exactly.

Common rules (see `docs/conventions.md`):

- Primary keys are UUIDs with the server default `aegis_uuid7()` (UUIDv7). Python code uses
  `aegis.core.ids.uuid7`.
- Every firm-scoped table has `firm_id UUID NOT NULL` referencing `firms` (`ON DELETE RESTRICT`)
  and an index starting with `firm_id`.
- Enumerations are `VARCHAR` with `CHECK` constraints, values in UPPER_SNAKE.
- Money is `NUMERIC(14,2)`, rates are `NUMERIC(12,4)`, instants are `TIMESTAMPTZ`.
- Key tables (`users`, `clients`, `client_contacts`, `matters`) carry `legacy_source` and
  `legacy_id`, unique per firm when `legacy_id` is set.

## Platform

### firms

| Column | Type | Rule |
|--------|------|------|
| firm_id | UUID | Primary key |
| name | VARCHAR | Required |
| timezone | VARCHAR(64) | Default `America/New_York` |
| currency | CHAR(3) | Default and only value `USD` |
| disbursement_approval_threshold | NUMERIC(14,2) | Default 5000.00 |
| created_at, updated_at | TIMESTAMPTZ | Default now; `updated_at` kept by trigger |

### users

| Column | Type | Rule |
|--------|------|------|
| user_id | UUID | Primary key |
| firm_id | UUID | Required |
| email | CITEXT | Required; unique per firm |
| full_name | VARCHAR | Required |
| status | VARCHAR | `ACTIVE` or `INACTIVE` |
| is_timekeeper | BOOLEAN | Required |
| timekeeper_class | VARCHAR | `PARTNER`, `ASSOCIATE`, `OF_COUNSEL`, `PARALEGAL`, `LAW_CLERK`, `STAFF`; optional |
| default_rate | NUMERIC(12,4) | Optional |
| bar_number | VARCHAR | Optional |
| legacy_source, legacy_id | VARCHAR | Optional |

### roles and user_roles

| Column | Type | Rule |
|--------|------|------|
| roles.role_id | UUID | Primary key |
| roles.role_key | VARCHAR | `MANAGING_PARTNER`, `PARTNER`, `OF_COUNSEL`, `ASSOCIATE`, `PARALEGAL`, `LAW_CLERK`, `BILLING_ADMIN`, `BOOKKEEPER`; unique per firm |
| roles.name | VARCHAR | Required |
| user_roles.user_id, role_id | UUID | Composite primary key |
| user_roles.firm_id | UUID | Required |

### accounting_periods

| Column | Type | Rule |
|--------|------|------|
| period_id | UUID | Primary key |
| period_start, period_end | DATE | `period_end > period_start`; `period_start` unique per firm |
| locked_at | TIMESTAMPTZ | Set when the period is locked |
| locked_by | UUID | Optional, references `users` |

### audit_log

| Column | Type | Rule |
|--------|------|------|
| audit_id | UUID | Primary key |
| table_name | VARCHAR | Table that changed |
| row_id | TEXT | Primary key of the changed row; composite keys joined with `:` |
| action | VARCHAR | `INSERT`, `UPDATE`, `DELETE` |
| before, after | JSONB | Row values; `tax_id_encrypted` removed |
| actor_user_id | UUID | From `app.user_id`; may be empty |
| reason | TEXT | From `app.reason`; may be empty |
| at | TIMESTAMPTZ | Defaults to now |

Index on `(firm_id, table_name, row_id)`.

## Parties

### clients

| Column | Type | Rule |
|--------|------|------|
| client_id | UUID | Primary key |
| client_number | VARCHAR(20) | Unique per firm |
| client_type | VARCHAR | `INDIVIDUAL`, `CORPORATE`, `GOVERNMENT`, `ESTATE_TRUST` |
| legal_name | VARCHAR | Required |
| display_name | VARCHAR | Optional |
| status | VARCHAR | `PROSPECT`, `ACTIVE`, `INACTIVE`, `ARCHIVED`, `CONFLICT_BLOCKED` |
| originating_attorney_id | UUID | References `users` |
| payment_terms_days | INTEGER | Default 30, at least 0 |
| tax_id_encrypted | BYTEA | Optional; never copied to the audit log |
| tax_id_last4 | CHAR(4) | Optional |
| notes | TEXT | Optional |
| legacy_source, legacy_id | VARCHAR | Optional |

### client_contacts

| Column | Type | Rule |
|--------|------|------|
| contact_id | UUID | Primary key |
| client_id | UUID | References `clients`, `ON DELETE CASCADE` |
| full_name | VARCHAR | Required |
| role_title, phone | VARCHAR | Optional |
| email | CITEXT | Optional |
| address_line1, address_line2, city, region, postal_code | VARCHAR | Optional |
| country | CHAR(2) | Default `US` |
| is_primary, receives_invoices | BOOLEAN | Required |
| legacy_source, legacy_id | VARCHAR | Optional |

### parties

| Column | Type | Rule |
|--------|------|------|
| party_id | UUID | Primary key |
| name | VARCHAR | Required |
| normalized_name | VARCHAR | Filled by trigger (see below) |
| kind | VARCHAR | `PERSON` or `ORGANIZATION` |

`normalized_name` is lower case with punctuation removed, trailing entity words (llc, inc,
corp, co, company, ltd, lp, llp, pa, pc, pllc and similar) removed and spaces collapsed. It has
a GIN trigram index for fuzzy conflict searches.

## Matters

### matters

| Column | Type | Rule |
|--------|------|------|
| matter_id | UUID | Primary key |
| client_id | UUID | References `clients` |
| matter_number | VARCHAR(30) | Unique per firm |
| title, practice_area | VARCHAR | Required |
| billing_arrangement | VARCHAR | `HOURLY`, `FLAT_FEE`, `CONTINGENCY`, `HYBRID`, `PRO_BONO` |
| status | VARCHAR | `INTAKE`, `OPEN`, `PENDING_SETTLEMENT`, `STAYED`, `CLOSED` |
| responsible_attorney_id | UUID | References `users` |
| opened_date, closed_date | DATE | `closed_date` only when status is `CLOSED` |
| engagement_signed_at | TIMESTAMPTZ | Optional |
| fee_cap_amount | NUMERIC(14,2) | Optional |
| contingency_percent | NUMERIC(5,2) | Optional |
| claim_number, jurisdiction_code | VARCHAR | Optional |
| legacy_source, legacy_id | VARCHAR | Optional |

### matter_parties

Primary key `(matter_id, party_id, role)`. `role` is `CLIENT`, `ADVERSE_PARTY`,
`OPPOSING_COUNSEL`, `INSURER`, `CO_DEFENDANT`, `WITNESS`, `JUDGE` or `RELATED_ENTITY`.

### matter_team

Primary key `(matter_id, user_id)`. `team_role` is `RESPONSIBLE`, `MEMBER` or
`BILLING_CONTACT`. `rate_override` is `NUMERIC(12,4)`, optional.

### ethical_walls

| Column | Type | Rule |
|--------|------|------|
| wall_id | UUID | Primary key |
| matter_id, user_id | UUID | Unique together; a row blocks that user from that matter |
| reason | TEXT | Required |
| created_by | UUID | References `users` |
| created_at | TIMESTAMPTZ | Defaults to now |

## Trust

### bank_accounts

| Column | Type | Rule |
|--------|------|------|
| bank_account_id | UUID | Primary key |
| kind | VARCHAR | `TRUST` or `OPERATING` |
| trust_type | VARCHAR | `IOLTA` or `SEPARATE_INTEREST`; required for trust accounts, empty otherwise |
| bank_name, display_name | VARCHAR | Required |
| account_last4 | CHAR(4) | Required |
| is_active | BOOLEAN | Required |

### matter_trust_balances

| Column | Type | Rule |
|--------|------|------|
| matter_id | UUID | Primary key, references `matters` |
| bank_account_id | UUID | References `bank_accounts` |
| balance | NUMERIC(14,2) | Default 0, never below 0 |
| cleared_balance | NUMERIC(14,2) | Default 0, between 0 and `balance` |
| pending_amount | NUMERIC(14,2) | Added by 0003. Default 0, never below 0; the sum of the matter's `PENDING` disbursement requests |
| updated_at | TIMESTAMPTZ | Kept by trigger |

The available balance is `cleared_balance - pending_amount`, never shown below 0. Only the
available balance can be disbursed or applied.

### trust_ledger_entries

| Column | Type | Rule |
|--------|------|------|
| entry_id | UUID | Primary key |
| matter_id, client_id, bank_account_id | UUID | References, `ON DELETE RESTRICT` |
| entry_type | VARCHAR | `DEPOSIT`, `INVOICE_APPLICATION`, `DISBURSEMENT`, `REFUND`, `REVERSAL`, `TRANSFER_IN`, `TRANSFER_OUT` |
| amount | NUMERIC(14,2) | Never 0. Positive for `DEPOSIT` and `TRANSFER_IN`; negative for `INVOICE_APPLICATION`, `DISBURSEMENT`, `REFUND`, `TRANSFER_OUT` |
| running_balance | NUMERIC(14,2) | Never below 0 |
| transaction_date | DATE | Required |
| cleared_at | TIMESTAMPTZ | Optional |
| payment_method | VARCHAR | `CHECK`, `ACH`, `WIRE`, `CARD`, `CASH`, `INTERNAL`; optional |
| reference_number, payor_payee | VARCHAR | Optional |
| memo | TEXT | Required |
| reverses_entry_id | UUID | References the original entry; required for `REVERSAL` |
| created_by | UUID | References `users` |
| created_at | TIMESTAMPTZ | Defaults to now |

Index on `(matter_id, created_at)`.

`cleared_at` is set only for deposits that clear on posting (`WIRE`, `INTERNAL`). Clearing a
deposit later never updates the ledger row; it adds a row to `trust_deposit_clearances`.

## Trust posting (migration 0003)

Migration `0003_trust_posting` adds the tables below and the functions that post every trust
movement. All three tables are firm-scoped with row-level security and the audit trigger.

### trust_hold_periods

| Column | Type | Rule |
|--------|------|------|
| firm_id | UUID | Part of the primary key |
| payment_method | VARCHAR | `CHECK`, `ACH`, `WIRE`, `CARD`, `CASH`; part of the primary key |
| hold_days | INTEGER | 0 or more |

Used to suggest an expected cleared date. When a firm has no row for a method, the service
uses the defaults CHECK 5, ACH 3, CARD 2, WIRE 0, CASH 0 days. These are firm settings, not
legal rules.

### trust_deposit_clearances

| Column | Type | Rule |
|--------|------|------|
| clearance_id | UUID | Primary key |
| entry_id | UUID | References `trust_ledger_entries`; unique (a deposit clears once); must be a `DEPOSIT` or `TRANSFER_IN` |
| cleared_at | TIMESTAMPTZ | Required |
| cleared_by | UUID | References `users` |
| created_at | TIMESTAMPTZ | Defaults to now |

Append-only. A deposit is cleared when it has a row here.

### trust_disbursement_requests

| Column | Type | Rule |
|--------|------|------|
| request_id | UUID | Primary key |
| matter_id, bank_account_id | UUID | References |
| amount | NUMERIC(14,2) | More than 0 |
| entry_type | VARCHAR | `DISBURSEMENT`, `REFUND`, `INVOICE_APPLICATION`, `TRANSFER_OUT` |
| payee | VARCHAR | Required |
| memo | TEXT | Required |
| reference_number | VARCHAR | Optional |
| requested_by | UUID | References `users` |
| requested_at | TIMESTAMPTZ | Defaults to now |
| status | VARCHAR | `PENDING`, `APPROVED`, `REJECTED`, `CANCELLED`; default `PENDING` |
| decided_by | UUID | References `users`; never equal to `requested_by` |
| decided_at | TIMESTAMPTZ | Set once decided |
| decision_note | TEXT | Optional |
| posted_entry_id | UUID | References the ledger row posted on approval |

A check ties the status to the decision columns: `PENDING` has no decision and no posted
entry, `APPROVED` has both, `REJECTED` and `CANCELLED` have a decision but no posted entry.

A request below the firm's threshold posts at once with status `APPROVED`. Its `decided_by`
stays empty, because the check `decided_by <> requested_by` forbids naming the requester
(the order asked for `decided_by = requester`; this departs from it on purpose).

### Posting functions

All functions are `SECURITY DEFINER` with `search_path = public, pg_catalog`. Each takes the
firm from `aegis_current_firm()` and the acting user from `app.user_id`, and first locks the
matter's `matter_trust_balances` row with `SELECT ... FOR UPDATE`, so concurrent movements on
one matter run one after another. Errors are raised with a message that starts with the
error code and a colon, for example `TRUST_OVERDRAFT: ...`. Every ledger row's
`running_balance` is the matter balance after that row.

| Function | Returns | What it does | Error codes |
|----------|---------|--------------|-------------|
| `aegis_trust_deposit(matter, bank_account, amount, date, method, reference, payor, memo)` | entry id | Posts a `DEPOSIT` (client from the matter), creating the balance row on the first deposit. `WIRE` and `INTERNAL` clear at once; other methods stay uncleared | `MATTER_NOT_FOUND`, `INVALID_AMOUNT`, `DATE_REQUIRED`, `INVALID_METHOD`, `PAYOR_REQUIRED`, `BANK_ACCOUNT_INVALID`, `BANK_ACCOUNT_MISMATCH`, `PERIOD_LOCKED` |
| `aegis_trust_clear_deposit(entry, cleared_at)` | nothing | Records the clearance and adds the amount to `cleared_balance` | `ENTRY_NOT_FOUND`, `NOT_A_DEPOSIT`, `ALREADY_CLEARED`, `ALREADY_REVERSED` |
| `aegis_trust_request(matter, bank_account, entry_type, amount, payee, memo, reference)` | request id | Below the firm's `disbursement_approval_threshold` posts at once; at or above it the request stays `PENDING` and adds to `pending_amount` | `MATTER_NOT_FOUND`, `INVALID_ENTRY_TYPE`, `INVALID_AMOUNT`, `PAYEE_REQUIRED`, `MEMO_REQUIRED`, `BANK_ACCOUNT_MISMATCH`, `TRUST_OVERDRAFT` (more than `balance - pending_amount`), `FUNDS_NOT_CLEARED` (more than the available balance) |
| `aegis_trust_decide(request, approve, note)` | entry id on approval, NULL on rejection | Approval posts the ledger row (negative amount) and releases the pending amount; rejection only releases it | `REQUEST_NOT_FOUND`, `SELF_APPROVAL`, `NOT_PENDING`, `DECISION_REQUIRED`, `FUNDS_NOT_CLEARED` |
| `aegis_trust_reverse(entry, reason)` | entry id | Posts a `REVERSAL` with the opposite amount naming the original. If the original is in a locked period, the reversal is dated today in the firm's time zone | `REASON_REQUIRED` (under 10 characters), `ENTRY_NOT_FOUND`, `BALANCE_MISSING`, `CANNOT_REVERSE_REVERSAL`, `ALREADY_REVERSED`, `TRUST_OVERDRAFT` |
| `aegis_trust_available(matter)` | `balance, cleared_balance, pending_amount, available` | Reads the matter's balances (zeros before the first deposit) | `MATTER_NOT_FOUND` |

Every function also refuses with `FIRM_REQUIRED` when no firm is set and `USER_REQUIRED` when
`app.user_id` is not an active user of the firm.

Private helpers, not executable by `aegis_app`: `aegis_trust_fail(code, message)`,
`aegis_trust_money(amount)`, `aegis_trust_firm()`, `aegis_trust_actor(firm)` and
`aegis_trust_today(firm)`.

Returned deposits on overdrawn matters (trust rule 6: record the bank's action, flag the
matter overdrawn and alert the bookkeeper and responsible attorney) come in a later batch.
For now, reversing a deposit that would take the matter below zero is refused with
`TRUST_OVERDRAFT`.

## Python trust service

`aegis.trust.TrustService(session)` wraps the posting functions, with a session from
`firm_session`. Use a new `firm_session` for each action: a failed call aborts the transaction.
Amounts go in as `Decimal`, `int` or `str` and are rounded to cents; a `float` raises
`TypeError`. Money comes back as `Decimal` in cents.

| Method | Calls | Returns |
|--------|-------|---------|
| `deposit(matter_id, bank_account_id, amount, on, method, reference, payor, memo)` | `aegis_trust_deposit` | entry id |
| `clear_deposit(entry_id, cleared_at=None)` | `aegis_trust_clear_deposit` (none means now, UTC) | nothing |
| `request(matter_id, bank_account_id, entry_type, amount, payee, memo, reference=None)` | `aegis_trust_request` | `RequestResult(request_id, status, posted_entry_id)` |
| `approve(request_id, note=None)` / `reject(request_id, note)` | `aegis_trust_decide` | entry id / nothing |
| `reverse(entry_id, reason)` | `aegis_trust_reverse` | entry id |
| `balance(matter_id)` | `aegis_trust_available` | `TrustBalance(balance, cleared_balance, pending_amount, available)` |
| `pending_requests(matter_id=None)` | reads `trust_disbursement_requests` | `PENDING` rows, oldest first |
| `expected_cleared_date(method, received)` | reads `trust_hold_periods` | date; firm row, else CHECK 5, ACH 3, CARD 2, WIRE 0, CASH 0 calendar days |

Errors (`aegis.trust.errors`, all `TrustError` with the database code and message):
`TrustOverdraft`, `FundsNotCleared`, `SelfApproval`, `NotPending`, `AlreadyCleared`,
`AlreadyReversed`, `CannotReverseReversal`, `ReasonRequired`, `NotADeposit`, `TrustInputError`
(the input and bank account codes), `TrustNotFound` (`ENTRY_NOT_FOUND`, `REQUEST_NOT_FOUND`,
`MATTER_NOT_FOUND`, `BALANCE_MISSING`) and `TrustContextError` (`FIRM_REQUIRED`,
`USER_REQUIRED`). `PERIOD_LOCKED` becomes `aegis.errors.PeriodLocked`. `translate(exc)` does the
mapping and returns the error unchanged when it carries no code.

## Time capture (migration 0004)

Migration `0004_time_capture` adds six firm-scoped tables, each with row-level security, the
audit trigger and the `updated_at` trigger. Models: `aegis.models.billing_setup`
(`GuidelineSetRow`, `ClientBillingSettings`, `RateRuleRow`) and `aegis.models.time`
(`TimeEntry`, `Timer`, `ActivitySignal`).

### guideline_sets

| Column | Type | Rule |
|--------|------|------|
| set_id | UUID | Primary key |
| name | VARCHAR(120) | Unique per firm |
| definition | JSONB | Required; the output of `aegis.guidelines.GuidelineSet.to_dict()` |
| created_at, updated_at | TIMESTAMPTZ | Default now |

### client_billing_settings

| Column | Type | Rule |
|--------|------|------|
| client_id | UUID | Primary key, references `clients` |
| rounding_increment_minutes | INTEGER | Default 6, between 1 and 60 |
| rounding_mode | VARCHAR | `UP`, `NEAREST`, `DOWN`; default `UP` |
| minimum_minutes | INTEGER | Default 0, at least 0 |
| guideline_set_id | UUID | Optional, references `guideline_sets` |
| ledes_format | VARCHAR | `NONE`, `LEDES_1998B`, `LEDES_1998BI`; default `NONE` |
| updated_at | TIMESTAMPTZ | Kept by trigger |

A client without a row uses the firm default rounding: 6 minutes, rounded up, no minimum.

### rate_rules

| Column | Type | Rule |
|--------|------|------|
| rule_id | UUID | Primary key |
| scope | VARCHAR | `FIRM`, `CLIENT`, `MATTER` |
| client_id, matter_id | UUID | Optional, references `clients` and `matters` |
| timekeeper_id | UUID | Optional, references `users` |
| timekeeper_class | VARCHAR | The `users.timekeeper_class` values; optional |
| task_code | VARCHAR(10) | Optional |
| rate | NUMERIC(12,4) | At least 0 |
| effective_from | DATE | Required |
| effective_to | DATE | Optional; not before `effective_from` |

Index on `(firm_id, scope)`. The checks mirror `aegis.billing.rates.RateRule`: a `FIRM` rule
names no client or matter, a `CLIENT` rule names a client but no matter, a `MATTER` rule names
both; a rule names a timekeeper or a timekeeper class, not both; a rule with a task code cannot
also name a timekeeper class unless it is a `MATTER` rule, and a `FIRM` rule with a task code
must name a timekeeper.

### time_entries

| Column | Type | Rule |
|--------|------|------|
| entry_id | UUID | Primary key |
| matter_id, timekeeper_id | UUID | References `matters` and `users` |
| entry_date | DATE | Required |
| actual_minutes, billable_minutes | INTEGER | At least 0 |
| narrative | TEXT | Required |
| task_code, activity_code | VARCHAR(10) | Optional |
| is_billable, is_travel | BOOLEAN | Default true and false |
| status | VARCHAR | `DRAFT`, `RELEASED`, `BILLED`, `WRITTEN_OFF`; default `DRAFT` |
| rate | NUMERIC(12,4) | Optional while draft |
| amount | NUMERIC(14,2) | Optional while draft |
| rate_source | TEXT | Optional; how the rate was found |
| rounding | JSONB | Optional; the rounding rule used (increment, mode, minimum) |
| guideline_flags | JSONB | Default `[]` |
| override_reason | TEXT | Optional |
| source | VARCHAR | `MANUAL`, `TIMER`, `SUGGESTION`, `IMPORT`, `DEMO`; default `MANUAL` |
| released_at, released_by | TIMESTAMPTZ, UUID | Set on release; `released_by` references `users` |
| created_by | UUID | References `users` |
| legacy_source, legacy_id | VARCHAR | Optional; unique per firm when `legacy_id` is set |

Anything but `DRAFT` needs `released_at`, `released_by`, `rate` and `amount`. Indexes on
`(firm_id, timekeeper_id, entry_date)` and `(firm_id, matter_id, status)`.

The trigger `aegis_time_entry_guard()` runs before every insert, update and delete:

| Case | Error code |
|------|------------|
| Update or delete of a `BILLED` entry | `ENTRY_BILLED` |
| Delete of an entry that is not `DRAFT` | `ENTRY_NOT_DRAFT` |
| Insert, a change of `entry_date`, or a change of status away from `DRAFT`, dated in a locked accounting period | `PERIOD_LOCKED` |

### timers

| Column | Type | Rule |
|--------|------|------|
| timer_id | UUID | Primary key |
| user_id | UUID | References `users` |
| matter_id | UUID | Optional, references `matters` |
| narrative | TEXT | Optional |
| state | VARCHAR | `RUNNING`, `PAUSED`, `STOPPED` |
| started_at | TIMESTAMPTZ | Set exactly when `RUNNING` |
| accumulated_seconds | INTEGER | Default 0, at least 0 |
| entry_id | UUID | Optional, references `time_entries`; set when stopped into an entry |

A unique partial index on `(user_id) WHERE state = 'RUNNING'` allows one running timer per user.

### activity_signals

| Column | Type | Rule |
|--------|------|------|
| signal_id | UUID | Primary key |
| user_id | UUID | References `users` |
| matter_id | UUID | Optional, references `matters` |
| source | VARCHAR | `EMAIL`, `DOCUMENT`, `CALENDAR`, `DEADLINE`, `CALL` |
| occurred_at | TIMESTAMPTZ | Required |
| measured_minutes | INTEGER | Optional, at least 0 |
| title | VARCHAR(200) | Required |
| detail, suggested_narrative | TEXT | Optional |
| suggested_task_code, suggested_activity_code | VARCHAR(10) | Optional |
| status | VARCHAR | `OPEN`, `ACCEPTED`, `MERGED`, `DISMISSED`; default `OPEN` |
| entry_id | UUID | Optional, references `time_entries` |
| decided_at | TIMESTAMPTZ | Optional |

Index on `(firm_id, user_id, status, occurred_at)`.

## Billing

Added by `0005_billing`. All tables are firm-scoped with row-level security and the audit
trigger. Enumerations are `VARCHAR` with `CHECK` constraints.

### expenses

| Column | Type | Rule |
|--------|------|------|
| expense_id | UUID | Primary key |
| matter_id | UUID | References `matters` |
| incurred_by | UUID | Optional, references `users` |
| expense_date | DATE | Required |
| description | TEXT | Required |
| quantity | NUMERIC(10,2) | Default 1 |
| unit_cost | NUMERIC(12,4) | Optional |
| amount | NUMERIC(14,2) | At least 0 |
| expense_code | VARCHAR(10) | Optional UTBMS E-code |
| kind | VARCHAR | `HARD`, `SOFT` |
| is_billable | BOOLEAN | Default true |
| status | VARCHAR | `DRAFT`, `RELEASED`, `BILLED`, `WRITTEN_OFF`; default `DRAFT` |
| receipt_ref | TEXT | Optional |
| created_by | UUID | References `users` |
| legacy_source, legacy_id | VARCHAR | Optional; unique per firm when `legacy_id` is set |

The trigger `aegis_expense_guard()` refuses update or delete of a `BILLED` expense
(`EXPENSE_BILLED`), delete of anything but a `DRAFT` expense (`EXPENSE_NOT_DRAFT`), and an
insert, a change of `expense_date` or a change of status away from `DRAFT` dated in a locked
period (`PERIOD_LOCKED`).

### matter_billing_terms, matter_fee_milestones, matter_split_payers

`matter_billing_terms` has one row per matter (primary key `matter_id`): `flat_fee_amount`,
`flat_fee_bill_on` (`OPENING`, `COMPLETION`, `MILESTONES`), `hybrid_monthly_amount`,
`hybrid_included_minutes`, `budget_amount`, `invoice_layout` (`STANDARD_DETAIL`,
`SUMMARY_BY_TIMEKEEPER`; default `STANDARD_DETAIL`) and `trust_apply_consent` (`YES`, `NO`,
`ASK`; default `NO`). The fee cap and contingency percent stay on `matters`.

`matter_fee_milestones` lists the milestones of a flat fee: `description`, `amount`,
`sequence`, `completed_on` and `billed_invoice_id`.

`matter_split_payers` has primary key `(matter_id, client_id)`, `percent` (above 0, at most
100) and `is_primary`. A deferred constraint trigger refuses a commit where the percents of a
matter do not add up to 100.00 (`SPLIT_NOT_100`).

### bill_runs, prebills, prebill_lines

`bill_runs`: `name`, `period_start`, `cut_off`, `status` (`OPEN`, `FINALIZING`, `CLOSED`),
`created_by`, `closed_at`; index on `(firm_id, cut_off)`.

`prebills`: one per matter in a run (unique `(bill_run_id, matter_id)`); `state` (`BUILT`,
`ATTORNEY_REVIEW`, `READY`, `HELD`, `FINALIZED`), `reviewer_id`, `fees_total`,
`expenses_total`, `adjustments_total`, `total`, `flag_count`, `warnings` (JSONB, default
`[]`), `reviewed_at`.

`prebill_lines`: `source` (`TIME`, `EXPENSE`, `FLAT_FEE`, `HYBRID_FEE`, `ADJUSTMENT`) with
exactly the matching `time_entry_id` or `expense_id` set, `line_date`, `description`,
`quantity`, `rate`, `amount`, `included`, `writedown_amount` (at least 0, default 0),
`writedown_reason` (`COURTESY`, `INEFFICIENCY`, `CLIENT_GUIDELINE`, `RATE_DISCOUNT`,
`DUPLICATE`, `NON_BILLABLE_WORK`, `OTHER`; required when the write-down is above 0),
`writedown_note`, `edited_description`, `flags` (JSONB) and `sort_order`.

### invoices and invoice_lines

`invoices`: `invoice_number` (VARCHAR(20), empty only while `DRAFT`; unique per firm),
`bill_run_id`, `matter_id`, `bill_to_client_id`, `split_percent` (default 100),
`invoice_date`, `due_date`, `period_start`, `period_end`, `status` (`DRAFT`, `ISSUED`,
`SENT`, `VOID`), `fees_total`, `expenses_total`, `adjustments_total`, `total`, `layout`,
`ledes_format`, `issued_at`, `issued_by`, `sent_at`, `sent_via` (`EMAIL`, `PORTAL`,
`EBILLING`, `PRINT`), `void_at`, `void_reason`, `credit_of_invoice_id` and the legacy
columns. A credit memo is an invoice with `credit_of_invoice_id` set and negative totals;
totals can be negative only then.

`invoice_lines`: `source` (`TIME`, `EXPENSE`, `FLAT_FEE`, `HYBRID_FEE`, `ADJUSTMENT`,
`CREDIT`), `time_entry_id`, `expense_id`, `line_date`, `timekeeper_id`, `timekeeper_name`,
`timekeeper_class`, `description`, `task_code`, `activity_code`, `expense_code`, `quantity`,
`rate`, `amount`, `writedown_amount`, `sort_order`. Values are copied at issue time, so
later edits elsewhere never change an invoice.

The trigger `aegis_invoice_guard()` runs on both tables:

| Case | Error code |
|------|------------|
| Delete of an invoice or line once the invoice is `ISSUED`, `SENT` or `VOID` | `INVOICE_ISSUED` |
| Update of a non-draft invoice other than the status moving forward (`ISSUED` to `SENT`, `ISSUED` to `VOID`, `SENT` to `VOID`) and the `sent_at`, `sent_via`, `void_at`, `void_reason` fields | `INVOICE_ISSUED` |
| Insert, update or delete of a line of a non-draft invoice | `INVOICE_ISSUED` |
| Insert, or a change of status away from `DRAFT`, with `invoice_date` in a locked period | `PERIOD_LOCKED` |

### invoice_number_counters

Primary key `(firm_id, year)`, `last_number` default 1000. `aegis_next_invoice_number(firm,
invoice_date)` is `SECURITY DEFINER`: it creates the counter row for the year if needed,
locks it `FOR UPDATE`, adds one and returns `INV-YY-NNNN` (the first number is `INV-YY-1001`).
Numbers are gapless and unique per firm and year, also under concurrent calls.

## A/R (migration 0006)

Migration `0006_ar` adds five firm-scoped tables with row-level security, the audit trigger
and the guards below. Money is `NUMERIC(14,2)`. The rules behind them are in
`docs/ar-rules.md`. Guard errors are raised with `ERRCODE = 'P0001'` and the message
`CODE: sentence`.

### payments

`payment_id`, `client_id` (the payer, references `clients`), `received_on` (DATE), `method`
(`CHECK`, `ACH`, `WIRE`, `CARD`, `CASH`, `TRUST`), `reference_number` (VARCHAR(100),
optional), `amount` (more than 0), `bank_account_id` (references `bank_accounts`: an
`OPERATING` account, or for `TRUST` the trust account the money came from), `trust_entry_id`
(optional, references `trust_ledger_entries.entry_id`, unique), `status` (`RECEIVED`,
`RETURNED`; default `RECEIVED`), `returned_on` (DATE, optional), `return_reason` (TEXT,
optional), `memo` (TEXT, optional), `created_by` (references `users`), `created_at`,
`updated_at`. Index `(firm_id, client_id, received_on)`.

Checks: `trust_entry_id` is set exactly when `method` is `TRUST`; `returned_on` and
`return_reason` are both set exactly when `status` is `RETURNED`, and `returned_on` is not
before `received_on`.

### payment_applications

Append-only. `application_id`, `payment_id`, `invoice_id`, `amount` (never 0), `applied_on`
(DATE), `reverses_application_id` (optional, references `payment_applications`, unique),
`created_by`, `created_at`. Indexes on `(invoice_id)` and `(payment_id)`.

Check: `amount` is negative exactly when `reverses_application_id` is set. The trigger also
requires a reversal's amount to equal minus the amount it reverses.

### invoice_adjustments

Append-only. `adjustment_id`, `invoice_id`, `kind` (`CREDIT`, `WRITE_OFF`), `amount` (more
than 0), `adjusted_on` (DATE), `reason_code` (VARCHAR(40): `COURTESY`, `BILLING_ERROR`,
`SMALL_BALANCE`, `UNCOLLECTIBLE`, `SETTLEMENT`, `OTHER`), `note` (TEXT, required),
`created_by`, `created_at`. A credit memo (an invoice with `credit_of_invoice_id`) stays a
separate document; an adjustment reduces one invoice's balance without a new invoice.

### invoice_reminders

`reminder_id`, `invoice_id`, `level` (SMALLINT, 1 to 3), `sent_on` (DATE), `channel`
(`EMAIL`, `PORTAL`, `PRINT`), `created_by`, `created_at`. Unique `(invoice_id, level)`.
Append-only.

### invoice_disputes

`dispute_id`, `invoice_id`, `opened_on` (DATE), `reason` (TEXT, required), `status` (`OPEN`,
`RESOLVED`; default `OPEN`), `resolved_on` (DATE, optional), `resolution` (TEXT, optional),
`created_by`, `created_at`, `updated_at`. A check requires `resolved_on` and `resolution`
exactly when `status` is `RESOLVED`, and `resolved_on` not before `opened_on`. A partial
unique index allows at most one `OPEN` dispute per invoice.

### Functions and guards

`aegis_invoice_balance(p_invoice uuid)` returns `numeric`, `STABLE`: `invoices.total` minus
the sum of `payment_applications.amount` minus the sum of `invoice_adjustments.amount` for
the invoice. `EXECUTE` is granted to `aegis_app`.

| Guard | Case | Error code |
|-------|------|------------|
| Before insert on `payment_applications` | Locks the invoice row and the payment row with `FOR UPDATE`, which serialises concurrent applications | |
| | Invoice not `ISSUED` or `SENT`, or a credit memo | `INVOICE_NOT_OPEN` |
| | Payment is `RETURNED` (except reversal rows written by `aegis_ar_return_payment`) | `PAYMENT_RETURNED` |
| | Positive amount above `aegis_invoice_balance` | `OVER_APPLIED_INVOICE` |
| | The payment's applications would exceed its amount | `OVER_APPLIED_PAYMENT` |
| | Invoice `bill_to_client_id` differs from the payment's `client_id` | `PAYER_MISMATCH` |
| | Method `TRUST` and the invoice matter differs from the trust entry's matter | `TRUST_MATTER_MISMATCH` |
| | `applied_on` before the payment's `received_on` or the invoice date | `APPLIED_TOO_EARLY` |
| | `applied_on` in a locked period (`aegis_assert_period_open`) | `PERIOD_LOCKED` |
| Before insert on `invoice_adjustments` | Same invoice lock and `INVOICE_NOT_OPEN` check | `INVOICE_NOT_OPEN` |
| | Amount above the open balance | `OVER_ADJUSTED` |
| | `adjusted_on` in a locked period, or before the invoice date | `PERIOD_LOCKED`, `APPLIED_TOO_EARLY` |
| Before update or delete on `payment_applications` | Always refused | `APPLICATION_IMMUTABLE` |
| Before update or delete on `invoice_adjustments` | Always refused | `ADJUSTMENT_IMMUTABLE` |
| `payments` guard | `received_on` (at insert) or `returned_on` (when set) in a locked period | `PERIOD_LOCKED` |
| | Update of anything but `status`, `returned_on`, `return_reason`, `memo`, `updated_at`, or a status change other than `RECEIVED` to `RETURNED`; any delete | `PAYMENT_IMMUTABLE` |
| Reminders and disputes | `sent_on`, `opened_on` or `resolved_on` in a locked period | `PERIOD_LOCKED` |
| | Reminder for an invoice whose balance is 0 | `INVOICE_PAID` |
| | Reminder for an invoice with an `OPEN` dispute | `INVOICE_DISPUTED` |

Reminders are append-only (update and delete refused).

`aegis_ar_return_payment(p_payment uuid, p_returned_on date, p_reason text)` returns `void`
and is `SECURITY INVOKER`; `EXECUTE` is granted to `aegis_app`. It locks the payment and
refuses a payment that is not `RECEIVED` or whose method is `TRUST`
(`TRUST_PAYMENT_RETURN`: trust reversals go through the trust ledger). It inserts one
reversal row (negative amount, `reverses_application_id`, `applied_on = p_returned_on`) for
every positive application not yet reversed, then sets `status` to `RETURNED`, `returned_on`
and `return_reason`.

## Deadlines (migration 0014)

Migration `0014_deadlines` adds six firm-scoped tables, each with row-level security and the
audit trigger. Models: `aegis.models.deadlines`. The rule set is always labelled "Sample rules
(demo)" and is never presented as real law. `aegis_app` may select, insert and update
`matter_events`, `deadlines` and `calendar_events` (these three also keep `updated_at` by
trigger); the other three tables allow only SELECT and INSERT.

### matter_events

| Column | Type | Rule |
|--------|------|------|
| event_id | UUID | Primary key |
| firm_id | UUID | Required |
| matter_id | UUID | Required; references `matters` |
| event_type | VARCHAR(40) | `TRIAL_DATE`, `COMPLAINT_SERVED`, `AMENDED_COMPLAINT_SERVED`, `MOTION_SERVED`, `DISCOVERY_SERVED` |
| court_code | VARCHAR(40) | `WM_CIRCUIT_BAYVIEW` or `WM_DISTRICT` |
| event_date | DATE | Required |
| subject | VARCHAR(200) | Optional |
| rule_set_code | VARCHAR(40) | Required; default `WM-SAMPLE-2026` |
| created_by | UUID | Required; references `users` |
| created_at, updated_at | TIMESTAMPTZ | Default now |

A partial unique index on `(matter_id)` where `event_type = 'TRIAL_DATE'` allows one trial
date per matter.

### deadlines

| Column | Type | Rule |
|--------|------|------|
| deadline_id | UUID | Primary key |
| firm_id, matter_id | UUID | Required; `matter_id` references `matters` |
| title | VARCHAR(200) | Required |
| due_date | DATE | Required |
| source | VARCHAR(10) | `RULE` or `MANUAL` |
| event_id | UUID | Optional; references `matter_events` |
| rule_set_code, rule_code, court_code | VARCHAR(40) | Optional |
| computed_due_date | DATE | Optional; what the rule computed |
| explanation, override_reason | TEXT | Optional |
| assigned_to | UUID | Optional; references `users` |
| calculated_by | UUID | Required; references `users` |
| status | VARCHAR(10) | `OPEN`, `COMPLETE`, `CANCELLED`; default `OPEN` |
| completed_at, completed_by | TIMESTAMPTZ, UUID | Set exactly when `COMPLETE`; `completed_by` references `users` |
| cancel_reason | TEXT | Set exactly when `CANCELLED` |
| verification_status | VARCHAR(12) | `UNVERIFIED`, `VERIFIED`, `DISPUTED`; default `UNVERIFIED` |
| created_at, updated_at | TIMESTAMPTZ | Default now |

Checks: a `RULE` deadline needs `event_id`, `rule_set_code`, `rule_code`, `court_code` and
`computed_due_date`; a `MANUAL` deadline has `event_id`, `rule_code` and `computed_due_date`
empty; a `RULE` deadline whose `due_date` differs from `computed_due_date` needs
`override_reason`. Indexes on `(firm_id, due_date)` and `(event_id)`.

The trigger `aegis_deadline_guard()` runs before every update:

| Case | Error code |
|------|------------|
| Status changes other than `OPEN` to `COMPLETE` or `OPEN` to `CANCELLED` | `DEADLINE_STATUS` |
| `due_date` changes while the status is not `OPEN` | `DEADLINE_CLOSED` |
| `verification_status` changes outside the verification trigger (`pg_trigger_depth() > 1`) | `VERIFICATION_ONLY_BY_ROW` |

A change of `due_date` also sets `verification_status` back to `UNVERIFIED`.

### deadline_verifications

Insert-only. Columns: `verification_id`, `firm_id`, `deadline_id` (references `deadlines`),
`verified_by` (references `users`), `verified_at` (default now), `checked_due_date` (DATE),
`outcome` (`CONFIRMED` or `DISPUTED`) and `note` (TEXT, required when `DISPUTED`).

| Guard | Case | Error code |
|-------|------|------------|
| Before insert | The deadline is not `OPEN` | `DEADLINE_CLOSED` |
| | `verified_by` is the deadline's `calculated_by` | `SAME_PERSON` |
| | `CONFIRMED` and `checked_due_date` differs from the deadline's `due_date` | `VERIFY_MISMATCH` |
| Before update or delete | Always | `VERIFICATION_IMMUTABLE` |

After an insert, `deadlines.verification_status` becomes `VERIFIED` (`CONFIRMED`) or
`DISPUTED`.

### deadline_changes

Insert-only (`CHANGE_LOG_IMMUTABLE` on update or delete). Columns: `change_id`, `firm_id`,
`deadline_id` (references `deadlines`), `event_id` (optional, references `matter_events`),
`old_due_date`, `new_due_date` (DATE), `reason` (`CASCADE`, `OVERRIDE`, `MANUAL_EDIT`), `note`
(TEXT, optional), `changed_by` (references `users`) and `changed_at` (default now).

### calendar_events

Columns: `calendar_event_id`, `firm_id`, `matter_id` (optional, references `matters`),
`owner_user_id` (references `users`), `kind` (`HEARING`, `MEETING`, `CALL`, `OTHER`), `title`
(VARCHAR(200)), `starts_at`, `ends_at` (TIMESTAMPTZ, `ends_at` not before `starts_at`),
`all_day` (default false), `location` (VARCHAR(200), optional), `created_at`, `updated_at`.

Since migration `0015_calendar_event_delete`, `aegis_app` may also delete `calendar_events` rows
(the only deadline table it may delete from). The firm isolation policy covers deletes, and the
audit trigger records each delete in `audit_log` with the row as it was in `before`.

### calendar_sync_log

Insert-only (`SYNC_LOG_IMMUTABLE` on update or delete). Columns: `log_id`, `firm_id`,
`object_kind` (`DEADLINE`, `MATTER_EVENT`, `CALENDAR_EVENT`), `object_id` (UUID), `action`
(`CREATE`, `UPDATE`, `DELETE`), `summary` (TEXT, required), `provider` (default `SIMULATED`)
and `logged_at` (default now).

## Portal, payments, email filing and settlements (migration 0016)

Migration `0016_portal_settlements` adds seven firm-scoped tables with row-level security and
the audit trigger, and one column on `trust_disbursement_requests`. Guard errors use
`ERRCODE = 'P0001'` and the message `CODE: sentence`. Models are in `aegis/models/portal.py`.

### portal_accounts

`account_id`, `firm_id`, `client_id` (references `clients`), `contact_id` (references
`client_contacts`, unique: one account per contact), `email` (CITEXT), `display_name`, `status`
(`INVITED`, `ACTIVE`, `DISABLED`; default `INVITED`), `invite_token_hash` (CHAR(64), optional,
unique), `invited_by` (references `users`), `invited_at`, `activated_at`, `last_sign_in_at`,
`created_at`, `updated_at`. A check ties `activated_at` to the status: `INVITED` has none,
`ACTIVE` has one, `DISABLED` may or may not (an invitation can be disabled before it is used).

### portal_activity

Insert-only (`PORTAL_ACTIVITY_IMMUTABLE` on update or delete; `aegis_app` has SELECT and INSERT
only). Columns: `activity_id`, `firm_id`, `account_id` (references `portal_accounts`), `client_id`,
`kind` (`SIGN_IN`, `VIEW_INVOICE`, `DOWNLOAD_INVOICE`, `VIEW_TRUST_STATEMENT`, `START_PAYMENT`),
`object_id` (UUID, optional: the invoice or matter viewed) and `occurred_at` (default now).

### checkout_payments and checkout_payment_invoices

`checkout_payments`: `checkout_id`, `firm_id`, `client_id`, `account_id` (optional, references
`portal_accounts`), `method` (`CARD`, `ACH`), `amount` (more than 0), `fee_amount` (default 0, at
least 0; borne by the firm), `status` (`PENDING`, `SETTLED`, `FAILED`, `RETURNED`; default
`PENDING`), `payment_id` (optional, unique, references `payments`), `failure_reason`, `decided_by`
(optional, references `users`), `decided_at`, `started_at`, `created_at`, `updated_at`. Checks:
`payment_id` is set exactly when the status is `SETTLED` or `RETURNED`; `failure_reason` is set
exactly when it is `FAILED`.

The trigger `aegis_checkout_guard()` allows `PENDING` to `SETTLED` or `FAILED` and `SETTLED` to
`RETURNED` only (`CHECKOUT_STATUS`).

`checkout_payment_invoices` is insert-only: primary key `(checkout_id, invoice_id)`, `firm_id`
and `amount` (more than 0), the part of the payment applied to that invoice.

### filed_emails

Insert-only by privilege. Columns: `email_id`, `firm_id`, `matter_id`, `filed_by`, `message_id`
(VARCHAR(300)), `from_address`, `from_name` (optional), `to_addresses` and `cc_addresses`
(TEXT[], default empty), `subject`, `sent_at`, `body_text`, `attachments` (JSONB list of
`name`, `size`, `content_type`; default `[]`), `word_count` (at least 0), `signal_id` (optional,
references `activity_signals`) and `filed_at`. Unique on `(firm_id, matter_id, message_id)`, so
the same message is filed once per matter (the duplicate surfaces as a unique violation).

### settlement_statements and settlement_lines

`settlement_statements`: `statement_id`, `firm_id`, `matter_id`, `status` (`DRAFT`, `SENT`,
`SIGNED`, `VOID`; default `DRAFT`), `gross_amount` (more than 0), `fee_basis` (`PERCENT`,
`FIXED`), `fee_percent` (NUMERIC(7,4), set exactly when `PERCENT`, between 0 and 100),
`fee_amount` and `client_net` (at least 0), `deposit_entry_id` (optional, references
`trust_ledger_entries`), `signature_request_id` (optional, references `signature_requests`;
required once `SENT` or `SIGNED`), `prepared_by`, `sent_at`, `signed_at` (set exactly when
`SIGNED`), `void_reason`, `created_at`, `updated_at`.

`settlement_lines`: `line_id`, `firm_id`, `statement_id`, `kind` (`FEE`, `COST`, `LIEN`,
`OTHER_PAYEE`, `CLIENT_NET`), `payee`, `description` (default empty), `amount` (at least 0),
`sort_order` (default 0), `created_at`, `updated_at`. `aegis_app` may also delete lines.

| Case | Error code |
|------|------------|
| Insert of a statement that is not `DRAFT` | `STATEMENT_STATUS` |
| A status move other than `DRAFT` to `SENT`, `SENT` to `SIGNED`, `DRAFT` or `SENT` to `VOID` | `STATEMENT_STATUS` |
| Insert, update or delete of a line when its statement is not `DRAFT` | `STATEMENT_LOCKED` |
| Change of the amounts or matter of a statement that has left `DRAFT` | `STATEMENT_LOCKED` |
| `DRAFT` to `SENT` without exactly one `FEE` line equal to `fee_amount`, exactly one `CLIENT_NET` line equal to `client_net`, and lines adding up to `gross_amount` | `STATEMENT_UNBALANCED` |

Moving a draft to `VOID` does not need balanced lines.

### trust_disbursement_requests.settlement_line_id

Optional column referencing `settlement_lines`. The trigger `aegis_settlement_payout_guard()` runs
on insert and when `status`, `amount`, `matter_id` or `settlement_line_id` changes. It does
nothing for a request without a line, or whose status is not `PENDING` or `APPROVED`. Otherwise:

| Case | Error code |
|------|------------|
| The line's statement is not `SIGNED`, or is on another matter | `SETTLEMENT_NOT_SIGNED` |
| The other `PENDING` and `APPROVED` requests for the line plus this one exceed the line amount | `SETTLEMENT_LINE_EXCEEDED` |

The guard locks the line row, so concurrent requests cannot both fit under the limit.

### aegis_trust_request_for_line (migration 0017)

`aegis_trust_request_for_line(line_id, bank_account_id, amount, memo)` returns the request id. It is
`SECURITY DEFINER` and executable by `aegis_app`. It loads the line and its statement; if the
statement is not `SIGNED` (or the line is not in this firm) it raises `SETTLEMENT_NOT_SIGNED`. It
then calls `aegis_trust_request` for the statement's matter with entry type `DISBURSEMENT` and the
line's payee, and sets `settlement_line_id` on the new request in the same call, so the guard above
also checks requests that post at once (below the approval threshold). A refused payout
(`SETTLEMENT_LINE_EXCEEDED`, `TRUST_OVERDRAFT`, `FUNDS_NOT_CLEARED` and so on) leaves nothing posted.

## Branding and technician (migration 0018)

Migration `0018_branding_technician` adds four firm-scoped tables with row-level security
(`FOR ALL` on `firm_id`) and the audit trigger. Models are in `aegis/models/technician.py`. The
audit function `aegis_audit_row` is replaced so that it also leaves `passphrase_hash`,
`totp_secret_encrypted`, `logo` and `icon` out of `audit_log` (it already left out
`tax_id_encrypted`); the downgrade restores the version from 0002. Guard errors use
`ERRCODE = 'P0001'` and the message `CODE: sentence`.

The technician is the implementer, not a firm user and not a seat. Branding is set only by the
technician. By default the technician sees settings, not client data.

### technician_accounts

`technician_id`, `firm_id`, `username` (CITEXT, unique per firm), `display_name`, `passphrase_hash`
(TEXT, scrypt hash), `totp_secret_encrypted` (TEXT), `status` (`ACTIVE`, `DISABLED`; default
`ACTIVE`), `failed_attempts` (default 0, at least 0), `locked_until`, `last_sign_in_at`,
`created_at`, `updated_at` (kept by trigger). `aegis_app` has SELECT, INSERT and UPDATE.

### firm_branding

One row per firm: `firm_id` is the primary key. Columns: `app_name` (VARCHAR(60), default `Aegis`),
`short_name` (VARCHAR(24), optional), `logo` (BYTEA) with `logo_mime` (`image/png` or
`image/svg+xml`), `icon` (BYTEA) with `icon_mime` (`image/png`, `image/x-icon`,
`image/vnd.microsoft.icon`), `primary_color` and `accent_color` (CHAR(7), `#RRGGBB`, optional),
`letterhead` (JSONB, default `{}`), `portal_name` (VARCHAR(80)), `email_sender_name`
(VARCHAR(80)), `hide_powered_by` (default false), `updated_by_technician` (optional, references
`technician_accounts`) and `updated_at` (kept by trigger). Checks: a logo (or icon) and its MIME
type are both set or both empty; `octet_length(logo) <= 524288` (512 KB). The SVG content rules
(no script, `foreignObject`, event attributes or external references) are checked in code, not
in the database.

### support_sessions

`session_id`, `firm_id`, `technician_id` (references `technician_accounts`), `reason` (TEXT, at
least 10 characters), `requested_minutes` (30 to 480, default 240), `status` (`REQUESTED`,
`APPROVED`, `DENIED`, `ENDED`, `EXPIRED`; default `REQUESTED`), `requested_at`, `decided_by`
(optional, references `users`), `decided_at`, `decision_note`, `starts_at`, `expires_at`,
`ended_by` (optional, references `users`) and `ended_at`. `starts_at` and `expires_at` are both
set or both empty, and `expires_at = starts_at + requested_minutes` minutes.

The guard trigger enforces:

- A session is inserted as `REQUESTED` (`SUPPORT_SESSION_STATUS`).
- Status moves `REQUESTED` to `APPROVED`, `DENIED` or `EXPIRED`, and `APPROVED` to `ENDED` or
  `EXPIRED`, nothing else (`SUPPORT_SESSION_STATUS`).
- Approving needs `decided_by` to be a user of the same firm who holds the `MANAGING_PARTNER`
  role (`SUPPORT_APPROVER`), and `starts_at` with `expires_at = starts_at + requested_minutes`
  (`SUPPORT_SESSION_WINDOW`).
- Once the session has left `REQUESTED`, its `reason`, `requested_minutes` and `technician_id`
  do not change (`SUPPORT_SESSION_LOCKED`).

A partial unique index `support_sessions_open_key` on `(technician_id)` where the status is
`REQUESTED` or `APPROVED` allows at most one open session per technician.

### technician_activity

Insert-only (`TECHNICIAN_ACTIVITY_IMMUTABLE` on update or delete; `aegis_app` has SELECT and
INSERT only). Columns: `activity_id`, `firm_id`, `technician_id` (optional: empty for a failed
sign-in with an unknown username), `session_id` (optional, references `support_sessions`), `kind`
(`SIGN_IN`, `SIGN_IN_FAILED`, `SIGN_OUT`, `SETTINGS_CHANGE`, `SUPPORT_REQUESTED`,
`SUPPORT_APPROVED`, `SUPPORT_DENIED`, `SUPPORT_ENDED`, `SUPPORT_EXPIRED`, `DATA_VIEW`), `detail`
(TEXT, required), `path` (TEXT, optional) and `occurred_at` (default now).

## Support viewer (migration 0019)

Migration `0019_support_viewer` adds two columns to `users`: `is_support` (BOOLEAN, required,
default false) and `support_technician_id` (UUID, optional, unique, references
`technician_accounts`). The check `users_is_support_check` requires
`is_support = (support_technician_id IS NOT NULL)`.

A support user is the stand-in for one technician during an approved support session: created
once, named `Support: <technician display name>`, email `<username>@support.invalid`, `ACTIVE`,
not a timekeeper and without roles. It is left out of the demo sign-in options and of lists
people choose from. While the session is approved and unexpired, a request that carries only the
technician cookie acts as this user with read-only permissions (`view_all_matters`,
`view_all_time`, `view_firm_financials`, `view_trust`, `run_reports`); anything but GET or HEAD
is refused with `403 SUPPORT_READ_ONLY`, and each GET under `/api/` writes a `DATA_VIEW` row in
`technician_activity` (at most one per path per minute).

## E-billing (migration 0020)

### ebilling_submissions

Migration `0020_ebilling_submissions`. One row per LEDES file sent to the simulated e-billing
portal for an invoice, with the portal's answer. Firm-scoped with row-level security and the audit
trigger. Insert-only (`EBILLING_SUBMISSION_IMMUTABLE` on update or delete; `aegis_app` has SELECT
and INSERT only): a fixed invoice is submitted again as a new row.

| Column | Type | Rule |
|--------|------|------|
| submission_id | UUID | Primary key |
| firm_id | UUID | Required |
| invoice_id | UUID | References `invoices` |
| portal_name | VARCHAR(80) | Default `Simulated LEDES portal` |
| ledes_text | TEXT | Required; the LEDES 1998B file as sent |
| submitted_by | UUID | Optional, references `users` |
| submitted_at | TIMESTAMPTZ | Default now |
| status | VARCHAR | `SUBMITTED`, `ACCEPTED`, `REJECTED`; default `SUBMITTED` |
| decided_at | TIMESTAMPTZ | Empty exactly when `SUBMITTED`; not before `submitted_at` |
| reason | TEXT | Required (not blank) when `REJECTED` |
| line_results | JSONB | A list, default `[]`: one object per LEDES line with `line`, `type`, `timekeeper`, `task_code`, `activity_code`, `rate`, `total`, `status` (`PASSED` or `FAILED`) and `messages` |

Index on `(firm_id, invoice_id, submitted_at)`.

## Row-level security

Every table except `firms` has `firm_id`, and row-level security is on for all of them. The
`aegis_app` role may only see and write rows where `firm_id` equals the setting `app.firm_id`.
The `firms` table is limited to the current firm's own row. If `app.firm_id` is not set, no
rows are visible. Inserting a row with another firm's `firm_id` is rejected.

`aegis.tenancy.firm_session` opens a transaction, switches to `aegis_app`, sets `app.firm_id`
and `app.user_id` for that transaction only, and commits or rolls back at the end.

`aegis_app` privileges: full read and write on the tables above, except that `audit_log`
allows only SELECT and INSERT (append-only), and `trust_ledger_entries`,
`matter_trust_balances`, `trust_deposit_clearances` and `trust_disbursement_requests` allow
only SELECT. Since migration 0003, `aegis_app` cannot insert ledger rows directly: every
trust movement goes through the posting functions, which `aegis_app` may execute.
`trust_hold_periods` allows full read and write, and so do the six time capture tables from
0004; the time entry guard trigger limits what may change. The billing tables from 0005 allow
full read and write (the expense and invoice guards limit changes), except
`invoice_number_counters`, which allows only SELECT: numbers come from
`aegis_next_invoice_number`. `ebilling_submissions` (0020) allows only SELECT and INSERT.

## Audit

A trigger on users, roles, user_roles, clients, client_contacts, parties, matters,
matter_parties, matter_team, ethical_walls, bank_accounts, accounting_periods,
trust_ledger_entries and (since 0003) trust_hold_periods, trust_deposit_clearances and
trust_disbursement_requests, and (since 0004) guideline_sets, client_billing_settings,
rate_rules, time_entries, timers and activity_signals, and (since 0005) the billing tables
writes one `audit_log` row for every insert, update and delete. The row
holds the table name, the primary key, the action, the old and new values (without
`tax_id_encrypted`), the acting user from `app.user_id` and the reason from `app.reason`.
The trigger runs with the rights of its owner so it can write to the log while row-level
security applies.

## Period lock

`aegis_assert_period_open(firm, date)` raises an error starting with `PERIOD_LOCKED:` when a
locked accounting period contains the date. A trigger on `trust_ledger_entries` calls it with
the entry's `transaction_date` before every insert, and the time entry guard calls it with
`entry_date` (see Time capture). The expense guard checks `expense_date` and the invoice
guard checks `invoice_date` (see Billing). Batch 1c adds the service that locks
periods and extends the check to other tables.
