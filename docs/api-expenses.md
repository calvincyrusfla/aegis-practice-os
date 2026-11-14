# Expenses API

Routes under `/api/expenses` (`aegis/web/routers/expenses.py`), backed by
`aegis.billing.expenses.ExpenseService`. Every route needs a signed-in user. JSON only; money is a string
with two decimals, unit costs a string with four, dates are `YYYY-MM-DD`. Errors come back as
`{"code": "...", "message": "..."}`.

An expense is recorded as `DRAFT`. Drafts can be edited and deleted. Releasing moves `DRAFT` to `RELEASED`;
released and billed expenses cannot be changed or deleted through this API (`EXPENSE_NOT_DRAFT`).
The amount is always computed by the server: `quantity x unit_cost`, rounded to cents half up
(`aegis.core.money.line_amount`). For example 3 x 0.15 = 0.45 and 412 x 0.15 = 61.80.

## Permissions

| Action | Needs |
| --- | --- |
| Record, edit, delete or release your own draft | `record_time` |
| Edit, delete or release someone else's draft | `edit_others_time` |
| See other people's expenses (`mine=false`) | `view_all_time` or `edit_others_time` |

The matter must also be visible to the user: an ethical wall that screens the user from the matter refuses
the request with `PERMISSION_DENIED`, and walled matters never appear in lists.

## ExpenseJSON

| Field | Type | Notes |
| --- | --- | --- |
| `expense_id` | string (UUID) | |
| `matter_id` | string (UUID) | |
| `matter_number` | string | |
| `matter_title` | string | |
| `client_name` | string | The client's display name, or its legal name |
| `expense_date` | string (date) | |
| `description` | string | |
| `quantity` | string | Two decimals, e.g. `"412.00"` |
| `unit_cost` | string or null | Four decimals, e.g. `"0.1500"` |
| `amount` | string | Two decimals, quantity x unit cost |
| `expense_code` | string or null | UTBMS expense code, see `GET /codes` |
| `expense_code_label` | string or null | Label of the code, e.g. `"Copying"` |
| `kind` | string | `HARD` (paid out) or `SOFT` (in-house cost) |
| `is_billable` | boolean | |
| `status` | string | `DRAFT`, `RELEASED` or `BILLED` |
| `receipt_ref` | string or null | |
| `incurred_by_name` | string or null | Full name of the person who incurred it |

## Routes

### `GET /api/expenses/?matter_id=&from=&to=&mine=true`

Lists expenses ordered by date. All query parameters are optional: `matter_id` (UUID), `from` and `to`
(dates, inclusive), `mine` (default `true`: only the user's own expenses). `to` before `from` gives
`INVALID_RANGE`.

Response: `{"expenses": [ExpenseJSON, ...]}`

### `POST /api/expenses/`

Records a draft expense incurred by the user.

```json
{
  "matter_id": "UUID",
  "expense_date": "2027-03-04",
  "description": "Copies of exhibits",
  "quantity": "412",
  "unit_cost": "0.15",
  "expense_code": "E101",
  "kind": "HARD",
  "is_billable": true,
  "receipt_ref": null
}
```

`is_billable` (default `true`) and `receipt_ref` (default `null`) are optional; `expense_code` may be `null`.
Response: the new ExpenseJSON.

### `PATCH /api/expenses/{expense_id}`

Changes a draft. Send only the fields to change, from: `matter_id`, `expense_date`, `description`,
`quantity`, `unit_cost`, `expense_code`, `kind`, `is_billable`, `receipt_ref`. The amount is computed again.
Response: the updated ExpenseJSON.

### `DELETE /api/expenses/{expense_id}`

Deletes a draft. Response: `204 No Content`.

### `POST /api/expenses/release`

```json
{"expense_ids": ["UUID", "UUID"]}
```

Releases the drafts listed. All or nothing: if any expense is refused (not found, not a draft, not allowed,
or dated in a locked period) nothing is released. Response: `{"released": [ExpenseJSON, ...]}`

### `GET /api/expenses/codes`

The UTBMS expense codes, in display order (the same list as `aegis.billing.expenses.EXPENSE_CODES`).

Response: `{"codes": [{"code": "E101", "label": "Copying"}, ...]}`

| Code | Label |
| --- | --- |
| E101 | Copying |
| E102 | Outside printing |
| E105 | Telephone |
| E106 | Online research |
| E107 | Delivery services/messengers |
| E108 | Postage |
| E109 | Local travel |
| E110 | Out-of-town travel |
| E112 | Court fees |
| E113 | Subpoena fees |
| E115 | Deposition transcripts |
| E116 | Trial transcripts |
| E119 | Experts |
| E124 | Other |

## Error codes

| Code | HTTP | When |
| --- | --- | --- |
| `EXPENSE_NOT_FOUND` | 404 | No such expense in the user's firm |
| `NOT_FOUND` | 404 | The matter does not exist |
| `EXPENSE_NOT_DRAFT` | 400 | Editing, deleting or releasing an expense that is released or billed |
| `PERIOD_LOCKED` | 400 | The expense is dated in a locked accounting period |
| `PERMISSION_DENIED` | 403 | Missing permission, someone else's expense, or an ethical wall |
| `INVALID_QUANTITY` | 400 | Quantity missing, not a number, negative or too large |
| `INVALID_UNIT_COST` | 400 | Unit cost missing, not a number, negative or too large |
| `INVALID_EXPENSE_CODE` | 400 | Not one of the codes from `GET /codes` |
| `INVALID_KIND` | 400 | Kind is not `HARD` or `SOFT` |
| `INVALID_FIELD` | 400 | Empty description, unknown or empty field in a PATCH |
| `INVALID_RANGE` | 400 | `to` is before `from` |
