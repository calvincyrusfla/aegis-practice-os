// Mobile companion at /m/: running timer and quick time entry, today's entries, trust approvals.
// Same API and permissions as the desktop app (docs/portal-rules.md Rules 16 and 17).

import { ApiError, del, get, post } from '../api.js';
import { debounce, h, localIsoDate, toast } from '../ui.js';
import {
  dayTotal,
  draftCount,
  entryMinutes,
  entryTypeLabel,
  formatAmount,
  formatElapsed,
  formatInstant,
  formatLongDate,
  formatMinutes,
  MINUTE_STEP,
  matterLabel,
  RELEASE_PERMISSION,
  releaseSummary,
  roundToStep,
  statusLabel,
  stepMinutes,
  tabFromHash,
  text,
  validateQuickEntry,
  visibleTabs,
} from './mobile-model.js';

const DEMO_TEXT = 'Demo edition: every name, matter and amount here is fictional.';
const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

let me = null;
let tabs = [];
let viewNo = 0;
let cleanup = [];

const root = () => document.getElementById('m-root');
const message = (error) => (error instanceof Error ? error.message : String(error));
const showError = (error) => toast(message(error), 'error');

function runCleanup() {
  for (const fn of cleanup) fn();
  cleanup = [];
}

function setDemoBanner(isDemo) {
  const banner = document.getElementById('demo-banner');
  if (!banner) return;
  banner.textContent = isDemo ? DEMO_TEXT : '';
  banner.hidden = !isDemo;
}

// ---- Dialog (bottom sheet) ----

/**
 * Open a modal sheet with role=dialog. reason = {label, required} adds a text box.
 * onConfirm(reason) may throw; its message is shown in the sheet and the sheet stays open.
 */
function openSheet({ title, body, confirmLabel, danger = false, reason = null, onConfirm }) {
  const previous = document.activeElement;
  const id = 'm-sheet-' + Math.random().toString(36).slice(2);
  const reasonBox = reason
    ? h('textarea', {
        id: id + '-reason',
        class: 'm-input',
        rows: '3',
        'aria-required': reason.required ? 'true' : null,
      })
    : null;
  const error = h('p', { class: 'm-error', role: 'alert' });
  const cancel = h('button', { type: 'button', class: 'm-btn' }, 'Cancel');
  const confirm = h(
    'button',
    { type: 'button', class: danger ? 'm-btn m-btn--danger' : 'm-btn m-btn--primary' },
    confirmLabel,
  );
  const sheet = h(
    'div',
    { class: 'm-sheet', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': id + '-title' },
    h('h2', { id: id + '-title', class: 'm-sheet__title' }, title),
    body ? (body instanceof Node ? body : h('p', { class: 'm-sheet__body' }, body)) : null,
    reasonBox ? h('label', { class: 'm-label', for: reasonBox.id }, reason.label) : null,
    reasonBox,
    error,
    h('div', { class: 'm-sheet__actions' }, cancel, confirm),
  );
  const overlay = h('div', { class: 'm-overlay' }, sheet);

  let busy = false;
  const close = () => {
    overlay.remove();
    if (previous && typeof previous.focus === 'function') previous.focus();
  };
  cancel.addEventListener('click', () => {
    if (!busy) close();
  });
  overlay.addEventListener('mousedown', (event) => {
    if (event.target === overlay && !busy) close();
  });
  confirm.addEventListener('click', async () => {
    if (busy) return;
    const value = reasonBox ? reasonBox.value.trim() : '';
    if (reason && reason.required && !value) {
      error.textContent = 'Enter ' + reason.label.toLowerCase() + '.';
      reasonBox.focus();
      return;
    }
    busy = true;
    confirm.disabled = true;
    cancel.disabled = true;
    error.textContent = '';
    try {
      await onConfirm(value);
      close();
    } catch (failure) {
      error.textContent = message(failure);
      busy = false;
      confirm.disabled = false;
      cancel.disabled = false;
      confirm.focus();
    }
  });
  sheet.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      if (!busy) close();
      return;
    }
    if (event.key !== 'Tab') return;
    const items = [...sheet.querySelectorAll(FOCUSABLE)].filter((node) => !node.disabled);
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
  document.body.append(overlay);
  (reasonBox ?? cancel).focus();
}

// ---- Matter search ----

