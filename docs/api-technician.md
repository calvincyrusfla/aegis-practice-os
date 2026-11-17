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

## Technician panel routes

The code is `aegis.web.routers.technician`. Every route below needs the `aegis_tech` cookie; without it
(or with only a staff or portal cookie) it answers 401 `TECHNICIAN_NOT_SIGNED_IN`. They act for the
technician's own firm only and **never return client data**: no matters, clients, time, invoices, trust
or emails. Refusals from the services answer 400 with their code unless the table says otherwise; a
malformed body answers 422.

### Branding

`GET /api/technician/branding` answers the [Branding](#branding) of the firm (the same fields as
`GET /api/branding`, see `docs/api-branding.md`) plus `warnings`: the colour contrast warnings for the
current primary and accent colours (`[]` when there are none). The logo and icon bytes are never in the
JSON; `has_logo` and `has_icon` say whether they are set.

`PUT /api/technician/branding` saves the fields it is given and leaves the others alone:

```json
{
  "app_name": "Larkspur Desk", "short_name": "Larkspur", "primary_color": "#1E3A5F",
  "accent_color": "#C8A464", "portal_name": "Larkspur Client Portal",
  "email_sender_name": "Larkspur & Venn LLP", "hide_powered_by": false,
  "letterhead": {
    "firm_name": "Larkspur & Venn LLP", "address_lines": ["12 Orchard Row", "Springfield, IL 62701"],
    "phone": "(555) 010-0199", "email": "office@example.com", "website": "https://example.com"
  }
}
```

It answers `{"branding": Branding, "warnings": [...]}`. A `letterhead` replaces the whole stored
letterhead. Colours are `#RRGGBB`; poor contrast is only a warning. The change is written to
`technician_activity` as `SETTINGS_CHANGE` ("Changed branding: ..." naming the fields).

| Status | Code | When |
|--------|------|------|
| 400 | `BAD_COLOR` | A colour is not `#RRGGBB` |
| 400 | `BAD_BRANDING` | An empty or too long name, an unknown field or letterhead line |

