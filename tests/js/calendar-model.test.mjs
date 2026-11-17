import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  RULES_LABEL,
  addDays,
  cascadeRows,
  groupByDate,
  instantLabel,
  itemTimeLabel,
  itemTone,
  keptLabel,
  longDay,
  monthGrid,
  parseIso,
  shiftMonth,
  shiftWeek,
  text,
  verificationBadge,
  weekGrid,
  weekStart,
} from '../../aegis/web/static/js/calendar/calendar-model.js';

const MODULE_URL = new URL('../../aegis/web/static/js/calendar/calendar-model.js', import.meta.url);

test('text never yields null', () => {
  assert.equal(text(null), '');
  assert.equal(text('undefined', 'x'), 'x');
  assert.equal(text(' Hale & Whitcombe LLP '), 'Hale & Whitcombe LLP');
});

test('dates parse in UTC and reject impossible days', () => {
  assert.equal(parseIso('2026-02-30'), null);
  assert.equal(parseIso(null), null);
  assert.equal(parseIso('2026-12-07T09:30:00').getUTCDate(), 7);
  assert.equal(addDays('2026-12-30', 3), '2027-01-02');
  assert.equal(addDays('2026-03-01', -1), '2026-02-28');
});

test('month grid starting on Sunday', () => {
  const grid = monthGrid(2026, 11, '2026-11-16');
  assert.equal(grid.length, 6);
  assert.ok(grid.every((week) => week.length === 7));
  const first = { date: '2026-11-01', day: 1, inMonth: true, isToday: false, isWeekend: true };
  assert.deepEqual(grid[0][0], first);
  assert.equal(grid[2][1].date, '2026-11-16');
  assert.equal(grid[2][1].isToday, true);
  assert.equal(grid[2][1].isWeekend, false);
  assert.equal(grid[4][6].date, '2026-12-05');
  assert.equal(grid[4][6].inMonth, false);
  assert.equal(grid[4][6].isWeekend, true);
  assert.equal(grid.flat().filter((d) => d.isToday).length, 1);
});

test('month grid spanning a year end', () => {
  const grid = monthGrid(2027, 1, '2026-12-31');
  assert.equal(grid[0][0].date, '2026-12-27');
  assert.equal(grid[0][0].inMonth, false);
  assert.equal(grid[0][4].date, '2026-12-31');
  assert.equal(grid[0][4].isToday, true);
  assert.equal(grid[0][5].date, '2027-01-01');
  assert.equal(grid[0][5].inMonth, true);
  assert.equal(grid[5][6].date, '2027-02-06');
  const dec = monthGrid(2026, 12, '2026-11-16');
  assert.equal(dec[0][0].date, '2026-11-29');
  assert.ok(dec.flat().every((d) => !d.isToday));
});

test('shiftMonth wraps years both ways', () => {
  assert.deepEqual(shiftMonth(2026, 12, 1), { year: 2027, month: 1 });
  assert.deepEqual(shiftMonth(2027, 1, -1), { year: 2026, month: 12 });
  assert.deepEqual(shiftMonth(2026, 11, 14), { year: 2028, month: 1 });
  assert.deepEqual(shiftMonth(2026, 3, 0), { year: 2026, month: 3 });
});

test('week grid runs Sunday to Saturday', () => {
  const week = weekGrid('2026-12-31', '2027-01-01');
  assert.deepEqual(week.map((d) => d.date), [
    '2026-12-27', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02',
  ]);
  assert.equal(week[5].isToday, true);
  assert.equal(week[5].inMonth, false);
  assert.equal(week[0].isWeekend, true);
  assert.equal(week[6].isWeekend, true);
  assert.equal(weekGrid('2026-11-29', '2026-11-16')[0].date, '2026-11-29');
  assert.equal(weekStart('2026-12-09'), '2026-12-06');
  assert.equal(shiftWeek('2026-12-28', 1), '2027-01-04');
  assert.equal(shiftWeek('2026-12-07', -2), '2026-11-23');
});

