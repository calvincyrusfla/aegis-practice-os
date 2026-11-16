# Reports and accounting API

JSON under `/api/reports` and `/api/accounting`, signed in with the session cookie. Errors are
`{"code", "message"}`: 403 for a permission refusal, 404 `REPORT_NOT_FOUND`, 400 for any other
`AegisError`. The report definitions are in `aegis/reports/registry.py`; what each report shows and
how it ties out is in `docs/reports.md`.

## Reports

`GET /api/reports` lists the reports the user may run:

```json
[{"key": "time_summary", "title": "Time summary", "group": "Time", "description": "...",
  "filters": ["date_range", "timekeepers", "group_by"], "group_by_options": ["timekeeper", "client"],
  "permission": "run_reports"}]
```

| Key | Group | Filters | Permission |
| --- | --- | --- | --- |
| `time_detail` | Time | date_range, timekeepers, clients, matters, practice_areas | `run_reports` |
| `time_summary` | Time | the same plus group_by (timekeeper, client, matter, practice_area) | `run_reports` |
| `productivity` | Time | date_range, timekeepers | `run_reports` |
| `billing_register` | Billing | date_range, clients, matters | `run_reports` |
| `realization` | Billing | date_range, timekeepers, clients, matters, group_by (timekeeper, matter) | `run_reports` |
| `collections` | Billing | date_range, clients | `run_reports` |
| `ar_aging` | Receivables | as_of, clients, matters | `run_reports` |
| `trust_ledger` | Trust | date_range, matter (one required) | `view_trust` |
| `trust_journal` | Trust | date_range, bank_account (required) | `view_trust` |
| `trust_reconciliation_summary` | Trust | date_range, bank_account | `view_trust` |

`GET /api/reports/options` returns the pick lists for the report filters (403 `PERMISSION_DENIED` when
the user may run no report):

```json
{"timekeepers": [{"id": "...", "name": "Eleanor Vance"}],
 "clients": [{"id": "...", "name": "Ostrander Marine Supply"}],
 "matters": [{"id": "...", "number": "2024-0003-001", "title": "...", "client_id": "..."}],
 "practice_areas": ["COMMERCIAL"],
 "trust_accounts": [{"id": "...", "name": "IOLTA Operating Trust"}]}
```

- `timekeepers`: active timekeepers by name; a user without `view_all_time` gets only themself.
- `matters`: every matter the user may see, open and closed, with ethical walls applied.
- `clients`: clients with at least one of those matters; `practice_areas`: the distinct practice areas
  of those matters.
- `trust_accounts`: the firm's trust bank accounts, present only for users with `view_trust`.

`GET /api/reports/{key}` runs one report. Query parameters: `date_from`, `date_to`, `as_of` (ISO
dates), repeatable `timekeeper_id`, `client_id`, `matter_id`, `practice_area`, and `bank_account_id`,
`group_by`. The answer:

```json
{"key": "...", "title": "...", "filters_text": "1 Oct 2026 to 31 Oct 2026",
 "columns": [{"key": "amount", "label": "Amount", "kind": "money"}],
 "rows": [{"amount": "1234.50"}], "totals": {"amount": "1234.50"}, "notes": [],
 "generated_at": "2026-11-13T12:00:00+00:00"}
```

Raw values: money is a string with two decimals, minutes are integers, dates are ISO, `totals` is
`null` when the report has none.

`GET /api/reports/{key}.csv` and `GET /api/reports/{key}.pdf` take the same query and download a file
(`Content-Disposition: attachment; filename="<key>-<date>.csv|pdf"`).

## Accounting

All three need `view_firm_financials`.

- `GET /api/accounting/runs?target=` lists sync runs (all targets without `target`):
  `[{run_id, target, period_start, period_end, status, total_debits, total_credits, posted_at, created_by_name}]`.
- `GET /api/accounting/preview?target=QBO|XERO&year=&month=` returns the journal a sync would post:
  `{target, period_start, period_end, lines: [{account_code, account_name, dimension, debit, credit, memo}],
  total_debits, total_credits}`. Nothing is written.
- `POST /api/accounting/post` with `{"target", "year", "month"}` records the simulated post and returns
  `{"run_id"}`. A second post of the same month and target fails with `ALREADY_POSTED`.
