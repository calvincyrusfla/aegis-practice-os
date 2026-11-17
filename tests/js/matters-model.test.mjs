import test from 'node:test';
import assert from 'node:assert/strict';
import {
  COLUMNS,
  DEFAULT_FILTERS,
  daysLabel,
  dayLabel,
  defaultRange,
  errorKind,
  listHash,
  listQuery,
  matterHash,
  minutesOrBlank,
  moneyOrBlank,
  nextSort,
  parseMattersHash,
  parseTab,
  responsibleOptions,
  sortMatters,
  text,
  timeQuery,
  visibleColumns,
} from '../../aegis/web/static/js/matters/matters-model.js';

test('text hides null, undefined and None', () => {
  assert.equal(text(null), '');
  assert.equal(text('None'), '');
  assert.equal(text('undefined', 'x'), 'x');
  assert.equal(text(' Ada '), 'Ada');
});

test('parseTab falls back to overview', () => {
  assert.equal(parseTab('Time'), 'time');
  assert.equal(parseTab('nope'), 'overview');
  assert.equal(parseTab(undefined), 'overview');
});

test('parseMattersHash reads matter pages and tabs', () => {
  assert.deepEqual(parseMattersHash('#/matters/42/trust'), { kind: 'matter', id: '42', tab: 'trust' });
  assert.deepEqual(parseMattersHash('#/matters/42'), { kind: 'matter', id: '42', tab: 'overview' });
  assert.equal(parseMattersHash('#/matters/42/bogus').tab, 'overview');
});

test('parseMattersHash reads list filters and sort with defaults', () => {
  const plain = parseMattersHash('#/matters');
  assert.deepEqual(plain.filters, DEFAULT_FILTERS);
  assert.deepEqual(plain.sort, { key: 'matter_number', dir: 'asc' });
  const hash = '#/matters?q=smith%20co&status=closed&area=Family&mine=1&sort=ar_balance&dir=desc';
  const parsed = parseMattersHash(hash);
  assert.equal(parsed.filters.q, 'smith co');
  assert.equal(parsed.filters.status, 'CLOSED');
  assert.equal(parsed.filters.area, 'Family');
  assert.equal(parsed.filters.mine, true);
  assert.deepEqual(parsed.sort, { key: 'ar_balance', dir: 'desc' });
  assert.equal(parseMattersHash('#/matters?status=zzz&sort=zzz').filters.status, 'OPEN');
  assert.equal(parseMattersHash('#/matters?sort=zzz').sort.key, 'matter_number');
});

test('listHash round-trips and leaves defaults out', () => {
  assert.equal(listHash(), '#/matters');
  const filters = { q: 'a&b', status: 'ALL', area: 'Estates', mine: false, resp: '7' };
  const sort = { key: 'title', dir: 'desc' };
  const parsed = parseMattersHash(listHash(filters, sort));
  assert.deepEqual(parsed.filters, filters);
  assert.deepEqual(parsed.sort, sort);
});

test('matterHash', () => {
  assert.equal(matterHash(5), '#/matters/5');
  assert.equal(matterHash(5, 'emails'), '#/matters/5/emails');
  assert.equal(matterHash(5, 'bogus'), '#/matters/5');
});

test('listQuery maps the filters to the API', () => {
  assert.equal(listQuery(), '?status=OPEN');
  const q = listQuery({ q: 'x y', status: 'ALL', area: 'Tax', mine: true, resp: '3' });
  assert.equal(q, '?status=ALL&q=x%20y&practice_area=Tax&responsible=me');
  assert.equal(listQuery({ resp: '3' }), '?status=OPEN&responsible=3');
});

const ROWS = [
  { matter_number: '2026-0003', title: 'B', ar_balance: '50.00', next_deadline_date: null },
  { matter_number: '2026-0001', title: 'a', ar_balance: null, next_deadline_date: '2026-12-07' },
  { matter_number: '2026-0002', title: 'C', ar_balance: '1200.00', next_deadline_date: '2026-11-30' },
];

