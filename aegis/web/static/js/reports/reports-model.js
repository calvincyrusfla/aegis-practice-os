// Pure logic for the Reports screen: catalog grouping, filter defaults, query string and hash,
// and cell formatting. No DOM here, so node --test can load it.

import { firmToday } from '../ui.js';

export const GROUP_ORDER = ['Time', 'Billing', 'Receivables', 'Trust'];
export const ACCOUNTING_KEY = 'accounting';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** Query parameter name for each list filter field. */
export const LIST_PARAMS = {
  timekeepers: 'timekeeper_id',
  clients: 'client_id',
  matters: 'matter_id',
  practice_areas: 'practice_area',
};

export const LIST_PARAM_NAMES = Object.values(LIST_PARAMS);

function pad(n) {
  return String(n).padStart(2, '0');
}

function isoOf(year, month, day) {
  return year + '-' + pad(month) + '-' + pad(day);
}

/** Today as YYYY-MM-DD in the firm time zone. */
export function todayIso(now = new Date()) {
  return firmToday(now);
}

/** First and last day of the month before the one containing today. */
export function lastMonthRange(today = todayIso()) {
  const [y, m] = String(today).split('-').map(Number);
  const year = m === 1 ? y - 1 : y;
  const month = m === 1 ? 12 : m - 1;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return { from: isoOf(year, month, 1), to: isoOf(year, month, lastDay) };
}

/** First day of the month `months` before today's month through the last day of the month before. */
export function lastMonthsRange(months, today = todayIso()) {
  const count = Math.max(1, Number(months) || 1);
  const end = lastMonthRange(today);
  const [y, m] = end.from.split('-').map(Number);
  const index = y * 12 + (m - 1) - (count - 1);
  return { from: isoOf(Math.floor(index / 12), (index % 12) + 1, 1), to: end.to };
}

const THREE_MONTH_KEYS = ['billing_register', 'realization', 'collections'];

/** Reports whose default range is the last three full months. */
export function usesQuarterRange(report) {
  return THREE_MONTH_KEYS.includes(report?.key) || report?.group === 'Billing' || report?.group === 'Receivables';
}

/** Columns worth showing: ids and keys (*_id, *_key) are never table columns. */
export function visibleColumns(columns) {
  return (columns ?? []).filter((column) => !/_(id|key)$/.test(String(column?.key ?? '')));
}

/** Turn an options list from /api/reports/options into {id, label} items. */
export function pickItems(kind, list) {
  const out = [];
  for (const item of list ?? []) {
    if (item === null || item === undefined) continue;
    if (typeof item === 'string') {
      out.push({ id: item, label: item });
    } else if (kind === 'matters') {
      const label = [item.number, item.title].filter((x) => x !== null && x !== undefined && x !== '').join(' - ');
      out.push({ id: String(item.id), label: label || String(item.id) });
    } else {
      out.push({ id: String(item.id), label: String(item.name ?? item.id) });
    }
  }
  return out;
}

/** Items whose label contains every word of query (case-insensitive), at most limit. */
export function searchOptions(items, query, limit = 50) {
  const words = String(query ?? '').toLowerCase().split(/\s+/).filter(Boolean);
  const out = [];
  for (const item of items ?? []) {
    const label = String(item.label).toLowerCase();
    if (words.every((word) => label.includes(word))) out.push(item);
    if (out.length >= limit) break;
  }
  return out;
}

/** Group the catalog by its group, known groups first, reports sorted by title. */
export function groupCatalog(reports) {
  const byGroup = new Map();
  for (const report of reports ?? []) {
    const name = report.group || 'Other';
    if (!byGroup.has(name)) byGroup.set(name, []);
    byGroup.get(name).push(report);
  }
  const rank = (name) => {
    const i = GROUP_ORDER.indexOf(name);
    return i === -1 ? GROUP_ORDER.length : i;
  };
  return [...byGroup.keys()]
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((group) => ({
      group,
      reports: byGroup.get(group).slice().sort((a, b) => String(a.title).localeCompare(String(b.title))),
    }));
}

export function hasFilter(report, name) {
  return Array.isArray(report?.filters) && report.filters.includes(name);
}

/** Default filter values for a report. */
export function defaultFilters(report, today = todayIso()) {
  const filters = {
    date_from: '',
    date_to: '',
    as_of: '',
    timekeeper_id: [],
    client_id: [],
    matter_id: [],
    practice_area: [],
    bank_account_id: '',
    group_by: '',
  };
  if (hasFilter(report, 'date_range')) {
    const range = usesQuarterRange(report) ? lastMonthsRange(3, today) : lastMonthRange(today);
    filters.date_from = range.from;
    filters.date_to = range.to;
  }
  if (hasFilter(report, 'as_of')) filters.as_of = today;
  if (hasFilter(report, 'group_by')) filters.group_by = (report.group_by_options ?? [])[0] ?? '';
  return filters;
}

/** Split "a, b  c" into ['a','b','c'], dropping blanks and repeats. */
export function parseList(text) {
  const out = [];
  for (const part of String(text ?? '').split(/[\s,;]+/)) {
    if (part && !out.includes(part)) out.push(part);
  }
  return out;
}

function pairsFor(report, filters) {
  const f = filters ?? {};
  const pairs = [];
  const add = (key, value) => {
    if (value !== undefined && value !== null && String(value) !== '') pairs.push([key, String(value)]);
  };
  if (!report || hasFilter(report, 'date_range')) {
    add('date_from', f.date_from);
    add('date_to', f.date_to);
  }
  if (!report || hasFilter(report, 'as_of')) add('as_of', f.as_of);
  for (const [field, param] of Object.entries(LIST_PARAMS)) {
    if (!report || hasFilter(report, field)) {
      for (const value of f[param] ?? []) add(param, value);
    }
  }
  if (!report || hasFilter(report, 'matter')) {
    for (const value of f.matter_id ?? []) add('matter_id', value);
  }
  if (!report || hasFilter(report, 'bank_account')) add('bank_account_id', f.bank_account_id);
  if (!report || hasFilter(report, 'group_by')) add('group_by', f.group_by);
  return pairs;
}

