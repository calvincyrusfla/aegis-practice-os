// Deadline dialogs for the Calendar screen: add a trigger event, move a trigger event with a cascade
// preview, and add a manual deadline. Every request follows docs/api-deadlines.md. Each opener returns
// a Promise that resolves when its dialog closes: true when something was saved.

import { debounce, ensureStylesheet, h } from '../ui.js';
import { cascadeRows, longDay, text } from './calendar-model.js';

const STYLESHEET = '/css/views/deadline-panel.css';
const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

export const TRIGGER_TYPES = [
  { value: 'TRIAL_DATE', label: 'Trial date' },
  { value: 'COMPLAINT_SERVED', label: 'Complaint served' },
  { value: 'AMENDED_COMPLAINT_SERVED', label: 'Amended complaint served' },
  { value: 'MOTION_SERVED', label: 'Motion served' },
  { value: 'DISCOVERY_SERVED', label: 'Discovery served' },
];

const STALE_MESSAGE = 'Something changed since the preview. Here is the new preview.';
const CASCADE_NOTE =
  'Completed and hand-set deadlines keep their dates. Moved deadlines go back to Unverified ' +
  'and need a second person to check them again.';

/** The API message of an error, never "null" or "undefined". */
export function errorMessage(error) {
  return text(error?.message, 'Something went wrong. Please try again.');
}

/** The API code of an error, or ''. */
export function errorCode(error) {
  return typeof error?.code === 'string' ? error.code : '';
}

function uid(prefix) {
  return prefix + '-' + Math.random().toString(36).slice(2, 10);
}

// ---- Modal ----

/**
 * Open an accessible modal: role=dialog, labelled by its title, Escape closes, Tab stays inside, focus
 * returns to where it was. Returns {dialog, body, close, done, saved}; set modal.saved = true once
 * something was saved so that done resolves to true whichever way the dialog closes.
 */
export function openModal({ title, wide = false }) {
  ensureStylesheet(STYLESHEET);
  const previous = document.activeElement;
  const titleId = uid('dl-dialog-title');
  const body = h('div', { class: 'dl-dialog__body' });
  const dialog = h(
    'dialog',
    {
      class: 'dialog dl-dialog' + (wide ? ' dl-dialog--wide' : ''),
      role: 'dialog',
      'aria-modal': 'true',
      'aria-labelledby': titleId,
    },
    h('h2', { id: titleId, class: 'dialog__title' }, title),
    body,
  );
  let resolveDone = null;
  const done = new Promise((resolve) => {
    resolveDone = resolve;
  });
  const modal = { dialog, body, done, saved: false, closed: false, close: null };
  modal.close = () => {
    if (modal.closed) return;
    modal.closed = true;
    if (dialog.open) dialog.close();
    dialog.remove();
    if (previous && typeof previous.focus === 'function') previous.focus();
    resolveDone(modal.saved);
  };
  dialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    modal.close();
  });
  dialog.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      modal.close();
      return;
    }
    if (event.key !== 'Tab') return;
    const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((n) => !n.disabled && !n.hidden);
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
  return modal;
}

/** Focus the first field (or button) inside a node. */
export function focusFirst(node) {
  const target = node.querySelector('input, select, textarea') ?? node.querySelector('button');
  if (target) target.focus();
}

/** A labelled field wrapper; control is the node to show when it wraps the input (a typeahead). */
export function field(label, input, { hint = '', wide = false, control = null } = {}) {
  if (!input.id) input.id = uid('dl-field');
  const hintNode = hint ? h('p', { class: 'dl-field__hint muted', id: input.id + '-hint' }, hint) : null;
  if (hintNode) input.setAttribute('aria-describedby', hintNode.id);
  return h(
    'div',
    { class: 'dl-field' + (wide ? ' dl-field--wide' : '') },
    h('label', { class: 'dl-field__label', for: input.id }, label),
    control ?? input,
    hintNode,
  );
}

export function dateInput(value = '') {
  const input = h('input', { class: 'input', type: 'date', required: true });
  input.value = text(value).slice(0, 10);
  return input;
}

export function textInput(value = '', attrs = {}) {
  const input = h('input', { class: 'input', type: 'text', ...attrs });
  input.value = text(value);
  return input;
}