/** A labelled matter search (GET /api/time/matters?q=). Returns {node, selected(), clear()}. */
function matterPicker(idBase, label) {
  let chosen = null;
  let requestNo = 0;
  const input = h('input', {
    id: idBase + '-q',
    class: 'm-input',
    type: 'search',
    autocomplete: 'off',
    placeholder: 'Matter number, title or client',
    'aria-controls': idBase + '-results',
  });
  const results = h('ul', { id: idBase + '-results', class: 'm-results', 'aria-label': 'Matching matters' });
  const chosenLine = h('div', { class: 'm-chosen', hidden: true });
  const searchBox = h('div', { class: 'm-search' }, input, results);

  const showChosen = () => {
    if (!chosen) {
      chosenLine.hidden = true;
      chosenLine.replaceChildren();
      searchBox.hidden = false;
      return;
    }
    const change = h('button', { type: 'button', class: 'm-btn m-btn--small' }, 'Change');
    change.addEventListener('click', () => {
      chosen = null;
      showChosen();
      input.focus();
    });
    chosenLine.replaceChildren(
      h(
        'span',
        { class: 'm-chosen__text' },
        h('span', { class: 'm-mono' }, matterLabel(chosen)),
        text(chosen.client_name) ? h('span', { class: 'm-muted' }, text(chosen.client_name)) : null,
      ),
      change,
    );
    chosenLine.hidden = false;
    searchBox.hidden = true;
  };

  const search = debounce(async () => {
    const q = input.value.trim();
    const mine = ++requestNo;
    if (!q) {
      results.replaceChildren();
      return;
    }
    try {
      const data = await get('/api/time/matters?q=' + encodeURIComponent(q) + '&limit=10');
      if (mine !== requestNo) return;
      const matters = data?.matters ?? [];
      if (matters.length === 0) {
        results.replaceChildren(h('li', { class: 'm-muted' }, 'No open matter matches.'));
        return;
      }
      results.replaceChildren(
        ...matters.map((matter) => {
          const pick = h(
            'button',
            { type: 'button', class: 'm-result' },
            h('span', { class: 'm-mono' }, matterLabel(matter)),
            text(matter.client_name) ? h('span', { class: 'm-muted' }, text(matter.client_name)) : null,
          );
          pick.addEventListener('click', () => {
            chosen = matter;
            input.value = '';
            results.replaceChildren();
            showChosen();
          });
          return h('li', {}, pick);
        }),
      );
    } catch (error) {
      if (mine !== requestNo) return;
      results.replaceChildren(h('li', { class: 'm-error', role: 'alert' }, message(error)));
    }
  }, 250);
  input.addEventListener('input', search);
  cleanup.push(() => search.cancel());

  const node = h(
    'div',
    { class: 'm-field' },
    h('label', { class: 'm-label', for: input.id }, label),
    chosenLine,
    searchBox,
  );
  return {
    node,
    selected: () => chosen,
    clear: () => {
      chosen = null;
      input.value = '';
      results.replaceChildren();
      showChosen();
    },
  };
}

// ---- Timer tab ----

