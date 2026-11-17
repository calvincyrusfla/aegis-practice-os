# Client portal API

Routes for the client portal under `/portal/api`. They are thin layers over `aegis.portal.service.ClientPortal`
and `aegis.portal.checkout.start_checkout`; the rules are in `docs/portal-rules.md`. JSON only; ids are UUID
strings, money is a string with two decimals (`"1250.00"`), dates are `YYYY-MM-DD`, instants are ISO 8601
UTC. Errors come back as `{"code", "message"}`: 401 `PORTAL_NOT_SIGNED_IN`, 403 `ACCOUNT_DISABLED` or
`ACCOUNT_NOT_ACTIVE`, 404 for `*_NOT_FOUND`, 400 for every other business error, 422 for a malformed body
or query parameter.

A portal user only ever sees their own client's issued or sent invoices, its payments and the trust ledger
of its matters. Another client's invoice or checkout, a draft or void invoice and an unknown id all answer
404, never 403, so a portal user cannot learn that a record exists.

## Sign-in

The portal has its own sign-in, fully separate from the staff session:

- The cookie is `aegis_portal`, signed with HMAC-SHA256 under the server's secret key (the same scheme as
  the staff cookie `aegis_session`, with its own payload: `account_id`, `firm_id`, `issued_at`). It lasts
  12 hours, is `HttpOnly`, `SameSite=Lax`, `Secure` in production, and is only sent to `/portal`.
- A portal cookie never works on staff routes (`/api/...` answers 401 `NOT_SIGNED_IN`), and a staff cookie
  never works on `/portal/api` (401 `PORTAL_NOT_SIGNED_IN`). A staff cookie value placed in the portal
  cookie is refused too.
- Every portal request runs in `firm_session(engine, firm_id, None)`: the firm's row-level security with
  no staff user.

The flow:

1. A firm user with `record_payments` invites a client contact (the staff portal routes). The invitation
   email, stored in the outbox with kind `PORTAL_INVITE`, carries the one-time link
   `/portal/activate/<token>`.
2. The client opens it; the page calls `POST /portal/api/activate` with the token. The account becomes
   `ACTIVE`, the link stops working and the response sets the portal cookie.
3. Later the client asks for a sign-in link with `POST /portal/api/sign-in-link`. For an `ACTIVE` account
   a fresh one-time link `/portal/#/signin/<token>` is emailed: it is stored in the outbox with kind
   `PORTAL_INVITE` and a subject starting `Your sign-in link`. Only the token's sha256 is kept. An
   unknown, invited or disabled address gets the same 202 answer and no email, so the answer never tells
   whether an address is known. A new link replaces any earlier unused one.
4. The page calls `POST /portal/api/sign-in` with the token. The link stops working and the response sets
   the portal cookie.
5. `POST /portal/api/sign-out` clears the cookie.

Disabling an account (staff side) makes its unused link stop working, and every portal request with an
existing cookie then answers 403 `ACCOUNT_DISABLED`.

Every sign-in, invoice view, invoice download, trust statement view and payment start is written to the
portal activity log the firm sees.

## Shapes

### Me

```json
{
  "account_id": "uuid", "display_name": "Nora Castellan", "email": "nora@castellan-bakery.example",
  "client_id": "uuid", "client_name": "Castellan Bakery", "firm_name": "Hale & Whitcombe LLP"
}
```

### InvoiceRow

```json
{
  "invoice_id": "uuid", "invoice_number": "INV-2026-0142", "invoice_date": "2026-10-31",
  "due_date": "2026-11-30", "matter_number": "2025-0042", "matter_title": "Castellan lease review",
  "total": "1840.00", "paid": "500.00", "balance": "1340.00", "status": "OPEN", "days_past_due": 0
}
```

`status` is `OPEN` (a balance is due) or `PAID`. `days_past_due` is 0 for a paid invoice.

### InvoiceDetail

```json
{
  "invoice": {"...": "an InvoiceRow"},
  "fees_total": "1600.00", "expenses_total": "240.00", "adjustments_total": "0.00",
  "lines": [
    {"line_date": "2026-10-14", "description": "Review lease draft", "quantity": "2.50", "amount": "750.00"}
  ]
}
```

### Payment

```json
{
  "payment_id": "uuid", "received_on": "2026-11-02", "method": "CHECK", "reference_number": "1043",
  "amount": "500.00", "status": "POSTED", "returned_on": null,
  "applied": [{"invoice_id": "uuid", "invoice_number": "INV-2026-0142", "amount": "500.00"}]
}
```