export function errorBox() {
  return h('div', { class: 'dl-errors', role: 'alert' });
}

export function showErrors(box, messages) {
  box.replaceChildren(...messages.filter(Boolean).map((m) => h('p', { class: 'error' }, m)));
}

/** A form inside a modal: Cancel and a submit button; onSubmit runs with the button disabled. */
function modalForm({ content, submitLabel, onSubmit, onCancel }) {
  const errors = errorBox();
  const cancel = h('button', { type: 'button', class: 'button' }, 'Cancel');
  const submit = h('button', { type: 'submit', class: 'button button--primary' }, submitLabel);
  const form = h(
    'form',
    { class: 'dl-form', novalidate: true },
    content,
    errors,
    h('div', { class: 'dialog__actions' }, cancel, submit),
  );
  cancel.addEventListener('click', onCancel);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      await onSubmit(errors);
    } finally {
      submit.disabled = false;
    }
  });
  return { form, errors, submit };
}

// ---- Pickers ----

function matterLabel(matter) {
  const number = text(matter?.matter_number);
  const title = text(matter?.title ?? matter?.matter_title);
  const client = text(matter?.client_name);
  const head = [number, title].filter(Boolean).join(' · ');
  return (client ? head + ' (' + client + ')' : head) || 'Matter';
}

/**
 * Matter typeahead over GET /api/time/matters?q=. Returns {node, input, value(), label()};
 * value() is the chosen matter_id or ''.
 */
export function matterPicker(api, { matterId = '' } = {}) {
  const listId = uid('dl-matters');
  const input = h('input', {
    class: 'input',
    type: 'text',
    role: 'combobox',
    autocomplete: 'off',
    'aria-autocomplete': 'list',
    'aria-expanded': 'false',
    'aria-controls': listId,
    placeholder: 'Search by number, title or client',
  });
  const list = h('ul', { class: 'dl-typeahead__list', id: listId, role: 'listbox', hidden: true });
  let options = [];
  let active = -1;
  let chosen = null;
  let seq = 0;

  function closeList() {
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    active = -1;
  }

  function choose(matter) {
    chosen = matter;
    input.value = matterLabel(matter);
    closeList();
  }

  function highlight(index) {
    active = index;
    [...list.children].forEach((li, i) => li.setAttribute('aria-selected', i === index ? 'true' : 'false'));
    const item = list.children[index];
    if (item) input.setAttribute('aria-activedescendant', item.id);
    else input.removeAttribute('aria-activedescendant');
  }

  function draw() {
    if (options.length === 0) {
      const empty = h('li', { class: 'dl-typeahead__empty muted', role: 'presentation' }, 'No matters');
      list.replaceChildren(empty);
    } else {
      list.replaceChildren(
        ...options.map((matter, i) =>
          h(
            'li',
            {
              id: listId + '-' + i,
              class: 'dl-typeahead__option',
              role: 'option',
              'aria-selected': 'false',
              onmousedown: (event) => {
                event.preventDefault();
                choose(matter);
              },
            },
            matterLabel(matter),
          ),
        ),
      );
    }
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    active = -1;
  }

  async function search(q) {
    const mine = ++seq;
    try {
      const data = await api.get('/api/time/matters?q=' + encodeURIComponent(q));
      if (mine !== seq) return;
      options = Array.isArray(data?.matters) ? data.matters : [];
      draw();
    } catch {
      if (mine !== seq) return;
      options = [];
      closeList();
    }
  }
  const searchSoon = debounce(search, 250);

  input.addEventListener('input', () => {
    chosen = null;
    searchSoon(input.value.trim());
  });
  input.addEventListener('focus', () => {
    if (!chosen && list.hidden) searchSoon(input.value.trim());
  });
  input.addEventListener('blur', () => setTimeout(closeList, 0));
  input.addEventListener('keydown', (event) => {
    if (list.hidden || options.length === 0) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        search(input.value.trim());
      }
      return;
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      highlight(Math.min(active + 1, options.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      highlight(Math.max(active - 1, 0));
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      choose(options[active]);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closeList();
    }
  });

  if (text(matterId)) {
    chosen = { matter_id: text(matterId) };
    input.value = 'Selected matter';
    api
      .get('/api/time/matters?q=')
      .then((data) => {
        const found = (data?.matters ?? []).find((m) => text(m?.matter_id) === text(matterId));
        if (found && chosen && chosen.matter_id === found.matter_id) choose(found);
      })
      .catch(() => {});
  }

  const node = h('div', { class: 'dl-typeahead' }, input, list);
  return {
    node,
    input,
    value: () => text(chosen?.matter_id),
    label: () => (chosen ? matterLabel(chosen) : ''),
  };
}

