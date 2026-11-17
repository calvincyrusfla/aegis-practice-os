// Pure logic for Trust → Settlements: closing statement amounts in integer cents (the fee rounded like
// the server's percent_of, half up to the cent), status labels, line remaining, the draft form and the
// request body. No DOM here. See docs/api-filing-settlements.md and docs/trust-rules.md.

import { centsToString, toCents } from '../billing/board-model.js';
import { formatDate, formatMoney } from '../format.js';

export const STATUS_LABELS = {
  DRAFT: 'Draft',
  SENT: 'Sent for signature',
  SIGNED: 'Signed',
  VOID: 'Void',
};

export const LINE_KIND_LABELS = {
  GROSS: 'Gross settlement',
  FEE: 'Fee',
  COST: 'Cost',
  LIEN: 'Lien',
  OTHER_PAYEE: 'Other payee',
  CLIENT_NET: 'Client net',
};

/** The payee kinds a person enters, in the order the server lists them (costs, liens, others). */
export const PAYEE_KINDS = ['COST', 'LIEN', 'OTHER_PAYEE'];

/** A value as display text, or fallback when missing: null, undefined, blank, 'None', 'null', 'undefined'. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  return out === '' || out === 'None' || out === 'null' || out === 'undefined' ? fallback : out;
}

/** '$1,234.56' from a money string, or '' when it is missing or not a number. */
export function moneyText(value) {
  const raw = text(value);
  if (!raw) return '';
  try {
    return formatMoney(raw);
  } catch {
    return '';
  }
}

/** Cents from a plain amount the user typed ('1500', '1500.5', '1,500.50'), or null. */
export function amountCents(value) {
  const raw = text(value).replace(/,/g, '');
  if (!/^\d+(\.\d{1,2})?$|^\.\d{1,2}$/.test(raw)) return null;
  return toCents(raw);
}

/** A percent the user typed as {units, scale} (33.3333 -> {333333n, 10000n}), or null. */
export function parsePercent(value) {
  const raw = text(value).replace(/%$/, '').trim();
  const match = /^(\d+)(?:\.(\d{1,6}))?$/.exec(raw);
  if (!match) return null;
  const fraction = match[2] ?? '';
  const scale = 10n ** BigInt(fraction.length);
  return { units: BigInt(match[1]) * scale + BigInt(fraction || '0'), scale };
}

/** Whether a percent text is a number from 0 to 100. */
export function percentOk(value) {
  const p = parsePercent(value);
  return p !== null && p.units <= 100n * p.scale;
}

/** Divide two non-negative BigInts, rounding half up. */
function divideHalfUp(numerator, denominator) {
  const whole = numerator / denominator;
  return (numerator % denominator) * 2n >= denominator ? whole + 1n : whole;
}

/**
 * The fee in cents: percent of gross, rounded half up to the cent like percent_of on the server.
 * 15000000n (150,000.00) at '33.3333' -> 4999995n (49,999.95). Null when the percent is not a number.
 */
export function percentFeeCents(grossCents, percent) {
  const p = parsePercent(percent);
  if (p === null || grossCents === null || grossCents === undefined) return null;
  const gross = BigInt(grossCents);
  const negative = gross < 0n;
  const fee = divideHalfUp((negative ? -gross : gross) * p.units, 100n * p.scale);
  return negative ? -fee : fee;
}

/** Money-string version of percentFeeCents: ('150000.00', '33.3333') -> '49999.95'. */
export function percentFee(gross, percent) {
  const cents = amountCents(gross);
  if (cents === null) return null;
  const fee = percentFeeCents(cents, percent);
  return fee === null ? null : centsToString(fee);
}

/** Client net in cents: gross - fee - every payee amount. */
export function clientNetCents(grossCents, feeCents, payeeCents = []) {
  let net = BigInt(grossCents) - BigInt(feeCents);
  for (const cents of payeeCents) net -= BigInt(cents);
  return net;
}

/** What can still be requested on a statement line, in cents: amount - paid - pending, never below 0. */
export function lineRemainingCents(line) {
  const given = text(line?.remaining);
  if (given) {
    try {
      return toCents(given);
    } catch {
      // fall through to the calculation
    }
  }
  try {
    const used = toCents(text(line?.paid, '0')) + toCents(text(line?.pending, '0'));
    const left = toCents(text(line?.amount, '0')) - used;
    return left > 0n ? left : 0n;
  } catch {
    return 0n;
  }
}

/** A line's remaining as a two-place string. */
export function lineRemaining(line) {
  return centsToString(lineRemainingCents(line));
}

/** A line can be paid out when its statement is SIGNED, it has something left and it is not the gross. */
export function canPayOut(statement, line) {
  return statement?.status === 'SIGNED' && line?.kind !== 'GROSS' && lineRemainingCents(line) > 0n;
}

export function statusLabel(status) {
  return STATUS_LABELS[status] ?? text(status);
}

