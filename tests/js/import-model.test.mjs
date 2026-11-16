import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  FILE_NAMES,
  FIGURES,
  commitState,
  countIssues,
  cutoverProblem,
  defaultCutover,
  differingCount,
  figureOf,
  formatFigure,
  importIdOf,
  isError,
  isMonthEnd,
  isZero,
  issueSummary,
  lastDayOfPreviousMonth,
  matterLabel,
  missingFiles,
  rowDiffers,
  rowLabel,
  sampleHref,
  severityLabel,
  severityOf,
  sortFiles,
  sortIssues,
  statusLabel,
  text,
  tieoutBanner,
  tieoutHref,
  uploadFields,
} from '../../aegis/web/static/js/settings/import-model.js';

test('text never yields "null" or "undefined"', () => {
  assert.equal(text(null), '');
  assert.equal(text(undefined), '');
  assert.equal(text(0), '0');
  assert.equal(text('x'), 'x');
});

test('severity is case-insensitive', () => {
  assert.equal(severityOf({ severity: 'error' }), 'error');
  assert.equal(severityOf({ severity: 'ERROR' }), 'error');
  assert.equal(severityOf({ severity: 'Warning' }), 'warning');
  assert.equal(severityOf('warning'), 'warning');
  assert.equal(severityOf({ severity: null }), 'info');
  assert.equal(severityOf(null), 'info');
  assert.equal(isError({ severity: 'error' }), true);
  assert.equal(isError({ severity: 'ERROR' }), true);
  assert.equal(isError({ severity: 'warning' }), false);
  assert.equal(severityLabel({ severity: 'error' }), 'Error');
  assert.equal(severityLabel({ severity: 'WARNING' }), 'Warning');
});

test('sortIssues puts errors first, then file order, row and column', () => {
  const issues = [
    { file: 'slips.csv', row: 4, column: 'b', severity: 'warning' },
    { file: 'slips.csv', row: 9, column: 'a', severity: 'error' },
    { file: 'clients.csv', row: 12, column: 'a', severity: 'warning' },
    { file: 'clients.csv', row: 3, column: 'z', severity: 'ERROR' },
    { file: 'clients.csv', row: 3, column: 'a', severity: 'error' },
  ];
  const sorted = sortIssues(issues);
  assert.deepEqual(
    sorted.map((i) => [i.file, i.row, i.column]),
    [
      ['clients.csv', 3, 'a'],
      ['clients.csv', 3, 'z'],
      ['slips.csv', 9, 'a'],
      ['clients.csv', 12, 'a'],
      ['slips.csv', 4, 'b'],
    ],
  );
  assert.equal(issues[0].row, 4, 'input is not mutated');
  assert.deepEqual(sortIssues(null), []);
});

test('countIssues and issueSummary count lower-case severities', () => {
  const issues = [{ severity: 'error' }, { severity: 'error' }, { severity: 'warning' }, { severity: 'WARNING' }];
  assert.deepEqual(countIssues(issues), { errors: 2, warnings: 2 });
  assert.deepEqual(countIssues(undefined), { errors: 0, warnings: 0 });
  assert.equal(issueSummary(issues), '2 errors, 2 warnings');
  assert.equal(issueSummary([{ severity: 'error' }]), '1 error, 0 warnings');
  assert.equal(issueSummary([]), 'No issues');
});

test('rowLabel blanks file-level issues', () => {
  assert.equal(rowLabel(7), '7');
  assert.equal(rowLabel(0), '');
  assert.equal(rowLabel(null), '');
});

test('cutover defaults to the last day of last month', () => {
  assert.equal(lastDayOfPreviousMonth('2026-11-16'), '2026-10-31');
  assert.equal(lastDayOfPreviousMonth('2027-01-01'), '2026-12-31');
  assert.equal(lastDayOfPreviousMonth('2028-03-31'), '2028-02-29');
  assert.throws(() => lastDayOfPreviousMonth('nope'), TypeError);
});

