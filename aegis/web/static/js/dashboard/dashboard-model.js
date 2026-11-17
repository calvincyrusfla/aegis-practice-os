// Pure logic for the firm dashboard (no DOM): bucket order and widths for the A/R bar, tile order by
// role, labels and plain-text formatting that never shows "null", "undefined" or "None".

import { formatHours } from '../format.js';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** A/R age buckets, youngest first. */
export const BUCKETS = ['0-30', '31-60', '61-90', '91-120', '120+'];

export const BUCKET_LABELS = {
  '0-30': '0–30 days',
  '31-60': '31–60 days',
  '61-90': '61–90 days',
  '91-120': '91–120 days',
  '120+': 'Over 120 days',
};

/** Every tile the API may send, in the default order. */
export const TILE_KEYS = [
  'ar_aging',
  'unbilled',
  'realization',
  'trust',
  'bill_run',
  'deadlines',
  'conflicts',
  'portal',
  'my_day',
];

export const TILES = {
  ar_aging: {
    title: 'A/R by age',
    explain: 'Money clients owe the firm, by how long the invoices have been open.',
    href: '#/billing',
  },
  unbilled: {
    title: 'Ready to bill',
    explain: 'Hourly time recorded but not yet on an invoice.',
    href: '#/time',
  },
  realization: {
    title: 'Realization',
    explain: 'How much of the standard value of the work was billed, and how much of that was collected.',
    href: '#/reports',
  },
  trust: {
    title: 'Trust',
    explain: 'Client money held in trust, with retainers below their minimum.',
    href: '#/trust',
  },
  bill_run: {
    title: 'Bill run',
    explain: 'The open bill run and where its pre-bills stand.',
    href: '#/billing',
  },
  deadlines: {
    title: 'Deadlines',
    explain: 'Deadlines that have passed and those due in the next 7 days.',
    href: '#/calendar/deadlines',
  },
  conflicts: {
    title: 'Conflicts',
    explain: 'Prospects with conflict hits still to resolve.',
    href: '#/intake',
  },
  portal: {
    title: 'Portal activity',
    explain: 'What clients did recently in the client portal.',
    href: '#/settings',
  },
  my_day: {
    title: 'My day',
    explain: 'Your draft time, open suggestions and running timer.',
    href: '#/review',
  },
};

// Tiles a role looks at first; the rest follow in the default order.
const LEADS = [
  ['view_firm_financials', ['ar_aging', 'unbilled', 'realization']],
  ['review_prebills', ['bill_run']],
  ['view_trust', ['trust']],
  ['manage_conflicts', ['conflicts']],
  ['record_payments', ['portal']],
];

/**
 * The keys of the tiles to draw, in order. Only keys present in `tiles` are returned (a bill run of
 * null is present: it means no run is open). People who record time but do not see the firm's
 * financials get My day and Deadlines first.
 */
export function tileOrder(tiles, permissions = []) {
  const present = TILE_KEYS.filter((key) => tiles && Object.hasOwn(tiles, key) && tiles[key] !== undefined);
  const held = new Set(permissions ?? []);
  const lead = [];
  if (held.has('record_time') && !held.has('view_firm_financials')) lead.push('my_day', 'deadlines');
  for (const [permission, keys] of LEADS) {
    if (held.has(permission)) lead.push(...keys);
  }
  const ordered = [];
  for (const key of [...lead, ...TILE_KEYS]) {
    if (present.includes(key) && !ordered.includes(key)) ordered.push(key);
  }
  return ordered;
}

/** Text of a value, or the fallback for null, undefined, empty and "None". */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  if (out === '' || out === 'None' || out === 'null' || out === 'undefined') return fallback;
  return out;
}

/** Decimal string -> whole cents as a BigInt (half away from zero), or null when it is not money. */
export function toCents(value) {
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(text(value));
  if (!match || (match[2] === '' && !match[3])) return null;
  const fraction = (match[3] ?? '').padEnd(3, '0');
  let cents = BigInt(match[2] || '0') * 100n + BigInt(fraction.slice(0, 2));
  if (Number(fraction[2]) >= 5) cents += 1n;
  return match[1] === '-' ? -cents : cents;
}

