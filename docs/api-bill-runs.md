# Bill runs API

Routes under `/api/billing` (`aegis/web/routers/bill_runs.py`), backed by `aegis.billing.runs.BillRunService`.
Every route needs a signed-in user. JSON only; money is a string with two decimals, rates a string with four,
dates are `YYYY-MM-DD`. Errors come back as `{"code": "...", "message": "..."}`.

A **bill run** collects pre-bills up to a cut-off date. Opening a run builds one **pre-bill** for every open
matter that has released, unbilled time or expenses (or a due flat fee, milestone or hybrid month) on or
before the cut-off, using `aegis.billing.prebill.build_prebill` with the matter's billing terms, the client's
guideline set, the fees already billed on the matter and its split payers. Matters with nothing to bill get no
pre-bill. A reviewer then writes lines down, excludes or includes them, edits descriptions and moves the
pre-bill through `BUILT`, `ATTORNEY_REVIEW`, `READY` and `HELD`. `FINALIZED` is set only by finalizing.

Totals follow one rule: `total = fees_total + expenses_total - adjustments_total`, where fees and expenses are
the sums of the included lines and adjustments are their write-downs. Every change recomputes and stores them.

## Permissions

| Action | Needs |
| --- | --- |
| Open a run, close a run | `run_bill_runs` |
| See runs and pre-bills | `run_bill_runs`, or `review_prebills` (then only pre-bills you review) |
| Change a pre-bill (write-down, exclude, include, edit, state, rebuild) | `run_bill_runs`, or `review_prebills` and being the pre-bill's reviewer (the matter's responsible attorney) |

An ethical wall that screens the user from a matter refuses the request with `PERMISSION_DENIED`, and walled
matters get no pre-bill in a run that user opens and never appear in lists.

## Routes

### `GET /runs`
`{"runs": [RunSummary]}`, newest cut-off first.

### `POST /runs`
Body: `{"cut_off": "2026-10-31", "period_start": "2026-10-01", "name": "October 2026 run", "matter_ids": [...]}`.
Only `cut_off` is required. `period_start` defaults to the first day of the cut-off month, `name` to
`"October 2026 run"`, and `matter_ids` limits the run to those matters. Returns `RunDetail` plus
`"skipped": [{matter_id, matter_number, code, message}]`. A matter that already has a pre-bill in another open
run is skipped with code `PREBILL_EXISTS` (not an error).

### `GET /runs/{run_id}`
`RunDetail`.

### `POST /runs/{run_id}/close`
Returns `RunDetail`. Allowed only while no pre-bill is `BUILT`, `ATTORNEY_REVIEW` or `READY`; `HELD`
pre-bills stay as they are and their time and expenses remain unbilled for a later run.

### `GET /prebills/{prebill_id}`
`PrebillSummary` plus `"lines": [LineJSON]`.

### `POST /prebills/{prebill_id}/state`
Body: `{"state": "READY"}`. One of `BUILT`, `ATTORNEY_REVIEW`, `READY`, `HELD`. Returns the pre-bill detail.

### `POST /prebills/{prebill_id}/lines/{line_id}/writedown`
Body: `{"amount": "25.00", "reason": "COURTESY", "note": "..."}`. `reason` is required (see
`GET /writedown-reasons`); `OTHER` also needs a `note`. The write-down replaces an earlier one on the line and
cannot be more than the line amount or be put on an excluded line. Returns the pre-bill detail.

### `POST /prebills/{prebill_id}/lines/{line_id}/exclude`
Takes the line off the bill (its write-down is dropped). Returns the pre-bill detail.

### `POST /prebills/{prebill_id}/lines/{line_id}/include`
Puts the line back. Lines listed as work done under a flat fee carry no charge and cannot be included.
Returns the pre-bill detail.

### `PATCH /prebills/{prebill_id}/lines/{line_id}`
Body: `{"description": "..."}`. Sets `edited_description`, the text shown on the invoice. Empty text goes back
to the original. Returns the pre-bill detail.

