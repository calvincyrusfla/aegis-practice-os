# Email filing and closing statements API

Routes for filing emails to matters (`aegis/web/routers/email_filing.py`) and for contingency closing
statements and their payouts (`aegis/web/routers/settlements.py`). They are thin layers over
`EmailFiling` and `SettlementService`. JSON only (except the two uploads and the PDF); ids are UUID strings,
money is a string with two decimals, instants are ISO 8601 UTC. Errors come back as `{"code", "message"}`:
403 `PERMISSION_DENIED`, 404 for `*_NOT_FOUND` and `NOT_FOUND`, 413 `FILE_TOO_LARGE`, 400 for every other
business error, 422 for a malformed JSON body, 401 when not signed in. Every route needs a signed-in user.
A matter walled from the user is treated as a refusal (403) on a direct read and left out of lists.

All people, firms and amounts in the examples are fictional.

## Permissions

| Action | Needs |
| --- | --- |
| Preview, file, list and read filed emails | `record_time` |
| Read closing statements, their lines and PDF | `view_trust` or `trust_request_disbursement` |
| Draft, replace, send, void a statement; request a payout | `trust_request_disbursement` |

## Email filing

### POST /api/email-filing/preview

`multipart/form-data` with one field `file`: an `.eml` file of at most 10 MB (`FILE_TOO_LARGE`, 413).
Nothing is saved. Response:

```json
{
  "email": {
    "subject": "Medical records for 2025-0042", "from": "m.dunleavy@example.com",
    "from_name": "Marguerite Dunleavy", "to": ["e.vance@example.com"], "cc": [],
    "sent_at": "2026-11-16T09:30:00Z", "word_count": 240,
    "attachments": [{"name": "records.pdf", "size": 20480, "content_type": "application/pdf"}],
    "body_preview": "first 2,000 characters of the body"
  },
  "matches": [
    {"matter_id": "uuid", "matter_number": "2025-0042", "matter_title": "Dunleavy v. Harbor Freight",
     "client_name": "Marguerite Dunleavy", "score": 1.0, "reason": "MATTER_NUMBER"}
  ]
}
```

