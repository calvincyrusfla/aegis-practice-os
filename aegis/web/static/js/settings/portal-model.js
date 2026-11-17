// Pure helpers for Settings → Client portal (no DOM). Nothing here ever returns the text "null",
// "undefined" or "None". Instants are shown in the firm time zone passed in (IANA name).

import { formatMoney } from '../format.js';
import { instantLabel, longDay } from '../calendar/calendar-model.js';

export const PERMISSION = 'record_payments';
export const ACTIVITY_LIMIT = 100;
export const CHECKOUT_STATUSES = ['PENDING', 'SETTLED', 'FAILED', 'RETURNED'];

const ACCOUNT_STATUS = { INVITED: 'Invited', ACTIVE: 'Active', DISABLED: 'Disabled' };
const CHECKOUT_STATUS = { PENDING: 'Pending', SETTLED: 'Settled', FAILED: 'Failed', RETURNED: 'Returned' };
const METHODS = { CARD: 'Card', ACH: 'ACH bank transfer' };

/** Text for display: null, undefined and "null"/"undefined"/"None" become the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  return out === '' || out === 'null' || out === 'undefined' || out === 'None' ? fallback : out;
}

/** True when the permission list holds record_payments. */
export function canManage(permissions) {
  return Array.isArray(permissions) && permissions.includes(PERMISSION);
}

/** '1234.5' -> '$1,234.50'; '' when it is not money. */
export function money(value) {
  const raw = text(value);
  if (!raw) return '';
  try {
    return formatMoney(raw);
  } catch {
    return '';
  }
}

/** An ISO instant as 'Mon 7 Dec 2026, 9:30 AM' in the firm zone; '' when missing. */
export function when(iso, zone) {
  const raw = text(iso);
  if (!raw) return '';
  return text(instantLabel(raw, text(zone, 'UTC'))) || text(longDay(raw));
}

export function accountStatusLabel(status) {
  return ACCOUNT_STATUS[text(status).toUpperCase()] ?? text(status, 'Unknown');
}

export function checkoutStatusLabel(status) {
  return CHECKOUT_STATUS[text(status).toUpperCase()] ?? text(status, 'Unknown');
}

export function methodLabel(method) {
  return METHODS[text(method).toUpperCase()] ?? text(method, 'Unknown');
}

/** Status filter options, Pending first. */
export function checkoutStatusOptions() {
  return CHECKOUT_STATUSES.map((value) => ({ value, label: checkoutStatusLabel(value) }));
}

function idPart(value) {
  return encodeURIComponent(text(value));
}

export function accountsPath() {
  return '/api/portal-accounts';
}

export function disablePath(accountId) {
  return '/api/portal-accounts/' + idPart(accountId) + '/disable';
}

export function openAsClientPath(accountId) {
  return '/api/portal-accounts/' + idPart(accountId) + '/open-as-client';
}

/** '/api/portal-activity?limit=100' plus client_id when one is chosen. */
export function activityPath(clientId, limit = ACTIVITY_LIMIT) {
  const n = Math.min(1000, Math.max(1, Math.floor(Number(limit)) || ACTIVITY_LIMIT));
  const params = [];
  if (text(clientId)) params.push('client_id=' + idPart(clientId));
  params.push('limit=' + n);
  return '/api/portal-activity?' + params.join('&');
}

/** '/api/checkouts?status=PENDING'; an unknown status falls back to PENDING. */
export function checkoutsPath(status) {
  const upper = text(status).toUpperCase();
  const value = CHECKOUT_STATUSES.includes(upper) ? upper : 'PENDING';
  return '/api/checkouts?status=' + value;
}

/** settle, fail or return. */
export function checkoutActionPath(checkoutId, action) {
  return '/api/checkouts/' + idPart(checkoutId) + '/' + action;
}

/** A same-site path such as '/portal/#/signin/abc' or '' (never another site or a script URL). */
export function localUrl(url) {
  const raw = text(url);
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) return '';
  return raw;
}

/** The error's API message, or the fallback. */
export function errorMessage(error, fallback = 'Something went wrong. Try again.') {
  return text(error?.message, fallback);
}

/** Safe row fields for the accounts table. */
export function accountRow(account, zone) {
  const status = text(account?.status).toUpperCase();
  return {
    id: text(account?.account_id),
    clientId: text(account?.client_id),
    client: text(account?.client_name, 'Unknown client'),
    contact: text(account?.display_name, 'Unnamed contact'),
    email: text(account?.email),
    status,
    statusLabel: accountStatusLabel(status),
    invited: when(account?.invited_at, zone) || 'Not yet',
    activated: when(account?.activated_at, zone) || 'Not yet',
    lastSignIn: when(account?.last_sign_in_at, zone) || 'Never',
  };
}

/** Which buttons an account row gets. */
export function accountActions(account, { canManage: allowed = false, isDemo = false } = {}) {
  const status = text(account?.status).toUpperCase();
  return {
    disable: Boolean(allowed) && status !== 'DISABLED' && Boolean(text(account?.account_id)),
    openAsClient: Boolean(allowed) && Boolean(isDemo) && status === 'ACTIVE',
  };
}

