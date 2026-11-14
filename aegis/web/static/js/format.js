// Pure formatting helpers (no DOM). Money is formatted from the decimal string the server sends,
// never through floating-point arithmetic.

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function groupThousands(digits) {
  let out = '';
  for (let i = 0; i < digits.length; i += 1) {
    const fromEnd = digits.length - i;
    out += digits[i];
    if (fromEnd > 1 && fromEnd % 3 === 1) out += ',';
  }
  return out;
}

/** '1234.5' -> '$1,234.50'; '-12' -> '-$12.00'. Rounds half away from zero to cents. */
export function formatMoney(value) {
  const text = String(value ?? '').trim();
  const match = /^([+-])?(\d*)(?:\.(\d*))?$/.exec(text);
  if (!match || (match[2] === '' && (match[3] === undefined || match[3] === ''))) {
    throw new TypeError('formatMoney expects a decimal string such as "1234.50", not ' + JSON.stringify(value));
  }
  const negative = match[1] === '-';
  const fraction = (match[3] ?? '').padEnd(3, '0');
  let cents = BigInt(match[2] || '0') * 100n + BigInt(fraction.slice(0, 2));
  if (Number(fraction[2]) >= 5) cents += 1n;
  const whole = (cents / 100n).toString();
  const rest = (cents % 100n).toString().padStart(2, '0');
  const sign = negative && cents !== 0n ? '-' : '';
  return sign + '$' + groupThousands(whole) + '.' + rest;
}

/** Whole minutes -> hours with two decimals: 90 -> '1.50', 100 -> '1.67'. */
export function formatHours(minutes) {
  if (!Number.isInteger(minutes)) {
    throw new TypeError('formatHours expects whole minutes, not ' + JSON.stringify(minutes));
  }
  const negative = minutes < 0;
  const abs = Math.abs(minutes);
  // hundredths of an hour, rounded half up, in integer arithmetic
  const hundredths = Math.floor((abs * 100 * 2 + 60) / 120);
  const whole = Math.floor(hundredths / 100);
  const rest = String(hundredths % 100).padStart(2, '0');
  const sign = negative && hundredths !== 0 ? '-' : '';
  return sign + whole + '.' + rest;
}

function parseIsoDate(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso ?? ''));
  if (!match) {
    throw new TypeError('formatDate expects an ISO date such as "2026-11-13", not ' + JSON.stringify(iso));
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) {
    throw new RangeError('Not a real calendar date: ' + JSON.stringify(iso));
  }
  return date;
}

/**
 * Format the calendar date of an ISO string (the time part, if any, is ignored).
 * style 'weekday' -> 'Fri 13 Nov'; style 'long' (default) -> '13 Nov 2026'.
 */
export function formatDate(iso, style = 'long') {
  const date = parseIsoDate(iso);
  const day = date.getUTCDate();
  const month = MONTHS[date.getUTCMonth()];
  if (style === 'weekday') return DAYS[date.getUTCDay()] + ' ' + day + ' ' + month;
  if (style === 'long') return day + ' ' + month + ' ' + date.getUTCFullYear();
  throw new RangeError("formatDate style must be 'weekday' or 'long', not " + JSON.stringify(style));
}

/** 'Eleanor Vance' -> 'EV'; 'Owen' -> 'O'; '' -> ''. */
export function initials(name) {
  const words = String(name ?? '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return '';
  const first = words[0][0];
  const last = words.length > 1 ? words[words.length - 1][0] : '';
  return (first + last).toUpperCase();
}
