// Pure helpers for the Receivables tab (js/billing/receivables-panel.js). No DOM, no network.
// Money arrives as decimal strings ("1234.50") and is added in integer cents (BigInt), never floating point.

import { centsToString, toCents } from './board-model.js';
import { formatMoney } from '../format.js';

/** Aging buckets in the order the API sends them (docs/api-ar.md). */
export const AGING_BUCKETS = ['0-30', '31-60', '61-90', '91-120', 'over 120'];

export const BUCKET_LABELS = {
  '0-30': '0-30',
  '31-60': '31-60',
  '61-90': '61-90',
  '91-120': '91-120',
  'over 120': 'Over 120',
};

/** Payment methods for the Record payment dialog: [{value, label}]. */
export const PAYMENT_METHODS = [
  { value: 'CHECK', label: 'Check' },
  { value: 'ACH', label: 'ACH' },
  { value: 'WIRE', label: 'Wire' },
  { value: 'CARD', label: 'Card' },
  { value: 'CASH', label: 'Cash' },
];

/** 'over 120' -> 'Over 120'; null -> ''. */
export function bucketLabel(bucket) {
  if (bucket === null || bucket === undefined) return '';
  return Object.hasOwn(BUCKET_LABELS, bucket) ? BUCKET_LABELS[bucket] : String(bucket);
}

/** Cents of a decimal string, or null when it is empty or not a number. Accepts "$1,200.50". */
export function parseCents(value) {
  const text = String(value ?? '')
    .trim()
    .replace(/^\$/, '')
    .replace(/,/g, '');
  if (text === '') return null;
  try {
    return toCents(text);
  } catch {
    return null;
  }
}

function centsOf(value) {
  return parseCents(value) ?? 0n;
}

function compareText(a, b) {
  const x = String(a ?? '').toLowerCase();
  const y = String(b ?? '').toLowerCase();
  if (x < y) return -1;
  if (x > y) return 1;
  return 0;
}

/** A copy of the aging rows sorted by 'client' (name) or 'total', dir 'asc' or 'desc'. Ties go by client name. */
export function sortAging(rows, key = 'client', dir = 'asc') {
  const sign = dir === 'desc' ? -1 : 1;
  return [...(rows ?? [])].sort((a, b) => {
    let result = 0;
    if (key === 'total') {
      const x = centsOf(a.total);
      const y = centsOf(b.total);
      result = x < y ? -1 : x > y ? 1 : 0;
    } else {
      result = compareText(a.client_name, b.client_name);
    }
    if (result === 0 && key === 'total') return compareText(a.client_name, b.client_name);
    return result * sign;
  });
}

/** Clicking a sort header: the same key flips the direction; a new key starts asc for client, desc for total. */
export function nextSort(current, key) {
  if (current && current.key === key) return { key, dir: current.dir === 'asc' ? 'desc' : 'asc' };
  return { key, dir: key === 'total' ? 'desc' : 'asc' };
}

/** Open items oldest first: earliest invoice date, then invoice number (as the server does). */
export function oldestOrder(items) {
  return [...(items ?? [])].sort(
    (a, b) => compareText(a.invoice_date, b.invoice_date) || compareText(a.invoice_number, b.invoice_number),
  );
}

/**
 * Spread amount over the items oldest first, min(remaining, balance) each.
 * -> {allocations: [{invoice_id, amount}] (only positive amounts), unapplied}. Amounts are decimal strings.
 */
export function oldestFirst(amount, items) {
  let remaining = parseCents(amount) ?? 0n;
  if (remaining < 0n) remaining = 0n;
  const allocations = [];
  for (const item of oldestOrder(items)) {
    if (remaining <= 0n) break;
    const balance = centsOf(item.balance);
    if (balance <= 0n) continue;
    const take = remaining < balance ? remaining : balance;
    allocations.push({ invoice_id: item.invoice_id, amount: centsToString(take) });
    remaining -= take;
  }
  return { allocations, unapplied: centsToString(remaining) };
}

/** {applied, unapplied} as decimal strings; unapplied is negative when allocations exceed the amount. */
export function allocationSummary(amount, allocations) {
  let applied = 0n;
  for (const allocation of allocations ?? []) applied += parseCents(allocation.amount) ?? 0n;
  const total = parseCents(amount) ?? 0n;
  return { applied: centsToString(applied), unapplied: centsToString(total - applied) };
}

/**
 * Problems with a payment's allocations, as messages for the dialog (empty when it can be posted).
 * amount: the payment amount text; allocations: [{invoice_id, amount}]; items: the client's open items.
 */
export function validateAllocations(amount, allocations, items) {
  const messages = [];
  const total = parseCents(amount);
  if (total === null) messages.push('Enter the payment amount.');
  else if (total <= 0n) messages.push('The payment amount must be more than $0.00.');
  const byId = new Map((items ?? []).map((item) => [item.invoice_id, item]));
  let applied = 0n;
  for (const allocation of allocations ?? []) {
    const text = String(allocation.amount ?? '').trim();
    if (text === '') continue;
    const item = byId.get(allocation.invoice_id);
    const label = item?.invoice_number ? 'invoice ' + item.invoice_number : 'an invoice';
    const cents = parseCents(text);
    if (cents === null) {
      messages.push('The amount for ' + label + ' is not a number.');
      continue;
    }
    if (cents < 0n) {
      messages.push('The amount for ' + label + ' cannot be negative.');
      continue;
    }
    if (!item) {
      messages.push('An allocation names an invoice that is not open for this client.');
      continue;
    }
    if (cents > centsOf(item.balance)) {
      messages.push(
        'The amount for ' + label + ' is more than its balance of ' + formatMoney(centsToString(centsOf(item.balance))) + '.',
      );
    }
    applied += cents;
  }
  if (total !== null && total > 0n && applied > total) {
    messages.push(
      'The allocations add up to ' +
        formatMoney(centsToString(applied)) +
        ', more than the payment of ' +
        formatMoney(centsToString(total)) +
        '.',
    );
  }
  return messages;
}

/** Allocations to post: positive amounts only, normalised to two decimals. */
export function postableAllocations(allocations) {
  const out = [];
  for (const allocation of allocations ?? []) {
    const cents = parseCents(allocation.amount);
    if (cents !== null && cents > 0n) out.push({ invoice_id: allocation.invoice_id, amount: centsToString(cents) });
  }
  return out;
}

/** The success toast for POST /api/ar/payments: 'Payment recorded: $60.00 applied, $40.00 unapplied'. */
export function paymentMessage(response) {
  let applied = 0n;
  for (const application of response?.applications ?? []) applied += centsOf(application.amount);
  const unapplied = centsOf(response?.unapplied);
  return (
    'Payment recorded: ' +
    formatMoney(centsToString(applied)) +
    ' applied, ' +
    formatMoney(centsToString(unapplied)) +
    ' unapplied'
  );
}

/** Days overdue for display: a positive whole number, or '' when not overdue or unknown. */
export function overdueText(days) {
  const value = Number(days);
  if (days === null || days === undefined || !Number.isFinite(value) || value <= 0) return '';
  return String(Math.trunc(value));
}
