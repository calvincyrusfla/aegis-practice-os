# Aegis core schema (migrations 0002 and 0003)

This document describes the tables created by migration `0002_core_schema` and the trust
posting added by `0003_trust_posting`. The SQLAlchemy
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
`trust_hold_periods` allows full read and write.

## Audit

A trigger on users, roles, user_roles, clients, client_contacts, parties, matters,
matter_parties, matter_team, ethical_walls, bank_accounts, accounting_periods,
trust_ledger_entries and (since 0003) trust_hold_periods, trust_deposit_clearances and
trust_disbursement_requests writes one `audit_log` row for every insert, update and delete. The row
holds the table name, the primary key, the action, the old and new values (without
`tax_id_encrypted`), the acting user from `app.user_id` and the reason from `app.reason`.
The trigger runs with the rights of its owner so it can write to the log while row-level
security applies.

## Period lock

`aegis_assert_period_open(firm, date)` raises an error starting with `PERIOD_LOCKED:` when a
locked accounting period contains the date. A trigger on `trust_ledger_entries` calls it with
the entry's `transaction_date` before every insert. Batch 1c adds the service that locks
periods and extends the check to other tables.
