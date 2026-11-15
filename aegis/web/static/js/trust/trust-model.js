// Pure logic for the Trust section: money in integer cents, available amounts, the evergreen minimum,
// ledger row formatting, form validation, the self-approval check and the URL hash. No DOM here.

import { centsToString, toCents } from '../billing/board-model.js';

export const EVERGREEN_MINIMUM_CENTS = 500000n; // 5,000.00

export const TABS = ['balances', 'approvals', 'reconciliation'];

export const DEPOSIT_METHODS = ['CHECK', 'ACH', 'WIRE', 'CARD', 'CASH', 'INTERNAL'];

export const REQUEST_TYPES = ['DISBURSEMENT', 'REFUND', 'TRANSFER_OUT'];

export const REQUEST_TYPE_LABELS = {
  DISBURSEMENT: 'Disbursement',
  REFUND: 'Refund',
  TRANSFER_OUT: 'Transfer out',
};

export const ENTRY_LABELS = {
  DEPOSIT: 'Deposit',
  DISBURSEMENT: 'Disbursement',
  REFUND: 'Refund',
  TRANSFER_OUT: 'Transfer out',
  TRANSFER_IN: 'Transfer in',
  INVOICE_APPLICATION: 'Applied to invoice',
  REVERSAL: 'Reversal',
};

/** Cents from a money string, or null when it is not a plain amount. */
export function parseCents(value) {
  const text = String(value ?? '').trim();
  if (!/^\d+(\.\d{1,2})?$|^\.\d{1,2}$/.test(text)) return null;
  try {
    return toCents(text);
  } catch {
    return null;
  }
}

/** available = cleared - pending, as a two-place string (rule: deposits are usable only once cleared). */
export function availableAmount(cleared, pending) {
  return centsToString(toCents(cleared ?? '0') - toCents(pending ?? '0'));
}

/**
 * True for an evergreen matter whose cleared balance is under 5,000.00. Only cleared money can be used,
 * so an uncleared check does not count towards the minimum.
 */
export function isBelowMinimum(matter) {
  if (!matter || !matter.evergreen) return false;
  if (matter.cleared_balance === null || matter.cleared_balance === undefined) return false;
  try {
    return toCents(matter.cleared_balance) < EVERGREEN_MINIMUM_CENTS;
  } catch {
    return false;
  }
}

/** A value as display text, or '' when it is missing: null, undefined, blank, 'None' or 'null'. */
export function presentText(value) {
  if (value === null || value === undefined) return '';
  const text = String(value).trim();
  return text === '' || text === 'None' || text === 'null' || text === 'undefined' ? '' : text;
}

/** The present parts joined with sep; missing parts are left out. */
export function joinPresent(parts, sep = ' — ') {
  return (parts ?? []).map(presentText).filter(Boolean).join(sep);
}

/** The ledger's Who / what text: payor or payee, memo and reference, skipping the missing ones. */
export function whoText(entry) {
  const reference = presentText(entry?.reference);
  return joinPresent([entry?.payor_payee, entry?.memo, reference ? 'Ref ' + reference : '']);
}

/** Matters of one bank account, or all of them when accountId is empty. */
export function filterMatters(matters, accountId) {
  const list = Array.isArray(matters) ? matters : [];
  return accountId ? list.filter((m) => m.bank_account_id === accountId) : list;
}

/** Totals of a matter list, in cents-safe strings. */
export function totalsOf(matters) {
  let balance = 0n;
  let cleared = 0n;
  let pending = 0n;
  for (const m of matters ?? []) {
    balance += toCents(m.balance);
    cleared += toCents(m.cleared_balance);
    pending += toCents(m.pending_amount);
  }
  return {
    balance: centsToString(balance),
    cleared: centsToString(cleared),
    pending: centsToString(pending),
    available: centsToString(cleared - pending),
  };
}

/**
 * One ledger entry ready to show: direction sign, the absolute amount, running balance and flags.
 * state: 'reversal' | 'reversed' | 'uncleared' | 'cleared' | 'posted'.
 */
