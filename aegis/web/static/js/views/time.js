// Time screen: the weekly time sheet, keyboard first, with guideline checks and release.
// Pure week logic lives in ../time/week.js; this file is the thin DOM layer.

import { h, ensureStylesheet } from '../ui.js';
import { createMatterPicker } from '../components/matter-picker.js';
import { formatDate, formatHours, formatMoney } from '../format.js';
import {
  canRelease,
  dayTotals,
  groupByDay,
  parseDuration,
  shiftWeek,
  weekDays,
  weekStart,
} from '../time/week.js';

const STATUS_LABEL = { DRAFT: 'Draft', RELEASED: 'Released', BILLED: 'Billed' };
const SEVERITY_LABEL = { BLOCK: 'Block', WARN: 'Warning', ADJUST: 'Adjusted' };
const EDITABLE = ['entry_date', 'matter_id', 'actual_minutes', 'narrative', 'task_code', 'activity_code'];

let ctx = null;
let host = null;
let state = null;
let listeners = [];

function todayIso() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
}

function message(error) {
  return error && error.message ? error.message : 'Something went wrong. Try again.';
}

function emptyDraft(date) {
  return { date, matter: null, hours: '', narrative: '', task: '', activity: '' };
}

function pickerNode(picker) {
  if (picker instanceof Node) return picker;
  return picker.el ?? picker.element ?? picker.root;
}

function matterIdOf(matter) {
  return matter ? (matter.matter_id ?? matter.id) : null;
}

// ---- Dialog ----

function openDialog({ title, body, confirmLabel, danger = false }, validate = () => null) {
  return new Promise((resolve) => {
    const error = h('p', { class: 'time-dialog__error', role: 'alert' });
    const dlg = h('dialog', { class: 'time-dialog', 'aria-label': title });
    const finish = (value) => {
      if (dlg.open) dlg.close();
      dlg.remove();
      resolve(value);
    };
    const confirm = h(
      'button',
      {
        type: 'button',
        class: 'time-btn ' + (danger ? 'time-btn--danger' : 'time-btn--primary'),
        onclick: () => {
          const problem = validate();
          if (problem) error.textContent = problem;
          else finish(true);
        },
      },
      confirmLabel,
    );
    const cancel = h('button', { type: 'button', class: 'time-btn', onclick: () => finish(false) }, 'Cancel');
    dlg.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(false);
    });
    dlg.append(h('h2', {}, title), ...body, error, h('div', { class: 'time-dialog__actions' }, cancel, confirm));
    document.body.append(dlg);
    dlg.showModal();
    const first = dlg.querySelector('input, textarea') ?? cancel;
    first.focus();
  });
}

/** Ask for a reason (10+ characters) for every BLOCK flag. Resolves to {entry_id: {rule_id: reason}} or null. */
async function askOverrides(blocked) {
  const fields = [];
  const body = blocked.map((item) => {
    const box = h(
      'div',
      { class: 'time-dialog__item' },
      h('strong', {}, (item.entry?.matter_number ?? '') + ' ' + (item.entry?.narrative ?? '')),
    );
    for (const flag of item.flags) {
      const input = h('input', {
        class: 'time-input',
        type: 'text',
        'aria-label': 'Reason for override: ' + flag.message,
        placeholder: 'Reason (at least 10 characters)',
      });
      fields.push({ id: item.id, rule: flag.rule_id, input });
      box.append(
        h('p', {}, h('span', { class: 'flag-chip flag-chip--block' }, 'Block'), ' ', flag.message),
        flag.suggestion ? h('p', { class: 'muted' }, 'Suggestion: ' + flag.suggestion) : null,
        input,
      );
    }
    return box;
  });
  const ok = await openDialog(
    {
      title: 'These entries are blocked',
      body: [h('p', {}, 'Give a reason for each blocked rule to release anyway.'), ...body],
      confirmLabel: 'Release with reasons',
    },
    () => {
      const bad = fields.find((f) => f.input.value.trim().length < 10);
      if (!bad) return null;
      bad.input.focus();
      return 'Each reason needs at least 10 characters.';
    },
  );
  if (!ok) return null;
  const overrides = {};
  for (const f of fields) (overrides[f.id] ??= {})[f.rule] = f.input.value.trim();
  return overrides;
}

