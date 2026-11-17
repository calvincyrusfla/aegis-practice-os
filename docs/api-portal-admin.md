# Portal access and checkout desk API (staff)

Staff routes for the client portal: who may use it (invite, disable, list accounts), what portal users did
(the activity log), and the checkout desk where online payments are settled, declined or returned. They are
thin layers over `aegis.portal.service.PortalAdmin` and `aegis.portal.checkout.CheckoutDesk`; the rules are
in `docs/portal-rules.md`. JSON only; ids are UUID strings, money is a string with two decimals
(`"100.00"`), dates are `YYYY-MM-DD`, instants are ISO 8601 UTC. Errors come back as `{"code", "message"}`:
403 `PERMISSION_DENIED`, 404 for `*_NOT_FOUND` (and `NOT_FOUND` for a demo-only route outside the demo
edition), 400 for every other business error, 422 for a malformed body, 401 `NOT_SIGNED_IN` when not signed
in. Every route needs a signed-in firm user. The client-side portal routes are documented separately.

All names and data in the demo edition are fictional.

## Permissions

| Action | Needs |
| --- | --- |
| List portal accounts, invite, invite again, disable | `record_payments` |
| Read the portal activity log | `record_payments` |
| List and read checkouts; settle, fail or return a checkout | `record_payments` |
| Open the portal as a client (demo edition only) | `record_payments` |

## Shapes

### PortalAccount

```json
{
  "account_id": "uuid", "client_id": "uuid", "client_name": "Larkin Holdings",
  "contact_id": "uuid", "email": "dana@larkin.example", "display_name": "Dana Larkin",
  "status": "ACTIVE", "invited_at": "2026-10-02T14:12:00Z", "activated_at": "2026-10-03T14:12:00Z",
  "last_sign_in_at": "2026-11-12T15:40:00Z"
}
```

`status` is `INVITED` (the link has not been used yet), `ACTIVE` or `DISABLED`. `activated_at` and
`last_sign_in_at` are null until the client activates and signs in. The invitation token is never part of
the shape; only the response to an invitation in the demo edition adds `invite_link` (see below).

### ActivityRow

```json
{
  "activity_id": "uuid", "occurred_at": "2026-11-12T15:41:00Z", "account_id": "uuid",
  "account_name": "Dana Larkin", "client_id": "uuid", "kind": "VIEW_INVOICE", "object_id": "uuid",
  "label": "Viewed invoice 2026-0187"
}
```

`kind` is `SIGN_IN`, `VIEW_INVOICE`, `DOWNLOAD_INVOICE`, `VIEW_TRUST_STATEMENT` or `START_PAYMENT`.
`object_id` is the invoice, the matter (trust statement) or the checkout, and null for `SIGN_IN`. `label` is
a plain sentence for the screen, for example `"Signed in"` or `"Started a payment of $100.00"`.

### Checkout

```json
{
  "checkout_id": "uuid", "client_id": "uuid", "client_name": "Larkin Holdings", "account_id": "uuid",
  "method": "CARD", "amount": "100.00", "fee_amount": "3.20", "status": "SETTLED",
  "payment_id": "uuid", "failure_reason": null, "decided_by": "uuid", "decided_by_name": "Hannah Kerr",
  "decided_at": "2026-11-16T15:02:11Z", "started_at": "2026-11-16T14:58:40Z",
  "invoices": [{"invoice_id": "uuid", "invoice_number": "2026-0187", "amount": "100.00"}]
}
```

`method` is `CARD` or `ACH`. `status` is `PENDING`, `SETTLED`, `FAILED` or `RETURNED`. `fee_amount` is the
firm's processing fee (card 2.9% + 0.30, ACH 0.8% capped at 5.00); it is stored on the checkout only and the
client is credited the full `amount`. `account_id` is null when a firm user started the checkout.
`payment_id` is the A/R payment posted on settling. `decided_by`, `decided_by_name` and `decided_at` are
null while the checkout is pending. `invoices` lists how the amount is split over invoices.

## Portal accounts

- `GET /api/portal-accounts?client_id=` → `[PortalAccount]`, by display name. `client_id` limits the list to
  one client. Needs `record_payments`. Codes: `PERMISSION_DENIED`.