function renderTimerTab(main, mine) {
  const timerSlot = h('section', { class: 'm-card', 'aria-labelledby': 'm-timer-title' });
  main.replaceChildren(timerSlot, quickEntryCard());

  let timer = null;
  let fetchedAt = 0;
  let busy = false;

  const elapsedNow = () => {
    if (!timer) return 0;
    const extra = timer.state === 'RUNNING' ? Math.floor((Date.now() - fetchedAt) / 1000) : 0;
    return (Number(timer.elapsed_seconds) || 0) + extra;
  };

  const setTimer = (next) => {
    timer = next && next.state !== 'STOPPED' ? next : null;
    fetchedAt = Date.now();
    draw();
  };

  const act = (work) => async () => {
    if (busy) return;
    busy = true;
    try {
      await work();
    } catch (error) {
      showError(error);
    } finally {
      busy = false;
    }
  };

  const path = (verb) => '/api/timers/' + encodeURIComponent(timer.timer_id) + '/' + verb;

  const pauseOrResume = act(async () => {
    setTimer(await post(path(timer.state === 'RUNNING' ? 'pause' : 'resume'), {}));
  });
  const stop = act(async () => {
    await post(path('stop'), {});
    setTimer(null);
    toast('Timer stopped. A draft entry was saved.', 'success');
  });
  const discard = () =>
    openSheet({
      title: 'Discard this timer?',
      body: 'The time on it is not saved.',
      confirmLabel: 'Discard',
      danger: true,
      onConfirm: async () => {
        await del('/api/timers/' + encodeURIComponent(timer.timer_id));
        setTimer(null);
        toast('Timer discarded.', 'info');
      },
    });

  const picker = matterPicker('m-timer-matter', 'Matter');
  const narrative = h('input', { id: 'm-timer-narrative', class: 'm-input', type: 'text' });
  const start = act(async () => {
    const body = {};
    const matter = picker.selected();
    if (matter) body.matter_id = matter.matter_id;
    if (narrative.value.trim()) body.narrative = narrative.value.trim();
    setTimer(await post('/api/timers/start', body));
    picker.clear();
    narrative.value = '';
  });

  function draw() {
    if (mine !== viewNo) return;
    const title = h('h2', { id: 'm-timer-title', class: 'm-card__title' }, 'Timer');
    if (!timer) {
      const startButton = h('button', { type: 'button', class: 'm-btn m-btn--primary' }, 'Start timer');
      startButton.addEventListener('click', start);
      timerSlot.replaceChildren(
        title,
        h('p', { class: 'm-muted' }, 'No timer is running.'),
        picker.node,
        h(
          'div',
          { class: 'm-field' },
          h('label', { class: 'm-label', for: narrative.id }, 'Narrative (optional)'),
          narrative,
        ),
        h('div', { class: 'm-actions' }, startButton),
      );
      return;
    }
    const running = timer.state === 'RUNNING';
    const toggle = h('button', { type: 'button', class: 'm-btn' }, running ? 'Pause' : 'Resume');
    toggle.addEventListener('click', pauseOrResume);
    const stopButton = h('button', { type: 'button', class: 'm-btn m-btn--primary' }, 'Stop and save');
    stopButton.addEventListener('click', stop);
    const discardButton = h('button', { type: 'button', class: 'm-btn' }, 'Discard');
    discardButton.addEventListener('click', discard);
    timerSlot.replaceChildren(
      title,
      h(
        'p',
        { class: running ? 'm-state m-state--running' : 'm-state m-state--paused' },
        running ? 'Running' : 'Paused',
      ),
      h(
        'p',
        { class: 'm-elapsed m-mono', id: 'm-elapsed', 'aria-live': 'off' },
        formatElapsed(elapsedNow()),
      ),
      h('p', { class: 'm-mono' }, matterLabel(timer) || 'No matter chosen'),
      text(timer.client_name) ? h('p', { class: 'm-muted' }, text(timer.client_name)) : null,
      text(timer.narrative) ? h('p', {}, text(timer.narrative)) : null,
      h('div', { class: 'm-actions' }, toggle, stopButton, discardButton),
    );
  }

  async function refresh() {
    try {
      const data = await get('/api/timers/current');
      if (mine === viewNo) setTimer(data ? data.timer : null);
    } catch (error) {
      if (mine !== viewNo) return;
      timerSlot.replaceChildren(
        h('h2', { id: 'm-timer-title', class: 'm-card__title' }, 'Timer'),
        h('p', { class: 'm-error', role: 'alert' }, message(error)),
      );
    }
  }

  const tick = setInterval(() => {
    if (!timer || timer.state !== 'RUNNING') return;
    const node = document.getElementById('m-elapsed');
    if (node) node.textContent = formatElapsed(elapsedNow());
  }, 1000);
  cleanup.push(() => clearInterval(tick));

  timerSlot.replaceChildren(
    h('h2', { id: 'm-timer-title', class: 'm-card__title' }, 'Timer'),
    h('p', { class: 'm-muted' }, 'Loading…'),
  );
  refresh();
}