// ---- Data ----

async function load() {
  const days = weekDays(state.start);
  try {
    const data = await ctx.api.get('/api/time/entries?from=' + days[0] + '&to=' + days[6]);
    state.entries = data.entries ?? [];
    state.selected = new Set([...state.selected].filter((id) => state.entries.some((e) => e.entry_id === id)));
  } catch (error) {
    ctx.toast(message(error), 'error');
  }
  draw();
}

function findEntry(id) {
  return state.entries.find((e) => e.entry_id === id);
}

function normaliseBlocked(list) {
  return (list ?? []).map((b) => {
    const id = typeof b === 'string' ? b : (b.entry_id ?? b.id);
    const entry = findEntry(id);
    const flags = (b.flags ?? b.guideline_flags ?? entry?.guideline_flags ?? []).filter((f) => f.severity === 'BLOCK');
    return { id, entry, flags };
  });
}

async function handleRelease(first) {
  let result = first;
  let released = 0;
  let stuck = 0;
  const overrides = {};
  try {
    for (let round = 0; round < 3; round += 1) {
      released += (result.released ?? []).length;
      const blocked = normaliseBlocked(result.blocked);
      if (blocked.length === 0) break;
      const askable = blocked.filter((b) => b.flags.length > 0);
      stuck += blocked.length - askable.length;
      if (askable.length === 0) break;
      const answer = await askOverrides(askable);
      if (!answer) {
        stuck += askable.length;
        break;
      }
      Object.assign(overrides, answer);
      result = await ctx.api.post('/api/time/release', {
        entry_ids: askable.map((b) => b.id),
        overrides: Object.fromEntries(askable.map((b) => [b.id, overrides[b.id]])),
      });
    }
  } catch (error) {
    ctx.toast(message(error), 'error');
  }
  const parts = [];
  if (released) parts.push(released + (released === 1 ? ' entry' : ' entries') + ' released');
  if (stuck) parts.push(stuck + (stuck === 1 ? ' entry was' : ' entries were') + ' not released');
  if (parts.length) ctx.toast(parts.join('. ') + '.', stuck ? 'warning' : 'success');
  state.selected.clear();
  await load();
}

async function releaseSelected() {
  const ids = [...state.selected].filter((id) => findEntry(id)?.status === 'DRAFT');
  if (ids.length === 0) {
    ctx.toast('Select at least one draft entry to release.', 'warning');
    return;
  }
  try {
    await handleRelease(await ctx.api.post('/api/time/release', { entry_ids: ids, overrides: {} }));
  } catch (error) {
    ctx.toast(message(error), 'error');
  }
}

async function releaseDay(date) {
  try {
    await handleRelease(await ctx.api.post('/api/time/release-day', { date }));
  } catch (error) {
    ctx.toast(message(error), 'error');
  }
}

async function deleteSelected() {
  const ids = [...state.selected].filter((id) => findEntry(id)?.status === 'DRAFT');
  if (ids.length === 0) {
    ctx.toast('Select at least one draft entry to delete. Released entries cannot be deleted.', 'warning');
    return;
  }
  const ok = await openDialog({
    title: 'Delete ' + ids.length + (ids.length === 1 ? ' draft entry?' : ' draft entries?'),
    body: [h('p', {}, 'This cannot be undone.')],
    confirmLabel: 'Delete',
    danger: true,
  });
  if (!ok) return;
  let failed = 0;
  for (const id of ids) {
    try {
      await ctx.api.del('/api/time/entries/' + id);
      state.selected.delete(id);
    } catch (error) {
      failed += 1;
      ctx.toast(message(error), 'error');
    }
  }
  if (failed < ids.length) ctx.toast('Deleted ' + (ids.length - failed) + ' draft ' + (ids.length - failed === 1 ? 'entry.' : 'entries.'), 'success');
  await load();
}

// ---- New entry rows ----

function openNewRow(date) {
  state.activeDate = date;
  state.newRows[date] ??= emptyDraft(date);
  state.focusKey = 'new:' + date + ':matter';
  draw();
}

