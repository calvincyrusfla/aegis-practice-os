// Pure helpers for the guided tour engine (no DOM). Tested in tests/js/tour-model.test.mjs.

export const PLACEMENTS = ['top', 'bottom', 'left', 'right', 'auto'];
export const DEFAULT_WAIT_MS = 600;
export const MAX_WAIT_MS = 5000;
export const POLL_INTERVAL_MS = 100;
export const PROGRESS_MAX_AGE_MS = 12 * 60 * 60 * 1000;

/** Space between the target and the bubble, the smallest distance to the viewport edge, arrow inset. */
export const BUBBLE_GAP = 12;
export const VIEWPORT_MARGIN = 8;
export const ARROW_INSET = 16;

const OPPOSITE = { top: 'bottom', bottom: 'top', left: 'right', right: 'left' };
// The bubble edge that carries the arrow, for each placement of the bubble relative to the target.
const ARROW_EDGE = { top: 'bottom', bottom: 'top', left: 'right', right: 'left' };

/** A display string that is never "null", "undefined" or "None"; blank values give the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  const lower = out.toLowerCase();
  if (out === '' || lower === 'null' || lower === 'undefined' || lower === 'none') return fallback;
  return out;
}

function isBlank(value) {
  return typeof value !== 'string' || text(value) === '';
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** Problems with a tour definition, as readable sentences; an empty list means the tour is usable. */
export function validateTour(tour) {
  if (!isPlainObject(tour)) return ['The tour is missing.'];
  const problems = [];
  if (isBlank(tour.id)) problems.push('The tour has no id.');
  if (isBlank(tour.title)) problems.push('The tour has no title.');
  if (tour.role_keys !== undefined && !Array.isArray(tour.role_keys)) {
    problems.push('The tour role keys must be a list.');
  }
  if (!Array.isArray(tour.steps) || tour.steps.length === 0) {
    problems.push('The tour has no steps.');
    return problems;
  }
  tour.steps.forEach((step, index) => {
    const name = 'Step ' + (index + 1);
    if (!isPlainObject(step)) {
      problems.push(name + ' is not a step.');
      return;
    }
    if (isBlank(step.title)) problems.push(name + ' has no title.');
    if (isBlank(step.body)) problems.push(name + ' has no body.');
    if (step.placement !== undefined && step.placement !== null && !PLACEMENTS.includes(step.placement)) {
      problems.push(name + ' has an unknown placement; use top, bottom, left, right or auto.');
    }
    if (step.wait_ms !== undefined && step.wait_ms !== null) {
      const wait = step.wait_ms;
      if (typeof wait !== 'number' || !Number.isFinite(wait) || wait < 0 || wait > MAX_WAIT_MS) {
        problems.push(name + ' waits too long or too little; wait_ms must be 0 to ' + MAX_WAIT_MS + '.');
      }
    }
    if (step.route !== undefined && step.route !== null) {
      if (typeof step.route !== 'string' || !step.route.startsWith('#')) {
        problems.push(name + ' has a route that is not a hash such as #/calendar.');
      }
    }
    if (step.target !== undefined && step.target !== null && isBlank(step.target)) {
      problems.push(name + ' has an empty target selector.');
    }
    if (step.targetText !== undefined && step.targetText !== null) {
      const spec = step.targetText;
      if (!isPlainObject(spec) || isBlank(spec.selector) || isBlank(spec.text)) {
        problems.push(name + ' needs both a selector and a text to find its target.');
      }
    }
  });
  return problems;
}

/** Milliseconds to keep looking for a step's target after navigating (wait_ms times five). */
export function waitTimeout(step) {
  const wait = step?.wait_ms;
  const ms = typeof wait === 'number' && Number.isFinite(wait) ? wait : DEFAULT_WAIT_MS;
  return Math.min(Math.max(ms, 0), MAX_WAIT_MS) * 5;
}

/** True when the step points at something on screen (otherwise it is a centred card). */
export function hasTarget(step) {
  if (!step) return false;
  if (!isBlank(step.target)) return true;
  return isPlainObject(step.targetText) && !isBlank(step.targetText.selector);
}

/** "Step N of M" with N counted from one. */
export function stepLabel(index, count) {
  return 'Step ' + (index + 1) + ' of ' + count;
}

/** The closing card added after a tour's own steps. */
export function doneStep(tour) {
  const title = text(tour?.title);
  return {
    route: null,
    target: null,
    title: 'Tour complete',
    body: title
      ? 'You have finished the tour "' + title + '". Choose Done to go back to work.'
      : 'You have finished the tour. Choose Done to go back to work.',
    placement: 'auto',
    done: true,
  };
}

/** The steps the engine shows: the tour's steps followed by the closing card. */
export function tourSteps(tour) {
  const steps = Array.isArray(tour?.steps) ? tour.steps.filter(isPlainObject) : [];
  return [...steps, doneStep(tour)];
}

/** A step index kept inside 0 .. count - 1. */
export function clampStep(step, count) {
  const n = Number.isInteger(step) ? step : 0;
  return Math.min(Math.max(n, 0), Math.max(count - 1, 0));
}

function rectOf(rect) {
  const top = Number(rect?.top) || 0;
  const left = Number(rect?.left) || 0;
  const width = Math.max(Number(rect?.width) || 0, 0);
  const height = Math.max(Number(rect?.height) || 0, 0);
  return { top, left, width, height, right: left + width, bottom: top + height };
}

function clamp(value, low, high) {
  return Math.min(Math.max(value, low), Math.max(low, high));
}