test('groupByDate sorts all-day and deadlines first, then timed events', () => {
  const items = [
    { kind: 'EVENT', id: 'e2', date: '2026-12-07', starts_at: '2026-12-07T14:00:00', title: 'A call' },
    { kind: 'EVENT', id: 'e1', date: '2026-12-07', starts_at: '2026-12-07T09:30:00', title: 'Z hearing' },
    { kind: 'DEADLINE', id: 'd1', date: '2026-12-07', title: 'Reply brief', status: 'OPEN' },
    { kind: 'EVENT', id: 'e3', date: '2026-12-07', all_day: true, title: 'Office closed' },
    { kind: 'TRIGGER', id: 't1', date: '2026-12-01', title: 'Complaint served' },
    { kind: 'DEADLINE', id: 'bad', date: null, title: 'No date' },
  ];
  const groups = groupByDate(items);
  assert.deepEqual([...groups.keys()], ['2026-12-01', '2026-12-07']);
  assert.deepEqual(groups.get('2026-12-07').map((i) => i.id), ['e3', 'd1', 'e1', 'e2']);
  assert.equal(groupByDate(null).size, 0);
});

test('itemTone on the boundaries', () => {
  const today = '2026-12-07';
  const deadline = (date, status = 'OPEN') => ({ kind: 'DEADLINE', date, status, title: 'Answer' });
  assert.equal(itemTone(deadline('2026-12-06'), today), 'danger');
  assert.equal(itemTone(deadline('2026-12-07'), today), 'warn');
  assert.equal(itemTone(deadline('2026-12-10'), today), 'warn');
  assert.equal(itemTone(deadline('2026-12-11'), today), 'info');
  assert.equal(itemTone(deadline('2026-12-01', 'COMPLETE'), today), 'done');
  assert.equal(itemTone(deadline('2026-12-01', 'CANCELLED'), today), 'muted');
  assert.equal(itemTone({ kind: 'TRIGGER', date: today }, today), 'accent');
  assert.equal(itemTone({ kind: 'EVENT', date: today }, today), 'neutral');
  assert.equal(itemTone(deadline('2027-01-01'), '2026-12-29'), 'warn');
  assert.equal(itemTone(deadline('2027-01-02'), '2026-12-29'), 'info');
});

test('verification badges only for deadlines', () => {
  assert.deepEqual(verificationBadge({ kind: 'DEADLINE', verification_status: 'VERIFIED' }),
    { label: 'Verified', tone: 'done' });
  assert.equal(verificationBadge({ kind: 'DEADLINE', verification_status: 'DISPUTED' }).label, 'Disputed');
  assert.equal(verificationBadge({ kind: 'DEADLINE', verification_status: null }).label, 'Unverified');
  assert.equal(verificationBadge({ kind: 'EVENT' }), null);
  assert.equal(verificationBadge({ kind: 'TRIGGER' }), null);
});

test('item time labels', () => {
  const hearing = { kind: 'EVENT', starts_at: '2026-12-07T09:30:00', ends_at: '2026-12-07T10:30:00' };
  assert.equal(itemTimeLabel(hearing), '9:30 AM–10:30 AM');
  const late = { kind: 'EVENT', starts_at: '2026-12-07T00:05:00', ends_at: '2026-12-07T13:00:00' };
  assert.equal(itemTimeLabel(late), '12:05 AM–1:00 PM');
  assert.equal(itemTimeLabel({ kind: 'EVENT', starts_at: '2026-12-07T12:00:00' }), '12:00 PM');
  assert.equal(itemTimeLabel({ kind: 'EVENT', all_day: true, starts_at: '2026-12-07T09:00:00' }), 'All day');
  assert.equal(itemTimeLabel({ kind: 'EVENT', starts_at: null }), 'All day');
  assert.equal(itemTimeLabel({ kind: 'DEADLINE' }), 'Due');
  assert.equal(itemTimeLabel({ kind: 'TRIGGER' }), 'All day');
});

test('item time labels in a firm time zone', () => {
  const hearing = { kind: 'EVENT', starts_at: '2026-12-03T15:00:00Z', ends_at: '2026-12-03T16:30:00Z' };
  assert.equal(itemTimeLabel(hearing, 'America/New_York'), '10:00 AM–11:30 AM');
  assert.equal(itemTimeLabel(hearing), '3:00 PM–4:30 PM');
  assert.equal(itemTimeLabel(hearing, 'UTC'), '3:00 PM–4:30 PM');
  const summer = { kind: 'EVENT', starts_at: '2026-07-01T04:05:00Z' };
  assert.equal(itemTimeLabel(summer, 'America/New_York'), '12:05 AM');
  assert.equal(itemTimeLabel(hearing, 'Not/AZone'), '3:00 PM–4:30 PM');
  assert.equal(itemTimeLabel({ kind: 'DEADLINE' }, 'America/New_York'), 'Due');
});

