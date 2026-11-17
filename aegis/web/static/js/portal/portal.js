// Client portal page (/portal/). Talks only to /portal/api; pure logic lives in portal-model.js.

import { h, toast } from '../ui.js';
import {
  CHECKOUT_UNAVAILABLE,
  DEMO_BANNER,
  INVOICE_FILTERS,
  SIGN_IN_LINK_SENT,
  TABS,
  appliedText,
  errorMessage,
  invoicePath,
  invoicePdfPath,
  invoicesPath,
  isDemo,
  isIsoDate,
  longDate,
  matterLabel,
  methodLabel,
  money,
  normalizeFilter,
  openBalanceTotal,
  openInvoices,
  parseRoute,
  paymentMethodText,
  paymentStatusText,
  periodText,
  statusKind,
  statusLabel,
  tabForRoute,
  text,
  todayIso,
  trustEntryCells,
  trustPath,
  validateEmail,
} from './portal-model.js';

const $ = (id) => document.getElementById(id);
const FIRM_KEY = 'aegis-portal-firm';
const CHECKOUT_MODULE = '/js/portal/checkout.js';

const state = {
  me: null,
  filter: 'OPEN',
  asOf: todayIso(),
  renderToken: 0,
};

// ---- API ----

class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request(path, options = {}) {
  const res = await fetch(path, { credentials: 'same-origin', ...options });
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) throw new ApiError(errorMessage(body), res.status, text(body?.code));
  return body;
}

const api = {
  get: (path) => request(path, { headers: { Accept: 'application/json' } }),
  post: (path, payload) =>
    request(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    }),
};

let checkoutModule = null;
function loadCheckoutModule() {
  if (!checkoutModule) checkoutModule = import(CHECKOUT_MODULE).catch(() => null);
  return checkoutModule;
}

// ---- Shell ----

function rememberFirm(name) {
  try {
    if (name) localStorage.setItem(FIRM_KEY, name);
  } catch {
    /* storage may be unavailable */
  }
}

function rememberedFirm() {
  try {
    return text(localStorage.getItem(FIRM_KEY));
  } catch {
    return '';
  }
}

function main() {
  return $('portal-main');
}

function show(...nodes) {
  main().replaceChildren(...nodes);
}

function showLoading() {
  show(h('p', { class: 'muted', role: 'status' }, 'Loading…'));
}

function errorBox(message) {
  return h('p', { class: 'notice notice--error', role: 'alert' }, message);
}

function setMe(me) {
  state.me = me;
  if (me) rememberFirm(text(me.firm_name));
  renderHeader();
}

function renderHeader() {
  const me = state.me;
  const header = $('portal-header');
  if (!me) {
    header.hidden = true;
    return;
  }
  $('header-firm').textContent = text(me.firm_name, 'Client portal');
  $('header-client').textContent = text(me.client_name);
  $('header-user').textContent = text(me.display_name, text(me.email));
  header.hidden = false;
  updateTabs(parseRoute(location.hash, location.pathname));
}

function updateTabs(route) {
  const nav = $('tabs');
  const active = tabForRoute(route);
  nav.replaceChildren(
    ...TABS.map((tab) =>
      h(
        'a',
        {
          class: 'tab' + (tab.key === active ? ' tab--active' : ''),
          href: tab.href,
          'aria-current': tab.key === active ? 'page' : null,
        },
        tab.label,
      ),
    ),
  );
}

function setTitle(part) {
  const firm = text(state.me?.firm_name, rememberedFirm());
  document.title = [part, firm || 'Client portal'].filter(Boolean).join(' · ');
}

function focusHeading() {
  const heading = main().querySelector('h1');
  if (heading) {
    heading.setAttribute('tabindex', '-1');
    heading.focus({ preventScroll: false });
  }
}

// ---- Signed out ----

