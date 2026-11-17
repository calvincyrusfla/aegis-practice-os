// Pure helpers for the client portal (no DOM). Money stays a decimal string; sums use integer cents.

import { formatMoney } from '../format.js';

export const DEMO_BANNER = 'Demo client portal: fictional data, nothing is sent or charged';
export const SIGN_IN_LINK_SENT =
  'If that address belongs to an active portal account, a sign-in link is on its way. Check your email.';
export const CHECKOUT_UNAVAILABLE = 'Payment status is not available yet.';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** A display string that is never "null", "undefined" or "None"; blank values give the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  return out === '' || out === 'null' || out === 'undefined' || out === 'None' ? fallback : out;
}

/** '1234.5' -> '$1,234.50'; a missing or malformed value gives the fallback. */
export function money(value, fallback = '') {
  const raw = text(value);
  if (raw === '') return fallback;
  try {
    return formatMoney(raw);
  } catch {
    return fallback;
  }
}

/** '2026-12-07' -> 'Mon 7 Dec 2026'; a missing or invalid date gives the fallback. */
export function longDate(iso, fallback = '') {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(text(iso));
  if (!match) return fallback;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return fallback;
  return DAYS[date.getUTCDay()] + ' ' + day + ' ' + MONTHS[month - 1] + ' ' + year;
}

/** True for a real calendar date written YYYY-MM-DD. */
export function isIsoDate(value) {
  return longDate(value) !== '';
}

/** Local calendar date as YYYY-MM-DD. */
export function todayIso(date = new Date()) {
  return (
    date.getFullYear() +
    '-' +
    String(date.getMonth() + 1).padStart(2, '0') +
    '-' +
    String(date.getDate()).padStart(2, '0')
  );
}

function toCents(value) {
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(text(value));
  if (!match || (match[2] === '' && !match[3])) return 0n;
  const fraction = (match[3] ?? '').padEnd(2, '0').slice(0, 2);
  const cents = BigInt(match[2] || '0') * 100n + BigInt(fraction);
  return match[1] === '-' ? -cents : cents;
}

function fromCents(cents) {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  return (negative ? '-' : '') + (abs / 100n).toString() + '.' + (abs % 100n).toString().padStart(2, '0');
}

/** Sum decimal strings exactly: ['1.10', '2.20'] -> '3.30'. Missing values count as zero. */
export function sumMoney(values) {
  let total = 0n;
  for (const value of values ?? []) total += toCents(value);
  return fromCents(total);
}

/** True when the money string is more than zero. */
export function isPositive(value) {
  return toCents(value) > 0n;
}

/** Invoice rows that still have a balance to pay. */
export function openInvoices(rows) {
  return (rows ?? []).filter((row) => row && row.status === 'OPEN' && isPositive(row.balance));
}

/** Total of the open balances of a list of invoice rows, as a decimal string. */
export function openBalanceTotal(rows) {
  return sumMoney(openInvoices(rows).map((row) => row.balance));
}

/** 'Overdue by 1 day', 'Overdue by 12 days'; '' when not past due. */
export function overdueText(days) {
  const n = Number(days);
  if (!Number.isFinite(n) || n <= 0) return '';
  const whole = Math.floor(n);
  return 'Overdue by ' + whole + (whole === 1 ? ' day' : ' days');
}

/** Status label of an invoice row: 'Paid', 'Open', or 'Overdue by N days'. */
export function statusLabel(row) {
  const status = text(row?.status).toUpperCase();
  if (status === 'PAID') return 'Paid';
  if (status === 'OPEN') return overdueText(row?.days_past_due) || 'Open';
  return text(row?.status, 'Unknown');
}

/** CSS modifier for the status badge: 'paid', 'overdue' or 'open'. */
export function statusKind(row) {
  const status = text(row?.status).toUpperCase();
  if (status === 'PAID') return 'paid';
  if (status === 'OPEN' && overdueText(row?.days_past_due)) return 'overdue';
  return 'open';
}

export const INVOICE_FILTERS = [
  { value: 'OPEN', label: 'Open' },
  { value: 'PAID', label: 'Paid' },
  { value: 'ALL', label: 'All' },
];

/** A valid status filter for GET /portal/api/invoices (default OPEN). */
export function normalizeFilter(value) {
  const upper = text(value).toUpperCase();
  return INVOICE_FILTERS.some((f) => f.value === upper) ? upper : 'OPEN';
}

const METHODS = { CHECK: 'Check', CARD: 'Card', ACH: 'ACH', WIRE: 'Wire', CASH: 'Cash', OTHER: 'Other' };

/** 'CARD' -> 'Card'; an unknown method is shown in title case. */
export function methodLabel(method) {
  const raw = text(method);
  if (raw === '') return '';
  const upper = raw.toUpperCase();
  if (METHODS[upper]) return METHODS[upper];
  return upper
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((word) => word[0] + word.slice(1).toLowerCase())
    .join(' ');
}

/** 'Card, ref 1043' style description of how a payment was made. */
export function paymentMethodText(payment) {
  const method = methodLabel(payment?.method);
  const ref = text(payment?.reference_number);
  if (method && ref) return method + ' (ref ' + ref + ')';
  return method || (ref ? 'Ref ' + ref : '');
}