let peoplePromise = null;

/** People who can be assigned: GET /api/reports/options timekeepers [{id, name}], or [] on failure. */
export function loadPeople(api) {
  if (!peoplePromise) {
    peoplePromise = Promise.resolve()
      .then(() => api.get('/api/reports/options'))
      .then((options) => (Array.isArray(options?.timekeepers) ? options.timekeepers : []))
      .catch(() => {
        peoplePromise = null;
        return [];
      });
  }
  return peoplePromise;
}

/**
 * Assignee select. The first option is "Me" (value '') unless meLabel is null; people are filled in
 * when loaded. current = {id, name} keeps the present assignee selectable.
 */
export function assigneePicker(api, { current = null, meLabel = 'Me' } = {}) {
  const select = h('select', { class: 'input' });
  const currentId = text(current?.id);
  const base = [];
  if (meLabel !== null) base.push({ id: '', name: meLabel });
  if (currentId) base.push({ id: currentId, name: text(current?.name, 'Current assignee') });
  function fill(people) {
    const seen = new Set();
    const all = [...base, ...people].filter((p) => {
      const id = text(p?.id);
      if (seen.has(id)) return false;
      seen.add(id);
      return id !== '' || p === base[0];
    });
    const keep = select.value || currentId;
    select.replaceChildren(
      ...all.map((p) => h('option', { value: text(p?.id) }, text(p?.name, 'Unnamed person'))),
    );
    select.value = keep;
    if (select.value !== keep) select.value = all.length ? text(all[0].id) : '';
  }
  fill([]);
  loadPeople(api).then(fill);
  return { select, value: () => text(select.value) };
}

function createdList(deadlines) {
  const list = Array.isArray(deadlines) ? deadlines : [];
  if (list.length === 0) return h('p', { class: 'muted' }, 'No deadlines were calculated from this event.');
  return h(
    'ul',
    { class: 'dl-created' },
    ...list.map((d) =>
      h(
        'li',
        { class: 'dl-created__item' },
        h('span', { class: 'dl-created__title' }, text(d?.title, '(untitled deadline)')),
        ' ',
        h('span', { class: 'dl-created__date' }, longDay(d?.due_date) || text(d?.due_date)),
      ),
    ),
  );
}

function showCreated(modal, result) {
  const deadlines = Array.isArray(result?.deadlines) ? result.deadlines : [];
  const count = deadlines.length;
  const label = text(result?.event?.rules_label ?? result?.deadlines?.[0]?.rules_label);
  const close = h('button', { type: 'button', class: 'button button--primary' }, 'Close');
  close.addEventListener('click', modal.close);
  const noun = count === 1 ? ' deadline was' : ' deadlines were';
  const summary = 'Event added. ' + count + noun + ' calculated:';
  modal.body.replaceChildren(
    h('p', {}, summary),
    createdList(deadlines),
    label ? h('p', { class: 'muted dl-rules-label' }, label) : null,
    h('div', { class: 'dialog__actions' }, close),
  );
  close.focus();
}

// ---- Add trigger event ----

