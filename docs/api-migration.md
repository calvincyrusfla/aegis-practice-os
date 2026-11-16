# Migration API

JSON API for the Timeslips import (Settings → Import from Timeslips), under `/api/migration`.
It is a thin layer over `aegis.migration.service.TimeslipsImportService`; the import itself
(file layouts, cutover rules, tie-out report) is specified in [migration.md](migration.md).
Implementation: `aegis/web/routers/migration.py`.

Every endpoint needs a signed-in user (`401 NOT_SIGNED_IN` otherwise) who holds the
`manage_firm_settings` permission (`403 PERMISSION_DENIED` otherwise). Errors are
`{"code", "message"}` JSON: refusals from the service (`AegisError`) are `400`, a missing import
is `404 NOT_FOUND`.

In the **demo edition** the dry run writes into a temporary sandbox firm that is rolled back, so
the demo data and its month locks are never touched, and commit is refused with
`400 DEMO_DRY_RUN_ONLY`.

## Common shapes

**Issue**: `{file, row, column, severity, code, message}`. `severity` is `"error"` or
`"warning"`; `row` is the file row (the header is row 1), `0` for a whole-file problem or `null`
for an import-wide one. Parser issues have code `FILE_ERROR` or `FILE_WARNING`; the cutover,
locked-month and write checks use the codes of migration.md (`DATED_AFTER_CUTOVER`,
`CUTOVER_NOT_MONTH_END`, `AS_OF_MISMATCH`, `PERIOD_ALREADY_LOCKED`, `BANK_ACCOUNT_INVALID`, …).

**Tie-out**:

```json
{
  "cutover": "2026-09-30",
  "accepted": true,
  "differing": 0,
  "rows": [
    {
      "matter": "ACME-001",
      "matter_number": "2026-0001-001",
      "found": true,
      "figures": {
        "unbilled_time": {"timeslips": "1250.00", "aegis": "1250.00", "difference": "0.00"},
        "unbilled_expenses": {"timeslips": "0.00", "aegis": "0.00", "difference": "0.00"},
        "ar_balance": {"timeslips": "800.00", "aegis": "800.00", "difference": "0.00"},
        "trust_balance": {"timeslips": "0.00", "aegis": "0.00", "difference": "0.00"},
        "hours": {"timeslips": 750, "aegis": 750, "difference": 0},
        "billed_fees": {"timeslips": "9100.00", "aegis": "9100.00", "difference": "0.00"}
      }
    }
  ],
  "totals": {"matter": "Firm total", "matter_number": null, "found": true, "figures": {"...": "..."}},
  "counts": [{"file": "clients", "in_file": 12, "imported": 12, "difference": 0, "detail": ""}]
}
```

Money is a string to the cent; `hours` is in whole minutes (an integer). `difference` is Aegis
minus Timeslips. `found` is false when Aegis has no matter for the Timeslips nickname.

**Import**: `{import_id, status, cutover, balances_as_of, issues, error_count, warning_count,
tieout}`. `status` is `STAGED`, `DRY_RUN_OK`, `DRY_RUN_FAILED`, `COMMITTED` or `FAILED`; `tieout`
is a tie-out or `null` before the first dry run (or when the last run stopped before writing).
`balances_as_of` is the as-of date of the control totals in `balances.csv` (`"2026-09-30"`) when
all its rows share one date, else `null` (no balances file, no valid rows, or rows with different
dates).

## Endpoints

### POST /api/migration/imports

Upload the export. A `multipart/form-data` body with either the CSV files, each in a field named
by its file (`clients.csv`, `matters.csv`, `timekeepers.csv`, `activities.csv`, `slips.csv`,
`invoices.csv`, `payments.csv`, `trust.csv`, `balances.csv`), or one field `archive` with a
`.zip` holding them (folders inside the zip are ignored, other files are skipped). The upload
may be at most 50 MB (`413 UPLOAD_TOO_LARGE`).

Creates a `STAGED` import, replacing the firm's unfinished one (cutover rule 8). Missing files
and bad rows are reported as issues, not refused.

Response: the import plus `files: [{name, rows, sha256, size_bytes}]` (rows = data rows after
the header), `counts: {file name: rows}` and `dry_run_issues: []`.

Refusals: `400 UPLOAD_NOT_MULTIPART`, `NO_FILES`, `UNKNOWN_FILE` (a CSV that is not one of the
nine), `DUPLICATE_FILE`, `UPLOAD_MIXED` (a zip and CSV files together, or two zips),
`ARCHIVE_INVALID`, `ARCHIVE_EMPTY` (the zip holds none of the nine files);
`IMPORT_ALREADY_COMMITTED` (the firm already has a committed import);
`OPERATING_ACCOUNT_REQUIRED`.

### GET /api/migration/imports/current

The firm's unfinished import, else its latest one, as for the upload response; `null` when the
firm has none. For an import past `STAGED`, `issues` holds the upload (parser) issues only and
`dry_run_issues` all issues of the last dry run or commit; `cutover` is the last cutover used.

### GET /api/migration/imports/{import_id}

The same for one import (`404 NOT_FOUND` when the firm has no such import).

### POST /api/migration/imports/{import_id}/dry-run

Body: `{"cutover": "2026-09-30", "operating_bank_account_id": null, "trust_bank_account_id": null}`.
The bank accounts are optional: by default the firm's only active `OPERATING` and `TRUST`
accounts are used (ignored in the demo edition, where the sandbox firm has its own).

Validates, writes the import inside a savepoint, builds the tie-out report and rolls back.
Response: the import with `status` `DRY_RUN_OK` (no errors and the tie-out is accepted) or
`DRY_RUN_FAILED`, its `issues` and `tieout`. A cutover that is not a month end is reported as
the issue `CUTOVER_NOT_MONTH_END`. Refused with `400 IMPORT_ALREADY_COMMITTED` for a committed
import.

### POST /api/migration/imports/{import_id}/commit

No body (`{}` is accepted). Writes the import for real with the cutover and accounts of the last
dry run and keeps it only when there are no errors and the tie-out is accepted; the months up to
the cutover are locked. Response: the import with `status` `COMMITTED` or `FAILED` (nothing kept),
`tieout` and `issues`.

Refusals: `400 DEMO_DRY_RUN_ONLY` (demo edition), `DRY_RUN_REQUIRED` (no dry run that tied out
yet), `IMPORT_ALREADY_COMMITTED`.

### GET /api/migration/imports/{import_id}/tieout.csv and /tieout.pdf

The tie-out report of the last dry run or commit as a download
(`timeslips-tieout-<cutover>.csv` / `.pdf`), in the standard report export format: one row per
matter and a totals row, three columns (Timeslips, Aegis, Difference) per measure, and the
acceptance and count lines as notes. `404 TIEOUT_NOT_FOUND` before the first dry run that wrote
a report.

### GET /api/migration/sample.zip

Demo edition only (`404 NOT_FOUND` otherwise). The nine synthetic Marlow & Pierce export files
(`aegis.migration.samples`) as a zip, cutover 30 Sep 2026. `?with_errors=true` returns the version
with the mistakes listed in `SAMPLE_ERRORS` (an unknown matter, a bad date, a value mismatch and
a duplicate client).