function renderSignedOut(notice = '') {
  state.me = null;
  renderHeader();
  setTitle('Sign in');
  const firm = rememberedFirm();
  const email = h('input', {
    id: 'signin-email',
    name: 'email',
    type: 'email',
    autocomplete: 'email',
    required: true,
    'aria-describedby': 'signin-error',
  });
  const error = h('p', { class: 'error', id: 'signin-error', role: 'alert' });
  const button = h('button', { type: 'submit', class: 'primary' }, 'Send me a sign-in link');
  const confirmation = h('p', { class: 'notice notice--good', role: 'status', hidden: true });
  const form = h(
    'form',
    { class: 'card signin', novalidate: true },
    h('label', { for: 'signin-email' }, 'Your email address'),
    email,
    error,
    h('div', { class: 'buttons' }, button),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const check = validateEmail(email.value);
    error.textContent = check.error;
    if (!check.ok) {
      email.focus();
      return;
    }
    button.disabled = true;
    try {
      const body = await api.post('/portal/api/sign-in-link', { email: check.value });
      confirmation.textContent = text(body?.message, SIGN_IN_LINK_SENT);
      confirmation.hidden = false;
      form.reset();
    } catch (err) {
      error.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });
  show(
    h(
      'section',
      { class: 'signed-out' },
      firm ? h('p', { class: 'firm' }, firm) : null,
      h('h1', {}, 'Client portal sign-in'),
      notice ? errorBox(notice) : null,
      h(
        'p',
        { class: 'muted' },
        'Enter the email address your firm invited. We will email you a one-time link to sign in.',
      ),
      form,
      confirmation,
    ),
  );
}

async function useToken(kind, token) {
  showLoading();
  const path = kind === 'activate' ? '/portal/api/activate' : '/portal/api/sign-in';
  try {
    const me = await api.post(path, { token });
    setMe(me);
    history.replaceState(null, '', '/portal/#/');
    if (kind === 'activate') renderWelcome(me);
    else await renderRoute({ name: 'invoices' });
  } catch (err) {
    const intro =
      kind === 'activate' ? 'This invitation link cannot be used. ' : 'This sign-in link cannot be used. ';
    history.replaceState(null, '', '/portal/#/');
    renderSignedOut(intro + err.message);
  }
}

function renderWelcome(me) {
  setTitle('Welcome');
  updateTabs({ name: '' });
  show(
    h(
      'section',
      { class: 'card welcome' },
      h('h1', {}, 'Welcome, ' + text(me?.display_name, 'and thank you')),
      h(
        'p',
        {},
        'Your portal account for ' + text(me?.client_name, 'your organisation') + ' is ready. ' +
          'Here you can see your invoices and download them, pay open invoices online, ' +
          'look at your payments and read trust statements for your matters.',
      ),
      h('p', { class: 'muted' }, 'Next time, ask for a sign-in link on this page with your email address.'),
      h('div', { class: 'buttons' }, h('a', { class: 'button primary', href: '#/' }, 'See my invoices')),
    ),
  );
  focusHeading();
}

// ---- Invoices ----

function filterControl(onChange) {
  const group = h('div', { class: 'segmented', role: 'group', 'aria-label': 'Show invoices' });
  for (const option of INVOICE_FILTERS) {
    const pressed = option.value === state.filter;
    group.append(
      h(
        'button',
        {
          type: 'button',
          class: 'segmented__item' + (pressed ? ' segmented__item--on' : ''),
          'aria-pressed': pressed ? 'true' : 'false',
          onclick: () => onChange(option.value),
        },
        option.label,
      ),
    );
  }
  return group;
}

function statusBadge(row) {
  return h('span', { class: 'badge badge--' + statusKind(row) }, statusLabel(row));
}

