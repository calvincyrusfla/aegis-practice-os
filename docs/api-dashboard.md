# Dashboard API

One call, `GET /api/dashboard`, returns the tiles the signed-in user may see. It is a thin layer over
`aegis.dashboard.service.DashboardService`; each tile is built by its own method. JSON only; money is a string
with two decimals (`"1234.50"`), dates are `YYYY-MM-DD`, instants are ISO 8601 UTC, ids are UUID strings. Errors
come back as `{"code", "message"}`: 400 `INVALID_DATE` for a bad `as_of`, 401 when not signed in.

A tile is present only when the user may see it: a missing key means "not for you". Ethical walls always
apply: a matter screened from the user adds nothing to any tile (no deadlines, amounts, balances or hits).

Aging buckets come from `aegis/ar/aging.py` and realization from the `realization` report
(`aegis/reports/billing_reports.py`); the dashboard defines neither a second time, so the A/R total equals the
`ar_aging` report total for the same `as_of`.

## Request

`GET /api/dashboard?as_of=YYYY-MM-DD`

`as_of` is optional and defaults to today in the firm's time zone. It fixes the A/R balances, the deadline
windows, the realization period and "today" in `my_day`, so tests are deterministic.

## Response

```json
{
  "as_of": "2026-11-13",
  "firm_name": "Whitcombe & Hale LLP",
  "tiles": { "ar_aging": {}, "unbilled": {}, "realization": {}, "trust": {}, "bill_run": null,
             "deadlines": {}, "conflicts": {}, "portal": {}, "my_day": {} }
}
```

| Tile | Needs | Shape |
| --- | --- | --- |
| `ar_aging` | `view_firm_financials` | `{buckets: [{bucket, amount, count}], total, overdue_total}`; `bucket` is `"0-30"`, `"31-60"`, `"61-90"`, `"91-120"` or `"120+"`, always all five, in that order. Open balances as of `as_of`; `overdue_total` is the part past its due date. |
| `unbilled` | `view_firm_financials` or `view_all_time`; otherwise (with `record_time`) the user's own time only | `{minutes, amount, by_timekeeper: [{name, minutes, amount}], oldest_entry_date, tracked_minutes}`. Released, billable time not yet on an invoice, on `HOURLY` and `HYBRID` matters only (ready to bill): `minutes`, `amount`, `by_timekeeper` and `oldest_entry_date` cover that time. `tracked_minutes` is the released, billable minutes on `FLAT_FEE`, `CONTINGENCY` and `PRO_BONO` matters, which are not billed by the hour (no amount). `by_timekeeper` is the top 8 by amount. `oldest_entry_date` is `null` with no time. |
| `realization` | `view_firm_financials` | `{period_from, period_to, standard_value, billed, collected, billing_realization_pct, collection_realization_pct}`. The period is the last 12 full months before the month of `as_of`. Percentages are strings with one decimal (`"92.4"`), or `null` when there is nothing to divide by. |
| `trust` | `view_trust` | `{total_balance, accounts: [{name, balance}], low_retainers: [{matter_id, matter_number, client_name, cleared_balance, minimum}], pending_approvals}`. `low_retainers` lists matters that apply trust funds to invoices (consent `YES`) whose cleared balance is below the minimum (5000.00). `pending_approvals` counts pending disbursement requests. |
| `bill_run` | `review_prebills` | The bill run that is not closed: `{run_id, period, status, prebills_total, by_state: [{state, count}]}`, or `null` when none. `period` reads `"2026-10-01 to 2026-10-31"` (period start to cut-off). |
| `deadlines` | everyone | `{overdue: [...], next_7_days: [...]}`, each `{deadline_id, due_date, title, matter_number, assigned_to_name, verification_status}`. Open deadlines on visible matters only: overdue is due before `as_of`; `next_7_days` is `as_of` through `as_of` + 6 days. The user's own first, then by due date; at most 50 per list. |
| `conflicts` | `manage_conflicts` | `{unresolved_hits, prospects: [{prospect_id, name, status, open_hits}]}`. Open hits of each prospect's latest conflict search (declined and opened prospects left out). Hits on a matter walled from the user are not counted. |
| `portal` | `record_payments` | `{recent: [{occurred_at, client_name, label}], pending_checkouts}`. `recent` is the last 10 portal events, newest first. |
| `my_day` | `record_time` | `{draft_minutes_today, draft_minutes_yesterday, open_suggestions, running_timer}`. `running_timer` is `{matter_number, started_at}` or `null`. Draft minutes are the user's own draft time entries on `as_of` and the day before. |

`deadlines` is the only tile every user gets. Which roles get which tiles follows `docs/permissions.md`; for
example a managing partner sees every tile, a bookkeeper sees `ar_aging`, `unbilled`, `realization` and
`trust` but not `conflicts`, and an associate sees `unbilled` (own time), `trust`, `deadlines` and `my_day`.
