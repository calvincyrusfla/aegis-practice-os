// Trust > Reconciliation tab: month grid per trust account, the three-way detail for a month, and the
// Reconcile / Sign off / Redo / Lock month actions. Pure logic lives in ./reconciliation-model.js.

import { h, ensureStylesheet, firmToday, confirmDialog } from '../ui.js';
import { formatMoney, formatDate } from '../format.js';
import {
  buildMonthGrid,
  canLock,
  canReconcile,
  canRedo,
  canSignOff,
  fullMonthLabel,
  groupOutstanding,
  matchSummary,
  periodOf,
  signOffText,
  statusLabel,
} from './reconciliation-model.js';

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

function cell(text, cls) {
  return h('td', { class: cls ?? null }, text ?? '');
}

function head(...labels) {
  return h('thead', null, h('tr', null, ...labels.map((l) => h('th', { scope: 'col' }, l))));
}

function wrap(table) {
  return h('div', { class: 'recon__scroll' }, table);
}

/** Render the Reconciliation tab into container. */
export function renderReconciliationPanel(container, ctx) {
  ensureStylesheet('/css/views/trust-recon.css');
  const permissions = ctx.me?.permissions ?? [];
  const state = {
    asOf: firmToday(),
    accounts: null,
    selected: null,
    detail: null,
    cell: null,
    locked: false,
  };
  let alive = true;
  let loadNo = 0;
  let detailNo = 0;
  let busy = false;

  const fail = (error) => {
    if (alive) ctx.toast(error?.message ?? 'Something went wrong.', 'error');
  };

  const gridPane = h('section', { class: 'recon__grid', 'aria-labelledby': 'recon-title' });
  const detailPane = h('section', { class: 'recon__detail', 'aria-live': 'polite' });
  const root = h('div', { class: 'recon' }, gridPane, detailPane);
  container.replaceChildren(root);

  async function loadStatus() {
    const token = ++loadNo;
    gridPane.replaceChildren(h('p', { class: 'muted', role: 'status' }, 'Loading reconciliations…'));
    let data;
    try {
      data = await ctx.api.get('/api/trust/reconciliations/status?as_of=' + encodeURIComponent(state.asOf));
    } catch (error) {
      if (!alive || token !== loadNo) return;
      gridPane.replaceChildren();
      fail(error);
      return;
    }
    if (!alive || token !== loadNo) return;
    state.accounts = data?.accounts ?? [];
    drawGrid();
  }

  function drawGrid() {
    const accounts = state.accounts ?? [];
    const body = accounts.length === 0
      ? [h('p', { class: 'muted' }, 'No trust accounts yet.')]
      : accounts.map((account) => {
          const cells = buildMonthGrid(account, state.asOf).map((m) => {
            const selected =
              state.selected &&
              state.selected.bank_account_id === account.bank_account_id &&
              state.selected.month === m.month;
            const button = h(
              'button',
              {
                type: 'button',
                class: 'recon__month' + (selected ? ' recon__month--selected' : ''),
                'aria-pressed': selected ? 'true' : 'false',
                'aria-label': account.name + ', ' + m.label + ', ' + m.stateLabel,
                onclick: () => openMonth(account, m),
              },
              h('span', { class: 'recon__month-name' }, m.label),
              h('span', { class: m.pillClass }, m.stateLabel),
            );
            return h('li', null, button);
          });
          return h(
            'div',
            { class: 'recon__account' },
            h('h3', null, account.name ?? ''),
            cells.length ? h('ul', { class: 'recon__months' }, cells) : h('p', { class: 'muted' }, 'No months yet.'),
          );
        });
    gridPane.replaceChildren(
      h('div', { class: 'recon__head' }, h('h2', { id: 'recon-title' }, 'Three-way reconciliation')),
      ...body,
    );
  }

  async function openMonth(account, m) {
    state.selected = { bank_account_id: account.bank_account_id, month: m.month, name: account.name, period_end: m.period_end };
    state.cell = m;
    state.detail = null;
    drawGrid();
    if (!m.reconciliation_id) {
      state.locked = false;
      await refreshLock();
      drawDetail();
      return;
    }
    const token = ++detailNo;
    detailPane.replaceChildren(h('p', { class: 'muted', role: 'status' }, 'Loading…'));
    try {
      const data = await ctx.api.get('/api/trust/reconciliations/' + encodeURIComponent(m.reconciliation_id));
      if (!alive || token !== detailNo) return;
      state.detail = data;
    } catch (error) {
      if (!alive || token !== detailNo) return;
      detailPane.replaceChildren();
      fail(error);
      return;
    }
    await refreshLock();
    if (!alive || token !== detailNo) return;
    drawDetail();
  }

  async function refreshLock() {
    state.locked = false;
    const end = state.detail?.period_end ?? state.selected?.period_end;
    if (!end) return;
    try {
      const { year, month } = periodOf(end);
      const periods = await ctx.api.get('/api/periods?year=' + year);
      state.locked = (periods ?? []).some((p) => p.year === year && p.month === month && p.locked);
    } catch {
      state.locked = false;
    }
  }

  async function run(action) {
    if (busy) return;
    busy = true;
    try {
      await action();
    } catch (error) {
      fail(error);
    } finally {
      busy = false;
    }
  }

  async function afterChange(detail) {
    state.detail = detail;
    await loadStatus();
    // keep the selection pointing at the (possibly new) reconciliation
    const account = (state.accounts ?? []).find((a) => a.bank_account_id === state.selected?.bank_account_id);
    const m = account ? buildMonthGrid(account, state.asOf).find((x) => x.month === state.selected.month) : null;
    if (m) state.cell = m;
    await refreshLock();
    if (alive) drawDetail();
  }

  const reconcile = () =>
    run(async () => {
      const detail = await ctx.api.post('/api/trust/reconciliations', {
        bank_account_id: state.selected.bank_account_id,
        period_end: state.selected.period_end,
      });
      ctx.toast('Reconciliation started as a draft.', 'success');
      await afterChange(detail);
    });

  const signOff = () =>
    run(async () => {
      const detail = await ctx.api.post('/api/trust/reconciliations/' + state.detail.reconciliation_id + '/sign-off');
      ctx.toast('Reconciliation signed off.', 'success');
      await afterChange(detail);
    });

  const redo = () =>
    run(async () => {
      const { confirmed } = await confirmDialog({
        title: 'Redo this reconciliation?',
        body: 'A new draft is started. The signed-off version is kept and stays on record.',
        confirmLabel: 'Redo',
      });
      if (!confirmed) return;
      const detail = await ctx.api.post('/api/trust/reconciliations/' + state.detail.reconciliation_id + '/supersede');
      ctx.toast('New draft started.', 'success');
      await afterChange(detail);
    });

  const lockMonth = () =>
    run(async () => {
      const { year, month } = periodOf(state.detail?.period_end ?? state.selected.period_end);
      const { confirmed, reason } = await confirmDialog({
        title: 'Lock ' + fullMonthLabel(state.selected.month) + '?',
        body: 'No entries can be posted to a locked month. Say why you are locking it.',
        confirmLabel: 'Lock month',
        requireReason: true,
      });
      if (!confirmed) return;
      await ctx.api.post('/api/periods/' + year + '/' + month + '/lock', { reason });
      ctx.toast('Month locked.', 'success');
      await refreshLock();
      drawDetail();
    });

  function balanceBox(label, value, extra) {
    return h(
      'div',
      { class: 'recon__balance' },
      ...[
        h('div', { class: 'recon__caption' }, label),
        h('div', { class: 'recon__figure' }, money(value)),
        extra ? h('div', { class: 'recon__sub muted' }, extra) : null,
      ].filter(Boolean),
    );
  }

  function outstandingTable(title, items, total) {
    if (items.length === 0) return h('div', null, h('h4', null, title), h('p', { class: 'muted' }, 'None.'));
    return h(
      'div',
      null,
      h('h4', null, title + ' (' + money(total) + ')'),
      wrap(
        h(
          'table',
          { class: 'recon__table' },
          head('Date', 'Matter', 'Payor / payee', 'Reference', 'Amount'),
          h(
            'tbody',
            null,
            ...items.map((i) =>
              h(
                'tr',
                null,
                cell(date(i.date), 'recon__num'),
                cell(i.matter_number, 'recon__num'),
                cell(i.payor_payee, 'recon__text'),
                cell(i.reference, 'recon__text'),
                cell(money(i.amount), 'recon__money'),
              ),
            ),
          ),
        ),
      ),
    );
  }

  function drawDetail() {
    if (!state.selected) {
      detailPane.replaceChildren(h('p', { class: 'muted' }, 'Choose a month to see its reconciliation.'));
      return;
    }
    const d = state.detail;
    const title = (state.selected.name ?? '') + ', ' + fullMonthLabel(state.selected.month);
    const actions = h('div', { class: 'recon__actions' });
    if (canReconcile(state.cell, permissions) && !d) {
      actions.append(h('button', { type: 'button', class: 'button button--primary', onclick: reconcile }, 'Reconcile'));
    }
    if (d && canSignOff(d, permissions)) {
      actions.append(h('button', { type: 'button', class: 'button button--primary', onclick: signOff }, 'Sign off'));
    }
    if (d && canRedo(d, permissions)) {
      actions.append(h('button', { type: 'button', class: 'button', onclick: redo }, 'Redo'));
    }
    if (canLock(permissions) && !state.locked) {
      actions.append(h('button', { type: 'button', class: 'button', onclick: lockMonth }, 'Lock month'));
    }
    const lockedNote = state.locked ? h('p', { class: 'recon__note' }, 'This month is locked.') : null;

    if (!d) {
      detailPane.replaceChildren(
        ...[
          h('h2', null, title),
          h('p', { class: 'muted' }, 'No reconciliation for this month yet.'),
          lockedNote,
          actions,
        ].filter(Boolean),
      );
      return;
    }

    const groups = groupOutstanding(d.outstanding);
    const lines = d.statement?.lines ?? [];
    const summary = matchSummary(lines);
    const signed = signOffText(d);
    const zero = (() => {
      try {
        return /^[+-]?0*\.?0*$/.test(String(d.difference).trim());
      } catch {
        return false;
      }
    })();

    detailPane.replaceChildren(...[
      h('h2', null, title),
      h('p', { class: 'muted' }, 'Status: ' + statusLabel(d.status) + (signed ? '. ' + signed + '.' : '.')),
      lockedNote,
      actions,
      h(
        'div',
        { class: 'recon__balances' },
        balanceBox(
          'Bank statement, adjusted',
          d.adjusted_bank_balance,
          'Bank ' + money(d.bank_balance) + ' + deposits ' + money(d.outstanding_deposits) + ' − checks ' + money(d.outstanding_checks),
        ),
        balanceBox('Trust journal', d.journal_balance),
        balanceBox('Client ledgers', d.client_ledger_total),
        h(
          'div',
          { class: 'recon__balance ' + (zero ? 'recon__balance--ok' : 'recon__balance--off') },
          h('div', { class: 'recon__caption' }, 'Difference'),
          h('div', { class: 'recon__figure' }, money(d.difference)),
        ),
      ),
      (d.explanations ?? []).length
        ? h('ul', { class: 'recon__explain' }, ...d.explanations.map((e) => h('li', null, e)))
        : null,
      outstandingTable('Deposits in transit', groups.deposits, groups.depositsTotal),
      outstandingTable('Checks in transit', groups.checks, groups.checksTotal),
      h('h3', null, 'Client ledgers by matter'),
      (d.per_matter ?? []).length === 0
        ? h('p', { class: 'muted' }, 'No matter balances.')
        : wrap(
            h(
              'table',
              { class: 'recon__table' },
              head('Matter', 'Client', 'Balance'),
              h(
                'tbody',
                null,
                ...d.per_matter.map((m) =>
                  h('tr', null, cell(m.matter_number, 'recon__num'), cell(m.client_name, 'recon__text'), cell(money(m.balance), 'recon__money')),
                ),
              ),
            ),
          ),
      h('h3', null, 'Bank statement lines'),
      lines.length === 0
        ? h('p', { class: 'muted' }, 'No statement lines.')
        : h(
            'div',
            null,
            h('p', { class: 'muted' }, summary.matched + ' matched, ' + summary.unmatched + ' unmatched.'),
            wrap(
              h(
                'table',
                { class: 'recon__table' },
                head('Date', 'Description', 'Reference', 'Amount', 'Matched'),
                h(
                  'tbody',
                  null,
                  ...lines.map((l) =>
                    h(
                      'tr',
                      { class: l.matched ? null : 'recon__row--unmatched' },
                      cell(date(l.posted_on), 'recon__num'),
                      cell(l.description, 'recon__text'),
                      cell(l.reference, 'recon__text'),
                      cell(money(l.amount), 'recon__money'),
                      cell(l.matched ? '✓ Matched' : '✗ Unmatched'),
                    ),
                  ),
                ),
              ),
            ),
          ),
    ].filter(Boolean));
  }

  loadStatus();
  drawDetail();

  return () => {
    alive = false;
  };
}
