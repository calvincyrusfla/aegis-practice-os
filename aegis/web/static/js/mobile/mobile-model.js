// Pure helpers for the mobile companion at /m/ (no DOM). Tested in tests/js/mobile-model.test.mjs.

import { formatMoney } from '../format.js';

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** Firm time zone, until the firm setting is exposed to the browser (as on the desktop trust screens). */
export const FIRM_TIME_ZONE = 'America/New_York';

/** Quick entry and the minute buttons move in 6-minute steps (one tenth of an hour). */
export const MINUTE_STEP = 6;

export const APPROVE_PERMISSION = 'trust_approve_disbursement';
export const RELEASE_PERMISSION = 'release_own_time';

const TABS = [
  { key: 'timer', label: 'Timer', permission: null },
  { key: 'today', label: 'Today', permission: null },
  { key: 'approvals', label: 'Approvals', permission: APPROVE_PERMISSION },
];

/** A display string that is never "null", "undefined" or "None"; blank values give the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  const lower = out.toLowerCase();
  if (out === '' || lower === 'null' || lower === 'undefined' || lower === 'none') return fallback;
  return out;
}

/** The tabs a user with these permissions sees: Timer and Today always, Approvals only for approvers. */
export function visibleTabs(permissions) {
  const held = new Set(Array.isArray(permissions) ? permissions : []);
  return TABS.filter((tab) => tab.permission === null || held.has(tab.permission)).map((tab) => ({
    key: tab.key,
    label: tab.label,
  }));
}

/** '#approvals' -> 'approvals' when that tab is visible, otherwise the first visible tab. */
export function tabFromHash(hash, tabs) {
  const list = Array.isArray(tabs) ? tabs : [];
  const wanted = String(hash ?? '')
    .replace(/^#\/?/, '')
    .trim()
    .toLowerCase();
  const found = list.find((tab) => tab.key === wanted);
  if (found) return found.key;
  return list.length > 0 ? list[0].key : 'timer';
}

function wholeMinutes(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return 0;
  return Math.max(0, Math.round(number));
}

/** 0 -> '0 min'; 45 -> '45 min'; 60 -> '1 h'; 90 -> '1 h 30 min'. Bad or negative values count as 0. */
export function formatMinutes(minutes) {
  const total = wholeMinutes(minutes);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours === 0) return rest + ' min';
  if (rest === 0) return hours + ' h';
  return hours + ' h ' + rest + ' min';
}

/** 3725 seconds -> '1:02:05'; negative or missing values count as 0. */
export function formatElapsed(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return hours + ':' + String(minutes).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
}

/** Round minutes up to the next 6-minute step: 1 -> 6, 6 -> 6, 7 -> 12. Bad or negative values give 0. */
export function roundToStep(minutes) {
  const total = wholeMinutes(minutes);
  return Math.ceil(total / MINUTE_STEP) * MINUTE_STEP;
}

/**
 * One press of + (direction 1) or - (direction -1): moves to the next 6-minute mark in that direction.
 * 12 + 1 -> 18; 14 + 1 -> 18; 14 - 1 -> 12; 6 - 1 -> 6 (never below one step).
 */
export function stepMinutes(minutes, direction) {
  const total = wholeMinutes(minutes);
  if (direction > 0) return (Math.floor(total / MINUTE_STEP) + 1) * MINUTE_STEP;
  const down = (Math.ceil(total / MINUTE_STEP) - 1) * MINUTE_STEP;
  return Math.max(MINUTE_STEP, down);
}

/** '2025-0042 Harbor lease dispute' from a matter (search result, timer or entry); '' when there is none. */
export function matterLabel(matter) {
  if (!matter) return '';
  const number = text(matter.matter_number);
  const title = text(matter.matter_title ?? matter.title);
  return [number, title].filter(Boolean).join(' ');
}

/** 'DRAFT' -> 'Draft'; 'RELEASED' -> 'Released'; blank -> ''. */
export function statusLabel(status) {
  const value = text(status).toLowerCase().replace(/_/g, ' ');
  return value ? value[0].toUpperCase() + value.slice(1) : '';
}

/** 'TRANSFER_OUT' -> 'Transfer out'; 'DISBURSEMENT' -> 'Disbursement'. */
export function entryTypeLabel(entryType) {
  return statusLabel(entryType);
}

/** The minutes an entry counts for: billable minutes, else actual minutes. */
export function entryMinutes(entry) {
  if (!entry) return 0;
  const billable = entry.billable_minutes;
  if (billable !== null && billable !== undefined && Number.isFinite(Number(billable))) {
    return wholeMinutes(billable);
  }
  return wholeMinutes(entry.actual_minutes);
}

/** Total minutes for the day: the API total when it sends one, otherwise the sum of the entries. */
export function dayTotal(entries, totals) {
  const fromApi = totals ? totals.billable_minutes : undefined;
  if (fromApi !== null && fromApi !== undefined && Number.isFinite(Number(fromApi))) {
    return wholeMinutes(fromApi);
  }
  return (Array.isArray(entries) ? entries : []).reduce((sum, entry) => sum + entryMinutes(entry), 0);
}

/** How many entries are still drafts (what "Release today" would send). */
export function draftCount(entries) {
  return (Array.isArray(entries) ? entries : []).filter((entry) => text(entry?.status) === 'DRAFT').length;
}

/** '2026-12-07' -> 'Mon 7 Dec 2026'; anything else -> ''. */
export function formatLongDate(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso ?? ''));
  if (!match) return '';
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return '';
  return DAYS[date.getUTCDay()] + ' ' + day + ' ' + MONTHS[month - 1] + ' ' + year;
}

/** An ISO instant shown in the firm time zone: 'Mon 7 Dec 2026, 09:05'; bad or blank values -> ''. */
export function formatInstant(iso, timeZone = FIRM_TIME_ZONE) {
  const raw = text(iso);
  if (!raw) return '';
  const moment = new Date(raw);
  if (Number.isNaN(moment.getTime())) return '';
  const parts = {};
  const format = new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  });
  for (const part of format.formatToParts(moment)) parts[part.type] = part.value;
  const day = formatLongDate(parts.year + '-' + parts.month + '-' + parts.day);
  return day ? day + ', ' + parts.hour + ':' + parts.minute : '';
}

/** '1234.5' -> '$1,234.50'; blank or malformed -> ''. */
export function formatAmount(value) {
  const raw = text(value);
  if (!raw) return '';
  try {
    return formatMoney(raw);
  } catch {
    return '';
  }
}

/** Check the quick entry form. Returns '' when it can be saved, otherwise the message to show. */
export function validateQuickEntry({ matterId, minutes, narrative } = {}) {
  if (!text(matterId)) return 'Choose a matter.';
  const value = Number(minutes);
  if (!Number.isInteger(value) || value <= 0) return 'Enter the minutes as a whole number above 0.';
  if (!text(narrative)) return 'Describe the work in the narrative.';
  return '';
}

/** The toast after "Release today": how many entries were released and how many were held back. */
export function releaseSummary(result) {
  const released = Array.isArray(result?.released) ? result.released.length : 0;
  const blocked = Array.isArray(result?.blocked) ? result.blocked.length : 0;
  const plural = (n) => (n === 1 ? '1 entry' : n + ' entries');
  if (released === 0 && blocked === 0) return 'There were no drafts to release.';
  let message = 'Released ' + plural(released) + '.';
  if (blocked > 0) {
    message +=
      ' ' + plural(blocked) + ' held back by the client\'s guidelines. Open Time on the desktop to fix them.';
  }
  return message;
}
