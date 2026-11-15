// Pure logic for the pre-bill review panel. No DOM; money is handled as integer cents (BigInt), never floats.

import { formatMoney } from '../format.js';

const FEE_SOURCES = new Set(['TIME', 'ADJUSTMENT']);
const EXPENSE_SOURCES = new Set(['EXPENSE']);
const FIXED_SOURCES = new Set(['FLAT_FEE', 'HYBRID_FEE']);

/** '12.5' -> 1250n; '-3.10' -> -310n; null for anything that is not a plain decimal with up to two places. */
export function toCents(text) {
  const match = /^\s*([+-])?(\d*)(?:\.(\d{0,2}))?\s*$/.exec(String(text ?? ''));
  if (!match || (match[2] === '' && (match[3] === undefined || match[3] === ''))) return null;
  const cents = BigInt(match[2] || '0') * 100n + BigInt((match[3] ?? '').padEnd(2, '0') || '0');
  return match[1] === '-' ? -cents : cents;
}

/** 1250n -> '12.50'; -5n -> '-0.05'. */
export function centsToText(cents) {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  return (negative ? '-' : '') + (abs / 100n).toString() + '.' + (abs % 100n).toString().padStart(2, '0');
}

function byDate(a, b) {
  const da = String(a.line_date ?? '');
  const db = String(b.line_date ?? '');
  if (da !== db) return da < db ? -1 : 1;
  return 0;
}

/** Split lines into {fees, expenses, fixed}, each in date order (stable for equal dates). */
export function groupLines(lines) {
  const groups = { fees: [], expenses: [], fixed: [] };
  for (const line of lines ?? []) {
    if (EXPENSE_SOURCES.has(line.source)) groups.expenses.push(line);
    else if (FIXED_SOURCES.has(line.source)) groups.fixed.push(line);
    else if (FEE_SOURCES.has(line.source)) groups.fees.push(line);
    else groups.fees.push(line);
  }
  groups.fees.sort(byDate);
  groups.expenses.sort(byDate);
  groups.fixed.sort(byDate);
  return groups;
}

/** amount - writedown_amount as a two-decimal string; an excluded line nets to '0.00'. */
export function lineNet(line) {
  if (!line || line.included === false) return '0.00';
  const amount = toCents(line.amount) ?? 0n;
  const writedown = line.writedown_amount == null ? 0n : (toCents(line.writedown_amount) ?? 0n);
  return centsToText(amount - writedown);
}

/**
 * Check a write-down form. Returns null when it is fine, otherwise a plain-English error.
 * The amount must be more than zero and no more than the line amount; a reason is required.
 */
export function validateWritedown(amountText, lineAmount, reason) {
  const max = toCents(lineAmount) ?? 0n;
  const cents = toCents(amountText);
  if (cents === null || cents <= 0n || cents > max) {
    return 'Enter an amount up to ' + formatMoney(centsToText(max)) + '.';
  }
  if (!reason || !String(reason).trim()) return 'Choose a reason.';
  return null;
}

/** Validate the note too: the OTHER reason needs one. */
export function validateWritedownNote(reason, note) {
  if (reason === 'OTHER' && !String(note ?? '').trim()) return 'Add a note for the reason Other.';
  return null;
}

const WARNING_FALLBACKS = {
  FEE_CAP_90: 'Fees have reached 90% of the fee cap.',
  FEE_CAP_100: 'Fees have reached the fee cap.',
  FEE_CAP_OVER: 'Fees are over the fee cap.',
  BUDGET_90: 'Fees have reached 90% of the budget.',
  BUDGET_OVER: 'Fees are over the budget.',
};

/** The warning's own message, or a plain-English fallback for its code. */
export function warningText(warning) {
  const message = warning && typeof warning.message === 'string' ? warning.message.trim() : '';
  if (message) return message;
  const code = warning && typeof warning.code === 'string' ? warning.code : '';
  if (WARNING_FALLBACKS[code]) return WARNING_FALLBACKS[code];
  if (code.startsWith('FEE_CAP')) return 'Check the fee cap on this matter.';
  if (code.startsWith('BUDGET')) return 'Check the budget on this matter.';
  return 'Check this pre-bill before it is finalized.';
}

export const STATE_LABELS = {
  BUILT: 'Built',
  ATTORNEY_REVIEW: 'Attorney review',
  READY: 'Ready',
  HELD: 'Held',
  FINALIZED: 'Finalized',
};

/** Text for a state pill. */
export function stateLabel(state) {
  return STATE_LABELS[state] ?? String(state ?? 'Unknown');
}

const ACTION_LABELS = {
  ATTORNEY_REVIEW: 'Send to attorney review',
  READY: 'Ready',
  HELD: 'Hold',
  BUILT: 'Back to built',
};

const NEXT_STATES = {
  BUILT: ['ATTORNEY_REVIEW', 'READY', 'HELD'],
  ATTORNEY_REVIEW: ['READY', 'HELD', 'BUILT'],
  READY: ['ATTORNEY_REVIEW', 'HELD', 'BUILT'],
  HELD: ['BUILT', 'ATTORNEY_REVIEW', 'READY'],
  FINALIZED: [],
};

/** The states a pre-bill can move to from `state`, with button labels: [{state, label}]. */
export function stateActions(state) {
  return (NEXT_STATES[state] ?? []).map((next) => ({ state: next, label: ACTION_LABELS[next] }));
}

const SEVERITY_TEXT = { BLOCK: 'Blocks billing', WARN: 'Warning', WARNING: 'Warning', INFO: 'Note' };

/** Plain text for a guideline flag severity. */
export function severityText(severity) {
  return SEVERITY_TEXT[String(severity ?? '').toUpperCase()] ?? 'Note';
}

/** True when any flag on the line has severity BLOCK. */
export function hasBlockFlag(line) {
  return (line?.flags ?? []).some((flag) => String(flag.severity ?? '').toUpperCase() === 'BLOCK');
}

/** The text shown on the invoice: the edited description when there is one. */
export function shownDescription(line) {
  const edited = typeof line?.edited_description === 'string' ? line.edited_description.trim() : '';
  return edited ? line.edited_description : String(line?.description ?? '');
}

/** Whether the line can be put back on the bill (fee-free flat-fee work lines cannot). */
export function canInclude(line) {
  if (!line || line.included !== false) return false;
  return (toCents(line.amount) ?? 0n) !== 0n;
}