test('defaultCutover takes the control-totals date of the export', () => {
  assert.equal(defaultCutover('2026-09-30', '2026-11-16'), '2026-09-30');
  assert.equal(defaultCutover(' 2026-09-30 ', '2026-11-16'), '2026-09-30');
  assert.equal(defaultCutover(null, '2026-11-16'), '2026-10-31');
  assert.equal(defaultCutover(undefined, '2026-11-16'), '2026-10-31');
  assert.equal(defaultCutover('', '2026-11-16'), '2026-10-31');
  assert.equal(defaultCutover('2026-02-30', '2026-11-16'), '2026-10-31');
  assert.equal(defaultCutover(null, 'nope'), '');
});

test('month-end checks', () => {
  assert.equal(isMonthEnd('2026-10-31'), true);
  assert.equal(isMonthEnd('2026-02-28'), true);
  assert.equal(isMonthEnd('2026-10-30'), false);
  assert.equal(isMonthEnd('2026-02-30'), false);
  assert.equal(cutoverProblem('2026-10-31'), '');
  assert.match(cutoverProblem(''), /Choose/);
  assert.match(cutoverProblem('2026-10-15'), /last day/);
});

test('uploadFields maps CSV files by name and a zip to archive', () => {
  const csvs = FILE_NAMES.map((name) => ({ name: name.toUpperCase() }));
  const result = uploadFields(csvs);
  assert.equal(result.problem, '');
  assert.deepEqual(result.fields.map((f) => f.field), FILE_NAMES);
  assert.equal(result.fields[0].file, csvs[0]);

  const zip = { name: 'export.ZIP' };
  assert.deepEqual(uploadFields([zip]), { fields: [{ field: 'archive', file: zip }], problem: '' });
  assert.match(uploadFields([zip, { name: 'clients.csv' }]).problem, /one \.zip/);
  assert.match(uploadFields([{ name: 'notes.txt' }]).problem, /notes\.txt/);
  assert.match(uploadFields([{ name: 'other.csv' }]).problem, /other\.csv/);
  assert.match(uploadFields([{ name: 'clients.csv' }, { name: 'Clients.csv' }]).problem, /twice/);
  assert.match(uploadFields([]).problem, /Choose/);
});

test('missingFiles and sortFiles follow the export order', () => {
  assert.deepEqual(missingFiles(FILE_NAMES.slice(1)), ['clients.csv']);
  assert.deepEqual(missingFiles(FILE_NAMES), []);
  assert.deepEqual(
    sortFiles([{ name: 'trust.csv' }, { name: 'x.csv' }, { name: 'clients.csv' }]).map((f) => f.name),
    ['clients.csv', 'trust.csv', 'x.csv'],
  );
});

test('isZero and formatFigure', () => {
  assert.equal(isZero('0.00'), true);
  assert.equal(isZero('-0'), true);
  assert.equal(isZero(0), true);
  assert.equal(isZero(null), true);
  assert.equal(isZero('0.01'), false);
  assert.equal(isZero(-3), false);
  assert.equal(formatFigure('1234.5', 'money'), '$1,234.50');
  assert.equal(formatFigure('-12.00', 'money'), '-$12.00');
  assert.equal(formatFigure(90, 'hours'), '1.50');
  assert.equal(formatFigure('100', 'hours'), '1.67');
  assert.equal(formatFigure(null, 'money'), '');
  assert.equal(formatFigure(undefined, 'hours'), '');
});

const okRow = {
  matter: 'SMITH',
  matter_number: '2026-0001-001',
  found: true,
  figures: Object.fromEntries(
    FIGURES.map((f) => [f.key, f.kind === 'hours' ? { timeslips: 60, aegis: 60, difference: 0 } : { timeslips: '10.00', aegis: '10.00', difference: '0.00' }]),
  ),
};
const badRow = {
  ...okRow,
  matter: 'JONES',
  figures: { ...okRow.figures, ar_balance: { timeslips: '100.00', aegis: '90.00', difference: '-10.00' } },
};

