// Pure helpers for Reports > Accounting sync (no DOM). Money stays in integer cents.

export const TARGETS = [
  { key: 'QBO', label: 'QuickBooks Online' },
  { key: 'XERO', label: 'Xero' },
];

const MONTH_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

export const DEMO_NOTE =
  'The accounting sync is simulated in the demo edition: nothing leaves this computer.';
export const CONFIRM_BODY =
  'This is a demo: nothing leaves this computer; the journal is recorded in the sync log.';

export function targetLabel(key) {
  const found = TARGETS.find((t) => t.key === String(key ?? '').toUpperCase());
  return found ? found.label : String(key ?? '');
}

export function postButtonLabel(key) {
  return 'Post to ' + targetLabel(key);
}

/** '2026-10' -> 'October 2026'; anything else is returned as text. */
export function monthLabel(month) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(month ?? ''));
  if (!match || Number(match[2]) < 1 || Number(match[2]) > 12) return String(month ?? '');
  return MONTH_NAMES[Number(match[2]) - 1] + ' ' + match[1];
}

/** '2026-10' -> {year: 2026, month: 10}. */
export function splitMonth(month) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(month ?? ''));
  if (!match) throw new RangeError('Not a month: ' + JSON.stringify(month));
  return { year: Number(match[1]), month: Number(match[2]) };
}

function shiftMonth(month, delta) {
  const { year, month: m } = splitMonth(month);
  const index = year * 12 + (m - 1) + delta;
  return String(Math.floor(index / 12)).padStart(4, '0') + '-' + String((index % 12) + 1).padStart(2, '0');
}

/** The month before the one containing todayIso. */
export function lastMonthOf(todayIso) {
  return shiftMonth(String(todayIso ?? '').slice(0, 7), -1);
}

function runMonth(run) {
  return String(run?.period_start ?? '').slice(0, 7);
}

/**
 * Months from the history start (18 months before the month of todayIso, or the earliest run if
 * earlier) to last month, newest first. Each is {month, label, posted, postedAt, runId, stateLabel}.
 * Only POSTED runs count as posted; a later run replaces an earlier one for the same month.
 */
export function buildMonthList(runs, todayIso, historyMonths = 18) {
  const last = lastMonthOf(todayIso);
  const posted = new Map();
  for (const run of runs ?? []) {
    if (String(run?.status ?? '').toUpperCase() !== 'POSTED') continue;
    const key = runMonth(run);
    if (/^\d{4}-\d{2}$/.test(key)) posted.set(key, run);
  }
  let first = shiftMonth(last, -(historyMonths - 1));
  for (const key of posted.keys()) if (key < first) first = key;
  const out = [];
  for (let month = last; month >= first; month = shiftMonth(month, -1)) {
    const run = posted.get(month) ?? null;
    out.push({
      month,
      label: monthLabel(month),
      posted: run !== null,
      postedAt: run ? run.posted_at ?? null : null,
      runId: run ? run.run_id ?? null : null,
      stateLabel: run ? 'Posted' : 'Not posted',
    });
  }
  return out;
}

/** '1234.50' -> 123450 (integer cents); '-1.5' -> -150. */
export function toCents(value) {
  const text = String(value ?? '').trim();
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(text);
  if (!match || (match[2] === '' && !match[3])) return 0;
  const fraction = (match[3] ?? '').padEnd(3, '0');
  let cents = Number(match[2] || '0') * 100 + Number(fraction.slice(0, 2));
  if (Number(fraction[2]) >= 5) cents += 1;
  return match[1] === '-' ? -cents : cents;
}

/** Sum debits and credits of preview lines in integer cents. */
export function journalTotals(lines) {
  let debits = 0;
  let credits = 0;
  for (const line of lines ?? []) {
    debits += toCents(line?.debit);
    credits += toCents(line?.credit);
  }
  return { debits, credits, balanced: debits === credits };
}

/** Format integer cents as a decimal string: 123450 -> '1234.50'. */
export function centsToDecimal(cents) {
  const abs = Math.abs(cents);
  return (cents < 0 ? '-' : '') + Math.floor(abs / 100) + '.' + String(abs % 100).padStart(2, '0');
}

/** Hide zero amounts in a journal cell: '0.00' -> ''. */
export function amountOrBlank(value) {
  return toCents(value) === 0 ? '' : String(value);
}