function invoiceTable(rows) {
  const head = h(
    'thead',
    {},
    h(
      'tr',
      {},
      h('th', { scope: 'col' }, 'Number'),
      h('th', { scope: 'col' }, 'Date'),
      h('th', { scope: 'col' }, 'Due'),
      h('th', { scope: 'col', class: 'num' }, 'Total'),
      h('th', { scope: 'col', class: 'num' }, 'Paid'),
      h('th', { scope: 'col', class: 'num' }, 'Balance'),
      h('th', { scope: 'col' }, 'Status'),
    ),
  );
  const body = h('tbody', {});
  for (const row of rows) {
    const matter = matterLabel(row);
    const href = '#/invoices/' + encodeURIComponent(text(row.invoice_id));
    body.append(
      h(
        'tr',
        {},
        h(
          'td',
          { 'data-label': 'Number' },
          h('a', { href }, text(row.invoice_number, 'Invoice')),
          matter ? h('div', { class: 'muted small' }, matter) : null,
        ),
        h('td', { 'data-label': 'Date' }, longDate(row.invoice_date)),
        h('td', { 'data-label': 'Due' }, longDate(row.due_date)),
        h('td', { 'data-label': 'Total', class: 'num' }, money(row.total)),
        h('td', { 'data-label': 'Paid', class: 'num' }, money(row.paid)),
        h('td', { 'data-label': 'Balance', class: 'num' }, money(row.balance)),
        h('td', { 'data-label': 'Status' }, statusBadge(row)),
      ),
    );
  }
  return h(
    'div',
    { class: 'table-wrap' },
    h('table', { class: 'data stack' }, h('caption', { class: 'sr-only' }, 'Invoices'), head, body),
  );
}

async function payButton(rows, onDone) {
  const open = openInvoices(rows);
  if (open.length === 0) return null;
  const mod = await loadCheckoutModule();
  if (!mod || typeof mod.openPayDialog !== 'function') return null;
  return h(
    'button',
    {
      type: 'button',
      class: 'primary',
      onclick: () => {
        try {
          mod.openPayDialog({
            api,
            invoices: open,
            onStarted: (checkout) => {
              const id = text(checkout?.checkout_id);
              if (id) location.hash = '#/checkout/' + encodeURIComponent(id);
              else onDone();
            },
          });
        } catch (err) {
          toast(text(err?.message, 'Online payment could not be opened.'), 'error');
        }
      },
    },
    'Pay online',
  );
}

async function renderInvoices(token) {
  setTitle('Invoices');
  showLoading();
  let rows;
  try {
    rows = await api.get(invoicesPath(state.filter));
  } catch (err) {
    if (await handleAuthError(err)) return;
    if (token !== state.renderToken) return;
    show(h('h1', {}, 'Invoices'), errorBox(err.message));
    return;
  }
  if (token !== state.renderToken) return;
  rows = Array.isArray(rows) ? rows : [];
  const pay = await payButton(rows, () => renderRoute({ name: 'invoices' }));
  if (token !== state.renderToken) return;
  const openCount = openInvoices(rows).length;
  const countText = ' on ' + openCount + (openCount === 1 ? ' invoice' : ' invoices');
  const summary = h(
    'div',
    { class: 'summary' },
    h(
      'p',
      { class: 'summary__total' },
      h('span', { class: 'muted' }, 'Open balance: '),
      h('strong', {}, money(openBalanceTotal(rows), '$0.00')),
      openCount ? h('span', { class: 'muted' }, countText) : null,
    ),
    pay,
  );
  const empty = {
    OPEN: 'You have no open invoices.',
    PAID: 'You have no paid invoices yet.',
    ALL: 'You have no invoices yet.',
  }[state.filter];
  show(
    h('div', { class: 'page-head' }, h('h1', {}, 'Invoices'), filterControl((value) => {
      state.filter = normalizeFilter(value);
      state.focusFilter = true;
      renderRoute({ name: 'invoices' });
    })),
    summary,
    rows.length ? invoiceTable(rows) : h('p', { class: 'muted empty' }, empty),
  );
  if (state.focusFilter) {
    state.focusFilter = false;
    main().querySelector('.segmented__item--on')?.focus();
  }
}