function quickEntryCard() {
  const picker = matterPicker('m-entry-matter', 'Matter');
  const minutes = h('input', {
    id: 'm-entry-minutes',
    class: 'm-input m-input--minutes',
    type: 'number',
    inputmode: 'numeric',
    min: String(MINUTE_STEP),
    step: String(MINUTE_STEP),
    'aria-describedby': 'm-entry-minutes-hint',
  });
  minutes.value = String(MINUTE_STEP);
  const hint = h('p', { id: 'm-entry-minutes-hint', class: 'm-muted' }, formatMinutes(MINUTE_STEP));
  const syncHint = () => {
    hint.textContent = formatMinutes(Number(minutes.value) || 0);
  };
  minutes.addEventListener('input', syncHint);
  minutes.addEventListener('change', () => {
    minutes.value = String(Math.max(MINUTE_STEP, roundToStep(minutes.value)));
    syncHint();
  });
  const stepper = (direction, label, sign) => {
    const button = h('button', { type: 'button', class: 'm-btn m-btn--step', 'aria-label': label }, sign);
    button.addEventListener('click', () => {
      minutes.value = String(stepMinutes(minutes.value, direction));
      syncHint();
    });
    return button;
  };
  const narrative = h('textarea', { id: 'm-entry-narrative', class: 'm-input', rows: '3' });
  const error = h('p', { class: 'm-error', role: 'alert' });
  const save = h('button', { type: 'submit', class: 'm-btn m-btn--primary' }, 'Save as draft');

  const form = h(
    'form',
    { class: 'm-card', 'aria-labelledby': 'm-entry-title', novalidate: true },
    h('h2', { id: 'm-entry-title', class: 'm-card__title' }, 'Quick entry'),
    h('p', { class: 'm-muted' }, 'For today, ' + formatLongDate(localIsoDate()) + '.'),
    picker.node,
    h(
      'div',
      { class: 'm-field' },
      h('label', { class: 'm-label', for: minutes.id }, 'Minutes'),
      h(
        'div',
        { class: 'm-stepper' },
        stepper(-1, 'Six minutes less', '−'),
        minutes,
        stepper(1, 'Six minutes more', '+'),
      ),
      hint,
    ),
    h(
      'div',
      { class: 'm-field' },
      h('label', { class: 'm-label', for: narrative.id }, 'Narrative'),
      narrative,
    ),
    error,
    h('div', { class: 'm-actions' }, save),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const matter = picker.selected();
    const values = {
      matterId: matter ? matter.matter_id : '',
      minutes: Number(minutes.value),
      narrative: narrative.value,
    };
    const problem = validateQuickEntry(values);
    error.textContent = problem;
    if (problem) return;
    save.disabled = true;
    try {
      await post('/api/time/entries', {
        matter_id: values.matterId,
        entry_date: localIsoDate(),
        actual_minutes: values.minutes,
        narrative: narrative.value.trim(),
      });
      const saved = 'Saved as a draft: ' + formatMinutes(values.minutes) + ' on ' + matterLabel(matter) + '.';
      toast(saved, 'success');
      picker.clear();
      narrative.value = '';
      minutes.value = String(MINUTE_STEP);
      syncHint();
    } catch (failure) {
      error.textContent = message(failure);
    } finally {
      save.disabled = false;
    }
  });
  return form;
}

// ---- Today tab ----

async function renderTodayTab(main, mine) {
  const today = localIsoDate();
  const card = h('section', { class: 'm-card', 'aria-labelledby': 'm-today-title' });
  const heading = h('h2', { id: 'm-today-title', class: 'm-card__title' }, formatLongDate(today));
  card.replaceChildren(heading, h('p', { class: 'm-muted' }, 'Loading…'));
  main.replaceChildren(card);

  let data;
  try {
    data = await get('/api/time/entries?from=' + today + '&to=' + today);
  } catch (error) {
    if (mine !== viewNo) return;
    card.replaceChildren(heading, h('p', { class: 'm-error', role: 'alert' }, message(error)));
    return;
  }
  if (mine !== viewNo) return;
  const entries = data?.entries ?? [];
  const total = dayTotal(entries, data?.totals);
  const drafts = draftCount(entries);

  const list = h('ul', { class: 'm-list' });
  for (const entry of entries) {
    const status = text(entry.status);
    list.append(
      h(
        'li',
        { class: 'm-item' },
        h(
          'div',
          { class: 'm-item__top' },
          h('span', { class: 'm-mono' }, matterLabel(entry) || 'No matter'),
          h('span', { class: 'm-mono m-item__minutes' }, formatMinutes(entryMinutes(entry))),
        ),
        text(entry.narrative) ? h('p', { class: 'm-item__text' }, text(entry.narrative)) : null,
        status
          ? h(
              'span',
              { class: status === 'DRAFT' ? 'm-pill' : 'm-pill m-pill--done' },
              statusLabel(status),
            )
          : null,
      ),
    );
  }

  const canRelease = (me?.permissions ?? []).includes(RELEASE_PERMISSION);
  const release = h(
    'button',
    { type: 'button', class: 'm-btn m-btn--primary', disabled: drafts === 0 },
    'Release today',
  );
  release.addEventListener('click', () =>
    openSheet({
      title: 'Release today?',
      body:
        'Release ' +
        (drafts === 1 ? 'your 1 draft' : 'your ' + drafts + ' drafts') +
        ' for ' +
        formatLongDate(today) +
        '. Released time can no longer be edited.',
      confirmLabel: 'Release',
      onConfirm: async () => {
        const result = await post('/api/time/release-day', { date: today });
        toast(releaseSummary(result), 'success');
        if (mine === viewNo) renderTodayTab(main, mine);
      },
    }),
  );

  card.replaceChildren(
    heading,
    h(
      'p',
      { class: 'm-total' },
      h('span', {}, 'Total for the day'),
      h('span', { class: 'm-mono' }, formatMinutes(total)),
    ),
    entries.length > 0 ? list : h('p', { class: 'm-muted' }, 'No time recorded today yet.'),
    canRelease ? h('div', { class: 'm-actions' }, release) : null,
  );
}