/** Add a trigger event to a matter and show the RULE deadlines calculated from it. */
export function openAddEventDialog({ api, toast, onDone, matterId } = {}) {
  const modal = openModal({ title: 'Add trigger event' });
  const matter = matterPicker(api, { matterId });
  const type = h(
    'select',
    { class: 'input' },
    ...TRIGGER_TYPES.map((t) => h('option', { value: t.value }, t.label)),
  );
  const court = h('select', { class: 'input' }, h('option', { value: '' }, 'Loading courts…'));
  const date = dateInput('');
  const subject = textInput('', { placeholder: 'For example: motion to compel' });
  const subjectField = field('Subject', subject);
  const assignee = assigneePicker(api);
  const rulesNote = h('p', { class: 'muted dl-rules-label' });

  function syncSubject() {
    subjectField.hidden = type.value !== 'MOTION_SERVED';
  }
  type.addEventListener('change', syncSubject);
  syncSubject();

  api
    .get('/api/deadline-rules')
    .then((rules) => {
      const courts = Array.isArray(rules?.courts) ? rules.courts : [];
      court.replaceChildren(
        h('option', { value: '' }, 'Choose a court…'),
        ...courts.map((c) => {
          const code = text(c?.court_code);
          return h('option', { value: code }, text(c?.court_name, code));
        }),
      );
      if (courts.length === 1) court.value = text(courts[0].court_code);
      rulesNote.textContent = text(rules?.rules_label);
    })
    .catch((error) => {
      court.replaceChildren(h('option', { value: '' }, 'Courts could not be loaded'));
      if (toast) toast(errorMessage(error), 'error');
    });

  const { form } = modalForm({
    content: h(
      'div',
      { class: 'dl-form__fields' },
      field('Matter', matter.input, { wide: true, control: matter.node }),
      field('Trigger', type),
      field('Court', court),
      field('Date', date),
      subjectField,
      field('Assigned to', assignee.select),
      rulesNote,
    ),
    submitLabel: 'Add event',
    onCancel: modal.close,
    onSubmit: async (errors) => {
      const problems = [];
      if (!matter.value()) problems.push('Choose a matter.');
      if (!court.value) problems.push('Choose a court.');
      if (!date.value) problems.push('Enter the date.');
      if (type.value === 'MOTION_SERVED' && !subject.value.trim()) {
        problems.push('Enter the subject of the motion.');
      }
      showErrors(errors, problems);
      if (problems.length) return;
      const body = { event_type: type.value, court_code: court.value, event_date: date.value };
      if (type.value === 'MOTION_SERVED') body.subject = subject.value.trim();
      if (assignee.value()) body.assigned_to = assignee.value();
      try {
        const path = '/api/matters/' + encodeURIComponent(matter.value()) + '/events';
        const result = await api.post(path, body);
        modal.saved = true;
        if (toast) toast('Trigger event added.', 'success');
        if (onDone) onDone(result);
        showCreated(modal, result);
      } catch (error) {
        showErrors(errors, [errorMessage(error)]);
        if (toast) toast(errorMessage(error), 'error');
      }
    },
  });
  modal.body.append(form);
  focusFirst(form);
  return modal.done;
}

// ---- Move trigger event ----

function previewTable(plan) {
  const rows = cascadeRows(plan);
  if (rows.length === 0) return h('p', { class: 'muted' }, 'No deadlines are calculated from this event.');
  return h(
    'table',
    { class: 'table dl-cascade' },
    h('caption', { class: 'dl-sr-only' }, 'Deadlines affected by the move'),
    h(
      'thead',
      {},
      h('tr', {}, h('th', { scope: 'col' }, 'Deadline'), h('th', { scope: 'col' }, 'Change'),
        h('th', { scope: 'col' }, 'Warning')),
    ),
    h(
      'tbody',
      {},
      ...rows.map((row) =>
        h(
          'tr',
          { class: row.warning ? 'dl-cascade__row--warn' : '' },
          h('td', {}, row.title),
          h('td', {}, row.change),
          h('td', { class: row.warning ? 'dl-cascade__warning' : '' }, row.warning),
        ),
      ),
    ),
  );
}

