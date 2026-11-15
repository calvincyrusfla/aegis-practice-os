// Receivables panel: aging by client on the left, the selected client's open invoices and unapplied
// payments on the right, and the Record payment dialog. Pure logic lives in ./receivables-model.js.

import { h, ensureStylesheet, localIsoDate } from '../ui.js';
import { formatMoney, formatDate } from '../format.js';
import {
  AGING_BUCKETS,
  PAYMENT_METHODS,
  allocationSummary,
  bucketLabel,
  nextSort,
  oldestFirst,
  oldestOrder,
  overdueText,
  parseCents,
  paymentMessage,
  postableAllocations,
  sortAging,
  validateAllocations,
} from './receivables-model.js';
import { centsToString } from './board-model.js';

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

function money(value) {
  try {
    return formatMoney(value);
  } catch {
    return value === null || value === undefined ? '' : String(value);
  }
}

function date(value) {
  try {
    return formatDate(value);
  } catch {
    return value === null || value === undefined ? '' : String(value);
  }
}

function disputedPill(count) {
  if (!count) return null;
  return h('span', { class: 'receivables__pill receivables__pill--disputed' }, count === true ? 'Disputed' : 'Disputed ' + count);
}

/**
 * Render the Receivables tab into container. options.clientId selects a client at start;
 * options.onClientChange(clientId) is called when the user selects another one (to keep the URL in step).
 */