// ---- Approvals tab ----

async function renderApprovalsTab(main, mine) {
  const card = h('section', { class: 'm-card', 'aria-labelledby': 'm-approvals-title' });
  const heading = h('h2', { id: 'm-approvals-title', class: 'm-card__title' }, 'Trust approvals');
  card.replaceChildren(heading, h('p', { class: 'm-muted' }, 'Loading…'));
  main.replaceChildren(card);

  let requests;
  try {
    requests = await get('/api/trust/requests?status=PENDING');
  } catch (error) {
    if (mine !== viewNo) return;
    card.replaceChildren(heading, h('p', { class: 'm-error', role: 'alert' }, message(error)));
    return;
  }
  if (mine !== viewNo) return;
  const pending = Array.isArray(requests) ? requests : [];
  const reload = () => {
    if (mine === viewNo) renderApprovalsTab(main, mine);
  };
  const decide = (request, verb, note) =>
    post('/api/trust/requests/' + encodeURIComponent(request.request_id) + '/' + verb, note);

  const list = h('ul', { class: 'm-list' });
  for (const request of pending) {
    const amount = formatAmount(request.amount);
    const summary = h(
      'div',
      { class: 'm-request' },
      h(
        'div',
        { class: 'm-item__top' },
        h('span', { class: 'm-mono' }, text(request.matter_number, 'No matter')),
        h('span', { class: 'm-mono m-item__minutes' }, amount),
      ),
      h('p', {}, 'Pay ' + text(request.payee, 'payee not given')),
      h('p', { class: 'm-muted' }, entryTypeLabel(request.entry_type)),
      text(request.memo) ? h('p', { class: 'm-item__text' }, text(request.memo)) : null,
      h(
        'p',
        { class: 'm-muted' },
        ['Requested by ' + text(request.requested_by_name, 'someone'), formatInstant(request.requested_at)]
          .filter(Boolean)
          .join(', '),
      ),
    );
    const what = text(request.matter_number) + (amount ? ', ' + amount : '');
    const approve = h('button', { type: 'button', class: 'm-btn m-btn--primary' }, 'Approve');
    approve.addEventListener('click', () =>
      openSheet({
        title: 'Approve this disbursement?',
        body: 'Approve ' + what + ' to ' + text(request.payee, 'the payee') + '.',
        confirmLabel: 'Approve',
        reason: { label: 'Note (optional)', required: false },
        onConfirm: async (note) => {
          await decide(request, 'approve', note ? { note } : {});
          toast('Disbursement approved.', 'success');
          reload();
        },
      }),
    );
    const reject = h('button', { type: 'button', class: 'm-btn m-btn--danger' }, 'Reject');
    reject.addEventListener('click', () =>
      openSheet({
        title: 'Reject this disbursement?',
        body: 'Reject ' + what + '. Say why; the requester sees the reason.',
        confirmLabel: 'Reject',
        danger: true,
        reason: { label: 'A reason', required: true },
        onConfirm: async (note) => {
          await decide(request, 'reject', { note });
          toast('Disbursement rejected.', 'success');
          reload();
        },
      }),
    );
    list.append(h('li', { class: 'm-item' }, summary, h('div', { class: 'm-actions' }, approve, reject)));
  }

  card.replaceChildren(
    heading,
    pending.length > 0 ? list : h('p', { class: 'm-muted' }, 'No disbursement requests are waiting.'),
  );
}

// ---- Shell ----

function currentTab() {
  return tabFromHash(window.location.hash, tabs);
}

