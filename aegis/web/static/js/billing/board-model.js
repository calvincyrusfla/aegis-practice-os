// Pure helpers for the bill run board (js/views/billing.js). No DOM, no network.
// Money arrives as decimal strings and is summed in integer cents (BigInt), never with floating point.

import { formatMoney } from '../format.js';

/** The board's columns, left to right. FINALIZED pre-bills collapse into a count. */
export const BOARD_STATES = ['BUILT', 'ATTORNEY_REVIEW', 'READY', 'HELD'];

export const STATE_LABELS = {
  BUILT: 'Pre-bills built',
  ATTORNEY_REVIEW: 'Attorney review',
  READY: 'Ready to finalize',
  HELD: 'Held',
  FINALIZED: 'Finalized',
};

/** Short names for the move buttons. */
export const STATE_SHORT = {
  BUILT: 'Built',
  ATTORNEY_REVIEW: 'Attorney',
  READY: 'Ready',
  HELD: 'Held',
};

const FLOW = ['BUILT', 'ATTORNEY_REVIEW', 'READY'];

function byMatterNumber(a, b) {
  const x = String(a.matter_number ?? '');
  const y = String(b.matter_number ?? '');
  if (x < y) return -1;
  if (x > y) return 1;
  return 0;
}

/** Group pre-bills by state: {BUILT, ATTORNEY_REVIEW, READY, HELD, finalizedCount}, each sorted by matter number. */
export function columns(prebills) {
  const out = { BUILT: [], ATTORNEY_REVIEW: [], READY: [], HELD: [], finalizedCount: 0 };
  for (const prebill of prebills ?? []) {
    if (prebill.state === 'FINALIZED') out.finalizedCount += 1;
    else if (Object.hasOwn(out, prebill.state) && Array.isArray(out[prebill.state])) out[prebill.state].push(prebill);
  }
  for (const state of BOARD_STATES) out[state].sort(byMatterNumber);
  return out;
}

/** The previous and next state along BUILT -> ATTORNEY_REVIEW -> READY; a HELD pre-bill goes back to BUILT. */
export function moves(state) {
  if (state === 'HELD') return { prev: null, next: 'BUILT' };
  const index = FLOW.indexOf(state);
  if (index < 0) return { prev: null, next: null };
  return { prev: index > 0 ? FLOW[index - 1] : null, next: index < FLOW.length - 1 ? FLOW[index + 1] : null };
}

/** '120467.60' -> 12046760n. Rounds half away from zero past two decimals; throws on anything else. */
export function toCents(value) {
  const text = String(value ?? '').trim();
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(text);
  if (!match || (match[2] === '' && !match[3])) {
    throw new TypeError('Expected a decimal string such as "120.50", not ' + JSON.stringify(value));
  }
  const fraction = (match[3] ?? '').padEnd(3, '0');
  let cents = BigInt(match[2] || '0') * 100n + BigInt(fraction.slice(0, 2));
  if (Number(fraction[2]) >= 5) cents += 1n;
  return match[1] === '-' ? -cents : cents;
}

/** 15058450n -> '150584.50'. */
export function centsToString(cents) {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  return (negative ? '-' : '') + (abs / 100n).toString() + '.' + (abs % 100n).toString().padStart(2, '0');
}

/** Sum of decimal strings as a decimal string with two places. */
export function sumMoney(values) {
  let cents = 0n;
  for (const value of values ?? []) cents += toCents(value);
  return centsToString(cents);
}

/** The pre-bills in READY. */
export function readyPrebills(prebills) {
  return columns(prebills).READY;
}

/** Total of the READY pre-bills as a decimal string. */
export function readyTotal(prebills) {
  return sumMoney(readyPrebills(prebills).map((p) => p.total));
}

/** '80.00' -> '80', '12.50' -> '12.5'. */
function trimPercent(value) {
  const text = String(value ?? '0');
  if (!text.includes('.')) return text;
  return text.replace(/0+$/, '').replace(/\.$/, '');
}