export function lineKindLabel(kind) {
  return LINE_KIND_LABELS[kind] ?? text(kind);
}

/** Statement lines in their stored order. */
export function sortedLines(statement) {
  const lines = Array.isArray(statement?.lines) ? statement.lines.slice() : [];
  return lines.sort((a, b) => Number(a?.sort_order ?? 0) - Number(b?.sort_order ?? 0));
}

/** Sum of the line amounts and whether it equals the gross (the lines always add up to the gross). */
export function linesTotal(statement) {
  let cents = 0n;
  for (const line of statement?.lines ?? []) {
    if (line?.kind === 'GROSS') continue;
    try {
      cents += toCents(text(line?.amount, '0'));
    } catch {
      // ignore a malformed amount
    }
  }
  let gross = null;
  try {
    gross = toCents(text(statement?.gross_amount, '0'));
  } catch {
    gross = null;
  }
  return { total: centsToString(cents), balanced: gross !== null && gross === cents };
}

/** The fee as a short text: '33.3333% ($49,999.95)' or 'Fixed $10,000.00'. */
export function feeText(statement) {
  const amount = moneyText(statement?.fee_amount);
  const percent = text(statement?.fee_percent);
  if (statement?.fee_basis === 'PERCENT' && percent) {
    const trimmed = percent.includes('.') ? percent.replace(/0+$/, '').replace(/\.$/, '') : percent;
    return trimmed + '%' + (amount ? ' (' + amount + ')' : '');
  }
  return amount ? 'Fixed ' + amount : '';
}

/** 'Mon 7 Dec 2026' from 'YYYY-MM-DD', or '' when it is not a date. */
export function dayLabel(iso) {
  const raw = text(iso).slice(0, 10);
  if (!raw) return '';
  try {
    const year = raw.slice(0, 4);
    return formatDate(raw, 'weekday') + ' ' + year;
  } catch {
    return '';
  }
}

/** The calendar day of an instant in timeZone (UTC when none), as 'YYYY-MM-DD', or ''. */
export function instantDay(value, timeZone = '') {
  const raw = text(value);
  if (!raw) return '';
  const moment = new Date(raw);
  if (Number.isNaN(moment.getTime())) return '';
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: text(timeZone) || 'UTC',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(moment);
    const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
    return get('year') + '-' + get('month') + '-' + get('day');
  } catch {
    return moment.toISOString().slice(0, 10);
  }
}

/** 'Mon 7 Dec 2026' for an instant, in the firm time zone when given. */
export function instantLabel(value, timeZone = '') {
  return dayLabel(instantDay(value, timeZone));
}

/** An empty payee row of the draft form. */
export function emptyPayee(kind = 'COST') {
  return { kind, payee: '', description: '', amount: '' };
}

/** The draft form of a statement (for Edit draft), or a blank one. */
export function formFromStatement(statement) {
  if (!statement) {
    return {
      matter_id: '',
      deposit_entry_id: '',
      gross: '',
      fee_basis: 'PERCENT',
      fee_percent: '',
      fee_amount: '',
      payees: [],
    };
  }
  const payees = sortedLines(statement)
    .filter((line) => PAYEE_KINDS.includes(line.kind))
    .map((line) => ({
      kind: line.kind,
      payee: text(line.payee),
      description: text(line.description),
      amount: text(line.amount),
    }));
  const percent = statement.fee_basis === 'PERCENT';
  return {
    matter_id: text(statement.matter_id),
    deposit_entry_id: text(statement.deposit_entry_id),
    gross: text(statement.gross_amount),
    fee_basis: percent ? 'PERCENT' : 'FIXED',
    fee_percent: percent ? text(statement.fee_percent) : '',
    fee_amount: percent ? '' : text(statement.fee_amount),
    payees,
  };
}

/**
 * The live preview of a draft form: {gross, fee, payees, net, negative, complete} as two-place strings
 * (null where the input is not yet a number).
 */
export function previewOf(form) {
  const gross = amountCents(form?.gross);
  let fee = null;
  if (form?.fee_basis === 'FIXED') fee = amountCents(form?.fee_amount);
  else if (gross !== null && percentOk(form?.fee_percent)) fee = percentFeeCents(gross, form.fee_percent);
  let payees = 0n;
  let payeesOk = true;
  for (const row of form?.payees ?? []) {
    if (!text(row?.amount) && !text(row?.payee)) continue;
    const cents = amountCents(row?.amount);
    if (cents === null) payeesOk = false;
    else payees += cents;
  }
  const complete = gross !== null && fee !== null && payeesOk;
  const net = complete ? clientNetCents(gross, fee, [payees]) : null;
  return {
    gross: gross === null ? null : centsToString(gross),
    fee: fee === null ? null : centsToString(fee),
    payees: centsToString(payees),
    net: net === null ? null : centsToString(net),
    negative: net !== null && net < 0n,
    complete,
  };
}