/** 'INV-1 ($500.00), INV-2 ($20.00)' for the invoices a payment paid. */
export function appliedText(payment) {
  const parts = [];
  for (const item of payment?.applied ?? []) {
    const number = text(item?.invoice_number, 'Invoice');
    const amount = money(item?.amount);
    parts.push(amount ? number + ' (' + amount + ')' : number);
  }
  return parts.join(', ');
}

/** Payment status label, e.g. 'Returned on Mon 7 Dec 2026'. */
export function paymentStatusText(payment) {
  const status = text(payment?.status).toUpperCase();
  if (status === 'RETURNED') {
    const when = longDate(payment?.returned_on);
    return when ? 'Returned on ' + when : 'Returned';
  }
  if (status === 'POSTED' || status === '') return status ? 'Posted' : '';
  return status[0] + status.slice(1).toLowerCase();
}

/** A rough email check before calling the API. */
export function validateEmail(value) {
  const email = text(value);
  if (email === '') return { ok: false, value: '', error: 'Enter your email address.' };
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return { ok: false, value: email, error: 'Enter a valid email address.' };
  }
  return { ok: true, value: email, error: '' };
}

/** The message of an API error body {code, message} (or FastAPI {detail}), else the fallback. */
export function errorMessage(body, fallback = 'Something went wrong. Please try again.') {
  if (body && typeof body === 'object') {
    const message = text(body.message);
    if (message) return message;
    if (typeof body.detail === 'string' && text(body.detail)) return text(body.detail);
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = text(body.detail[0]?.msg);
      if (first) return first;
    }
  }
  return fallback;
}

/** True when /health says this is the demo edition. */
export function isDemo(health) {
  return text(health?.edition).toLowerCase() === 'demo';
}

/**
 * Parse the portal location. Hash routes: #/signin/<token>, #/activate/<token>, #/, #/invoices,
 * #/invoices/<id>, #/payments, #/trust, #/checkout/<id>. The emailed invitation link
 * /portal/activate/<token> is accepted as a path too.
 * Returns {name, token?, id?}; name is one of signin, activate, invoices, invoice, payments, trust,
 * checkout, notfound.
 */
export function parseRoute(hash, pathname = '') {
  const pathMatch = /^\/portal\/activate\/([^/?#]+)\/?$/.exec(text(pathname));
  const rawHash = text(hash).replace(/^#/, '');
  if (pathMatch && (rawHash === '' || rawHash === '/')) {
    return { name: 'activate', token: decodeURIComponent(pathMatch[1]) };
  }
  const path = rawHash.split('?')[0];
  const parts = path.split('/').filter(Boolean).map((part) => {
    try {
      return decodeURIComponent(part);
    } catch {
      return part;
    }
  });
  if (parts.length === 0) return { name: 'invoices' };
  const [head, arg, extra] = parts;
  if (extra !== undefined) return { name: 'notfound' };
  if (head === 'signin' && arg) return { name: 'signin', token: arg };
  if (head === 'activate' && arg) return { name: 'activate', token: arg };
  if (head === 'invoices' && !arg) return { name: 'invoices' };
  if (head === 'invoices' && arg) return { name: 'invoice', id: arg };
  if (head === 'payments' && !arg) return { name: 'payments' };
  if (head === 'trust' && !arg) return { name: 'trust' };
  if (head === 'checkout' && arg) return { name: 'checkout', id: arg };
  return { name: 'notfound' };
}

/** The tab a route belongs to: 'invoices', 'payments', 'trust' or ''. */
export function tabForRoute(route) {
  const name = route?.name;
  if (name === 'invoices' || name === 'invoice' || name === 'checkout') return 'invoices';
  if (name === 'payments' || name === 'trust') return name;
  return '';
}

export const TABS = [
  { key: 'invoices', label: 'Invoices', href: '#/' },
  { key: 'payments', label: 'Payments', href: '#/payments' },
  { key: 'trust', label: 'Trust statements', href: '#/trust' },
];

/** API paths, with ids encoded. */
export function invoicePath(id) {
  return '/portal/api/invoices/' + encodeURIComponent(text(id));
}

export function invoicePdfPath(id) {
  return invoicePath(id) + '/pdf';
}

export function invoicesPath(filter) {
  return '/portal/api/invoices?status=' + normalizeFilter(filter);
}

export function trustPath(asOf) {
  const date = text(asOf);
  return '/portal/api/trust-statement' + (date ? '?as_of=' + encodeURIComponent(date) : '');
}

/** Rows to show for one trust statement entry: withdrawal/deposit shown as money or ''. */
export function trustEntryCells(entry) {
  return {
    date: longDate(entry?.entry_date),
    description: text(entry?.description),
    deposit: money(entry?.deposit),
    withdrawal: money(entry?.withdrawal),
    balance: money(entry?.balance),
  };
}

/** 'Mon 2 Nov 2026 to Fri 13 Nov 2026' for a statement period. */
export function periodText(from, asOf) {
  const start = longDate(from);
  const end = longDate(asOf);
  if (start && end) return start + ' to ' + end;
  return end ? 'As of ' + end : start;
}

/** '2025-0042 · Castellan lease review' */
export function matterLabel(item) {
  return [text(item?.matter_number), text(item?.matter_title)].filter(Boolean).join(' · ');
}
