// Trust: tabs for Balances, Approvals, Reconciliation and Settlements. Pure logic lives in
// ../trust/trust-model.js. The matter ledger, the reconciliation screen and the closing statements are
// separate modules loaded with import(), so the balances and approvals still work if one is missing.

import { formatDate, formatMoney } from '../format.js';
import { confirmDialog, ensureStylesheet, h } from '../ui.js';
import {
  REQUEST_TYPE_LABELS,
  SELF_APPROVAL_TEXT,
  TABS,
  errorText,
  filterMatters,
  isBelowMinimum,
  isSelfApproval,
  joinPresent,
  parseTrustHash,
  presentText,
  totalsOf,
  trustHash,
} from '../trust/trust-model.js';

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

function money(value) {
  try {
    return formatMoney(value);
  } catch {
    return String(value ?? '');
  }
}

function date(value) {
  if (!value) return '';
  try {
    return formatDate(String(value).slice(0, 10));
  } catch {
    return String(value);
  }
}

function disposePanel(handle) {
  if (!handle) return;
  try {
    if (typeof handle === 'function') handle();
    else if (typeof handle.unmount === 'function') handle.unmount();
  } catch (error) {
    console.error('Could not unmount the panel', error);
  }
}

const TAB_LABELS = [
  ['balances', 'Balances'],
  ['approvals', 'Approvals'],
  ['reconciliation', 'Reconciliation'],
  ['settlements', 'Settlements'],
];

// parseTrustHash and trustHash read the shared TABS list; make sure every tab here is in it, so
// '#/trust?tab=settlements' round-trips like the other tabs.
for (const [tab] of TAB_LABELS) if (!TABS.includes(tab)) TABS.push(tab);