async function saveNew(date) {
  const draft = state.newRows[date];
  const matterId = matterIdOf(draft.matter);
  const minutes = parseDuration(draft.hours);
  if (!matterId) return ctx.toast('Choose a matter for this entry.', 'warning');
  if (minutes === null) return ctx.toast('Enter the time like 1.5, 45m or 1:30.', 'warning');
  if (!draft.narrative.trim()) return ctx.toast('Describe the work in the narrative.', 'warning');
  try {
    await ctx.api.post('/api/time/entries', {
      matter_id: matterId,
      entry_date: draft.date,
      actual_minutes: minutes,
      narrative: draft.narrative.trim(),
      task_code: draft.task.trim() || null,
      activity_code: draft.activity.trim() || null,
      is_billable: true,
      is_travel: false,
    });
  } catch (error) {
    ctx.toast(message(error), 'error'); // the row stays as typed
    return;
  }
  state.newRows[date] = emptyDraft(draft.date);
  state.focusKey = 'new:' + date + ':matter';
  ctx.toast('Entry saved as a draft.', 'success');
  await load();
}

function cancelNew(date) {
  delete state.newRows[date];
  state.focusKey = 'add:' + date;
  draw();
}

function newRow(date) {
  const draft = state.newRows[date];
  const bind = (name, key, attrs = {}) =>
    h('input', {
      class: 'time-input',
      type: 'text',
      'data-key': 'new:' + date + ':' + name,
      value: draft[key],
      oninput: (event) => {
        draft[key] = event.target.value;
      },
      ...attrs,
    });
  const picker = createMatterPicker({
    onSelect: (matter) => {
      draft.matter = matter;
    },
    initialMatter: draft.matter,
    placeholder: 'Matter',
  });
  const pickerCell = h('td', { 'data-key': 'new:' + date + ':matter' }, pickerNode(picker));
  const dateInput = h('input', {
    class: 'time-input',
    type: 'date',
    'aria-label': 'Date',
    'data-key': 'new:' + date + ':date',
    value: draft.date,
    onchange: (event) => {
      if (event.target.value) draft.date = event.target.value;
    },
  });
  const row = h(
    'tr',
    {
      class: 'time-new',
      onkeydown: (event) => {
        if (event.defaultPrevented) return;
        if (event.key === 'Enter' && !event.ctrlKey && !event.metaKey) {
          event.preventDefault();
          saveNew(date);
        } else if (event.key === 'Escape') {
          event.preventDefault();
          cancelNew(date);
        }
      },
    },
    h('td', {}),
    h('td', {}, dateInput),
    pickerCell,
    h('td', {}, bind('hours', 'hours', { 'aria-label': 'Time (1.5, 45m or 1:30)', placeholder: '1.5', class: 'time-input time-input--short' })),
    h('td', {}, bind('narrative', 'narrative', { 'aria-label': 'Narrative', placeholder: 'What did you do?' })),
    h('td', {}, bind('task', 'task', { 'aria-label': 'Task code', placeholder: 'L110', class: 'time-input time-input--short' })),
    h('td', {}, bind('activity', 'activity', { 'aria-label': 'Activity code', placeholder: 'A104', class: 'time-input time-input--short' })),
    h('td', { colspan: 3, class: 'muted' }, 'Enter saves, Esc cancels'),
  );
  return row;
}

// ---- Inline edit ----

