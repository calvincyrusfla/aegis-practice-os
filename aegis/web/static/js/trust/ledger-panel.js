// Matter ledger panel: balance strip, entries with running balance, and the dialogs for Record deposit,
// Mark cleared, Request disbursement/refund/transfer and Reverse. Pure logic lives in ./trust-model.js.

import { h, localIsoDate } from '../ui.js';
import { formatDate, formatMoney } from '../format.js';
import {
  DEPOSIT_METHODS,
  REQUEST_TYPES,
  REQUEST_TYPE_LABELS,
  availableAmount,
  errorText,
  ledgerRow,
  requestResultText,
  validateDeposit,
  validateRequest,
} from './trust-model.js';

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

function money(value) {
  try {
    return formatMoney(value);
  } catch {
    return value === null || value === undefined ? '' : String(value);
  }
}

function date(value) {
  if (!value) return '';
  try {
    return formatDate(value);
  } catch {
    return String(value);
  }
}

/**
 * A modal form. fields: [{name, label, kind: 'input'|'select'|'textarea', type, options, value, required}].
 * validate(values) -> list of messages; submit(values) -> Promise, a thrown error is shown in the dialog.
 * Resolves true when submit succeeded, false when cancelled.
 */
function formDialog({ title, intro, fields, submitLabel, validate, submit }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const uid = 'trust-dialog-' + Math.random().toString(36).slice(2);
    const controls = new Map();
    const rows = fields.map((field) => {
      const id = uid + '-' + field.name;
      let control;
      if (field.kind === 'select') {
        control = h(
          'select',
          { class: 'input', id, name: field.name },
          field.options.map(([value, label]) => h('option', { value }, label)),
        );
        if (field.value !== undefined) control.value = field.value;
      } else if (field.kind === 'textarea') {
        control = h('textarea', { class: 'input', id, name: field.name, rows: '3' });
        control.value = field.value ?? '';
      } else {
        control = h('input', {
          class: 'input',
          id,
          name: field.name,
          type: field.type ?? 'text',
          inputmode: field.inputmode,
          autocomplete: 'off',
        });
        control.value = field.value ?? '';
      }
      if (field.required) control.setAttribute('aria-required', 'true');
      controls.set(field.name, control);
      return h('div', { class: 'trust__field' }, h('label', { for: id }, field.label), control);
    });
    const problems = h('ul', { class: 'trust__problems', role: 'alert' });
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submitButton = h('button', { type: 'submit', class: 'button button--primary' }, submitLabel);
    const form = h(
      'form',
      { class: 'trust__form', novalidate: true },
      intro ? h('p', { class: 'muted' }, intro) : null,
      rows,
      problems,
      h('div', { class: 'dialog__actions' }, cancelButton, submitButton),
    );
    const dialog = h(
      'dialog',
      { class: 'dialog trust__dialog', 'aria-labelledby': uid + '-title', 'aria-modal': 'true' },
      h('h2', { id: uid + '-title', class: 'dialog__title' }, title),
      form,
    );

    let done = false;
    let busy = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve(result);
    };
    const values = () => Object.fromEntries([...controls].map(([name, control]) => [name, control.value]));
    const show = (messages) => problems.replaceChildren(...messages.map((text) => h('li', { class: 'error' }, text)));

    cancelButton.addEventListener('click', () => finish(false));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy) return;
      const current = values();
      const messages = validate ? validate(current) : [];
      show(messages);
      if (messages.length > 0) return;
      busy = true;
      submitButton.disabled = true;
      try {
        await submit(current);
        finish(true);
      } catch (error) {
        show([errorText(error)]);
        busy = false;
        submitButton.disabled = false;
      }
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
    const firstControl = controls.values().next().value;
    (firstControl ?? cancelButton).focus();
  });
}

/**
 * Render the ledger of one matter into container.
 * options: {matterId, onChange(), onClose()}. Returns {unmount}.
 */