- `POST /api/portal-accounts` `{contact_id}` → the PortalAccount with `status: "INVITED"`. Invites a client
  contact, or invites an existing account again with a fresh one-time link (the old link stops working). The
  invitation is queued in the outbox as a `PORTAL_INVITE` message. In the demo edition only, the response
  also has `"invite_link": "/portal/activate/<token>"` so the presenter can open it; outside the demo the
  link is only in the email. Needs `record_payments`. Codes: `PERMISSION_DENIED`, `CONTACT_NOT_FOUND`,
  `CONTACT_EMAIL_REQUIRED`.
- `POST /api/portal-accounts/{id}/disable` (no body) → the PortalAccount with `status: "DISABLED"`. The
  account can no longer sign in, and an unused invitation link stops working. Needs `record_payments`.
  Codes: `PERMISSION_DENIED`, `PORTAL_ACCOUNT_NOT_FOUND`.
- `POST /api/portal-accounts/{id}/open-as-client` (no body, demo edition only) → `{"url":
  "/portal/#/signin/<token>"}`. Issues a fresh one-time sign-in link for an `ACTIVE` account, the same way
  the client's own sign-in-link route does (the account stores only the token's sha256), so the presenter
  can see the portal as that client. Each call gives a new link and the previous one stops working. Outside
  the demo edition the route answers 404 `NOT_FOUND`. Needs `record_payments`. Codes: `NOT_FOUND`,
  `PERMISSION_DENIED`, `PORTAL_ACCOUNT_NOT_FOUND`, `PORTAL_ACCOUNT_NOT_ACTIVE`.

## Portal activity

- `GET /api/portal-activity?client_id=&limit=` → `[ActivityRow]`, newest first. `client_id` limits the log
  to one client; `limit` defaults to 100 and is kept between 1 and 1000. Needs `record_payments`. Codes:
  `PERMISSION_DENIED`.

## Checkout desk

- `GET /api/checkouts?status=` → `[Checkout]`, newest first. `status` is `PENDING`, `SETTLED`, `FAILED` or
  `RETURNED`. Needs `record_payments`. Codes: `PERMISSION_DENIED`.
- `GET /api/checkouts/{id}` → the Checkout. Needs `record_payments`. Codes: `PERMISSION_DENIED`,
  `CHECKOUT_NOT_FOUND`.
- `POST /api/checkouts/{id}/settle` (no body) → the Checkout with `status: "SETTLED"` and `payment_id`.
  Posts a normal A/R payment dated today (firm time) into the firm's first active operating account, applied
  to the checkout's invoices. Needs `record_payments`. Codes: `PERMISSION_DENIED`, `CHECKOUT_NOT_FOUND`,
  `CHECKOUT_STATUS` (not pending), `NOT_OPERATING_ACCOUNT`, and the A/R payment codes (for example
  `AMOUNT_TOO_HIGH` when an invoice was paid in the meantime).
- `POST /api/checkouts/{id}/fail` `{reason}` → the Checkout with `status: "FAILED"` and `failure_reason`.
  Posts nothing. Needs `record_payments`. Codes: `PERMISSION_DENIED`, `CHECKOUT_NOT_FOUND`,
  `REASON_REQUIRED`, `CHECKOUT_STATUS` (not pending).
- `POST /api/checkouts/{id}/return` `{reason}` → the Checkout with `status: "RETURNED"`. Reverses the
  settled payment through the normal A/R return, dated today. Needs `record_payments`. Codes:
  `PERMISSION_DENIED`, `CHECKOUT_NOT_FOUND`, `REASON_REQUIRED`, `CHECKOUT_STATUS` (not settled).

## Error codes

| Code | Status | Meaning |
| --- | --- | --- |
| `NOT_SIGNED_IN` | 401 | No session, or it has ended. Sign in again. |
| `PERMISSION_DENIED` | 403 | The user's role lacks `record_payments`. |
| `NOT_FOUND` | 404 | A demo-only route was called outside the demo edition. |
| `PORTAL_ACCOUNT_NOT_FOUND` | 404 | No such portal account in the firm. |
| `CONTACT_NOT_FOUND` | 404 | No such client contact in the firm. |
| `CHECKOUT_NOT_FOUND` | 404 | No such checkout in the firm. |
| `CONTACT_EMAIL_REQUIRED` | 400 | The contact has no email address to send the invitation to. |
| `PORTAL_ACCOUNT_NOT_ACTIVE` | 400 | Only an active portal account can be opened as the client. |
| `CHECKOUT_STATUS` | 400 | The checkout is not in a status that allows this action. |
| `REASON_REQUIRED` | 400 | Failing or returning a checkout needs a reason. |
| `NOT_OPERATING_ACCOUNT` | 400 | The firm has no active operating bank account to deposit to. |
