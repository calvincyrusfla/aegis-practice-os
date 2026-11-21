# Invoices API

Routes under `/api/billing` (`aegis/web/routers/invoices.py`), backed by
`aegis.billing.invoices.InvoiceService`. Every route needs a signed-in user. JSON only; money is a string
with two decimals, rates a string with four, dates are `YYYY-MM-DD`. Errors come back as
`{"code": "...", "message": "..."}`.

Issued invoices never change except for their status (`ISSUED` to `SENT`, `ISSUED` or `SENT` to `VOID`)
and their sent and void details. Corrections are made with a credit memo.

## Permissions

| Action | Needs |
| --- | --- |
| List and open invoices | Any signed-in user. Without `view_firm_financials` only invoices of matters the user is on the team of are listed or opened |
| Send | `send_invoices` |
| Void, issue a credit memo | `write_off` |

An ethical wall that screens the user from a matter hides its invoices from lists and refuses actions on
them with `PERMISSION_DENIED`. An invoice the user may not see is reported as `INVOICE_NOT_FOUND`.

## InvoiceSummary

| Field | Type | Notes |
| --- | --- | --- |
| `invoice_id` | string (UUID) | |
| `invoice_number` | string or null | e.g. `INV-26-0042`; null only for drafts |
| `invoice_date` | string (date) | |
| `due_date` | string (date) | |
| `status` | string | `DRAFT`, `ISSUED`, `SENT` or `VOID` |
| `matter_id` | string (UUID) | |
| `matter_number` | string | |
| `matter_title` | string | |
| `bill_to_client_id` | string (UUID) | The payer |
| `bill_to_name` | string | The payer's display name, or its legal name |
| `split_percent` | string | Payer's share of the matter's bill, e.g. `"100.00"` |
| `fees_total` | string | |
| `expenses_total` | string | |
| `adjustments_total` | string | Write-downs |
| `total` | string | Negative on a credit memo |
| `sent_at` | string (timestamp) or null | |
| `sent_via` | string or null | `EMAIL`, `PORTAL`, `EBILLING` or `PRINT` |
| `credit_of_invoice_number` | string or null | Number of the original invoice, set on credit memos |
| `ledes_format` | string | `NONE`, `LEDES_1998B` or `LEDES_1998BI` |
| `ebilling_status` | string or null | Status of the latest e-billing submission: `SUBMITTED`, `ACCEPTED` or `REJECTED`; null when never submitted |

## Routes

### `GET /api/billing/invoices`

Query parameters, all optional: `status`, `client_id` (the payer), `matter_id`, `from` and `to`
(invoice date, inclusive), `q` (case-insensitive text search on the invoice number, the payer's name and
the matter number or title), `ebilling` (see below), `page` (default 1) and `page_size` (default 50, at
most 200). Newest first.

`ebilling` filters on the invoice's latest e-billing submission (the newest `ebilling_submissions` row,
by `submitted_at`): `rejected` keeps invoices whose latest submission was rejected, `accepted` those
whose latest was accepted, and `none` those never submitted. An invoice rejected and then accepted on
resubmission counts as accepted. The invoices panel's "Rejected by e-billing only" checkbox sends
`ebilling=rejected`.

Response: `{"invoices": [InvoiceSummary, ...], "total_count": 120, "page": 1, "page_size": 50}`

Errors: `INVALID_PAGE`, `INVALID_STATUS`, `INVALID_RANGE` (`to` before `from`), `INVALID_EBILLING`
(`ebilling` not `rejected`, `accepted` or `none`).

### `GET /api/billing/invoices/{invoice_id}`

The InvoiceSummary fields plus:

- `lines`: `[{invoice_line_id, source, line_date, timekeeper_name, timekeeper_class, description,
  task_code, activity_code, expense_code, quantity, rate, amount, writedown_amount}]`. `quantity` and
  `amount` have two decimals, `rate` four (or null), `source` is `TIME`, `EXPENSE`, `FLAT_FEE`,
  `HYBRID_FEE`, `ADJUSTMENT` or `CREDIT`.
- `credits`: `[InvoiceSummary]` of the credit memos made against this invoice.

Errors: `INVOICE_NOT_FOUND`.

### `POST /api/billing/invoices/{invoice_id}/send`

Body `{"via": "EMAIL"}` with `via` one of `EMAIL`, `PORTAL`, `EBILLING`, `PRINT`. Records `sent_at` and
`sent_via` and moves `ISSUED` to `SENT`. Response: InvoiceSummary.

Errors: `INVOICE_NOT_FOUND`, `PERMISSION_DENIED`, `INVALID_VIA`, `ALREADY_SENT`, `ALREADY_VOID`,
`INVOICE_NOT_ISSUED` (a draft).

