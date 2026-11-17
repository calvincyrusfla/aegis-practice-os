# Support sessions and technician activity API (staff)

Staff routes for the managing partner side of support sessions: see the technician's requests, approve or
deny them, end a running session, and read the technician activity log. They are thin layers over
`aegis.technician.support.SupportAdmin`; the rules are in `docs/technician-and-branding.md` (Rules 6 to 17).
JSON only; ids are UUID strings and instants are ISO 8601 UTC. Errors come back as `{"code", "message"}`:
403 `PERMISSION_DENIED`, 404 for `*_NOT_FOUND`, 400 for every other business error, 422 for a malformed
body, 401 `NOT_SIGNED_IN` when not signed in. The technician-side request route is documented with the
technician routes.

## Permissions

| Action | Needs |
| --- | --- |
| List, approve, deny or end a support session | the `MANAGING_PARTNER` role |
| Read the technician activity log | the `MANAGING_PARTNER` role or `view_audit_log` |

## How a session moves

`REQUESTED` becomes `APPROVED`, `DENIED` or `EXPIRED`. `APPROVED` becomes `ENDED` or `EXPIRED`. A request
nobody answers within 24 hours expires. An approved session expires when `expires_at` passes
(`starts_at` plus `requested_minutes`). Expiry is applied whenever sessions are listed, decided or
checked, and each expiry is logged as `SUPPORT_EXPIRED`. Only one session per technician can be
`REQUESTED` or `APPROVED` at a time (`SESSION_ALREADY_OPEN`).

## Shapes

### SupportSession

```json
{
  "session_id": "uuid", "technician_id": "uuid", "technician_name": "Sam Rivera",
  "reason": "Import failed on the second step; need to read the log.",
  "requested_minutes": 120, "status": "APPROVED",
  "requested_at": "2026-11-16T09:00:00Z",
  "decided_by": "uuid", "decided_by_name": "Hannah Kerr", "decided_at": "2026-11-16T09:05:00Z",
  "decision_note": "Go ahead",
  "starts_at": "2026-11-16T09:05:00Z", "expires_at": "2026-11-16T11:05:00Z",
  "ended_by": null, "ended_at": null
}
```

`status` is `REQUESTED`, `APPROVED`, `DENIED`, `ENDED` or `EXPIRED`. Fields that do not apply yet are null.

### TechnicianActivity

```json
{
  "activity_id": "uuid", "technician_id": "uuid", "technician_name": "Sam Rivera",
  "session_id": "uuid", "kind": "SUPPORT_APPROVED",
  "detail": "Hannah Kerr approved the support session until 2026-11-16 11:05 UTC.",
  "path": null, "occurred_at": "2026-11-16T09:05:00Z"
}
```

`technician_id`, `technician_name` and `session_id` are null when they do not apply (for example a failed
sign-in with an unknown username). `kind` is one of `SIGN_IN`, `SIGN_IN_FAILED`, `SIGN_OUT`,
`SETTINGS_CHANGE`, `SUPPORT_REQUESTED`, `SUPPORT_APPROVED`, `SUPPORT_DENIED`, `SUPPORT_ENDED`,
`SUPPORT_EXPIRED`, `DATA_VIEW`.

## Routes

### GET /api/support-sessions

Query: `status` (optional, one of the five statuses). Returns a list of SupportSession, newest request
first. Errors: 400 `INVALID_STATUS`.

### POST /api/support-sessions/{session_id}/approve

Body: `{"note": "optional text"}` (the body may be left out). Starts the session now; `expires_at` is now
plus the requested minutes. Returns the SupportSession. Writes `SUPPORT_APPROVED`. Errors: 404
`SUPPORT_SESSION_NOT_FOUND`, 400 `SESSION_NOT_REQUESTED` (already decided or expired).

### POST /api/support-sessions/{session_id}/deny

Body: `{"note": "why"}` (required, not blank). Returns the SupportSession. Writes `SUPPORT_DENIED`.
Errors: 404 `SUPPORT_SESSION_NOT_FOUND`, 400 `NOTE_REQUIRED`, 400 `SESSION_NOT_REQUESTED`.

### POST /api/support-sessions/{session_id}/end

No body. Ends a running session at once. Returns the SupportSession. Writes `SUPPORT_ENDED`. Errors: 404
`SUPPORT_SESSION_NOT_FOUND`, 400 `SESSION_NOT_APPROVED` (not running, or it has just expired).

### GET /api/technician-activity

Query: `kind` (optional activity kind), `limit` (default 200, from 1 to 1000). Returns a list of
TechnicianActivity, newest first. Errors: 400 `INVALID_KIND`.
