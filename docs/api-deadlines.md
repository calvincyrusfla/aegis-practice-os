# Deadlines, trigger events, calendar and sync log API

Routes for deadlines, trigger events (matter events), the calendar and the calendar sync log. They are thin
layers over the deadline service; the rules are in `docs/deadline-rules.md`. JSON only; ids are UUID
strings, dates are `YYYY-MM-DD`, instants are ISO 8601 UTC. Errors come back as `{"code", "message"}`: 403
`PERMISSION_DENIED`, 404 for `*_NOT_FOUND`, 400 for every other business error, 422 for a malformed body,
401 when not signed in. Every route needs a signed-in user. A matter walled from the user is treated as if
it did not exist: its deadlines, events and calendar entries are left out of lists and answer 404 on a
direct read.

RULE deadlines are labelled `"Sample rules (demo)"`. The rule set is fictional, not real law.

## Permissions

| Action | Needs |
| --- | --- |
| Read rules, deadlines, trigger events, the calendar, the sync log | any signed-in user who can see the matter |
| Add or edit a deadline, reset it to its rule, complete or cancel it, add or move a trigger event | `manage_deadlines` |
| Verify a deadline | `verify_deadlines`, and never the person who calculated it (`SAME_PERSON`) |
| Add, edit or delete a calendar event | any signed-in user for their own events; `manage_deadlines` for events owned by others |

## Shapes

### Deadline

```json
{
  "deadline_id": "uuid", "matter_id": "uuid", "matter_number": "2025-0042",
  "matter_title": "Larkin v. Meridian Freight", "client_name": "Larkin Holdings",
  "title": "Answer to complaint due", "due_date": "2026-12-14",
  "source": "RULE", "event_id": "uuid", "event_type": "COMPLAINT_SERVED",
  "rule_set_code": "SAMPLE", "rule_code": "ANSWER_21_DAYS",
  "court_code": "BAYVIEW_CIRCUIT", "court_name": "Bayview County Circuit Court",
  "computed_due_date": "2026-12-14", "explanation": "Served 2026-11-23; 21 calendar days is 2026-12-14, a court day.",
  "override_reason": null, "assigned_to": "uuid", "assigned_to_name": "Dana Whitcombe",
  "calculated_by": "uuid", "calculated_by_name": "Priya Hale",
  "status": "OPEN", "completed_at": null, "completed_by_name": null, "cancel_reason": null,
  "verification_status": "UNVERIFIED", "last_verified_by_name": null, "last_verified_at": null,
  "rules_label": "Sample rules (demo)"
}
```

`source` is `RULE` or `MANUAL`. For a `MANUAL` deadline `event_id`, `event_type`, `rule_set_code`,
`rule_code`, `court_code`, `court_name`, `computed_due_date` and `explanation` are null, and `rules_label`
is null. `status` is `OPEN`, `COMPLETE` or `CANCELLED`. `verification_status` is `UNVERIFIED`, `VERIFIED` or
`DISPUTED`. `override_reason` is set when a person moved a RULE deadline away from `computed_due_date`.

### DeadlineDetail

A Deadline plus two lists, newest first:

```json
{
  "...": "all Deadline fields",
  "verifications": [
    {"verification_id": "uuid", "verified_by_name": "Marcus Ellery", "verified_at": "2026-11-16T15:02:11Z",
     "checked_due_date": "2026-12-14", "outcome": "VERIFIED", "note": null}
  ],
  "changes": [
    {"change_id": "uuid", "old_due_date": "2026-12-14", "new_due_date": "2026-12-21",
     "reason": "CASCADE", "note": null, "changed_by_name": "Priya Hale", "changed_at": "2026-11-16T14:30:00Z"}
  ]
}
```

`outcome` is `VERIFIED` or `DISPUTED`. Change `reason` is `CASCADE`, `OVERRIDE` or `MANUAL_EDIT`.

### MatterEvent

```json
{
  "event_id": "uuid", "matter_id": "uuid", "event_type": "TRIAL_DATE",
  "court_code": "BAYVIEW_CIRCUIT", "court_name": "Bayview County Circuit Court",
  "event_date": "2027-03-08", "subject": null, "rule_set_code": "SAMPLE",
  "rules_label": "Sample rules (demo)", "deadline_count": 6
}
```

