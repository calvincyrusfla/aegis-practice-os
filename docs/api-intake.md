# Intake, signing and outbox API

Routes in `aegis/web/routers/intake.py` (`/api/intake`), `signing.py` (`/sign`, `/api/sign`) and
`outbox.py` (`/api/outbox`). They are thin layers over `IntakeService`, `ConflictService` and
`SigningService`; the rules are in `docs/intake-rules.md`. JSON only; ids are UUID strings, moments are
ISO 8601 with a time zone, dates are `YYYY-MM-DD`. Errors come back as `{"code", "message"}`: 403
`PERMISSION_DENIED`, 404 for `*_NOT_FOUND`, 400 for every other business error, 422 for a malformed body,
401 when not signed in. Every `/api/intake` and `/api/outbox` route needs a signed-in user; the signing
routes are public.

## Permissions

| Action | Needs |
| --- | --- |
| Create or edit a prospect or party, send the letter, open the matter | `open_close_matters` or `manage_conflicts` (opening the matter: `open_close_matters`) |
| Run a conflict search, read it, resolve a hit | `manage_conflicts` |
| Read prospects, parties, the letter | any signed-in user (a prospect whose matter is walled is hidden) |
| Outbox | `manage_firm_settings` or `reset_demo` (every role in the demo edition) |

A hit on a matter the user is walled from has `hidden: true`, no matter details and a generic name, and
cannot be resolved by that user (404).

## Prospects

- `GET /api/intake/prospects?status=` → `[{prospect_id, kind, name, status, practice_area, matter_title,
  responsible_attorney_name, created_at, open_hits}]`. `open_hits` counts OPEN hits in the latest search.
- `POST /api/intake/prospects` `{kind: "PERSON"|"ORGANIZATION", name, aliases?, email?, phone?,
  address_line1?, address_line2?, city?, region?, postal_code?, country?, practice_area?, matter_title?,
  responsible_attorney_id?, billing_arrangement?, terms?}` → the prospect (below).
- `GET /api/intake/prospects/{id}` → the prospect: all the fields above plus `prospect_id`,
  `responsible_attorney_name`, `status` (`DRAFT`, `CONFLICT_CHECK`, `CLEARED`, `WAIVED`, `ENGAGEMENT_SENT`,
  `ENGAGED`, `OPENED`), `declined_reason`, `opened_matter_id`, `created_at`, `updated_at`.
- `PATCH /api/intake/prospects/{id}` any subset of the create fields → the prospect. A prospect whose letter
  was sent is locked (`PROSPECT_LOCKED`). Changing the name or aliases sends it back to `DRAFT`.

## Parties

- `GET /api/intake/prospects/{id}/parties` → `[{prospect_party_id, name, aliases, role, created_at}]`
- `POST /api/intake/prospects/{id}/parties` `{name, role, aliases?}` → the party (`PARTY_EXISTS`,
  `INVALID_ROLE`)
- `DELETE /api/intake/prospects/{id}/parties/{party_id}` → 204

## Conflict search

- `POST /api/intake/prospects/{id}/conflict-search` → `{search_id, run_at, run_by_name, hits: [hit]}`.
  The prospect becomes `CONFLICT_CHECK` with hits, `CLEARED` without.
- `GET /api/intake/prospects/{id}/conflict-search` → the latest search, or `null`.
- hit = `{hit_id, searched_name, matched_name, kind, score, existing_role, matter_number, matter_title,
  client_name, hidden, resolution, resolution_reason, consent_by, consent_on, resolved_by_name,
  resolved_at}`. `score` is a number between 0 and 1; `resolution` is `OPEN`, `CLEARED` or `WAIVED`.
- `POST /api/intake/hits/{hit_id}/resolve` `{resolution: "CLEARED"|"WAIVED", reason, consent_by?,
  consent_on?}` → the hit. When no OPEN hit is left the prospect becomes `CLEARED` (or `WAIVED` if any hit
  was waived). Codes: `RESOLUTION_REASON_REQUIRED`, `HIT_ALREADY_RESOLVED`, `INVALID_RESOLUTION`.

## Engagement letter

- `POST /api/intake/prospects/{id}/engagement` → `{request_id, signing_url: "/sign/<token>",
  outbox_message_id}`. Needs a cleared or waived prospect with a search and no open hits
  (`NOT_CLEARED`, `SEARCH_REQUIRED`, `UNRESOLVED_HITS`, `PROSPECT_INCOMPLETE`, `TERMS_INCOMPLETE`).
- `GET /api/intake/prospects/{id}/engagement` → `{status, sent_at, completed_at, signer_name,
  decline_reason, signing_url}` for the latest letter, or `null`.
- `GET /api/intake/prospects/{id}/engagement.pdf` → the letter (`application/pdf`), 404 if none was sent.

## Opening the matter

- `POST /api/intake/prospects/{id}/open-matter` with an optional `{wall_user_ids?, wall_reason?}` →
  `{matter_id, matter_number}`. Needs `ENGAGED` (`NOT_ENGAGED`).

## Public signing (no sign-in; the token is the credential)

- `GET /sign/{token}` serves `static/sign.html` as `text/html`; if the file is missing, a plain message.
- `GET /api/sign/{token}` → `{title, firm_name, signer_name, status, sent_at, completed_at, demo}`
- `GET /api/sign/{token}/document.pdf` → the letter.
- `POST /api/sign/{token}/sign` `{signer_name}` → the same object, `status: "SIGNED"`.
- `POST /api/sign/{token}/decline` `{reason}` → the same object, `status: "DECLINED"`.

An unknown or malformed token is 404 `SIGNING_LINK_NOT_FOUND`. A link that was already signed, declined or
voided is refused with 409 `SIGNATURE_ALREADY_COMPLETED` (or `LETTER_NOT_PENDING`).

## Outbox

Nothing is sent; these are the messages the app would have emailed.

- `GET /api/outbox?kind=&page=` → `{messages: [{message_id, kind, to, cc, subject, created_at,
  created_by_name, attachments: [{index, filename, content_type, size}]}], total}`, newest first, 50 per
  page, `page` starts at 1.
- `GET /api/outbox/{id}` → the message plus `body`, `related_kind`, `related_id`.
- `GET /api/outbox/{id}/attachments/{index}` → the file with its content type, as a download. 404
  `MESSAGE_NOT_FOUND` or `ATTACHMENT_NOT_FOUND`.