export function renderReceivablesPanel(container, ctx, { clientId = null, onClientChange = null } = {}) {
  ensureStylesheet('/css/views/receivables.css');
  const permissions = ctx.me?.permissions ?? [];
  const canRecord = permissions.includes('record_payments');
  const state = {
    asOf: localIsoDate(),
    aging: null,
    sort: { key: 'client', dir: 'asc' },
    clientId,
    items: null,
    unapplied: null,
    bankAccounts: null,
  };
  let alive = true;
  let loadNo = 0;
  let clientNo = 0;
  let openDialog = null;

  const fail = (error) => {
    if (alive) ctx.toast(error?.message ?? 'Something went wrong.', 'error');
  };

  const asOfInput = h('input', { type: 'date', class: 'input', id: 'receivables-as-of', required: true });
  asOfInput.value = state.asOf;
  asOfInput.addEventListener('change', () => {
    if (!asOfInput.value) return;
    state.asOf = asOfInput.value;
    loadAging();
  });

  const agingTable = h('table', { class: 'receivables__table receivables__aging' });
  const agingMessage = h('p', { class: 'receivables__message muted', role: 'status' });
  const agingPane = h(
    'section',
    { class: 'receivables__list', 'aria-labelledby': 'receivables-aging-title' },
    h(
      'div',
      { class: 'receivables__head' },
      h('h2', { id: 'receivables-aging-title' }, 'Aging by client'),
      h('label', { class: 'receivables__field', for: asOfInput.id }, 'As of', asOfInput),
    ),
    agingMessage,
    agingTable,
  );
  const clientPane = h('section', { class: 'receivables__detail', 'aria-live': 'polite' });
  const root = h('div', { class: 'receivables' }, h('div', { class: 'receivables__split' }, agingPane, clientPane));
  container.replaceChildren(root);

  // ---- Aging ----

  async function loadAging() {
    const token = ++loadNo;
    agingMessage.textContent = 'Loading aging…';
    let data;
    try {
      data = await ctx.api.get('/api/ar/aging?as_of=' + encodeURIComponent(state.asOf));
    } catch (error) {
      if (!alive || token !== loadNo) return;
      agingMessage.textContent = '';
      fail(error);
      return;
    }
    if (!alive || token !== loadNo) return;
    state.aging = data;
    drawAging();
    const title = clientPane.querySelector('#receivables-client-title');
    if (title && state.clientId) title.textContent = clientName();
  }

  function sortHeader(key, label, extraClass) {
    const active = state.sort.key === key;
    const arrow = active ? (state.sort.dir === 'asc' ? ' ▲' : ' ▼') : '';
    return h(
      'th',
      {
        scope: 'col',
        class: extraClass,
        'aria-sort': active ? (state.sort.dir === 'asc' ? 'ascending' : 'descending') : 'none',
      },
      h(
        'button',
        {
          type: 'button',
          class: 'receivables__sort',
          onclick: () => {
            state.sort = nextSort(state.sort, key);
            drawAging();
            agingTable.querySelector('[data-sort="' + key + '"]')?.focus();
          },
          'data-sort': key,
        },
        label + arrow,
      ),
    );
  }

  function drawAging() {
    const data = state.aging ?? {};
    const buckets = Array.isArray(data.buckets) && data.buckets.length ? data.buckets : AGING_BUCKETS;
    const rows = sortAging(data.rows ?? [], state.sort.key, state.sort.dir);
    agingMessage.textContent = rows.length === 0 ? 'No client owes the firm anything as of ' + date(state.asOf) + '.' : '';
    const head = h(
      'thead',
      null,
      h(
        'tr',
        null,
        sortHeader('client', 'Client', null),
        ...buckets.map((b) => h('th', { scope: 'col', class: 'receivables__money' }, bucketLabel(b))),
        sortHeader('total', 'Total', 'receivables__money'),
      ),
    );
    const bodyRows = rows.map((row) => {
      const selected = row.client_id === state.clientId;
      return h(
        'tr',
        {
          class: 'receivables__row' + (selected ? ' receivables__row--selected' : ''),
          'aria-selected': selected ? 'true' : 'false',
          onclick: (event) => {
            if (event.target.closest('button')) return;
            selectClient(row.client_id);
          },
        },
        h(
          'th',
          { scope: 'row', class: 'receivables__client' },
          h(
            'button',
            {
              type: 'button',
              class: 'receivables__link',
              'data-client': row.client_id,
              'aria-pressed': selected ? 'true' : 'false',
              onclick: () => selectClient(row.client_id),
              onkeydown: onClientKey,
            },
            row.client_name ?? '',
          ),
          ' ',
          disputedPill(Number(row.disputed_invoices ?? 0)),
        ),
        ...buckets.map((b) => h('td', { class: 'receivables__money' }, money(row.buckets?.[b] ?? '0.00'))),
        h('td', { class: 'receivables__money receivables__strong' }, money(row.total ?? '0.00')),
      );
    });
    const foot =
      rows.length > 0
        ? h(
            'tfoot',
            null,
            h(
              'tr',
              { class: 'receivables__totals' },
              h('th', { scope: 'row' }, 'Total'),
              ...buckets.map((b) => h('td', { class: 'receivables__money' }, money(data.bucket_totals?.[b] ?? '0.00'))),
              h('td', { class: 'receivables__money' }, money(data.grand_total ?? '0.00')),
            ),
          )
        : null;
    agingTable.replaceChildren(
      ...[
        h('caption', { class: 'receivables__caption' }, 'Open balances by client and age as of ' + date(state.asOf)),
        head,
        h('tbody', null, ...bodyRows),
        foot,
      ].filter(Boolean),
    );
  }

  function onClientKey(event) {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    const buttons = [...agingTable.querySelectorAll('button[data-client]')];
    const index = buttons.indexOf(event.currentTarget);
    const next = buttons[index + (event.key === 'ArrowDown' ? 1 : -1)];
    if (next) next.focus();
  }

  // ---- Selected client ----

  function selectClient(id) {
    if (!id) return;
    state.clientId = id;
    if (typeof onClientChange === 'function') onClientChange(id);
    drawAging();
    agingTable.querySelector('button[data-client="' + CSS.escape(id) + '"]')?.focus();
    loadClient();
  }

  function clientName() {
    const row = (state.aging?.rows ?? []).find((r) => r.client_id === state.clientId);
    return row?.client_name ?? state.unapplied?.[0]?.client_name ?? 'Client';
  }

  async function loadClient() {
    if (!state.clientId) {
      drawClient();
      return;
    }
    const token = ++clientNo;
    const id = state.clientId;
    clientPane.replaceChildren(h('p', { class: 'muted' }, 'Loading the client’s invoices…'));
    const query = '?client_id=' + encodeURIComponent(id);
    let items;
    let unapplied;
    try {
      [items, unapplied] = await Promise.all([
        ctx.api.get('/api/ar/open-items' + query),
        ctx.api.get('/api/ar/payments/unapplied' + query),
      ]);
    } catch (error) {
      if (!alive || token !== clientNo) return;
      state.items = null;
      state.unapplied = null;
      clientPane.replaceChildren(h('p', { class: 'error', role: 'alert' }, error?.message ?? 'Could not load the client.'));
      return;
    }
    if (!alive || token !== clientNo) return;
    state.items = Array.isArray(items) ? items : [];
    state.unapplied = Array.isArray(unapplied) ? unapplied : [];
    drawClient();
  }

  function drawClient() {
    if (!state.clientId) {
      clientPane.replaceChildren(
        h('h2', null, 'Client'),
        h('p', { class: 'muted' }, 'Select a client in the aging table to see its open invoices and payments.'),
      );
      return;
    }
    const items = oldestOrder(state.items ?? []);
    const unapplied = state.unapplied ?? [];
    const title = h('h2', { tabindex: '-1', id: 'receivables-client-title' }, clientName());
    const actions = canRecord
      ? h(
          'div',
          { class: 'receivables__actions' },
          h('button', { type: 'button', class: 'button button--primary', onclick: () => recordPayment() }, 'Record payment'),
        )
      : null;

    const invoiceTable =
      items.length === 0
        ? h('p', { class: 'muted' }, 'No open invoices.')
        : h(
            'table',
            { class: 'receivables__table receivables__items' },
            h('caption', { class: 'receivables__caption' }, 'Open invoices of ' + clientName()),
            h(
              'thead',
              null,
              h(
                'tr',
                null,
                h('th', { scope: 'col' }, 'Invoice'),
                h('th', { scope: 'col' }, 'Date'),
                h('th', { scope: 'col' }, 'Matter'),
                h('th', { scope: 'col', class: 'receivables__money' }, 'Total'),
                h('th', { scope: 'col', class: 'receivables__money' }, 'Balance'),
                h('th', { scope: 'col' }, 'Bucket'),
                h('th', { scope: 'col', class: 'receivables__money' }, 'Days overdue'),
                h('th', { scope: 'col' }, h('span', { class: 'receivables__caption' }, 'Disputed')),
              ),
            ),
            h(
              'tbody',
              null,
              ...items.map((item) =>
                h(
                  'tr',
                  null,
                  h('td', { class: 'receivables__num' }, item.invoice_number ?? ''),
                  h('td', { class: 'receivables__num' }, date(item.invoice_date)),
                  h('td', { class: 'receivables__matter' }, item.matter_number ?? ''),
                  h('td', { class: 'receivables__money' }, money(item.total)),
                  h('td', { class: 'receivables__money receivables__strong' }, money(item.balance)),
                  h('td', { class: 'receivables__num' }, bucketLabel(item.bucket)),
                  h('td', { class: 'receivables__money' }, overdueText(item.days_overdue)),
                  h('td', null, item.disputed ? disputedPill(true) : null),
                ),
              ),
            ),
          );

    const paymentList =
      unapplied.length === 0
        ? h('p', { class: 'muted' }, 'No unapplied payments.')
        : h(
            'table',
            { class: 'receivables__table receivables__payments' },
            h('caption', { class: 'receivables__caption' }, 'Unapplied payments of ' + clientName()),
            h(
              'thead',
              null,
              h(
                'tr',
                null,
                h('th', { scope: 'col' }, 'Received'),
                h('th', { scope: 'col', class: 'receivables__money' }, 'Amount'),
                h('th', { scope: 'col', class: 'receivables__money' }, 'Unapplied'),
                canRecord ? h('th', { scope: 'col' }, h('span', { class: 'receivables__caption' }, 'Actions')) : null,
              ),
            ),
            h(
              'tbody',
              null,
              ...unapplied.map((payment) =>
                h(
                  'tr',
                  null,
                  h('td', { class: 'receivables__num' }, date(payment.received_on)),
                  h('td', { class: 'receivables__money' }, money(payment.amount)),
                  h('td', { class: 'receivables__money receivables__strong' }, money(payment.unapplied)),
                  canRecord
                    ? h(
                        'td',
                        null,
                        h(
                          'button',
                          {
                            type: 'button',
                            class: 'button receivables__small',
                            disabled: items.length === 0,
                            'aria-label': 'Apply the payment of ' + date(payment.received_on) + ' oldest invoice first',
                            onclick: (event) => applyPayment(payment, event.currentTarget),
                          },
                          'Apply',
                        ),
                      )
                    : null,
                ),
              ),
            ),
          );

    clientPane.replaceChildren(
      ...[
        title,
        actions,
        h('h3', null, 'Open invoices'),
        invoiceTable,
        h('h3', null, 'Unapplied payments'),
        paymentList,
      ].filter(Boolean),
    );
  }

  async function refreshAll() {
    await Promise.all([loadAging(), loadClient()]);
  }

  async function applyPayment(payment, button) {
    if (button) button.disabled = true;
    try {
      const result = await ctx.api.post('/api/ar/payments/' + encodeURIComponent(payment.payment_id) + '/apply', {
        applied_on: localIsoDate(),
      });
      if (!alive) return;
      ctx.toast(paymentMessage(result).replace('Payment recorded', 'Payment applied'), 'success');
    } catch (error) {
      fail(error);
    }
    if (alive) await refreshAll();
  }

  // ---- Record payment dialog ----

  async function bankAccounts() {
    if (state.bankAccounts) return state.bankAccounts;
    const accounts = await ctx.api.get('/api/ar/bank-accounts');
    state.bankAccounts = Array.isArray(accounts) ? accounts : [];
    return state.bankAccounts;
  }

  async function recordPayment() {
    if (!canRecord || !state.clientId || openDialog) return;
    let accounts;
    try {
      accounts = await bankAccounts();
    } catch (error) {
      fail(error);
      return;
    }
    if (!alive) return;
    showPaymentDialog(accounts);
  }

  function showPaymentDialog(accounts) {
    const id = state.clientId;
    const name = clientName();
    const items = oldestOrder(state.items ?? []);
    const previous = document.activeElement;
    const titleId = 'receivables-pay-title';
    let edited = false;
    let busy = false;

    const field = (inputId, label, input) =>
      h('div', { class: 'receivables__field' }, h('label', { for: inputId }, label), input);

    const payer = h('input', { type: 'text', class: 'input', id: 'receivables-pay-payer', readonly: true, value: name });
    const receivedOn = h('input', { type: 'date', class: 'input', id: 'receivables-pay-date', required: true });
    receivedOn.value = localIsoDate();
    const method = h(
      'select',
      { class: 'input', id: 'receivables-pay-method' },
      PAYMENT_METHODS.map((m) => h('option', { value: m.value }, m.label)),
    );
    const amount = h('input', {
      type: 'text',
      inputmode: 'decimal',
      class: 'input receivables__amount',
      id: 'receivables-pay-amount',
      required: true,
      autocomplete: 'off',
      placeholder: '0.00',
    });
    const account = h(
      'select',
      { class: 'input', id: 'receivables-pay-account', required: true },
      accounts.map((a) => h('option', { value: a.bank_account_id }, a.name ?? '')),
    );
    const reference = h('input', { type: 'text', class: 'input', id: 'receivables-pay-reference', autocomplete: 'off' });
    const memo = h('input', { type: 'text', class: 'input', id: 'receivables-pay-memo', autocomplete: 'off' });

    const inputs = new Map();
    const allocationRows = items.map((item) => {
      const input = h('input', {
        type: 'text',
        inputmode: 'decimal',
        class: 'input receivables__amount',
        id: 'receivables-alloc-' + item.invoice_id,
        autocomplete: 'off',
        value: '0.00',
        'aria-label': 'Amount for invoice ' + (item.invoice_number ?? ''),
      });
      input.addEventListener('input', () => {
        edited = true;
        refresh();
      });
      inputs.set(item.invoice_id, input);
      return h(
        'tr',
        null,
        h('td', { class: 'receivables__num' }, item.invoice_number ?? ''),
        h('td', { class: 'receivables__num' }, date(item.invoice_date)),
        h('td', { class: 'receivables__money' }, money(item.balance)),
        h('td', { class: 'receivables__money' }, input),
      );
    });

    const oldestButton = h('button', { type: 'button', class: 'button receivables__small' }, 'Oldest first');
    const appliedOut = h('output', { class: 'receivables__money', id: 'receivables-pay-applied' }, money('0.00'));
    const unappliedOut = h('output', { class: 'receivables__money', id: 'receivables-pay-unapplied' }, money('0.00'));
    const problems = h('ul', { class: 'receivables__problems', role: 'alert' });
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submitButton = h('button', { type: 'submit', class: 'button button--primary' }, 'Record payment');

    const allocationBlock =
      items.length === 0
        ? h('p', { class: 'muted' }, 'This client has no open invoices; the whole payment stays unapplied.')
        : h(
            'div',
            { class: 'receivables__alloc' },
            h(
              'div',
              { class: 'receivables__alloc-head' },
              h('h3', null, 'Apply to invoices'),
              oldestButton,
            ),
            h(
              'table',
              { class: 'receivables__table' },
              h('caption', { class: 'receivables__caption' }, 'Amount applied to each open invoice'),
              h(
                'thead',
                null,
                h(
                  'tr',
                  null,
                  h('th', { scope: 'col' }, 'Invoice'),
                  h('th', { scope: 'col' }, 'Date'),
                  h('th', { scope: 'col', class: 'receivables__money' }, 'Balance'),
                  h('th', { scope: 'col', class: 'receivables__money' }, 'Apply'),
                ),
              ),
              h('tbody', null, ...allocationRows),
            ),
          );

    const form = h(
      'form',
      { class: 'receivables__form', novalidate: true },
      h(
        'div',
        { class: 'receivables__grid' },
        field(payer.id, 'Payer', payer),
        field(receivedOn.id, 'Received on', receivedOn),
        field(method.id, 'Method', method),
        field(amount.id, 'Amount', amount),
        field(account.id, 'Deposit account', account),
        field(reference.id, 'Reference', reference),
        field(memo.id, 'Memo', memo),
      ),
      allocationBlock,
      h(
        'dl',
        { class: 'receivables__summary' },
        h('dt', null, 'Applied'),
        h('dd', null, appliedOut),
        h('dt', null, 'Unapplied'),
        h('dd', null, unappliedOut),
      ),
      problems,
      h('div', { class: 'dialog__actions' }, cancelButton, submitButton),
    );

    const dialog = h(
      'dialog',
      { class: 'dialog receivables__dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, 'Record payment from ' + name),
      form,
    );

    function currentAllocations() {
      return items.map((item) => ({ invoice_id: item.invoice_id, amount: inputs.get(item.invoice_id).value }));
    }

    function fillOldestFirst() {
      const { allocations } = oldestFirst(amount.value, items);
      const byId = new Map(allocations.map((a) => [a.invoice_id, a.amount]));
      for (const item of items) inputs.get(item.invoice_id).value = byId.get(item.invoice_id) ?? '0.00';
      refresh();
    }

    function showProblems(messages) {
      problems.replaceChildren(...messages.map((text) => h('li', { class: 'error' }, text)));
    }

    function refresh() {
      const allocations = currentAllocations();
      const summary = allocationSummary(amount.value, allocations);
      appliedOut.textContent = money(summary.applied);
      unappliedOut.textContent = money(summary.unapplied);
      const messages = amount.value.trim() === '' ? [] : validateAllocations(amount.value, allocations, items);
      showProblems(messages);
      submitButton.disabled = busy;
      return messages;
    }

    let closed = false;
    function close() {
      if (closed) return;
      closed = true;
      openDialog = null;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && previous.isConnected && typeof previous.focus === 'function') previous.focus();
      else clientPane.querySelector('h2')?.focus();
    }

    amount.addEventListener('input', () => {
      if (!edited) fillOldestFirst();
      else refresh();
    });
    oldestButton.addEventListener('click', () => {
      edited = false;
      fillOldestFirst();
    });
    cancelButton.addEventListener('click', close);
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      close();
    });
    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => !node.disabled);
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy) return;
      const messages = validateAllocations(amount.value, currentAllocations(), items);
      if (!receivedOn.value) messages.unshift('Enter the date the payment was received.');
      if (!account.value) messages.unshift('Choose the deposit account.');
      showProblems(messages);
      if (messages.length > 0) return;
      const cents = parseCents(amount.value);
      const payload = {
        client_id: id,
        received_on: receivedOn.value,
        method: method.value,
        amount: centsToString(cents),
        bank_account_id: account.value,
        reference: reference.value.trim() || null,
        memo: memo.value.trim() || null,
        allocations: postableAllocations(currentAllocations()),
        auto_apply: false,
      };
      busy = true;
      submitButton.disabled = true;
      let result;
      try {
        result = await ctx.api.post('/api/ar/payments', payload);
      } catch (error) {
        busy = false;
        submitButton.disabled = false;
        if (!closed) showProblems([error?.message ?? 'The payment could not be recorded.']);
        return;
      }
      close();
      if (!alive) return;
      ctx.toast(paymentMessage(result), 'success');
      await refreshAll();
    });

    openDialog = { close };
    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    refresh();
    amount.focus();
  }

  // ---- Start ----

  drawAging();
  drawClient();
  loadAging();
  if (state.clientId) loadClient();

  return {
    unmount() {
      alive = false;
      if (openDialog) openDialog.close();
    },
  };
}
