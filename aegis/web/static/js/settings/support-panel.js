// Settings → Support access: the managing partner approves, denies or ends the technician's support
// sessions and reads the technician activity log (docs/api-support-sessions.md). Pure logic lives in
// ./support-model.js.

import { ensureStylesheet, h, toast } from '../ui.js';
import {
  activityPath,
  bannerText,
  canReadActivity,
  errorMessage,
  groupActivity,
  isManagingPartner,
  kindLabel,
  kindOptions,
  sessionActionPath,
  sessionRow,
  sessionsPath,
  splitSessions,
  text,
  todayIn,
} from './support-model.js';

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';
const EXPLANATION = 'Your technician can see settings only. A support session lets them view (never change) '
  + 'client data for a limited time. Every screen they open is recorded below.';

let idNo = 0;
function uid(prefix) {
  idNo += 1;
  return prefix + '-' + idNo;
}

function alertOf(error, fallback) {
  return h('p', { class: 'error', role: 'alert' }, errorMessage(error, fallback));
}

/** Ask for a decision note. Resolves to {confirmed, note}; with required the note may not be blank. */
function noteDialog({ title, body, confirmLabel, required }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const titleId = uid('support-note-title');
    const noteId = uid('support-note');
    const hintId = noteId + '-hint';
    const input = h('textarea', {
      class: 'input support__note-input',
      id: noteId,
      rows: '3',
      required,
      'aria-required': required ? 'true' : null,
      'aria-describedby': hintId,
    });
    const hint = h(
      'p',
      { class: 'muted support__hint', id: hintId },
      required ? 'A note is required. The technician sees it.' : 'Optional. The technician sees it.',
    );
    const cancel = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const confirm = h(
      'button',
      { type: 'submit', class: 'button button--primary', disabled: required },
      confirmLabel,
    );
    const form = h(
      'form',
      { class: 'support__note-form' },
      h('p', { class: 'dialog__body' }, body),
      h('label', { class: 'dialog__label', for: noteId }, required ? 'Note' : 'Note (optional)'),
      input,
      hint,
      h('div', { class: 'dialog__actions' }, cancel, confirm),
    );
    const dialog = h(
      'dialog',
      { class: 'dialog support__dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, title),
      form,
    );

    let done = false;
    const finish = (confirmed) => {
      if (done) return;
      done = true;
      const note = input.value.trim();
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve({ confirmed, note });
    };

    input.addEventListener('input', () => {
      if (required) confirm.disabled = input.value.trim() === '';
    });
    cancel.addEventListener('click', () => finish(false));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!confirm.disabled) finish(true);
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
    input.focus();
  });
}

/** A simple yes/no confirm built on noteDialog's look, without a note. */
function confirmEnd(row) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const titleId = uid('support-end-title');
    const cancel = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const confirm = h('button', { type: 'button', class: 'button button--primary' }, 'End now');
    const dialog = h(
      'dialog',
      { class: 'dialog support__dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, 'End the support session now?'),
      h(
        'p',
        { class: 'dialog__body' },
        row.technician + ' loses access to client data at once. Settings access stays as it is.',
      ),
      h('div', { class: 'dialog__actions' }, cancel, confirm),
    );
    let done = false;
    const finish = (confirmed) => {
      if (done) return;
      done = true;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve(confirmed);
    };
    cancel.addEventListener('click', () => finish(false));
    confirm.addEventListener('click', () => finish(true));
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
      event.preventDefault();
      (document.activeElement === cancel ? confirm : cancel).focus();
    });
    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    cancel.focus();
  });
}

function fact(label, value) {
  if (!value) return null;
  return h('div', { class: 'support__fact' }, h('dt', {}, label), h('dd', {}, value));
}

