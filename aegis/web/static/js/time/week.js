// Pure week logic for the Time sheet (no DOM). Dates are ISO strings 'YYYY-MM-DD'; time is whole minutes.

const DAY_MS = 86400000;

function toUtc(value) {
  if (value instanceof Date) return Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ''));
  if (!match) throw new TypeError('Expected an ISO date such as "2026-11-13", not ' + JSON.stringify(value));
  return Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

function toIso(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

/** The Monday of the week containing the date. */
export function weekStart(date) {
  const ms = toUtc(date);
  const dow = new Date(ms).getUTCDay(); // 0 = Sunday
  return toIso(ms - ((dow + 6) % 7) * DAY_MS);
}

/** Seven ISO dates, Monday to Sunday. */
export function weekDays(start) {
  const ms = toUtc(start);
  return Array.from({ length: 7 }, (_, i) => toIso(ms + i * DAY_MS));
}

/** Move a week start by n weeks (negative goes back). */
export function shiftWeek(start, n) {
  return toIso(toUtc(start) + n * 7 * DAY_MS);
}

/** Round (num / den) half up using integers only. */
function divRound(num, den) {
  return Math.floor((num * 2 + den) / (den * 2));
}

/**
 * Text to whole minutes: '1.5' or '1.5h' hours, '45m' minutes, '1:30' hours:minutes.
 * Returns null when the text is not a duration. Decimal hours are read as digits, not floats.
 */
export function parseDuration(text) {
  const value = String(text ?? '').trim().toLowerCase();
  if (value === '') return null;
  let match = /^(\d+)m$/.exec(value);
  if (match) return Number(match[1]);
  match = /^(\d+):([0-5]\d)$/.exec(value);
  if (match) return Number(match[1]) * 60 + Number(match[2]);
  match = /^(\d*)(?:\.(\d{1,2}))?h?$/.exec(value);
  if (match && (match[1] !== '' || match[2] !== undefined)) {
    const fraction = match[2] ?? '';
    const scale = 10 ** fraction.length;
    const units = Number(match[1] || '0') * scale + Number(fraction || '0');
    return divRound(units * 60, scale);
  }
  return null;
}

/** {date: entries}, each day keeping the order the server sent (created order). */
export function groupByDay(entries) {
  const groups = {};
  for (const entry of entries ?? []) {
    (groups[entry.entry_date] ??= []).push(entry);
  }
  return groups;
}

/** Minutes for a day: actual, billable, released (billable not in DRAFT) and draft (billable in DRAFT). */
export function dayTotals(entries) {
  const totals = { actual: 0, billable: 0, released: 0, draft: 0 };
  for (const entry of entries ?? []) {
    const actual = entry.actual_minutes ?? 0;
    const billable = entry.billable_minutes ?? 0;
    totals.actual += actual;
    totals.billable += billable;
    if (entry.status === 'DRAFT') totals.draft += billable;
    else totals.released += billable;
  }
  return totals;
}

/** Count flags by severity. */
export function flagSummary(flags) {
  const summary = { block: 0, warn: 0, adjust: 0 };
  for (const flag of flags ?? []) {
    const key = String(flag.severity ?? '').toLowerCase();
    if (key in summary) summary[key] += 1;
  }
  return summary;
}

/** A draft can be released when it has no BLOCK flag, or it carries an override reason. */
export function canRelease(entry) {
  if (!entry || entry.status !== 'DRAFT') return false;
  const blocks = (entry.guideline_flags ?? []).filter((f) => f.severity === 'BLOCK');
  if (blocks.length === 0) return true;
  return blocks.every((f) => f.overridden === true) || Boolean(entry.override_reason);
}