async function renderInvoice(id, token) {
  setTitle('Invoice');
  showLoading();
  let detail;
  try {
    detail = await api.get(invoicePath(id));
  } catch (err) {
    if (await handleAuthError(err)) return;
    if (token !== state.renderToken) return;
    show(backLink(), h('h1', {}, 'Invoice'), errorBox(err.message));
    return;
  }
  if (token !== state.renderToken) return;
  const inv = detail?.invoice ?? {};
  const number = text(inv.invoice_number, 'Invoice');
  setTitle(number);
  const pay = await payButton([inv], () => renderRoute({ name: 'invoice', id }));
  if (token !== state.renderToken) return;
  const facts = h(
    'dl',
    { class: 'facts' },
    fact('Matter', matterLabel(inv)),
    fact('Invoice date', longDate(inv.invoice_date)),
    fact('Due date', longDate(inv.due_date)),
    fact('Status', statusBadge(inv)),
    fact('Total', money(inv.total)),
    fact('Paid', money(inv.paid)),
    fact('Balance', money(inv.balance)),
  );
  const lines = Array.isArray(detail?.lines) ? detail.lines : [];
  const lineBody = h('tbody', {});
  for (const line of lines) {
    lineBody.append(
      h(
        'tr',
        {},
        h('td', { 'data-label': 'Date' }, longDate(line.line_date)),
        h('td', { 'data-label': 'Description' }, text(line.description)),
        h('td', { 'data-label': 'Quantity', class: 'num' }, text(line.quantity)),
        h('td', { 'data-label': 'Amount', class: 'num' }, money(line.amount)),
      ),
    );
  }
  const totals = h(
    'dl',
    { class: 'facts facts--totals' },
    fact('Fees', money(detail?.fees_total)),
    fact('Expenses', money(detail?.expenses_total)),
    fact('Adjustments', money(detail?.adjustments_total)),
    fact('Total', money(inv.total)),
  );
  show(
    backLink(),
    h(
      'div',
      { class: 'page-head' },
      h('h1', {}, number),
      h(
        'div',
        { class: 'buttons buttons--inline' },
        h(
          'a',
          { class: 'button secondary', href: invoicePdfPath(inv.invoice_id || id), download: true },
          'Download PDF',
        ),
        pay,
      ),
    ),
    h('section', { class: 'card' }, facts),
    h(
      'section',
      { class: 'card' },
      h('h2', {}, 'Lines'),
      lines.length
        ? h(
            'div',
            { class: 'table-wrap' },
            h(
              'table',
              { class: 'data stack' },
              h('caption', { class: 'sr-only' }, 'Invoice lines'),
              h(
                'thead',
                {},
                h(
                  'tr',
                  {},
                  h('th', { scope: 'col' }, 'Date'),
                  h('th', { scope: 'col' }, 'Description'),
                  h('th', { scope: 'col', class: 'num' }, 'Quantity'),
                  h('th', { scope: 'col', class: 'num' }, 'Amount'),
                ),
              ),
              lineBody,
            ),
          )
        : h('p', { class: 'muted' }, 'This invoice has no lines.'),
      totals,
    ),
  );
  focusHeading();
}

function fact(label, value) {
  return h('div', { class: 'fact' }, h('dt', {}, label), h('dd', {}, value || '—'));
}

function backLink() {
  return h('p', { class: 'back' }, h('a', { href: '#/' }, '← All invoices'));
}

// ---- Payments ----

async function renderPayments(token) {
  setTitle('Payments');
  showLoading();
  let rows;
  try {
    rows = await api.get('/portal/api/payments');
  } catch (err) {
    if (await handleAuthError(err)) return;
    if (token !== state.renderToken) return;
    show(h('h1', {}, 'Payments'), errorBox(err.message));
    return;
  }
  if (token !== state.renderToken) return;
  rows = Array.isArray(rows) ? rows : [];
  if (rows.length === 0) {
    show(h('h1', {}, 'Payments'), h('p', { class: 'muted empty' }, 'No payments are on record yet.'));
    return;
  }
  const body = h('tbody', {});
  for (const p of rows) {
    const status = paymentStatusText(p);
    body.append(
      h(
        'tr',
        { class: text(p.status).toUpperCase() === 'RETURNED' ? 'row--returned' : null },
        h('td', { 'data-label': 'Date' }, longDate(p.received_on)),
        h('td', { 'data-label': 'Method' }, paymentMethodText(p) || methodLabel(p.method)),
        h('td', { 'data-label': 'Amount', class: 'num' }, money(p.amount)),
        h('td', { 'data-label': 'Invoices paid' }, appliedText(p) || '—'),
        h('td', { 'data-label': 'Status' }, status),
      ),
    );
  }
  show(
    h('h1', {}, 'Payments'),
    h(
      'div',
      { class: 'table-wrap' },
      h(
        'table',
        { class: 'data stack' },
        h('caption', { class: 'sr-only' }, 'Payments'),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            h('th', { scope: 'col' }, 'Date'),
            h('th', { scope: 'col' }, 'Method'),
            h('th', { scope: 'col', class: 'num' }, 'Amount'),
            h('th', { scope: 'col' }, 'Invoices paid'),
            h('th', { scope: 'col' }, 'Status'),
          ),
        ),
        body,
      ),
    ),
  );
}