export async function renderSupportPanel(container, ctx) {
  ensureStylesheet('/css/views/settings-support.css');
  let alive = true;
  let timer = null;
  const me = ctx.me ?? {};
  const decides = isManagingPartner(me);
  const readsLog = canReadActivity(me);
  const api = ctx.api;
  const stop = () => {
    alive = false;
    if (timer) clearInterval(timer);
    timer = null;
  };

  const root = h('div', { class: 'support' }, h('h2', {}, 'Support access'));
  container.replaceChildren(root);
  if (!decides && !readsLog) {
    root.append(
      h(
        'p',
        { class: 'muted' },
        'Support access is managed by the managing partner. Ask a managing partner if you need it.',
      ),
    );
    return stop;
  }

  const state = { zone: '', sessions: [], activity: [], kind: '' };
  let activityNo = 0;

  root.append(h('p', { class: 'support__intro' }, EXPLANATION));
  const banner = h('div', { class: 'support__banner', role: 'status', 'aria-live': 'polite' });
  root.append(banner);

  // ---- sections ----
  const sessionsStatus = h('p', { class: 'muted', role: 'status' });
  const sessionsBox = h('div', { class: 'support__box' });
  if (decides) {
    root.append(
      h(
        'section',
        { class: 'support__section', 'aria-labelledby': 'support-sessions-title' },
        h('h3', { id: 'support-sessions-title' }, 'Support sessions'),
        sessionsStatus,
        sessionsBox,
      ),
    );
  }

  const activityStatus = h('p', { class: 'muted', role: 'status' });
  const activityBox = h('div', { class: 'support__box' });
  const activityFilter = h('div', { class: 'support__filters' });
  if (readsLog) {
    root.append(
      h(
        'section',
        { class: 'support__section', 'aria-labelledby': 'support-activity-title' },
        h('h3', { id: 'support-activity-title' }, 'Technician activity'),
        activityFilter,
        activityStatus,
        activityBox,
      ),
    );
  } else {
    root.append(
      h('p', { class: 'muted' }, 'Reading the technician activity log needs the view audit log permission.'),
    );
  }

  // ---- data ----
  async function lookUpZone() {
    try {
      const day = todayIn('UTC');
      const cal = await api.get('/api/calendar?from=' + day + '&to=' + day + '&scope=mine');
      state.zone = text(cal?.firm_timezone);
    } catch {
      state.zone = '';
    }
  }

  async function loadSessions() {
    if (!decides) return;
    sessionsStatus.textContent = 'Loading…';
    try {
      const data = await api.get(sessionsPath());
      if (!alive) return;
      state.sessions = Array.isArray(data) ? data : [];
      sessionsStatus.textContent = '';
      drawSessions();
    } catch (error) {
      if (!alive) return;
      sessionsStatus.textContent = '';
      sessionsBox.replaceChildren(alertOf(error, 'Support sessions could not be loaded.'));
    }
  }

  async function loadActivity() {
    if (!readsLog) return;
    const token = ++activityNo;
    activityStatus.textContent = 'Loading…';
    try {
      const data = await api.get(activityPath(state.kind));
      if (!alive || token !== activityNo) return;
      state.activity = Array.isArray(data) ? data : [];
      activityStatus.textContent = '';
      drawActivity();
    } catch (error) {
      if (!alive || token !== activityNo) return;
      activityStatus.textContent = '';
      activityBox.replaceChildren(alertOf(error, 'The technician activity log could not be loaded.'));
    }
  }

  // ---- sessions ----
  function drawBanner() {
    const words = bannerText(state.sessions, state.zone);
    if (words) banner.replaceChildren(h('p', { class: 'support__banner-text' }, words));
    else banner.replaceChildren();
    banner.hidden = !words;
  }

  function pendingCard(row) {
    const approve = h(
      'button',
      {
        type: 'button',
        class: 'button button--primary',
        'aria-label': 'Approve the support session for ' + row.technician,
        onclick: () => decide('approve', row),
      },
      'Approve',
    );
    const deny = h(
      'button',
      {
        type: 'button',
        class: 'button',
        'aria-label': 'Deny the support session for ' + row.technician,
        onclick: () => decide('deny', row),
      },
      'Deny',
    );
    return h(
      'li',
      { class: 'support__card support__card--pending' },
      h('p', { class: 'support__card-title' }, row.technician + ' asks for a support session'),
      h('p', { class: 'support__reason' }, row.reason),
      h(
        'dl',
        { class: 'support__facts' },
        fact('Length', row.length),
        fact('Requested', row.requested),
      ),
      h('div', { class: 'support__actions' }, approve, deny),
    );
  }

  function approvedCard(row) {
    const end = h(
      'button',
      {
        type: 'button',
        class: 'button button--primary',
        'aria-label': 'End the support session for ' + row.technician + ' now',
        onclick: () => endNow(row),
      },
      'End now',
    );
    return h(
      'li',
      { class: 'support__card support__card--running' },
      h('p', { class: 'support__card-title' }, row.technician + ' can view client data'),
      h(
        'p',
        { class: 'support__ends' },
        row.endsAt ? 'Ends at ' + row.endsAt : 'Running',
        row.left ? ' (' + row.left + ')' : null,
      ),
      h('p', { class: 'support__reason' }, row.reason),
      h(
        'dl',
        { class: 'support__facts' },
        fact('Approved by', row.decidedBy),
        fact('Started', row.startsAt),
        fact('Note', row.note),
      ),
      h('div', { class: 'support__actions' }, end),
    );
  }

  function pastTable(rows) {
    if (rows.length === 0) return h('p', { class: 'muted' }, 'No past sessions.');
    const body = rows.map((row) =>
      h(
        'tr',
        {},
        h('td', {}, row.requested),
        h('td', {}, row.technician),
        h('td', {}, row.reason),
        h('td', {}, row.length),
        h(
          'td',
          {},
          h(
            'span',
            { class: 'support__badge support__badge--' + (row.status.toLowerCase() || 'unknown') },
            row.statusLabel,
          ),
          row.outcome ? h('div', { class: 'muted support__sub' }, row.outcome) : null,
          row.note ? h('div', { class: 'muted support__sub' }, 'Note: ' + row.note) : null,
        ),
      ),
    );
    const headers = ['Requested', 'Technician', 'Reason', 'Length', 'Outcome'];
    return h(
      'div',
      { class: 'support__scroll' },
      h(
        'table',
        { class: 'table support__table' },
        h('caption', { class: 'visually-hidden' }, 'Past support sessions, newest first'),
        h('thead', {}, h('tr', {}, ...headers.map((label) => h('th', { scope: 'col' }, label)))),
        h('tbody', {}, ...body),
      ),
    );
  }

  function drawSessions() {
    drawBanner();
    const { pending, approved, past } = splitSessions(state.sessions);
    const now = new Date();
    const rowOf = (session) => sessionRow(session, state.zone, now);
    const pendingList = pending.length
      ? h('ul', { class: 'support__cards' }, ...pending.map((s) => pendingCard(rowOf(s))))
      : h('p', { class: 'muted' }, 'No requests are waiting.');
    const approvedList = approved.length
      ? h('ul', { class: 'support__cards' }, ...approved.map((s) => approvedCard(rowOf(s))))
      : h('p', { class: 'muted' }, 'No support session is running.');
    sessionsBox.replaceChildren(
      h('h4', {}, 'Waiting for your answer'),
      pendingList,
      h('h4', {}, 'Running now'),
      approvedList,
      h('h4', {}, 'Past sessions'),
      pastTable(past.map(rowOf)),
    );
  }

  async function decide(action, row) {
    const approving = action === 'approve';
    const span = row.minutes ? ' for ' + row.length : '';
    const { confirmed, note } = await noteDialog({
      title: approving ? 'Approve this support session?' : 'Deny this support session?',
      body: approving
        ? row.technician + ' can view (never change) client data' + span
          + ', starting now. Every screen they open is recorded.'
        : row.technician + ' will not get access to client data. Tell them why.',
      confirmLabel: approving ? 'Approve' : 'Deny',
      required: !approving,
    });
    if (!confirmed || !alive) return;
    try {
      await api.post(sessionActionPath(row.id, action), note ? { note } : {});
      toast(approving ? 'Support session approved.' : 'Support session denied.', 'success');
      await Promise.all([loadSessions(), loadActivity()]);
    } catch (error) {
      toast(errorMessage(error), 'error');
      await loadSessions();
    }
  }

  async function endNow(row) {
    const confirmed = await confirmEnd(row);
    if (!confirmed || !alive) return;
    try {
      await api.post(sessionActionPath(row.id, 'end'));
      toast('Support session ended.', 'success');
      await Promise.all([loadSessions(), loadActivity()]);
    } catch (error) {
      toast(errorMessage(error), 'error');
      await loadSessions();
    }
  }

  // ---- activity ----
  function drawActivityFilter() {
    const id = 'support-activity-kind';
    const options = kindOptions().map((o) =>
      h('option', { value: o.value, selected: o.value === state.kind }, o.label),
    );
    const select = h('select', { class: 'input', id }, ...options);
    select.value = state.kind;
    select.addEventListener('change', () => {
      state.kind = select.value;
      loadActivity();
    });
    activityFilter.replaceChildren(h('label', { for: id }, 'Show'), select);
  }

  function plainRow(row) {
    return h(
      'tr',
      {},
      h('td', { class: 'support__when' }, row.when),
      h('td', {}, row.technician),
      h('td', {}, row.kindLabel),
      h('td', {}, row.detail || '—'),
      h('td', { class: 'support__path' }, row.path || '—'),
    );
  }

  function groupRow(group) {
    const items = group.rows.map((row) =>
      h(
        'li',
        {},
        h('span', { class: 'support__when' }, row.when),
        ' ',
        h('span', { class: 'support__path' }, row.path || row.detail || 'Client data'),
      ),
    );
    const span = group.oldest && group.newest !== group.oldest
      ? group.oldest + ' to ' + group.newest
      : group.newest;
    return h(
      'tr',
      { class: 'support__group' },
      h('td', { class: 'support__when' }, span),
      h('td', {}, group.technician),
      h('td', {}, kindLabel('DATA_VIEW')),
      h(
        'td',
        { colspan: '2' },
        h('details', {}, h('summary', {}, group.summary), h('ul', { class: 'support__views' }, ...items)),
      ),
    );
  }

  function drawActivity() {
    const entries = groupActivity(state.activity, state.zone);
    if (entries.length === 0) {
      activityBox.replaceChildren(h('p', { class: 'muted' }, 'No technician activity yet.'));
      return;
    }
    const rows = entries.map((entry) => (entry.type === 'group' ? groupRow(entry) : plainRow(entry.row)));
    const headers = ['Time', 'Technician', 'What happened', 'Detail', 'Path'];
    activityBox.replaceChildren(
      h(
        'div',
        { class: 'support__scroll' },
        h(
          'table',
          { class: 'table support__table' },
          h('caption', { class: 'visually-hidden' }, 'Technician activity, newest first'),
          h('thead', {}, h('tr', {}, ...headers.map((label) => h('th', { scope: 'col' }, label)))),
          h('tbody', {}, ...rows),
        ),
      ),
    );
  }

  // ---- start ----
  banner.hidden = true;
  if (readsLog) drawActivityFilter();
  await lookUpZone();
  if (!alive) return stop;
  await Promise.all([loadSessions(), loadActivity()]);
  if (alive && decides) {
    timer = setInterval(() => {
      if (alive && splitSessions(state.sessions).approved.length) drawSessions();
    }, 30000);
  }
  return stop;
}
