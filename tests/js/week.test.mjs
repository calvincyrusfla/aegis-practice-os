import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  canRelease,
  dayTotals,
  flagSummary,
  groupByDay,
  parseDuration,
  shiftWeek,
  weekDays,
  weekStart,
} from '../../aegis/web/static/js/time/week.js';

test('weekStart returns the Monday of the week', () => {
  assert.equal(weekStart('2026-11-09'), '2026-11-09');
  assert.equal(weekStart('2026-11-14'), '2026-11-09');
  assert.equal(weekStart('2026-11-15'), '2026-11-09');
  assert.equal(weekStart('2026-11-16'), '2026-11-16');
  assert.equal(weekStart('2026-01-01'), '2025-12-29');
});

test('weekDays lists Monday to Sunday', () => {
  const days = weekDays('2026-11-09');
  assert.equal(days.length, 7);
  assert.equal(days[0], '2026-11-09');
  assert.equal(days[6], '2026-11-15');
  assert.deepEqual(weekDays('2026-12-28').slice(4), ['2027-01-01', '2027-01-02', '2027-01-03']);
});

test('shiftWeek moves by whole weeks', () => {
  assert.equal(shiftWeek('2026-11-09', 1), '2026-11-16');
  assert.equal(shiftWeek('2026-11-09', -1), '2026-11-02');
  assert.equal(shiftWeek('2026-11-09', 0), '2026-11-09');
});

test('parseDuration reads hours, minutes and h:mm', () => {
  assert.equal(parseDuration('0.1'), 6);
  assert.equal(parseDuration('1.25'), 75);
  assert.equal(parseDuration('1.5'), 90);
  assert.equal(parseDuration('1.5h'), 90);
  assert.equal(parseDuration('2'), 120);
  assert.equal(parseDuration('.5'), 30);
  assert.equal(parseDuration('45m'), 45);
  assert.equal(parseDuration('1:30'), 90);
  assert.equal(parseDuration(' 0:05 '), 5);
  assert.equal(parseDuration('0.7'), 42);
});

test('parseDuration returns null for anything else', () => {
  assert.equal(parseDuration('abc'), null);
  assert.equal(parseDuration(''), null);
  assert.equal(parseDuration('.'), null);
  assert.equal(parseDuration('1:75'), null);
  assert.equal(parseDuration('-1'), null);
  assert.equal(parseDuration('1.234'), null);
  assert.equal(parseDuration(null), null);
});

const entries = [
  { entry_id: 'a', entry_date: '2026-11-09', actual_minutes: 10, billable_minutes: 12, status: 'DRAFT' },
  { entry_id: 'b', entry_date: '2026-11-10', actual_minutes: 30, billable_minutes: 30, status: 'RELEASED' },
  { entry_id: 'c', entry_date: '2026-11-09', actual_minutes: 20, billable_minutes: 24, status: 'BILLED' },
];

test('groupByDay groups and keeps order', () => {
  const groups = groupByDay(entries);
  assert.deepEqual(Object.keys(groups).sort(), ['2026-11-09', '2026-11-10']);
  assert.deepEqual(
    groups['2026-11-09'].map((e) => e.entry_id),
    ['a', 'c'],
  );
  assert.deepEqual(groupByDay([]), {});
});

test('dayTotals splits released from draft', () => {
  assert.deepEqual(dayTotals(entries.filter((e) => e.entry_date === '2026-11-09')), {
    actual: 30,
    billable: 36,
    released: 24,
    draft: 12,
  });
  assert.deepEqual(dayTotals([]), { actual: 0, billable: 0, released: 0, draft: 0 });
});

test('flagSummary counts severities', () => {
  assert.deepEqual(
    flagSummary([{ severity: 'BLOCK' }, { severity: 'WARN' }, { severity: 'WARN' }, { severity: 'ADJUST' }]),
    { block: 1, warn: 2, adjust: 1 },
  );
  assert.deepEqual(flagSummary(undefined), { block: 0, warn: 0, adjust: 0 });
});

test('canRelease needs a draft without open BLOCK flags', () => {
  const block = { severity: 'BLOCK', rule_id: 'require_codes' };
  assert.equal(canRelease({ status: 'DRAFT', guideline_flags: [] }), true);
  assert.equal(canRelease({ status: 'DRAFT', guideline_flags: [{ severity: 'WARN' }] }), true);
  assert.equal(canRelease({ status: 'DRAFT', guideline_flags: [block] }), false);
  assert.equal(canRelease({ status: 'DRAFT', guideline_flags: [{ ...block, overridden: true }] }), true);
  assert.equal(canRelease({ status: 'DRAFT', guideline_flags: [block], override_reason: 'Client agreed in writing' }), true);
  assert.equal(canRelease({ status: 'RELEASED', guideline_flags: [] }), false);
});