// ---- Trust statements ----

function statementSection(st) {
  const body = h('tbody', {});
  body.append(
    h(
      'tr',
      { class: 'row--opening' },
      h('td', { 'data-label': 'Date' }, longDate(st.date_from)),
      h('td', { 'data-label': 'Description' }, 'Opening balance'),
      h('td', { 'data-label': 'Deposit', class: 'num' }, ''),
      h('td', { 'data-label': 'Withdrawal', class: 'num' }, ''),
      h('td', { 'data-label': 'Balance', class: 'num' }, money(st.opening_balance, '$0.00')),
    ),
  );
  for (const entry of Array.isArray(st.entries) ? st.entries : []) {
    const cells = trustEntryCells(entry);
    body.append(
      h(
        'tr',
        {},
        h('td', { 'data-label': 'Date' }, cells.date),
        h('td', { 'data-label': 'Description' }, cells.description),
        h('td', { 'data-label': 'Deposit', class: 'num' }, cells.deposit),
        h('td', { 'data-label': 'Withdrawal', class: 'num' }, cells.withdrawal),
        h('td', { 'data-label': 'Balance', class: 'num' }, cells.balance),
      ),
    );
  }
  body.append(
    h(
      'tr',
      { class: 'row--closing' },
      h('td', { 'data-label': 'Date' }, longDate(st.as_of)),
      h('td', { 'data-label': 'Description' }, 'Closing balance'),
      h('td', { 'data-label': 'Deposit', class: 'num' }, ''),
      h('td', { 'data-label': 'Withdrawal', class: 'num' }, ''),
      h('td', { 'data-label': 'Balance', class: 'num' }, money(st.closing_balance, '$0.00')),
    ),
  );
  return h(
    'section',
    { class: 'card statement' },
    h('h2', {}, matterLabel(st) || 'Matter'),
    h('p', { class: 'muted' }, periodText(st.date_from, st.as_of)),
    h(
      'dl',
      { class: 'facts facts--inline' },
      fact('Opening balance', money(st.opening_balance, '$0.00')),
      fact('Closing balance', money(st.closing_balance, '$0.00')),
    ),
    h(
      'div',
      { class: 'table-wrap' },
      h(
        'table',
        { class: 'data stack' },
        h('caption', { class: 'sr-only' }, 'Trust entries for ' + (matterLabel(st) || 'this matter')),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            h('th', { scope: 'col' }, 'Date'),
            h('th', { scope: 'col' }, 'Description'),
            h('th', { scope: 'col', class: 'num' }, 'Deposit'),
            h('th', { scope: 'col', class: 'num' }, 'Withdrawal'),
            h('th', { scope: 'col', class: 'num' }, 'Balance'),
          ),
        ),
        body,
      ),
    ),
  );
}

async function renderTrust(token) {
  setTitle('Trust statements');
  const input = h('input', { id: 'trust-as-of', type: 'date', value: state.asOf, max: todayIso() });
  const error = h('p', { class: 'error', id: 'trust-error', role: 'alert' });
  input.setAttribute('aria-describedby', 'trust-error');
  const results = h(
    'div',
    { class: 'statements', 'aria-live': 'polite' },
    h('p', { class: 'muted' }, 'Loading…'),
  );
  const form = h(
    'form',
    { class: 'as-of no-print' },
    h('label', { for: 'trust-as-of' }, 'As of'),
    h('div', { class: 'as-of__row' }, input, h('button', { type: 'submit', class: 'secondary' }, 'Show')),
    error,
  );
  const printButton = h(
    'button',
    { type: 'button', class: 'secondary no-print', onclick: () => window.print() },
    'Print',
  );
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!isIsoDate(input.value)) {
      error.textContent = 'Enter a date.';
      input.focus();
      return;
    }
    error.textContent = '';
    state.asOf = input.value;
    renderRoute({ name: 'trust' });
  });
  const clientLine = text(state.me?.client_name);
  show(
    h('div', { class: 'page-head' }, h('h1', {}, 'Trust statements'), printButton),
    h('p', { class: 'print-only' }, [text(state.me?.firm_name), clientLine].filter(Boolean).join(' · ')),
    form,
    results,
  );
  let data;
  try {
    data = await api.get(trustPath(state.asOf));
  } catch (err) {
    if (await handleAuthError(err)) return;
    if (token !== state.renderToken) return;
    results.replaceChildren(errorBox(err.message));
    return;
  }
  if (token !== state.renderToken) return;
  const statements = Array.isArray(data?.statements) ? data.statements : [];
  const period = periodText(data?.from, data?.as_of);
  const heading = h('p', { class: 'statements__period' }, 'Statement ' + period);
  if (statements.length === 0) {
    const none = 'No trust activity for your matters in this period.';
    results.replaceChildren(heading, h('p', { class: 'muted empty' }, none));
    return;
  }
  results.replaceChildren(heading, ...statements.map(statementSection));
}

