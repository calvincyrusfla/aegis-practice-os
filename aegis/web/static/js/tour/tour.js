// Guided tour engine: a dimmed backdrop with a cut-out around each step's target and a bubble with
// Back / Next / End tour. Progress is saved so a tour carries on after a page reload.
// Pure maths and validation live in tour-model.js.

import { ensureStylesheet, h } from '../ui.js';
import {
  bubblePosition,
  centredPosition,
  clampStep,
  cutoutPanels,
  hasTarget,
  parseProgress,
  POLL_INTERVAL_MS,
  progressRecord,
  stepLabel,
  text,
  tourSteps,
  waitTimeout,
} from './tour-model.js';

export const TOUR_STORAGE_KEY = 'aegis.tour.progress';

const STYLESHEET = '/css/tour.css';
const MISSING_NOTE = 'This part of the screen is not available right now.';
const FOCUSABLE = 'button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])';
const CUTOUT_PAD = 6;

let activeTour = null;

/** Storage that never throws; falls back to window.localStorage, and works without any storage. */
function safeStorage(storage) {
  let store = storage ?? null;
  if (!store) {
    try {
      store = window.localStorage;
    } catch {
      store = null;
    }
  }
  return {
    getItem(key) {
      try {
        return store ? store.getItem(key) : null;
      } catch {
        return null;
      }
    },
    setItem(key, value) {
      try {
        if (store) store.setItem(key, value);
      } catch {
        // Storage full or blocked: the tour still runs, it just will not resume.
      }
    },
    removeItem(key) {
      try {
        if (store) store.removeItem(key);
      } catch {
        // Nothing to clean up.
      }
    },
  };
}

function defaultNavigate(hash) {
  if (window.location.hash !== hash) window.location.hash = hash;
}

