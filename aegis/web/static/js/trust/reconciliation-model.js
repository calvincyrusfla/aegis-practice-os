// Pure helpers for the Trust > Reconciliation tab (no DOM). Money is handled in integer cents (BigInt).

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const STATE_LABELS = {
  reconciled: 'Reconciled',
  draft: 'Draft',
  missing: 'Missing',
  in_progress: 'Month in progress',
  no_activity: 'No activity',
};

const FULL_MONTH_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

/** '1234.5' -> 123450n. Throws TypeError for anything that is not a decimal string. */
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

/** Label for a month state; unknown states are shown as-is. */
export function stateLabel(state) {
  return STATE_LABELS[state] ?? String(state ?? '');
}

/** CSS class for a month state pill. */
export function stateClass(state) {
  const known = Object.prototype.hasOwnProperty.call(STATE_LABELS, state) ? state : 'unknown';
  return 'recon__pill recon__pill--' + known.replace('_', '-');
}

/** '2026-11' -> 'Nov 2026'. */
export function monthLabel(month) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(month ?? ''));
  if (!match || Number(match[2]) < 1 || Number(match[2]) > 12) return String(month ?? '');
  return MONTH_NAMES[Number(match[2]) - 1] + ' ' + match[1];
}

/** '2026-11' -> {year: 2026, month: 11}. */
export function splitMonth(month) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(month ?? ''));
  if (!match) throw new TypeError('Expected a month such as "2026-11", not ' + JSON.stringify(month));
  return { year: Number(match[1]), month: Number(match[2]) };
}

/** Month keys 'YYYY-MM' from earliest to asOf (ISO date or month), newest first. */
export function monthsBetween(earliest, asOf) {
  const start = splitMonth(String(earliest).slice(0, 7));
  const end = splitMonth(String(asOf).slice(0, 7));
  const out = [];
  let year = end.year;
  let month = end.month;
  while (year > start.year || (year === start.year && month >= start.month)) {
    out.push(year + '-' + String(month).padStart(2, '0'));
    month -= 1;
    if (month === 0) {
      month = 12;
      year -= 1;
    }
  }
  return out;
}

/** A month with no reconciliation that has not ended yet (its period_end is on or after asOf). */
function inProgress(entry, asOf) {
  if (!asOf || entry.state !== 'missing') return false;
  const today = String(asOf).slice(0, 10);
  const end = entry.period_end ? String(entry.period_end).slice(0, 10) : null;
  if (end) return end >= today;
  return entry.month >= today.slice(0, 7);
}

/** '2026-10' -> 'October 2026'. */
export function fullMonthLabel(month) {
  const match = /^(\d{4})-(\d{2})$/.exec(String(month ?? ''));
  if (!match || Number(match[2]) < 1 || Number(match[2]) > 12) return String(month ?? '');
  return FULL_MONTH_NAMES[Number(match[2]) - 1] + ' ' + match[1];
}

