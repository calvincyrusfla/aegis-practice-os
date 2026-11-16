// Reports > Accounting sync tab: target switch, month list, journal preview and Post. Pure logic lives
// in ./accounting-model.js.

import { h, ensureStylesheet, localIsoDate, confirmDialog } from '../ui.js';
import { formatMoney, formatDate } from '../format.js';
import {
  CONFIRM_BODY,
  DEMO_NOTE,
  TARGETS,
  amountOrBlank,
  buildMonthList,
  journalTotals,
  centsToDecimal,
  monthLabel,
  postButtonLabel,
  splitMonth,
  targetLabel,
} from './accounting-model.js';

function money(value) {
  try {
    return formatMoney(value);
  } catch {
    return value === null || value === undefined ? '' : String(value);
  }
}

function day(value) {
  try {
    return formatDate(value);
  } catch {
    return value === null || value === undefined ? '' : String(value);
  }
}

/** Render the Accounting sync tab into container. */
export function renderAccountingPanel(container, ctx) {
  ensureStylesheet('/css/views/accounting.css');
  const state = { target: 'QBO', runs: [], months: [], selected: null, preview: null };
  let alive = true;
  let busy = false;
  let listNo = 0;
  let previewNo = 0;

  const fail = (error) => {
    if (alive) ctx.toast(error?.message ?? 'Something went wrong.', 'error');
  };

  const switchPane = h('div', { class: 'acct__switch', role: 'group', 'aria-label': 'Accounting system' });
  const listPane = h('section', { class: 'acct__months', 'aria-label': 'Months' });
  const detailPane = h('section', { class: 'acct__detail', 'aria-live': 'polite' });
  const note = h('p', { class: 'muted acct__note' }, DEMO_NOTE);
  container.replaceChildren(h('div', { class: 'acct' }, switchPane, note, h('div', { class: 'acct__body' }, listPane, detailPane)));

  function drawSwitch() {
    switchPane.replaceChildren(
      ...TARGETS.map((t) =>
        h(
          'button',
          {
            type: 'button',
            class: 'button acct__target' + (t.key === state.target ? ' acct__target--on' : ''),
            'aria-pressed': t.key === state.target ? 'true' : 'false',
            onclick: () => {
              if (t.key === state.target) return;
              state.target = t.key;
              state.selected = null;
              state.preview = null;
              previewNo += 1;
              drawSwitch();
              drawDetail();
              loadRuns();
            },
          },
          t.label,
        ),
      ),
    );
  }

  async function loadRuns() {
    const token = ++listNo;
    listPane.replaceChildren(h('p', { class: 'muted', role: 'status' }, 'Loading months…'));
    let runs;
    try {
      runs = await ctx.api.get('/api/accounting/runs?target=' + encodeURIComponent(state.target));
    } catch (error) {
      if (!alive || token !== listNo) return;
      listPane.replaceChildren();
      fail(error);
      return;
    }
    if (!alive || token !== listNo) return;
    state.runs = Array.isArray(runs) ? runs : [];
    state.months = buildMonthList(state.runs, localIsoDate());
    drawList();
  }

  function drawList() {
    const items = state.months.map((m) => {
      const on = state.selected === m.month;
      const when = m.posted && m.postedAt ? ' ' + day(m.postedAt) : '';
      return h(
        'li',
        null,
        h(
          'button',
          {
            type: 'button',
            class: 'acct__month' + (on ? ' acct__month--selected' : ''),
            'aria-pressed': on ? 'true' : 'false',
            onclick: () => openMonth(m.month),
          },
          h('span', { class: 'acct__month-name' }, m.label),
          h(
            'span',
            { class: 'acct__pill ' + (m.posted ? 'acct__pill--posted' : 'acct__pill--not') },
            m.stateLabel + when,
          ),
        ),
      );
    });
    listPane.replaceChildren(
      h('h2', { class: 'acct__heading' }, targetLabel(state.target) + ' months'),
      items.length ? h('ul', { class: 'acct__list' }, ...items) : h('p', { class: 'muted' }, 'No months yet.'),
    );
  }

  async function openMonth(month) {
    state.selected = month;
    state.preview = null;
    const token = ++previewNo;
    drawList();
    detailPane.replaceChildren(h('p', { class: 'muted', role: 'status' }, 'Loading journal…'));
    const { year, month: m } = splitMonth(month);
    let preview;
    try {
      preview = await ctx.api.get(
        '/api/accounting/preview?target=' + encodeURIComponent(state.target) + '&year=' + year + '&month=' + m,
      );
    } catch (error) {
      if (!alive || token !== previewNo) return;
      detailPane.replaceChildren(h('p', { class: 'muted' }, 'The journal could not be loaded.'));
      fail(error);
      return;
    }
    if (!alive || token !== previewNo) return;
    state.preview = preview;
    drawDetail();
  }

  function drawDetail() {
    if (!state.selected) {
      detailPane.replaceChildren(h('p', { class: 'muted' }, 'Choose a month to preview its journal.'));
      return;
    }
    const preview = state.preview;
    if (!preview) return;
    const lines = preview.lines ?? [];
    const sums = journalTotals(lines);
    const info = state.months.find((x) => x.month === state.selected);
    const posted = Boolean(info?.posted);
    const rows = lines.map((l) =>
      h(
        'tr',
        null,
        h('td', { class: 'acct__nowrap' }, l.account_code ?? ''),
        h('td', null, l.account_name ?? ''),
        h('td', null, l.dimension ?? ''),
        h('td', { class: 'acct__num' }, amountOrBlank(l.debit) ? money(l.debit) : ''),
        h('td', { class: 'acct__num' }, amountOrBlank(l.credit) ? money(l.credit) : ''),
        h('td', null, l.memo ?? ''),
      ),
    );
    const table = h(
      'table',
      { class: 'acct__table' },
      h('caption', { class: 'acct__caption' }, 'Journal for ' + monthLabel(state.selected)),
      h(
        'thead',
        null,
        h(
          'tr',
          null,
          ...['Account code', 'Account name', 'Dimension', 'Debit', 'Credit', 'Memo'].map((t, i) =>
            h('th', { scope: 'col', class: i === 3 || i === 4 ? 'acct__num' : null }, t),
          ),
        ),
      ),
      h('tbody', null, ...rows),
      h(
        'tfoot',
        null,
        h(
          'tr',
          null,
          h('th', { scope: 'row', colspan: '3' }, 'Totals'),
          h('td', { class: 'acct__num' }, money(centsToDecimal(sums.debits))),
          h('td', { class: 'acct__num' }, money(centsToDecimal(sums.credits))),
          h('td', null, ''),
        ),
      ),
    );
    const check = h(
      'p',
      { class: 'acct__check ' + (sums.balanced ? 'acct__check--ok' : 'acct__check--bad'), role: 'status' },
      sums.balanced ? 'Balanced: debits equal credits.' : 'Out of balance: debits and credits differ.',
    );
    const postButton = h(
      'button',
      { type: 'button', class: 'button button--primary', disabled: lines.length === 0 || !sums.balanced, onclick: post },
      postButtonLabel(state.target),
    );
    detailPane.replaceChildren(
      ...[
        h('h2', { class: 'acct__heading' }, monthLabel(state.selected)),
        posted
          ? h('p', { class: 'muted' }, 'Already posted' + (info.postedAt ? ' on ' + day(info.postedAt) : '') + '.')
          : null,
        lines.length === 0 ? h('p', { class: 'muted' }, 'Nothing to post for this month.') : h('div', { class: 'acct__scroll' }, table),
        check,
        h('div', { class: 'acct__actions' }, postButton),
      ].filter(Boolean),
    );
  }

  async function post() {
    if (busy || !state.selected) return;
    busy = true;
    try {
      const { confirmed } = await confirmDialog({
        title: postButtonLabel(state.target) + ' for ' + monthLabel(state.selected) + '?',
        body: CONFIRM_BODY,
        confirmLabel: postButtonLabel(state.target),
      });
      if (!confirmed) return;
      const { year, month } = splitMonth(state.selected);
      await ctx.api.post('/api/accounting/post', { target: state.target, year, month });
      if (!alive) return;
      ctx.toast(monthLabel(state.selected) + ' posted to ' + targetLabel(state.target) + '.', 'success');
      const keep = state.selected;
      await loadRuns();
      if (alive && state.selected === keep) await openMonth(keep);
    } catch (error) {
      fail(error);
    } finally {
      busy = false;
    }
  }

  drawSwitch();
  drawDetail();
  loadRuns();

  return () => {
    alive = false;
  };
}