function groupThousands(digits) {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

/** '1234.56' -> '$1,235'; '-12.4' -> '-$12'; anything else -> the fallback. */
export function moneyWhole(value, fallback = '$0') {
  const cents = toCents(value);
  if (cents === null) return fallback;
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  const dollars = (abs + 50n) / 100n;
  const sign = negative && dollars !== 0n ? '-' : '';
  return sign + '$' + groupThousands(dollars.toString());
}

/**
 * The A/R bar: the five buckets in order with their amount and their share of the total, as
 * percentages with one decimal that add up to 100 (0 everywhere when nothing is owed).
 */
export function agingBar(buckets) {
  const byKey = new Map();
  for (const b of Array.isArray(buckets) ? buckets : []) byKey.set(text(b?.bucket), b);
  const rows = BUCKETS.map((bucket) => {
    const found = byKey.get(bucket);
    const cents = toCents(found?.amount) ?? 0n;
    const count = Number.isInteger(found?.count) ? found.count : 0;
    return { bucket, label: BUCKET_LABELS[bucket], amount: found?.amount ?? '0', cents, count, pct: 0 };
  });
  const total = rows.reduce((sum, row) => sum + (row.cents > 0n ? row.cents : 0n), 0n);
  if (total === 0n) return rows.map(({ cents, ...row }) => row);
  // Largest-remainder rounding to tenths of a percent so the widths add up to exactly 100.
  const shares = rows.map((row) => {
    const scaled = (row.cents > 0n ? row.cents : 0n) * 1000n;
    return { tenths: Number(scaled / total), rest: Number(scaled % total) };
  });
  let left = 1000 - shares.reduce((sum, s) => sum + s.tenths, 0);
  const byRest = shares.map((s, i) => i).sort((a, b) => shares[b].rest - shares[a].rest);
  for (const i of byRest) {
    if (left <= 0) break;
    if (shares[i].rest > 0) {
      shares[i].tenths += 1;
      left -= 1;
    }
  }
  return rows.map(({ cents, ...row }, i) => ({ ...row, pct: shares[i].tenths / 10 }));
}

/** 87.456 or '87.456' -> '87.5%'; nothing -> 'Not available'. */
export function percentText(value) {
  if (value === null || value === undefined || text(value) === '') return 'Not available';
  const number = Number(value);
  if (!Number.isFinite(number)) return 'Not available';
  return (Math.round(number * 10) / 10).toFixed(1) + '%';
}

/** Whole minutes -> '2.50 hours'; '1.00 hour'; nothing -> '0.00 hours'. */
export function hoursText(minutes) {
  const whole = Number.isInteger(minutes) ? minutes : 0;
  const hours = formatHours(whole);
  return hours + (hours === '1.00' ? ' hour' : ' hours');
}

/** The line under "Ready to bill" for time on matters that are not billed by the hour. */
export function trackedText(minutes) {
  return (
    'Tracked on flat-fee, contingency and pro bono matters: ' + hoursText(minutes) +
    ' (not billed by the hour)'
  );
}

function parseIso(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(text(iso));
  if (!match) return null;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  if (date.getUTCMonth() !== Number(match[2]) - 1 || date.getUTCDate() !== Number(match[3])) return null;
  return date;
}

/** '2026-12-07' -> 'Mon 7 Dec 2026'; anything else -> the fallback. */
export function longDay(iso, fallback = '') {
  const date = parseIso(iso);
  if (!date) return fallback;
  return DAYS[date.getUTCDay()] + ' ' + date.getUTCDate() + ' ' + MONTHS[date.getUTCMonth()] + ' ' +
    date.getUTCFullYear();
}

/** The realization period: 'Sat 1 Nov 2025 to Sat 31 Oct 2026', or '' when unknown. */
export function periodText(from, to) {
  const a = longDay(from);
  const b = longDay(to);
  if (a && b) return a + ' to ' + b;
  return a || b;
}

/** 'IN_REVIEW' -> 'In review'. */
export function stateLabel(state) {
  const raw = text(state).replace(/_/g, ' ').toLowerCase();
  if (!raw) return 'Unknown';
  return raw[0].toUpperCase() + raw.slice(1);
}

/** Verification badge for a dashboard deadline. */
export function verificationBadge(status) {
  const value = text(status).toUpperCase();
  if (value === 'VERIFIED') return { label: 'Verified', tone: 'good' };
  if (value === 'DISPUTED') return { label: 'Disputed', tone: 'critical' };
  return { label: 'Unverified', tone: 'gold' };
}

/** '1 item' / '3 items'. */
export function countText(count, one, many = one + 's') {
  const n = Number.isInteger(count) ? count : 0;
  return n + ' ' + (n === 1 ? one : many);
}
