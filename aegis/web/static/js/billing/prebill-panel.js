// Pre-bill review side panel. Pure logic lives in ./prebill-model.js.
//
// renderPrebillPanel(container, ctx, prebillId, {onChanged, onClose}) fills `container` with the panel and
// returns {close, destroy, reload}. Rendering again into the same container tears the previous panel down
// first. The Escape key is handled on the panel element itself, so no listener outlives the panel.

import { formatDate, formatMoney } from '../format.js';
import { confirmDialog, ensureStylesheet, h } from '../ui.js';
import {
  canInclude,
  groupLines,
  hasBlockFlag,
  lineNet,
  severityText,
  shownDescription,
  stateActions,
  stateLabel,
  validateWritedown,
  validateWritedownNote,
  warningText,
} from './prebill-model.js';

const BASE = '/api/billing';
const instances = new WeakMap(); // container -> destroy()
let reasonsCache = null;

function money(value) {
  try {
    return formatMoney(value ?? '0');
  } catch {
    return String(value ?? '');
  }
}

function dateText(iso) {
  try {
    return formatDate(iso);
  } catch {
    return String(iso ?? '');
  }
}

function errorMessage(error) {
  return String((error && error.message) || error || 'Something went wrong.');
}

export function renderPrebillPanel(container, ctx, prebillId, { onChanged, onClose } = {}) {
  const previous = instances.get(container);
  if (previous) previous();
  ensureStylesheet('/css/views/prebill.css');

  const state = {
    prebill: null,
    reasons: [],
    loadError: null,
    busy: false,
    destroyed: false,
    writedownFor: null, // line_id with the write-down form open
    writedownDraft: { amount: '', reason: '', note: '' },
    writedownError: null,
    editingFor: null, // line_id with the description editor open
    editDraft: '',
  };

  const titleId = 'prebill-title-' + Math.random().toString(36).slice(2);
  const panel = h('aside', {
    class: 'prebill',
    'aria-labelledby': titleId,
    tabindex: '-1',
  });

  function onKeydown(event) {
    if (event.key !== 'Escape' || state.destroyed) return;
    if (document.querySelector('dialog[open]')) return;
    event.preventDefault();
    event.stopPropagation();
    if (state.writedownFor) {
      const id = state.writedownFor;
      closeWritedown();
      draw('wd-open:' + id);
    } else if (state.editingFor) {
      const id = state.editingFor;
      state.editingFor = null;
      draw('desc-open:' + id);
    } else {
      close();
    }
  }
  panel.addEventListener('keydown', onKeydown);

  function destroy() {
    if (state.destroyed) return;
    state.destroyed = true;
    panel.removeEventListener('keydown', onKeydown);
    panel.remove();
    if (instances.get(container) === destroy) instances.delete(container);
  }

  function close() {
    destroy();
    if (typeof onClose === 'function') onClose();
  }

  instances.set(container, destroy);
  container.replaceChildren(panel);

  const fail = (error) => {
    const message = errorMessage(error);
    if (ctx && typeof ctx.toast === 'function') ctx.toast(message, 'error');
    return message;
  };

  // ---- focus keeping ----

  function currentFocusKey() {
    const active = document.activeElement;
    if (!active || !panel.contains(active)) return null;
    return active.dataset ? active.dataset.focus ?? null : null;
  }

  function restoreFocus(key, hadFocus) {
    let target = key ? panel.querySelector('[data-focus="' + CSS.escape(key) + '"]') : null;
    if (!target && key && key.startsWith('state:')) target = panel.querySelector('[data-focus^="state:"]');
    if (!target && (key || hadFocus)) target = panel;
    if (target && typeof target.focus === 'function') target.focus();
  }

  // ---- data ----

  async function loadReasons() {
    if (reasonsCache) return reasonsCache;
    const data = await ctx.api.get(BASE + '/writedown-reasons');
    reasonsCache = Array.isArray(data?.reasons) ? data.reasons : [];
    return reasonsCache;
  }

  async function load() {
    state.loadError = null;
    try {
      const [prebill, reasons] = await Promise.all([
        ctx.api.get(BASE + '/prebills/' + encodeURIComponent(prebillId)),
        loadReasons().catch((error) => {
          fail(error);
          return [];
        }),
      ]);
      state.prebill = prebill;
      state.reasons = reasons;
    } catch (error) {
      state.loadError = fail(error);
    }
    if (!state.destroyed) draw(null, true);
  }

  async function act(request, focusKey, after) {
    if (state.busy || state.destroyed) return false;
    state.busy = true;
    panel.setAttribute('aria-busy', 'true');
    let ok = false;
    try {
      const detail = await request();
      if (state.destroyed) return false;
      state.prebill = detail;
      ok = true;
      if (after) after();
      if (typeof onChanged === 'function') onChanged(detail);
    } catch (error) {
      fail(error);
    } finally {
      state.busy = false;
      panel.removeAttribute('aria-busy');
    }
    if (!state.destroyed) draw(focusKey);
    return ok;
  }

  const lineUrl = (lineId, suffix = '') =>
    BASE + '/prebills/' + encodeURIComponent(prebillId) + '/lines/' + encodeURIComponent(lineId) + suffix;

  function closeWritedown() {
    state.writedownFor = null;
    state.writedownDraft = { amount: '', reason: '', note: '' };
    state.writedownError = null;
  }

  function openWritedown(line) {
    state.editingFor = null;
    state.writedownFor = line.line_id;
    state.writedownDraft = {
      amount: line.writedown_amount && line.writedown_amount !== '0.00' ? line.writedown_amount : '',
      reason: line.writedown_reason ?? '',
      note: line.writedown_note ?? '',
    };
    state.writedownError = null;
    draw('wd-amount:' + line.line_id);
  }

  function submitWritedown(line) {
    const draft = state.writedownDraft;
    const error =
      validateWritedown(draft.amount, line.amount, draft.reason) || validateWritedownNote(draft.reason, draft.note);
    if (error) {
      state.writedownError = error;
      const field = error === 'Choose a reason.' ? 'wd-reason:' : error.startsWith('Add a note') ? 'wd-note:' : 'wd-amount:';
      draw(field + line.line_id);
      return;
    }
    const body = { amount: draft.amount.trim(), reason: draft.reason };
    if (draft.note.trim()) body.note = draft.note.trim();
    act(() => ctx.api.post(lineUrl(line.line_id, '/writedown'), body), 'wd-open:' + line.line_id, closeWritedown);
  }

  function toggleIncluded(line) {
    const suffix = line.included === false ? '/include' : '/exclude';
    act(() => ctx.api.post(lineUrl(line.line_id, suffix)), 'excl:' + line.line_id, () => {
      if (state.writedownFor === line.line_id) closeWritedown();
    });
  }

  function openEdit(line) {
    closeWritedown();
    state.editingFor = line.line_id;
    state.editDraft = shownDescription(line);
    draw('desc-input:' + line.line_id);
  }

  function submitEdit(line) {
    const description = state.editDraft;
    act(() => ctx.api.patch(lineUrl(line.line_id), { description }), 'desc-open:' + line.line_id, () => {
      state.editingFor = null;
    });
  }

  function changeState(next) {
    act(
      () => ctx.api.post(BASE + '/prebills/' + encodeURIComponent(prebillId) + '/state', { state: next }),
      'state:' + next,
    );
  }

  async function rebuild() {
    const { confirmed } = await confirmDialog({
      title: 'Rebuild this pre-bill?',
      body:
        'The pre-bill is built again from current time and expenses. Write-downs, exclusions and edited ' +
        'descriptions stay on lines that are still there, and the state goes back to Built.',
      confirmLabel: 'Rebuild',
    });
    if (!confirmed || state.destroyed) {
      restoreFocus('rebuild', true);
      return;
    }
    closeWritedown();
    state.editingFor = null;
    act(() => ctx.api.post(BASE + '/prebills/' + encodeURIComponent(prebillId) + '/rebuild'), 'rebuild');
  }

  // ---- drawing ----

  function header(pb) {
    return h(
      'header',
      { class: 'prebill__head' },
      h(
        'div',
        { class: 'prebill__title-row' },
        h(
          'h2',
          { class: 'prebill__title', id: titleId },
          pb ? h('span', { class: 'prebill__number' }, pb.matter_number) : 'Pre-bill',
          pb ? ' ' + (pb.matter_title ?? '') : null,
        ),
        h(
          'button',
          {
            type: 'button',
            class: 'button prebill__close',
            'aria-label': 'Close pre-bill',
            'data-focus': 'close',
            onclick: close,
          },
          '×',
        ),
      ),
      pb
        ? h(
            'dl',
            { class: 'prebill__facts' },
            h('dt', {}, 'Client'),
            h('dd', {}, pb.client_name ?? ''),
            h('dt', {}, 'Reviewer'),
            h('dd', {}, pb.reviewer_name ?? 'No reviewer'),
            h('dt', {}, 'State'),
            h('dd', {}, h('span', { class: 'prebill__pill prebill__pill--' + String(pb.state).toLowerCase() }, stateLabel(pb.state))),
          )
        : null,
    );
  }

  function warnings(pb) {
    const items = [];
    for (const warning of pb.warnings ?? []) {
      items.push(h('li', { class: 'prebill__warning' }, h('span', { class: 'prebill__warning-tag' }, 'Warning'), ' ', warningText(warning)));
    }
    if (pb.cap) {
      const over = pb.cap.over_amount && pb.cap.over_amount !== '0.00' ? ', ' + money(pb.cap.over_amount) + ' over' : '';
      items.push(
        h(
          'li',
          { class: 'prebill__cap' },
          'Fee cap ' + money(pb.cap.cap) + ': ',
          h('span', { class: 'prebill__num' }, String(pb.cap.percent ?? '0') + '%'),
          ' used' + over + '.',
        ),
      );
    }
    if (items.length === 0) return null;
    return h('ul', { class: 'prebill__warnings', 'aria-label': 'Warnings' }, items);
  }

  function payers(pb) {
    const split = pb.split ?? [];
    return h(
      'section',
      { class: 'prebill__section' },
      h('h3', { class: 'prebill__subhead' }, split.length > 1 ? 'Split payers' : 'Payer'),
      h(
        'ul',
        { class: 'prebill__payers' },
        split.map((payer, index) =>
          h(
            'li',
            {},
            payer.client_name ?? '',
            index === 0 && split.length > 1 ? h('span', { class: 'prebill__muted' }, ' (primary)') : null,
            ' ',
            h('span', { class: 'prebill__num' }, String(payer.percent ?? '') + '%'),
          ),
        ),
      ),
      h(
        'p',
        { class: 'prebill__trust' },
        'Trust available ',
        h('span', { class: 'prebill__num' }, money(pb.trust_available ?? '0.00')),
      ),
    );
  }

  function totals(pb) {
    const row = (label, value, extra = '') =>
      h('div', { class: 'prebill__total-row' + extra }, h('dt', {}, label), h('dd', { class: 'prebill__num' }, value));
    return h(
      'dl',
      { class: 'prebill__totals' },
      row('Fees', money(pb.fees_total)),
      row('Expenses', money(pb.expenses_total)),
      row('Write-downs', (Number(pb.adjustments_total) === 0 ? '' : '−') + money(pb.adjustments_total)),
      row('Total', money(pb.total), ' prebill__total-row--grand'),
    );
  }

  function actions(pb) {
    const next = stateActions(pb.state);
    const finalized = pb.state === 'FINALIZED';
    return h(
      'div',
      { class: 'prebill__actions', role: 'group', 'aria-label': 'Pre-bill state' },
      next.map((item) =>
        h(
          'button',
          {
            type: 'button',
            class: 'button' + (item.state === 'READY' ? ' button--primary' : ''),
            'data-focus': 'state:' + item.state,
            onclick: () => changeState(item.state),
          },
          item.label,
        ),
      ),
      finalized
        ? h('p', { class: 'prebill__muted' }, 'This pre-bill is finalized and can no longer change.')
        : h('button', { type: 'button', class: 'button', 'data-focus': 'rebuild', onclick: rebuild }, 'Rebuild'),
    );
  }

  function flagList(line) {
    const flags = line.flags ?? [];
    if (flags.length === 0) return null;
    return h(
      'ul',
      { class: 'prebill__flags' },
      flags.map((flag) => {
        const block = String(flag.severity ?? '').toUpperCase() === 'BLOCK';
        return h(
          'li',
          { class: 'prebill__flag' + (block ? ' prebill__flag--block' : '') },
          h('span', { class: 'prebill__flag-tag' }, severityText(flag.severity)),
          ' ',
          flag.message ?? '',
          flag.suggestion ? h('span', { class: 'prebill__suggestion' }, ' Suggestion: ' + flag.suggestion) : null,
        );
      }),
    );
  }

  function writedownForm(line) {
    const id = line.line_id;
    const draft = state.writedownDraft;
    const base = 'prebill-wd-' + id;
    const errorId = base + '-error';
    const amount = h('input', {
      class: 'input prebill__amount-input',
      id: base + '-amount',
      inputmode: 'decimal',
      autocomplete: 'off',
      value: draft.amount,
      'data-focus': 'wd-amount:' + id,
      'aria-describedby': state.writedownError ? errorId : null,
    });
    amount.addEventListener('input', () => (draft.amount = amount.value));
    const reason = h(
      'select',
      { class: 'input', id: base + '-reason', 'data-focus': 'wd-reason:' + id },
      h('option', { value: '' }, 'Choose a reason'),
      state.reasons.map((r) => h('option', { value: r.code, selected: r.code === draft.reason }, r.label)),
    );
    reason.addEventListener('change', () => (draft.reason = reason.value));
    const note = h('input', {
      class: 'input',
      id: base + '-note',
      autocomplete: 'off',
      value: draft.note,
      'data-focus': 'wd-note:' + id,
    });
    note.addEventListener('input', () => (draft.note = note.value));
    const form = h(
      'form',
      { class: 'prebill__form', 'aria-label': 'Write-down', novalidate: true },
      h('label', { for: amount.id }, 'Amount (up to ' + money(line.amount) + ')'),
      amount,
      h('label', { for: reason.id }, 'Reason'),
      reason,
      h('label', { for: note.id }, 'Note (optional, needed for Other)'),
      note,
      state.writedownError ? h('p', { class: 'prebill__error', id: errorId, role: 'alert' }, state.writedownError) : null,
      h(
        'div',
        { class: 'prebill__form-actions' },
        h('button', { type: 'submit', class: 'button button--primary', 'data-focus': 'wd-save:' + id }, 'Save write-down'),
        h(
          'button',
          {
            type: 'button',
            class: 'button',
            'data-focus': 'wd-cancel:' + id,
            onclick: () => {
              closeWritedown();
              draw('wd-open:' + id);
            },
          },
          'Cancel',
        ),
      ),
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submitWritedown(line);
    });
    return form;
  }

  function editForm(line) {
    const id = line.line_id;
    const input = h('textarea', {
      class: 'input prebill__desc-input',
      id: 'prebill-desc-' + id,
      rows: '3',
      'data-focus': 'desc-input:' + id,
    });
    input.value = state.editDraft;
    input.addEventListener('input', () => (state.editDraft = input.value));
    const form = h(
      'form',
      { class: 'prebill__form', 'aria-label': 'Edit description' },
      h('label', { for: input.id }, 'Description on the invoice (empty goes back to the original)'),
      input,
      h(
        'div',
        { class: 'prebill__form-actions' },
        h('button', { type: 'submit', class: 'button button--primary', 'data-focus': 'desc-save:' + id }, 'Save description'),
        h(
          'button',
          {
            type: 'button',
            class: 'button',
            'data-focus': 'desc-cancel:' + id,
            onclick: () => {
              state.editingFor = null;
              draw('desc-open:' + id);
            },
          },
          'Cancel',
        ),
      ),
    );
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        submitEdit(line);
      }
    });
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submitEdit(line);
    });
    return form;
  }

  function lineItem(line, finalized) {
    const id = line.line_id;
    const excluded = line.included === false;
    const block = hasBlockFlag(line);
    const shown = shownDescription(line);
    const edited = shown !== String(line.description ?? '');
    const codes = [line.task_code, line.activity_code, line.expense_code].filter(Boolean).join(' / ');
    const hasWritedown = line.writedown_amount && line.writedown_amount !== '0.00';
    const includable = !excluded || canInclude(line);
    return h(
      'li',
      {
        class:
          'prebill__line' + (excluded ? ' prebill__line--excluded' : '') + (block ? ' prebill__line--block' : ''),
      },
      h(
        'div',
        { class: 'prebill__line-top' },
        h('span', { class: 'prebill__num prebill__date' }, line.line_date ? dateText(line.line_date) : ''),
        line.timekeeper_name ? h('span', { class: 'prebill__tk' }, line.timekeeper_name) : null,
        excluded ? h('span', { class: 'prebill__pill prebill__pill--excluded' }, 'Excluded') : null,
        block ? h('span', { class: 'prebill__pill prebill__pill--block' }, 'Blocked by guideline') : null,
      ),
      h(
        'p',
        { class: 'prebill__desc', title: edited ? 'Original: ' + (line.description ?? '') : null },
        shown,
        edited ? h('span', { class: 'prebill__muted' }, ' (edited)') : null,
      ),
      h(
        'div',
        { class: 'prebill__line-figures' },
        codes ? h('span', { class: 'prebill__num prebill__codes' }, codes) : null,
        line.quantity != null
          ? h('span', { class: 'prebill__num' }, line.quantity + (line.source === 'TIME' ? ' h' : ''))
          : null,
        line.rate != null ? h('span', { class: 'prebill__num' }, '@ ' + money(line.rate)) : null,
        h('span', { class: 'prebill__num prebill__amount' }, money(line.amount)),
        hasWritedown
          ? h(
              'span',
              { class: 'prebill__num prebill__writedown' },
              (Number(line.writedown_amount) === 0 ? '' : '−') + money(line.writedown_amount) + ' ('+ reasonLabel(line.writedown_reason) + ')',
            )
          : null,
        hasWritedown ? h('span', { class: 'prebill__num prebill__net' }, 'Net ' + money(lineNet(line))) : null,
      ),
      line.writedown_note ? h('p', { class: 'prebill__muted' }, 'Note: ' + line.writedown_note) : null,
      flagList(line),
      finalized
        ? null
        : h(
            'div',
            { class: 'prebill__line-actions' },
            excluded
              ? null
              : h(
                  'button',
                  {
                    type: 'button',
                    class: 'button',
                    'data-focus': 'wd-open:' + id,
                    'aria-expanded': state.writedownFor === id ? 'true' : 'false',
                    onclick: () => openWritedown(line),
                  },
                  hasWritedown ? 'Change write-down' : 'Write down',
                ),
            includable
              ? h(
                  'button',
                  { type: 'button', class: 'button', 'data-focus': 'excl:' + id, onclick: () => toggleIncluded(line) },
                  excluded ? 'Include' : 'Exclude',
                )
              : h('span', { class: 'prebill__muted' }, 'No charge'),
            h(
              'button',
              {
                type: 'button',
                class: 'button',
                'data-focus': 'desc-open:' + id,
                'aria-expanded': state.editingFor === id ? 'true' : 'false',
                onclick: () => openEdit(line),
              },
              'Edit description',
            ),
          ),
      !finalized && state.writedownFor === id && !excluded ? writedownForm(line) : null,
      !finalized && state.editingFor === id ? editForm(line) : null,
    );
  }

  function reasonLabel(code) {
    const found = state.reasons.find((r) => r.code === code);
    return found ? found.label : String(code ?? '');
  }

  function lineGroup(title, lines, finalized) {
    if (lines.length === 0) return null;
    return h(
      'section',
      { class: 'prebill__section' },
      h('h3', { class: 'prebill__subhead' }, title + ' (' + lines.length + ')'),
      h('ul', { class: 'prebill__lines' }, lines.map((line) => lineItem(line, finalized))),
    );
  }

  function draw(focusKey = null, initial = false) {
    if (state.destroyed) return;
    const hadFocus = panel.contains(document.activeElement);
    const key = focusKey ?? currentFocusKey();
    const scroll = panel.scrollTop;
    const pb = state.prebill;
    const body = [];
    if (!pb) {
      body.push(
        h('p', { class: state.loadError ? 'prebill__error' : 'prebill__muted' }, state.loadError ?? 'Loading pre-bill…'),
      );
    } else {
      const finalized = pb.state === 'FINALIZED';
      const groups = groupLines(pb.lines ?? []);
      body.push(
        warnings(pb),
        totals(pb),
        actions(pb),
        payers(pb),
        lineGroup('Fees', groups.fees, finalized),
        lineGroup('Expenses', groups.expenses, finalized),
        lineGroup('Fixed fees', groups.fixed, finalized),
        groups.fees.length + groups.expenses.length + groups.fixed.length === 0
          ? h('p', { class: 'prebill__muted' }, 'This pre-bill has no lines.')
          : null,
      );
    }
    panel.replaceChildren(header(pb), h('div', { class: 'prebill__body' }, body.filter(Boolean)));
    panel.scrollTop = scroll;
    if (initial && !key) {
      if (hadFocus) panel.querySelector('[data-focus="close"]')?.focus();
      return;
    }
    restoreFocus(key, hadFocus);
  }

  draw(null, false);
  panel.focus();
  load();

  return { close, destroy, reload: load };
}
