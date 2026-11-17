// Pay-online dialog and the simulated checkout page for the client portal.
import { h, toast, ensureStylesheet, confirmDialog } from '../ui.js';
import {
  DEFAULT_FAIL_REASON,
  DEFAULT_RETURN_REASON,
  DEMO_NOTE,
  FEE_NOTE,
  METHODS,
  centsToString,
  feeCents,
  longDate,
  methodLabel,
  moneyFromCents,
  presenterActions,
  statusLabel,
  text,
  toCents,
  validateAllocations,
} from './checkout-model.js';

// Same path style as /css/portal.css in portal/index.html; ensureStylesheet adds the <link> once.
const CSS = '/css/checkout.css';
const FOCUSABLE = 'button, input, select, textarea, [href], [tabindex]:not([tabindex="-1"])';

function message(error) {
  return text(error && error.message, 'Something went wrong. Please try again.');
}

/** Open the pay dialog for the open invoices (InvoiceRow list). */
export function openPayDialog({ api, invoices, onStarted }) {
  ensureStylesheet(CSS);
  const previous = document.activeElement;
  const uid = 'pay-' + Math.random().toString(36).slice(2);
  const open = (invoices ?? []).filter((inv) => toCents(inv.balance) > 0);
  let method = 'CARD';
  let busy = false;

  const errorBox = h('p', { class: 'checkout__error', role: 'alert' });
  const totalOut = h('strong', { class: 'checkout__total' });
  const feeOut = h('span', { class: 'checkout__fee' });
  const payButton = h('button', { type: 'submit', class: 'button button--primary primary' }, 'Pay');

  const rows = open.map((inv, i) => {
    const check = h('input', {
      type: 'checkbox',
      id: `${uid}-c${i}`,
      checked: true,
      'aria-label': ('Pay invoice ' + text(inv.invoice_number)).trim(),
    });
    const amount = h('input', {
      type: 'text',
      inputmode: 'decimal',
      class: 'input checkout__amount',
      id: `${uid}-a${i}`,
      value: text(inv.balance),
      'aria-label': 'Amount to pay on ' + text(inv.invoice_number, 'invoice'),
    });
    return { inv, check, amount };
  });

  const state = () =>
    rows.map((r) => ({
      invoice_id: r.inv.invoice_id,
      invoice_number: r.inv.invoice_number,
      balance: r.inv.balance,
      selected: r.check.checked,
      amount: r.amount.value,
    }));

  function refresh() {
    const result = validateAllocations(state());
    errorBox.textContent = '';
    payButton.disabled = busy || !result.ok;
    for (const r of rows) r.amount.disabled = !r.check.checked;
    if (result.ok) {
      const f = feeCents(method, result.totalCents);
      totalOut.textContent = moneyFromCents(result.totalCents);
      feeOut.textContent = 'Processing fee ' + moneyFromCents(f) + '. ' + FEE_NOTE;
    } else {
      totalOut.textContent = '$0.00';
      feeOut.textContent = FEE_NOTE;
      errorBox.textContent = rows.some((r) => r.check.checked) ? result.error : '';
    }
    return result;
  }

  const titleId = uid + '-title';
  const methodGroup = h(
    'fieldset',
    { class: 'checkout__methods' },
    h('legend', {}, 'Payment method'),
    METHODS.map((m) =>
      h(
        'label',
        { class: 'checkout__method' },
        h('input', {
          type: 'radio',
          name: uid + '-method',
          value: m.value,
          checked: m.value === method,
          onchange: () => {
            method = m.value;
            refresh();
          },
        }),
        ' ' + m.label,
      ),
    ),
  );

  const cancel = h('button', { type: 'button', class: 'button secondary' }, 'Cancel');
  const form = h(
    'form',
    { class: 'checkout__form', novalidate: true },
    h(
      'table',
      { class: 'checkout__table checkout__table--pay' },
      h('caption', { class: 'checkout__sr' }, 'Open invoices'),
      h(
        'thead',
        {},
        h(
          'tr',
          {},
          h('th', { scope: 'col' }, h('span', { class: 'checkout__sr' }, 'Pay')),
          h('th', { scope: 'col' }, 'Invoice'),
          h('th', { scope: 'col' }, 'Due'),
          h('th', { scope: 'col', class: 'checkout__num' }, 'Balance'),
          h('th', { scope: 'col', class: 'checkout__num' }, 'Amount'),
        ),
      ),
      h(
        'tbody',
        {},
        rows.map((r, i) =>
          h(
            'tr',
            {},
            h(
              'td',
              { class: 'checkout__paycell' },
              h(
                'span',
                { class: 'checkout__payline' },
                r.check,
                h('label', { for: `${uid}-c${i}`, 'aria-hidden': 'true' }, 'Pay'),
              ),
            ),
            h('td', { class: 'checkout__invoice' }, text(r.inv.invoice_number, 'Invoice')),
            h('td', { class: 'checkout__due', 'data-label': 'Due' }, longDate(r.inv.due_date)),
            h(
              'td',
              { class: 'checkout__num checkout__balance', 'data-label': 'Balance' },
              moneyFromCents(toCents(r.inv.balance) ?? 0),
            ),
            h('td', { class: 'checkout__num checkout__amountcell' }, r.amount),
          ),
        ),
      ),
    ),
    open.length === 0 ? h('p', { class: 'muted' }, 'There are no open invoices to pay.') : null,
    methodGroup,
    h('p', { class: 'checkout__sum' }, 'Total ', totalOut),
    h('p', { class: 'muted' }, feeOut),
    errorBox,
    h('div', { class: 'dialog__actions' }, cancel, payButton),
  );

  const dialog = h(
    'dialog',
    { class: 'dialog checkout__dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
    h('h2', { id: titleId, class: 'dialog__title' }, 'Pay online'),
    form,
  );

  const close = () => {
    if (dialog.open) dialog.close();
    dialog.remove();
    if (previous && typeof previous.focus === 'function') previous.focus();
  };

  for (const r of rows) {
    r.check.addEventListener('change', refresh);
    r.amount.addEventListener('input', refresh);
  }
  cancel.addEventListener('click', close);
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
    const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((n) => !n.disabled);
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

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const result = refresh();
    if (!result.ok || busy) return;
    busy = true;
    payButton.disabled = true;
    try {
      const started = await api.post('/portal/api/checkout', { method, allocations: result.allocations });
      close();
      if (onStarted) onStarted(started);
    } catch (error) {
      busy = false;
      refresh();
      errorBox.textContent = message(error);
    }
  });

  document.body.append(dialog);
  if (typeof dialog.showModal === 'function') dialog.showModal();
  else dialog.setAttribute('open', '');
  refresh();
  (rows[0] ? rows[0].amount : cancel).focus();
  return dialog;
}

