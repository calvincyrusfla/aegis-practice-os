// Pure helpers for the Calendar screen (no DOM, no wall clock). Today is always passed in as
// "YYYY-MM-DD". Dates are built with Date.UTC and read with getUTC* so the browser time zone never
// matters. Nothing here ever returns the text "null" or "undefined".

export const RULES_LABEL = 'Sample rules (demo)';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAY_MS = 24 * 60 * 60 * 1000;

/** Text for display: null, undefined and the strings "null"/"undefined" become the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  return out === '' || out === 'null' || out === 'undefined' ? fallback : out;
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

/** "YYYY-MM-DD" (time part ignored) -> UTC Date, or null when it is not a real date. */
export function parseIso(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(text(iso));
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) {
    return null;
  }
  return date;
}

/** UTC Date -> "YYYY-MM-DD". */
export function isoOf(date) {
  return date.getUTCFullYear() + '-' + pad2(date.getUTCMonth() + 1) + '-' + pad2(date.getUTCDate());
}

function requireDate(iso, what) {
  const date = parseIso(iso);
  if (!date) {
    throw new RangeError(what + ' must be a date such as "2026-12-07", not ' + JSON.stringify(iso));
  }
  return date;
}

/** Add whole days to an ISO date. */
export function addDays(iso, days) {
  const date = requireDate(iso, 'addDays date');
  return isoOf(new Date(date.getTime() + Math.trunc(Number(days) || 0) * DAY_MS));
}

function dayCell(date, todayIso, month) {
  const iso = isoOf(date);
  const weekday = date.getUTCDay();
  return {
    date: iso,
    day: date.getUTCDate(),
    inMonth: date.getUTCMonth() + 1 === month,
    isToday: iso === text(todayIso),
    isWeekend: weekday === 0 || weekday === 6,
  };
}

/** Normalise a year and a 1-based month that may be out of range (month 13 -> January next year). */
export function shiftMonth(year, month, delta = 0) {
  const index = Number(year) * 12 + (Number(month) - 1) + Math.trunc(Number(delta) || 0);
  if (!Number.isFinite(index)) throw new RangeError('shiftMonth needs a numeric year and month');
  return { year: Math.floor(index / 12), month: (((index % 12) + 12) % 12) + 1 };
}

/** Six weeks of seven days, each week starting on Sunday, covering the given month (1-12). */
export function monthGrid(year, month, todayIso) {
  const norm = shiftMonth(year, month, 0);
  const first = new Date(Date.UTC(norm.year, norm.month - 1, 1));
  const start = first.getTime() - first.getUTCDay() * DAY_MS;
  const weeks = [];
  for (let w = 0; w < 6; w += 1) {
    const week = [];
    for (let d = 0; d < 7; d += 1) {
      week.push(dayCell(new Date(start + (w * 7 + d) * DAY_MS), todayIso, norm.month));
    }
    weeks.push(week);
  }
  return weeks;
}

/** Sunday of the week holding the given date. */
export function weekStart(dateIso) {
  const date = requireDate(dateIso, 'weekStart date');
  return isoOf(new Date(date.getTime() - date.getUTCDay() * DAY_MS));
}

/** Seven days, Sunday to Saturday, of the week holding dateIso (inMonth is relative to dateIso). */
export function weekGrid(dateIso, todayIso) {
  const date = requireDate(dateIso, 'weekGrid date');
  const start = date.getTime() - date.getUTCDay() * DAY_MS;
  const month = date.getUTCMonth() + 1;
  const days = [];
  for (let d = 0; d < 7; d += 1) days.push(dayCell(new Date(start + d * DAY_MS), todayIso, month));
  return days;
}

/** Move an ISO date by whole weeks. */
export function shiftWeek(dateIso, delta = 0) {
  return addDays(dateIso, Math.trunc(Number(delta) || 0) * 7);
}

function isTimed(item) {
  return item?.kind === 'EVENT' && !item?.all_day && Boolean(timeOf(item?.starts_at));
}

