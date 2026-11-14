// Pure logic for the Time Review screen (no DOM). Minutes are integers throughout.

/** Measured minutes of a suggestion, or null when nothing was measured. */
export function suggestedMinutes(signal) {
  const m = signal ? signal.measured_minutes : null;
  return Number.isInteger(m) && m >= 0 ? m : null;
}

/** Minutes a suggestion would bill: rounded up to the increment (default 6). 0 stays 0. */
export function previewBillable(minutes, increment = 6) {
  if (!Number.isInteger(minutes) || minutes <= 0) return 0;
  if (!Number.isInteger(increment) || increment <= 1) return minutes;
  return Math.ceil(minutes / increment) * increment;
}

/**
 * Values for the four day-bar tiles from a GET /api/review result.
 * meterPct is released/target as a whole percent, floored and capped at 100 (0 without a target).
 */
export function dayBar(review) {
  const released = (review && review.released_minutes) || 0;
  const target = (review && review.target_minutes) || 0;
  const open = ((review && review.suggestions) || []).filter((s) => s.status === 'OPEN');
  let suggested = 0;
  for (const s of open) suggested += suggestedMinutes(s) ?? 0;
  let flags = 0;
  for (const d of (review && review.drafts) || []) flags += d.flag_count || 0;
  const meterPct = target > 0 ? Math.min(100, Math.floor((released * 100) / target)) : 0;
  return {
    releasedMinutes: released,
    targetMinutes: target,
    suggestedMinutes: suggested,
    suggestedCount: open.length,
    flagCount: flags,
    meterPct,
  };
}

/** Move a focus index by delta, clamped to 0..length-1. Returns -1 for an empty list. */
export function nextIndex(current, delta, length) {
  if (!(length > 0)) return -1;
  const from = Number.isInteger(current) && current >= 0 ? current : delta > 0 ? -1 : length;
  return Math.max(0, Math.min(length - 1, from + delta));
}

/** Merging needs two or more suggestions, all still OPEN. */
export function canMerge(selected) {
  return Array.isArray(selected) && selected.length >= 2 && selected.every((s) => s.status === 'OPEN');
}

/**
 * Starting narrative for a merged draft. Joining narratives with '; ' would be block billing, so this
 * returns only the first narrative (falling back to the title) and the user edits it before merging.
 */
export function mergeNarrative(signals) {
  const first = (signals || [])[0];
  if (!first) return '';
  return first.suggested_narrative || first.title || '';
}