function startEdit(td, entry) {
  const field = td.dataset.field;
  if (entry.status !== 'DRAFT' || !EDITABLE.includes(field) || td.querySelector('input')) return;
  let busy = false;
  let input;
  let readValue;
  let picked = null;
  if (field === 'matter_id') {
    const picker = createMatterPicker({
      onSelect: (matter) => {
        picked = matter;
      },
      initialMatter: { matter_id: entry.matter_id, matter_number: entry.matter_number, title: entry.matter_title },
      placeholder: 'Matter',
    });
    input = pickerNode(picker);
    readValue = () => (picked ? matterIdOf(picked) : entry.matter_id);
  } else {
    const initial = {
      entry_date: entry.entry_date,
      actual_minutes: formatHours(entry.actual_minutes),
      narrative: entry.narrative ?? '',
      task_code: entry.task_code ?? '',
      activity_code: entry.activity_code ?? '',
    }[field];
    input = h('input', {
      class: 'time-input',
      type: field === 'entry_date' ? 'date' : 'text',
      'aria-label': field.replace('_', ' '),
      value: initial,
    });
    readValue = () => {
      const text = input.value.trim();
      if (field === 'actual_minutes') return parseDuration(text);
      if (field === 'task_code' || field === 'activity_code') return text || null;
      return text;
    };
  }
  const cancel = () => {
    state.focusKey = entry.entry_id + ':' + field;
    draw();
  };
  const commit = async () => {
    if (busy) return;
    const value = readValue();
    if (field === 'actual_minutes' && value === null) {
      ctx.toast('Enter the time like 1.5, 45m or 1:30.', 'warning');
      input.focus();
      return;
    }
    if ((field === 'narrative' || field === 'entry_date') && !value) {
      ctx.toast('This cannot be empty.', 'warning');
      input.focus();
      return;
    }
    const before = field === 'actual_minutes' ? entry.actual_minutes : entry[field];
    if (value === before || (value === null && !before)) return cancel();
    busy = true;
    try {
      const updated = await ctx.api.patch('/api/time/entries/' + entry.entry_id, { [field]: value });
      const index = state.entries.findIndex((e) => e.entry_id === entry.entry_id);
      if (index >= 0) state.entries[index] = updated;
      state.focusKey = entry.entry_id + ':' + field;
      draw();
    } catch (error) {
      busy = false;
      ctx.toast(message(error), 'error'); // keep what was typed
      const target = input.matches?.('input') ? input : input.querySelector('input');
      if (target) target.focus();
    }
  };
  td.replaceChildren(input);
  td.addEventListener('keydown', (event) => {
    if (event.defaultPrevented) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      event.stopPropagation();
      commit();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      cancel();
    }
  });
  td.addEventListener('focusout', (event) => {
    if (!td.contains(event.relatedTarget)) commit();
  });
  (input.matches?.('input') ? input : (input.querySelector('input, button') ?? input)).focus();
}

// ---- Drawing ----

function flagChips(flags) {
  return (flags ?? []).map((flag) => {
    const kind = String(flag.severity ?? '').toLowerCase();
    return h(
      'span',
      { class: 'flag-chip flag-chip--' + kind, tabindex: 0 },
      SEVERITY_LABEL[flag.severity] ?? flag.severity,
      h(
        'span',
        { class: 'flag-chip__tip', role: 'tooltip' },
        flag.message,
        flag.suggestion ? h('br', {}) : null,
        flag.suggestion ? 'Suggestion: ' + flag.suggestion : null,
      ),
    );
  });
}

function entryRow(entry) {
  const draft = entry.status === 'DRAFT';
  const cell = (field, content, extra = {}) =>
    h(
      'td',
      {
        'data-field': field,
        'data-key': entry.entry_id + ':' + field,
        tabindex: draft ? 0 : null,
        ondblclick: draft ? (event) => startEdit(event.currentTarget, entry) : null,
        ...extra,
      },
      content,
    );
  const check = draft
    ? h('input', {
        type: 'checkbox',
        'aria-label': 'Select entry ' + (entry.narrative ?? ''),
        checked: state.selected.has(entry.entry_id),
        onclick: (event) => toggleSelect(entry.entry_id, event.target.checked, event.shiftKey),
      })
    : null;
  const amount = entry.amount
    ? formatMoney(entry.amount) + (entry.rate ? ' at ' + formatMoney(entry.rate) + '/h' : '')
    : '';
  return h(
    'tr',
    {
      'data-entry': entry.entry_id,
      'data-key': entry.entry_id,
      tabindex: 0,
      class: state.selected.has(entry.entry_id) ? 'is-selected' : null,
    },
    h('td', {}, check),
    cell('entry_date', formatDate(entry.entry_date, 'weekday')),
    cell('matter_id', (entry.matter_number ?? '') + ' ' + (entry.matter_title ?? '')),
    cell('actual_minutes', formatHours(entry.actual_minutes) + ' → ' + formatHours(entry.billable_minutes ?? 0), { class: 'num' }),
    cell('narrative', entry.narrative ?? ''),
    cell('task_code', entry.task_code ?? ''),
    cell('activity_code', entry.activity_code ?? ''),
    h('td', {}, h('span', { class: 'pill pill--' + String(entry.status).toLowerCase() }, STATUS_LABEL[entry.status] ?? entry.status)),
    h('td', { class: 'num' }, entry.is_billable === false ? h('span', { class: 'muted' }, 'Non-billable') : amount),
    h('td', {}, ...flagChips(entry.guideline_flags)),
  );
}

