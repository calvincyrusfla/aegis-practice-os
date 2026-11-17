// Shared UI helpers for the Aegis shell and its views. DOM code only runs when called.

/**
 * Create an element: h('button', {class: 'button', onclick: fn, disabled: true}, 'Save').
 * Attributes that are undefined, null or false are skipped; true sets an empty boolean attribute;
 * on* keys add event listeners; children are nodes or strings, null and undefined are skipped.
 */
export function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Add <link rel="stylesheet" href="..."> to the document head once. */
export function ensureStylesheet(href) {
  for (const link of document.querySelectorAll('link[rel="stylesheet"]')) {
    if (link.getAttribute('href') === href) return link;
  }
  const link = h('link', { rel: 'stylesheet', href });
  document.head.append(link);
  return link;
}

// ---- Toast ----

let toastRegion = null;
let toastTimer = null;

function toastLiveRegion() {
  if (toastRegion && toastRegion.isConnected) return toastRegion;
  toastRegion = h('div', { class: 'toast-region', role: 'status', 'aria-live': 'polite' });
  document.body.append(toastRegion);
  return toastRegion;
}

/** Show a short message; kind is 'info', 'success' or 'error'; action is {label, onClick} or null. */
export function toast(message, kind = 'info', action = null) {
  const region = toastLiveRegion();
  const safeKind = ['info', 'success', 'error'].includes(kind) ? kind : 'info';
  const close = () => {
    region.replaceChildren();
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = null;
  };
  const item = h(
    'div',
    { class: 'toast toast--' + safeKind },
    h('span', { class: 'toast__message' }, message),
    action
      ? h(
          'button',
          {
            type: 'button',
            class: 'button toast__action',
            onclick: () => {
              close();
              action.onClick();
            },
          },
          action.label,
        )
      : null,
    h('button', { type: 'button', class: 'toast__close', 'aria-label': 'Dismiss', onclick: close }, '×'),
  );
  region.replaceChildren(item);
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(close, 6000);
  return item;
}

// ---- Confirm dialog ----

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

/**
 * Ask the user to confirm. Resolves to {confirmed, reason}. With requireReason the confirm button
 * stays disabled until the reason has at least minReasonLength characters.
 */
export function confirmDialog({ title, body, confirmLabel = 'Confirm', requireReason = false, minReasonLength = 10 }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const titleId = 'dialog-title-' + Math.random().toString(36).slice(2);
    const reasonInput = requireReason
      ? h('textarea', { class: 'input dialog__reason', id: titleId + '-reason', rows: '3' })
      : null;
    const hint = requireReason
      ? h('p', { class: 'muted dialog__hint' }, 'Give a reason of at least ' + minReasonLength + ' characters.')
      : null;
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const confirmButton = h(
      'button',
      { type: 'button', class: 'button button--primary', disabled: requireReason },
      confirmLabel,
    );
    const dialog = h(
      'dialog',
      { class: 'dialog', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, title),
      body ? (body instanceof Node ? body : h('p', { class: 'dialog__body' }, body)) : null,
      reasonInput ? h('label', { class: 'dialog__label', for: reasonInput.id }, 'Reason') : null,
      reasonInput,
      hint,
      h('div', { class: 'dialog__actions' }, cancelButton, confirmButton),
    );

    let done = false;
    const finish = (confirmed) => {
      if (done) return;
      done = true;
      const reason = reasonInput ? reasonInput.value.trim() : '';
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve({ confirmed, reason });
    };

    if (reasonInput) {
      reasonInput.addEventListener('input', () => {
        confirmButton.disabled = reasonInput.value.trim().length < minReasonLength;
      });
    }
    cancelButton.addEventListener('click', () => finish(false));
    confirmButton.addEventListener('click', () => {
      if (!confirmButton.disabled) finish(true);
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(false);
    });
    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        finish(false);
        return;
      }
      if (event.key !== 'Tab') return;
      const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => !node.disabled);
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });

    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    (reasonInput ?? cancelButton).focus();
  });
}

// ---- Single-key shortcuts ----

const shortcutMaps = new Set();
let shortcutListener = null;

export function isTypingTarget(target) {
  if (!target || typeof target !== 'object') return false;
  const tag = String(target.tagName ?? '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (target.isContentEditable) return true;
  return typeof target.closest === 'function' && Boolean(target.closest('[contenteditable=""], [contenteditable="true"]'));
}

function onShortcutKey(event) {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (isTypingTarget(event.target)) return;
  if (document.querySelector('dialog[open]')) return;
  for (const map of shortcutMaps) {
    const handler = map[event.key] ?? map[event.key.toLowerCase()];
    if (typeof handler === 'function') {
      event.preventDefault();
      handler(event);
      return;
    }
  }
}

/** Register {key: handler} single-key shortcuts; keys typed in inputs and editable areas are ignored. */
export function registerShortcuts(map) {
  shortcutMaps.add(map);
  if (!shortcutListener) {
    shortcutListener = onShortcutKey;
    window.addEventListener('keydown', shortcutListener);
  }
}

/** Remove a map given to registerShortcuts. */
export function unregisterShortcuts(map) {
  shortcutMaps.delete(map);
  if (shortcutMaps.size === 0 && shortcutListener) {
    window.removeEventListener('keydown', shortcutListener);
    shortcutListener = null;
  }
}

// ---- Firm time zone ----

function browserTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

/** The firm's IANA time zone (set by app.js from /api/me), or the browser's zone until it is known. */
export function firmTimeZone() {
  const root = typeof document === 'undefined' ? null : document.documentElement;
  const zone = String(root?.dataset?.firmTimezone ?? '').trim();
  if (zone) {
    try {
      new Intl.DateTimeFormat('en-US', { timeZone: zone });
      return zone;
    } catch {
      // an unknown zone name: use the browser's zone
    }
  }
  return browserTimeZone();
}

/** The calendar date of the moment as YYYY-MM-DD in the firm time zone (now by default). */
export function localIsoDate(date = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: firmTimeZone(),
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date);
  const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
  return get('year') + '-' + get('month') + '-' + get('day');
}

/** Today as YYYY-MM-DD in the firm time zone; now can be injected for tests. */
export function firmToday(now = new Date()) {
  return localIsoDate(now);
}

/** Call fn once ms milliseconds have passed without another call. */
export function debounce(fn, ms) {
  let handle = null;
  const debounced = (...args) => {
    if (handle) clearTimeout(handle);
    handle = setTimeout(() => {
      handle = null;
      fn(...args);
    }, ms);
  };
  debounced.cancel = () => {
    if (handle) clearTimeout(handle);
    handle = null;
  };
  return debounced;
}