function compareText(a, b) {
  return a < b ? -1 : a > b ? 1 : 0;
}

function compareItems(a, b) {
  const timedA = isTimed(a);
  const timedB = isTimed(b);
  if (timedA !== timedB) return timedA ? 1 : -1;
  if (timedA) {
    const byStart = compareText(text(a.starts_at), text(b.starts_at));
    if (byStart !== 0) return byStart;
  }
  return compareText(text(a?.title).toLowerCase(), text(b?.title).toLowerCase());
}

/** Map of date -> items for that date (dates ascending); all-day items and deadlines come first. */
export function groupByDate(items) {
  const groups = new Map();
  for (const item of Array.isArray(items) ? items : []) {
    const date = parseIso(item?.date) ? text(item.date).slice(0, 10) : '';
    if (!date) continue;
    if (!groups.has(date)) groups.set(date, []);
    groups.get(date).push(item);
  }
  const sorted = new Map();
  for (const date of [...groups.keys()].sort()) {
    sorted.set(date, groups.get(date).slice().sort(compareItems));
  }
  return sorted;
}

/** Display tone for a calendar item. */
export function itemTone(item, todayIso) {
  if (item?.kind === 'TRIGGER') return 'accent';
  if (item?.kind !== 'DEADLINE') return 'neutral';
  const status = text(item.status).toUpperCase();
  if (status === 'COMPLETE' || status === 'COMPLETED') return 'done';
  if (status === 'CANCELLED' || status === 'CANCELED') return 'muted';
  const date = text(item.date).slice(0, 10);
  const today = text(todayIso).slice(0, 10);
  if (!parseIso(date) || !parseIso(today)) return 'info';
  if (date < today) return 'danger';
  if (date <= addDays(today, 3)) return 'warn';
  return 'info';
}

/** Verification badge for a deadline; null for anything else. */
export function verificationBadge(item) {
  if (item?.kind !== 'DEADLINE') return null;
  const status = text(item.verification_status).toUpperCase();
  if (status === 'VERIFIED') return { label: 'Verified', tone: 'done' };
  if (status === 'DISPUTED') return { label: 'Disputed', tone: 'danger' };
  return { label: 'Unverified', tone: 'warn' };
}

function timeOf(value) {
  const match = /T(\d{2}):(\d{2})/.exec(text(value));
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  if (hours > 23 || minutes > 59) return null;
  return { hours, minutes };
}

/** {hours: 13, minutes: 5} -> '1:05 PM'. */
function clockLabel(time) {
  const suffix = time.hours < 12 ? 'AM' : 'PM';
  const hour = time.hours % 12 === 0 ? 12 : time.hours % 12;
  return hour + ':' + pad2(time.minutes) + ' ' + suffix;
}

const zoneFormats = new Map();

function zoneFormat(timeZone) {
  if (!zoneFormats.has(timeZone)) {
    let format = null;
    try {
      format = new Intl.DateTimeFormat('en-US', {
        timeZone,
        hour: 'numeric',
        minute: '2-digit',
        hourCycle: 'h23',
      });
    } catch {
      format = null;
    }
    zoneFormats.set(timeZone, format);
  }
  return zoneFormats.get(timeZone);
}

/** The wall-clock time of an instant in an IANA time zone; null when either is unusable. */
function timeIn(value, timeZone) {
  const raw = text(value);
  if (!timeOf(raw)) return null;
  const format = zoneFormat(timeZone);
  if (!format) return null;
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(raw);
  const instant = new Date(hasZone ? raw : raw + 'Z');
  if (Number.isNaN(instant.getTime())) return null;
  let hours = null;
  let minutes = null;
  for (const part of format.formatToParts(instant)) {
    if (part.type === 'hour') hours = Number(part.value) % 24;
    if (part.type === 'minute') minutes = Number(part.value);
  }
  if (!Number.isInteger(hours) || !Number.isInteger(minutes)) return null;
  return { hours, minutes };
}