export function ledgerRow(entry) {
  const cents = toCents(entry.amount);
  const negative = cents < 0n;
  const isDeposit = entry.entry_type === 'DEPOSIT';
  let state = 'posted';
  if (entry.entry_type === 'REVERSAL' || entry.reverses_entry_id) state = 'reversal';
  else if (entry.reversed_by_entry_id) state = 'reversed';
  else if (isDeposit && !entry.cleared) state = 'uncleared';
  else if (isDeposit) state = 'cleared';
  return {
    id: entry.entry_id,
    label: ENTRY_LABELS[entry.entry_type] ?? String(entry.entry_type ?? ''),
    sign: negative ? '-' : cents > 0n ? '+' : '',
    amount: centsToString(negative ? -cents : cents),
    running: entry.running_balance ?? null,
    state,
    expectedCleared: state === 'uncleared' ? entry.expected_cleared ?? null : null,
    reverses: entry.reverses_entry_id ?? null,
    reversedBy: entry.reversed_by_entry_id ?? null,
    canClear: state === 'uncleared',
    canReverse: !entry.reversed_by_entry_id && entry.entry_type !== 'REVERSAL' && !entry.reverses_entry_id,
  };
}

/** Why a deposit form cannot be sent: a list of messages, empty when fine. */
export function validateDeposit(form) {
  const problems = [];
  const cents = parseCents(form?.amount);
  if (cents === null || cents <= 0n) problems.push('Enter an amount greater than 0.00.');
  if (!String(form?.payor ?? '').trim()) problems.push('Enter who paid the money in.');
  if (!DEPOSIT_METHODS.includes(form?.method)) problems.push('Choose how the money was paid.');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(form?.received_on ?? ''))) problems.push('Enter the date received.');
  if (!String(form?.bank_account_id ?? '')) problems.push('Choose a bank account.');
  return problems;
}

/**
 * Why a disbursement, refund or transfer request cannot be sent. When available (a money string) is given,
 * an amount above it is refused up front, as the server would (TRUST_OVERDRAFT / FUNDS_NOT_CLEARED).
 */
export function validateRequest(form, available = null) {
  const problems = [];
  const cents = parseCents(form?.amount);
  if (cents === null || cents <= 0n) problems.push('Enter an amount greater than 0.00.');
  else if (available !== null && available !== undefined && cents > toCents(available)) {
    problems.push('That is more than the cleared funds available on this matter.');
  }
  if (!REQUEST_TYPES.includes(form?.entry_type)) problems.push('Choose the type of request.');
  if (!String(form?.payee ?? '').trim()) problems.push('Enter who is paid.');
  if (!String(form?.memo ?? '').trim()) problems.push('Enter what the payment is for.');
  return problems;
}

/** Rule 11: nobody approves their own request. */
export function isSelfApproval(request, me) {
  return Boolean(request && me && me.user_id && request.requested_by === me.user_id);
}

export const SELF_APPROVAL_TEXT = 'You requested this; another person must approve';
export const WAITING_TEXT = 'Waiting for a second approver';

/** Whether a note is good enough for a rejection. */
export function rejectionNoteOk(note) {
  return String(note ?? '').trim().length > 0;
}

/** Message for a request result: pending requests wait for a second approver. */
export function requestResultText(result) {
  if (result && result.status === 'PENDING') return WAITING_TEXT;
  return 'Posted to the ledger.';
}

/** Server error as dialog text: "CODE: message", or just the message. */
export function errorText(error) {
  const message = error && error.message ? error.message : String(error ?? 'Something went wrong.');
  const code = error && typeof error.code === 'string' ? error.code : '';
  return code && !code.startsWith('HTTP_') && code !== 'NETWORK_ERROR' ? code + ': ' + message : message;
}

/** '#/trust?tab=approvals' / '#/trust?matter=<id>' -> {tab, matterId}. */
export function parseTrustHash(hash) {
  const text = String(hash ?? '');
  const at = text.indexOf('?');
  const path = (at >= 0 ? text.slice(0, at) : text).replace(/^#?\/?/, '').split('/');
  const params = new URLSearchParams(at >= 0 ? text.slice(at + 1) : '');
  const wanted = params.get('tab') || (path[0] === 'trust' ? path[1] : '') || '';
  const tab = TABS.includes(wanted) ? wanted : 'balances';
  const matterId = tab === 'balances' ? params.get('matter') || null : null;
  return { tab, matterId };
}

/** The inverse of parseTrustHash. */
export function trustHash({ tab = 'balances', matterId = null } = {}) {
  const params = new URLSearchParams();
  if (tab !== 'balances') params.set('tab', tab);
  else if (matterId) params.set('matter', matterId);
  const query = params.toString();
  return '#/trust' + (query ? '?' + query : '');
}
