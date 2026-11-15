# Trust API

Routes under `/api/trust` (`aegis/web/routers/trust.py`), a thin layer over `aegis.trust.service.TrustService`
and the trust models. `TrustService` checks no permissions itself, so the router checks the permission and
the matter's ethical wall before every call. Every route needs a signed-in user. JSON only; money is a string
with two decimals (`"1234.50"`), dates are `YYYY-MM-DD`, moments are ISO 8601 with a time zone, ids are UUID
strings. Errors come back as `{"code": "...", "message": "..."}`: 403 for `PERMISSION_DENIED` (including a
matter screened from the user by an ethical wall), 404 for `MATTER_NOT_FOUND`, `ENTRY_NOT_FOUND` and
`REQUEST_NOT_FOUND` found by the router, 400 for every other business error, including the codes raised by
the trust posting functions (`TRUST_OVERDRAFT`, `FUNDS_NOT_CLEARED`, `SELF_APPROVAL`, `NOT_PENDING`,
`ALREADY_CLEARED`, `ALREADY_REVERSED`, `CANNOT_REVERSE_REVERSAL`, `REASON_REQUIRED`, `NOT_A_DEPOSIT`,
`INVALID_AMOUNT`, `INVALID_METHOD`, `PAYOR_REQUIRED`, `PAYEE_REQUIRED`, `MEMO_REQUIRED`,
`BANK_ACCOUNT_INVALID`, `BANK_ACCOUNT_MISMATCH`, `PERIOD_LOCKED`, …). A malformed body (missing field, bad
date or UUID) is refused with 422 by request validation.

Each write runs in a savepoint with the audit reason set (`aegis.audit.with_reason`), so a refused write
leaves nothing behind.

## Permissions

| Action | Needs |
| --- | --- |
| Accounts, matters, ledger, requests list | `view_trust` |
| Deposit, mark a deposit cleared | `trust_deposit` |
| Request a disbursement, refund or transfer out | `trust_request_disbursement` |
| Approve or reject a request, reverse an entry | `trust_approve_disbursement` |

Matters screened from the user by an ethical wall are left out of the matter and request lists; reading or
writing one of them directly is refused with `PERMISSION_DENIED`. Account totals cover the whole bank
account, as the bank sees it.

## Routes

### `GET /api/trust/accounts`

The firm's TRUST bank accounts with totals summed from `matter_trust_balances`.

```json
[{"bank_account_id": "…", "name": "IOLTA Trust", "bank_name": "First Bank", "account_last4": "4421",
  "trust_type": "IOLTA", "is_active": true, "balance": "182400.00", "cleared_balance": "180000.00",
  "pending_amount": "6000.00", "available": "174000.00", "matter_count": 23}]
```

### `GET /api/trust/matters?bank_account_id=`

Matters holding trust (a `matter_trust_balances` row), by matter number. `bank_account_id` is optional.
`available` is `cleared_balance - pending_amount`. Evergreen matters (the engagement's
`trust_apply_consent` is `YES`) carry the minimum of `5000.00` and whether the balance is below it; for other
matters `minimum` and `below_minimum` are `null`.

```json
[{"matter_id": "…", "matter_number": "2026-0007", "title": "Smith v. Jones", "client_id": "…",
  "client_name": "Acme Corp", "bank_account_id": "…", "account_name": "IOLTA Trust",
  "balance": "4200.00", "cleared_balance": "4200.00", "pending_amount": "0.00", "available": "4200.00",
  "evergreen": true, "minimum": "5000.00", "below_minimum": true}]
```

### `GET /api/trust/matters/{matter_id}/ledger`