`POST /api/technician/branding/logo` and `POST /api/technician/branding/icon` take a
`multipart/form-data` body with the image in the field `file` (at most 1 MB per request). The part's
content type is used, or the file name's extension when it has none. Both answer the
[Branding](#branding) with `warnings`. `DELETE` on the same paths removes the image and answers the same.

| Status | Code | When |
|--------|------|------|
| 400 | `BAD_LOGO` | Not a PNG or SVG, over 512 KB, a side outside 64 to 2048 px, or an unsafe SVG (scripts, event attributes, external links, DOCTYPE or ENTITY declarations) |
| 400 | `BAD_ICON` | Not a 256x256 PNG or an ICO file of at most 512 KB |
| 400 | `UPLOAD_NOT_MULTIPART` | The body is not `multipart/form-data` |
| 400 | `UPLOAD_MISSING_FILE` | There is no `file` field |
| 413 | `UPLOAD_TOO_LARGE` | The request is larger than 1 MB |

### Support sessions

The rules are in `docs/api-support-sessions.md`; these are the technician's side.

- `GET /api/technician/support-sessions` answers `{"sessions": [SupportSession]}`: this technician's
  sessions only, newest first (`requested_at`, then `session_id`). Overdue ones are expired first.
- `POST /api/technician/support-sessions` with `{"reason": "...", "minutes": 60}` asks for a session and
  answers the new [SupportSession](#supportsession) (`REQUESTED`). Every managing partner gets an outbox
  message. Errors: `REASON_TOO_SHORT` (under 10 characters), `INVALID_MINUTES` (outside 30 to 480),
  `SESSION_ALREADY_OPEN` (this technician already has a requested or approved session).
- `GET /api/technician/support-sessions/active` answers the approved, unexpired session, or `null`.
- `POST /api/technician/support-sessions/{id}/cancel` withdraws a waiting request. The database lets a
  request move only to approved, denied or expired, so the request becomes `EXPIRED` and is written as
  `SUPPORT_EXPIRED` ("The technician cancelled the support request."). Errors: 404
  `SUPPORT_SESSION_NOT_FOUND` (not this technician's session), 400 `SESSION_NOT_REQUESTED` (no longer
  waiting).

### `GET /api/technician/health`

```json
{
  "version": "0.1.0", "edition": "production",
  "database": {"ok": true, "server_version": "16.4", "size_bytes": 48211968},
  "migrations": {"current": "0018", "head": "0018", "up_to_date": true},
  "disk": {"free_bytes": 120034123776, "total_bytes": 511101108224},
  "uptime_seconds": 3600,
  "recent_errors": []
}
```

- `database.ok` is false (and the other two `null`) when the database does not answer.
- `migrations.current` is the revision in `alembic_version`; `head` is the newest revision shipped with
  the code. Either is `null` when it cannot be read.
- `disk` is for the data folder (`AEGIS_DESKTOP_DATA_DIR`) or else the server's working folder.
- `uptime_seconds` counts from when the server loaded the routes.
- `recent_errors` holds the last 20 lines containing `ERROR` from the app's log files (the file handlers
  of the root and `aegis` loggers), or `[]` when no log file is configured.

### Firm setup

`GET /api/technician/firm` answers:

```json
{
  "name": "Larkspur & Venn LLP", "address_lines": ["12 Orchard Row"], "phone": "(555) 010-0199",
  "timezone": "America/Chicago", "edition": "production"
}
```

`name` and `timezone` are the `firms` row; `address_lines` and `phone` are the letterhead's.

`PUT /api/technician/firm` takes any of `name`, `timezone`, `address_lines` and `phone` and answers the
same shape. `name` and `timezone` change the `firms` row and are written to `technician_activity` as
`SETTINGS_CHANGE` ("Changed firm setup: name, timezone"). `address_lines` and `phone` change only those
letterhead lines (written as a branding change). Errors: `INVALID_TIMEZONE` (not an IANA time zone such
as `America/New_York`), `INVALID_FIRM_NAME` (empty or over 200 characters), `BAD_BRANDING` (a letterhead
line over 120 characters).

### `GET /api/technician/activity?limit=200`

This firm's `technician_activity`, newest first: `{"activity": [Activity]}`. `limit` is 1 to 1000
(default 200). Rows are ordered by `occurred_at` and then `activity_id` (a UUIDv7, time ordered), so rows
written in the same transaction keep their real order.

## Shapes

### Technician

```json
{
  "technician_id": "uuid", "firm_id": "uuid", "username": "rowan.ashby", "display_name": "Rowan Ashby"
}
```

### Branding

```json
{
  "app_name": "Aegis", "short_name": "Aegis", "primary_color": "#1E3A5F", "accent_color": "#C8A464",
  "has_logo": false, "has_icon": false,
  "letterhead": {"firm_name": "...", "address_lines": [], "phone": null, "email": null, "website": null},
  "portal_name": "... Client Portal", "email_sender_name": "...", "show_powered_by": true,
  "version": "16 hex characters"
}
```

### SupportSession

```json
{
  "session_id": "uuid", "technician_id": "uuid", "technician_name": "Rowan Ashby",
  "reason": "...", "requested_minutes": 60, "status": "REQUESTED",
  "requested_at": "2026-11-17T09:00:00Z", "decided_by": null, "decided_by_name": null,
  "decided_at": null, "decision_note": null, "starts_at": null, "expires_at": null,
  "ended_by": null, "ended_at": null
}
```

`status` is `REQUESTED`, `APPROVED`, `DENIED`, `ENDED` or `EXPIRED`.

### Activity

```json
{
  "activity_id": "uuid", "technician_id": "uuid or null", "technician_name": "Rowan Ashby",
  "session_id": "uuid or null", "kind": "SETTINGS_CHANGE", "detail": "Changed firm setup: timezone",
  "path": null, "occurred_at": "2026-11-17T09:00:00Z"
}
```

## For route authors

Technician-only routes take `CurrentTechnician` (`aegis.technician.session`), which gives a
`TechnicianPrincipal(technician_id, firm_id, username, display_name)`. Code that calls
`aegis.technician.accounts.sign_in` itself catches its `AegisError` inside the `firm_session` block, so
the failed-attempt count and the activity row are committed before the error is answered.
