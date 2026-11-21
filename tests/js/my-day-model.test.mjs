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
  dueLabel,
  sortDeadlines,
  myDayDeadlines,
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

test('dueLabel is relative to firm today and never null', () => {
  assert.equal(dueLabel('2026-11-21', '2026-11-21'), 'Today');
  assert.equal(dueLabel('2026-11-22', '2026-11-21'), 'Tomorrow');
  assert.equal(dueLabel('2026-11-20', '2026-11-21'), 'Yesterday');
  assert.equal(dueLabel('2026-11-23', '2026-11-21'), 'Mon 23 Nov');
  assert.equal(dueLabel(null, '2026-11-21'), 'No date');
  assert.equal(dueLabel('null', '2026-11-21'), 'No date');
});

test('sortDeadlines orders by date and drops closed ones', () => {
  const out = sortDeadlines([
    { title: 'b', due_date: '2026-11-25', status: 'OPEN' },
    { title: 'a', due_date: '2026-11-23' },
    { title: 'c', due_date: '2026-11-22', status: 'COMPLETE' },
    null,
  ]);
  assert.deepEqual(out.map((d) => d.title), ['a', 'b']);
});

test('myDayDeadlines puts overdue first and limits rows', () => {
  const overdue = [1, 2, 3, 4].map((i) => ({ deadline_id: 'o' + i, title: 'o' + i, due_date: '2026-11-1' + i }));
  const upcoming = [1, 2, 3, 4, 5, 6, 7].map((i) => ({ deadline_id: 'u' + i, title: 'u' + i, due_date: '2026-11-2' + i }));
  const out = myDayDeadlines(upcoming, overdue);
  assert.equal(out.length, 6);
  assert.deepEqual(out.slice(0, 3).map((d) => d.deadline_id), ['o1', 'o2', 'o3']);
  assert.equal(out[3].deadline_id, 'u1');
  assert.deepEqual(myDayDeadlines([], null), []);
});
