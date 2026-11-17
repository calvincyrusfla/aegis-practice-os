// Pure logic for the Matters screen (no DOM): hash parsing and building, query strings, sorting,
// and display helpers that never show "null", "undefined" or "None".

import { formatDate, formatHours, formatMoney } from '../format.js';

export const MATTER_TABS = [
  ['overview', 'Overview'],
  ['time', 'Time'],
  ['billing', 'Billing'],
  ['trust', 'Trust'],
  ['deadlines', 'Deadlines'],
  ['emails', 'Emails'],
  ['settlements', 'Settlements'],
];
export const TAB_IDS = MATTER_TABS.map(([id]) => id);

export const STATUS_OPTIONS = [
  ['OPEN', 'Open'],
  ['CLOSED', 'Closed'],
  ['ALL', 'All'],
];
export const TIME_STATUS_OPTIONS = [
  ['ALL', 'All'],
  ['DRAFT', 'Draft'],
  ['RELEASED', 'Released'],
  ['BILLED', 'Billed'],
];

/** key, label, kind ('text' | 'money'): money columns are hidden when no row has a value. */
export const COLUMNS = [
  { key: 'matter_number', label: 'Number', kind: 'text' },
  { key: 'title', label: 'Title', kind: 'text' },
  { key: 'client_name', label: 'Client', kind: 'text' },
  { key: 'practice_area', label: 'Practice area', kind: 'text' },
  { key: 'responsible_attorney_name', label: 'Responsible', kind: 'text' },
  { key: 'unbilled_amount', label: 'Unbilled', kind: 'money' },
  { key: 'ar_balance', label: 'A/R', kind: 'money' },
  { key: 'trust_balance', label: 'Trust', kind: 'money' },
  { key: 'next_deadline_date', label: 'Next deadline', kind: 'date' },
];
const COLUMN_KEYS = COLUMNS.map((c) => c.key);

export const DEFAULT_FILTERS = { q: '', status: 'OPEN', area: '', mine: false, resp: '' };
export const DEFAULT_SORT = { key: 'matter_number', dir: 'asc' };

export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  const lower = out.toLowerCase();
  return out === '' || lower === 'null' || lower === 'undefined' || lower === 'none' ? fallback : out;
}

export function titleCase(value) {
  const raw = text(value).toLowerCase().replace(/_/g, ' ');
  return raw ? raw[0].toUpperCase() + raw.slice(1) : '';
}

// ---- Hash ----

function safeDecode(value) {
  try {
    return decodeURIComponent(value.replace(/\+/g, ' '));
  } catch {
    return value;
  }
}

function parseParams(query) {
  const out = {};
  for (const part of String(query ?? '').split('&')) {
    if (!part) continue;
    const at = part.indexOf('=');
    const key = safeDecode(at < 0 ? part : part.slice(0, at));
    out[key] = at < 0 ? '' : safeDecode(part.slice(at + 1));
  }
  return out;
}

export function parseTab(value) {
  const tab = text(value).toLowerCase();
  return TAB_IDS.includes(tab) ? tab : 'overview';
}

/**
 * '#/matters?q=x&status=CLOSED' -> {kind: 'list', filters, sort};
 * '#/matters/42/time' -> {kind: 'matter', id: '42', tab: 'time'}.
 */
