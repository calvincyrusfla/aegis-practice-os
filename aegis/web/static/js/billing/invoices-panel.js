// Invoices panel: list with filters and paging, detail beside it, and the invoice actions.

import { h, ensureStylesheet, confirmDialog, debounce } from '../ui.js';
import { formatMoney, formatDate } from '../format.js';
import { renderInvoiceAccount } from './invoice-account.js';
import {
  PAGE_SIZE,
  SEND_CHOICES,
  buildQuery,
  statusLabel,
  canSend,
  canVoid,
  canCredit,
  creditValidation,
  remainingCredit,
  pageInfo,
  pageCount,
  EBILLING_REJECTED_LABEL,
  withEbillingFilter,
  ebillingPill,
} from './invoices-model.js';

const STATUS_OPTIONS = [
  ['', 'All statuses'],
  ['ISSUED', 'Issued'],
  ['SENT', 'Sent'],
  ['VOID', 'Void'],
];

function pillClass(invoice) {
  if (invoice.credit_of_invoice_number) return 'invoices__pill invoices__pill--credit';
  return 'invoices__pill invoices__pill--' + String(invoice.status).toLowerCase();
}

export function renderInvoicesPanel(container, ctx, { focusInvoiceId = null } = {}) {
  ensureStylesheet('/css/views/invoices.css');
  const permissions = ctx.me?.permissions ?? [];
  const state = { filters: { status: '', from: '', to: '', q: '', ebilling: '' }, page: 1, data: null, selectedId: null, detail: null };

  const listBody = h('tbody');
  const pager = h('div', { class: 'invoices__pager' });
  const detailPane = h('section', { class: 'invoices__detail', 'aria-live': 'polite' });
  const message = h('p', { class: 'invoices__message muted', role: 'status' });

  const fail = (error) => ctx.toast(error?.message ?? 'Something went wrong.', 'error');

  async function loadList() {
    try {
      state.data = await ctx.api.get('/api/billing/invoices?' + buildQuery(state.filters, state.page, PAGE_SIZE));
    } catch (error) {
      fail(error);
      return;
    }
    drawList();
  }

  async function openInvoice(id) {
    state.selectedId = id;
    drawList();
    try {
      state.detail = await ctx.api.get('/api/billing/invoices/' + encodeURIComponent(id));
    } catch (error) {
      state.detail = null;
      fail(error);
    }
    drawDetail();
  }

  async function reload(id) {
    await loadList();
    await openInvoice(id);
  }

  function drawList() {
    const rows = state.data?.invoices ?? [];
    message.textContent = rows.length === 0 ? 'No invoices match these filters.' : '';
    listBody.replaceChildren(
      ...rows.map((inv) =>
        h(
          'tr',
          {
            class: 'invoices__row' + (inv.invoice_id === state.selectedId ? ' invoices__row--selected' : ''),
            tabindex: '0',
            'data-id': inv.invoice_id,
            'aria-selected': inv.invoice_id === state.selectedId ? 'true' : 'false',
            onclick: () => openInvoice(inv.invoice_id),
            onkeydown: (event) => onRowKey(event, inv.invoice_id),
          },
          h('td', { class: 'invoices__num' }, inv.invoice_number ?? 'Draft'),
          h('td', { class: 'invoices__num' }, formatDate(inv.invoice_date)),
          h('td', { class: 'invoices__num' }, formatDate(inv.due_date)),
          h('td', null, inv.bill_to_name),
          h('td', null, inv.matter_number + ' ' + inv.matter_title),
          h('td', { class: 'invoices__num' }, inv.split_percent + '%'),
          h('td', { class: 'invoices__num invoices__money' }, formatMoney(inv.total)),
          h('td', null, h('span', { class: pillClass(inv) }, statusLabel(inv)), ebillingPillNode(inv)),
        ),
      ),
    );
    const total = state.data?.total_count ?? 0;
    const pages = pageCount(total, PAGE_SIZE);
    pager.replaceChildren(
      h('span', { class: 'invoices__info' }, pageInfo(total, state.page, PAGE_SIZE)),
      h('button', { type: 'button', class: 'button', disabled: state.page <= 1, onclick: () => goPage(state.page - 1) }, 'Previous'),
      h('button', { type: 'button', class: 'button', disabled: state.page >= pages, onclick: () => goPage(state.page + 1) }, 'Next'),
    );
  }

  function ebillingPillNode(inv) {
    const pill = ebillingPill(inv);
    return pill ? [' ', h('span', { class: pill.className }, pill.label)] : null;
  }

  function goPage(page) {
    state.page = page;
    loadList();
  }

  function onRowKey(event, id) {
    const row = event.currentTarget;
    if (event.key === 'Enter') {
      event.preventDefault();
      openInvoice(id).then(() => detailPane.querySelector('h2')?.focus());
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const sibling = event.key === 'ArrowDown' ? row.nextElementSibling : row.previousElementSibling;
      if (sibling) sibling.focus();
    }
  }

  // ---- Actions ----

  async function doSend(inv) {
    const select = h(
      'select',
      { class: 'input', id: 'invoices-send-via' },
      SEND_CHOICES.map((c) => h('option', { value: c.via }, c.label)),
    );
    const body = h('div', null, h('label', { for: 'invoices-send-via' }, 'Send ' + inv.invoice_number + ' by '), select);
    const { confirmed } = await confirmDialog({ title: 'Send invoice', body, confirmLabel: 'Send' });
    if (!confirmed) return;
    try {
      await ctx.api.post('/api/billing/invoices/' + inv.invoice_id + '/send', { via: select.value });
      ctx.toast('Invoice ' + inv.invoice_number + ' marked as sent.', 'success');
    } catch (error) {
      fail(error);
    }
    await reload(inv.invoice_id);
  }

  async function doVoid(inv) {
    const { confirmed, reason } = await confirmDialog({
      title: 'Void invoice ' + inv.invoice_number,
      body: 'Voiding cannot be undone. Give the reason.',
      confirmLabel: 'Void invoice',
      requireReason: true,
    });
    if (!confirmed) return;
    try {
      await ctx.api.post('/api/billing/invoices/' + inv.invoice_id + '/void', { reason });
      ctx.toast('Invoice ' + inv.invoice_number + ' voided.', 'success');
    } catch (error) {
      fail(error);
    }
    await reload(inv.invoice_id);
  }

  async function doCredit(inv) {
    const remaining = remainingCredit(inv);
    const creditable = (inv.lines ?? []).filter((line) => line.source !== 'CREDIT');
    const amountInput = h('input', { class: 'input invoices__amount', id: 'invoices-credit-amount', inputmode: 'decimal', placeholder: '0.00' });
    const checks = creditable.map((line) => ({
      line,
      box: h('input', { type: 'checkbox', id: 'invoices-credit-' + line.invoice_line_id }),
    }));
    const modeAmount = h('input', { type: 'radio', name: 'invoices-credit-mode', id: 'invoices-credit-mode-amount', checked: true });
    const modeLines = h('input', { type: 'radio', name: 'invoices-credit-mode', id: 'invoices-credit-mode-lines' });
    const body = h(
      'div',
      { class: 'invoices__credit' },
      h('p', null, 'You can credit up to ' + formatMoney(remaining) + '.'),
      h('div', null, modeAmount, h('label', { for: 'invoices-credit-mode-amount' }, ' Credit an amount'), ' ', amountInput),
      h('div', null, modeLines, h('label', { for: 'invoices-credit-mode-lines' }, ' Credit chosen lines')),
      h(
        'ul',
        { class: 'invoices__credit-lines' },
        checks.map(({ line, box }) =>
          h(
            'li',
            null,
            box,
            h('label', { for: box.id }, ' ' + line.line_date + ' ' + line.description + ' '),
            h('span', { class: 'invoices__num' }, formatMoney(line.amount)),
          ),
        ),
      ),
    );
    amountInput.addEventListener('focus', () => (modeAmount.checked = true));
    for (const { box } of checks) box.addEventListener('change', () => (modeLines.checked = true));

    const { confirmed, reason } = await confirmDialog({
      title: 'Credit memo for ' + inv.invoice_number,
      body,
      confirmLabel: 'Create credit memo',
      requireReason: true,
    });
    if (!confirmed) return;
    const payload = { reason };
    if (modeLines.checked) {
      payload.line_ids = checks.filter(({ box }) => box.checked).map(({ line }) => line.invoice_line_id);
      if (payload.line_ids.length === 0) {
        ctx.toast('Choose at least one line to credit.', 'error');
        return;
      }
    } else {
      const check = creditValidation(amountInput.value, remaining);
      if (!check.ok) {
        ctx.toast(check.message, 'error');
        return;
      }
      payload.amount = amountInput.value.trim().replace(/^\$/, '').replace(/,/g, '');
    }
    try {
      const memo = await ctx.api.post('/api/billing/invoices/' + inv.invoice_id + '/credit', payload);
      ctx.toast('Credit memo ' + (memo?.invoice_number ?? '') + ' created.', 'success');
    } catch (error) {
      fail(error);
    }
    await reload(inv.invoice_id);
  }

  // ---- Detail ----

  function drawDetail() {
    const inv = state.detail;
    if (!inv) {
      detailPane.replaceChildren(h('p', { class: 'muted' }, 'Select an invoice to see its lines and actions.'));
      return;
    }
    const id = encodeURIComponent(inv.invoice_id);
    const actions = [
      h('a', { class: 'button', href: '/api/billing/invoices/' + id + '/pdf', target: '_blank', rel: 'noopener' }, 'View PDF'),
      inv.ledes_format && inv.ledes_format !== 'NONE'
        ? h('a', { class: 'button', href: '/api/billing/invoices/' + id + '/ledes', download: '' }, 'Download LEDES')
        : null,
      canSend(inv, permissions) ? h('button', { type: 'button', class: 'button', onclick: () => doSend(inv) }, 'Send') : null,
      canVoid(inv, permissions) ? h('button', { type: 'button', class: 'button', onclick: () => doVoid(inv) }, 'Void') : null,
      canCredit(inv, permissions) ? h('button', { type: 'button', class: 'button', onclick: () => doCredit(inv) }, 'Credit memo') : null,
    ];
    const showAccount = (inv.status === 'ISSUED' || inv.status === 'SENT') && !inv.credit_of_invoice_number;
    const accountBox = showAccount ? h('section', { class: 'invoice-account' }) : null;
    if (accountBox) {
      renderInvoiceAccount(accountBox, ctx, inv.invoice_id, { dueDate: inv.due_date, onChanged: loadList });
    }
    const totals = [
      ['Fees', inv.fees_total],
      ['Expenses', inv.expenses_total],
      ['Adjustments', inv.adjustments_total],
      ['Total', inv.total],
    ];
    detailPane.replaceChildren(...[
      h('h2', { tabindex: '-1' },(inv.invoice_number ?? 'Draft') + ' ', h('span', { class: pillClass(inv) }, statusLabel(inv))),
      h(
        'p',
        { class: 'muted' },
        inv.bill_to_name + ' · ' + inv.matter_number + ' ' + inv.matter_title + ' · dated ' + formatDate(inv.invoice_date) + ', due ' + formatDate(inv.due_date),
      ),
      inv.credit_of_invoice_number ? h('p', null, 'Credit against ' + inv.credit_of_invoice_number) : null,
      inv.sent_at ? h('p', { class: 'muted' }, 'Sent by ' + inv.sent_via + ' on ' + formatDate(inv.sent_at)) : null,
      h('div', { class: 'invoices__actions' }, ...actions.filter(Boolean)),
      h(
        'table',
        { class: 'invoices__lines' },
        h('thead', null, h('tr', null, ['Date', 'Description', 'Qty', 'Rate', 'Amount'].map((t) => h('th', { scope: 'col' }, t)))),
        h(
          'tbody',
          null,
          (inv.lines ?? []).map((line) =>
            h(
              'tr',
              null,
              h('td', { class: 'invoices__num' }, line.line_date ? formatDate(line.line_date) : ''),
              h('td', null, (line.timekeeper_name ? line.timekeeper_name + ': ' : '') + line.description),
              h('td', { class: 'invoices__num' }, line.quantity),
              h('td', { class: 'invoices__num' }, line.rate ? formatMoney(line.rate) : ''),
              h('td', { class: 'invoices__num invoices__money' }, formatMoney(line.amount)),
            ),
          ),
        ),
      ),
      h(
        'dl',
        { class: 'invoices__totals' },
        totals.flatMap(([label, value]) => [h('dt', null, label), h('dd', { class: 'invoices__money' }, formatMoney(value))]),
      ),
      accountBox,
      (inv.credits ?? []).length > 0
        ? h(
            'div',
            null,
            h('h3', null, 'Credit memos'),
            h(
              'ul',
              { class: 'invoices__credits' },
              inv.credits.map((c) =>
                h(
                  'li',
                  null,
                  h('a', { href: '#', onclick: (event) => { event.preventDefault(); openInvoice(c.invoice_id); } }, c.invoice_number),
                  ' ',
                  formatDate(c.invoice_date),
                  ' ',
                  h('span', { class: 'invoices__money' }, formatMoney(c.total)),
                  ' ',
                  h('span', { class: pillClass(c) }, statusLabel(c)),
                ),
              ),
            ),
          )
        : null,
    ].filter(Boolean));
  }

  // ---- Filter bar ----

  const applySearch = debounce(() => {
    state.page = 1;
    loadList();
  }, 300);

  const field = (label, control) => h('label', { class: 'invoices__field' }, h('span', null, label), control);
  const statusSelect = h(
    'select',
    {
      class: 'input',
      onchange: (event) => {
        state.filters.status = event.target.value;
        state.page = 1;
        loadList();
      },
    },
    STATUS_OPTIONS.map(([value, label]) => h('option', { value }, label)),
  );
  const dateInput = (key) =>
    h('input', {
      class: 'input',
      type: 'date',
      onchange: (event) => {
        state.filters[key] = event.target.value;
        state.page = 1;
        loadList();
      },
    });
  const searchInput = h('input', {
    class: 'input',
    type: 'search',
    placeholder: 'Invoice, client or matter',
    oninput: (event) => {
      state.filters.q = event.target.value;
      applySearch();
    },
  });

  const rejectedBox = h('input', {
    type: 'checkbox',
    id: 'invoices-ebilling-rejected',
    onchange: (event) => {
      state.filters = withEbillingFilter(state.filters, event.target.checked);
      state.page = 1;
      loadList();
    },
  });

  const filterBar = h(
    'div',
    { class: 'invoices__filters', role: 'search' },
    field('Status', statusSelect),
    field('From', dateInput('from')),
    field('To', dateInput('to')),
    field('Search', searchInput),
    h('label', { class: 'invoices__field invoices__check', for: 'invoices-ebilling-rejected' }, rejectedBox, ' ' + EBILLING_REJECTED_LABEL),
  );

  const table = h(
    'table',
    { class: 'invoices__table' },
    h('caption', { class: 'invoices__caption' }, 'Invoices'),
    h(
      'thead',
      null,
      h('tr', null, ['Invoice', 'Date', 'Due', 'Client', 'Matter', 'Split', 'Total', 'Status'].map((t) => h('th', { scope: 'col' }, t))),
    ),
    listBody,
  );

  container.replaceChildren(
    h('div', { class: 'invoices' }, filterBar, h('div', { class: 'invoices__split' }, h('div', { class: 'invoices__list' }, table, message, pager), detailPane)),
  );
  drawDetail();

  loadList().then(() => {
    if (focusInvoiceId) openInvoice(focusInvoiceId);
  });
}
