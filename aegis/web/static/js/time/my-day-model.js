// Pure logic for the My day screen (no DOM, no network).

export const TARGET_MINUTES = 450; // 7.5 hours

/** 'Good morning' before 12, 'Good afternoon' before 18, otherwise 'Good evening'. */
export function greeting(hour) {
  if (hour < 12) return 'Good morning';
  if (hour < 18) return 'Good afternoon';
  return 'Good evening';
}

/** Integer percent of target reached, from 0 to 100. A missing target counts as 0%. */
export function progress(minutes, target) {
  if (!(target > 0) || !(minutes > 0)) return 0;
  return Math.min(100, Math.floor((minutes * 100) / target));
}

/** The most recently used matters: unique, newest entry first, at most n. */
export function recentMatters(entries, n) {
  const sorted = [...(entries ?? [])]
    .filter((e) => e && e.matter_id)
    .sort((a, b) => String(b.entry_date).localeCompare(String(a.entry_date)));
  const seen = new Set();
  const out = [];
  for (const entry of sorted) {
    if (seen.has(entry.matter_id)) continue;
    seen.add(entry.matter_id);
    out.push({
      matter_id: entry.matter_id,
      matter_number: entry.matter_number,
      matter_title: entry.matter_title,
      client_name: entry.client_name,
      last_date: entry.entry_date,
    });
    if (out.length >= n) break;
  }
  return out;
}

/** One bar per week day: {date, minutes, percentOfMax} (integer percent; 0 when the week is empty). */
export function weekBars(totalsByDate, weekDays) {
  const totals = totalsByDate ?? {};
  const minutesOf = (date) => {
    const value = totals[date];
    if (typeof value === 'number') return value;
    return value && Number.isInteger(value.actual_minutes) ? value.actual_minutes : 0;
  };
  const minutes = weekDays.map(minutesOf);
  const max = Math.max(0, ...minutes);
  return weekDays.map((date, i) => ({
    date,
    minutes: minutes[i],
    percentOfMax: max > 0 ? Math.floor((minutes[i] * 100) / max) : 0,
  }));
}

/** Entries that are still drafts. */
export function yesterdayDrafts(entries) {
  return (entries ?? []).filter((e) => e && e.status === 'DRAFT');
}

// ---- Date helpers (calendar dates as 'YYYY-MM-DD', no time zones) ----

export function isoDate(date) {
  const y = String(date.getFullYear()).padStart(4, '0');
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return y + '-' + m + '-' + d;
}

function parse(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

function format(date) {
  return date.toISOString().slice(0, 10);
}

export function shiftDate(iso, days) {
  const date = parse(iso);
  date.setUTCDate(date.getUTCDate() + days);
  return format(date);
}

const DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** 'Today', 'Tomorrow', 'Yesterday' or 'Mon 23 Nov', relative to today (YYYY-MM-DD). Never 'null'. */
export function dueLabel(dueDate, today) {
  const due = dueDate === null || dueDate === undefined ? '' : String(dueDate).trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(due)) return 'No date';
  if (due === today) return 'Today';
  if (today && due === shiftDate(today, 1)) return 'Tomorrow';
  if (today && due === shiftDate(today, -1)) return 'Yesterday';
  const date = parse(due);
  return DAY_NAMES[date.getUTCDay()] + ' ' + date.getUTCDate() + ' ' + MONTH_NAMES[date.getUTCMonth()];
}

/** Deadlines by due date (then title), open ones only when status is present. */
export function sortDeadlines(items) {
  return (items ?? [])
    .filter((d) => d && (!d.status || d.status === 'OPEN'))
    .sort(
      (a, b) =>
        String(a.due_date ?? '9999').localeCompare(String(b.due_date ?? '9999')) ||
        String(a.title ?? '').localeCompare(String(b.title ?? '')),
    );
}

/** Overdue rows first (at most maxOverdue), then upcoming ones, at most limit rows in all. */
export function myDayDeadlines(upcoming, overdue, limit = 6, maxOverdue = 3) {
  const late = sortDeadlines(overdue).slice(0, maxOverdue);
  const next = sortDeadlines(upcoming);
  const lateIds = new Set(late.map((d) => d.deadline_id));
  return [...late, ...next.filter((d) => !d.deadline_id || !lateIds.has(d.deadline_id))].slice(0, limit);
}

/** The seven dates, Monday to Sunday, of the week containing iso. */
export function weekDaysOf(iso) {
  const weekday = parse(iso).getUTCDay(); // 0 = Sunday
  const monday = shiftDate(iso, -((weekday + 6) % 7));
  return Array.from({ length: 7 }, (_, i) => shiftDate(monday, i));
}
