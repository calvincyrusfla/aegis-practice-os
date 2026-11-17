// Deadline detail panel: where a date came from, its verification, its history and the actions the
// user may take. Every request follows docs/api-deadlines.md.

import { confirmDialog, ensureStylesheet, h } from '../ui.js';
import { RULES_LABEL, longDay, text, verificationBadge } from './calendar-model.js';
import {
  assigneePicker,
  dateInput,
  errorBox,
  errorCode,
  errorMessage,
  field,
  focusFirst,
  openModal,
  showErrors,
  textInput,
} from './deadline-forms.js';

const STYLESHEET = '/css/views/deadline-panel.css';
const SELF_CALCULATED = 'You calculated this deadline, so someone else must verify it.';

const STATUS_LABELS = { OPEN: 'Open', COMPLETE: 'Complete', CANCELLED: 'Cancelled' };
const SOURCE_LABELS = { RULE: 'Calculated by rule', MANUAL: 'Entered by hand' };
const CHANGE_LABELS = { CASCADE: 'Trigger moved', OVERRIDE: 'Set by hand', MANUAL_EDIT: 'Edited' };
const OUTCOME_LABELS = { VERIFIED: 'Verified', DISPUTED: 'Disputed' };

function day(iso) {
  return longDay(iso) || text(iso);
}

/** An instant shown in the firm time zone: 'Mon 16 Nov 2026, 7:02 AM'. Without a zone, UTC (labelled). */
export function instantLabel(value, timeZone) {
  const raw = text(value);
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  const zone = text(timeZone);
  let parts;
  try {
    parts = new Intl.DateTimeFormat('en-US', {
      timeZone: zone || 'UTC',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: 'numeric',
      minute: '2-digit',
      hour12: true,
    }).formatToParts(date);
  } catch {
    return raw;
  }
  const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
  const dayText = longDay(get('year') + '-' + get('month') + '-' + get('day'));
  const clock = get('hour') + ':' + get('minute') + ' ' + get('dayPeriod');
  return dayText + ', ' + clock + (zone ? '' : ' UTC');
}

function newestFirst(list, key) {
  const items = Array.isArray(list) ? list.slice() : [];
  return items.sort((a, b) => {
    const left = text(a?.[key]);
    const right = text(b?.[key]);
    return right > left ? 1 : right < left ? -1 : 0;
  });
}

function row(label, value) {
  if (value === null || value === undefined || value === '') return null;
  return h('div', { class: 'dl-panel__row' }, h('dt', {}, label), h('dd', {}, value));
}

function has(me, permission) {
  return Array.isArray(me?.permissions) && me.permissions.includes(permission);
}

