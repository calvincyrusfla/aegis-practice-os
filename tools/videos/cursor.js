// Cursor overlay for recorded videos. Injected with page.addInitScript before any page script runs.
// It draws an arrow cursor that glides to targets, a ripple on click and a highlight outline.
// Every element ignores the pointer (pointer-events: none) and is hidden from screen readers.
(() => {
  if (window.__aegisCursor) return;

  const Z = '2147483647';
  const ARROW =
    '<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 28 28">'
    + '<path d="M3 2 L3 22 L8.5 17 L12.5 26 L16 24.5 L12 15.5 L19.5 15.5 Z" '
    + 'fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';

  let x = window.innerWidth / 2 || 960;
  let y = window.innerHeight / 2 || 540;
  let cursor = null;
  let frame = 0;

  function host() {
    return document.body || document.documentElement;
  }

  function overlay(tag) {
    const el = document.createElement(tag);
    el.setAttribute('aria-hidden', 'true');
    el.setAttribute('data-video-overlay', '');
    el.style.position = 'fixed';
    el.style.pointerEvents = 'none';
    el.style.zIndex = Z;
    return el;
  }

  function ensureCursor() {
    if (cursor && cursor.isConnected) return cursor;
    const parent = host();
    if (!parent) return null;
    cursor = overlay('div');
    cursor.innerHTML = ARROW;
    cursor.style.left = '0';
    cursor.style.top = '0';
    cursor.style.width = '28px';
    cursor.style.height = '28px';
    cursor.style.filter = 'drop-shadow(0 1px 2px rgba(0,0,0,0.35))';
    cursor.style.transform = `translate(${x}px, ${y}px)`;
    parent.appendChild(cursor);
    return cursor;
  }

  function place() {
    const el = ensureCursor();
    if (el) el.style.transform = `translate(${x - 3}px, ${y - 2}px)`;
  }

  function ease(t) {
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  /** Glides the cursor to (tx, ty) in ms milliseconds; resolves when it arrives. */
  function moveTo(tx, ty, ms = 500) {
    cancelAnimationFrame(frame);
    const fromX = x;
    const fromY = y;
    const started = performance.now();
    return new Promise((resolve) => {
      const step = (now) => {
        const t = ms <= 0 ? 1 : Math.min(1, (now - started) / ms);
        const k = ease(t);
        x = fromX + (tx - fromX) * k;
        y = fromY + (ty - fromY) * k;
        place();
        if (t < 1) frame = requestAnimationFrame(step);
        else resolve();
      };
      frame = requestAnimationFrame(step);
    });
  }

  /** A short expanding ring where a click lands. */
  function ripple(rx = x, ry = y) {
    const parent = host();
    if (!parent) return;
    const ring = overlay('div');
    ring.style.left = `${rx - 22}px`;
    ring.style.top = `${ry - 22}px`;
    ring.style.width = '44px';
    ring.style.height = '44px';
    ring.style.borderRadius = '50%';
    ring.style.border = '3px solid rgba(37, 99, 235, 0.9)';
    ring.style.background = 'rgba(37, 99, 235, 0.18)';
    ring.style.transform = 'scale(0.3)';
    ring.style.opacity = '1';
    ring.style.transition = 'transform 450ms ease-out, opacity 450ms ease-out';
    parent.appendChild(ring);
    requestAnimationFrame(() => {
      ring.style.transform = 'scale(1.4)';
      ring.style.opacity = '0';
    });
    setTimeout(() => ring.remove(), 600);
    place();
  }

  /** A rounded outline around a rectangle for ms milliseconds. */
  function highlight(rect, ms = 1800) {
    const parent = host();
    if (!parent || !rect) return;
    const box = overlay('div');
    const padding = 6;
    box.style.left = `${rect.x - padding}px`;
    box.style.top = `${rect.y - padding}px`;
    box.style.width = `${rect.width + padding * 2}px`;
    box.style.height = `${rect.height + padding * 2}px`;
    box.style.borderRadius = '10px';
    box.style.border = '3px solid #F2994A';
    box.style.boxShadow = '0 0 0 6px rgba(242, 153, 74, 0.25)';
    box.style.opacity = '0';
    box.style.transition = 'opacity 200ms ease-in-out';
    parent.appendChild(box);
    requestAnimationFrame(() => {
      box.style.opacity = '1';
    });
    setTimeout(() => {
      box.style.opacity = '0';
      setTimeout(() => box.remove(), 250);
    }, Math.max(0, ms - 250));
    place();
  }

  window.__aegisCursor = {
    moveTo,
    ripple,
    highlight,
    position: () => ({ x, y }),
    show: () => place(),
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', place, { once: true });
  } else {
    place();
  }
})();
