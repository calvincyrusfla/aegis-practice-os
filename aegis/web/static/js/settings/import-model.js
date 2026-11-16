// Pure helpers for Settings → Import from Timeslips (no DOM). Tested in tests/js/import-model.test.mjs.

import { formatHours, formatMoney } from '../format.js';

/** The nine files of a Timeslips export, in the order they are listed and sorted. */
export const FILE_NAMES = [
  'clients.csv',
  'matters.csv',
  'timekeepers.csv',
  'activities.csv',
  'slips.csv',
  'invoices.csv',
  'payments.csv',
  'trust.csv',
  'balances.csv',
];

/** The tie-out figures per matter, in report order. Hours carry whole minutes. */
export const FIGURES = [
  { key: 'unbilled_time', label: 'Unbilled time value', kind: 'money' },
  { key: 'unbilled_expenses', label: 'Unbilled expense value', kind: 'money' },
  { key: 'ar_balance', label: 'A/R balance', kind: 'money' },
  { key: 'trust_balance', label: 'Trust balance', kind: 'money' },
  { key: 'hours', label: 'Total hours', kind: 'hours' },
  { key: 'billed_fees', label: 'Total billed fees', kind: 'money' },
];

/** Any value as display text; null and undefined become '' so "null" is never shown. */
export function text(value) {
  if (value === null || value === undefined) return '';
  return String(value);
}

/**
 * Severity in lower case: 'error', 'warning' or 'info'. The importer sends lower case
 * ('error', 'warning'); upper case or mixed case is accepted too.
 */
export function severityOf(issueOrSeverity) {
  const raw =
    issueOrSeverity !== null && typeof issueOrSeverity === 'object' ? issueOrSeverity.severity : issueOrSeverity;
  const value = text(raw).trim().toLowerCase();
  if (value === 'error' || value === 'warning') return value;
  return 'info';
}

export function isError(issue) {
  return severityOf(issue) === 'error';
}

/** 'error' -> 'Error'. */
export function severityLabel(issue) {
  const value = severityOf(issue);
  return value[0].toUpperCase() + value.slice(1);
}

const SEVERITY_RANK = { error: 0, warning: 1, info: 2 };

function fileRank(name) {
  const index = FILE_NAMES.indexOf(text(name).toLowerCase());
  return index === -1 ? FILE_NAMES.length : index;
}

function rowNumber(row) {
  const n = Number(row);
  return Number.isFinite(n) ? n : 0;
}

/** Errors first, then warnings; within a severity by file (export order), row and column. */
export function sortIssues(issues) {
  return [...(issues ?? [])].sort(
    (a, b) =>
      SEVERITY_RANK[severityOf(a)] - SEVERITY_RANK[severityOf(b)] ||
      fileRank(a.file) - fileRank(b.file) ||
      text(a.file).localeCompare(text(b.file)) ||
      rowNumber(a.row) - rowNumber(b.row) ||
      text(a.column).localeCompare(text(b.column)),
  );
}

/** {errors, warnings} counted case-insensitively. */
export function countIssues(issues) {
  let errors = 0;
  let warnings = 0;
  for (const issue of issues ?? []) {
    const value = severityOf(issue);
    if (value === 'error') errors += 1;
    else if (value === 'warning') warnings += 1;
  }
  return { errors, warnings };
}

/** Row cell for the issues table: '' for a file-level issue (row 0 or missing). */
export function rowLabel(row) {
  const n = Number(row);
  return Number.isInteger(n) && n > 0 ? String(n) : '';
}

function plural(n, word) {
  return n + ' ' + word + (n === 1 ? '' : 's');
}

/** '2 errors, 1 warning' or 'No issues'. */
export function issueSummary(issues) {
  const { errors, warnings } = countIssues(issues);
  if (errors === 0 && warnings === 0) return 'No issues';
  return plural(errors, 'error') + ', ' + plural(warnings, 'warning');
}

// ---- Dates ----

function parseIso(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text(iso).trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return { year, month, day };
}

function iso(year, month, day) {
  return String(year).padStart(4, '0') + '-' + String(month).padStart(2, '0') + '-' + String(day).padStart(2, '0');
}