/** Client id -> name from lists of {id|client_id, name|client_name}. */
export function clientNames(...lists) {
  return new Map(clientOptions(...lists).map((o) => [o.value, o.label]));
}

/** Safe row fields for the activity table; names maps client ids to names (ActivityRow has only the id). */
export function activityRow(row, zone, names = new Map()) {
  const clientId = text(row?.client_id);
  return {
    id: text(row?.activity_id),
    when: when(row?.occurred_at, zone),
    client: text(row?.client_name) || text(names.get?.(clientId)) || 'Unknown client',
    account: text(row?.account_name, 'Unknown account'),
    label: text(row?.label, 'Activity'),
  };
}

/** Safe row fields for the online payments table. */
export function checkoutRow(checkout, zone) {
  const status = text(checkout?.status).toUpperCase();
  const fee = money(checkout?.fee_amount);
  return {
    id: text(checkout?.checkout_id),
    started: when(checkout?.started_at, zone),
    client: text(checkout?.client_name, 'Unknown client'),
    method: methodLabel(checkout?.method),
    amount: money(checkout?.amount),
    fee: fee || '—',
    status,
    statusLabel: checkoutStatusLabel(status),
    decidedBy: text(checkout?.decided_by_name) || (status === 'PENDING' ? 'Not yet' : '—'),
    decidedAt: when(checkout?.decided_at, zone),
    reason: text(checkout?.failure_reason),
    invoices: (Array.isArray(checkout?.invoices) ? checkout.invoices : [])
      .map((item) => text(item?.invoice_number))
      .filter(Boolean)
      .join(', '),
  };
}

/** Actions for a checkout: Pending → settle and fail; Settled → return; none without permission. */
export function checkoutActions(checkout, permissions) {
  if (!canManage(permissions)) return [];
  const status = text(checkout?.status).toUpperCase();
  if (status === 'PENDING') return ['settle', 'fail'];
  if (status === 'SETTLED') return ['return'];
  return [];
}

const ACTION_TEXT = {
  settle: {
    label: 'Settle',
    title: 'Settle this payment?',
    confirm: 'Settle',
    needsReason: false,
    done: 'Payment settled and posted to the client’s invoices.',
  },
  fail: {
    label: 'Fail',
    title: 'Mark this payment as failed?',
    confirm: 'Mark as failed',
    needsReason: true,
    done: 'Payment marked as failed. Nothing was posted.',
  },
  return: {
    label: 'Return',
    title: 'Return this payment?',
    confirm: 'Return payment',
    needsReason: true,
    done: 'Payment returned and the A/R payment reversed.',
  },
};

/** Labels, confirm text and the success message for a checkout action. */
export function actionText(action, row = {}) {
  const base = ACTION_TEXT[action];
  if (!base) return null;
  const amount = text(row.amount, 'this amount');
  const client = text(row.client, 'the client');
  const bodies = {
    settle: 'Posts an A/R payment of ' + amount + ' from ' + client + ', dated today, to its invoices.',
    fail: 'The payment of ' + amount + ' from ' + client + ' is declined. Nothing is posted.',
    return: 'Reverses the settled payment of ' + amount + ' from ' + client + ', dated today.',
  };
  return { ...base, body: bodies[action] };
}

/** Clients for a picker, merged from several lists of {id|client_id, name|client_name}, by name. */
export function clientOptions(...lists) {
  const byId = new Map();
  for (const list of lists) {
    for (const item of Array.isArray(list) ? list : []) {
      const id = text(item?.id) || text(item?.client_id);
      const name = text(item?.name) || text(item?.client_name);
      if (id && name && !byId.has(id)) byId.set(id, name);
    }
  }
  return [...byId.entries()]
    .map(([value, label]) => ({ value, label }))
    .sort((a, b) => a.label.localeCompare(b.label) || a.value.localeCompare(b.value));
}

/**
 * Contacts with an email for one client, as [{value: contact_id, label}], by name. Contacts come
 * from lists of {contact_id, client_id, display_name|full_name|name, email}.
 */
export function contactOptions(clientId, ...lists) {
  const wanted = text(clientId);
  if (!wanted) return [];
  const byId = new Map();
  for (const list of lists) {
    for (const item of Array.isArray(list) ? list : []) {
      const id = text(item?.contact_id);
      const email = text(item?.email);
      if (!id || !email || text(item?.client_id) !== wanted || byId.has(id)) continue;
      const name = text(item?.display_name) || text(item?.full_name) || text(item?.name) || email;
      byId.set(id, { value: id, name, label: name === email ? email : name + ' (' + email + ')' });
    }
  }
  return [...byId.values()]
    .sort((a, b) => a.name.localeCompare(b.name) || a.value.localeCompare(b.value))
    .map(({ value, label }) => ({ value, label }));
}

/** "YYYY-MM-DD" of today in the firm zone (falls back to UTC). */
export function todayIn(zone, now = new Date()) {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: text(zone, 'UTC'),
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(now);
    const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
    return get('year') + '-' + get('month') + '-' + get('day');
  } catch {
    return now.toISOString().slice(0, 10);
  }
}
