// Pure logic for the technician panel (/tech/). No DOM access; tested by tests/js/tech-model.test.mjs.
// The colour rules mirror aegis/branding/theme.py so the preview warns exactly as the server does.

export const DEFAULT_PRIMARY = '#1E3A5F';
export const DEFAULT_ACCENT = '#C8A464';
export const DEFAULT_BAR = '#0F1E36';
export const WHITE = '#FFFFFF';
export const DARK_TEXT = '#0F1E36';
export const MIN_TEXT_CONTRAST = 4.5;
export const MIN_PAIR_CONTRAST = 1.3;
export const HOVER_DARKEN = 0.08;
export const BAR_DARKEN = 0.11;

export const MIN_REASON_LENGTH = 10;
export const MIN_MINUTES = 30;
export const MAX_MINUTES = 480;
export const DEFAULT_MINUTES = 240;

export const TABS = [
  { key: 'branding', label: 'Branding', href: '#/branding' },
  { key: 'support', label: 'Support access', href: '#/support' },
  { key: 'firm', label: 'Firm', href: '#/firm' },
  { key: 'health', label: 'Health', href: '#/health' },
  { key: 'activity', label: 'Activity', href: '#/activity' },
];

export const US_TIMEZONES = [
  { value: 'America/New_York', label: 'Eastern (New York)' },
  { value: 'America/Chicago', label: 'Central (Chicago)' },
  { value: 'America/Denver', label: 'Mountain (Denver)' },
  { value: 'America/Phoenix', label: 'Mountain, no daylight saving (Phoenix)' },
  { value: 'America/Los_Angeles', label: 'Pacific (Los Angeles)' },
  { value: 'America/Anchorage', label: 'Alaska (Anchorage)' },
  { value: 'Pacific/Honolulu', label: 'Hawaii (Honolulu)' },
];

const SESSION_STATUS_LABELS = {
  REQUESTED: 'Waiting for approval',
  APPROVED: 'Approved',
  DENIED: 'Denied',
  ENDED: 'Ended',
  EXPIRED: 'Expired',
};

const ACTIVITY_LABELS = {
  SIGN_IN: 'Signed in',
  SIGN_IN_FAILED: 'Sign-in failed',
  SIGN_OUT: 'Signed out',
  SETTINGS_CHANGE: 'Settings change',
  SUPPORT_REQUESTED: 'Support requested',
  SUPPORT_APPROVED: 'Support approved',
  SUPPORT_DENIED: 'Support denied',
  SUPPORT_ENDED: 'Support ended',
  SUPPORT_EXPIRED: 'Support expired',
  DATA_VIEW: 'Data viewed',
};

/** A display string: never "null", "undefined" or "None". */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const s = String(value).trim();
  if (s === '' || s === 'null' || s === 'undefined' || s === 'None') return fallback;
  return s;
}

// ---- Colours ----

const HEX_RE = /^#[0-9A-Fa-f]{6}$/;

/** True for a #RRGGBB colour. */
export function isHex(value) {
  return typeof value === 'string' && HEX_RE.test(value);
}

/** '#rrggbb', 'rrggbb' or ' #RRGGBB ' -> '#RRGGBB'; anything else -> ''. */
export function normalizeHex(value) {
  if (typeof value !== 'string') return '';
  let s = value.trim();
  if (!s.startsWith('#')) s = '#' + s;
  return isHex(s) ? s.toUpperCase() : '';
}

function parseHex(color) {
  const hex = normalizeHex(color);
  if (!hex) throw new Error('Not a #RRGGBB colour: ' + String(color));
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
}

function channel(c) {
  const s = c / 255;
  return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}

