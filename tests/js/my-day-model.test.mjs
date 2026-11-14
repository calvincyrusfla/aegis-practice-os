import test from 'node:test';
import assert from 'node:assert/strict';
import {
  greeting,
  progress,
  recentMatters,
  weekBars,
  yesterdayDrafts,
  isoDate,
  shiftDate,
  weekDaysOf,
} from '../../aegis/web/static/js/time/my-day-model.js';

test('greeting by hour', () => {
  assert.equal(greeting(0), 'Good morning');
  assert.equal(greeting(11), 'Good morning');
  assert.equal(greeting(12), 'Good afternoon');
  assert.equal(greeting(17), 'Good afternoon');
  assert.equal(greeting(18), 'Good evening');
  assert.equal(greeting(23), 'Good evening');
});

test('progress is an integer percent capped at 100', () => {
  assert.equal(progress(0, 450), 0);
  assert.equal(progress(225, 450), 50);
  assert.equal(progress(100, 450), 22);
  assert.equal(progress(450, 450), 100);
  assert.equal(progress(900, 450), 100);
  assert.equal(progress(10, 0), 0);
  assert.equal(progress(-5, 450), 0);
});

test('recentMatters is unique, newest first and limited', () => {
  const entries = [
    { matter_id: 'a', entry_date: '2026-11-01', matter_number: '1' },
    { matter_id: 'b', entry_date: '2026-11-10', matter_number: '2' },
    { matter_id: 'a', entry_date: '2026-11-12', matter_number: '1' },
    { matter_id: 'c', entry_date: '2026-11-05', matter_number: '3' },
  ];
  assert.deepEqual(
    recentMatters(entries, 5).map((m) => m.matter_id),
    ['a', 'b', 'c'],
  );
  assert.equal(recentMatters(entries, 5)[0].last_date, '2026-11-12');
  assert.deepEqual(
    recentMatters(entries, 2).map((m) => m.matter_id),
    ['a', 'b'],
  );
  assert.deepEqual(recentMatters([], 5), []);
});

test('weekBars scales to the busiest day', () => {
  const days = ['2026-11-09', '2026-11-10', '2026-11-11'];
  const bars = weekBars(
    { '2026-11-09': { actual_minutes: 60 }, '2026-11-11': { actual_minutes: 240 } },
    days,
  );
  assert.deepEqual(bars, [
    { date: '2026-11-09', minutes: 60, percentOfMax: 25 },
    { date: '2026-11-10', minutes: 0, percentOfMax: 0 },
    { date: '2026-11-11', minutes: 240, percentOfMax: 100 },
  ]);
  assert.deepEqual(
    weekBars({}, days).map((b) => b.percentOfMax),
    [0, 0, 0],
  );
});

test('yesterdayDrafts keeps only drafts', () => {
  const entries = [{ status: 'DRAFT' }, { status: 'RELEASED' }, { status: 'DRAFT' }];
  assert.equal(yesterdayDrafts(entries).length, 2);
  assert.deepEqual(yesterdayDrafts([]), []);
});

test('date helpers', () => {
  assert.equal(isoDate(new Date(2026, 10, 4)), '2026-11-04');
  assert.equal(shiftDate('2026-11-01', -1), '2026-10-31');
  assert.equal(shiftDate('2026-12-31', 1), '2027-01-01');
  // 2026-11-14 is a Saturday
  assert.deepEqual(weekDaysOf('2026-11-14'), [
    '2026-11-09',
    '2026-11-10',
    '2026-11-11',
    '2026-11-12',
    '2026-11-13',
    '2026-11-14',
    '2026-11-15',
  ]);
  assert.equal(weekDaysOf('2026-11-15')[0], '2026-11-09'); // Sunday
  assert.equal(weekDaysOf('2026-11-09')[0], '2026-11-09'); // Monday
});