### `POST /api/billing/invoices/{invoice_id}/void`

Body `{"reason": "Billed to the wrong client"}`. Works on `ISSUED` and `SENT` invoices. Response:
InvoiceSummary with status `VOID`.

Errors: `INVOICE_NOT_FOUND`, `PERMISSION_DENIED`, `REASON_REQUIRED`, `ALREADY_VOID`, `INVOICE_NOT_ISSUED`.

### `POST /api/billing/invoices/{invoice_id}/credit`

Body `{"reason": "...", "line_ids": ["..."]}` to credit chosen lines, or `{"reason": "...", "amount":
"125.50"}` to credit one amount; give exactly one of `line_ids` and `amount`. Creates a new, numbered,
`ISSUED` invoice dated today in the firm's time zone, linked to the original (`credit_of_invoice_number`).
Chosen lines are copied with negative amounts (their net after write-down); an amount becomes one
`ADJUSTMENT` line. The credit total can never be more than what is left of the original after earlier
credit memos (void ones do not count). Response: InvoiceSummary of the credit memo.

Errors: `INVOICE_NOT_FOUND`, `PERMISSION_DENIED`, `REASON_REQUIRED`, `INVALID_CREDIT` (neither or both
of `line_ids` and `amount`, an unknown line, an amount that is not above zero), `CREDIT_TOO_LARGE`,
`ALREADY_VOID`, `INVOICE_NOT_ISSUED` (a draft or a credit memo), `PERIOD_LOCKED`.

## E-billing submissions

Routes under `/api/invoices` (`aegis/web/routers/ebilling.py`), backed by
`aegis.billing.ebilling.EbillingService`. They send an invoice's LEDES 1998B file to the simulated
e-billing portal (the same text as the LEDES download). The portal decides at once by the client's
guideline set: every fee line's rate against the rate cap of its timekeeper class, and the UTBMS task
and activity codes when the set requires them. The first failing line gives the reason, for example
`Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00.`; every line's result is kept.
Listing follows the invoice's visibility rules above; submitting needs `send_invoices`.

### EbillingSubmission

| Field | Type | Notes |
| --- | --- | --- |
| `submission_id` | string (UUID) | |
| `invoice_id` | string (UUID) | |
| `portal_name` | string | `Simulated LEDES portal` |
| `submitted_by` | string (UUID) or null | |
| `submitted_by_name` | string or null | |
| `submitted_at` | string (timestamp) | |
| `status` | string | `SUBMITTED`, `ACCEPTED` or `REJECTED` |
| `decided_at` | string (timestamp) or null | |
| `reason` | string or null | Set when `REJECTED` |
| `line_results` | list | `[{line, type, timekeeper, task_code, activity_code, rate, total, status, messages}]`; `status` is `PASSED` or `FAILED`, `messages` a list of strings |

### `GET /api/invoices/{invoice_id}/ebilling-submissions`

Response `{"submissions": [EbillingSubmission]}`, newest first. Errors: `INVOICE_NOT_FOUND`,
`PERMISSION_DENIED`.

### `POST /api/invoices/{invoice_id}/ebilling-submissions`

No body. Submits the invoice and returns the new EbillingSubmission with the portal's decision. A
rejected invoice may be submitted again (after a fix, for example a credit memo and a new invoice);
an accepted one may not.

Errors: `INVOICE_NOT_FOUND`, `PERMISSION_DENIED` (no `send_invoices`, or an ethical wall),
`NOT_LEDES_CLIENT` (the client is not billed by LEDES), `INVOICE_NOT_ISSUED` (a draft or void invoice),
`EBILLING_ALREADY_ACCEPTED`.

## Errors

| Code | Status | Meaning |
| --- | --- | --- |
| `INVOICE_NOT_FOUND` | 404 | No such invoice, or not visible to the user |
| `INVOICE_NOT_ISSUED` | 400 | The invoice is still a draft (or a credit memo being credited) |
| `ALREADY_SENT` | 400 | The invoice was already sent |
| `ALREADY_VOID` | 400 | The invoice is void |
| `REASON_REQUIRED` | 400 | A void or credit memo needs a reason |
| `CREDIT_TOO_LARGE` | 400 | The credit is more than the invoice's remaining credit |
| `NOT_LEDES_CLIENT` | 400 | The invoice's client is not billed by LEDES, so it cannot go to the e-billing portal |
| `EBILLING_ALREADY_ACCEPTED` | 400 | The e-billing portal already accepted the invoice |
| `PERMISSION_DENIED` | 403 | Missing permission, or an ethical wall |

## Documents

The invoice PDF and the LEDES download are separate routes, built and documented by the invoice documents
piece (`aegis/web/routers/invoice_documents.py`). See its documentation for those routes.