export async function renderLedgerPanel(container, ctx, options = {}) {
  let alive = true;
  let loadNo = 0;
  const can = (permission) => (ctx.me?.permissions ?? []).includes(permission);
  const state = { ledger: null };

  const root = h('section', { class: 'trust__ledger card', 'aria-live': 'polite' });
  container.replaceChildren(root);

  async function load() {
    const token = ++loadNo;
    root.replaceChildren(h('p', { class: 'muted' }, 'Loading the ledger…'));
    let ledger;
    try {
      ledger = await ctx.api.get('/api/trust/matters/' + encodeURIComponent(options.matterId) + '/ledger');
    } catch (error) {
      if (!alive || token !== loadNo) return;
      root.replaceChildren(
        closeButton(),
        h('p', { class: 'error', role: 'alert' }, error?.message ?? 'Could not load the ledger.'),
      );
      return;
    }
    if (!alive || token !== loadNo) return;
    state.ledger = ledger;
    draw();
  }

  function closeButton() {
    return h(
      'button',
      { type: 'button', class: 'button', onclick: () => options.onClose && options.onClose() },
      'Close ledger',
    );
  }

  async function changed() {
    await load();
    if (options.onChange) options.onChange();
  }

  function stat(label, value) {
    return h('div', { class: 'trust__stat' }, h('span', { class: 'muted' }, label), h('strong', { class: 'trust__num' }, money(value)));
  }

  function draw() {
    const ledger = state.ledger;
    const rows = (ledger.entries ?? []).map(ledgerRow);
    const byId = new Map((ledger.entries ?? []).map((e) => [e.entry_id, e]));
    const actions = [];
    if (can('trust_deposit')) {
      actions.push(h('button', { type: 'button', class: 'button button--primary', onclick: depositDialog }, 'Record deposit'));
    }
    if (can('trust_request_disbursement')) {
      actions.push(h('button', { type: 'button', class: 'button', onclick: requestDialog }, 'Request disbursement'));
    }
    actions.push(closeButton());

    const head = h(
      'div',
      { class: 'trust__ledger-head' },
      h(
        'div',
        {},
        h('h2', { id: 'trust-ledger-title' }, ledger.matter_number + ' · ' + ledger.title),
      ),
      h('div', { class: 'trust__actions' }, actions),
    );
    const stats = h(
      'div',
      { class: 'trust__stats' },
      stat('Balance', ledger.balance),
      stat('Cleared', ledger.cleared_balance),
      stat('Pending requests', ledger.pending_amount),
      stat('Available', ledger.available),
    );

    let table;
    if (rows.length === 0) {
      table = h('p', { class: 'muted' }, 'No entries yet. Record a deposit to start this ledger.');
    } else {
      table = h(
        'div',
        { class: 'trust__scroll' },
        h(
          'table',
          { class: 'trust__table', 'aria-labelledby': 'trust-ledger-title' },
          h(
            'thead',
            {},
            h(
              'tr',
              {},
              ['Date', 'Entry', 'Who / what', 'Amount', 'Balance', 'Status', ''].map((text, i) =>
                h('th', { scope: 'col', class: i === 3 || i === 4 ? 'trust__num' : null }, text),
              ),
            ),
          ),
          h(
            'tbody',
            {},
            rows.map((row, i) => ledgerTr(row, ledger.entries[i], byId)),
          ),
        ),
      );
    }
    root.replaceChildren(head, stats, table);
  }

  function statusCell(row, entry, byId) {
    const bits = [];
    if (row.state === 'uncleared') {
      bits.push(
        h(
          'span',
          { class: 'pill pill--gold' },
          row.expectedCleared ? 'Uncleared · expected ' + date(row.expectedCleared) : 'Uncleared',
        ),
      );
    } else if (row.state === 'cleared' && entry.cleared) {
      bits.push(h('span', { class: 'muted' }, 'Cleared ' + date(entry.cleared)));
    }
    if (row.reversedBy) {
      const other = byId.get(row.reversedBy);
      bits.push(h('span', { class: 'pill' }, 'Reversed' + (other ? ' on ' + date(other.transaction_date) : '')));
    }
    if (row.reverses) {
      const other = byId.get(row.reverses);
      bits.push(h('span', { class: 'pill' }, 'Reverses ' + (other ? date(other.transaction_date) + ' ' + (other.memo ?? '') : 'an earlier entry')));
    }
    return h('td', {}, bits);
  }

  function ledgerTr(row, entry, byId) {
    const buttons = [];
    if (row.canClear && can('trust_deposit')) {
      buttons.push(h('button', { type: 'button', class: 'button', onclick: () => clearDialog(entry) }, 'Mark cleared'));
    }
    if (row.canReverse && can('trust_approve_disbursement')) {
      buttons.push(h('button', { type: 'button', class: 'button', onclick: () => reverseDialog(entry) }, 'Reverse'));
    }
    const who = [entry.payor_payee, entry.memo, entry.reference ? 'Ref ' + entry.reference : null].filter(Boolean);
    return h(
      'tr',
      { class: row.state === 'reversed' ? 'trust__row--reversed' : null },
      h('td', { class: 'trust__nowrap' }, date(entry.transaction_date)),
      h('td', {}, row.label + (entry.method ? ' · ' + entry.method : '')),
      h('td', { class: 'trust__wrap' }, who.join(' — ')),
      h('td', { class: 'trust__num' }, row.sign + money(row.amount)),
      h('td', { class: 'trust__num' }, row.running === null ? '' : money(row.running)),
      statusCell(row, entry, byId),
      h('td', { class: 'trust__nowrap' }, buttons),
    );
  }

  // ---- Dialogs ----

  async function depositDialog() {
    const ledger = state.ledger;
    const ok = await formDialog({
      title: 'Record deposit',
      intro: 'A deposit can be used only once it has cleared the bank.',
      submitLabel: 'Record deposit',
      fields: [
        { name: 'amount', label: 'Amount', inputmode: 'decimal', required: true },
        { name: 'payor', label: 'Paid by', required: true },
        { name: 'method', label: 'Method', kind: 'select', options: DEPOSIT_METHODS.map((m) => [m, m]), value: 'CHECK' },
        { name: 'received_on', label: 'Received on', type: 'date', value: localIsoDate(), required: true },
        { name: 'reference', label: 'Reference (optional)' },
        { name: 'memo', label: 'Memo (optional)' },
      ],
      validate: (v) => validateDeposit({ ...v, bank_account_id: ledger.bank_account_id }),
      submit: (v) => {
        const body = {
          matter_id: ledger.matter_id,
          bank_account_id: ledger.bank_account_id,
          amount: v.amount.trim(),
          received_on: v.received_on,
          method: v.method,
          payor: v.payor.trim(),
        };
        if (v.reference.trim()) body.reference = v.reference.trim();
        if (v.memo.trim()) body.memo = v.memo.trim();
        return ctx.api.post('/api/trust/deposits', body);
      },
    });
    if (ok && alive) {
      ctx.toast('Deposit recorded.', 'success');
      await changed();
    }
  }

  async function clearDialog(entry) {
    const ok = await formDialog({
      title: 'Mark deposit cleared',
      intro:
        'Confirm the bank has released ' + money(entry.amount) + ' from ' + (entry.payor_payee ?? 'the payor') + '. It becomes available to use.',
      submitLabel: 'Mark cleared',
      fields: [],
      submit: () => ctx.api.post('/api/trust/entries/' + encodeURIComponent(entry.entry_id) + '/clear', {}),
    });
    if (ok && alive) {
      ctx.toast('Deposit marked cleared.', 'success');
      await changed();
    }
  }

  async function requestDialog() {
    const ledger = state.ledger;
    const available = availableAmount(ledger.cleared_balance, ledger.pending_amount);
    let result = null;
    const ok = await formDialog({
      title: 'Request a payment from trust',
      intro: 'Available to pay out now: ' + money(available) + '. Large requests need a second approver.',
      submitLabel: 'Send request',
      fields: [
        { name: 'entry_type', label: 'Type', kind: 'select', options: REQUEST_TYPES.map((t) => [t, REQUEST_TYPE_LABELS[t]]) },
        { name: 'amount', label: 'Amount', inputmode: 'decimal', required: true },
        { name: 'payee', label: 'Payee', required: true },
        { name: 'memo', label: 'What it is for', required: true },
        { name: 'reference', label: 'Reference (optional)' },
      ],
      validate: (v) => validateRequest(v, available),
      submit: async (v) => {
        const body = {
          matter_id: ledger.matter_id,
          bank_account_id: ledger.bank_account_id,
          entry_type: v.entry_type,
          amount: v.amount.trim(),
          payee: v.payee.trim(),
          memo: v.memo.trim(),
        };
        if (v.reference.trim()) body.reference = v.reference.trim();
        result = await ctx.api.post('/api/trust/requests', body);
      },
    });
    if (ok && alive) {
      ctx.toast(requestResultText(result), 'success');
      await changed();
    }
  }

  async function reverseDialog(entry) {
    const ok = await formDialog({
      title: 'Reverse this entry',
      intro:
        'Posts a reversal naming the original ' + (entry.memo ?? 'entry') + ' of ' + money(entry.amount) + '. The original is never edited.',
      submitLabel: 'Reverse entry',
      fields: [{ name: 'reason', label: 'Reason (at least 10 characters)', kind: 'textarea', required: true }],
      validate: (v) => (v.reason.trim().length < 10 ? ['Give a reason of at least 10 characters.'] : []),
      submit: (v) =>
        ctx.api.post('/api/trust/entries/' + encodeURIComponent(entry.entry_id) + '/reverse', { reason: v.reason.trim() }),
    });
    if (ok && alive) {
      ctx.toast('Entry reversed.', 'success');
      await changed();
    }
  }

  await load();
  return {
    unmount() {
      alive = false;
      root.remove();
    },
  };
}