### `POST /prebills/{prebill_id}/rebuild`
Builds the pre-bill again from current data. Write-downs, exclusions and edited descriptions are kept for
lines whose time entry or expense is still on it. The state goes back to `BUILT`. Returns the pre-bill detail.

### `GET /writedown-reasons`
`{"reasons": [{"code", "label"}]}`:

| Code | Label |
| --- | --- |
| `COURTESY` | Courtesy discount |
| `INEFFICIENCY` | Inefficiency |
| `CLIENT_GUIDELINE` | Client guideline |
| `RATE_DISCOUNT` | Rate discount |
| `DUPLICATE` | Duplicate entry |
| `NON_BILLABLE_WORK` | Non-billable work |
| `OTHER` | Other |

## JSON shapes

### RunSummary
`{run_id, name, period_start, cut_off, status, created_by_name, counts, totals}`

- `status`: `OPEN`, `FINALIZING` or `CLOSED`.
- `counts`: `{BUILT, ATTORNEY_REVIEW, READY, HELD, FINALIZED}`, whole numbers.
- `totals`: `{fees, expenses, adjustments, total}`, sums over the pre-bills you can see.

### RunDetail
RunSummary plus:

- `unreleased_time`: `[{timekeeper_id, timekeeper_name, date, minutes}]`, draft time on or before the cut-off,
  one item per timekeeper and day, so the run can warn about time that is not yet released.
- `prebills`: `[PrebillSummary]`, ordered by matter number.

### PrebillSummary
`{prebill_id, matter_id, matter_number, matter_title, client_name, reviewer_id, reviewer_name, state,
fees_total, expenses_total, adjustments_total, total, flag_count, warnings, cap, split, trust_available}`

- `warnings`: `[{code, message}]`, for example `FEE_CAP_90`.
- `cap`: `{cap, percent, over_amount}` when the matter has a fee cap, otherwise `null`.
- `split`: `[{client_id, client_name, percent}]`, the payers, primary first. A matter without split payers
  shows its client at `"100.00"`.
- `trust_available`: the matter's available trust balance, `"0.00"` when there is none.

### LineJSON
`{line_id, source, line_date, timekeeper_name, description, edited_description, task_code, activity_code,
expense_code, quantity, rate, amount, included, writedown_amount, writedown_reason, writedown_note, flags}`

- `source`: `TIME`, `EXPENSE`, `FLAT_FEE`, `HYBRID_FEE` or `ADJUSTMENT`.
- `quantity` has two decimals (hours for time); `rate` has four, or is `null` for fees.
- `flags`: `[{rule_id, severity, message, field, suggestion}]`, the client guideline flags on the line.

## Errors

| Code | Status | When |
| --- | --- | --- |
| `RUN_NOT_FOUND` | 404 | No such run in the firm |
| `PREBILL_NOT_FOUND` | 404 | No such pre-bill in the firm |
| `LINE_NOT_FOUND` | 404 | The line is not on that pre-bill |
| `PERMISSION_DENIED` | 403 | Missing permission, not the reviewer, or screened by an ethical wall |
| `WRONG_STATE` | 400 | The pre-bill is `FINALIZED`, or its run is not open, or the run is already closed |
| `WRITEDOWN_REASON_REQUIRED` | 400 | A write-down came without a reason |
| `INVALID_WRITEDOWN_REASON` | 400 | The reason is not one of the codes above |
| `INVALID_WRITEDOWN` | 400 | Bad amount, more than the line, line not on the bill, `OTHER` without a note |
| `INVALID_CHANGE` | 400 | The line cannot be included (it carries no charge) |
| `INVALID_STATE` | 400 | The state is not one of `BUILT`, `ATTORNEY_REVIEW`, `READY`, `HELD` |
| `INVALID_RANGE` | 400 | `period_start` is after `cut_off` |
| `RUN_NOT_CLOSABLE` | 400 | A pre-bill is still `BUILT`, `ATTORNEY_REVIEW` or `READY` |

## Finalize

Finalizing pre-bills into invoices is `POST /api/billing/runs/{run_id}/finalize`, documented with that route.