test('sortMatters sorts text and money and puts blanks last', () => {
  assert.deepEqual(sortMatters(ROWS).map((r) => r.matter_number), ['2026-0001', '2026-0002', '2026-0003']);
  assert.deepEqual(
    sortMatters(ROWS, 'title', 'desc').map((r) => r.title),
    ['C', 'B', 'a'],
  );
  assert.deepEqual(
    sortMatters(ROWS, 'ar_balance', 'asc').map((r) => r.matter_number),
    ['2026-0003', '2026-0002', '2026-0001'],
  );
  assert.deepEqual(
    sortMatters(ROWS, 'ar_balance', 'desc').map((r) => r.matter_number),
    ['2026-0002', '2026-0003', '2026-0001'],
  );
  assert.deepEqual(
    sortMatters(ROWS, 'next_deadline_date', 'desc').map((r) => r.matter_number),
    ['2026-0001', '2026-0002', '2026-0003'],
  );
  assert.equal(ROWS[0].matter_number, '2026-0003');
});

test('nextSort flips or starts ascending', () => {
  assert.deepEqual(nextSort({ key: 'title', dir: 'asc' }, 'title'), { key: 'title', dir: 'desc' });
  assert.deepEqual(nextSort({ key: 'title', dir: 'desc' }, 'client_name'), { key: 'client_name', dir: 'asc' });
});

test('visibleColumns hides money columns with no values', () => {
  const keys = visibleColumns(ROWS).map((c) => c.key);
  assert.ok(keys.includes('ar_balance'));
  assert.ok(!keys.includes('unbilled_amount'));
  assert.ok(!keys.includes('trust_balance'));
  assert.equal(visibleColumns([]).length, COLUMNS.filter((c) => c.kind !== 'money').length);
});

test('money, minutes, dates and days are blank when missing', () => {
  assert.equal(moneyOrBlank('1234.5'), '$1,234.50');
  assert.equal(moneyOrBlank(null), '');
  assert.equal(moneyOrBlank('None'), '');
  assert.equal(moneyOrBlank('abc'), '');
  assert.equal(minutesOrBlank(90), '1.50');
  assert.equal(minutesOrBlank(null), '');
  assert.equal(dayLabel('2026-12-07'), 'Mon 7 Dec 2026');
  assert.equal(dayLabel(null), '');
  assert.equal(dayLabel('2026-13-40'), '');
  assert.equal(daysLabel(0), '');
  assert.equal(daysLabel(1), '1 day');
  assert.equal(daysLabel(12), '12 days');
  assert.equal(daysLabel(null), '');
});

test('responsibleOptions lists distinct attorneys by name', () => {
  const rows = [
    { responsible_attorney_id: 2, responsible_attorney_name: 'Zed' },
    { responsible_attorney_id: 1, responsible_attorney_name: 'Amy' },
    { responsible_attorney_id: 2, responsible_attorney_name: 'Zed' },
    { responsible_attorney_id: null, responsible_attorney_name: null },
  ];
  assert.deepEqual(responsibleOptions(rows), [['1', 'Amy'], ['2', 'Zed']]);
});

test('errorKind, defaultRange and timeQuery', () => {
  assert.equal(errorKind({ status: 403 }), 'forbidden');
  assert.equal(errorKind({ status: 404 }), 'missing');
  assert.equal(errorKind(new Error('x')), 'other');
  assert.deepEqual(defaultRange('2026-11-16'), { from: '2026-08-18', to: '2026-11-16' });
  assert.deepEqual(defaultRange('bad'), { from: '', to: '' });
  assert.equal(
    timeQuery({ from: '2026-01-01', to: '2026-02-01' }, 'BILLED'),
    '?from=2026-01-01&to=2026-02-01&status=BILLED',
  );
});