test('figureOf, rowDiffers and differingCount', () => {
  assert.deepEqual(figureOf(badRow, 'ar_balance'), { timeslips: '100.00', aegis: '90.00', difference: '-10.00', differs: true });
  assert.equal(figureOf(okRow, 'hours').differs, false);
  assert.deepEqual(figureOf({}, 'hours'), { timeslips: null, aegis: null, difference: null, differs: false });
  assert.equal(rowDiffers(okRow), false);
  assert.equal(rowDiffers(badRow), true);
  assert.equal(rowDiffers({ ...okRow, found: false }), true);
  const tieout = { accepted: false, rows: [okRow, badRow], counts: [{ file: 'clients', difference: 0 }, { file: 'matters', difference: 1 }] };
  assert.equal(differingCount(tieout), 2);
  assert.equal(differingCount(null), 0);
});

test('tieoutBanner', () => {
  assert.deepEqual(tieoutBanner({ accepted: true, rows: [okRow], counts: [] }).title, 'Ties out to the cent');
  assert.equal(tieoutBanner({ accepted: true }).ok, true);
  const bad = tieoutBanner({ accepted: false, rows: [badRow], counts: [] });
  assert.equal(bad.ok, false);
  assert.equal(bad.title, 'Does not tie out: 1 difference');
  assert.match(bad.detail, /1 figure differs/);
  const worse = tieoutBanner({ accepted: false, rows: [badRow, badRow], counts: [{ file: 'slips', difference: 2 }] });
  assert.equal(worse.title, 'Does not tie out: 3 differences');
  assert.equal(tieoutBanner({ accepted: false, rows: [okRow], counts: [] }).title, 'Does not tie out');
  assert.equal(tieoutBanner(null).ok, false);
});

test('matterLabel never shows null', () => {
  assert.equal(matterLabel(okRow), '2026-0001-001 (SMITH)');
  assert.equal(matterLabel({ matter: 'X', matter_number: null }), 'X');
  assert.equal(matterLabel(null), '');
});

test('commitState needs a tied-out dry run and no errors (any case)', () => {
  const tied = { accepted: true };
  const base = { importId: 'i1', status: 'DRY_RUN_OK', tieout: tied, issues: [], dryRunIssues: [] };
  assert.deepEqual(commitState(base), { enabled: true, reason: '' });
  assert.equal(commitState({ ...base, issues: [{ severity: 'warning' }] }).enabled, true);
  assert.equal(commitState({ ...base, issues: [{ severity: 'error' }] }).enabled, false);
  assert.equal(commitState({ ...base, dryRunIssues: [{ severity: 'ERROR' }] }).enabled, false);
  assert.equal(commitState({ ...base, tieout: { accepted: false }, status: 'DRY_RUN_FAILED' }).enabled, false);
  assert.equal(commitState({ ...base, status: 'STAGED', tieout: null }).enabled, false);
  assert.equal(commitState({ ...base, importId: '' }).enabled, false);
  assert.equal(commitState({ ...base, status: 'COMMITTED' }).enabled, false);
  assert.equal(commitState().enabled, false);
});

test('the settings view and the import panel load', async () => {
  const panel = await import('../../aegis/web/static/js/settings/import-panel.js');
  assert.equal(typeof panel.renderImportPanel, 'function');
  const view = await import('../../aegis/web/static/js/views/settings.js');
  assert.equal(typeof view.render, 'function');
  assert.equal(typeof view.unmount, 'function');
});

test('ids, links and labels', () => {
  assert.equal(importIdOf({ import_id: 'a' }), 'a');
  assert.equal(importIdOf({ id: 'b' }), 'b');
  assert.equal(importIdOf(null), '');
  assert.equal(tieoutHref('a b', 'csv'), '/api/migration/imports/a%20b/tieout.csv');
  assert.equal(tieoutHref('x', 'pdf'), '/api/migration/imports/x/tieout.pdf');
  assert.equal(sampleHref(false), '/api/migration/sample.zip');
  assert.equal(sampleHref(true), '/api/migration/sample.zip?with_errors=true');
  assert.equal(statusLabel('DRY_RUN_OK'), 'Dry run ties out');
  assert.equal(statusLabel(null), '');
});
