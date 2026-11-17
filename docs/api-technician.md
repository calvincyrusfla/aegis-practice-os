# Technician API: accounts and sign-in

The technician (the implementer) has its own account and its own sign-in, separate from firm users and
from the client portal. The rules are in `docs/technician-and-branding.md` (Rules 1 to 4). The code is
`aegis.technician.accounts` (accounts and the sign-in check), `aegis.technician.session` (the cookie and
the `current_technician` dependency) and `aegis.web.routers.technician_auth` (the routes).

JSON only; ids are UUID strings. Errors come back as `{"code", "message"}`.

## Accounts

A technician account belongs to one firm, is not a firm user, takes no seat and never appears in user
lists. Its passphrase (at least 14 characters, at least two kinds of characters) is stored only as a
scrypt hash. Its authenticator secret (RFC 6238 TOTP, 30-second step, SHA-1, 6 digits) is stored
encrypted with a key derived from `AEGIS_SECRET_KEY`, so the server must run with the same key that was
set when the account was created.

Creating an account and issuing a new authenticator secret are written to `technician_activity` as
`SETTINGS_CHANGE` ("Technician account created", "Technician authenticator code reset") and to the audit
log (without the hash or the secret).

## Command line

```
python -m aegis technician create --username U --name "Display Name" [--firm-id ID]
python -m aegis technician reset-code --username U [--firm-id ID]
```

- `create` asks twice for the passphrase (it is not echoed). For a scripted install set
  `AEGIS_TECH_PASSPHRASE` instead; it is then used without asking.
- Both print the `otpauth://` URI (to scan into an authenticator app) and the base32 secret. They are
  shown only this once.
- `reset-code` replaces the secret: the old authenticator entry stops working.
- Both act for the firm in the database: the single firm of a desktop install. When the database holds
  more than one firm, `--firm-id` is required (error `FIRM_REQUIRED`).
- They need `AEGIS_DATABASE_URL` and `AEGIS_SECRET_KEY`. Errors print `aegis: CODE: message` and exit
  with status 2 (`WEAK_PASSPHRASE`, `TECHNICIAN_EXISTS`, `TECHNICIAN_NOT_FOUND`, `INVALID_USERNAME`,
  `INVALID_DISPLAY_NAME`, `FIRM_NOT_FOUND`, `FIRM_REQUIRED`).

## Sign-in rules

- A sign-in needs the username, the passphrase and the current 6-digit code; a code from one step before
  or after is accepted.
- An unknown username, a wrong passphrase and a wrong code all answer the same: `SIGN_IN_FAILED`,
  "The username, passphrase or code is not right." Each failure is written to `technician_activity` as
  `SIGN_IN_FAILED` (for an unknown username without a technician id).
- Each failure for a known account adds one to `failed_attempts`. The fifth failure locks the account for
  15 minutes; while it is locked every attempt answers `SIGN_IN_LOCKED` with the unlock time, even with
  the right credentials. After the lock ends the count starts again from zero.
- A `DISABLED` account with the right credentials answers `TECHNICIAN_DISABLED`.
- A successful sign-in resets `failed_attempts`, clears the lock, sets `last_sign_in_at` and is written
  as `SIGN_IN`.
- At most 10 sign-in attempts per minute are accepted from one client address (kept in memory by the
  server); more answer 429 `TOO_MANY_ATTEMPTS`.

## The cookie

- The cookie is `aegis_tech`, signed with HMAC-SHA256 under the server's secret key: the same scheme as
  the staff cookie `aegis_session` and the portal cookie `aegis_portal`, with its own payload (`kind`
  `"technician"`, `technician_id`, `firm_id`, `issued_at`).
- It lasts 2 hours from sign-in, is `HttpOnly`, `SameSite=Strict`, `Secure` in production, path `/`.
- A technician cookie never works as a firm user session (`/api/...` staff routes answer 401
  `NOT_SIGNED_IN`) or on the portal (`/portal/api/...` answers 401 `PORTAL_NOT_SIGNED_IN`), even when its
  value is placed in those cookies. A staff or portal cookie never works on technician routes (401
  `TECHNICIAN_NOT_SIGNED_IN`).
- Technician requests run in `firm_session(engine, firm_id, None)`: the firm's row-level security with no
  firm user.

## Routes

### `POST /api/technician/sign-in`

```json
{"username": "rowan.ashby", "passphrase": "Quiet-Harbour-Lantern-27", "code": "492039"}
```

An optional `firm_id` names the firm when the same username exists in several firms. On success the
answer is the [Technician](#technician) and the response sets the `aegis_tech` cookie.

| Status | Code | When |
|--------|------|------|
| 401 | `SIGN_IN_FAILED` | Unknown username, wrong passphrase or wrong code |
| 423 | `SIGN_IN_LOCKED` | Five failures; locked for 15 minutes (the message gives the unlock time) |
| 403 | `TECHNICIAN_DISABLED` | The account is disabled |
| 429 | `TOO_MANY_ATTEMPTS` | More than 10 attempts in a minute from this address |
| 422 | | Malformed body |

### `POST /api/technician/sign-out`

Clears the cookie and answers `{"signed_out": true}`. When the request carries a valid technician cookie
the sign-out is written to `technician_activity` as `SIGN_OUT`.

### `GET /api/technician/me`

The signed-in technician, or 401 `TECHNICIAN_NOT_SIGNED_IN` without a valid cookie or when the account
is no longer `ACTIVE`.

## Shapes

### Technician

```json
{
  "technician_id": "uuid", "firm_id": "uuid", "username": "rowan.ashby", "display_name": "Rowan Ashby"
}
```

## For route authors

Technician-only routes take `CurrentTechnician` (`aegis.technician.session`), which gives a
`TechnicianPrincipal(technician_id, firm_id, username, display_name)`. Code that calls
`aegis.technician.accounts.sign_in` itself catches its `AegisError` inside the `firm_session` block, so
the failed-attempt count and the activity row are committed before the error is answered.
