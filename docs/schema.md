# Aegis core schema (migration 0002)

This document describes the tables created by migration `0002_core_schema`. The SQLAlchemy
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
| updated_at | TIMESTAMPTZ | Kept by trigger |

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

## Row-level security

Every table except `firms` has `firm_id`, and row-level security is on for all of them. The
`aegis_app` role may only see and write rows where `firm_id` equals the setting `app.firm_id`.
The `firms` table is limited to the current firm's own row. If `app.firm_id` is not set, no
rows are visible. Inserting a row with another firm's `firm_id` is rejected.

`aegis.tenancy.firm_session` opens a transaction, switches to `aegis_app`, sets `app.firm_id`
and `app.user_id` for that transaction only, and commits or rolls back at the end.

`aegis_app` privileges: full read and write on the tables above, except that
`trust_ledger_entries` and `audit_log` allow only SELECT and INSERT (append-only), and
`matter_trust_balances` allows only SELECT (batch 1c adds functions that write it).

## Audit

A trigger on users, roles, user_roles, clients, client_contacts, parties, matters,
matter_parties, matter_team, ethical_walls, bank_accounts, accounting_periods and
trust_ledger_entries writes one `audit_log` row for every insert, update and delete. The row
holds the table name, the primary key, the action, the old and new values (without
`tax_id_encrypted`), the acting user from `app.user_id` and the reason from `app.reason`.
The trigger runs with the rights of its owner so it can write to the log while row-level
security applies.

## Period lock

`aegis_assert_period_open(firm, date)` raises an error starting with `PERIOD_LOCKED:` when a
locked accounting period contains the date. A trigger on `trust_ledger_entries` calls it with
the entry's `transaction_date` before every insert. Batch 1c adds the service that locks
periods and extends the check to other tables.