const PANEL_MODULES = {
  reconciliation: {
    load: () => import('../trust/reconciliation-panel.js'),
    renderer: (mod) => mod?.renderReconciliationPanel ?? mod?.render,
    title: 'Reconciliation',
    loading: 'Loading reconciliation…',
  },
  settlements: {
    load: () => import('../trust/settlements-panel.js'),
    renderer: (mod) => mod?.renderSettlementsPanel,
    title: 'Settlements',
    loading: 'Loading closing statements…',
  },
};

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/trust.css');

  const initial = parseTrustHash(typeof window !== 'undefined' ? window.location.hash : '');
  const state = {
    tab: initial.tab,
    matterId: initial.matterId,
    accountId: '',
    accounts: null,
    matters: null,
    requests: null,
    busy: false,
  };
  let alive = true;
  let panelHandle = null;
  let ledgerHandle = null;
  let panelToken = 0;
  let loadNo = 0;
  const can = (permission) => (ctx.me?.permissions ?? []).includes(permission);

  function syncHash() {
    if (typeof window === 'undefined' || !window.history || !window.history.replaceState) return;
    const hash = trustHash(state);
    if (window.location.hash !== hash) window.history.replaceState(null, '', hash);
  }

  const buttons = TAB_LABELS.map(([tab, label]) =>
    h('button', { type: 'button', role: 'tab', id: 'trust-tab-' + tab, class: 'trust__tab' }, label),
  );
  const tabs = h('div', { class: 'trust__tabs', role: 'tablist', 'aria-label': 'Trust' }, buttons);
  const body = h('div', { class: 'trust__body', role: 'tabpanel' });
  const root = h('div', { class: 'trust' }, h('h1', { class: 'trust__title' }, 'Trust'), tabs, body);
  container.replaceChildren(root);

  buttons.forEach((button, i) => button.addEventListener('click', () => switchTab(TAB_LABELS[i][0])));
  tabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const index = Math.max(0, TAB_LABELS.findIndex(([tab]) => tab === state.tab));
    const step = event.key === 'ArrowRight' ? 1 : TAB_LABELS.length - 1;
    const next = (index + step) % TAB_LABELS.length;
    switchTab(TAB_LABELS[next][0]);
    buttons[next].focus();
  });

  function drawTabs() {
    TAB_LABELS.forEach(([tab], i) => {
      const selected = state.tab === tab;
      buttons[i].setAttribute('aria-selected', String(selected));
      buttons[i].tabIndex = selected ? 0 : -1;
      buttons[i].classList.toggle('trust__tab--active', selected);
      if (selected) body.setAttribute('aria-labelledby', buttons[i].id);
    });
  }

  function closePanels() {
    panelToken += 1;
    loadNo += 1;
    disposePanel(panelHandle);
    disposePanel(ledgerHandle);
    panelHandle = null;
    ledgerHandle = null;
  }

  function switchTab(tab) {
    closePanels();
    state.tab = tab;
    if (tab !== 'balances') state.matterId = null;
    syncHash();
    drawTabs();
    showTab(tab);
  }

  function showTab(tab) {
    if (tab === 'approvals') showApprovals();
    else if (PANEL_MODULES[tab]) showPanel(tab);
    else showBalances();
  }

  // ---- Reconciliation and Settlements tabs (modules loaded on demand) ----

  async function showPanel(tab) {
    const spec = PANEL_MODULES[tab];
    const panel = h('div', { class: 'trust__' + tab }, h('p', { class: 'muted' }, spec.loading));
    body.replaceChildren(panel);
    const token = ++panelToken;
    let mod;
    try {
      mod = await spec.load();
    } catch {
      mod = null;
    }
    if (!alive || token !== panelToken) return;
    const renderer = spec.renderer(mod);
    if (typeof renderer !== 'function') {
      panel.replaceChildren(
        h(
          'div',
          { class: 'card' },
          h('h2', {}, spec.title),
          h('p', {}, spec.title + ' could not be loaded'),
          h('p', { class: 'muted' }, 'Reload the page to try again.'),
        ),
      );
      return;
    }
    panel.replaceChildren();
    try {
      const handle = await renderer(panel, ctx, {});
      if (!alive || token !== panelToken) disposePanel(handle);
      else panelHandle = handle;
    } catch (error) {
      if (!alive || token !== panelToken) return;
      panel.replaceChildren(h('p', { class: 'error', role: 'alert' }, error?.message ?? String(error)));
    }
  }

  // ---- Balances tab ----

  async function loadBalances() {
    const token = ++loadNo;
    try {
      const [accounts, matters] = await Promise.all([
        ctx.api.get('/api/trust/accounts'),
        ctx.api.get('/api/trust/matters'),
      ]);
      if (!alive || token !== loadNo) return false;
      state.accounts = Array.isArray(accounts) ? accounts : [];
      state.matters = Array.isArray(matters) ? matters : [];
      return true;
    } catch (error) {
      if (!alive || token !== loadNo) return false;
      body.replaceChildren(h('p', { class: 'error', role: 'alert' }, error?.message ?? 'Could not load trust balances.'));
      return false;
    }
  }

  async function showBalances() {
    body.replaceChildren(h('p', { class: 'muted' }, 'Loading trust balances…'));
    if (!(await loadBalances())) return;
    drawBalances();
  }

  async function refreshBalances() {
    if (!(await loadBalances())) return;
    drawBalances();
  }

  let balancesMount = null;
  let ledgerSlot = null;

  function drawBalances() {
    const matters = filterMatters(state.matters, state.accountId);
    const accounts = state.accounts ?? [];

    const accountSelect = h(
      'select',
      {
        class: 'input',
        id: 'trust-account-filter',
        onchange: (event) => {
          state.accountId = event.target.value;
          drawBalances();
        },
      },
      h('option', { value: '' }, 'All accounts'),
      accounts.map((a) => h('option', { value: a.bank_account_id }, a.name + ' ····' + a.account_last4)),
    );
    accountSelect.value = state.accountId;

    const accountCards = accounts.map((a) =>
      h(
        'div',
        { class: 'card trust__account' },
        h('h2', {}, a.name),
        h('p', { class: 'muted' }, a.bank_name + ' ····' + a.account_last4 + ' · ' + a.matter_count + ' matters'),
        h(
          'dl',
          { class: 'trust__totals' },
          ...[
            ['Balance', a.balance],
            ['Cleared', a.cleared_balance],
            ['Pending', a.pending_amount],
            ['Available', a.available],
          ].flatMap(([label, value]) => [h('dt', {}, label), h('dd', { class: 'trust__num' }, money(value))]),
        ),
      ),
    );

    const totals = totalsOf(matters);
    let table;
    if (matters.length === 0) {
      table = h('p', { class: 'muted' }, 'No matters hold trust money in this account.');
    } else {
      table = h(
        'div',
        { class: 'trust__scroll' },
        h(
          'table',
          { class: 'trust__table', 'aria-label': 'Trust balances by matter' },
          h(
            'thead',
            {},
            h(
              'tr',
              {},
              ['Matter', 'Client', 'Account', 'Balance', 'Cleared', 'Pending', 'Available'].map((text, i) =>
                h('th', { scope: 'col', class: i >= 3 ? 'trust__num' : null }, text),
              ),
            ),
          ),
          h(
            'tbody',
            {},
            matters.map((m) => matterRow(m)),
          ),
          h(
            'tfoot',
            {},
            h(
              'tr',
              {},
              h('th', { scope: 'row', colspan: '3' }, 'Total of the matters shown'),
              h('td', { class: 'trust__num' }, money(totals.balance)),
              h('td', { class: 'trust__num' }, money(totals.cleared)),
              h('td', { class: 'trust__num' }, money(totals.pending)),
              h('td', { class: 'trust__num' }, money(totals.available)),
            ),
          ),
        ),
      );
    }

    ledgerSlot = h('div', { class: 'trust__ledger-slot' });
    balancesMount = h(
      'div',
      { class: 'trust__balances' },
      h('div', { class: 'trust__accounts' }, accountCards),
      h('div', { class: 'trust__filter' }, h('label', { for: 'trust-account-filter' }, 'Account'), accountSelect),
      table,
      ledgerSlot,
    );
    body.replaceChildren(balancesMount);
    if (state.matterId) openLedger(state.matterId, false);
  }

  function matterRow(m) {
    const open = () => {
      state.matterId = m.matter_id;
      syncHash();
      openLedger(m.matter_id, true);
    };
    return h(
      'tr',
      {
        class: 'trust__row' + (m.matter_id === state.matterId ? ' trust__row--selected' : ''),
        tabindex: '0',
        'aria-label': 'Open the ledger of ' + m.matter_number,
        onclick: open,
        onkeydown: (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            open();
          }
        },
      },
      h(
        'td',
        { class: 'trust__wrap' },
        h('span', { class: 'trust__mono' }, m.matter_number),
        ' ',
        m.title,
        isBelowMinimum(m) ? h('span', { class: 'pill pill--critical trust__pill' }, 'Below minimum') : null,
      ),
      h('td', { class: 'trust__wrap' }, m.client_name),
      h('td', { class: 'trust__wrap' }, m.account_name),
      h('td', { class: 'trust__num' }, money(m.balance)),
      h('td', { class: 'trust__num' }, money(m.cleared_balance)),
      h('td', { class: 'trust__num' }, money(m.pending_amount)),
      h('td', { class: 'trust__num' }, money(m.available)),
    );
  }

  async function openLedger(matterId, focus = false) {
    if (!ledgerSlot) return;
    disposePanel(ledgerHandle);
    ledgerHandle = null;
    const slot = ledgerSlot;
    const token = ++panelToken;
    slot.replaceChildren(h('p', { class: 'muted' }, 'Loading the ledger…'));
    let mod;
    try {
      mod = await import('../trust/ledger-panel.js');
    } catch {
      mod = null;
    }
    if (!alive || token !== panelToken) return;
    if (!mod || typeof mod.renderLedgerPanel !== 'function') {
      slot.replaceChildren(h('div', { class: 'card' }, h('p', {}, 'The ledger could not be loaded.')));
      return;
    }
    try {
      const handle = await mod.renderLedgerPanel(slot, ctx, {
        matterId,
        onChange: () => {
          if (alive && state.tab === 'balances') refreshBalancesKeepLedger();
        },
        onClose: () => {
          state.matterId = null;
          syncHash();
          disposePanel(ledgerHandle);
          ledgerHandle = null;
          slot.replaceChildren();
          drawBalances();
        },
      });
      if (!alive || token !== panelToken) disposePanel(handle);
      else {
        ledgerHandle = handle;
        if (focus) slot.scrollIntoView?.({ block: 'nearest' });
      }
    } catch (error) {
      if (!alive || token !== panelToken) return;
      slot.replaceChildren(h('p', { class: 'error', role: 'alert' }, error?.message ?? String(error)));
    }
  }

  // Reload the totals after a change in the ledger; drawBalances reopens the selected ledger.
  async function refreshBalancesKeepLedger() {
    await refreshBalances();
  }

  // ---- Approvals tab ----

  async function showApprovals() {
    body.replaceChildren(h('p', { class: 'muted' }, 'Loading pending requests…'));
    const token = ++loadNo;
    let list;
    try {
      list = await ctx.api.get('/api/trust/requests?status=PENDING');
    } catch (error) {
      if (!alive || token !== loadNo) return;
      body.replaceChildren(h('p', { class: 'error', role: 'alert' }, error?.message ?? 'Could not load the requests.'));
      return;
    }
    if (!alive || token !== loadNo) return;
    state.requests = Array.isArray(list) ? list : [];
    drawApprovals();
  }

  function drawApprovals() {
    const approver = can('trust_approve_disbursement');
    const list = state.requests ?? [];
    if (list.length === 0) {
      body.replaceChildren(
        h('div', { class: 'card' }, h('h2', {}, 'Approvals'), h('p', { class: 'muted' }, 'No requests are waiting for approval.')),
      );
      return;
    }
    const table = h(
      'div',
      { class: 'trust__scroll' },
      h(
        'table',
        { class: 'trust__table', 'aria-label': 'Requests waiting for approval' },
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            ['Requested', 'Matter', 'Type', 'Payee and purpose', 'Amount', 'Requested by', approver ? 'Decision' : ''].map(
              (text, i) => h('th', { scope: 'col', class: i === 4 ? 'trust__num' : null }, text),
            ),
          ),
        ),
        h(
          'tbody',
          {},
          list.map((r) => requestRow(r, approver)),
        ),
      ),
    );
    body.replaceChildren(
      h('div', { class: 'card' }, h('h2', {}, 'Waiting for approval'), h('p', { class: 'muted' }, 'Nobody approves their own request.')),
      table,
    );
  }

  function requestRow(r, approver) {
    let decision = null;
    if (approver) {
      if (isSelfApproval(r, ctx.me)) {
        decision = h('span', { class: 'muted' }, SELF_APPROVAL_TEXT);
      } else {
        decision = h(
          'div',
          { class: 'trust__actions' },
          h('button', { type: 'button', class: 'button button--primary', disabled: state.busy, onclick: () => approve(r) }, 'Approve'),
          h('button', { type: 'button', class: 'button', disabled: state.busy, onclick: () => reject(r) }, 'Reject'),
        );
      }
    }
    return h(
      'tr',
      {},
      h('td', { class: 'trust__nowrap' }, date(r.requested_at)),
      h('td', { class: 'trust__nowrap trust__mono' }, r.matter_number),
      h('td', {}, REQUEST_TYPE_LABELS[r.entry_type] ?? r.entry_type),
      h('td', { class: 'trust__wrap' }, joinPresent([r.payee, r.memo])),
      h('td', { class: 'trust__num' }, money(r.amount)),
      h('td', { class: 'trust__wrap' }, r.requested_by_name),
      h('td', {}, decision),
    );
  }

  async function decide(r, action, note) {
    state.busy = true;
    drawApprovals();
    try {
      await ctx.api.post('/api/trust/requests/' + encodeURIComponent(r.request_id) + '/' + action, note ? { note } : {});
      if (!alive) return;
      ctx.toast(action === 'approve' ? 'Request approved and posted.' : 'Request rejected.', 'success');
    } catch (error) {
      if (!alive) return;
      ctx.toast(errorText(error), 'error');
    }
    state.busy = false;
    if (alive && state.tab === 'approvals') showApprovals();
  }

  function approveText(r) {
    const by = presentText(r.requested_by_name);
    const where = joinPresent([r.matter_number, by ? 'requested by ' + by : ''], ', ');
    return joinPresent([r.memo, where ? '(' + where + ').' : '', 'This posts to the ledger.'], ' ');
  }

  async function approve(r) {
    const { confirmed } = await confirmDialog({
      title: 'Approve ' + money(r.amount) + ' to ' + (presentText(r.payee) || 'the payee') + '?',
      body: approveText(r),
      confirmLabel: 'Approve',
    });
    if (confirmed && alive) await decide(r, 'approve', '');
  }

  async function reject(r) {
    const { confirmed, reason } = await confirmDialog({
      title: 'Reject ' + money(r.amount) + ' to ' + (presentText(r.payee) || 'the payee') + '?',
      body: 'Say why. The requester sees the note.',
      confirmLabel: 'Reject',
      requireReason: true,
      minReasonLength: 1,
    });
    if (confirmed && alive) await decide(r, 'reject', reason);
  }

  cleanup = () => {
    alive = false;
    closePanels();
  };

  drawTabs();
  showTab(state.tab);
}
