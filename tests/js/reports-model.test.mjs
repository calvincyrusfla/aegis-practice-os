import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  buildHash,
  buildQuery,
  defaultFilters,
  formatCell,
  groupCatalog,
  lastMonthRange,
  lastMonthsRange,
  mergeFilters,
  missingRequired,
  parseHash,
  parseList,
  pickItems,
  searchOptions,
  todayIso,
  visibleColumns,
} from '../../aegis/web/static/js/reports/reports-model.js';

test('todayIso is the date in the firm time zone', () => {
  globalThis.document = { documentElement: { dataset: { firmTimezone: 'America/New_York' } } };
  try {
    assert.equal(todayIso(new Date('2026-11-17T03:30:00Z')), '2026-11-16');
  } finally {
    delete globalThis.document;
  }
});

const summary = {
  key: 'time_summary',
  title: 'Time summary',
  group: 'Time',
  filters: ['date_range', 'timekeepers', 'group_by'],
  group_by_options: ['timekeeper', 'client'],
};

test('groupCatalog orders known groups first', () => {
  const groups = groupCatalog([
    { key: 'a', title: 'B', group: 'Trust' },
    { key: 'b', title: 'Z', group: 'Time' },
    { key: 'c', title: 'A', group: 'Time' },
  ]);
  assert.deepEqual(groups.map((g) => g.group), ['Time', 'Trust']);
  assert.deepEqual(groups[0].reports.map((r) => r.key), ['c', 'b']);
});

test('lastMonthRange handles January and leap years', () => {
  assert.deepEqual(lastMonthRange('2026-11-15'), { from: '2026-10-01', to: '2026-10-31' });
  assert.deepEqual(lastMonthRange('2026-01-05'), { from: '2025-12-01', to: '2025-12-31' });
  assert.deepEqual(lastMonthRange('2024-03-10'), { from: '2024-02-01', to: '2024-02-29' });
});

test('defaultFilters set dates and first group_by', () => {
  const f = defaultFilters(summary, '2026-11-15');
  assert.equal(f.date_from, '2026-10-01');
  assert.equal(f.date_to, '2026-10-31');
  assert.equal(f.as_of, '');
  assert.equal(f.group_by, 'timekeeper');
  assert.equal(defaultFilters({ filters: ['as_of'] }, '2026-11-15').as_of, '2026-11-15');
});

test('buildQuery repeats list params and only sends the report filters', () => {
  const f = { ...defaultFilters(summary, '2026-11-15'), timekeeper_id: ['t1', 't2'], client_id: ['c1'] };
  assert.equal(
    buildQuery(summary, f),
    'date_from=2026-10-01&date_to=2026-10-31&timekeeper_id=t1&timekeeper_id=t2&group_by=timekeeper',
  );
});

test('hash round trip', () => {
  const f = { ...defaultFilters(summary, '2026-11-15'), timekeeper_id: ['t1', 't2'] };
  const hash = buildHash('time_summary', f, summary);
  const parsed = parseHash(hash);
  assert.equal(parsed.key, 'time_summary');
  assert.deepEqual(parsed.filters.timekeeper_id, ['t1', 't2']);
  assert.equal(parsed.filters.group_by, 'timekeeper');
  assert.deepEqual(mergeFilters(summary, parsed.filters, '2026-11-15'), f);
  assert.deepEqual(parseHash('#/reports'), { key: '', filters: {} });
  assert.equal(parseHash('#/billing/x').key, '');
});

test('mergeFilters repairs a bad group_by', () => {
  assert.equal(mergeFilters(summary, { group_by: 'nope' }).group_by, 'timekeeper');
});

test('missingRequired', () => {
  assert.match(missingRequired({ key: 'trust_ledger', filters: ['matter'] }, { matter_id: [] }), /matter/i);
  assert.equal(missingRequired(summary, defaultFilters(summary)), '');
});

test('parseList', () => {
  assert.deepEqual(parseList('a, b  a;c'), ['a', 'b', 'c']);
});

test('formatCell by kind', () => {
  assert.equal(formatCell('1234.5', 'money'), '$1,234.50');
  assert.equal(formatCell('-12', 'money'), '-$12.00');
  assert.equal(formatCell('0.005', 'money'), '$0.01');
  assert.equal(formatCell(90, 'minutes'), '1.50');
  assert.equal(formatCell('87.5', 'percent'), '87.5%');
  assert.equal(formatCell('2026-10-01', 'date'), '1 Oct 2026');
  assert.equal(formatCell(null, 'money'), '');
  assert.equal(formatCell(undefined, 'text'), '');
  assert.equal(formatCell('abc', 'text'), 'abc');
});

test('billing reports default to the last three full months', () => {
  assert.deepEqual(lastMonthsRange(3, '2026-11-15'), { from: '2026-08-01', to: '2026-10-31' });
  assert.deepEqual(lastMonthsRange(3, '2026-02-10'), { from: '2025-11-01', to: '2026-01-31' });
  const f = defaultFilters({ key: 'collections', group: 'Billing', filters: ['date_range'] }, '2026-11-15');
  assert.equal(f.date_from, '2026-08-01');
  assert.equal(f.date_to, '2026-10-31');
  const time = defaultFilters({ key: 'time_detail', group: 'Time', filters: ['date_range'] }, '2026-11-15');
  assert.equal(time.date_from, '2026-10-01');
});

test('visibleColumns drops _id and _key columns', () => {
  const cols = [{ key: 'matter_id' }, { key: 'name' }, { key: 'sort_key' }, { key: 'amount' }];
  assert.deepEqual(visibleColumns(cols).map((c) => c.key), ['name', 'amount']);
  assert.deepEqual(visibleColumns(null), []);
});

test('searchOptions matches every word, case-insensitively', () => {
  const items = pickItems('matters', [
    { id: 'm1', number: '2026-001', title: 'Acme merger', client_id: 'c1' },
    { id: 'm2', number: '2026-002', title: 'Birch lease', client_id: 'c2' },
  ]);
  assert.equal(items[0].label, '2026-001 - Acme merger');
  assert.deepEqual(searchOptions(items, 'ACME 001').map((i) => i.id), ['m1']);
  assert.equal(searchOptions(items, '').length, 2);
  assert.equal(searchOptions(items, 'zzz').length, 0);
  assert.deepEqual(pickItems('timekeepers', [{ id: 't1', name: 'Ann' }]), [{ id: 't1', label: 'Ann' }]);
});