The matter's balance and its entries in posting order. `cleared` is the date the deposit cleared (firm time
zone) or `null`; an uncleared, unreversed deposit carries `expected_cleared` from
`TrustService.expected_cleared_date` (the firm's hold days for the method, or the defaults). Reversals link
both ways: `reverses_entry_id` on the reversal, `reversed_by_entry_id` on the original.

```json
{"matter_id": "…", "matter_number": "2026-0007", "title": "Smith v. Jones", "bank_account_id": "…",
 "balance": "14000.00", "cleared_balance": "14000.00", "pending_amount": "0.00", "available": "14000.00",
 "entries": [
   {"entry_id": "…", "entry_type": "DEPOSIT", "transaction_date": "2026-11-15", "amount": "20000.00",
    "running_balance": "20000.00", "cleared": "2026-11-18", "cleared_at": "2026-11-18T15:02:11+00:00",
    "expected_cleared": null, "method": "CHECK", "reference": "1042", "payor_payee": "Acme Corp",
    "memo": "Retainer", "reverses_entry_id": null, "reversed_by_entry_id": null,
    "created_at": "2026-11-15T14:00:00+00:00"},
   {"entry_id": "…", "entry_type": "DISBURSEMENT", "amount": "-100.00", "running_balance": "19900.00",
    "reversed_by_entry_id": "…", "…": "…"},
   {"entry_id": "…", "entry_type": "REVERSAL", "amount": "100.00", "reverses_entry_id": "…", "…": "…"}
 ]}
```

Errors: `MATTER_NOT_FOUND` (404).

### `POST /api/trust/deposits`

```json
{"matter_id": "…", "bank_account_id": "…", "amount": "20000.00", "received_on": "2026-11-15",
 "method": "CHECK", "reference": "1042", "payor": "Acme Corp", "memo": "Retainer"}
```

`method` is `CHECK`, `ACH`, `WIRE`, `CARD`, `CASH` or `INTERNAL`; `reference` and `memo` are optional (the
memo defaults to "Deposit"). Wires and internal transfers clear at once.

```json
{"entry_id": "…", "cleared": false, "expected_cleared": "2026-11-20"}
```

Errors: `INVALID_AMOUNT`, `INVALID_METHOD`, `PAYOR_REQUIRED`, `BANK_ACCOUNT_INVALID`,
`BANK_ACCOUNT_MISMATCH` (the matter holds its trust in another account), `MATTER_NOT_FOUND` (404).

### `POST /api/trust/entries/{entry_id}/clear`

Body optional: `{"cleared_at": "2026-11-18T15:00:00Z"}` (defaults to now).

```json
{"entry_id": "…", "cleared_at": "2026-11-18T15:00:00+00:00"}
```

Errors: `NOT_A_DEPOSIT`, `ALREADY_CLEARED`, `ALREADY_REVERSED`, `ENTRY_NOT_FOUND` (404).

### `POST /api/trust/requests`

```json
{"matter_id": "…", "bank_account_id": "…", "entry_type": "DISBURSEMENT", "amount": "6000.00",
 "payee": "County Court Clerk", "memo": "Filing fee", "reference": "CK-2210"}
```

`entry_type` is `DISBURSEMENT`, `REFUND` or `TRANSFER_OUT` (trust applied to an invoice goes through
`POST /api/ar/invoices/{invoice_id}/trust-application`). Below the firm's approval threshold the entry is
posted at once (`APPROVED` with `posted_entry_id`); at or above it the request waits (`PENDING`, rule 10).

```json
{"request_id": "…", "status": "PENDING", "posted_entry_id": null}
```

Errors: `INVALID_ENTRY_TYPE`, `INVALID_AMOUNT`, `PAYEE_REQUIRED`, `MEMO_REQUIRED`, `TRUST_OVERDRAFT` (more
than the matter holds), `FUNDS_NOT_CLEARED` (more than has cleared), `BANK_ACCOUNT_MISMATCH`,
`MATTER_NOT_FOUND` (404).

### `GET /api/trust/requests?status=PENDING&matter_id=`

`status` is `PENDING` (the default), `APPROVED`, `REJECTED` or `CANCELLED`; `matter_id` is optional. Oldest
first.

```json
[{"request_id": "…", "matter_id": "…", "matter_number": "2026-0007", "bank_account_id": "…",
  "entry_type": "REFUND", "amount": "6000.00", "payee": "Acme Corp", "memo": "Return of unused retainer",
  "reference": null, "status": "PENDING", "requested_by": "…", "requested_by_name": "Victor Lund",
  "requested_at": "2026-11-15T14:05:00+00:00", "decided_by": null, "decided_by_name": null,
  "decided_at": null, "decision_note": null, "posted_entry_id": null}]
```

Errors: `INVALID_STATUS`.

### `POST /api/trust/requests/{request_id}/approve`

Body optional: `{"note": "Checked against the invoice"}`. The approver must be another user than the
requester (rule 11, no override).

```json
{"request_id": "…", "status": "APPROVED", "posted_entry_id": "…"}
```

Errors: `SELF_APPROVAL`, `NOT_PENDING`, `FUNDS_NOT_CLEARED`, `REQUEST_NOT_FOUND` (404).

### `POST /api/trust/requests/{request_id}/reject`

`{"note": "Not authorised by the client"}`; the note is required.

```json
{"request_id": "…", "status": "REJECTED", "posted_entry_id": null}
```

Errors: `NOTE_REQUIRED`, `SELF_APPROVAL`, `NOT_PENDING`, `REQUEST_NOT_FOUND` (404).

### `POST /api/trust/entries/{entry_id}/reverse`

`{"reason": "Posted to the wrong matter"}` (at least 10 characters). Posts a REVERSAL entry with the opposite
amount that names the original (rule 13); it is dated today when the original's period is locked.

```json
{"entry_id": "…", "reverses_entry_id": "…"}
```

Errors: `REASON_REQUIRED`, `ALREADY_REVERSED`, `CANNOT_REVERSE_REVERSAL`, `TRUST_OVERDRAFT` (reversing would
take the matter below zero or below its pending requests), `ENTRY_NOT_FOUND` (404).