/** The last day of the month before the given date: '2026-11-16' -> '2026-10-31'. */
export function lastDayOfPreviousMonth(today) {
  const parts = parseIso(today);
  if (!parts) throw new TypeError('lastDayOfPreviousMonth expects an ISO date, not ' + JSON.stringify(today));
  const last = new Date(Date.UTC(parts.year, parts.month - 1, 0));
  return iso(last.getUTCFullYear(), last.getUTCMonth() + 1, last.getUTCDate());
}

/** True for a real date that is the last day of its month. */
export function isMonthEnd(value) {
  const parts = parseIso(value);
  if (!parts) return false;
  const last = new Date(Date.UTC(parts.year, parts.month, 0)).getUTCDate();
  return parts.day === last;
}

/**
 * The cutover to offer after an upload: the control-totals date of the export (balances_as_of
 * from the API) when it is a real date, else the last day of the month before today; '' when
 * neither is known.
 */
export function defaultCutover(balancesAsOf, today) {
  if (parseIso(balancesAsOf)) return text(balancesAsOf).trim();
  try {
    return lastDayOfPreviousMonth(today);
  } catch {
    return '';
  }
}

/** A message for a cutover the dry run would refuse, or '' when it is fine. */
export function cutoverProblem(value) {
  if (!text(value).trim()) return 'Choose the cutover date.';
  if (!parseIso(value)) return 'The cutover date is not a real date.';
  if (!isMonthEnd(value)) return 'The cutover date must be the last day of a month.';
  return '';
}

// ---- Upload ----

/**
 * Decide the multipart fields for the chosen files (anything with a name). Returns
 * {fields: [{field, file}], problem}: one .zip goes in field "archive"; CSV files go in a field
 * named by the file (lower case). problem is '' or a message, and fields is empty when it is set.
 */
export function uploadFields(files) {
  const list = [...(files ?? [])].filter(Boolean);
  if (list.length === 0) return { fields: [], problem: 'Choose the nine CSV files or one .zip file.' };
  const names = list.map((file) => text(file.name).trim().toLowerCase().split(/[\\/]/).pop());
  const zips = names.filter((name) => name.endsWith('.zip'));
  if (zips.length > 0) {
    if (list.length > 1) return { fields: [], problem: 'Choose one .zip file on its own, or the CSV files without a .zip.' };
    return { fields: [{ field: 'archive', file: list[0] }], problem: '' };
  }
  const other = names.filter((name) => !name.endsWith('.csv'));
  if (other.length > 0) {
    return { fields: [], problem: 'Only .csv and .zip files can be imported: ' + other.join(', ') + '.' };
  }
  const unknown = names.filter((name) => !FILE_NAMES.includes(name));
  if (unknown.length > 0) {
    return {
      fields: [],
      problem: 'These files are not part of a Timeslips export: ' + unknown.join(', ') + '. Expected ' + FILE_NAMES.join(', ') + '.',
    };
  }
  const seen = new Set();
  for (const name of names) {
    if (seen.has(name)) return { fields: [], problem: name + ' was chosen twice.' };
    seen.add(name);
  }
  return { fields: list.map((file, i) => ({ field: names[i], file })), problem: '' };
}

/** The export files not among the given names (case-insensitive), in export order. */
export function missingFiles(names) {
  const have = new Set([...(names ?? [])].map((name) => text(name).toLowerCase()));
  return FILE_NAMES.filter((name) => !have.has(name));
}

/** Uploaded files in export order, unknown names last. */
export function sortFiles(files) {
  return [...(files ?? [])].sort((a, b) => fileRank(a.name) - fileRank(b.name) || text(a.name).localeCompare(text(b.name)));
}

// ---- Tie-out ----

/** True when a figure value (decimal string or number) is zero; blank counts as zero. */
export function isZero(value) {
  if (value === null || value === undefined || value === '') return true;
  if (typeof value === 'number') return value === 0;
  const match = /^[+-]?(\d*)(?:\.(\d*))?$/.exec(String(value).trim());
  if (!match) return false;
  return /^0*$/.test(match[1]) && /^0*$/.test(match[2] ?? '');
}

/** Format one figure value: money as '$1,234.50', hours (whole minutes) as '1.50'; blank as ''. */
export function formatFigure(value, kind) {
  if (value === null || value === undefined || value === '') return '';
  try {
    if (kind === 'hours') {
      const n = typeof value === 'number' ? value : Number(String(value).trim());
      if (Number.isInteger(n)) return formatHours(n);
      return text(value);
    }
    return formatMoney(String(value));
  } catch {
    return text(value);
  }
}

