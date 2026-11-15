# A/R API

Routes under `/api/ar` (`aegis/web/routers/ar.py`), a thin layer over `aegis.ar.service.ARService` and
`aegis.ar.trust_payments`. Every route needs a signed-in user. JSON only; money is a string with two
decimals (`"1234.50"`), dates are `YYYY-MM-DD`, ids are UUID strings. Errors come back as
`{"code": "...", "message": "..."}`: 403 for `PERMISSION_DENIED`, 404 for not-found codes, 400 for other
business errors. A malformed body (missing field, bad date or UUID) is refused with 422 by request validation.

## Permissions

| Action | Needs |
| --- | --- |
| Aging, open items, invoice account, bank accounts | Any signed-in user; without `view_firm_financials` only matters the user is on the team of. Screened matters are hidden |
| Record, apply, return payments; list unapplied; credit; reminders; disputes; trust application | `record_payments` |
| Write off | `write_off` |

## Routes

### `GET /api/ar/aging?as_of=2026-11-13`

`as_of` defaults to today in the firm time zone.

```json
{
  "as_of": "2026-11-13",
  "buckets": ["0-30", "31-60", "61-90", "91-120", "over 120"],
  "rows": [
    {"client_id": "…", "client_name": "Acme Corp", "total": "1200.00", "disputed_invoices": 1,
     "buckets": {"0-30": "700.00", "31-60": "500.00", "61-90": "0.00", "91-120": "0.00", "over 120": "0.00"}}
  ],
  "bucket_totals": {"0-30": "700.00", "31-60": "500.00", "61-90": "0.00", "91-120": "0.00", "over 120": "0.00"},
  "grand_total": "1200.00"
}
```

Errors: `INVALID_AGING` (an invoice is dated after `as_of`).

### `GET /api/ar/open-items?client_id=&matter_id=`

Issued or sent invoices with a nonzero balance. Both filters optional.

```json
[{"invoice_id": "…", "invoice_number": "INV-26-0042", "client_id": "…", "matter_id": "…",
  "matter_number": "2026-0007", "invoice_date": "2026-10-01", "due_date": "2026-10-31",
  "total": "550.00", "paid": "100.00", "adjusted": "0.00", "balance": "450.00",
  "bucket": "31-60", "days_overdue": 13, "disputed": false}]
```

`bucket` and `days_overdue` are as of today in the firm time zone.

### `GET /api/ar/bank-accounts`

The firm's operating accounts for the payment form: `[{"bank_account_id": "…", "name": "Operating"}]`.

### `POST /api/ar/payments`

```json
{"client_id": "…", "received_on": "2026-11-13", "method": "CHECK", "amount": "100.00",
 "bank_account_id": "…", "reference": "1042", "memo": null,
 "allocations": [{"invoice_id": "…", "amount": "60.00"}], "auto_apply": true}
```

`method` is `CHECK`, `ACH`, `WIRE`, `CARD` or `CASH`. `allocations` is optional (an explicit split);
without it and with `auto_apply` true, the money goes to the client's open invoices, oldest first.

Response: `{"payment_id": "…", "applications": [{"invoice_id": "…", "amount": "100.00"}], "unapplied": "0.00"}`

Errors: `PERMISSION_DENIED`, `TRUST_PAYMENT_HERE`, `INVALID_METHOD`, `INVALID_AMOUNT`, `CLIENT_NOT_FOUND`,
`NOT_OPERATING_ACCOUNT`, `INVALID_ALLOCATION`.

### `GET /api/ar/payments/unapplied?client_id=`

```json
[{"payment_id": "…", "client_id": "…", "client_name": "Acme Corp", "received_on": "2026-11-13",
  "amount": "100.00", "unapplied": "40.00"}]
```

### `POST /api/ar/payments/{payment_id}/apply`

Body `{"applied_on": "2026-11-14", "allocations": [{"invoice_id": "…", "amount": "40.00"}]}`
(`allocations` optional). Response as for recording a payment.

Errors: `PAYMENT_NOT_FOUND`, `PAYMENT_RETURNED`, `NOTHING_TO_APPLY`, `INVALID_ALLOCATION`.

### `POST /api/ar/payments/{payment_id}/return`

Body `{"returned_on": "2026-11-15", "reason": "Check bounced"}`. Reverses the payment's applications.
Response: `{"payment_id": "…", "status": "RETURNED"}`

