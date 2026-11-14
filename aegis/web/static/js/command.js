// Command box: quick time entry ("t 0.3 mercer draft motion to compel") and navigation ("go time").
// parseCommand and previewLine are pure; runCommand and previewCommand talk to the API through ctx.

import { localIsoDate } from './ui.js';

export const HELP_TEXT =
  'Try "t 0.3 mercer draft motion to compel" (hours, or "18m" for minutes), ' +
  '"go time", "go review" or "go my day".';

const GO_ROUTES = new Map([
  ['time', 'time'],
  ['review', 'review'],
  ['time review', 'review'],
  ['my day', 'my-day'],
  ['myday', 'my-day'],
  ['my-day', 'my-day'],
  ['day', 'my-day'],
  ['matters', 'matters'],
  ['billing', 'billing'],
  ['trust', 'trust'],
  ['reports', 'reports'],
  ['settings', 'settings'],
]);

const MAX_FRACTION_DIGITS = 4;

/**
 * Turn an amount such as '0.3', '1.25', '.5', '2h', '18m' or '18min' into whole minutes, or null.
 * Hours are parsed from the decimal string in integer arithmetic and rounded half up to the minute.
 */
export function parseAmount(text) {
  const value = String(text ?? '').trim().toLowerCase();
  const minuteMatch = /^(\d+)\s*(?:m|min|mins|minutes?)$/.exec(value);
  if (minuteMatch) {
    const minutes = Number(minuteMatch[1]);
    return minutes > 0 && Number.isSafeInteger(minutes) ? { minutes, hours: null } : null;
  }
  const hourMatch = /^(\d*)(?:\.(\d+))?\s*(?:h|hr|hrs|hours?)?$/.exec(value);
  if (!hourMatch || (hourMatch[1] === '' && hourMatch[2] === undefined)) return null;
  const fraction = hourMatch[2] ?? '';
  if (fraction.length > MAX_FRACTION_DIGITS) return null;
  const scale = 10 ** fraction.length;
  const scaled = Number(hourMatch[1] || '0') * scale + Number(fraction || '0');
  // minutes = scaled * 60 / scale, rounded half up, all in integers
  const minutes = Math.floor((scaled * 60 * 2 + scale) / (scale * 2));
  if (!Number.isSafeInteger(minutes) || minutes <= 0) return null;
  const hours = (hourMatch[1] || '0') + (fraction ? '.' + fraction : '');
  return { minutes, hours };
}

/**
 * Parse the command box text.
 *   't 0.3 mercer draft motion' -> {kind: 'time', minutes: 18, hours: '0.3', matterQuery: 'mercer', narrative: 'draft motion'}
 *   't 18m linden call'         -> {kind: 'time', minutes: 18, hours: null, matterQuery: 'linden', narrative: 'call'}
 *   'go my day'                 -> {kind: 'go', route: 'my-day'}
 *   anything else               -> {kind: 'help'}
 */
export function parseCommand(text) {
  const value = String(text ?? '').trim().replace(/\s+/g, ' ');
  const timeMatch = /^(?:t|time)\s+(\S+)\s+(\S+)(?:\s+(.*))?$/i.exec(value);
  if (timeMatch) {
    const amount = parseAmount(timeMatch[1]);
    if (!amount) return { kind: 'help' };
    return {
      kind: 'time',
      minutes: amount.minutes,
      hours: amount.hours,
      matterQuery: timeMatch[2],
      narrative: (timeMatch[3] ?? '').trim(),
    };
  }
  const goMatch = /^go\s+(.+)$/i.exec(value);
  if (goMatch) {
    const route = GO_ROUTES.get(goMatch[1].toLowerCase());
    if (route) return { kind: 'go', route };
  }
  return { kind: 'help' };
}

function shorten(text, max) {
  const value = String(text ?? '');
  return value.length > max ? value.slice(0, max - 1).trimEnd() + '…' : value;
}

/** The one-line preview shown under the command box before a time command is saved. */
export function previewLine(parsed, matter) {
  const title = shorten(matter.title, 40);
  const narrative = parsed.narrative ? ' : "' + parsed.narrative + '"' : ' : (no narrative)';
  return (
    'Draft ' + parsed.minutes + ' min on ' + matter.matter_number + (title ? ' ' + title : '') + narrative +
    ' — Enter to save, Esc to cancel'
  );
}

// The time command waiting for Enter: {text, body, matter}.
let pending = null;

export function cancelCommand(ctx) {
  pending = null;
  if (ctx && typeof ctx.showPreview === 'function') ctx.showPreview(null);
}

async function bestMatter(query, ctx) {
  const params = new URLSearchParams({ q: query, limit: '20' });
  const data = await ctx.api.get('/api/time/matters?' + params.toString());
  const matters = data && Array.isArray(data.matters) ? data.matters : [];
  const lower = query.toLowerCase();
  return matters.find((m) => String(m.matter_number).toLowerCase() === lower) ?? matters[0] ?? null;
}

/**
 * Work out the preview for a time command without saving. ctx = {api, showPreview(text|null, kind)}.
 * Resolves to the pending draft, or null when the text is not a complete time command.
 */
export async function previewCommand(text, ctx) {
  const parsed = parseCommand(text);
  if (parsed.kind !== 'time') {
    pending = null;
    return null;
  }
  let matter;
  try {
    matter = await bestMatter(parsed.matterQuery, ctx);
  } catch (error) {
    pending = null;
    ctx.showPreview(error.message, 'error');
    return null;
  }
  if (!matter) {
    pending = null;
    ctx.showPreview('No open matter matches "' + parsed.matterQuery + '".', 'error');
    return null;
  }
  pending = {
    text: String(text).trim(),
    matter,
    body: {
      matter_id: matter.matter_id,
      entry_date: ctx.today ?? localIsoDate(),
      actual_minutes: parsed.minutes,
      narrative: parsed.narrative,
    },
  };
  ctx.showPreview(previewLine(parsed, matter), 'preview');
  return pending;
}

/**
 * Run the command box text (on Enter). ctx = {api, navigate(hash), toast, showPreview(text|null, kind), today?}.
 * A time command first shows its preview; Enter on the same text again saves the draft.
 * Resolves to {kind, saved?}.
 */
export async function runCommand(text, ctx) {
  const parsed = parseCommand(text);
  if (parsed.kind === 'go') {
    cancelCommand(ctx);
    ctx.navigate('#/' + parsed.route);
    return { kind: 'go', route: parsed.route };
  }
  if (parsed.kind === 'help') {
    pending = null;
    ctx.showPreview(HELP_TEXT, 'help');
    return { kind: 'help' };
  }
  if (!pending || pending.text !== String(text).trim()) {
    // No preview on screen for this text yet: show it; the next Enter saves.
    await previewCommand(text, ctx);
    return { kind: 'time', saved: false };
  }
  const draft = pending;
  try {
    const entry = await ctx.api.post('/api/time/entries', draft.body);
    pending = null;
    ctx.showPreview(null);
    ctx.toast(
      'Saved as a draft: ' + draft.body.actual_minutes + ' min on ' + (entry?.matter_number ?? draft.matter.matter_number),
      'success',
      { label: 'Open Time', onClick: () => ctx.navigate('#/time') },
    );
    return { kind: 'time', saved: true, entry };
  } catch (error) {
    ctx.showPreview(error.message, 'error');
    return { kind: 'time', saved: false, error };
  }
}