`event_type` is `TRIAL_DATE`, `COMPLAINT_SERVED`, `AMENDED_COMPLAINT_SERVED`, `MOTION_SERVED` or
`DISCOVERY_SERVED`. `subject` is used by motions (for example "motion to compel"). `deadline_count` is the
number of open RULE deadlines calculated from the event.

### CascadePreview

```json
{
  "event_id": "uuid", "old_date": "2027-03-08", "new_date": "2027-03-22",
  "moves": [
    {"deadline_id": "uuid", "title": "Pretrial statement due", "rule_code": "PRETRIAL_14_BEFORE",
     "old_due": "2027-02-22", "new_due": "2027-03-08", "explanation": "...", "into_past": false}
  ],
  "kept": [
    {"deadline_id": "uuid", "title": "Witness list due", "rule_code": "WITNESS_30_BEFORE",
     "due_date": "2027-02-05", "reason": "COMPLETE"}
  ],
  "plan_token": "9f2c...64 hex characters"
}
```

`kept[].reason` is `COMPLETE`, `CANCELLED`, `OVERRIDDEN` (a person set the date), `UNCHANGED` (the new
date gives the same result) or `NO_RULE` (the rule no longer exists). `plan_token` is the hex SHA-256 of the
event id, the new date and the sorted `(deadline_id, new_due)` pairs, so it changes whenever the plan would.

### CalendarItem

```json
{
  "kind": "DEADLINE", "id": "uuid", "date": "2026-12-14", "starts_at": null, "ends_at": null,
  "all_day": true, "title": "Answer to complaint due", "matter_id": "uuid", "matter_number": "2025-0042",
  "matter_title": "Larkin v. Meridian Freight", "status": "OPEN", "verification_status": "UNVERIFIED",
  "assigned_to_name": "Dana Whitcombe", "source": "RULE", "event_type": "COMPLAINT_SERVED",
  "kind_detail": null, "location": null
}
```

`kind` is `DEADLINE`, `TRIGGER` (a matter event) or `EVENT` (a calendar event). `date` is the firm-local
date. `starts_at` and `ends_at` are instants, null unless the item is a timed calendar event. `kind_detail` is
the calendar event kind (`HEARING`, `MEETING`, `CALL`, `OTHER`) for `EVENT` items, otherwise null.
`verification_status`, `assigned_to_name`, `source` and `event_type` apply to deadlines (`event_type` also to
triggers) and are null elsewhere. This is the shape `aegis/web/static/js/calendar/calendar-model.js` reads.

### CalendarEvent

```json
{
  "calendar_event_id": "uuid", "matter_id": "uuid", "matter_number": "2025-0042",
  "owner_user_id": "uuid", "owner_name": "Dana Whitcombe", "kind": "HEARING",
  "title": "Motion hearing", "starts_at": "2026-12-03T15:00:00Z", "ends_at": "2026-12-03T16:00:00Z",
  "all_day": false, "location": "Bayview County Circuit Court, Courtroom 4"
}
```

`matter_id` and `matter_number` are null for an event not tied to a matter.

### SyncLogEntry

```json
{
  "log_id": "uuid", "object_kind": "DEADLINE", "object_id": "uuid", "action": "CREATED",
  "summary": "Answer to complaint due, 2026-12-14", "provider": "demo", "logged_at": "2026-11-16T14:30:00Z"
}
```

`object_kind` is `DEADLINE`, `TRIGGER` or `EVENT`. Nothing is sent to an outside calendar in the demo; the log
records what would have been synced.

## Rules

- `GET /api/deadline-rules` → `{rule_set_code, rules_label, courts: [{court_code, court_name}], rules:
  [{rule_code, event_type, title, days, day_type, direction, description}]}`. Read only.

## Deadlines

- `GET /api/deadlines?matter_id=&from=&to=&status=&assigned_to=&verification=` → `[Deadline]`, by due date.
  `from` and `to` are inclusive dates; `status` is `OPEN`, `COMPLETE` or `CANCELLED`; `assigned_to` is `me` or
  a user id; `verification` is `UNVERIFIED`, `VERIFIED` or `DISPUTED`. Codes: `MATTER_NOT_FOUND`,
  `INVALID_RANGE`, `INVALID_FILTER`.