/** Mount the panel. Returns {dispose()}. firmTimezone is optional; it is looked up when missing. */
export function mountDeadlinePanel(container, { api, me, toast, deadlineId, onChanged, firmTimezone } = {}) {
  ensureStylesheet(STYLESHEET);
  let alive = true;
  let zone = text(firmTimezone);
  let detail = null;
  const root = h('section', { class: 'dl-panel', 'aria-busy': 'true', 'aria-label': 'Deadline' });
  container.replaceChildren(root);
  const say = (message, kind) => {
    if (toast) toast(message, kind);
  };
  const fail = (error) => say(errorMessage(error), 'error');
  const path = '/api/deadlines/' + encodeURIComponent(text(deadlineId));

  async function lookUpZone(due) {
    if (zone || !due) return;
    try {
      const q = '?from=' + encodeURIComponent(due) + '&to=' + encodeURIComponent(due) + '&scope=mine';
      const cal = await api.get('/api/calendar' + q);
      zone = text(cal?.firm_timezone);
    } catch {
      zone = '';
    }
  }

  async function load() {
    root.setAttribute('aria-busy', 'true');
    try {
      const data = await api.get(path);
      await lookUpZone(text(data?.due_date));
      if (!alive) return;
      detail = data;
      draw();
    } catch (error) {
      if (!alive) return;
      root.replaceChildren(h('p', { class: 'error', role: 'alert' }, errorMessage(error)));
      fail(error);
    } finally {
      root.setAttribute('aria-busy', 'false');
    }
  }

  async function changed() {
    await load();
    if (onChanged) onChanged(detail);
  }

  async function act(run, success) {
    try {
      await run();
      say(success, 'success');
      await changed();
    } catch (error) {
      fail(error);
    }
  }

  // ---- Drawing ----

  function badge(d) {
    const b = verificationBadge({ ...d, kind: 'DEADLINE' });
    return h('span', { class: 'dl-badge dl-badge--' + b.tone }, b.label);
  }

  function verificationLine(d) {
    const who = text(d.last_verified_by_name);
    const when = instantLabel(d.last_verified_at, zone);
    const parts = [];
    if (who) parts.push('by ' + who);
    if (when) parts.push(when);
    return h('span', {}, badge(d), parts.length ? ' ' + parts.join(', ') : '');
  }

  function ruleSection(d) {
    if (text(d.source).toUpperCase() !== 'RULE') return null;
    const overridden = text(d.override_reason);
    return h(
      'div',
      { class: 'dl-panel__rule' },
      h('h3', { class: 'dl-panel__heading' }, 'Where the date comes from'),
      h(
        'dl',
        { class: 'dl-panel__facts' },
        row('Rules', text(d.rules_label, RULES_LABEL)),
        row('Court', text(d.court_name, text(d.court_code))),
        row('Rule', text(d.rule_code)),
        row('Computed date', day(d.computed_due_date)),
        row('How', text(d.explanation)),
        overridden ? row('Set by hand because', overridden) : null,
      ),
    );
  }

  function historySection(d) {
    const verifications = newestFirst(d.verifications, 'verified_at');
    const changes = newestFirst(d.changes, 'changed_at');
    const verificationItems = verifications.map((v) => {
      const outcome = text(v?.outcome).toUpperCase();
      const label = OUTCOME_LABELS[outcome] ?? text(v?.outcome, 'Checked');
      const head = label + ': ' + day(v?.checked_due_date);
      const when = instantLabel(v?.verified_at, zone);
      const meta = [text(v?.verified_by_name), when].filter(Boolean).join(', ');
      return h(
        'li',
        { class: 'dl-history__item' },
        h('span', { class: 'dl-history__head' }, head),
        meta ? h('span', { class: 'dl-history__meta muted' }, ' — ' + meta) : null,
        text(v?.note) ? h('p', { class: 'dl-history__note' }, text(v.note)) : null,
      );
    });
    const changeItems = changes.map((c) => {
      const reason = text(c?.reason).toUpperCase();
      const label = CHANGE_LABELS[reason] ?? text(c?.reason, 'Changed');
      const head = label + ': ' + (day(c?.old_due_date) || '?') + ' → ' + (day(c?.new_due_date) || '?');
      const meta = [text(c?.changed_by_name), instantLabel(c?.changed_at, zone)].filter(Boolean).join(', ');
      return h(
        'li',
        { class: 'dl-history__item' },
        h('span', { class: 'dl-history__head' }, head),
        meta ? h('span', { class: 'dl-history__meta muted' }, ' — ' + meta) : null,
        text(c?.note) ? h('p', { class: 'dl-history__note' }, text(c.note)) : null,
      );
    });
    return h(
      'div',
      { class: 'dl-panel__history' },
      h('h3', { class: 'dl-panel__heading' }, 'Verifications'),
      verificationItems.length
        ? h('ul', { class: 'dl-history' }, ...verificationItems)
        : h('p', { class: 'muted' }, 'Not checked yet.'),
      h('h3', { class: 'dl-panel__heading' }, 'Date changes'),
      changeItems.length
        ? h('ul', { class: 'dl-history' }, ...changeItems)
        : h('p', { class: 'muted' }, 'The date has not changed.'),
    );
  }

  function actions(d) {
    const status = text(d.status).toUpperCase();
    if (status !== 'OPEN') return null;
    const buttons = [];
    let note = null;
    const isRule = text(d.source).toUpperCase() === 'RULE';
    if (has(me, 'verify_deadlines')) {
      if (text(d.calculated_by) && text(d.calculated_by) === text(me?.user_id)) {
        note = h('p', { class: 'muted dl-panel__self' }, SELF_CALCULATED);
      } else {
        buttons.push(button('Verify', verify, true));
      }
    }
    if (has(me, 'manage_deadlines')) {
      buttons.push(button('Edit', edit));
      const moved = text(d.computed_due_date) && text(d.computed_due_date) !== text(d.due_date);
      if (isRule && (moved || text(d.override_reason))) {
        buttons.push(button('Reset to rule date', resetToRule));
      }
      buttons.push(button('Mark complete', complete));
      buttons.push(button('Cancel deadline', cancel));
    }
    if (!buttons.length && !note) return null;
    return h(
      'div',
      { class: 'dl-panel__actions' },
      note,
      buttons.length ? h('div', { class: 'dl-panel__buttons' }, ...buttons) : null,
    );
  }

  function button(label, onClick, primary = false) {
    return h(
      'button',
      { type: 'button', class: 'button' + (primary ? ' button--primary' : ''), onclick: onClick },
      label,
    );
  }

  function closedLine(d) {
    const status = text(d.status).toUpperCase();
    if (status === 'COMPLETE') {
      const by = [text(d.completed_by_name), instantLabel(d.completed_at, zone)].filter(Boolean).join(', ');
      return by ? row('Completed', by) : null;
    }
    if (status === 'CANCELLED') return row('Cancelled because', text(d.cancel_reason));
    return null;
  }

  function draw() {
    const d = detail ?? {};
    const status = text(d.status).toUpperCase();
    const matter = [text(d.matter_number), text(d.matter_title)].filter(Boolean).join(' · ');
    const client = text(d.client_name);
    const parts = [
      h('h2', { class: 'dl-panel__title' }, text(d.title, '(untitled deadline)')),
      h(
        'dl',
        { class: 'dl-panel__facts' },
        row('Matter', client ? matter + ' (' + client + ')' : matter),
        row('Due', day(d.due_date)),
        row('Status', STATUS_LABELS[status] ?? text(d.status)),
        closedLine(d),
        row('Assigned to', text(d.assigned_to_name, 'No one')),
        row('Source', SOURCE_LABELS[text(d.source).toUpperCase()] ?? text(d.source)),
        row('Calculated by', text(d.calculated_by_name)),
        row('Verification', verificationLine(d)),
      ),
      ruleSection(d),
      actions(d),
      historySection(d),
    ];
    root.replaceChildren(...parts.filter(Boolean));
  }

  // ---- Actions ----

  function verify() {
    const d = detail;
    const modal = openModal({ title: 'Verify deadline' });
    const checked = dateInput('');
    const note = h('textarea', { class: 'input', rows: '3' });
    const errors = errorBox();
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submit = h('button', { type: 'submit', class: 'button button--primary' }, 'Verify');
    const hint = 'Work out the date yourself from the trigger and the rule, then enter it here.';
    const form = h(
      'form',
      { class: 'dl-form', novalidate: true },
      h('p', {}, text(d.title, '(untitled deadline)')),
      h(
        'div',
        { class: 'dl-form__fields' },
        field('Date you calculated', checked, { hint }),
        field('Note (needed when your date differs)', note, { wide: true }),
      ),
      errors,
      h('div', { class: 'dialog__actions' }, cancelButton, submit),
    );
    cancelButton.addEventListener('click', modal.close);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const problems = [];
      if (!checked.value) problems.push('Enter the date you calculated.');
      const differs = checked.value && checked.value !== text(d.due_date).slice(0, 10);
      if (differs && !note.value.trim()) {
        problems.push('Your date differs from the due date. Add a note; it will be recorded as Disputed.');
      }
      showErrors(errors, problems);
      if (problems.length) return;
      const body = { checked_due_date: checked.value };
      if (note.value.trim()) body.note = note.value.trim();
      submit.disabled = true;
      try {
        await api.post(path + '/verify', body);
        modal.saved = true;
        say('Deadline verified.', 'success');
        modal.close();
        await changed();
      } catch (error) {
        if (errorCode(error) === 'VERIFY_MISMATCH') {
          modal.saved = true;
          say(errorMessage(error), 'error');
          modal.close();
          await changed();
          return;
        }
        showErrors(errors, [errorMessage(error)]);
        fail(error);
      } finally {
        submit.disabled = false;
      }
    });
    modal.body.append(form);
    focusFirst(form);
  }

  function edit() {
    const d = detail;
    const isRule = text(d.source).toUpperCase() === 'RULE';
    const modal = openModal({ title: 'Edit deadline' });
    const title = textInput(d.title);
    const due = dateInput(d.due_date);
    const current = text(d.assigned_to) ? { id: d.assigned_to, name: text(d.assigned_to_name) } : null;
    const assignee = assigneePicker(api, { current, meLabel: current ? null : 'Me' });
    const reason = h('textarea', { class: 'input', rows: '3' });
    reason.value = text(d.override_reason);
    const computed = text(d.computed_due_date).slice(0, 10);
    const reasonHint = 'The rule gives ' + (day(computed) || 'no date') + '. Say why this deadline differs.';
    const reasonField = field('Reason for the different date', reason, { hint: reasonHint, wide: true });
    const original = text(d.due_date).slice(0, 10);
    const needsReason = () => isRule && due.value !== original && due.value !== computed;
    const sync = () => {
      reasonField.hidden = !(isRule && (needsReason() || (due.value !== original && reason.value)));
    };
    due.addEventListener('input', sync);
    sync();
    const errors = errorBox();
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submit = h('button', { type: 'submit', class: 'button button--primary' }, 'Save');
    const form = h(
      'form',
      { class: 'dl-form', novalidate: true },
      h(
        'div',
        { class: 'dl-form__fields' },
        field('Title', title, { wide: true }),
        field('Due date', due),
        field('Assigned to', assignee.select),
        reasonField,
      ),
      isRule ? h('p', { class: 'muted' }, 'A new date goes back to Unverified.') : null,
      errors,
      h('div', { class: 'dialog__actions' }, cancelButton, submit),
    );
    cancelButton.addEventListener('click', modal.close);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const body = {};
      const problems = [];
      const newTitle = title.value.trim();
      if (!newTitle) problems.push('Enter a title.');
      else if (newTitle !== text(d.title)) body.title = newTitle;
      if (!due.value) problems.push('Enter the due date.');
      else if (due.value !== original) body.due_date = due.value;
      if (body.due_date && isRule) {
        if (reason.value.trim()) body.override_reason = reason.value.trim();
        else if (needsReason()) problems.push('Give a reason for moving the date away from the rule.');
      }
      const who = assignee.value();
      if (who && who !== text(d.assigned_to)) body.assigned_to = who;
      showErrors(errors, problems);
      if (problems.length) return;
      if (Object.keys(body).length === 0) {
        modal.close();
        return;
      }
      submit.disabled = true;
      try {
        await api.patch(path, body);
        modal.saved = true;
        say('Deadline saved.', 'success');
        modal.close();
        await changed();
      } catch (error) {
        if (errorCode(error) === 'OVERRIDE_REASON_REQUIRED') reasonField.hidden = false;
        showErrors(errors, [errorMessage(error)]);
        fail(error);
      } finally {
        submit.disabled = false;
      }
    });
    modal.body.append(form);
    focusFirst(form);
  }

  async function resetToRule() {
    const d = detail;
    const { confirmed } = await confirmDialog({
      title: 'Reset to rule date',
      body: 'Set the due date back to ' + (day(d.computed_due_date) || 'the computed date') + '?',
      confirmLabel: 'Reset',
    });
    if (!confirmed || !alive) return;
    await act(() => api.post(path + '/reset-to-rule'), 'Deadline reset to the rule date.');
  }

  async function complete() {
    const { confirmed } = await confirmDialog({
      title: 'Mark complete',
      body: 'Mark "' + text(detail.title, 'this deadline') + '" complete? This cannot be undone.',
      confirmLabel: 'Mark complete',
    });
    if (!confirmed || !alive) return;
    await act(() => api.post(path + '/complete'), 'Deadline marked complete.');
  }

  async function cancel() {
    const { confirmed, reason } = await confirmDialog({
      title: 'Cancel deadline',
      body: 'Cancel "' + text(detail.title, 'this deadline') + '"? This cannot be undone.',
      confirmLabel: 'Cancel deadline',
      requireReason: true,
    });
    if (!confirmed || !alive) return;
    await act(() => api.post(path + '/cancel', { reason }), 'Deadline cancelled.');
  }

  root.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
  load();

  return {
    dispose() {
      alive = false;
      container.replaceChildren();
    },
  };
}