test('instant labels in a firm time zone', () => {
  assert.equal(instantLabel('2026-11-16T14:30:00Z', 'America/New_York'), 'Mon 16 Nov 2026, 9:30 AM');
  assert.equal(instantLabel('2026-11-17T02:00:00Z', 'America/Los_Angeles'), 'Mon 16 Nov 2026, 6:00 PM');
  assert.equal(instantLabel(null, 'America/New_York'), '');
});

test('cascade rows', () => {
  const plan = {
    moves: [
      { deadline_id: 'd1', title: 'Answer', old_due: '2026-12-07', new_due: '2026-12-14' },
      { deadline_id: 'd2', title: 'Notice', old_due: '2026-12-07', new_due: '2026-11-02', into_past: true },
    ],
    kept: [
      { deadline_id: 'd3', title: 'Motion', due_date: '2026-12-01', reason: 'COMPLETED' },
      { deadline_id: 'd4', title: 'Reply', due_date: '2026-12-02', reason: 'MANUAL_OVERRIDE' },
      { deadline_id: 'd5', title: 'Brief', due_date: '2026-12-03', reason: 'CANCELLED' },
      { deadline_id: 'd6', title: 'Notice', due_date: '2026-12-04', reason: 'UNCHANGED' },
      { deadline_id: 'd7', title: null, due_date: '2026-12-05', reason: 'RULE_NOT_APPLICABLE' },
    ],
  };
  const rows = cascadeRows(plan);
  assert.equal(rows[0].change, 'Moves Mon 7 Dec 2026 → Mon 14 Dec 2026');
  assert.equal(rows[0].warning, '');
  assert.equal(rows[1].warning, 'Moves into the past');
  assert.deepEqual(rows.slice(2).map((r) => r.change), [
    'Kept: completed',
    'Kept: date set by hand',
    'Kept: cancelled',
    'No change',
    'Kept: rule no longer applies',
  ]);
  assert.equal(rows[6].title, '(untitled deadline)');
  assert.deepEqual(cascadeRows(null), []);
  assert.equal(keptLabel(null), 'No change');
  assert.equal(longDay('2027-01-01'), 'Fri 1 Jan 2027');
  assert.equal(longDay('nope'), '');
  assert.equal(RULES_LABEL, 'Sample rules (demo)');
});

test('nothing renders the text null or undefined', () => {
  const rows = cascadeRows({ moves: [{ title: null, old_due: null, new_due: undefined }], kept: [{}] });
  for (const row of rows) {
    for (const value of Object.values(row)) assert.ok(!/null|undefined/.test(String(value)));
  }
});

test('the calendar view keeps its tab in the hash', async () => {
  const view = await import('../../aegis/web/static/js/views/calendar.js');
  assert.equal(typeof view.render, 'function');
  assert.equal(typeof view.unmount, 'function');
  assert.equal(view.parseCalendarTab('#/calendar/week'), 'week');
  assert.equal(view.parseCalendarTab('#/calendar/deadlines'), 'deadlines');
  assert.equal(view.parseCalendarTab('#/calendar/sync'), 'sync');
  assert.equal(view.parseCalendarTab('#/calendar'), 'month');
  assert.equal(view.parseCalendarTab('#/calendar/nope'), 'month');
  assert.equal(view.parseCalendarTab(null), 'month');
});

test('source lines stay under 110 characters', () => {
  const view = new URL('../../aegis/web/static/js/views/calendar.js', import.meta.url);
  const sections = new URL('./visible-sections.test.mjs', import.meta.url);
  for (const url of [MODULE_URL, view, sections, new URL(import.meta.url)]) {
    const lines = readFileSync(url, 'utf8').split('\n');
    lines.forEach((line, i) => {
      assert.ok(line.replace(/\r$/, '').length <= 110, url.pathname + ':' + (i + 1));
    });
  }
});