/** WCAG 2.1 relative luminance of a #RRGGBB colour. */
export function relativeLuminance(color) {
  const [r, g, b] = parseHex(color);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG 2.1 contrast ratio between two colours (1 to 21). */
export function contrastRatio(a, b) {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/** White or the darkest token text colour, whichever reads better on color. */
export function readableOn(color) {
  return contrastRatio(color, WHITE) >= contrastRatio(color, DARK_TEXT) ? WHITE : DARK_TEXT;
}

/** '4.53:1' */
export function ratioLabel(ratio) {
  return (Number.isFinite(ratio) ? ratio.toFixed(2) : '0.00') + ':1';
}

/** Warnings for a primary/accent pair, worded as in aegis/branding/theme.py check_pair. */
export function checkPair(primary, accent) {
  const p = normalizeHex(primary);
  const a = normalizeHex(accent);
  const warnings = [];
  if (!p || !a) {
    const hint = ' is not a colour. Use the form #RRGGBB, for example #1E3A5F.';
    if (!p) warnings.push('The primary colour' + hint);
    if (!a) warnings.push('The accent colour' + hint);
    return warnings;
  }
  for (const [label, color] of [['primary', p], ['accent', a]]) {
    const ratio = contrastRatio(color, readableOn(color));
    if (ratio < MIN_TEXT_CONTRAST) {
      warnings.push(
        `Text on the ${label} colour ${color} has a contrast of ${ratioLabel(ratio)}, ` +
          `below the ${MIN_TEXT_CONTRAST}:1 minimum. Pick a darker or lighter colour.`,
      );
    }
  }
  const pair = contrastRatio(p, a);
  if (pair < MIN_PAIR_CONTRAST) {
    warnings.push(
      `The primary ${p} and accent ${a} colours are too similar (${ratioLabel(pair)}). ` +
        'Pick an accent that stands apart from the primary colour.',
    );
  }
  return warnings;
}

function toHex(rgb) {
  return '#' + rgb.map((v) => v.toString(16).padStart(2, '0')).join('').toUpperCase();
}

// HLS conversions matching Python's colorsys.
function rgbToHls(r, g, b) {
  const maxc = Math.max(r, g, b);
  const minc = Math.min(r, g, b);
  const l = (minc + maxc) / 2;
  if (minc === maxc) return [0, l, 0];
  const s = l <= 0.5 ? (maxc - minc) / (maxc + minc) : (maxc - minc) / (2 - maxc - minc);
  const rc = (maxc - r) / (maxc - minc);
  const gc = (maxc - g) / (maxc - minc);
  const bc = (maxc - b) / (maxc - minc);
  let h;
  if (r === maxc) h = bc - gc;
  else if (g === maxc) h = 2 + rc - bc;
  else h = 4 + gc - rc;
  h = (((h / 6) % 1) + 1) % 1;
  return [h, l, s];
}

function hueValue(m1, m2, hue) {
  const hh = ((hue % 1) + 1) % 1;
  if (hh < 1 / 6) return m1 + (m2 - m1) * hh * 6;
  if (hh < 0.5) return m2;
  if (hh < 2 / 3) return m1 + (m2 - m1) * (2 / 3 - hh) * 6;
  return m1;
}

function hlsToRgb(h, l, s) {
  if (s === 0) return [l, l, l];
  const m2 = l <= 0.5 ? l * (1 + s) : l + s - l * s;
  const m1 = 2 * l - m2;
  return [hueValue(m1, m2, h + 1 / 3), hueValue(m1, m2, h), hueValue(m1, m2, h - 1 / 3)];
}

const clamp = (v) => Math.max(0, Math.min(255, Math.round(v * 255)));

/** Lower the HSL lightness of color by amount (0 to 1), keeping hue and saturation. */
export function darken(color, amount) {
  const [r, g, b] = parseHex(color);
  const [h, l, s] = rgbToHls(r / 255, g / 255, b / 255);
  const rgb = hlsToRgb(h, Math.max(0, l - amount), s);
  return toHex(rgb.map(clamp));
}

/** The colours the preview card uses, as theme_tokens would compute them. */
export function previewColors(primary, accent) {
  const p = normalizeHex(primary) || DEFAULT_PRIMARY;
  const a = normalizeHex(accent) || DEFAULT_ACCENT;
  const bar = p === DEFAULT_PRIMARY ? DEFAULT_BAR : darken(p, BAR_DARKEN);
  return {
    primary: p,
    primaryInk: readableOn(p),
    primaryHover: darken(p, HOVER_DARKEN),
    accent: a,
    accentInk: readableOn(a),
    bar,
    barInk: readableOn(bar),
  };
}

// ---- Durations ----

/** 30 -> '30 minutes', 60 -> '1 hour', 90 -> '1 hour 30 minutes', 240 -> '4 hours'. */
export function minutesLabel(minutes) {
  const n = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(n / 60);
  const rest = n % 60;
  const parts = [];
  if (hours > 0) parts.push(hours + (hours === 1 ? ' hour' : ' hours'));
  if (rest > 0 || hours === 0) parts.push(rest + (rest === 1 ? ' minute' : ' minutes'));
  return parts.join(' ');
}

/** Choices for the support session length: 30 minutes to 8 hours in 30-minute steps. */
export function lengthOptions() {
  const out = [];
  for (let m = MIN_MINUTES; m <= MAX_MINUTES; m += 30) out.push({ value: m, label: minutesLabel(m) });
  return out;
}

/** Whole minutes from now until iso (never below 0), or null when iso is not a date. */
export function minutesUntil(iso, now = new Date()) {
  const when = Date.parse(text(iso));
  if (Number.isNaN(when)) return null;
  return Math.max(0, Math.ceil((when - now.getTime()) / 60000));
}

/** 'Expires in 1 hour 5 minutes' or 'Expired'; '' when iso is not a date. */
export function expiresInLabel(iso, now = new Date()) {
  const left = minutesUntil(iso, now);
  if (left === null) return '';
  return left === 0 ? 'Expired' : 'Expires in ' + minutesLabel(left);
}

// ---- Validation ----

/** An error message for a support request, or '' when it is fine. */
export function validateSupportRequest(reason, minutes) {
  if (text(reason).length < MIN_REASON_LENGTH) {
    return 'Give a reason of at least ' + MIN_REASON_LENGTH + ' characters.';
  }
  const m = Number(minutes);
  if (!Number.isInteger(m) || m < MIN_MINUTES || m > MAX_MINUTES) {
    return 'Choose a length between 30 minutes and 8 hours.';
  }
  return '';
}

/** Split a textarea into trimmed, non-empty lines. */
export function linesFromText(value) {
  return String(value ?? '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

/** Address lines (array or null) -> textarea value. */
export function textFromLines(lines) {
  return Array.isArray(lines) ? lines.map((l) => text(l)).filter(Boolean).join('\n') : '';
}

// ---- Routes ----

/** '#/support' -> {name: 'support'}; empty or unknown -> {name: 'branding'}. */
export function parseRoute(hash) {
  const raw = text(hash).replace(/^#\/?/, '').split(/[/?]/)[0].toLowerCase();
  const found = TABS.find((tab) => tab.key === raw);
  return { name: found ? found.key : 'branding' };
}

// ---- Labels ----

export function sessionStatusLabel(status) {
  return SESSION_STATUS_LABELS[text(status)] ?? text(status, 'Unknown');
}

export function activityKindLabel(kind) {
  return ACTIVITY_LABELS[text(kind)] ?? text(kind, 'Unknown');
}

/** ISO date-time -> local 'Nov 17, 2026, 9:05 AM'; '' when missing or invalid. */
export function dateTimeText(iso) {
  const when = Date.parse(text(iso));
  if (Number.isNaN(when)) return '';
  return new Date(when).toLocaleString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

/** 1536 -> '1.5 KB'; '' for a missing or negative value. */
export function bytesLabel(bytes) {
  const n = Number(bytes);
  if (bytes === null || bytes === undefined || !Number.isFinite(n) || n < 0) return '';
  const units = ['bytes', 'KB', 'MB', 'GB', 'TB'];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  if (unit === 0) return Math.round(value) + ' bytes';
  return (value >= 10 ? Math.round(value) : Math.round(value * 10) / 10) + ' ' + units[unit];
}

/** The message of an error body {code, message} or FastAPI {detail}. */
export function errorMessage(body, fallback = 'Something went wrong. Try again.') {
  if (!body || typeof body !== 'object') return fallback;
  const message = text(body.message);
  if (message) return message;
  if (typeof body.detail === 'string') return text(body.detail, fallback);
  if (Array.isArray(body.detail)) return 'Some fields are not right. Check the form.';
  return fallback;
}

/** Rows of an activity answer: a list, or {activity|entries|items: [...]}. */
export function activityRows(data) {
  if (Array.isArray(data)) return data;
  for (const key of ['activity', 'entries', 'items']) {
    if (Array.isArray(data?.[key])) return data[key];
  }
  return [];
}

/** The branding PUT body from the form's values. */
export function brandingPayload(values) {
  const v = values ?? {};
  return {
    app_name: text(v.app_name),
    short_name: text(v.short_name),
    primary_color: normalizeHex(v.primary_color),
    accent_color: normalizeHex(v.accent_color),
    letterhead: {
      firm_name: text(v.firm_name),
      address_lines: linesFromText(v.address_lines),
      phone: text(v.phone),
      email: text(v.email),
      website: text(v.website),
    },
    portal_name: text(v.portal_name),
    email_sender_name: text(v.email_sender_name),
    hide_powered_by: Boolean(v.hide_powered_by),
  };
}