/** Query string (without '?') with list params repeated. Only the report's own filters are sent. */
export function buildQuery(report, filters) {
  return pairsFor(report, filters)
    .map(([k, v]) => encodeURIComponent(k) + '=' + encodeURIComponent(v))
    .join('&');
}

/** '#/reports/<key>?...' for a report and its filters. */
export function buildHash(key, filters, report = null) {
  const query = buildQuery(report, filters);
  return '#/reports/' + encodeURIComponent(key) + (query ? '?' + query : '');
}

/** Parse '#/reports/<key>?a=1&b=2' into {key, filters}; key is '' when none. */
export function parseHash(hash) {
  const text = String(hash ?? '').replace(/^#\/?/, '');
  const [path, ...rest] = text.split('?');
  const segments = path.split('/');
  let key = '';
  if (segments[0] === 'reports' && segments[1]) {
    try {
      key = decodeURIComponent(segments[1]);
    } catch {
      key = segments[1];
    }
  }
  const filters = {};
  const query = rest.join('?');
  if (query) {
    for (const part of query.split('&')) {
      if (!part) continue;
      const eq = part.indexOf('=');
      const decode = (s) => {
        try {
          return decodeURIComponent(s.replace(/\+/g, ' '));
        } catch {
          return s;
        }
      };
      const name = decode(eq === -1 ? part : part.slice(0, eq));
      const value = eq === -1 ? '' : decode(part.slice(eq + 1));
      if (LIST_PARAM_NAMES.includes(name)) {
        if (!Array.isArray(filters[name])) filters[name] = [];
        if (value !== '') filters[name].push(value);
      } else {
        filters[name] = value;
      }
    }
  }
  return { key, filters };
}

/** Defaults overlaid with whatever the hash carried. */
export function mergeFilters(report, fromHash, today = todayIso()) {
  const merged = defaultFilters(report, today);
  for (const [name, value] of Object.entries(fromHash ?? {})) {
    if (!(name in merged)) continue;
    merged[name] = Array.isArray(merged[name]) ? (Array.isArray(value) ? value : []) : String(value ?? '');
  }
  if (hasFilter(report, 'group_by')) {
    const options = report.group_by_options ?? [];
    if (!options.includes(merged.group_by)) merged.group_by = options[0] ?? '';
  }
  return merged;
}

/** Missing required input, or '' when the report can run. */
export function missingRequired(report, filters) {
  if (!report) return '';
  if (hasFilter(report, 'matter') && (filters.matter_id ?? []).length === 0) return 'Enter a matter id.';
  if (report.key === 'trust_journal' && !filters.bank_account_id) return 'Enter a trust account id.';
  if (hasFilter(report, 'group_by') && !filters.group_by) return 'Choose how to group the report.';
  return '';
}

function groupThousands(digits) {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

/** '1234.5' -> '$1,234.50'; '-12' -> '-$12.00'. Works in integer cents, rounding half away from zero. */
export function formatMoneyCents(value) {
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(String(value ?? '').trim());
  if (!match || (match[2] === '' && !match[3])) return '';
  const frac = (match[3] ?? '').padEnd(3, '0');
  let cents = BigInt(match[2] || '0') * 100n + BigInt(frac.slice(0, 2));
  if (frac[2] >= '5') cents += 1n;
  const whole = cents / 100n;
  const rest = cents % 100n;
  const negative = match[1] === '-' && cents > 0n;
  return (negative ? '-' : '') + '$' + groupThousands(String(whole)) + '.' + String(rest).padStart(2, '0');
}

/** 90 -> '1.50'. */
export function formatMinutes(value) {
  const n = Number(value);
  if (value === null || value === undefined || value === '' || !Number.isFinite(n)) return '';
  return (Math.round((n / 60) * 100) / 100).toFixed(2);
}

/** '2026-10-01' -> '1 Oct 2026'. */
export function formatIsoDate(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ''));
  if (!match) return value === null || value === undefined ? '' : String(value);
  return Number(match[3]) + ' ' + MONTHS[Number(match[2]) - 1] + ' ' + match[1];
}

/** 87.5 -> '87.5%'. */
export function formatPercent(value) {
  const n = Number(value);
  if (value === null || value === undefined || value === '' || !Number.isFinite(n)) return '';
  return n.toFixed(1) + '%';
}

/** Text for a cell of the given kind; never the word null. */
export function formatCell(value, kind) {
  if (value === null || value === undefined) return '';
  switch (kind) {
    case 'money':
      return formatMoneyCents(value);
    case 'minutes':
      return formatMinutes(value);
    case 'hours': {
      const n = Number(value);
      return value === '' || !Number.isFinite(n) ? '' : n.toFixed(2);
    }
    case 'percent':
      return formatPercent(value);
    case 'date':
      return formatIsoDate(value);
    case 'count': {
      const n = Number(value);
      return value === '' || !Number.isFinite(n) ? '' : String(Math.round(n));
    }
    default:
      return String(value);
  }
}

const NUMERIC_KINDS = ['money', 'minutes', 'hours', 'percent', 'count'];

export function isNumericKind(kind) {
  return NUMERIC_KINDS.includes(kind);
}

/** Label for a group_by option, 'practice_area' -> 'Practice area'. */
export function optionLabel(option) {
  const text = String(option ?? '').replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}
