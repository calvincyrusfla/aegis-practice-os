# Aegis conventions

Every module in Aegis follows these rules. Each rule has a one-line reason. If a rule
blocks you, raise it with the reviewer. Do not work around it.

## Money

| # | Rule | Reason |
|---|------|--------|
| M1 | Money uses Python `Decimal` only. Never use `float`, in code, tests or fixtures. | Floats cannot hold cents exactly, and a one-cent drift breaks trust reconciliation. |
| M2 | Amounts are stored as `NUMERIC(14,2)`. | Whole cents up to 999,999,999,999.99 is enough for any firm, and the database does exact arithmetic. |
| M3 | Rates are stored as `NUMERIC(12,4)`. | Hourly rates and percentages need more precision than cents before they are applied. |
| M4 | Rounding is `ROUND_HALF_UP`. | This is the rounding clients and accountants expect on an invoice. |
| M5 | Rounding is applied once per invoice line, never to intermediate results. | Rounding twice gives totals that disagree with the line math by a cent. |
| M6 | Use the helpers in `aegis.core.money` (`to_money`, `to_rate`, `amount_for_minutes`, `line_amount`, `percent_of`, `allocate`) instead of writing money math inline. | One tested place for money math means one place to fix. |
| M7 | Split billing uses `allocate()` to divide an amount between payors. | `allocate()` hands out leftover cents so the parts always add up to the whole. |

## Time

| # | Rule | Reason |
|---|------|--------|
| T1 | Time is stored as whole minutes (integer). | Integers are exact; tenths of an hour are not. |
| T2 | Billable minutes come from the client's `RoundingRule`: an increment (for example 6 or 15 minutes), a mode (`up`, `nearest` or `down`) and a minimum. | Firms bill each client by that client's agreed rounding, not a single firm-wide rule. |
| T3 | Hours are derived from minutes only for display. Hours are never stored and never used in calculations. | One unit in storage means no conversion errors. |
| T4 | Amounts are computed from minutes with `aegis.core.money.amount_for_minutes`. | Rate × hours with a rounded hour value gives the wrong amount. |
| T5 | Timers round elapsed seconds up to whole minutes. | A started minute of work counts as a minute, and storage stays in whole minutes. |

## Dates and instants

| # | Rule | Reason |
|---|------|--------|
| D1 | Entry dates and transaction dates are calendar dates (`DATE`) in the firm's time zone. | A time entry belongs to the day the lawyer worked, wherever the server is. |
| D2 | Instants (created, approved, sent, signed) are `TIMESTAMPTZ` stored in UTC. | UTC instants compare correctly across time zones and daylight-saving changes. |
| D3 | Convert instants to the firm's time zone only for display and when deriving a calendar date. | One conversion point avoids off-by-one-day errors at midnight. |

## Identifiers

| # | Rule | Reason |
|---|------|--------|
| I1 | Every primary key is a UUIDv7: `aegis.core.ids.uuid7` in Python, and a SQL column default (added in batch 1b). | UUIDv7 keys are unique without coordination and sort by creation time, which keeps indexes efficient. |
| I2 | Human-facing numbers are separate columns, unique per firm: client `CL-2026-0042`, matter `2026-0042-001`, invoice `INV-26-1187`. | People read and quote these numbers; keys must never change when a number format does. |
| I3 | Never show a UUID to a user where a human-facing number exists. | UUIDs are unreadable on the phone or on paper. |

## Tenancy

| # | Rule | Reason |
|---|------|--------|
| N1 | Every firm-scoped table has `firm_id NOT NULL`. | Every row must say which firm owns it. |
| N2 | PostgreSQL row-level security limits each database session to one firm. | A missing `WHERE firm_id = ...` in code must not leak another firm's data. |
| N3 | The application sets the current firm and user at the start of every transaction. | Row-level security and the audit log both depend on knowing who is acting for which firm. |

## Ledgers and audit

| # | Rule | Reason |
|---|------|--------|
| L1 | Trust ledger, payment and audit log rows are append-only: never updated, never deleted. | These records are evidence; an edited ledger cannot be trusted. |
| L2 | A correction is a new reversing row that points at the original row. | The history shows both the mistake and the fix. |
| L3 | Every change to a business table is written to `audit_log` with before and after values, the user, and a reason where one is required. | The firm must be able to answer "who changed this, when, and why". |
| L4 | A locked accounting month rejects any time entry, expense, invoice, payment or trust movement dated inside it (error `PERIOD_LOCKED`). | Closed months must stay as they were reported and reconciled. |

## Imports

| # | Rule | Reason |
|---|------|--------|
| P1 | Key tables (clients, matters, timekeepers, rates, entries, invoices, payments, trust movements) carry `legacy_source` and `legacy_id`. | Timeslips records must be matched to Aegis records during and after migration. |

## Personal data

| # | Rule | Reason |
|---|------|--------|
| R1 | Tax IDs are optional and collected only when a 1099 or trust interest reporting needs them. | Data the firm does not hold cannot leak. |
| R2 | Tax IDs are stored encrypted; only the last four digits are readable in the app. | Staff can confirm an ID without seeing it in full. |
| R3 | The repository, tests and fixtures contain synthetic data only. Real client data never enters the repo, logs or fixtures. | Client confidentiality applies to developers too. |
| R4 | Logs never contain tax IDs, bank account numbers, card numbers or narrative text of time entries. | Logs are copied and shared far more widely than the database. |

## Errors

| # | Rule | Reason |
|---|------|--------|
| E1 | User-facing errors say what happened and how to fix it, in plain English. | A user who cannot fix the problem calls support. |
| E2 | Every error has a stable code in UPPER_SNAKE case, for example `TRUST_OVERDRAFT`, `PERIOD_LOCKED`, `FUNDS_NOT_CLEARED`. | Code, tests and support notes refer to the code, not the wording. |

Example of a good message: "This disbursement would take matter 2026-0042-001 below zero
in trust. The available balance is $1,250.00. Reduce the amount or deposit funds first."
(`TRUST_OVERDRAFT`)