/** A bubble centred in the viewport, used for steps without a target. */
export function centredPosition(bubble, viewport, margin = VIEWPORT_MARGIN) {
  const vw = Number(viewport?.width) || 0;
  const vh = Number(viewport?.height) || 0;
  const width = Math.max(Math.min(Number(bubble?.width) || 0, vw - 2 * margin), 0);
  const height = Number(bubble?.height) || 0;
  return {
    top: Math.round(clamp((vh - height) / 2, margin, vh - height - margin)),
    left: Math.round(clamp((vw - width) / 2, margin, vw - width - margin)),
    width: Math.round(width),
    placement: 'center',
    arrow: null,
  };
}

/**
 * Where to put the bubble next to a target. All rects are viewport coordinates
 * ({top, left, width, height}); bubble is {width, height}. Returns {top, left, width, placement,
 * arrow: {edge, offset}} where placement is the side actually used (it flips when the asked side
 * has no room) and arrow.offset is measured along the bubble edge that carries the arrow.
 */
export function bubblePosition({ target, bubble, viewport, placement = 'auto', gap = BUBBLE_GAP,
  margin = VIEWPORT_MARGIN }) {
  if (!target) return centredPosition(bubble, viewport, margin);
  const t = rectOf(target);
  const vw = Number(viewport?.width) || 0;
  const vh = Number(viewport?.height) || 0;
  const width = Math.max(Math.min(Number(bubble?.width) || 0, vw - 2 * margin), 0);
  const height = Number(bubble?.height) || 0;

  const room = { top: t.top, bottom: vh - t.bottom, left: t.left, right: vw - t.right };
  const need = { top: height, bottom: height, left: width, right: width };
  const fits = (side) => room[side] >= need[side] + gap + margin;

  let side;
  const asked = PLACEMENTS.includes(placement) ? placement : 'auto';
  if (asked !== 'auto' && fits(asked)) side = asked;
  else if (asked !== 'auto' && fits(OPPOSITE[asked])) side = OPPOSITE[asked];
  else side = ['bottom', 'top', 'right', 'left'].find(fits);
  if (!side) side = room.bottom >= room.top ? 'bottom' : 'top';

  const centreX = t.left + t.width / 2;
  const centreY = t.top + t.height / 2;
  let top;
  let left;
  if (side === 'bottom') {
    top = t.bottom + gap;
    left = centreX - width / 2;
  } else if (side === 'top') {
    top = t.top - gap - height;
    left = centreX - width / 2;
  } else if (side === 'right') {
    left = t.right + gap;
    top = centreY - height / 2;
  } else {
    left = t.left - gap - width;
    top = centreY - height / 2;
  }
  left = clamp(left, margin, vw - width - margin);
  top = clamp(top, margin, vh - height - margin);

  const vertical = side === 'top' || side === 'bottom';
  const along = vertical ? centreX - left : centreY - top;
  const length = vertical ? width : height;
  const offset = clamp(along, Math.min(ARROW_INSET, length / 2), length - ARROW_INSET);
  return {
    top: Math.round(top),
    left: Math.round(left),
    width: Math.round(width),
    placement: side,
    arrow: { edge: ARROW_EDGE[side], offset: Math.round(offset) },
  };
}

/**
 * The four dimmed panels around a target (padded by pad), clipped to the viewport, plus the hole.
 * Each panel is {top, left, width, height}.
 */
export function cutoutPanels(target, viewport, pad = 6) {
  const vw = Number(viewport?.width) || 0;
  const vh = Number(viewport?.height) || 0;
  const t = rectOf(target);
  const top = clamp(t.top - pad, 0, vh);
  const bottom = clamp(t.bottom + pad, top, vh);
  const left = clamp(t.left - pad, 0, vw);
  const right = clamp(t.right + pad, left, vw);
  const hole = { top, left, width: right - left, height: bottom - top };
  return {
    hole,
    panels: [
      { top: 0, left: 0, width: vw, height: top },
      { top: bottom, left: 0, width: vw, height: vh - bottom },
      { top, left: 0, width: left, height: bottom - top },
      { top, left: right, width: vw - right, height: bottom - top },
    ],
  };
}

/** The progress record saved while a tour runs. */
export function progressRecord(tourId, step, now = new Date()) {
  return { tour_id: String(tourId), step: Number.isInteger(step) && step >= 0 ? step : 0,
    saved_at: now.toISOString() };
}

/**
 * Read saved progress (a JSON string or an object). Returns {tour_id, step, saved_at} or null when
 * it is missing, malformed, from the future or older than 12 hours.
 */
export function parseProgress(raw, now = new Date()) {
  let value = raw;
  if (typeof raw === 'string') {
    try {
      value = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!isPlainObject(value)) return null;
  if (isBlank(value.tour_id)) return null;
  if (!Number.isInteger(value.step) || value.step < 0) return null;
  if (typeof value.saved_at !== 'string') return null;
  const saved = Date.parse(value.saved_at);
  if (!Number.isFinite(saved)) return null;
  const age = now.getTime() - saved;
  if (age < -60 * 1000 || age > PROGRESS_MAX_AGE_MS) return null;
  return { tour_id: value.tour_id, step: value.step, saved_at: value.saved_at };
}

/** Tours offered to someone with these role keys; a tour without role keys is for everyone. */
export function toursForRoles(tours, roleKeys) {
  const mine = new Set(Array.isArray(roleKeys) ? roleKeys.map(String) : []);
  return (Array.isArray(tours) ? tours : []).filter((tour) => {
    if (!isPlainObject(tour)) return false;
    const keys = Array.isArray(tour.role_keys) ? tour.role_keys : [];
    return keys.length === 0 || keys.some((key) => mine.has(String(key)));
  });
}