/** The figures object of a tie-out row (rows carry `figures`; a bare totals object is accepted too). */
export function figuresOf(row) {
  if (!row || typeof row !== 'object') return {};
  if (row.figures && typeof row.figures === 'object') return row.figures;
  return row;
}

/** One figure of a row with blanks filled: {timeslips, aegis, difference, differs}. */
export function figureOf(row, key) {
  const figure = figuresOf(row)[key] ?? {};
  const difference = figure.difference ?? null;
  return {
    timeslips: figure.timeslips ?? null,
    aegis: figure.aegis ?? null,
    difference,
    differs: !isZero(difference),
  };
}

/** True when any figure of the row differs or Aegis has no such matter. */
export function rowDiffers(row) {
  if (row && row.found === false) return true;
  return FIGURES.some((figure) => figureOf(row, figure.key).differs);
}

/** Number of matter figures and count rows that differ. */
export function differingCount(tieout) {
  if (!tieout) return 0;
  let n = 0;
  for (const row of tieout.rows ?? []) {
    for (const figure of FIGURES) if (figureOf(row, figure.key).differs) n += 1;
  }
  for (const count of tieout.counts ?? []) if (!isZero(count.difference)) n += 1;
  return n;
}

/** The banner for a tie-out: {ok, title, detail}. */
export function tieoutBanner(tieout) {
  if (!tieout) return { ok: false, title: 'Does not tie out', detail: 'The dry run did not produce a tie-out report.' };
  if (tieout.accepted === true) {
    return { ok: true, title: 'Ties out to the cent', detail: 'Every matter figure and every file count matches Timeslips.' };
  }
  const n = differingCount(tieout);
  return {
    ok: false,
    title: n > 0 ? 'Does not tie out: ' + plural(n, 'difference') : 'Does not tie out',
    detail: n > 0 ? n + (n === 1 ? ' figure differs' : ' figures differ') + ' from Timeslips.' : 'The tie-out was not accepted.',
  };
}

/** Matter label for the per-matter table: 'Aegis number (nickname)', or just the one that is set. */
export function matterLabel(row) {
  const number = text(row?.matter_number).trim();
  const nickname = text(row?.matter).trim();
  if (number && nickname) return number + ' (' + nickname + ')';
  return number || nickname;
}

// ---- Steps ----

/**
 * Whether the commit button is enabled, and why not: {enabled, reason}. Commit needs an import,
 * a dry run that tied out, and no errors in either the upload or the dry run.
 */
export function commitState({ importId, status, tieout, issues, dryRunIssues } = {}) {
  if (!importId) return { enabled: false, reason: 'Upload the export first.' };
  if (status === 'COMMITTED') return { enabled: false, reason: 'This import has been committed.' };
  const errors = countIssues(issues).errors + countIssues(dryRunIssues).errors;
  if (errors > 0) return { enabled: false, reason: 'Fix the errors and upload the files again.' };
  if (!tieout || status !== 'DRY_RUN_OK') return { enabled: false, reason: 'Run a dry run first.' };
  if (tieout.accepted !== true) return { enabled: false, reason: 'The dry run does not tie out.' };
  return { enabled: true, reason: '' };
}

/** The id of an import as the API sends it (import_id or id); '' when there is none. */
export function importIdOf(data) {
  if (!data || typeof data !== 'object') return '';
  return text(data.import_id ?? data.id);
}

/** Export link of the tie-out report: ext is 'csv' or 'pdf'. */
export function tieoutHref(importId, ext) {
  return '/api/migration/imports/' + encodeURIComponent(text(importId)) + '/tieout.' + ext;
}

/** URL of the demo sample archive. */
export function sampleHref(withErrors) {
  return '/api/migration/sample.zip' + (withErrors ? '?with_errors=true' : '');
}

/** Human text for an import status. */
export function statusLabel(status) {
  switch (status) {
    case 'STAGED':
      return 'Uploaded';
    case 'DRY_RUN_OK':
      return 'Dry run ties out';
    case 'DRY_RUN_FAILED':
      return 'Dry run does not tie out';
    case 'COMMITTED':
      return 'Committed';
    case 'FAILED':
      return 'Failed';
    default:
      return text(status);
  }
}
