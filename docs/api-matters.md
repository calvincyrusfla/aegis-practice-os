# Matters API

Routes for the matter list, one matter's detail, its time and its invoices. They are thin layers over
`aegis.matters.queries.MatterQueries`. JSON only; ids are UUID strings, dates are `YYYY-MM-DD`, instants are
ISO 8601 UTC, money is a string with two decimals (`"1250.00"`). Errors come back as `{"code", "message"}`:
403 `PERMISSION_DENIED`, 404 `MATTER_NOT_FOUND`, 400 for every other business error (`INVALID_FILTER`,
`INVALID_DATE`), 422 for a malformed parameter, 401 when not signed in. Every route needs a signed-in user.

Other matter-scoped data lives in other modules: `/api/trust/matters/{id}/ledger`,
`/api/deadlines?matter_id=`, `/api/matters/{id}/events`, `/api/matters/{id}/emails` and
`/api/settlements?matter_id=`. The paths here (`/api/matters`, `/api/matters/{id}`, `/time`, `/invoices`) do
not overlap with them.

## Visibility and money

| Who | Sees |
| --- | --- |
| `view_all_matters` | every matter not walled from them |
| anyone else | matters they are on the team of (`matter_team`) or are responsible for |

A matter an ethical wall screens from the user never appears in a list and answers 404 `MATTER_NOT_FOUND`
on every route, as if it did not exist. So does a matter outside the user's reach. That is why `walled` in
the detail is always `false`.

Money fields (`unbilled_amount`, `ar_balance`, every `totals` amount, `fee_cap_amount`, a team `rate`, the
amounts on time entries and invoices) are `null` unless the user holds `view_firm_financials` or is on the
matter's team or responsible for it. Trust balances are also shown to users with `view_trust`.
`unbilled_minutes` and `tracked_minutes` are never hidden. Without `view_all_time`, the time route lists only the user's own entries.

## How totals are computed

These follow the reports and A/R (`aegis/reports/*`, `aegis/ar/aging.py`):

- unbilled = time entries that are `RELEASED` (not yet billed) and billable, on a matter billed by the hour
  (`HOURLY` or `HYBRID`): `unbilled_minutes` is the sum of `billable_minutes`, `unbilled_amount` the sum of
  `amount`. Both are `0` / `"0.00"` on `FLAT_FEE`, `CONTINGENCY` and `PRO_BONO` matters
- tracked = the same released, billable time on a `FLAT_FEE`, `CONTINGENCY` or `PRO_BONO` matter:
  `tracked_minutes` is the sum of its `billable_minutes` (no amount; that time is not billed by the hour).
  It is `0` on hourly and hybrid matters
- `ar_balance` = the open balance (total minus payments applied minus adjustments) of `ISSUED` or `SENT`
  invoices, credit memos left out; `ar_overdue` is the part of it whose `due_date` is before today
- `billed_to_date` = total of those invoices; `collected_to_date` = payments applied to them;
  `written_off` = their `WRITE_OFF` adjustments
- trust balances come from `matter_trust_balances` (`trust_minimum` is `"5000.00"` for a matter whose trust
  consent is `YES`, the evergreen retainer, otherwise `null`)
- the next deadline is the earliest `OPEN` deadline due on or after today (ties by title)

## GET /api/matters

Query: `q` (matter number, title, claim number or client name, case-insensitive), `status` = `OPEN` (default,
every status but `CLOSED`), `CLOSED` or `ALL`, `practice_area`, `responsible` = `me` or a user id,
`client_id`, `limit` (default 200, at least 1, at most 1000). Answers 400 `INVALID_FILTER` for a bad
`status`, `responsible` or `client_id`.

```json
{
  "matters": [ { "...": "MatterRow" } ],
  "practice_areas": ["Commercial Litigation", "Insurance Defense"]
}
```

Matters are ordered by matter number. `practice_areas` lists the practice areas of all the matters the user
may see, whatever the other filters.

### MatterRow