/** Why a draft form cannot be saved: a list of messages, empty when fine. */
export function validateDraft(form, { needMatter = true } = {}) {
  const problems = [];
  if (needMatter && !text(form?.matter_id)) problems.push('Choose the matter.');
  const gross = amountCents(form?.gross);
  if (gross === null || gross <= 0n) problems.push('Enter a gross settlement greater than 0.00.');
  if (form?.fee_basis === 'FIXED') {
    if (amountCents(form?.fee_amount) === null) problems.push('Enter the fixed fee amount.');
  } else if (!percentOk(form?.fee_percent)) {
    problems.push('Enter the fee percent, from 0 to 100.');
  }
  (form?.payees ?? []).forEach((row, i) => {
    const blank = !text(row?.payee) && !text(row?.amount) && !text(row?.description);
    if (blank) return;
    const n = i + 1;
    if (!PAYEE_KINDS.includes(row?.kind)) problems.push('Row ' + n + ': choose cost, lien or other payee.');
    if (!text(row?.payee)) problems.push('Row ' + n + ': enter who is paid.');
    if (amountCents(row?.amount) === null) problems.push('Row ' + n + ': enter an amount such as 2418.60.');
  });
  const preview = previewOf(form);
  if (preview.negative) problems.push('The fee, costs and liens add up to more than the gross.');
  return problems;
}

/** The POST /api/settlements body (the PUT body when withMatter is false). Blank payee rows are left out. */
export function draftBody(form, { withMatter = true } = {}) {
  const plain = (value) => text(value).replace(/,/g, '');
  const body = {};
  if (withMatter) body.matter_id = text(form?.matter_id);
  body.gross = plain(form?.gross);
  if (form?.fee_basis === 'FIXED') body.fee_amount = plain(form?.fee_amount);
  else body.fee_percent = plain(form?.fee_percent).replace(/%$/, '').trim();
  body.payees = (form?.payees ?? [])
    .filter((row) => text(row?.payee) || text(row?.amount) || text(row?.description))
    .map((row) => ({
      kind: row.kind,
      payee: text(row.payee),
      description: text(row.description),
      amount: plain(row.amount),
    }));
  const deposit = text(form?.deposit_entry_id);
  if (deposit) body.deposit_entry_id = deposit;
  return body;
}

/** Why a payout cannot be requested; remaining is the line's remaining money string. */
export function validatePayout(form, remaining) {
  const problems = [];
  if (!text(form?.bank_account_id)) problems.push('Choose the trust bank account.');
  const cents = amountCents(form?.amount);
  if (cents === null || cents <= 0n) problems.push('Enter an amount greater than 0.00.');
  else if (text(remaining) && cents > toCents(text(remaining))) {
    problems.push('That is more than the ' + moneyText(remaining) + ' left on this line.');
  }
  return problems;
}

/** Why a signer cannot be sent the statement. */
export function validateSigner(form) {
  const problems = [];
  if (!text(form?.signer_name)) problems.push('Enter the signer name.');
  const email = text(form?.signer_email);
  if (!email) problems.push('Enter the signer email.');
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) problems.push('Enter a valid email address.');
  return problems;
}

/** A bank account option label from GET /api/trust/accounts: 'IOLTA Trust · First Bank ····4421'. */
export function accountLabel(account) {
  const last4 = text(account?.account_last4);
  const parts = [text(account?.name), text(account?.bank_name)].filter(Boolean).join(' · ');
  const label = [parts, last4 ? '····' + last4 : ''].filter(Boolean).join(' ');
  return label || 'Trust account';
}

/**
 * The signer to prefill: an active portal account of the client (GET /api/portal-accounts?client_id=),
 * else any with an email; the name falls back to the client name.
 */
export function signerFrom(accounts, clientName = '') {
  const list = (Array.isArray(accounts) ? accounts : []).filter((a) => text(a?.email));
  const pick =
    list.find((a) => a.status === 'ACTIVE') ?? list.find((a) => a.status !== 'DISABLED') ?? list[0];
  return {
    signer_name: text(pick?.display_name) || text(clientName),
    signer_email: text(pick?.email),
  };
}

/** The deposits of a matter ledger that can be the settlement deposit: [{entry_id, label}]. */
export function depositOptions(ledger) {
  return (ledger?.entries ?? [])
    .filter((e) => e?.entry_type === 'DEPOSIT' && !e.reversed_by_entry_id)
    .map((e) => ({
      entry_id: text(e.entry_id),
      label: [dayLabel(e.transaction_date), moneyText(e.amount), text(e.payor_payee)]
        .filter(Boolean)
        .join(' · '),
    }));
}

/** Server error as plain text: the API message (SETTLEMENT_LINE_EXCEEDED and the rest explain themselves). */
export function errorText(error) {
  return text(error?.message) || text(error?.code) || 'Something went wrong.';
}
