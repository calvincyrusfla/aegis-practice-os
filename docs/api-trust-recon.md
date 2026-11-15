# Trust reconciliation and accounting period API

Routes under `/api/trust` (`aegis/web/routers/trust_recon.py`, a thin layer over
`aegis.trust.reconciliation_service.TrustReconciliationService`) and `/api/periods`
(`aegis/web/routers/periods.py`, over `aegis.periods`). Every route needs a signed-in user. JSON only; money
is a string with two decimals (`"1234.50"`), dates are `YYYY-MM-DD`, moments are ISO 8601, ids are UUID
strings, and people appear by name. Errors come back as `{"code": "...", "message": "..."}`: 403 for
`PERMISSION_DENIED`, 404 for `RECONCILIATION_NOT_FOUND`, `BANK_ACCOUNT_NOT_FOUND` and `STATEMENT_MISSING`, 400
for every other business error, including `TRUST_NOT_RECONCILED`, `RECONCILIATION_DIFFERENCE`,
`RECONCILIATION_EXISTS`, `RECONCILIATION_NOT_SIGNED_OFF`, `STATEMENT_DOES_NOT_ADD_UP`, `STATEMENT_PERIOD`,
`STATEMENT_LINE_AMOUNT`, `STATEMENT_NOT_TRUST`, `INVALID_AMOUNT`, `REASON_REQUIRED` and `PERIOD_LOCKED`. A
malformed body (missing field, bad date or UUID, month outside 1–12) is refused with 422.

## Permissions

| Action | Needs |
| --- | --- |
| Reconciliation status and detail | `view_trust` |
| Add a statement, reconcile, sign off, supersede | `trust_reconcile` |
| List periods | signed in |
| Lock or unlock a period | `lock_periods` |

## Reconciliations

### `GET /api/trust/reconciliations/status?as_of=YYYY-MM-DD`

One row per active trust account and month, from the account's first ledger entry to the month of `as_of`
(default today).

```json
{"accounts": [{"bank_account_id": "…", "name": "IOLTA Trust",
  "months": [{"month": "2026-10", "period_end": "2026-10-31", "state": "reconciled",
              "reconciliation_id": "…"}]}]}
```

`state` is `reconciled` (signed off), `draft`, `missing` (activity but no reconciliation) or `no_activity`
(no ledger entry and no statement in the month, nothing to reconcile). `reconciliation_id` is null unless the
state is `reconciled` or `draft`.

### `GET /api/trust/reconciliations/{reconciliation_id}`

The detail, also returned by the write routes below.

```json
{"reconciliation_id": "…", "bank_account_id": "…", "account_name": "IOLTA Trust",
 "period_end": "2026-10-31", "status": "SIGNED_OFF", "signed_off_by_name": "Victor Lund",
 "signed_off_at": "2026-11-10T21:00:00+00:00", "supersedes_id": null,
 "bank_balance": "…", "outstanding_deposits": "…", "outstanding_checks": "…",
 "adjusted_bank_balance": "…", "journal_balance": "…", "client_ledger_total": "…", "difference": "0.00",
 "outstanding": [{"kind": "deposit", "entry_id": "…", "date": "2026-10-30", "matter_number": "…",
                  "amount": "…", "reference": "…", "payor_payee": "…"}],
 "per_matter": [{"matter_id": "…", "matter_number": "…", "client_name": "…", "balance": "…"}],
 "explanations": ["…"],
 "statement": {"statement_id": "…", "opening_balance": "…", "closing_balance": "…",
               "lines": [{"posted_on": "2026-10-02", "amount": "…", "description": "…",
                          "reference": "…", "matched": true}]}}
```

`status` is `DRAFT` or `SIGNED_OFF`. `outstanding` lists the ledger entries (up to `period_end`) not on the
bank statement; `kind` is `check` for money out. `adjusted_bank_balance = bank_balance +
outstanding_deposits − outstanding_checks`; a reconciliation balances when it equals `journal_balance` and
`client_ledger_total`.

### `POST /api/trust/statements`

```json
{"bank_account_id": "…", "period_start": "2026-11-01", "period_end": "2026-11-30",
 "opening_balance": "100.00", "closing_balance": "150.00",
 "lines": [{"posted_on": "2026-11-05", "amount": "50.00", "description": "Deposit", "reference": null}]}
```

Returns `{"statement_id": "…"}`. Only a trust account has statements; a line cannot be `0.00`.

### `POST /api/trust/reconciliations`

Body `{"bank_account_id": "…", "period_end": "2026-11-30"}`. Matches the statement ending that day to the
ledger and returns the detail of the new `DRAFT`. `STATEMENT_MISSING` (404) when the statement was not
recorded; `RECONCILIATION_EXISTS` when the month is already signed off.

### `POST /api/trust/reconciliations/{id}/sign-off`

Signs a draft off and returns its detail. A reconciliation that does not balance is refused with
`RECONCILIATION_DIFFERENCE`.

### `POST /api/trust/reconciliations/{id}/supersede`

For a signed-off reconciliation only (`RECONCILIATION_NOT_SIGNED_OFF` otherwise). Returns the detail of the
new `DRAFT`, whose `supersedes_id` is the original.

## Accounting periods

### `GET /api/periods?year=`

The twelve months of `year` (default the current year), unlocked where the firm has no period row yet.

```json
[{"year": 2026, "month": 10, "period_start": "2026-10-01", "period_end": "2026-10-31", "locked": true,
  "locked_at": "2026-11-10T21:00:00+00:00", "locked_by_name": "Margaret Hale"}]
```

### `POST /api/periods/{year}/{month}/lock` and `.../unlock`

Body `{"reason": "…"}` of at least 10 characters (`REASON_REQUIRED` otherwise). Return the period as above.
Locking is refused with `TRUST_NOT_RECONCILED` while a trust account with ledger activity up to the month end
has no signed-off reconciliation for it (trust rule 15). Unlocking a month with no period row is a 404
`NOT_FOUND`.