function clockOf(value, timeZone) {
  const zone = text(timeZone);
  const time = (zone ? timeIn(value, zone) : null) ?? timeOf(value);
  return time ? clockLabel(time) : null;
}

/**
 * '9:30 AM–10:30 AM' for timed events; 'Due' for deadlines; 'All day' otherwise. Times are shown in
 * the given IANA time zone (such as the firm's), or as written in UTC when none is given.
 */
export function itemTimeLabel(item, timeZone) {
  if (item?.kind === 'DEADLINE') return 'Due';
  if (!isTimed(item)) return 'All day';
  const start = clockOf(item.starts_at, timeZone);
  const end = clockOf(item.ends_at, timeZone);
  return end ? start + '–' + end : start;
}

/** '2026-11-16T14:30:00Z' -> 'Mon 16 Nov 2026, 9:30 AM' in the given time zone; '' when unusable. */
export function instantLabel(value, timeZone) {
  const raw = text(value);
  if (!timeOf(raw)) return longDay(raw);
  const zone = text(timeZone, 'UTC');
  let dateIso = raw.slice(0, 10);
  try {
    const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(raw);
    const instant = new Date(hasZone ? raw : raw + 'Z');
    if (!Number.isNaN(instant.getTime())) {
      const parts = new Intl.DateTimeFormat('en-CA', {
        timeZone: zone,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
      }).formatToParts(instant);
      const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
      dateIso = get('year') + '-' + get('month') + '-' + get('day');
    }
  } catch {
    // keep the written date
  }
  const day = longDay(dateIso) || longDay(raw);
  const clock = clockOf(raw, zone);
  return clock ? day + ', ' + clock : day;
}

/** '2026-12-07' -> 'Mon 7 Dec 2026'; '' when it is not a date. */
export function longDay(iso) {
  const date = parseIso(iso);
  if (!date) return '';
  const weekday = DAYS[date.getUTCDay()];
  const dayNum = date.getUTCDate();
  const monthName = MONTHS[date.getUTCMonth()];
  return [weekday, dayNum, monthName, date.getUTCFullYear()].join(' ');
}

const KEPT_LABELS = {
  completed: 'Kept: completed',
  complete: 'Kept: completed',
  manual: 'Kept: date set by hand',
  manual_override: 'Kept: date set by hand',
  overridden: 'Kept: date set by hand',
  set_by_hand: 'Kept: date set by hand',
  cancelled: 'Kept: cancelled',
  canceled: 'Kept: cancelled',
  unchanged: 'No change',
  no_change: 'No change',
  rule_not_applicable: 'Kept: rule no longer applies',
  not_applicable: 'Kept: rule no longer applies',
  rule_no_longer_applies: 'Kept: rule no longer applies',
};

/** Label for why a deadline kept its date. */
export function keptLabel(reason) {
  const key = text(reason).toLowerCase().replace(/[^a-z]+/g, '_').replace(/^_+|_+$/g, '');
  if (KEPT_LABELS[key]) return KEPT_LABELS[key];
  return key ? 'Kept: ' + key.replace(/_/g, ' ') : 'No change';
}

/** Rows for the cascade preview: moved deadlines first, then the ones that keep their date. */
export function cascadeRows(plan) {
  const moves = Array.isArray(plan?.moves) ? plan.moves : [];
  const kept = Array.isArray(plan?.kept) ? plan.kept : [];
  const rows = moves.map((move) => {
    const from = longDay(move?.old_due) || text(move?.old_due, '?');
    const to = longDay(move?.new_due) || text(move?.new_due, '?');
    return {
      id: text(move?.deadline_id),
      title: text(move?.title, '(untitled deadline)'),
      change: 'Moves ' + from + ' → ' + to,
      warning: move?.into_past ? 'Moves into the past' : '',
    };
  });
  for (const item of kept) {
    rows.push({
      id: text(item?.deadline_id),
      title: text(item?.title, '(untitled deadline)'),
      change: keptLabel(item?.reason),
      warning: '',
    });
  }
  return rows;
}