```json
{
  "matter_id": "uuid", "matter_number": "2025-0042", "title": "Larkin v. Meridian Freight",
  "client_id": "uuid", "client_name": "Larkin Holdings",
  "practice_area": "Commercial Litigation", "billing_arrangement": "HOURLY", "status": "OPEN",
  "responsible_attorney_id": "uuid", "responsible_attorney_name": "Thomas Whitcombe",
  "opened_date": "2025-03-04",
  "unbilled_minutes": 330, "unbilled_amount": "1375.00", "tracked_minutes": 0, "ar_balance": "8200.50",
  "trust_balance": "5000.00",
  "next_deadline_date": "2026-12-14", "next_deadline_title": "Answer to complaint due"
}
```

`unbilled_amount`, `ar_balance` and `trust_balance` are `null` when the user may not see the money.
`unbilled_*` counts only hourly and hybrid matters; `tracked_minutes` counts the released, billable minutes on
flat-fee, contingency and pro bono matters (see "How totals are computed").
`next_deadline_date` and `next_deadline_title` are `null` when there is no open deadline ahead.

## GET /api/matters/{id}

A MatterDetail: every MatterRow field plus:

```json
{
  "closed_date": null, "claim_number": null, "fee_cap_amount": "25000.00", "contingency_percent": null,
  "team": [ {"user_id": "uuid", "name": "Thomas Whitcombe", "team_role": "RESPONSIBLE", "rate": "425.00"} ],
  "parties": [ {"name": "Meridian Freight LLC", "role": "ADVERSE_PARTY"} ],
  "billing_terms": {
    "arrangement": "HOURLY", "rates_source": "CLIENT", "payment_terms_days": 30, "split_payers": 0
  },
  "totals": {
    "billed_to_date": "52000.00", "collected_to_date": "43799.50", "written_off": "0.00",
    "unbilled_amount": "1375.00", "ar_balance": "8200.50", "ar_overdue": "0.00",
    "trust_balance": "5000.00", "trust_cleared_balance": "5000.00", "trust_minimum": "5000.00"
  },
  "walled": false,
  "counts": {"open_deadlines": 3, "filed_emails": 12, "open_invoices": 1, "settlements": 0}
}
```

`team` lists the responsible attorney first, then by name; `rate` is the matter rate override or `null`.
`parties` are ordered by role then name. `rates_source` says where the hourly rates come from: `MATTER`,
`CLIENT` or `FIRM` rate rules. `split_payers` counts the matter's split payers. `trust_minimum` is `null`
unless the matter keeps an evergreen retainer.

## GET /api/matters/{id}/time

Query: `from`, `to` (default: the last 90 days up to today), `status` = `ALL` (default), `DRAFT`, `RELEASED`
or `BILLED`. 400 `INVALID_DATE` for a date not written `YYYY-MM-DD`, 400 `INVALID_FILTER` for a bad `status`
or `from` after `to`.

```json
{
  "entries": [
    {"entry_id": "uuid", "entry_date": "2026-11-12", "timekeeper_name": "Daniel Okafor", "minutes": 72,
     "billable_minutes": 72, "narrative": "Draft motion to compel", "status": "BILLED",
     "rate": "300.00", "amount": "360.00", "invoice_number": "2026-1042"}
  ],
  "totals": {"minutes": 72, "billable_minutes": 72, "amount": "360.00"}
}
```

Newest first. `minutes` is the time actually worked. `rate`, `amount` and `invoice_number` are `null` on draft
time; `invoice_number` is the live invoice a billed entry went onto. `rate` and `amount` (and
`totals.amount`) are `null` when the user may not see the money.

## GET /api/matters/{id}/invoices

```json
{
  "invoices": [
    {"invoice_id": "uuid", "invoice_number": "2026-1042", "invoice_date": "2026-10-31",
     "due_date": "2026-11-30", "total": "8200.50", "paid": "0.00", "adjusted": "0.00",
     "balance": "8200.50", "status": "SENT", "days_past_due": 0}
  ],
  "totals": {"total": "8200.50", "paid": "0.00", "adjusted": "0.00", "balance": "8200.50"}
}
```

Every numbered invoice of the matter (drafts left out), newest first, with credit memos (negative amounts) and
`VOID` invoices. `balance` is `total - paid - adjusted`, and `0.00` for a void invoice. `days_past_due` is
the whole days past `due_date` while a balance is owed, otherwise 0. `totals` add up the invoices that are not
void. The money fields and `totals` are `null` when the user may not see the money.