/** Move a trigger event: preview the cascade, then confirm with the plan token. */
export function openMoveEventDialog({ api, toast, eventId, title, currentDate, onDone } = {}) {
  const modal = openModal({ title: 'Move ' + text(title, 'trigger event'), wide: true });
  const date = dateInput(currentDate);
  const notice = h('p', { class: 'dl-notice', role: 'status' });
  const preview = h('div', { class: 'dl-preview', 'aria-live': 'polite' });
  const errors = errorBox();
  const cancel = h('button', { type: 'button', class: 'button' }, 'Cancel');
  const previewButton = h('button', { type: 'submit', class: 'button' }, 'Preview');
  const confirm = h(
    'button',
    { type: 'button', class: 'button button--primary', disabled: true },
    'Confirm move',
  );
  const currentText = longDay(currentDate) || text(currentDate, 'not set');
  const form = h(
    'form',
    { class: 'dl-form', novalidate: true },
    h('p', {}, 'Current date: ' + currentText),
    h('div', { class: 'dl-form__fields' }, field('New date', date)),
    notice,
    preview,
    errors,
    h('div', { class: 'dialog__actions' }, cancel, previewButton, confirm),
  );
  const base = '/api/matter-events/' + encodeURIComponent(text(eventId));
  let plan = null;

  function clearPlan() {
    plan = null;
    confirm.disabled = true;
    preview.replaceChildren();
  }

  async function runPreview() {
    showErrors(errors, []);
    if (!date.value) {
      showErrors(errors, ['Enter the new date.']);
      return false;
    }
    try {
      const result = await api.post(base + '/preview-move', { new_date: date.value });
      plan = result;
      const note = h('p', { class: 'muted dl-cascade__note' }, CASCADE_NOTE);
      preview.replaceChildren(previewTable(result), note);
      confirm.disabled = !text(result?.plan_token);
      return true;
    } catch (error) {
      clearPlan();
      showErrors(errors, [errorMessage(error)]);
      if (toast) toast(errorMessage(error), 'error');
      return false;
    }
  }

  date.addEventListener('input', () => {
    notice.textContent = '';
    clearPlan();
  });
  cancel.addEventListener('click', modal.close);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (previewButton.disabled) return;
    previewButton.disabled = true;
    notice.textContent = '';
    try {
      await runPreview();
    } finally {
      previewButton.disabled = false;
    }
  });
  confirm.addEventListener('click', async () => {
    if (confirm.disabled || !plan) return;
    confirm.disabled = true;
    showErrors(errors, []);
    try {
      const body = { new_date: text(plan.new_date, date.value), plan_token: text(plan.plan_token) };
      const applied = await api.post(base + '/move', body);
      modal.saved = true;
      if (toast) toast('Event moved to ' + (longDay(applied?.new_date) || date.value) + '.', 'success');
      if (onDone) onDone(applied);
      modal.close();
    } catch (error) {
      if (errorCode(error) === 'PLAN_STALE') {
        await runPreview();
        notice.textContent = STALE_MESSAGE;
      } else {
        confirm.disabled = false;
        showErrors(errors, [errorMessage(error)]);
        if (toast) toast(errorMessage(error), 'error');
      }
    }
  });

  modal.body.append(form);
  date.focus();
  return modal.done;
}

// ---- Add manual deadline ----

/** Add a MANUAL deadline to a matter. */
export function openAddDeadlineDialog({ api, toast, onDone, date } = {}) {
  const modal = openModal({ title: 'Add deadline' });
  const matter = matterPicker(api);
  const title = textInput('', { placeholder: 'For example: Mediation statement due' });
  const due = dateInput(date);
  const assignee = assigneePicker(api);
  const { form } = modalForm({
    content: h(
      'div',
      { class: 'dl-form__fields' },
      field('Matter', matter.input, { wide: true, control: matter.node }),
      field('Title', title, { wide: true }),
      field('Due date', due),
      field('Assigned to', assignee.select),
    ),
    submitLabel: 'Add deadline',
    onCancel: modal.close,
    onSubmit: async (errors) => {
      const problems = [];
      if (!matter.value()) problems.push('Choose a matter.');
      if (!title.value.trim()) problems.push('Enter a title.');
      if (!due.value) problems.push('Enter the due date.');
      showErrors(errors, problems);
      if (problems.length) return;
      const body = { matter_id: matter.value(), title: title.value.trim(), due_date: due.value };
      if (assignee.value()) body.assigned_to = assignee.value();
      try {
        const created = await api.post('/api/deadlines', body);
        modal.saved = true;
        if (toast) toast('Deadline added.', 'success');
        if (onDone) onDone(created);
        modal.close();
      } catch (error) {
        showErrors(errors, [errorMessage(error)]);
        if (toast) toast(errorMessage(error), 'error');
      }
    },
  });
  modal.body.append(form);
  focusFirst(form);
  return modal.done;
}