/** 'SIGNED_OFF' -> 'Signed off', 'DRAFT' -> 'Draft'; anything else is shown readably. */
export function statusLabel(status) {
  const key = String(status ?? '').toUpperCase();
  if (key === 'SIGNED_OFF') return 'Signed off';
  if (key === 'DRAFT') return 'Draft';
  const text = key.toLowerCase().replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Build the grid for one account from the status response: months newest first, each with
 * its label, state label and pill class. Months the API did not list inside the range are
 * filled in as 'no_activity'.
 */
export function buildMonthGrid(account, asOf = null) {
  const listed = new Map();
  for (const entry of account?.months ?? []) listed.set(entry.month, entry);
  const keys = [...listed.keys()].sort();
  if (keys.length === 0) return [];
  const last = asOf && String(asOf).slice(0, 7) > keys[keys.length - 1] ? String(asOf).slice(0, 7) : keys[keys.length - 1];
  return monthsBetween(keys[0], last).map((month) => {
    const entry = listed.get(month) ?? {
      month,
      period_end: null,
      state: 'no_activity',
      reconciliation_id: null,
    };
    const state = inProgress(entry, asOf) ? 'in_progress' : entry.state;
    return {
      ...entry,
      state,
      label: monthLabel(month),
      stateLabel: stateLabel(state),
      pillClass: stateClass(state),
      reconciliation_id: entry.reconciliation_id ?? null,
    };
  });
}

/** Adjusted bank balance = bank balance + deposits in transit - checks in transit, as a decimal string. */
export function adjustedBalance(bank, deposits, checks) {
  return centsToString(toCents(bank) + toCents(deposits) - toCents(checks));
}

/** Difference between the adjusted bank balance, the trust journal and the client ledgers, in cents (BigInt). */
export function differenceCents(detail) {
  const bank = toCents(detail.adjusted_bank_balance ?? '0');
  const journal = toCents(detail.journal_balance ?? '0');
  const ledgers = toCents(detail.client_ledger_total ?? '0');
  const spread = [bank - journal, journal - ledgers, bank - ledgers];
  let widest = 0n;
  for (const value of spread) {
    const abs = value < 0n ? -value : value;
    if (abs > widest) widest = abs;
  }
  return widest;
}

function holds(permissions, name) {
  return Array.isArray(permissions) && permissions.includes(name);
}

function isDraft(detail) {
  return String(detail?.status ?? '').toUpperCase() === 'DRAFT';
}

/** Sign off needs a DRAFT, a difference of exactly 0.00 and the permission. */
export function canSignOff(detail, permissions) {
  if (!detail || !isDraft(detail) || !holds(permissions, 'trust_reconcile')) return false;
  try {
    return toCents(detail.difference) === 0n;
  } catch {
    return false;
  }
}

/** Redo (supersede) applies to a signed-off reconciliation. */
export function canRedo(detail, permissions) {
  return Boolean(detail) && !isDraft(detail) && holds(permissions, 'trust_reconcile');
}

/** Reconcile applies to a month with no reconciliation yet. */
export function canReconcile(cell, permissions) {
  return Boolean(cell) && cell.state === 'missing' && holds(permissions, 'trust_reconcile');
}

export function canLock(permissions) {
  return holds(permissions, 'lock_periods');
}

/** Split outstanding items into {deposits, checks} with a cents total each. */
export function groupOutstanding(items) {
  const groups = { deposits: [], checks: [], depositsTotal: '0.00', checksTotal: '0.00' };
  let deposits = 0n;
  let checks = 0n;
  for (const item of items ?? []) {
    if (item.kind === 'deposit') {
      groups.deposits.push(item);
      deposits += toCents(item.amount);
    } else if (item.kind === 'check') {
      groups.checks.push(item);
      checks += toCents(item.amount);
    }
  }
  groups.depositsTotal = centsToString(deposits);
  groups.checksTotal = centsToString(checks);
  return groups;
}

/** Statement lines counted as matched / unmatched. */
export function matchSummary(lines) {
  let matched = 0;
  for (const line of lines ?? []) if (line.matched) matched += 1;
  return { matched, unmatched: (lines ?? []).length - matched };
}

/** Firm time zone, until the firm setting is exposed to the browser. */
export const FIRM_TIME_ZONE = 'America/New_York';

const STAMP_FORMAT = new Intl.DateTimeFormat('en-US', {
  timeZone: FIRM_TIME_ZONE,
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

/**
 * '2026-11-10T21:00:00+00:00' -> '10 Nov 2026 at 16:00' in the firm time zone. A stamp with no
 * zone designator is shown as sent.
 */
export function formatStamp(iso) {
  const text = String(iso ?? '');
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}.*(Z|[+-]\d{2}:?\d{2})$/i.test(text)) {
    const when = new Date(text.replace(' ', 'T'));
    if (!Number.isNaN(when.getTime())) {
      const parts = {};
      for (const p of STAMP_FORMAT.formatToParts(when)) parts[p.type] = p.value;
      return (
        Number(parts.day) + ' ' + MONTH_NAMES[Number(parts.month) - 1] + ' ' + parts.year +
        ' at ' + parts.hour + ':' + parts.minute
      );
    }
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(text);
  if (!match) return '';
  const day = Number(match[3]);
  const shown = day + ' ' + (MONTH_NAMES[Number(match[2]) - 1] ?? match[2]) + ' ' + match[1];
  return match[4] ? shown + ' at ' + match[4] + ':' + match[5] : shown;
}

/** 'Signed off by Victor Lund on 10 Nov 2026 at 16:00', or '' when not signed off. */
export function signOffText(detail) {
  if (!detail?.signed_off_by_name) return '';
  const when = formatStamp(detail.signed_off_at);
  return 'Signed off by ' + detail.signed_off_by_name + (when ? ' on ' + when : '');
}

/** Month number parts for the period API from a period_end ISO date. */
export function periodOf(periodEnd) {
  const match = /^(\d{4})-(\d{2})/.exec(String(periodEnd ?? ''));
  if (!match) throw new TypeError('Expected an ISO date, not ' + JSON.stringify(periodEnd));
  return { year: Number(match[1]), month: Number(match[2]) };
}

/** True when the periods list says that year/month is locked. */
export function isLocked(periods, year, month) {
  return (periods ?? []).some((p) => p.year === year && p.month === month && p.locked);
}
