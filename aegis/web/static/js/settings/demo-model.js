// Pure logic for Settings → Reset demo data (docs/demo-edition.md section 11). Tested in
// tests/js/demo-model.test.mjs; the screen lives in ./demo-panel.js.

export const DEFAULT_SEED = 2026;
export const STATE_PATH = '/api/demo/state';
export const RESET_PATH = '/api/demo/reset';
export const CONFIRM_TEXT =
  'This replaces all demo data. Everyone using the demo will see the fresh data.';
export const PROGRESS_TEXT =
  'Resetting the demo data. This can take up to a minute; '
  + 'keep this page open until it finishes.';
export const RUNNING_TEXT = 'A reset is already running. Wait for it to finish, then reload the page.';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const MAX_SEED = 2 ** 31 - 1;

/** A value as display text; null, undefined and their spellings become ''. */
export function text(value) {
  if (value === null || value === undefined) return '';
  const s = String(value).trim();
  return s === 'null' || s === 'undefined' || s === 'None' ? '' : s;
}

/** True only for users in the demo edition who hold reset_demo. */
export function canResetDemo(me) {
  if (!me || me.is_demo !== true) return false;
  return Array.isArray(me.permissions) && me.permissions.includes('reset_demo');
}

/** 'YYYY-MM-DD' when value is a real calendar date written that way, otherwise null. */
export function parseIsoDate(value) {
  const s = text(value);
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (!match) return null;
  const [year, month, day] = match.slice(1).map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  const same = date.getUTCFullYear() === year
    && date.getUTCMonth() === month - 1
    && date.getUTCDate() === day;
  return same ? s : null;
}

/** Local calendar date of now as YYYY-MM-DD. */
function localIso(now) {
  return (
    now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0') + '-'
    + String(now.getDate()).padStart(2, '0')
  );
}

/** The default anchor: the firm's today from /api/me when given, otherwise the browser's today. */
export function defaultAnchor(me, now = new Date()) {
  return parseIsoDate(me?.firm_today) ?? localIso(now);
}

/** "13 Nov 2026" for '2026-11-13', '' for anything else. */
export function formatDay(value) {
  const iso = parseIsoDate(text(value).slice(0, 10));
  if (!iso) return '';
  const [year, month, day] = iso.split('-').map(Number);
  return day + ' ' + MONTHS[month - 1] + ' ' + year;
}

/** "13 Nov 2026 09:14" from an ISO timestamp, read as written (the server's own clock). */
export function formatStamp(value) {
  const s = text(value);
  const day = formatDay(s);
  if (!day) return '';
  const time = /^\d{4}-\d{2}-\d{2}[T ](\d{2}):(\d{2})/.exec(s);
  return time ? day + ' ' + time[1] + ':' + time[2] : day;
}

/** "Demo data: seed 2026, anchor 13 Nov 2026, generated 13 Nov 2026 09:14", leaving out unknown parts. */
export function stateSummary(state) {
  const seed = Number.isInteger(state?.seed) ? String(state.seed) : '';
  const parts = [];
  if (seed) parts.push('seed ' + seed);
  const anchor = formatDay(state?.anchor);
  if (anchor) parts.push('anchor ' + anchor);
  const generated = formatStamp(state?.generated_at);
  if (generated) parts.push('generated ' + generated);
  if (parts.length === 0) return 'No record of the current demo data was found.';
  return 'Demo data: ' + parts.join(', ') + '.';
}

/** Check the form. Returns {ok: true, body} for POST /api/demo/reset or {ok: false, error}. */
export function resetRequest({ seed, anchor } = {}) {
  const seedText = text(seed);
  let seedValue = DEFAULT_SEED;
  if (seedText) {
    if (!/^\d+$/.test(seedText) || Number(seedText) > MAX_SEED) {
      return { ok: false, field: 'seed', error: 'The seed is a whole number, for example 2026.' };
    }
    seedValue = Number(seedText);
  }
  const anchorText = text(anchor);
  if (!anchorText) return { ok: true, body: { seed: seedValue } };
  const iso = parseIsoDate(anchorText);
  if (!iso) {
    return {
      ok: false,
      field: 'anchor',
      error: 'Dates are written YYYY-MM-DD, for example 2026-12-14.',
    };
  }
  return { ok: true, body: { seed: seedValue, anchor: iso } };
}

/** A plain message for a failed reset; RESET_RUNNING gets its own wording. */
export function resetErrorMessage(error) {
  if (error && error.code === 'RESET_RUNNING') return RUNNING_TEXT;
  const message = text(error?.message);
  return message || 'The demo data could not be reset.';
}

/** What to do after a reset: 'sign-in' when the server ended this session, otherwise 'reload'. */
export function afterReset(response) {
  return response && response.sign_in_again === true ? 'sign-in' : 'reload';
}

/** The note shown once the reset is done, with how long it took when the response says so. */
export function doneText(response) {
  const took = response?.took_seconds;
  if (typeof took !== 'number' || !Number.isFinite(took) || took < 0) {
    return 'The demo data was reset. Reloading…';
  }
  return 'The demo data was reset in ' + took.toFixed(1) + ' seconds. Reloading…';
}