- `GET /api/deadlines/{id}` → DeadlineDetail. Codes: `DEADLINE_NOT_FOUND`.
- `POST /api/deadlines` `{matter_id, title, due_date, assigned_to?}` → the Deadline, `source: "MANUAL"`.
  Needs `manage_deadlines`. Codes: `PERMISSION_DENIED`, `MATTER_NOT_FOUND`, `TITLE_REQUIRED`, `INVALID_DATE`.
- `PATCH /api/deadlines/{id}` any subset of `{title, due_date, assigned_to, override_reason}` → the Deadline.
  Needs `manage_deadlines`. Moving the date of a RULE deadline needs `override_reason` and records an
  `OVERRIDE` change; for a MANUAL deadline it records a `MANUAL_EDIT` change. A changed date clears the
  verification (back to `UNVERIFIED`). Codes: `PERMISSION_DENIED`, `DEADLINE_NOT_FOUND`,
  `OVERRIDE_REASON_REQUIRED`, `DEADLINE_CLOSED`, `INVALID_DATE`.
- `POST /api/deadlines/{id}/reset-to-rule` (no body) → the Deadline with `due_date` back at
  `computed_due_date` and the `override_reason` cleared. Needs `manage_deadlines`. Codes: `PERMISSION_DENIED`,
  `DEADLINE_NOT_FOUND`, `DEADLINE_CLOSED`, `NOT_A_RULE_DEADLINE`.
- `POST /api/deadlines/{id}/verify` `{checked_due_date, note?}` → the Deadline. The second person enters the
  date they worked out themselves. A match gives `VERIFIED`. A different date is not accepted as a
  verification: it is recorded as `DISPUTED`, the note is required and the call answers `VERIFY_MISMATCH`.
  Needs `verify_deadlines`. Codes: `PERMISSION_DENIED`, `DEADLINE_NOT_FOUND`, `SAME_PERSON`,
  `VERIFY_MISMATCH`, `NOTE_REQUIRED`, `DEADLINE_CLOSED`.
- `POST /api/deadlines/{id}/complete` (no body) → the Deadline with `status: "COMPLETE"`. Needs
  `manage_deadlines`. Codes: `PERMISSION_DENIED`, `DEADLINE_NOT_FOUND`, `DEADLINE_STATUS` (already complete or
  cancelled).
- `POST /api/deadlines/{id}/cancel` `{reason}` → the Deadline with `status: "CANCELLED"` and `cancel_reason`.
  Needs `manage_deadlines`. Codes: `PERMISSION_DENIED`, `DEADLINE_NOT_FOUND`, `REASON_REQUIRED`,
  `DEADLINE_STATUS`.

## Trigger events

- `GET /api/matters/{id}/events` → `[MatterEvent]`, by date. Codes: `MATTER_NOT_FOUND`.
- `POST /api/matters/{id}/events` `{event_type, court_code, event_date, subject?, assigned_to?}` →
  `{event: MatterEvent, deadlines: [Deadline]}`: the event and the RULE deadlines calculated from it, assigned
  to `assigned_to` (default: the user). `subject` is required for `MOTION_SERVED`. Needs `manage_deadlines`.
  Codes: `PERMISSION_DENIED`, `MATTER_NOT_FOUND`, `TRIAL_EXISTS` (the matter already has a trial date; move
  it instead), `INVALID_EVENT_TYPE`, `INVALID_COURT`, `INVALID_DATE`, `SUBJECT_REQUIRED`.
- `POST /api/matter-events/{id}/preview-move` `{new_date}` → CascadePreview. Changes nothing. Codes:
  `PERMISSION_DENIED`, `EVENT_NOT_FOUND`, `INVALID_DATE`.
- `POST /api/matter-events/{id}/move` `{new_date, plan_token}` → CascadePreview of what was applied. The event
  and every move in the plan are saved together, each as a `CASCADE` change. `plan_token` must be the one
  from a preview of the same `new_date`; if deadlines or the event changed since, nothing is saved and the
  answer is `PLAN_STALE`: preview again. Needs `manage_deadlines`. Codes: `PERMISSION_DENIED`,
  `EVENT_NOT_FOUND`, `INVALID_DATE`, `PLAN_STALE`.

### Example: moving a trial date

The trial of matter 2025-0042 moves from 2027-03-08 to 2027-03-22.

