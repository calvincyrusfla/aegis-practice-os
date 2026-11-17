# Aegis JSON API

Conventions: JSON only. Money is a string with two decimals (`"60.00"`), hourly rates a string with four
(`"300.0000"`). Dates are `YYYY-MM-DD`; instants are ISO 8601 UTC. Every route needs the signed session
cookie (`POST /api/session`); without it the answer is `401 NOT_SIGNED_IN`. Errors are
`{"code": "...", "message": "..."}` with status 403 for `PERMISSION_DENIED`, 404 for not-found codes and 400
for everything else.

## Time entries

All routes are under `/api/time`. Time is stored in whole minutes.

### EntryJSON

```json
{
  "entry_id": "uuid", "matter_id": "uuid", "matter_number": "2025-0042", "matter_title": "...",
  "client_name": "...", "timekeeper_id": "uuid", "timekeeper_name": "...", "entry_date": "2026-12-01",
  "actual_minutes": 10, "billable_minutes": 12, "narrative": "...", "task_code": "L110",
  "activity_code": "A104", "is_billable": true, "is_travel": false, "status": "DRAFT",
  "rate": null, "amount": null, "rate_source": null,
  "guideline_flags": [
    {"rule_id": "require_codes", "severity": "BLOCK", "message": "...", "field": "task_code", "suggestion": "..."}
  ],
  "override_reason": null, "source": "MANUAL"
}
```

`status` is `DRAFT` until released. `rate`, `amount` and `rate_source` are null on drafts and filled on
release. `severity` is `BLOCK`, `WARN` or `ADJUST`.

Saving a draft sets `billable_minutes` from the client's rounding settings (firm default: 6 minutes, rounded
up, no minimum) and stores the guideline preview in `guideline_flags`.

### GET /api/time/entries

Query: `from` and `to` (required, inclusive), `timekeeper_id` (default: you). Seeing another person's time
needs `view_all_time` (or `edit_others_time`); entries on matters walled from you are left out.

Response:

```json
{
  "entries": ["EntryJSON"],
  "totals": {
    "by_date": {"2026-12-01": {"actual_minutes": 10, "billable_minutes": 12, "released_minutes": 0, "draft_minutes": 12}},
    "actual_minutes": 10,
    "billable_minutes": 12
  }
}
```

Errors: `INVALID_RANGE`, `PERMISSION_DENIED`.

### POST /api/time/entries

Request: `{matter_id, entry_date, actual_minutes, narrative, task_code?, activity_code?, is_billable? (true),
is_travel? (false)}`. Response: EntryJSON with status `DRAFT` and source `MANUAL`, owned by you.
Needs `record_time` and access to the matter.

Errors: `PERMISSION_DENIED` (no permission, or the matter is walled from you), `NOT_FOUND` (no such matter),
`INVALID_MINUTES`, `PERIOD_LOCKED` (the date is in a locked accounting period).

### PATCH /api/time/entries/{entry_id}

Request: any of the POST fields. Response: EntryJSON, with rounding and flags recalculated. You may change your
own drafts (`record_time`); changing someone else's draft needs `edit_others_time`.

Errors: `ENTRY_NOT_FOUND`, `ENTRY_NOT_DRAFT` (released time cannot be edited), `PERMISSION_DENIED`,
`INVALID_MINUTES`, `INVALID_FIELD`, `PERIOD_LOCKED`.

### DELETE /api/time/entries/{entry_id}

Response: `204` with no body. Same rules and errors as PATCH.

### POST /api/time/entries/{entry_id}/check

Prices a draft without saving anything. Response:

```json
{"flags": ["flag"], "can_release": true, "rate": "300.0000", "amount": "60.00",
 "rate_source": "...", "billable_minutes": 12}
```

`can_release` is false while any BLOCK flag stands. The rate comes from the rate rules, then the timekeeper's
default; an ADJUST rule such as a rate cap changes the rate or minutes before the amount is computed. A
non-billable entry has amount `0.00` and still shows its rate.

Errors: `ENTRY_NOT_FOUND`, `ENTRY_NOT_DRAFT`, `PERMISSION_DENIED`, `NO_RATE`, `AMBIGUOUS_RATE`.

### POST /api/time/release

Request: `{"entry_ids": ["uuid"], "overrides": {"<entry_id>": {"<rule_id>": "reason"}}}` (`overrides`
optional). Releases your own drafts (needs `release_own_time`): it resolves the rate, applies ADJUST results,
computes the amount from the final billable minutes and records `rate_source`, the rounding used and any
override reason. Response:

```json
{"released": ["EntryJSON"], "blocked": [{"entry_id": "uuid", "flags": ["flag"]}]}
```

An entry with a BLOCK flag is not released and appears in `blocked`, unless every BLOCK rule has an override
reason of at least 10 characters. Other entries in the request are still released.

Errors: `ENTRY_NOT_FOUND`, `ENTRY_NOT_DRAFT`, `PERMISSION_DENIED` (also for someone else's entry),
`OVERRIDE_REASON_REQUIRED` (a reason shorter than 10 characters), `GUIDELINE_BLOCK` (the flags listed in the
message), `NO_RATE`, `AMBIGUOUS_RATE`, `PERIOD_LOCKED`.

### POST /api/time/release-day

Request: `{"date": "YYYY-MM-DD"}`. Same as `/release` for all of your drafts on that day. Same response and
errors.

### GET /api/time/matters

Query: `q` (matches matter number, title or client name, case-insensitive) and `limit` (default 20, 1 to 200).
Open matters that are not walled from you, with the matters you are on the team of first, then by matter
number.

```json
{"matters": [{"matter_id": "uuid", "matter_number": "...", "title": "...", "client_name": "...",
              "practice_area": "...", "is_my_team": true}]}
```

### Error codes

| Code | Status | Meaning |
| --- | --- | --- |
| `ENTRY_NOT_FOUND` | 404 | No such time entry. |
| `ENTRY_NOT_DRAFT` | 400 | Only draft time can be changed, deleted, checked or released. |
| `GUIDELINE_BLOCK` | 400 | The client's guidelines block the entry; the message lists the flags. |
| `OVERRIDE_REASON_REQUIRED` | 400 | A BLOCK override needs a reason of 10 or more characters. |
| `PERIOD_LOCKED` | 400 | The entry date is in a locked accounting period. |
| `PERMISSION_DENIED` | 403 | Missing permission, or an ethical wall screens the matter from you. |
| `NO_RATE` | 400 | No rate applies; add a rate rule or timekeeper default. |
| `AMBIGUOUS_RATE` | 400 | Two rate rules apply at the same level; end one of them. |
| `INVALID_RANGE` | 400 | `to` is before `from`. |
| `INVALID_MINUTES` | 400 | Minutes cannot be negative. |
| `INVALID_FIELD` | 400 | A field cannot be changed or cleared. |

## Demo data

Demo edition only: outside it both routes answer `404 NOT_DEMO`.

### GET /api/demo/state

Any signed-in user. Response: `{"seed": 2026, "anchor": "2026-11-13", "generated_at": "2026-11-13T14:14:00+00:00"}`,
read from the demo state that reset writes. Before any reset has recorded one, `anchor` and `generated_at`
are null.

### POST /api/demo/reset

Needs `reset_demo` (every role in the demo edition). Request: `{"seed": 2026, "anchor": "YYYY-MM-DD"}`, both
optional (seed 2026, anchor today in `America/New_York`). Drops and rebuilds all data, then regenerates it.
Only one reset runs at a time. Response:

```json
{"seed": 2026, "anchor": "2026-11-13", "counts": {"clients": 45}, "took_seconds": 31.2,
 "sign_in_again": false}
```

`sign_in_again` is true when the caller's user no longer exists after the reset (a different seed or anchor
makes different user ids); otherwise the session cookie stays valid.

Errors: `INVALID_DATE` (400), `PERMISSION_DENIED` (403), `NOT_DEMO` (404), `RESET_RUNNING` (409, a reset is
already running), `RESET_FAILED` (500, the message says which step failed).

## More API documents

- [Trust](api-trust.md)
- [Trust reconciliation and accounting period](api-trust-recon.md)
- [Invoices](api-invoices.md)
- [Bill runs](api-bill-runs.md)
- [Expenses](api-expenses.md)
- [A/R](api-ar.md)
- [Reports and accounting](api-reports.md)
- [Intake, signing and outbox](api-intake.md)
- [Migration](api-migration.md)
- [Deadlines, trigger events, calendar and sync log](api-deadlines.md)
- [Portal access and checkout desk](api-portal-admin.md)
- [Email filing and closing statements](api-filing-settlements.md)
- [Client portal](api-portal.md)