function renderTab() {
  runCleanup();
  viewNo += 1;
  const mine = viewNo;
  const key = currentTab();
  const main = document.getElementById('m-main');
  if (!main) return;
  for (const link of document.querySelectorAll('.m-tab')) {
    if (link.dataset.tab === key) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  if (key === 'today') renderTodayTab(main, mine);
  else if (key === 'approvals') renderApprovalsTab(main, mine);
  else renderTimerTab(main, mine);
  main.focus({ preventScroll: true });
}

async function signOut() {
  try {
    await del('/api/session');
  } catch (error) {
    showError(error);
  }
  runCleanup();
  me = null;
  window.location.hash = '';
  renderSignIn();
}

function renderApp(user) {
  me = user;
  tabs = visibleTabs(user.permissions);
  setDemoBanner(Boolean(user.is_demo));
  const signOutButton = h('button', { type: 'button', class: 'm-btn m-btn--bar' }, 'Sign out');
  signOutButton.addEventListener('click', signOut);
  const nav = h(
    'nav',
    { class: 'm-tabs', 'aria-label': 'Sections' },
    ...tabs.map((tab) =>
      h('a', { class: 'm-tab', href: '#' + tab.key, 'data-tab': tab.key }, tab.label),
    ),
  );
  root().replaceChildren(
    h(
      'header',
      { class: 'm-bar' },
      h(
        'span',
        { class: 'm-bar__who' },
        h('span', { class: 'm-bar__name' }, text(user.full_name, 'Signed in')),
        h('span', { class: 'm-bar__firm' }, text(user.firm_name)),
      ),
      signOutButton,
    ),
    h('main', { class: 'm-main', id: 'm-main', tabindex: '-1' }),
    nav,
  );
  renderTab();
}

async function renderSignIn() {
  setDemoBanner(false);
  const panel = h('section', { class: 'm-card', 'aria-labelledby': 'm-signin-title' });
  root().replaceChildren(h('main', { class: 'm-main m-main--signin', id: 'm-main' }, panel));
  const title = h('h1', { id: 'm-signin-title', class: 'm-card__title' }, 'Aegis mobile');
  panel.replaceChildren(title, h('p', { class: 'm-muted' }, 'Loading…'));

  let options;
  try {
    options = await get('/api/demo/sign-in-options');
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.code === 'NOT_FOUND') {
      panel.replaceChildren(
        title,
        h('p', {}, 'Signing in with a password arrives in a later batch of Aegis.'),
        h(
          'p',
          { class: 'm-muted' },
          'Sign in on the desktop page, then open ',
          h('span', { class: 'm-mono' }, '/m/'),
          ' again.',
        ),
        h('p', {}, h('a', { class: 'm-link', href: '/' }, 'Open the desktop sign-in')),
      );
      return;
    }
    panel.replaceChildren(title, h('p', { class: 'm-error', role: 'alert' }, message(error)));
    return;
  }

  setDemoBanner(true);
  const error = h('p', { class: 'm-error', role: 'alert' });
  const list = h('ul', { class: 'm-list m-signin' });
  for (const option of options?.options ?? []) {
    const button = h(
      'button',
      { type: 'button', class: 'm-btn m-signin__option' },
      h(
        'span',
        { class: 'm-signin__who' },
        h('span', {}, 'Sign in as ' + text(option.full_name, 'this person')),
        h('span', { class: 'm-muted' }, text(option.title)),
      ),
      h('span', { class: 'm-pill' }, text(option.role_label)),
    );
    button.addEventListener('click', async () => {
      button.disabled = true;
      error.textContent = '';
      try {
        renderApp(await post('/api/session', { user_id: option.user_id }));
      } catch (failure) {
        button.disabled = false;
        error.textContent = message(failure);
      }
    });
    list.append(h('li', {}, button));
  }
  panel.replaceChildren(
    title,
    h('p', { class: 'm-muted' }, 'Demo data. Choose who to sign in as; every role sees a different Aegis.'),
    error,
    list,
  );
  const first = list.querySelector('button');
  if (first) first.focus();
}

async function boot() {
  let user;
  try {
    user = await get('/api/me');
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      renderSignIn();
      return;
    }
    const errorLine = h('p', { class: 'm-error', role: 'alert' }, message(error));
    root().replaceChildren(h('main', { class: 'm-main', id: 'm-main' }, errorLine));
    return;
  }
  renderApp(user);
}

window.addEventListener('hashchange', () => {
  if (me) renderTab();
});

boot();