```
POST /api/matter-events/4c1e.../preview-move
{"new_date": "2027-03-22"}

200 {"event_id": "4c1e...", "old_date": "2027-03-08", "new_date": "2027-03-22",
     "moves": [{"deadline_id": "a7d0...", "title": "Pretrial statement due", "rule_code": "PRETRIAL_14_BEFORE",
                "old_due": "2027-02-22", "new_due": "2027-03-08", "explanation": "...", "into_past": false}],
     "kept": [{"deadline_id": "b3f9...", "title": "Witness list due", "rule_code": "WITNESS_30_BEFORE",
               "due_date": "2027-02-05", "reason": "COMPLETE"}],
     "plan_token": "9f2c..."}
```

After the user reviews the moves, apply the same plan by sending the token back:

```
POST /api/matter-events/4c1e.../move
{"new_date": "2027-03-22", "plan_token": "9f2c..."}

200 the same CascadePreview
```

If someone changed a deadline between the two calls, the second answers `400 PLAN_STALE`; run the preview
again and show the new plan.

## Calendar

- `GET /api/calendar?from=&to=&scope=mine|all` → `{items: [CalendarItem], firm_timezone, rules_label}`.
  `from` and `to` are inclusive firm-local dates (both required); `scope` is `mine` (default: deadlines
  assigned to the user, the user's calendar events and the triggers of matters they are on) or `all`. Items
  are sorted by date. `firm_timezone` is an IANA name such as `America/Los_Angeles`; `rules_label` is
  `"Sample rules (demo)"`. Codes: `INVALID_RANGE`, `INVALID_SCOPE`.
- `POST /api/calendar-events` `{kind, title, starts_at, ends_at?, all_day?, location?, matter_id?}` → the
  CalendarEvent, owned by the user. `kind` is `HEARING`, `MEETING`, `CALL` or `OTHER`. Codes:
  `MATTER_NOT_FOUND`, `TITLE_REQUIRED`, `INVALID_KIND`, `INVALID_RANGE`, `PERMISSION_DENIED`.
- `PATCH /api/calendar-events/{id}` any subset of the create fields → the CalendarEvent. Codes:
  `PERMISSION_DENIED`, `EVENT_NOT_FOUND`, `MATTER_NOT_FOUND`, `INVALID_KIND`, `INVALID_RANGE`.
- `DELETE /api/calendar-events/{id}` → 204. Codes: `PERMISSION_DENIED`, `EVENT_NOT_FOUND`.

## Sync log

- `GET /api/calendar/sync-log?limit=&offset=` → `{entries: [SyncLogEntry], total}`, newest first; `limit`
  defaults to 50 (1 to 200), `offset` to 0. Codes: `INVALID_RANGE`.

## Error codes

| Code | Status | Meaning |
| --- | --- | --- |
| `PERMISSION_DENIED` | 403 | Missing permission, or an ethical wall screens the matter from you. |
| `DEADLINE_NOT_FOUND` | 404 | No such deadline, or its matter is walled from you. |
| `EVENT_NOT_FOUND` | 404 | No such trigger event or calendar event. |
| `MATTER_NOT_FOUND` | 404 | No such matter, or it is walled from you. |
| `TRIAL_EXISTS` | 400 | The matter already has a trial date; move it instead of adding another. |
| `PLAN_STALE` | 400 | The plan token no longer matches; preview the move again. |
| `OVERRIDE_REASON_REQUIRED` | 400 | Moving a RULE deadline's date needs an override reason. |
| `NOTE_REQUIRED` | 400 | A differing checked date needs a note explaining it. |
| `REASON_REQUIRED` | 400 | Cancelling needs a reason. |
| `SAME_PERSON` | 400 | The person who calculated a deadline cannot verify it. |
| `VERIFY_MISMATCH` | 400 | The checked date differs from the due date; the deadline is marked `DISPUTED`. |
| `DEADLINE_CLOSED` | 400 | The deadline is complete or cancelled and cannot be edited, reset or verified. |
| `DEADLINE_STATUS` | 400 | The deadline is not in a status that allows this action (complete or cancel). |
| `NOT_A_RULE_DEADLINE` | 400 | Only a RULE deadline can be reset to its rule. |
| `INVALID_DATE`, `INVALID_RANGE`, `INVALID_FILTER`, `INVALID_SCOPE`, `INVALID_KIND`, `INVALID_EVENT_TYPE`, `INVALID_COURT` | 400 | A value is malformed or not allowed. |
| `TITLE_REQUIRED`, `SUBJECT_REQUIRED` | 400 | A required text field is empty. |