function prefersReducedMotion() {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

function isShown(element) {
  if (!element || !element.isConnected) return false;
  const rect = element.getBoundingClientRect();
  return rect.width > 0 || rect.height > 0;
}

function findTarget(step) {
  try {
    if (typeof step.target === 'string' && step.target.trim()) {
      const found = document.querySelector(step.target);
      return isShown(found) ? found : null;
    }
    const spec = step.targetText;
    if (spec && typeof spec.selector === 'string') {
      const wanted = String(spec.text ?? '');
      for (const node of document.querySelectorAll(spec.selector)) {
        if (String(node.textContent ?? '').includes(wanted) && isShown(node)) return node;
      }
    }
  } catch {
    // An invalid selector behaves like a target that never appears.
  }
  return null;
}

function waitForTarget(step, isStale) {
  if (!hasTarget(step)) return Promise.resolve(null);
  const deadline = Date.now() + waitTimeout(step);
  return new Promise((resolve) => {
    const look = () => {
      if (isStale()) return resolve(null);
      const found = findTarget(step);
      if (found || Date.now() >= deadline) return resolve(found);
      setTimeout(look, POLL_INTERVAL_MS);
    };
    look();
  });
}

function viewportSize() {
  return {
    width: document.documentElement.clientWidth || window.innerWidth,
    height: document.documentElement.clientHeight || window.innerHeight,
  };
}

function placeBox(node, box) {
  node.style.top = box.top + 'px';
  node.style.left = box.left + 'px';
  node.style.width = box.width + 'px';
  node.style.height = box.height + 'px';
}

/**
 * Run a tour. options: navigate(hash) to change screens, onEnd({completed}) when it ends,
 * storage (localStorage-like) for resume, startAt (step index). Returns {stop()}.
 */
export function startTour(tour, { navigate, onEnd, storage, startAt = 0 } = {}) {
  if (!tour || !Array.isArray(tour.steps) || tour.steps.length === 0) return { stop() {} };
  if (activeTour) activeTour.stop();
  ensureStylesheet(STYLESHEET);

  const go = typeof navigate === 'function' ? navigate : defaultNavigate;
  const store = safeStorage(storage);
  const steps = tourSteps(tour);
  const tourId = text(tour.id, 'tour');
  const uid = 'tour-' + Math.random().toString(36).slice(2);
  const previousFocus = document.activeElement;

  let index = clampStep(startAt, steps.length);
  let token = 0;
  let stopped = false;
  let target = null;
  let frame = 0;

  const panels = [0, 1, 2, 3].map(() => h('div', { class: 'tour__shade', 'aria-hidden': 'true' }));
  const ring = h('div', { class: 'tour__ring', 'aria-hidden': 'true' });
  const progress = h('p', { class: 'tour-bubble__progress' });
  const title = h('h2', { class: 'tour-bubble__title', id: uid + '-title' });
  const body = h('p', { class: 'tour-bubble__body', id: uid + '-body' });
  const note = h('p', { class: 'tour-bubble__note' }, MISSING_NOTE);
  const backButton = h('button', { type: 'button', class: 'button', onclick: () => back() }, 'Back');
  const nextButton = h(
    'button',
    { type: 'button', class: 'button button--primary', onclick: () => next() },
    'Next',
  );
  const endButton = h(
    'button',
    { type: 'button', class: 'button tour-bubble__end', onclick: () => finish(false) },
    'End tour',
  );
  const arrow = h('span', { class: 'tour-bubble__arrow', 'aria-hidden': 'true' });
  const bubble = h(
    'div',
    {
      class: 'tour-bubble',
      role: 'dialog',
      'aria-modal': 'true',
      'aria-labelledby': uid + '-title',
      'aria-describedby': uid + '-body',
      tabindex: '-1',
    },
    arrow,
    h(
      'div',
      { class: 'tour-bubble__content' },
      h(
        'div',
        { class: 'tour-bubble__live', 'aria-live': 'polite', 'aria-atomic': 'true' },
        progress,
        title,
        body,
        note,
      ),
      h(
        'div',
        { class: 'tour-bubble__actions' },
        backButton,
        h('span', { class: 'tour-bubble__spacer' }),
        endButton,
        nextButton,
      ),
    ),
  );
  const root = h('div', { class: 'tour tour--waiting', 'data-tour-id': tourId }, ...panels, ring, bubble);

  function layout() {
    frame = 0;
    if (stopped) return;
    const viewport = viewportSize();
    if (target && !target.isConnected) target = findTarget(steps[index]);
    bubble.style.width = '';
    const size = { width: bubble.offsetWidth, height: bubble.offsetHeight };
    let position;
    if (target) {
      const rect = target.getBoundingClientRect();
      const cut = cutoutPanels(rect, viewport, CUTOUT_PAD);
      cut.panels.forEach((panel, i) => placeBox(panels[i], panel));
      placeBox(ring, cut.hole);
      ring.hidden = false;
      position = bubblePosition({
        target: cut.hole,
        bubble: size,
        viewport,
        placement: steps[index].placement ?? 'auto',
      });
    } else {
      placeBox(panels[0], { top: 0, left: 0, width: viewport.width, height: viewport.height });
      for (const panel of panels.slice(1)) placeBox(panel, { top: 0, left: 0, width: 0, height: 0 });
      ring.hidden = true;
      position = centredPosition(size, viewport);
    }
    bubble.style.top = position.top + 'px';
    bubble.style.left = position.left + 'px';
    bubble.style.width = position.width + 'px';
    bubble.dataset.placement = position.placement;
    if (position.arrow) bubble.style.setProperty('--tour-arrow-offset', position.arrow.offset + 'px');
    else bubble.style.removeProperty('--tour-arrow-offset');
  }

  function scheduleLayout() {
    if (!frame && !stopped) frame = window.requestAnimationFrame(layout);
  }

  function render(step, missing) {
    progress.textContent = stepLabel(index, steps.length);
    title.textContent = text(step.title, 'Tour');
    body.textContent = text(step.body);
    note.hidden = !missing;
    backButton.disabled = index === 0;
    endButton.hidden = Boolean(step.done);
    nextButton.textContent = index === steps.length - 1 ? 'Done' : 'Next';
  }

  async function show(i) {
    const mine = ++token;
    index = clampStep(i, steps.length);
    const step = steps[index];
    if (step.done) store.removeItem(TOUR_STORAGE_KEY);
    else store.setItem(TOUR_STORAGE_KEY, JSON.stringify(progressRecord(tourId, index)));
    target = null;
    root.classList.add('tour--waiting');
    if (typeof step.route === 'string' && step.route && window.location.hash !== step.route) go(step.route);

    const found = await waitForTarget(step, () => stopped || mine !== token);
    if (stopped || mine !== token) return;
    target = found;
    render(step, hasTarget(step) && !found);
    if (target) {
      try {
        const behavior = prefersReducedMotion() ? 'auto' : 'smooth';
        target.scrollIntoView({ block: 'center', inline: 'nearest', behavior });
      } catch {
        target.scrollIntoView();
      }
    }
    layout();
    root.classList.remove('tour--waiting');
    nextButton.focus();
  }

  function next() {
    if (root.classList.contains('tour--waiting')) return;
    if (index >= steps.length - 1) finish(true);
    else show(index + 1);
  }

  function back() {
    if (root.classList.contains('tour--waiting') || index === 0) return;
    show(index - 1);
  }

  function onKey(event) {
    if (stopped) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      finish(false);
      return;
    }
    if (event.key === 'Tab') {
      const items = [...bubble.querySelectorAll(FOCUSABLE)].filter((node) => !node.hidden);
      event.preventDefault();
      event.stopPropagation();
      if (items.length === 0) return bubble.focus();
      const at = items.indexOf(document.activeElement);
      const step = event.shiftKey ? -1 : 1;
      items[(at + step + items.length) % items.length].focus();
      return;
    }
    const forward = event.key === 'ArrowRight' || event.key === 'ArrowDown';
    const backward = event.key === 'ArrowLeft' || event.key === 'ArrowUp';
    const enter = event.key === 'Enter';
    if (!forward && !backward && !enter) return;
    event.stopPropagation();
    if (enter && event.target instanceof HTMLButtonElement) return; // The button handles its own Enter.
    event.preventDefault();
    if (backward) back();
    else next();
  }

  function onFocusIn(event) {
    if (stopped || bubble.contains(event.target)) return;
    if (root.classList.contains('tour--waiting')) bubble.focus();
    else nextButton.focus();
  }

  function finish(completed) {
    if (stopped) return;
    stopped = true;
    token += 1;
    if (frame) window.cancelAnimationFrame(frame);
    document.removeEventListener('keydown', onKey, true);
    document.removeEventListener('focusin', onFocusIn, true);
    window.removeEventListener('resize', scheduleLayout);
    window.removeEventListener('scroll', scheduleLayout, true);
    root.remove();
    store.removeItem(TOUR_STORAGE_KEY);
    if (activeTour === controller) activeTour = null;
    if (previousFocus && previousFocus.isConnected && typeof previousFocus.focus === 'function') {
      previousFocus.focus();
    }
    if (typeof onEnd === 'function') onEnd({ completed, tour_id: tourId });
  }

  const controller = { stop: () => finish(false) };
  activeTour = controller;

  document.addEventListener('keydown', onKey, true);
  document.addEventListener('focusin', onFocusIn, true);
  window.addEventListener('resize', scheduleLayout);
  window.addEventListener('scroll', scheduleLayout, true);
  document.body.append(root);
  bubble.focus();
  show(index);
  return controller;
}

/**
 * Carry on with a tour saved in storage (after a page reload). Returns the {stop()} controller,
 * or null when nothing recent was saved or the saved tour is not in the list.
 */
export function resumeTour(tours, { navigate, storage, onEnd } = {}) {
  const store = safeStorage(storage);
  const raw = store.getItem(TOUR_STORAGE_KEY);
  if (raw === null || raw === undefined) return null;
  const saved = parseProgress(raw);
  const list = Array.isArray(tours) ? tours : [];
  const tour = saved ? list.find((item) => item && item.id === saved.tour_id) : null;
  if (!tour) {
    store.removeItem(TOUR_STORAGE_KEY);
    return null;
  }
  return startTour(tour, { navigate, onEnd, storage, startAt: saved.step });
}