export function parseMattersHash(hash) {
  const body = String(hash ?? '').replace(/^#\/?/, '');
  const [path, ...rest] = body.split('?');
  const segments = path.split('/').filter(Boolean).map(safeDecode);
  if (segments[0] === 'matters' && segments[1]) {
    return { kind: 'matter', id: segments[1], tab: parseTab(segments[2]) };
  }
  const params = parseParams(rest.join('?'));
  const status = text(params.status).toUpperCase();
  const dir = text(params.dir).toLowerCase();
  const key = text(params.sort);
  return {
    kind: 'list',
    filters: {
      q: text(params.q),
      status: STATUS_OPTIONS.some(([id]) => id === status) ? status : DEFAULT_FILTERS.status,
      area: text(params.area),
      mine: params.mine === '1',
      resp: text(params.resp),
    },
    sort: {
      key: COLUMN_KEYS.includes(key) ? key : DEFAULT_SORT.key,
      dir: dir === 'desc' ? 'desc' : 'asc',
    },
  };
}

/** The list hash; values equal to the defaults are left out. */
export function listHash(filters = DEFAULT_FILTERS, sort = DEFAULT_SORT) {
  const f = { ...DEFAULT_FILTERS, ...filters };
  const s = { ...DEFAULT_SORT, ...sort };
  const params = [];
  const add = (key, value) => params.push(key + '=' + encodeURIComponent(value));
  if (text(f.q)) add('q', text(f.q));
  if (f.status !== DEFAULT_FILTERS.status) add('status', f.status);
  if (text(f.area)) add('area', text(f.area));
  if (f.mine) add('mine', '1');
  else if (text(f.resp)) add('resp', text(f.resp));
  if (s.key !== DEFAULT_SORT.key) add('sort', s.key);
  if (s.dir !== DEFAULT_SORT.dir) add('dir', s.dir);
  return '#/matters' + (params.length ? '?' + params.join('&') : '');
}

export function matterHash(id, tab = 'overview') {
  const base = '#/matters/' + encodeURIComponent(String(id));
  const wanted = parseTab(tab);
  return wanted === 'overview' ? base : base + '/' + wanted;
}

/** The GET /api/matters query string for the filters. */
export function listQuery(filters = DEFAULT_FILTERS) {
  const f = { ...DEFAULT_FILTERS, ...filters };
  const params = ['status=' + encodeURIComponent(f.status)];
  if (text(f.q)) params.push('q=' + encodeURIComponent(text(f.q)));
  if (text(f.area)) params.push('practice_area=' + encodeURIComponent(text(f.area)));
  if (f.mine) params.push('responsible=me');
  else if (text(f.resp)) params.push('responsible=' + encodeURIComponent(text(f.resp)));
  return '?' + params.join('&');
}

// ---- Sorting ----

function hasValue(value) {
  return text(value) !== '';
}

function compareValues(a, b, kind) {
  if (kind === 'money') return Number(a) - Number(b);
  return String(a).localeCompare(String(b), 'en', { numeric: true, sensitivity: 'base' });
}

/** A sorted copy. Rows with no value in the column always come last. */
export function sortMatters(rows, key = DEFAULT_SORT.key, dir = 'asc') {
  const column = COLUMNS.find((c) => c.key === key) ?? COLUMNS[0];
  const sign = dir === 'desc' ? -1 : 1;
  const list = Array.isArray(rows) ? rows.slice() : [];
  return list.sort((x, y) => {
    const a = x?.[column.key];
    const b = y?.[column.key];
    const hasA = hasValue(a);
    const hasB = hasValue(b);
    if (!hasA || !hasB) return hasA === hasB ? 0 : hasA ? -1 : 1;
    const order = compareValues(a, b, column.kind) * sign;
    if (order !== 0) return order;
    return String(x?.matter_number ?? '').localeCompare(String(y?.matter_number ?? ''), 'en', {
      numeric: true,
    });
  });
}

/** Click on a column header: the same column flips direction, a new one starts ascending. */
export function nextSort(sort, key) {
  if (sort?.key === key) return { key, dir: sort.dir === 'asc' ? 'desc' : 'asc' };
  return { key, dir: 'asc' };
}

/** Columns to show: a money column is hidden when none of the rows has a value for it. */
export function visibleColumns(rows) {
  const list = Array.isArray(rows) ? rows : [];
  return COLUMNS.filter((c) => c.kind !== 'money' || list.some((row) => hasValue(row?.[c.key])));
}

// ---- Display helpers ----

/** '1234.5' -> '$1,234.50'; blank for null, empty or unreadable values. */
export function moneyOrBlank(value) {
  if (!hasValue(value)) return '';
  try {
    return formatMoney(text(value));
  } catch {
    return '';
  }
}

export function minutesOrBlank(value) {
  if (value === null || value === undefined || value === '' || !Number.isInteger(Number(value))) return '';
  return formatHours(Number(value));
}

/** '2026-12-07' -> 'Mon 7 Dec 2026'; blank when missing or not a date. */
export function dayLabel(iso) {
  if (!hasValue(iso)) return '';
  try {
    return formatDate(iso, 'weekday') + ' ' + formatDate(iso, 'long').split(' ').pop();
  } catch {
    return '';
  }
}

export function arrangementLabel(value) {
  const map = { HOURLY: 'Hourly', FLAT: 'Flat fee', FLAT_FEE: 'Flat fee', CONTINGENCY: 'Contingency' };
  return map[text(value).toUpperCase()] ?? titleCase(value);
}

export function statusLabel(value) {
  return titleCase(value);
}

/** Days past due as words: 0 or blank -> '', 12 -> '12 days'. */
export function daysLabel(value) {
  const n = Number(value);
  if (value === null || value === undefined || value === '' || !Number.isFinite(n) || n <= 0) return '';
  return n + (n === 1 ? ' day' : ' days');
}

/** Distinct responsible attorneys in the rows as [[id, name]] sorted by name. */
export function responsibleOptions(rows) {
  const seen = new Map();
  for (const row of Array.isArray(rows) ? rows : []) {
    const id = text(row?.responsible_attorney_id);
    const name = text(row?.responsible_attorney_name);
    if (id && name && !seen.has(id)) seen.set(id, name);
  }
  return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
}

/** Whether an API error means "not allowed" (403) or "not found" (404). */
export function errorKind(error) {
  const status = Number(error?.status);
  if (status === 403) return 'forbidden';
  if (status === 404) return 'missing';
  return 'other';
}

export const NO_ACCESS = "You don't have access to this.";
export const NO_MATTER = 'This matter does not exist or is not available to you.';

/** Default date range for the Time tab: the last 90 days up to today (ISO strings). */
export function defaultRange(todayIso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(todayIso ?? ''));
  if (!match) return { from: '', to: '' };
  const end = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  const start = new Date(end.getTime() - 90 * 86400000);
  const iso = (d) => d.toISOString().slice(0, 10);
  return { from: iso(start), to: iso(end) };
}

export function timeQuery(range, status) {
  const params = [];
  if (text(range?.from)) params.push('from=' + encodeURIComponent(range.from));
  if (text(range?.to)) params.push('to=' + encodeURIComponent(range.to));
  params.push('status=' + encodeURIComponent(text(status, 'ALL')));
  return '?' + params.join('&');
}