### TrustStatement

```json
{
  "matter_id": "uuid", "matter_number": "2025-0042", "matter_title": "Castellan lease review",
  "date_from": "2026-11-01", "as_of": "2026-11-13", "opening_balance": "2000.00",
  "entries": [
    {"entry_date": "2026-11-05", "description": "Retainer top-up", "deposit": "1000.00",
     "withdrawal": null, "balance": "3000.00"}
  ],
  "closing_balance": "3000.00"
}
```

### Checkout

```json
{
  "checkout_id": "uuid", "method": "CARD", "amount": "1340.00", "fee": "39.16", "status": "PENDING",
  "failure_reason": null, "started_at": "2026-11-16T15:02:11Z",
  "checkout_url": "/portal/#/checkout/<checkout_id>",
  "invoices": [{"invoice_id": "uuid", "invoice_number": "INV-2026-0142", "amount": "1340.00"}]
}
```

`status` is `PENDING`, `SETTLED`, `FAILED` or `RETURNED`; the firm settles or fails a checkout at its
checkout desk. `fee` is the firm's processing fee (card 2.9% + 0.30, ACH 0.8% capped at 5.00); the client
is credited the full `amount`.

## Routes

### Sign-in

| Route | Body | Response | Errors |
| --- | --- | --- | --- |
| `POST /portal/api/activate` | `{"token": "..."}` | 200 Me, sets the portal cookie | 400 `INVITE_INVALID` (unknown, used, or the account is disabled) |
| `POST /portal/api/sign-in-link` | `{"email": "..."}` | 202 `{"accepted": true, "message": "..."}`, always | 422 when `email` is missing |
| `POST /portal/api/sign-in` | `{"token": "..."}` | 200 Me, sets the portal cookie | 400 `SIGN_IN_INVALID` (unknown, used, an invitation token, or the account is not active) |
| `POST /portal/api/sign-out` | none | 200 `{"signed_out": true}`, clears the cookie | none |
| `GET /portal/api/me` | none | 200 Me | 401 `PORTAL_NOT_SIGNED_IN`, 403 `ACCOUNT_DISABLED` |

### Invoices and payments

Every route below needs the portal cookie: 401 `PORTAL_NOT_SIGNED_IN` without it, 403 `ACCOUNT_DISABLED`
when the account was disabled.

| Route | Query | Response | Errors |
| --- | --- | --- | --- |
| `GET /portal/api/invoices` | `status=OPEN\|PAID\|ALL` (default `OPEN`) | 200 list of InvoiceRow, newest first | 400 `INVALID_FILTER` |
| `GET /portal/api/invoices/{invoice_id}` | none | 200 InvoiceDetail; logged as a view | 404 `INVOICE_NOT_FOUND` |
| `GET /portal/api/invoices/{invoice_id}/pdf` | none | 200 `application/pdf`, the document the firm sends; logged as a download | 404 `INVOICE_NOT_FOUND` |
| `GET /portal/api/payments` | none | 200 list of Payment, newest first | none |
| `GET /portal/api/trust-statement` | `as_of` (default today), `from` (default the first of the month of `as_of`) | 200 `{"as_of", "from", "statements": [TrustStatement]}`, one per matter with trust activity; logged as a view | 400 `INVALID_DATE_RANGE` (`from` after `as_of`), 422 for a date that is not `YYYY-MM-DD` |

### Checkout

| Route | Body | Response | Errors |
| --- | --- | --- | --- |
| `POST /portal/api/checkout` | `{"method": "CARD"\|"ACH", "allocations": [{"invoice_id": "uuid", "amount": "100.00"}]}` | 200 Checkout (`PENDING`); logged as a payment start | 400 `INVALID_METHOD`, `INVALID_AMOUNT` (not a number, zero or less, or no invoice chosen), `INVALID_ALLOCATION` (an invoice listed twice), `INVOICE_NOT_PAYABLE` (not an open invoice of the client), `AMOUNT_TOO_HIGH` (more than the invoice's balance) |
| `GET /portal/api/checkout/{checkout_id}` | none | 200 Checkout | 404 `CHECKOUT_NOT_FOUND` (unknown, or another client's) |

The checkout is opened for the signed-in account and its client. Settling, failing and returning it are
staff actions.