// ---- Checkout ----

async function renderCheckoutRoute(id, token) {
  setTitle('Payment');
  showLoading();
  const mod = await loadCheckoutModule();
  if (token !== state.renderToken) return;
  if (!mod || typeof mod.renderCheckout !== 'function') {
    show(backLink(), h('h1', {}, 'Payment'), h('p', { class: 'muted' }, CHECKOUT_UNAVAILABLE));
    return;
  }
  const container = h('section', { class: 'checkout' });
  show(backLink(), container);
  try {
    await mod.renderCheckout(container, { checkoutId: id, api, me: state.me });
  } catch (err) {
    if (await handleAuthError(err)) return;
    container.replaceChildren(errorBox(text(err?.message, CHECKOUT_UNAVAILABLE)));
  }
}

// ---- Routing ----

async function handleAuthError(err) {
  if (err?.status === 401) {
    renderSignedOut('');
    return true;
  }
  if (err?.status === 403) {
    renderSignedOut(err.message);
    return true;
  }
  return false;
}

async function ensureMe() {
  if (state.me) return true;
  try {
    setMe(await api.get('/portal/api/me'));
    return true;
  } catch (err) {
    if (err.status === 401) renderSignedOut('');
    else if (err.status === 403) renderSignedOut(err.message);
    else show(h('h1', {}, 'Client portal'), errorBox(err.message));
    return false;
  }
}

async function renderRoute(route = parseRoute(location.hash, location.pathname)) {
  const token = ++state.renderToken;
  if (route.name === 'signin' || route.name === 'activate') {
    await useToken(route.name, route.token);
    return;
  }
  if (!(await ensureMe())) return;
  if (token !== state.renderToken) return;
  updateTabs(route);
  switch (route.name) {
    case 'invoices':
      await renderInvoices(token);
      break;
    case 'invoice':
      await renderInvoice(route.id, token);
      break;
    case 'payments':
      await renderPayments(token);
      break;
    case 'trust':
      await renderTrust(token);
      break;
    case 'checkout':
      await renderCheckoutRoute(route.id, token);
      break;
    default:
      setTitle('Not found');
      show(h('h1', {}, 'Page not found'), h('p', {}, h('a', { href: '#/' }, 'Go to your invoices')));
  }
}

async function signOut() {
  const button = $('sign-out');
  button.disabled = true;
  try {
    await api.post('/portal/api/sign-out');
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    button.disabled = false;
  }
  state.filter = 'OPEN';
  history.replaceState(null, '', '/portal/#/');
  renderSignedOut('');
  toast('You are signed out.', 'success');
}

async function showDemoBanner() {
  try {
    const health = await api.get('/health');
    if (isDemo(health)) {
      const banner = $('demo-banner');
      banner.textContent = DEMO_BANNER;
      banner.hidden = false;
    }
  } catch {
    /* the banner is optional */
  }
}

function init() {
  $('sign-out').addEventListener('click', signOut);
  window.addEventListener('hashchange', () => {
    renderRoute().then(() => {
      if (!main().contains(document.activeElement)) main().focus({ preventScroll: true });
    });
  });
  showDemoBanner();
  renderRoute();
}

init();
