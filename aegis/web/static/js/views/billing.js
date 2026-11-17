// Billing: tabs for Bill runs and Invoices, the bill run board, opening and finalizing runs.
// Pure logic lives in ../billing/board-model.js. The pre-bill review panel and the invoices panel are
// separate modules loaded with import() so the board still works if one of them is missing.

import { formatDate, formatHours, formatMoney } from '../format.js';
import { confirmDialog, ensureStylesheet, firmToday, h } from '../ui.js';
import {
  BOARD_STATES,
  STATE_LABELS,
  STATE_SHORT,
  billingHash,
  cardChips,
  columns,
  defaultCutOff,
  moves,
  parseBillingHash,
  readyPrebills,
  readyTotal,
  unreleasedTimekeepers,
} from '../billing/board-model.js';

const BASE = '/api/billing';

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
  try {
    return formatDate(value);
  } catch {
    return String(value ?? '');
  }
}

function statusPill(status) {
  const tone = status === 'OPEN' ? ' pill--gold' : status === 'CLOSED' ? ' pill--good' : '';
  const label = { OPEN: 'Open', FINALIZING: 'Finalizing', CLOSED: 'Closed' }[status] ?? String(status);
  return h('span', { class: 'pill' + tone }, label);
}

/** Call the panel's own unmount if it returned one. */
function disposePanel(handle) {
  if (!handle) return;
  try {
    if (typeof handle === 'function') handle();
    else if (typeof handle.unmount === 'function') handle.unmount();
  } catch (error) {
    console.error('Could not unmount the panel', error);
  }
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/billing.css');

  const initial = parseBillingHash(typeof window !== 'undefined' ? window.location.hash : '');
  const state = {
    tab: initial.tab,
    runId: initial.runId,
    prebillId: initial.prebillId,
    invoiceId: initial.invoiceId,
    clientId: initial.clientId,
    runs: null,
    run: null,
    busy: false,
    unreleasedOpen: false,
  };
  let alive = true;
  let panelHandle = null;
  let panelToken = 0;

  const fail = (error) => ctx.toast(error && error.message ? error.message : String(error), 'error');

  // Keep the view's place in the hash without a hashchange (which would re-route and re-render).
  function syncHash() {
    if (typeof window === 'undefined' || !window.history || !window.history.replaceState) return;
    const hash = billingHash(state);
    if (window.location.hash !== hash) window.history.replaceState(null, '', hash);
  }

  const tabRuns = h('button', { type: 'button', role: 'tab', id: 'billing-tab-runs', class: 'billing__tab' }, 'Bill runs');
  const tabInvoices = h(
    'button',
    { type: 'button', role: 'tab', id: 'billing-tab-invoices', class: 'billing__tab' },
    'Invoices',
  );
  const tabReceivables = h(
    'button',
    { type: 'button', role: 'tab', id: 'billing-tab-receivables', class: 'billing__tab' },
    'Receivables',
  );
  const TAB_BUTTONS = [
    ['runs', tabRuns],
    ['invoices', tabInvoices],
    ['receivables', tabReceivables],
  ];
  const tabs = h(
    'div',
    { class: 'billing__tabs', role: 'tablist', 'aria-label': 'Billing' },
    tabRuns,
    tabInvoices,
    tabReceivables,
  );
  const body = h('div', { class: 'billing__body', role: 'tabpanel' });
  const root = h('div', { class: 'billing' }, h('h1', { class: 'billing__title' }, 'Billing'), tabs, body);
  container.replaceChildren(root);

  tabRuns.addEventListener('click', () => switchTab('runs'));
  tabInvoices.addEventListener('click', () => switchTab('invoices'));
  tabReceivables.addEventListener('click', () => switchTab('receivables'));
  tabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const index = Math.max(0, TAB_BUTTONS.findIndex(([tab]) => tab === state.tab));
    const step = event.key === 'ArrowRight' ? 1 : TAB_BUTTONS.length - 1;
    const [next, button] = TAB_BUTTONS[(index + step) % TAB_BUTTONS.length];
    switchTab(next);
    button.focus();
  });

  function drawTabs() {
    for (const [tab, button] of TAB_BUTTONS) {
      const selected = state.tab === tab;
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
      button.classList.toggle('billing__tab--active', selected);
      if (selected) body.setAttribute('aria-labelledby', button.id);
    }
  }

  function closePanelHandle() {
    panelToken += 1;
    disposePanel(panelHandle);
    panelHandle = null;
  }

  function switchTab(tab, extra = {}) {
    closePanelHandle();
    state.tab = tab;
    state.invoiceId = tab === 'invoices' ? extra.invoiceId ?? null : null;
    state.clientId = tab === 'receivables' ? extra.clientId ?? null : null;
    if (tab !== 'runs') {
      state.runId = null;
      state.prebillId = null;
      state.run = null;
    }
    syncHash();
    drawTabs();
    if (tab === 'invoices') showInvoices();
    else if (tab === 'receivables') showReceivables();
    else showRuns();
  }

  // ---- Receivables tab ----

  async function showReceivables() {
    const panel = h('div', { class: 'billing__receivables' }, h('p', { class: 'muted' }, 'Loading receivables…'));
    body.replaceChildren(panel);
    const token = ++panelToken;
    let mod;
    try {
      mod = await import('../billing/receivables-panel.js');
    } catch (error) {
      mod = null;
    }
    if (!alive || token !== panelToken) return;
    if (!mod || typeof mod.renderReceivablesPanel !== 'function') {
      panel.replaceChildren(
        h(
          'div',
          { class: 'card' },
          h('h2', {}, 'Receivables'),
          h('p', {}, 'The receivables screen could not be loaded.'),
          h('p', { class: 'muted' }, 'Reload the page to try again.'),
        ),
      );
      return;
    }
    panel.replaceChildren();
    try {
      const handle = await mod.renderReceivablesPanel(panel, ctx, {
        clientId: state.clientId,
        onClientChange: (clientId) => {
          if (!alive || token !== panelToken) return;
          state.clientId = clientId;
          syncHash();
        },
      });
      if (!alive || token !== panelToken) disposePanel(handle);
      else panelHandle = handle;
    } catch (error) {
      if (!alive || token !== panelToken) return;
      panel.replaceChildren(h('p', { class: 'error', role: 'alert' }, error && error.message ? error.message : String(error)));
    }
  }

  // ---- Invoices tab ----

  async function showInvoices() {
    const panel = h('div', { class: 'billing__invoices' }, h('p', { class: 'muted' }, 'Loading invoices…'));
    body.replaceChildren(panel);
    const token = ++panelToken;
    let mod;
    try {
      mod = await import('../billing/invoices-panel.js');
    } catch (error) {
      mod = null;
    }
    if (!alive || token !== panelToken) return;
    if (!mod || typeof mod.renderInvoicesPanel !== 'function') {
      panel.replaceChildren(
        h(
          'div',
          { class: 'card' },
          h('h2', {}, 'Invoices'),
          h('p', {}, 'The invoice list could not be loaded.'),
          h('p', { class: 'muted' }, 'Finalized bill runs still issue invoices; reload the page to try again.'),
        ),
      );
      return;
    }
    panel.replaceChildren();
    try {
      const handle = await mod.renderInvoicesPanel(panel, ctx, { focusInvoiceId: state.invoiceId });
      if (!alive || token !== panelToken) disposePanel(handle);
      else panelHandle = handle;
    } catch (error) {
      if (!alive || token !== panelToken) return;
      panel.replaceChildren(h('p', { class: 'error', role: 'alert' }, error && error.message ? error.message : String(error)));
    }
  }

  // ---- Bill runs tab ----

  function showRuns() {
    if (state.runId) openRun(state.runId, state.prebillId);
    else showRunList();
  }

  async function showRunList() {
    state.run = null;
    state.runId = null;
    state.prebillId = null;
    syncHash();
    body.replaceChildren(h('p', { class: 'muted' }, 'Loading bill runs…'));
    try {
      const result = await ctx.api.get(BASE + '/runs');
      state.runs = result.runs ?? [];
    } catch (error) {
      if (!alive) return;
      fail(error);
      state.runs = [];
    }
    if (!alive || state.tab !== 'runs' || state.runId) return;
    drawRunList();
  }

  function drawRunList() {
    const cutOff = h('input', { type: 'date', class: 'input', id: 'billing-cutoff', required: true });
    cutOff.value = defaultCutOff(firmToday());
    const name = h('input', {
      type: 'text',
      class: 'input',
      id: 'billing-run-name',
      placeholder: 'Defaults to the cut-off month',
    });
    const submit = h('button', { type: 'submit', class: 'button button--primary' }, 'Open the run');
    const form = h(
      'form',
      { class: 'card billing__open', 'aria-labelledby': 'billing-open-title' },
      h('h2', { id: 'billing-open-title' }, 'Open a bill run'),
      h(
        'p',
        { class: 'muted' },
        'Builds a pre-bill for every open matter with released, unbilled time or expenses on or before the cut-off.',
      ),
      h(
        'div',
        { class: 'billing__fields' },
        h('label', { for: cutOff.id }, 'Cut-off', cutOff),
        h('label', { for: name.id }, 'Name (optional)', name),
        submit,
      ),
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (state.busy) return;
      if (!cutOff.value) {
        ctx.toast('Choose a cut-off date.', 'error');
        cutOff.focus();
        return;
      }
      state.busy = true;
      submit.disabled = true;
      const payload = { cut_off: cutOff.value };
      if (name.value.trim()) payload.name = name.value.trim();
      try {
        const run = await ctx.api.post(BASE + '/runs', payload);
        if (!alive) return;
        const skipped = run.skipped ?? [];
        const count = (run.prebills ?? []).length;
        ctx.toast(
          'Opened ' +
            run.name +
            ' with ' +
            count +
            (count === 1 ? ' pre-bill' : ' pre-bills') +
            (skipped.length ? '; ' + skipped.length + ' skipped (already in another open run).' : '.'),
          'success',
        );
        state.busy = false;
        openRun(run.run_id, null, run);
        return;
      } catch (error) {
        fail(error);
      }
      state.busy = false;
      submit.disabled = false;
    });

    const runs = state.runs ?? [];
    const list =
      runs.length === 0
        ? h('p', { class: 'muted' }, 'No bill runs yet.')
        : h(
            'table',
            { class: 'table billing__runs' },
            h(
              'thead',
              {},
              h(
                'tr',
                {},
                h('th', { scope: 'col' }, 'Run'),
                h('th', { scope: 'col' }, 'Cut-off'),
                h('th', { scope: 'col' }, 'Status'),
                h('th', { scope: 'col' }, 'Pre-bills'),
                h('th', { scope: 'col', class: 'billing__num' }, 'Fees'),
                h('th', { scope: 'col', class: 'billing__num' }, 'Expenses'),
                h('th', { scope: 'col', class: 'billing__num' }, 'Total'),
              ),
            ),
            h(
              'tbody',
              {},
              ...runs.map((run) => {
                const counts = run.counts ?? {};
                const total = Object.values(counts).reduce((sum, n) => sum + (Number.isInteger(n) ? n : 0), 0);
                const totals = run.totals ?? {};
                return h(
                  'tr',
                  {},
                  h(
                    'td',
                    {},
                    h(
                      'button',
                      { type: 'button', class: 'billing__link', onclick: () => openRun(run.run_id, null) },
                      run.name,
                    ),
                  ),
                  h('td', { class: 'billing__mono' }, date(run.cut_off)),
                  h('td', {}, statusPill(run.status)),
                  h('td', { class: 'billing__mono' }, String(total)),
                  h('td', { class: 'billing__num' }, money(totals.fees)),
                  h('td', { class: 'billing__num' }, money(totals.expenses)),
                  h('td', { class: 'billing__num' }, money(totals.total)),
                );
              }),
            ),
          );

    body.replaceChildren(form, h('section', { class: 'card' }, h('h2', {}, 'Bill runs'), list));
  }

  // ---- A run: the board ----

  const boardEl = h('div', { class: 'billing__board-wrap' });
  const asideEl = h('aside', { class: 'billing__aside', 'aria-label': 'Pre-bill review', hidden: true });
  const workspace = h('div', { class: 'billing__workspace' }, boardEl, asideEl);

  async function openRun(runId, prebillId, preloaded = null) {
    closePanelHandle();
    state.runId = runId;
    state.prebillId = prebillId;
    state.unreleasedOpen = false;
    syncHash();
    body.replaceChildren(workspace);
    asideEl.hidden = true;
    asideEl.replaceChildren();
    workspace.classList.remove('billing__workspace--split');
    if (preloaded) state.run = preloaded;
    else {
      state.run = null;
      boardEl.replaceChildren(h('p', { class: 'muted' }, 'Loading the run…'));
      const ok = await loadRun();
      if (!ok) return;
    }
    if (!alive || state.runId !== runId) return;
    drawBoard();
    if (prebillId) openPanel(prebillId);
  }

  async function loadRun() {
    const runId = state.runId;
    try {
      const run = await ctx.api.get(BASE + '/runs/' + encodeURIComponent(runId));
      if (!alive || state.runId !== runId) return false;
      state.run = run;
      return true;
    } catch (error) {
      if (!alive || state.runId !== runId) return false;
      fail(error);
      if (!state.run) showRunList();
      return false;
    }
  }

  async function reloadRun() {
    const focusedId = document.activeElement && document.activeElement.closest
      ? document.activeElement.closest('[data-prebill]')?.dataset.prebill ?? null
      : null;
    if (await loadRun()) {
      drawBoard();
      refocus(focusedId);
    }
  }

  function refocus(prebillId) {
    if (!prebillId) return;
    const card = boardEl.querySelector('[data-prebill="' + CSS.escape(prebillId) + '"]');
    if (card) card.focus();
  }

  function drawUnreleased(run) {
    const items = run.unreleased_time ?? [];
    const count = unreleasedTimekeepers(items);
    if (count === 0) return null;
    const listId = 'billing-unreleased';
    const button = h(
      'button',
      {
        type: 'button',
        class: 'button billing__warn',
        'aria-expanded': String(state.unreleasedOpen),
        'aria-controls': listId,
        onclick: () => {
          state.unreleasedOpen = !state.unreleasedOpen;
          drawBoard();
          boardEl.querySelector('.billing__warn')?.focus();
        },
      },
      '⚠ ' + count + (count === 1 ? ' timekeeper unreleased' : ' timekeepers unreleased'),
    );
    const list = h(
      'div',
      { class: 'billing__unreleased card', id: listId, hidden: !state.unreleasedOpen },
      h('p', { class: 'muted' }, 'Draft time on or before the cut-off is not on these pre-bills until it is released.'),
      h(
        'ul',
        {},
        ...items.map((item) =>
          h(
            'li',
            {},
            h('span', {}, item.timekeeper_name),
            h('span', { class: 'billing__mono' }, date(item.date)),
            h('span', { class: 'billing__mono' }, safeHours(item.minutes) + ' h'),
          ),
        ),
      ),
    );
    return { button, list };
  }

  function safeHours(minutes) {
    try {
      return formatHours(minutes);
    } catch {
      return String(minutes);
    }
  }

  function drawBoard() {
    const run = state.run;
    if (!run) return;
    const prebills = run.prebills ?? [];
    const cols = columns(prebills);
    const ready = readyPrebills(prebills);
    const open = run.status === 'OPEN';
    const matterCount = prebills.length;
    const unreleased = drawUnreleased(run);

    const finalizeButton = h(
      'button',
      { type: 'button', class: 'button button--primary', onclick: () => finalizeRun() },
      'Finalize ' + ready.length + ' ready',
    );
    finalizeButton.disabled = ready.length === 0 || !open || state.busy;

    const header = h(
      'header',
      { class: 'billing__run-head' },
      h(
        'div',
        { class: 'billing__run-title' },
        h('button', { type: 'button', class: 'billing__link', onclick: () => showRunList() }, '← All bill runs'),
        h('h2', {}, run.name, ' ', statusPill(run.status)),
        h(
          'p',
          { class: 'billing__run-meta' },
          'Cut-off ',
          h('span', { class: 'billing__mono' }, date(run.cut_off)),
          ' · ',
          h('span', { class: 'billing__mono' }, String(matterCount)),
          matterCount === 1 ? ' matter' : ' matters',
          ' · total ',
          h('span', { class: 'billing__mono' }, money((run.totals ?? {}).total ?? '0.00')),
        ),
      ),
      h('div', { class: 'billing__run-actions' }, unreleased ? unreleased.button : null, finalizeButton),
    );

    const board = h(
      'div',
      { class: 'billing__board' },
      ...BOARD_STATES.map((columnState) => {
        const items = cols[columnState];
        const headingId = 'billing-col-' + columnState;
        return h(
          'section',
          { class: 'billing__column', 'aria-labelledby': headingId },
          h(
            'h3',
            { class: 'billing__column-head', id: headingId },
            STATE_LABELS[columnState].toUpperCase(),
            h('span', { class: 'billing__count' }, String(items.length)),
          ),
          items.length === 0
            ? h('p', { class: 'billing__empty' }, 'None')
            : h('ul', { class: 'billing__cards' }, ...items.map((p) => h('li', {}, card(p, open)))),
        );
      }),
    );

    boardEl.replaceChildren(...[
      header,
      unreleased ? unreleased.list : null,
      board,
      cols.finalizedCount > 0
        ? h(
            'p',
            { class: 'billing__finalized' },
            h('span', { class: 'pill pill--good' }, 'Finalized'),
            ' ' + cols.finalizedCount + (cols.finalizedCount === 1 ? ' pre-bill' : ' pre-bills') + ' finalized into invoices. ',
            h('button', { type: 'button', class: 'billing__link', onclick: () => switchTab('invoices') }, 'See invoices'),
          )
        : null,
      h(
        'p',
        { class: 'billing__hint muted' },
        'On a card: Enter reviews · Shift+→ next column · Shift+← previous column · H hold',
      ),
    ].filter(Boolean));
  }

  function card(prebill, open) {
    const { prev, next } = moves(prebill.state);
    const selected = prebill.prebill_id === state.prebillId;
    const actions = [];
    const review = h('button', { type: 'button', class: 'button button--primary billing__small' }, 'Review');
    review.addEventListener('click', () => selectPrebill(prebill.prebill_id));
    actions.push(review);
    if (open && prev) {
      actions.push(
        h(
          'button',
          {
            type: 'button',
            class: 'button billing__small',
            'aria-label': 'Move ' + prebill.matter_number + ' back to ' + STATE_LABELS[prev],
            onclick: () => moveTo(prebill, prev),
          },
          '← ' + STATE_SHORT[prev],
        ),
      );
    }
    if (open && next) {
      actions.push(
        h(
          'button',
          {
            type: 'button',
            class: 'button billing__small',
            'aria-label': 'Move ' + prebill.matter_number + ' to ' + STATE_LABELS[next],
            onclick: () => moveTo(prebill, next),
          },
          STATE_SHORT[next] + ' →',
        ),
      );
    }
    if (open) {
      const menu = h(
        'select',
        { class: 'input billing__menu', 'aria-label': 'Move ' + prebill.matter_number + ' to another column' },
        h('option', { value: '' }, 'Move to…'),
        ...BOARD_STATES.filter((s) => s !== prebill.state).map((s) => h('option', { value: s }, STATE_LABELS[s])),
      );
      menu.addEventListener('change', () => {
        if (menu.value) moveTo(prebill, menu.value);
      });
      actions.push(menu);
    }

    const chips = cardChips(prebill);
    const el = h(
      'article',
      {
        class: 'billing__card' + (selected ? ' billing__card--selected' : ''),
        tabindex: '0',
        'data-prebill': prebill.prebill_id,
        'aria-label': prebill.matter_title + ', ' + prebill.matter_number + ', ' + money(prebill.total),
        'aria-current': selected ? 'true' : null,
      },
      h('h4', { class: 'billing__card-title' }, prebill.matter_title),
      h(
        'p',
        { class: 'billing__card-meta' },
        h('span', { class: 'billing__mono' }, prebill.matter_number),
        ' · ' + (prebill.client_name ? prebill.client_name + ' · ' : '') + (prebill.reviewer_name ?? 'No reviewer'),
      ),
      h('p', { class: 'billing__card-total' }, money(prebill.total)),
      chips.length
        ? h(
            'ul',
            { class: 'billing__chips', 'aria-label': 'Notes' },
            ...chips.map((chip) => h('li', { class: 'billing__chip billing__chip--' + chip.tone }, chip.label)),
          )
        : null,
      h('div', { class: 'billing__card-actions' }, ...actions),
    );
    el.addEventListener('click', (event) => {
      if (event.target.closest('button, select, a, input')) return;
      selectPrebill(prebill.prebill_id);
    });
    el.addEventListener('keydown', (event) => {
      if (event.target !== el) return;
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        selectPrebill(prebill.prebill_id);
      } else if (open && event.shiftKey && event.key === 'ArrowRight' && next) {
        event.preventDefault();
        moveTo(prebill, next);
      } else if (open && event.shiftKey && event.key === 'ArrowLeft' && prev) {
        event.preventDefault();
        moveTo(prebill, prev);
      } else if (open && !event.ctrlKey && !event.metaKey && !event.altKey && event.key.toLowerCase() === 'h') {
        if (prebill.state === 'HELD') return;
        event.preventDefault();
        moveTo(prebill, 'HELD');
      }
    });
    return el;
  }

  async function moveTo(prebill, target) {
    if (state.busy || target === prebill.state) return;
    state.busy = true;
    try {
      await ctx.api.post(BASE + '/prebills/' + encodeURIComponent(prebill.prebill_id) + '/state', { state: target });
      if (!alive) return;
      ctx.toast(prebill.matter_number + ' moved to ' + STATE_LABELS[target] + '.', 'success');
    } catch (error) {
      if (!alive) return;
      fail(error);
    }
    state.busy = false;
    if (await loadRun()) {
      drawBoard();
      refocus(prebill.prebill_id);
      if (state.prebillId === prebill.prebill_id) openPanel(prebill.prebill_id);
    }
  }

  function selectPrebill(prebillId) {
    state.prebillId = prebillId;
    syncHash();
    drawBoard();
    openPanel(prebillId);
  }

  function closePanel() {
    const was = state.prebillId;
    closePanelHandle();
    state.prebillId = null;
    syncHash();
    asideEl.hidden = true;
    asideEl.replaceChildren();
    workspace.classList.remove('billing__workspace--split');
    drawBoard();
    refocus(was);
  }

  async function openPanel(prebillId) {
    closePanelHandle();
    const token = panelToken;
    asideEl.hidden = false;
    workspace.classList.add('billing__workspace--split');
    const holder = h('div', { class: 'billing__panel' }, h('p', { class: 'muted' }, 'Loading the pre-bill…'));
    asideEl.replaceChildren(holder);
    let mod;
    try {
      mod = await import('../billing/prebill-panel.js');
    } catch {
      mod = null;
    }
    if (!alive || token !== panelToken) return;
    if (!mod || typeof mod.renderPrebillPanel !== 'function') {
      holder.replaceChildren(
        h(
          'div',
          { class: 'card' },
          h('h2', {}, 'Pre-bill review'),
          h('p', {}, 'The pre-bill review panel could not be loaded. The board still moves pre-bills between columns.'),
          h('button', { type: 'button', class: 'button', onclick: closePanel }, 'Close'),
        ),
      );
      return;
    }
    holder.replaceChildren();
    try {
      const handle = await mod.renderPrebillPanel(holder, ctx, prebillId, {
        onChanged: () => {
          if (alive) reloadRun();
        },
        onClose: () => {
          if (alive) closePanel();
        },
      });
      if (!alive || token !== panelToken) disposePanel(handle);
      else panelHandle = handle;
    } catch (error) {
      if (!alive || token !== panelToken) return;
      holder.replaceChildren(h('p', { class: 'error', role: 'alert' }, error && error.message ? error.message : String(error)));
    }
  }

  async function finalizeRun() {
    const run = state.run;
    if (!run || state.busy) return;
    const ready = readyPrebills(run.prebills ?? []);
    if (ready.length === 0) return;
    const total = readyTotal(run.prebills ?? []);
    const bodyEl = h(
      'div',
      { class: 'dialog__body billing__confirm' },
      h(
        'p',
        {},
        'Finalizing issues numbered invoices for these ' +
          (ready.length === 1 ? 'matter' : ready.length + ' matters') +
          '. Their time and expenses are marked billed.',
      ),
      h(
        'ul',
        {},
        ...ready.map((p) =>
          h(
            'li',
            {},
            h('span', { class: 'billing__mono' }, p.matter_number),
            h('span', {}, p.matter_title),
            h('span', { class: 'billing__num' }, money(p.total)),
          ),
        ),
      ),
      h('p', { class: 'billing__confirm-total' }, 'Total ', h('span', { class: 'billing__mono' }, money(total))),
    );
    const { confirmed } = await confirmDialog({
      title: 'Finalize ' + ready.length + ' ready ' + (ready.length === 1 ? 'pre-bill' : 'pre-bills') + '?',
      body: bodyEl,
      confirmLabel: 'Finalize ' + ready.length,
    });
    if (!confirmed || !alive) return;
    state.busy = true;
    drawBoard();
    try {
      const result = await ctx.api.post(BASE + '/runs/' + encodeURIComponent(run.run_id) + '/finalize', {
        prebill_ids: ready.map((p) => p.prebill_id),
      });
      if (!alive) return;
      const invoices = result.invoices ?? [];
      const numbers = invoices.map((invoice) => invoice.invoice_number);
      const first = invoices[0] ? invoices[0].invoice_id : null;
      ctx.toast(
        numbers.length === 0
          ? 'No invoices were issued.'
          : 'Issued ' + (numbers.length === 1 ? 'invoice ' : 'invoices ') + numbers.join(', ') + '.',
        'success',
        numbers.length
          ? {
              label: 'Open Invoices',
              onClick: () => {
                if (alive) switchTab('invoices', { invoiceId: numbers.length === 1 ? first : null });
              },
            }
          : null,
      );
    } catch (error) {
      if (!alive) return;
      fail(error);
    }
    state.busy = false;
    if (state.tab === 'runs' && state.runId === run.run_id && (await loadRun())) {
      if (state.prebillId && !(state.run.prebills ?? []).some((p) => p.prebill_id === state.prebillId && p.state !== 'FINALIZED')) {
        closePanel();
      } else drawBoard();
    }
  }

  cleanup = () => {
    alive = false;
    closePanelHandle();
  };

  drawTabs();
  if (state.tab === 'invoices') await showInvoices();
  else if (state.tab === 'receivables') await showReceivables();
  else await showRuns();
}
