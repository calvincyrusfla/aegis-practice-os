// Pure logic for the pay-online dialog and the simulated checkout page (no DOM).
// Money is handled in whole cents with integer arithmetic, never floating point.

export const METHODS = [
  { value: 'CARD', label: 'Card' },
  { value: 'ACH', label: 'Bank transfer (ACH)' },
];

export const FEE_NOTE = 'The firm pays the processing fee; you are credited the full amount.';
export const DEMO_NOTE =
  'This is the simulated checkout. In the demo, the presenter decides what the payment processor does.';
export const DEFAULT_FAIL_REASON = 'Card declined';
export const DEFAULT_RETURN_REASON = 'ACH returned: insufficient funds';

/** Trimmed text; null, undefined, 'null', 'undefined' and 'None' give the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const s = String(value).trim();
  return s === '' || s === 'null' || s === 'undefined' || s === 'None' ? fallback : s;
}

/** '12.5' -> 1250; '1,234.56' -> 123456; anything else (or zero decimals > 2) -> null. */
export function toCents(value) {
  const s = text(value).replace(/,/g, '').replace(/^\$/, '');
  const m = /^(\d*)(?:\.(\d{0,2}))?$/.exec(s);
  if (!m || (m[1] === '' && !m[2])) return null;
  return Number(m[1] || '0') * 100 + Number((m[2] ?? '').padEnd(2, '0'));
}

/** 123456 -> '1234.56' (the form the API expects). */
export function centsToString(cents) {
  const n = Math.round(cents);
  const sign = n < 0 ? '-' : '';
  const abs = Math.abs(n);
  return sign + Math.floor(abs / 100) + '.' + String(abs % 100).padStart(2, '0');
}

/** $1,234.56 from cents. */
export function moneyFromCents(cents) {
  const [whole, rest] = centsToString(Math.abs(cents)).split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return (cents < 0 ? '-' : '') + '$' + grouped + '.' + rest;
}

function roundDiv(numerator, denominator) {
  return Math.floor((numerator * 2 + denominator) / (denominator * 2)); // half up
}

/** Processing fee in cents: CARD 2.9% + $0.30, ACH 0.8% capped at $5.00. Null if not payable. */
export function feeCents(method, amountCents) {
  if (!Number.isFinite(amountCents) || amountCents <= 0) return null;
  const code = text(method).toUpperCase();
  if (code === 'CARD') return roundDiv(amountCents * 29, 1000) + 30;
  if (code === 'ACH') return Math.min(roundDiv(amountCents * 8, 1000), 500);
  return null;
}

/** Fee as a decimal string ('3.20') for a method and an amount string or number of dollars. */
export function fee(method, amount) {
  const cents = typeof amount === 'number' ? Math.round(amount * 100) : toCents(amount);
  const result = cents === null ? null : feeCents(method, cents);
  return result === null ? null : centsToString(result);
}

const STATUS_LABELS = {
  PENDING: 'Pending',
  SETTLED: 'Settled',
  FAILED: 'Failed',
  RETURNED: 'Returned',
};

export function statusLabel(status, reason = '') {
  const label = STATUS_LABELS[text(status).toUpperCase()] ?? 'Unknown';
  const why = text(reason);
  return label === 'Failed' && why ? 'Failed: ' + why : label;
}

export function methodLabel(method) {
  return METHODS.find((m) => m.value === text(method).toUpperCase())?.label ?? 'Unknown';
}

/**
 * rows: [{invoice_id, balance, selected, amount}] (strings). Returns
 * {ok, error, allocations: [{invoice_id, amount}], totalCents}.
 */
export function validateAllocations(rows) {
  const chosen = (rows ?? []).filter((r) => r.selected);
  if (chosen.length === 0) {
    return { ok: false, error: 'Choose at least one invoice to pay.', allocations: [], totalCents: 0 };
  }
  const allocations = [];
  let totalCents = 0;
  for (const row of chosen) {
    const cents = toCents(row.amount);
    const balance = toCents(row.balance);
    const name = text(row.invoice_number, 'an invoice');
    if (cents === null || cents <= 0) {
      const msg = 'Enter an amount above zero for ' + name + '.';
      return { ok: false, error: msg, allocations: [], totalCents: 0 };
    }
    if (balance !== null && cents > balance) {
      const msg = 'The amount for ' + name + ' is more than its balance of ' + moneyFromCents(balance) + '.';
      return { ok: false, error: msg, allocations: [], totalCents: 0 };
    }
    allocations.push({ invoice_id: row.invoice_id, amount: centsToString(cents) });
    totalCents += cents;
  }
  return { ok: true, error: '', allocations, totalCents };
}

/** Date like 'Mon 7 Dec 2026' from an ISO date or instant (calendar date only). */
export function longDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text(iso));
  if (!m) return '';
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const day = days[d.getUTCDay()] + ' ' + d.getUTCDate();
  return day + ' ' + months[d.getUTCMonth()] + ' ' + d.getUTCFullYear();
}

/** Which presenter buttons apply to a status. */
export function presenterActions(status) {
  const s = text(status).toUpperCase();
  return { settle: s === 'PENDING', fail: s === 'PENDING', return: s === 'SETTLED' };
}