async function staffCall(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin',
      headers:
        body === undefined
          ? { Accept: 'application/json' }
          : { Accept: 'application/json', 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    return { ok: false, status: 0, message: 'Aegis could not reach its server.' };
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  return {
    ok: response.ok,
    status: response.status,
    data,
    message: text(data && data.message, 'The server answered with an error (' + response.status + ').'),
  };
}

/** Do the demo edition and a staff session both apply in this browser? */
async function presenterAvailable() {
  const health = await staffCall('/health');
  if (!health.ok || !health.data || health.data.edition !== 'demo') return false;
  const me = await staffCall('/api/me');
  return me.ok;
}

/** Render the simulated checkout page into container. */
export function renderCheckout(container, { checkoutId, api, me }) {
  ensureStylesheet(CSS);
  const root = h('section', { class: 'checkout card', 'aria-labelledby': 'checkout-title' });
  container.replaceChildren(root);
  let timer = null;
  let presenter = false;
  let current = null;

  const stop = () => {
    if (timer) clearInterval(timer);
    timer = null;
  };

  async function load(quiet) {
    if (!root.isConnected) return stop();
    try {
      current = await api.get('/portal/api/checkout/' + checkoutId);
    } catch (error) {
      if (!quiet) root.replaceChildren(h('p', { class: 'checkout__error', role: 'alert' }, message(error)));
      return;
    }
    draw();
    const pending = text(current.status).toUpperCase() === 'PENDING';
    if (pending && !timer) timer = setInterval(() => load(true), 5000);
    if (!pending) stop();
  }

  async function act(kind) {
    const can = presenterActions(current.status);
    if (!can[kind]) return;
    let body;
    if (kind !== 'settle') {
      const fallback = kind === 'fail' ? DEFAULT_FAIL_REASON : DEFAULT_RETURN_REASON;
      const title = kind === 'fail' ? 'Fail this payment' : 'Return this payment';
      const reason = await askReason(title, fallback);
      if (reason === null) return;
      body = { reason };
    }
    const result = await staffCall(`/api/checkouts/${checkoutId}/${kind}`, body ?? {});
    if (!result.ok) toast(result.message, 'error');
    await load(false);
  }

  function draw() {
    const c = current;
    const status = text(c.status).toUpperCase();
    const who = me && text(me.display_name) ? ' for ' + text(me.display_name) : '';
    const buttons = presenter
      ? Object.entries(presenterActions(status))
          .filter(([, on]) => on)
          .map(([kind]) =>
            h('button', { type: 'button', class: 'button secondary', onclick: () => act(kind) },
              kind === 'settle' ? 'Settle' : kind === 'fail' ? 'Fail' : 'Return'),
          )
      : [];
    root.replaceChildren(
      h('h1', { id: 'checkout-title' }, 'Online payment' + who),
      h('p', { class: 'checkout__statusline', role: 'status' },
        h('span', { class: 'checkout__status checkout__status--' + (status.toLowerCase() || 'unknown') },
          statusLabel(status, c.failure_reason))),
      h('dl', { class: 'checkout__facts' },
        h('dt', {}, 'Amount'), h('dd', {}, moneyFromCents(toCents(c.amount) ?? 0)),
        h('dt', {}, 'Method'), h('dd', {}, methodLabel(c.method)),
        h('dt', {}, 'Started'), h('dd', {}, longDate(c.started_at) || '—'),
      ),
      h('table', { class: 'checkout__table checkout__table--paid' },
        h('caption', {}, 'Invoices paid'),
        h(
          'thead',
          {},
          h('tr', {}, h('th', { scope: 'col' }, 'Invoice'),
            h('th', { scope: 'col', class: 'checkout__num' }, 'Amount')),
        ),
        h('tbody', {}, (c.invoices ?? []).map((line) =>
          h('tr', {}, h('td', {}, text(line.invoice_number, 'Invoice')),
            h('td', { class: 'checkout__num' }, moneyFromCents(toCents(line.amount) ?? 0)))),
        ),
      ),
      h('p', { class: 'muted' }, FEE_NOTE),
      presenter
        ? h('div', { class: 'checkout__presenter' },
            h('p', { class: 'muted' }, DEMO_NOTE),
            buttons.length ? h('div', { class: 'checkout__actions' }, buttons) : null)
        : null,
      h('p', {}, h('a', { href: '#/' }, 'Back to my invoices')),
    );
  }

  presenterAvailable().then((yes) => {
    presenter = yes;
    if (current) draw();
  });
  load(false);
  return stop;
}

async function askReason(title, fallback) {
  const input = h('input', { type: 'text', class: 'input', value: fallback, 'aria-label': 'Reason' });
  const { confirmed } = await confirmDialog({
    title,
    body: h('div', {}, h('p', {}, 'Reason shown with the payment:'), input),
    confirmLabel: title.split(' ')[0],
  });
  if (!confirmed) return null;
  return text(input.value, fallback);
}

export { centsToString };