Errors: `PAYMENT_NOT_FOUND`, `REASON_REQUIRED`, `PERMISSION_DENIED`.

### `GET /api/ar/invoices/{invoice_id}/account?as_of=`

```json
{"invoice_id": "…", "total": "550.00", "paid": "100.00", "adjusted": "50.00", "balance": "400.00",
 "as_of": "2026-11-13", "bucket": "0-30",
 "applications": [{"application_id": "…", "payment_id": "…", "applied_on": "2026-11-01", "amount": "100.00",
                   "method": "CHECK", "reference_number": "1042", "payment_status": "RECEIVED",
                   "reverses_application_id": null}],
 "adjustments": [{"adjustment_id": "…", "kind": "CREDIT", "amount": "50.00", "adjusted_on": "2026-11-05",
                  "reason_code": "COURTESY", "note": "Goodwill"}],
 "reminders": [{"reminder_id": "…", "level": 1, "sent_on": "2026-11-20", "channel": "EMAIL"}],
 "disputes": [{"dispute_id": "…", "status": "OPEN", "opened_on": "2026-11-06", "reason": "Hours too high",
               "resolved_on": null, "resolution": null}]}
```

`bucket` is null when the invoice has no balance or is not open. Errors: `INVOICE_NOT_FOUND`.

### `POST /api/ar/invoices/{invoice_id}/credit` and `/write-off`

Body `{"amount": "50.00", "adjusted_on": "2026-11-05", "reason_code": "COURTESY", "note": "Goodwill"}`.
Credit reason codes: `COURTESY`, `BILLING_ERROR`, `OTHER`. Write-off: `SMALL_BALANCE`, `UNCOLLECTIBLE`,
`SETTLEMENT`, `OTHER`. Response: `{"adjustment_id": "…"}`

Errors: `PERMISSION_DENIED`, `INVOICE_NOT_FOUND`, `WRONG_REASON_CODE`, `NOTE_REQUIRED`, `INVALID_AMOUNT`, plus
the database's refusal when the amount is more than the balance.

### `POST /api/ar/invoices/{invoice_id}/reminders`

Body `{"sent_on": "2026-11-20", "level": 1, "channel": "EMAIL"}`. `level` (1 to 3) is optional: without it
the next due level is sent. `channel` is `EMAIL` (default), `PORTAL` or `PRINT`. Response: `{"level": 1}`

Errors: `INVALID_CHANNEL`, `INVALID_LEVEL`, `REMINDER_ALREADY_SENT`, `NO_REMINDER_DUE`.

### `POST /api/ar/invoices/{invoice_id}/disputes`

Body `{"opened_on": "2026-11-06", "reason": "Hours too high"}`. Pauses reminders. Response:
`{"dispute_id": "…"}`

Errors: `REASON_REQUIRED`, `INVOICE_NOT_OPEN`, `DISPUTE_ALREADY_OPEN`.

### `POST /api/ar/disputes/{dispute_id}/resolve`

Body `{"resolved_on": "2026-11-08", "resolution": "Agreed a credit"}`. Response:
`{"dispute_id": "…", "status": "RESOLVED"}`

Errors: `DISPUTE_NOT_FOUND`, `RESOLUTION_REQUIRED`, `DISPUTE_NOT_OPEN`, `RESOLVED_TOO_EARLY`.

### `POST /api/ar/invoices/{invoice_id}/trust-application`

Applies trust money of the invoice's matter to the invoice. Body
`{"amount": "200.00", "applied_on": "2026-11-13", "client_approved": false}`. Response:
`{"request_id": "…", "status": "POSTED", "payment_id": "…"}`. When the amount needs a second user's approval
the status is `PENDING` and `payment_id` is null.

Errors: `PERMISSION_DENIED`, `INVOICE_NOT_FOUND`, `INVOICE_NOT_OPEN`, `TRUST_CONSENT_REQUIRED`,
`INVALID_AMOUNT`, `OVER_APPLIED_INVOICE`, `TRUST_OVERDRAFT`.

### `POST /api/ar/trust-requests/{request_id}/settle`

Records the payment of an approved request. Response: `{"payment_id": "…"}`; `payment_id` is null while the
request is not yet posted.

Errors: `PERMISSION_DENIED`, `REQUEST_NOT_FOUND`, `INVOICE_NOT_FOUND`.