`matches` has up to three matters, best first. `reason` is `MATTER_NUMBER` (score 1.0), `ADDRESS` (0.8, the
sender or a recipient is a contact of the client) or `CLIENT_NAME` (0.5, the client's name is in the subject).
Only matters the user can see are suggested.

### POST /api/email-filing

`multipart/form-data` with the fields `file` (the `.eml`, at most 10 MB) and `matter_id`. Files the email to
the matter and creates an open Time Review suggestion (6 minutes per started 250 words, 6 to 30). Response is
a FiledEmail with the body:

```json
{
  "email_id": "uuid", "matter_id": "uuid", "message_id": "<abc@example.com>",
  "from_address": "m.dunleavy@example.com", "from_name": "Marguerite Dunleavy",
  "to_addresses": ["e.vance@example.com"], "cc_addresses": [],
  "subject": "Medical records for 2025-0042", "sent_at": "2026-11-16T09:30:00Z",
  "body_text": "full text", "attachments": ["records.pdf"], "word_count": 240,
  "signal_id": "uuid", "filed_by": "uuid", "filed_at": "2026-11-16T15:02:11Z"
}
```

### GET /api/matters/{id}/emails

The FiledEmails of the matter, newest sent first, without `body_text`.

### GET /api/emails/{id}

One FiledEmail with `body_text` and the attachment names. 404 `NOT_FOUND`.

## Closing statements

Only contingency and hybrid matters can have a closing statement. A statement moves `DRAFT` to `SENT` to
`SIGNED`, or to `VOID`. The lines always add up to the gross settlement.

### Statement

```json
{
  "statement_id": "uuid", "matter_id": "uuid", "status": "DRAFT",
  "gross_amount": "150000.00", "fee_basis": "PERCENT", "fee_percent": "33.3333",
  "fee_amount": "49999.95", "client_net": "91381.45", "deposit_entry_id": "uuid",
  "signature_request_id": null, "prepared_by": "uuid", "created_at": "2026-11-16T15:02:11Z",
  "sent_at": null, "signed_at": null, "void_reason": null,
  "lines": [
    {"line_id": "uuid", "kind": "FEE", "payee": "Hale & Whitcombe LLP",
     "description": "Attorney's fee, 33.3333% of the gross settlement", "amount": "49999.95",
     "sort_order": 1, "paid": "0.00", "pending": "0.00", "remaining": "49999.95"}
  ]
}
```

`fee_basis` is `PERCENT` or `FIXED` (`fee_percent` is null for `FIXED`). Line `kind` is `FEE`, `COST`,
`LIEN`, `OTHER_PAYEE` or `CLIENT_NET`. `paid` is approved payouts, `pending` is payouts waiting for approval,
`remaining` is what can still be requested on the line.

### GET /api/settlements?matter_id=

Statements, newest first. `matter_id` is optional.

### GET /api/settlements/{id}

One Statement. 404 `STATEMENT_NOT_FOUND`.

### POST /api/settlements

```json
{
  "matter_id": "uuid", "gross": "150000.00", "fee_percent": "33.3333",
  "payees": [
    {"kind": "COST", "payee": "Redwood Court Reporting", "description": "Filing and records costs",
     "amount": "2418.60"},
    {"kind": "LIEN", "payee": "Bayview Regional Clinic", "description": "Medical lien", "amount": "6200.00"}
  ],
  "deposit_entry_id": "uuid"
}
```

Give `fee_percent` (0 to 100) or `fee_amount`, never both. `payees[].kind` is `COST`, `LIEN` or
`OTHER_PAYEE`; `deposit_entry_id` (the trust deposit of the settlement) is optional. Returns the Statement
as a draft: the fee line, the payee lines (costs, then liens, then others) and the client net.

### PUT /api/settlements/{id}

Same body without `matter_id`. Replaces the amounts and every line of a `DRAFT`; returns the Statement.

### POST /api/settlements/{id}/send

`{"signer_name": "Marguerite Dunleavy", "signer_email": "m.dunleavy@example.com"}`. Renders the closing
statement PDF, creates the signature request and sets the statement to `SENT`. Response:
`{"statement": Statement, "signing_url": "/sign/<token>"}`.

### POST /api/settlements/{id}/void

`{"reason": "Settlement fell through"}`. Sets the statement to `VOID`; returns the Statement.

### GET /api/settlements/{id}/pdf

The closing statement as `application/pdf`: the document that was sent for signature, or a fresh rendering
for a draft.

### POST /api/settlement-lines/{id}/payout

`{"bank_account_id": "uuid", "amount": "6200.00", "memo": "Pay Bayview Regional Clinic"}`. Requests a trust
disbursement against the line of a signed statement. Response:
`{"request_id": "uuid", "status": "PENDING", "posted_entry_id": null}`. `status` is `PENDING` until it is
approved; `posted_entry_id` is set once it has posted. 404 `LINE_NOT_FOUND`.

## Errors

| Code | Status | When |
| --- | --- | --- |
| `PERMISSION_DENIED` | 403 | The role lacks the permission, or the matter is behind an ethical wall |
| `NOT_FOUND` | 404 | The filed email or the matter being filed to does not exist |
| `MATTER_NOT_FOUND` | 404 | The matter of a statement does not exist |
| `STATEMENT_NOT_FOUND` | 404 | The statement does not exist |
| `LINE_NOT_FOUND` | 404 | The statement line does not exist |
| `FILE_TOO_LARGE` | 413 | The upload is over 10 MB |
| `UPLOAD_NOT_MULTIPART` | 400 | The upload is not `multipart/form-data` |
| `NO_FILE` | 400 | The form has no `file` field |
| `MATTER_REQUIRED` | 400 | `matter_id` is missing or not an id when filing an email |
| `EMAIL_UNREADABLE` | 400 | The file is not a readable email |
| `EMAIL_ALREADY_FILED` | 400 | This email (by its message id) is already filed to the matter |
| `NOT_CONTINGENCY` | 400 | The matter is not a contingency or hybrid matter |
| `FEE_BASIS` | 400 | Both or neither of `fee_percent` and `fee_amount`, or the fee is out of range |
| `INVALID_SETTLEMENT` | 400 | The gross is zero or less, or a payee amount is negative |
| `INVALID_AMOUNT` | 400 | An amount is not a number |
| `INVALID_PAYEE_KIND` | 400 | A payee kind is not `COST`, `LIEN` or `OTHER_PAYEE` |
| `NEGATIVE_NET` | 400 | The fee, costs and liens add up to more than the gross |
| `STATEMENT_UNBALANCED` | 400 | The lines do not add up to the gross (a database guard) |
| `STATEMENT_LOCKED` | 400 | The statement has left `DRAFT`; void it and prepare a new one |
| `SIGNER_NAME_REQUIRED`, `SIGNER_EMAIL_REQUIRED`, `VALUE_TOO_LONG` | 400 | The signer is missing or too long |
| `REASON_REQUIRED` | 400 | A void reason is blank |
| `SETTLEMENT_NOT_SIGNED` | 400 | A payout was requested before the client signed the statement |
| `SETTLEMENT_LINE_EXCEEDED` | 400 | The pending and approved payouts would exceed the line |