function toggleSelect(id, checked, range) {
  if (range && state.lastSelected && state.lastSelected !== id) {
    const order = state.order;
    const a = order.indexOf(state.lastSelected);
    const b = order.indexOf(id);
    if (a >= 0 && b >= 0) {
      for (const other of order.slice(Math.min(a, b), Math.max(a, b) + 1)) {
        if (checked) state.selected.add(other);
        else state.selected.delete(other);
      }
    }
  } else if (checked) state.selected.add(id);
  else state.selected.delete(id);
  state.lastSelected = id;
  const entry = findEntry(id);
  if (entry) state.activeDate = entry.entry_date;
  state.focusKey = id;
  draw();
}

function totalsStrip(days, groups) {
  const totals = days.map((d) => dayTotals(groups[d] ?? []));
  const max = Math.max(1, ...totals.map((t) => t.released + t.draft));
  const today = todayIso();
  return h(
    'div',
    { class: 'time-strip', role: 'list', 'aria-label': 'Hours by day' },
    ...days.map((date, i) => {
      const t = totals[i];
      const pct = (n) => Math.round((n * 100) / max) + '%';
      const released = h('span', { class: 'time-day__released' });
      const drafts = h('span', { class: 'time-day__draft' });
      released.style.width = pct(t.released);
      drafts.style.width = pct(t.draft);
      return h(
        'div',
        { class: 'time-day' + (date === today ? ' time-day--today' : ''), role: 'listitem' },
        h('div', { class: 'time-day__name' }, formatDate(date, 'weekday')),
        h('div', { class: 'time-day__hours' }, formatHours(t.actual) + ' worked'),
        h('div', { class: 'time-day__hours' }, formatHours(t.billable) + ' billable'),
        h('div', { class: 'time-day__bar', 'aria-hidden': 'true' }, released, drafts),
        h('div', { class: 'time-day__legend' }, 'Released ' + formatHours(t.released) + ', draft ' + formatHours(t.draft)),
      );
    }),
  );
}

function draw() {
  if (!state || !host) return;
  const active = document.activeElement;
  const keep = state.focusKey ?? active?.closest?.('[data-key]')?.dataset.key ?? active?.dataset?.key ?? null;
  state.focusKey = null;

  const days = weekDays(state.start);
  const groups = groupByDay(state.entries);
  state.order = [];
  const body = h('tbody', {});
  for (const date of days) {
    const list = groups[date] ?? [];
    const hasDrafts = list.some((e) => e.status === 'DRAFT');
    body.append(
      h(
        'tr',
        { class: 'time-group' },
        h(
          'td',
          { colspan: 10 },
          formatDate(date, 'long'),
          h(
            'span',
            { class: 'time-group__tools' },
            h(
              'button',
              { type: 'button', class: 'time-btn', disabled: hasDrafts ? null : true, onclick: () => releaseDay(date) },
              'Release this day',
            ),
          ),
        ),
      ),
    );
    if (state.newRows[date]) body.append(newRow(date));
    else {
      body.append(
        h(
          'tr',
          { class: 'time-add', tabindex: 0, 'data-key': 'add:' + date, onclick: () => openNewRow(date), onkeydown: (e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              openNewRow(date);
            }
          } },
          h('td', { colspan: 10, class: 'muted' }, '+ Add entry for ' + formatDate(date, 'weekday')),
        ),
      );
    }
    for (const entry of list) {
      if (entry.status === 'DRAFT') state.order.push(entry.entry_id);
      body.append(entryRow(entry));
    }
  }

  const headers = ['', 'Date', 'Matter', 'Hours (worked → billable)', 'Narrative', 'Task', 'Activity', 'Status', 'Amount', 'Flags'];
  const table = h(
    'table',
    { class: 'time-table', 'aria-label': 'Time entries for the week' },
    h('thead', {}, h('tr', {}, ...headers.map((t) => h('th', { scope: 'col' }, t)))),
    body,
  );
  table.addEventListener('keydown', onTableKey);

  const nav = h(
    'div',
    { class: 'time-nav' },
    h('button', { type: 'button', class: 'time-btn', onclick: () => goTo(shiftWeek(state.start, -1)) }, 'Previous week'),
    h('button', { type: 'button', class: 'time-btn', onclick: () => goTo(weekStart(todayIso())) }, 'This week'),
    h('button', { type: 'button', class: 'time-btn', onclick: () => goTo(shiftWeek(state.start, 1)) }, 'Next week'),
  );
  const toolbar = h(
    'div',
    { class: 'time-toolbar' },
    h('button', { type: 'button', class: 'time-btn time-btn--primary', onclick: releaseSelected }, 'Release selected (Ctrl+Enter)'),
    h('button', { type: 'button', class: 'time-btn', onclick: () => releaseDay(state.activeDate) }, 'Release this day'),
    h('button', { type: 'button', class: 'time-btn time-btn--danger', onclick: deleteSelected }, 'Delete selected drafts'),
    h('span', { class: 'time-toolbar__hint' }, state.selected.size + ' selected. Press N to add an entry for today.'),
  );
  const empty = state.entries.length === 0
    ? h('p', { class: 'time-empty' }, 'No time recorded this week. Choose "Add entry" on a day, or press N, to add your first entry.')
    : null;

  host.replaceChildren(
    ...[
      h('div', { class: 'time-head' }, h('h1', {}, 'Week of ' + formatDate(state.start, 'long')), nav),
      totalsStrip(days, groups),
      toolbar,
      empty,
      table,
    ].filter(Boolean),
  );

  if (keep) {
    const target = host.querySelector('[data-key="' + keep + '"]');
    const focusable = target && (target.matches('input, button, [tabindex]') ? target : target.querySelector('input, button, [tabindex]'));
    if (focusable) focusable.focus();
  }
}

