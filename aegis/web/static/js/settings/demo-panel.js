// Settings → Reset demo data (docs/demo-edition.md section 11): shows the current seed, anchor and
// generated time, and resets the demo data with POST /api/demo/reset. Pure logic lives in
// ./demo-model.js.

import { confirmDialog, h } from '../ui.js';
import {
  CONFIRM_TEXT,
  DEFAULT_SEED,
  PROGRESS_TEXT,
  RESET_PATH,
  STATE_PATH,
  afterReset,
  canResetDemo,
  defaultAnchor,
  doneText,
  resetErrorMessage,
  resetRequest,
  stateSummary,
} from './demo-model.js';

/** Reload the page; when the server ended the session, drop the route so sign-in shows. */
function reloadPage(next) {
  if (next === 'sign-in') {
    try {
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    } catch {
      window.location.hash = '';
    }
  }
  window.location.reload();
}

export async function renderDemoPanel(container, ctx) {
  let alive = true;
  let running = false;
  const me = ctx?.me ?? {};
  const api = ctx?.api;
  const stop = () => {
    alive = false;
  };

  const root = h('div', { class: 'demo-reset' }, h('h2', {}, 'Reset demo data'));
  container.replaceChildren(root);
  if (!canResetDemo(me) || !api) {
    root.append(
      h('p', { class: 'muted' }, 'Resetting the demo data is only available in the demo edition.'),
    );
    return stop;
  }

  const summary = h(
    'p',
    { class: 'muted demo-reset__state', role: 'status' },
    'Loading the current demo data…',
  );
  const seedInput = h('input', {
    class: 'input',
    id: 'demo-reset-seed',
    name: 'seed',
    type: 'number',
    min: '0',
    step: '1',
    inputmode: 'numeric',
    value: String(DEFAULT_SEED),
    'aria-describedby': 'demo-reset-seed-hint',
  });
  const anchorInput = h('input', {
    class: 'input',
    id: 'demo-reset-anchor',
    name: 'anchor',
    type: 'date',
    value: defaultAnchor(me),
    'aria-describedby': 'demo-reset-anchor-hint',
  });
  const button = h('button', { type: 'submit', class: 'button button--primary' }, 'Reset');
  const progress = h('p', { class: 'demo-reset__progress', role: 'status', 'aria-live': 'polite' });
  const problem = h('p', { class: 'error', role: 'alert', hidden: true });
  const form = h(
    'form',
    { class: 'demo-reset__form', novalidate: true },
    h('label', { for: seedInput.id }, 'Seed'),
    seedInput,
    h(
      'p',
      { class: 'muted', id: 'demo-reset-seed-hint' },
      'The same seed and anchor always give the same demo data.',
    ),
    h('label', { for: anchorInput.id }, 'Anchor date'),
    anchorInput,
    h(
      'p',
      { class: 'muted', id: 'demo-reset-anchor-hint' },
      'Dates in the demo data are placed around this day.',
    ),
    h('div', { class: 'demo-reset__actions' }, button),
    progress,
    problem,
  );
  root.append(
    h('p', {}, 'Put the demo back to a known state. ' + CONFIRM_TEXT),
    summary,
    form,
  );

  function showProblem(message) {
    problem.textContent = message;
    problem.hidden = !message;
  }

  function setBusy(busy) {
    running = busy;
    seedInput.disabled = busy;
    anchorInput.disabled = busy;
    button.disabled = busy;
    if (busy) form.setAttribute('aria-busy', 'true');
    else form.removeAttribute('aria-busy');
  }

  async function loadState() {
    try {
      const state = await api.get(STATE_PATH);
      if (!alive) return;
      summary.textContent = stateSummary(state);
    } catch (error) {
      if (!alive) return;
      summary.textContent = resetErrorMessage(error);
    }
  }

  async function reset(event) {
    event.preventDefault();
    if (running) return;
    showProblem('');
    const request = resetRequest({ seed: seedInput.value, anchor: anchorInput.value });
    if (!request.ok) {
      showProblem(request.error);
      (request.field === 'anchor' ? anchorInput : seedInput).focus();
      return;
    }
    const { confirmed } = await confirmDialog({
      title: 'Reset the demo data?',
      body: CONFIRM_TEXT,
      confirmLabel: 'Reset',
    });
    if (!confirmed || !alive) return;
    setBusy(true);
    progress.textContent = PROGRESS_TEXT;
    let response;
    try {
      response = await api.post(RESET_PATH, request.body);
    } catch (error) {
      if (!alive) return;
      setBusy(false);
      progress.textContent = '';
      showProblem(resetErrorMessage(error));
      return;
    }
    progress.textContent = doneText(response);
    reloadPage(afterReset(response));
  }

  form.addEventListener('submit', reset);
  await loadState();
  return stop;
}