/** Chips for a card: [{label, tone}], tone one of crimson, gold-ink, sage, navy. */
export function cardChips(prebill) {
  const chips = [];
  const flags = Number(prebill.flag_count ?? 0);
  if (flags > 0) chips.push({ label: flags + (flags === 1 ? ' guideline flag' : ' guideline flags'), tone: 'crimson' });
  if (prebill.cap && prebill.cap.percent !== null && prebill.cap.percent !== undefined) {
    const hundredths = toCents(prebill.cap.percent);
    const whole = centsToString(hundredths).split('.')[0];
    chips.push({ label: 'Cap ' + whole + '%', tone: hundredths >= 9000n ? 'crimson' : 'gold-ink' });
  }
  const split = prebill.split ?? [];
  if (split.length > 1) {
    chips.push({ label: 'Split ' + split.map((payer) => trimPercent(payer.percent)).join('/'), tone: 'navy' });
  }
  if (prebill.trust_available !== null && prebill.trust_available !== undefined && toCents(prebill.trust_available) > 0n) {
    chips.push({ label: 'Trust ' + formatMoney(prebill.trust_available) + ' available', tone: 'sage' });
  }
  return chips;
}

/** Last day of the month before today, as YYYY-MM-DD. today is a Date (local date) or 'YYYY-MM-DD'. */
export function defaultCutOff(today = new Date()) {
  let year;
  let month; // 1-12
  if (today instanceof Date) {
    year = today.getFullYear();
    month = today.getMonth() + 1;
  } else {
    const match = /^(\d{4})-(\d{2})/.exec(String(today ?? ''));
    if (!match) throw new TypeError('defaultCutOff expects a Date or YYYY-MM-DD, not ' + JSON.stringify(today));
    year = Number(match[1]);
    month = Number(match[2]);
  }
  const last = new Date(Date.UTC(year, month - 1, 0)); // day 0 of this month = last day of the previous one
  return (
    last.getUTCFullYear() +
    '-' +
    String(last.getUTCMonth() + 1).padStart(2, '0') +
    '-' +
    String(last.getUTCDate()).padStart(2, '0')
  );
}

const HASH_TABS = ['invoices', 'receivables'];

/**
 * '#/billing?tab=invoices&invoice=..', '#/billing?tab=receivables&client=..' or '#/billing?run=<id>&prebill=<id>'
 * -> {tab, runId, prebillId, invoiceId, clientId}. billingHash always writes the tab in the query, never as a
 * path segment, so the section part of the hash stays '#/billing'. A path form such as '#/billing/receivables'
 * is still read, for links written that way.
 */
export function parseBillingHash(hash) {
  const text = String(hash ?? '');
  const at = text.indexOf('?');
  const path = (at >= 0 ? text.slice(0, at) : text).replace(/^#?\/?/, '').split('/');
  const params = new URLSearchParams(at >= 0 ? text.slice(at + 1) : '');
  const wanted = params.get('tab') || (path[0] === 'billing' ? path[1] : '') || '';
  const tab = HASH_TABS.includes(wanted) ? wanted : 'runs';
  const runId = tab === 'runs' ? params.get('run') || null : null;
  const prebillId = runId ? params.get('prebill') || null : null;
  const invoiceId = tab === 'invoices' ? params.get('invoice') || null : null;
  const clientId = tab === 'receivables' ? params.get('client') || null : null;
  return { tab, runId, prebillId, invoiceId, clientId };
}

/** The inverse of parseBillingHash. */
export function billingHash({ tab = 'runs', runId = null, prebillId = null, invoiceId = null, clientId = null } = {}) {
  const params = new URLSearchParams();
  if (tab === 'invoices') {
    params.set('tab', 'invoices');
    if (invoiceId) params.set('invoice', invoiceId);
  } else if (tab === 'receivables') {
    params.set('tab', 'receivables');
    if (clientId) params.set('client', clientId);
  } else if (runId) {
    params.set('run', runId);
    if (prebillId) params.set('prebill', prebillId);
  }
  const query = params.toString();
  return '#/billing' + (query ? '?' + query : '');
}

/** Distinct timekeepers in a run's unreleased_time. */
export function unreleasedTimekeepers(unreleased) {
  return new Set((unreleased ?? []).map((item) => item.timekeeper_id)).size;
}