function goTo(start) {
  state.start = start;
  state.selected.clear();
  state.activeDate = todayIso() >= start && todayIso() <= weekDays(start)[6] ? todayIso() : start;
  load();
}

function onTableKey(event) {
  const target = event.target;
  if (['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON'].includes(target.tagName)) return;
  const row = target.closest('tr');
  if (!row || !row.matches('tr[data-entry], tr.time-add')) return;
  const entry = row.dataset.entry ? findEntry(row.dataset.entry) : null;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const rows = [...host.querySelectorAll('tr[data-entry], tr.time-add')];
    const next = rows[rows.indexOf(row) + (event.key === 'ArrowDown' ? 1 : -1)];
    if (!next) return;
    const field = target.dataset?.field;
    const sameCell = field ? next.querySelector('[data-field="' + field + '"][tabindex]') : null;
    (sameCell ?? next).focus();
  } else if (event.key === 'Enter' && entry && entry.status === 'DRAFT') {
    event.preventDefault();
    const td = target.closest('td[data-field]') ?? row.querySelector('td[data-field="narrative"]');
    startEdit(td, entry);
  } else if (event.key === ' ' && entry && entry.status === 'DRAFT' && target === row) {
    event.preventDefault();
    toggleSelect(entry.entry_id, !state.selected.has(entry.entry_id), event.shiftKey);
  }
}

function onWindowKey(event) {
  if (document.querySelector('dialog[open]')) return;
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    releaseSelected();
    return;
  }
  const t = event.target;
  const typing = t && (['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName) || t.isContentEditable);
  if (!typing && !event.ctrlKey && !event.metaKey && !event.altKey && (event.key === 'n' || event.key === 'N')) {
    event.preventDefault();
    const today = todayIso();
    openNewRow(weekDays(state.start).includes(today) ? today : state.start);
  }
}

export function render(container, context) {
  unmount();
  ctx = context;
  host = container;
  ensureStylesheet('/css/views/time.css');
  const today = todayIso();
  state = {
    start: weekStart(today),
    entries: [],
    selected: new Set(),
    lastSelected: null,
    newRows: {},
    activeDate: today,
    order: [],
    focusKey: null,
  };
  container.classList.add('time-view');
  window.addEventListener('keydown', onWindowKey);
  listeners.push(() => window.removeEventListener('keydown', onWindowKey));
  draw();
  return load();
}

export function unmount() {
  for (const off of listeners) off();
  listeners = [];
  for (const dlg of document.querySelectorAll('dialog.time-dialog')) dlg.remove();
  if (host) host.classList.remove('time-view');
  state = null;
  host = null;
  ctx = null;
}
