// Reports: catalog on the left, filters and results on the right, plus an Accounting sync tab.
// Pure logic lives in ../reports/reports-model.js.

import { ensureStylesheet, h } from '../ui.js';
import {
  ACCOUNTING_KEY,
  buildHash,
  buildQuery,
  formatCell,
  groupCatalog,
  hasFilter,
  isNumericKind,
  mergeFilters,
  missingRequired,
  optionLabel,
  parseHash,
  parseList,
} from '../reports/reports-model.js';

const BASE = '/api/reports';

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

/** Update the hash without firing hashchange, so the view is not re-rendered. */
function setHash(hash) {
  if (window.location.hash === hash) return;
  window.history.replaceState(null, '', hash);
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error ?? 'Something went wrong.');
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/reports.css');
  let alive = true;
  let runNo = 0;
  cleanup = () => {
    alive = false;
  };

  const canAccounting = (ctx.me?.permissions ?? []).includes('view_firm_financials');
  const initial = parseHash(window.location.hash);
  const state = {
    tab: window.location.hash.replace(/^#\/?/, '').startsWith('reports/' + ACCOUNTING_KEY) && canAccounting
      ? 'accounting'
      : 'reports',
    catalog: [],
    report: null,
    filters: {},
    remembered: new Map(),
    result: null,
  };

  const tabReports = h('button', { type: 'button', role: 'tab', id: 'reports-tab-reports', class: 'reports__tab' }, 'Reports');
  const tabAccounting = canAccounting
    ? h('button', { type: 'button', role: 'tab', id: 'reports-tab-accounting', class: 'reports__tab' }, 'Accounting sync')
    : null;
  const tabs = h('div', { class: 'reports__tabs', role: 'tablist', 'aria-label': 'Reports' }, tabReports, tabAccounting);
  const body = h('div', { class: 'reports__body', role: 'tabpanel' });
  container.replaceChildren(h('div', { class: 'reports' }, h('h1', {}, 'Reports'), tabs, body));

  function setTabs() {
    for (const [name, button] of [['reports', tabReports], ['accounting', tabAccounting]]) {
      if (!button) continue;
      const on = state.tab === name;
      button.setAttribute('aria-selected', String(on));
      button.setAttribute('tabindex', on ? '0' : '-1');
      button.classList.toggle('reports__tab--active', on);
      if (on) body.setAttribute('aria-labelledby', button.id);
    }
  }

  tabReports.addEventListener('click', () => {
    state.tab = 'reports';
    setHash(state.report ? buildHash(state.report.key, state.filters, state.report) : '#/reports');
    draw();
  });
  if (tabAccounting) {
    tabAccounting.addEventListener('click', () => {
      state.tab = 'accounting';
      setHash('#/reports/' + ACCOUNTING_KEY);
      draw();
    });
  }

  async function drawAccounting() {
    const pane = h('div', { class: 'reports__accounting' }, h('p', { class: 'muted' }, 'Loading…'));
    body.replaceChildren(pane);
    let module;
    try {
      module = await import('../reports/accounting-panel.js');
    } catch {
      module = null;
    }
    if (!alive || state.tab !== 'accounting') return;
    if (!module || typeof module.renderAccountingPanel !== 'function') {
      pane.replaceChildren(h('p', { class: 'error', role: 'alert' }, 'Accounting sync could not be loaded'));
      return;
    }
    pane.replaceChildren();
    try {
      await module.renderAccountingPanel(pane, ctx);
    } catch (error) {
      if (alive) pane.replaceChildren(h('p', { class: 'error', role: 'alert' }, messageOf(error)));
    }
  }

  function draw() {
    setTabs();
    if (state.tab === 'accounting') {
      drawAccounting();
      return;
    }
    drawReports();
  }

  // ---- Reports tab ----

  const catalogPane = h('nav', { class: 'reports__catalog', 'aria-label': 'Report catalog' });
  const detailPane = h('section', { class: 'reports__detail', 'aria-live': 'polite' });

  function drawReports() {
    body.replaceChildren(h('div', { class: 'reports__split' }, catalogPane, detailPane));
    drawCatalog();
    drawDetail();
  }

  function drawCatalog() {
    const groups = groupCatalog(state.catalog);
    if (groups.length === 0) {
      catalogPane.replaceChildren(h('p', { class: 'muted' }, 'No reports are available to you.'));
      return;
    }
    catalogPane.replaceChildren(
      ...groups.map(({ group, reports }) =>
        h(
          'div',
          { class: 'reports__group' },
          h('h2', { class: 'reports__group-title' }, group),
          h(
            'ul',
            { class: 'reports__list' },
            ...reports.map((report) =>
              h(
                'li',
                {},
                h(
                  'button',
                  {
                    type: 'button',
                    class: 'reports__item' + (state.report?.key === report.key ? ' reports__item--active' : ''),
                    'aria-current': state.report?.key === report.key ? 'true' : null,
                    onclick: () => choose(report, null),
                  },
                  h('span', { class: 'reports__item-title' }, report.title),
                  report.description ? h('span', { class: 'reports__item-desc muted' }, report.description) : null,
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  function choose(report, fromHash) {
    if (state.report) state.remembered.set(state.report.key, state.filters);
    state.report = report;
    state.filters = fromHash ? mergeFilters(report, fromHash) : state.remembered.get(report.key) ?? mergeFilters(report, {});
    state.result = null;
    runNo += 1;
    if (state.tab === 'reports') {
      setHash(buildHash(report.key, state.filters, report));
      drawCatalog();
      drawDetail();
    }
  }

  function field(label, id, control, hint) {
    return h(
      'div',
      { class: 'reports__field' },
      h('label', { class: 'reports__label', for: id }, label),
      control,
      hint ? h('span', { class: 'reports__hint muted' }, hint) : null,
    );
  }

  function drawDetail() {
    const report = state.report;
    if (!report) {
      detailPane.replaceChildren(h('p', { class: 'muted' }, 'Choose a report from the list.'));
      return;
    }
    const f = state.filters;
    const fields = [];
    const dateInput = (id, name) =>
      h('input', {
        type: 'date',
        class: 'input',
        id,
        value: f[name],
        onchange: (e) => {
          f[name] = e.target.value;
        },
      });
    if (hasFilter(report, 'date_range')) {
      fields.push(field('From', 'reports-date-from', dateInput('reports-date-from', 'date_from')));
      fields.push(field('To', 'reports-date-to', dateInput('reports-date-to', 'date_to')));
    }
    if (hasFilter(report, 'as_of')) fields.push(field('As of', 'reports-as-of', dateInput('reports-as-of', 'as_of')));
    const listField = (flag, label, name) => {
      if (!hasFilter(report, flag)) return;
      const id = 'reports-' + name;
      fields.push(
        field(
          label,
          id,
          h('input', {
            type: 'text',
            class: 'input',
            id,
            autocomplete: 'off',
            value: (f[name] ?? []).join(', '),
            onchange: (e) => {
              f[name] = parseList(e.target.value);
            },
          }),
          'Ids, separated by commas. Leave empty for all.',
        ),
      );
    };
    listField('timekeepers', 'Timekeepers', 'timekeeper_id');
    listField('clients', 'Clients', 'client_id');
    listField('matters', 'Matters', 'matter_id');
    listField('practice_areas', 'Practice areas', 'practice_area');
    if (hasFilter(report, 'matter')) {
      fields.push(
        field(
          'Matter',
          'reports-matter',
          h('input', {
            type: 'text',
            class: 'input',
            id: 'reports-matter',
            autocomplete: 'off',
            required: true,
            value: (f.matter_id ?? [])[0] ?? '',
            onchange: (e) => {
              f.matter_id = parseList(e.target.value).slice(0, 1);
            },
          }),
          'Matter id (required).',
        ),
      );
    }
    if (hasFilter(report, 'bank_account')) {
      fields.push(
        field(
          'Trust account',
          'reports-bank-account',
          h('input', {
            type: 'text',
            class: 'input',
            id: 'reports-bank-account',
            autocomplete: 'off',
            value: f.bank_account_id,
            onchange: (e) => {
              f.bank_account_id = e.target.value.trim();
            },
          }),
          'Trust account id.',
        ),
      );
    }
    if (hasFilter(report, 'group_by')) {
      const select = h(
        'select',
        {
          class: 'input',
          id: 'reports-group-by',
          onchange: (e) => {
            f.group_by = e.target.value;
          },
        },
        ...(report.group_by_options ?? []).map((option) =>
          h('option', { value: option, selected: option === f.group_by }, optionLabel(option)),
        ),
      );
      fields.push(field('Group by', 'reports-group-by', select));
    }

    const problem = h('p', { class: 'error', role: 'alert', hidden: true });
    const form = h(
      'form',
      {
        class: 'reports__form',
        onsubmit: (e) => {
          e.preventDefault();
          run(problem);
        },
      },
      h('div', { class: 'reports__fields' }, ...fields),
      problem,
      h('button', { type: 'submit', class: 'button button--primary' }, 'Run'),
    );
    resultsPane.replaceChildren();
    detailPane.replaceChildren(
      h('h2', {}, report.title),
      report.description ? h('p', { class: 'muted' }, report.description) : null,
      form,
      resultsPane,
    );
    if (state.result) drawResult(state.result);
  }

  const resultsPane = h('div', { class: 'reports__results' });

  async function run(problem) {
    const report = state.report;
    const message = missingRequired(report, state.filters);
    problem.textContent = message;
    problem.hidden = !message;
    if (message) return;
    setHash(buildHash(report.key, state.filters, report));
    state.remembered.set(report.key, state.filters);
    const token = ++runNo;
    resultsPane.replaceChildren(h('p', { class: 'muted' }, 'Running…'));
    const query = buildQuery(report, state.filters);
    let data;
    try {
      data = await ctx.api.get(BASE + '/' + encodeURIComponent(report.key) + (query ? '?' + query : ''));
    } catch (error) {
      if (!alive || token !== runNo) return;
      resultsPane.replaceChildren(h('p', { class: 'error', role: 'alert' }, messageOf(error)));
      return;
    }
    if (!alive || token !== runNo) return;
    state.result = data;
    drawResult(data);
  }

  function drawResult(data) {
    const report = state.report;
    const columns = data.columns ?? [];
    const rows = data.rows ?? [];
    const query = buildQuery(report, state.filters);
    const exportHref = (ext) => BASE + '/' + encodeURIComponent(report.key) + '.' + ext + (query ? '?' + query : '');
    const cellClass = (column) => (isNumericKind(column.kind) ? 'reports__num' : column.kind === 'date' ? 'reports__nowrap' : '');
    const table = h(
      'table',
      { class: 'reports__table' },
      h('caption', { class: 'reports__caption' }, data.title ?? report.title),
      h(
        'thead',
        {},
        h(
          'tr',
          {},
          ...columns.map((column) => h('th', { scope: 'col', class: cellClass(column) }, column.label)),
        ),
      ),
      h(
        'tbody',
        {},
        ...rows.map((row) =>
          h('tr', {}, ...columns.map((column) => h('td', { class: cellClass(column) }, formatCell(row[column.key], column.kind)))),
        ),
        rows.length === 0
          ? h('tr', {}, h('td', { colspan: String(Math.max(columns.length, 1)), class: 'muted' }, 'No rows for these filters.'))
          : null,
      ),
      data.totals
        ? h(
            'tfoot',
            {},
            h(
              'tr',
              { class: 'reports__totals' },
              ...columns.map((column, i) =>
                h(
                  'th',
                  { scope: i === 0 ? 'row' : null, class: cellClass(column) },
                  i === 0 && (data.totals[column.key] === undefined || data.totals[column.key] === null)
                    ? 'Total'
                    : formatCell(data.totals[column.key], column.kind),
                ),
              ),
            ),
          )
        : null,
    );
    resultsPane.replaceChildren(
      h(
        'div',
        { class: 'reports__result-head' },
        data.filters_text ? h('p', { class: 'muted' }, data.filters_text) : null,
        h(
          'div',
          { class: 'reports__exports' },
          h('a', { class: 'button', href: exportHref('csv'), download: '' }, 'Export CSV'),
          h('a', { class: 'button', href: exportHref('pdf'), download: '' }, 'Export PDF'),
        ),
      ),
      h('div', { class: 'reports__scroll' }, table),
      (data.notes ?? []).length > 0
        ? h('ul', { class: 'reports__notes muted' }, ...data.notes.map((note) => h('li', {}, note)))
        : null,
    );
  }

  // ---- Load ----

  setTabs();
  body.replaceChildren(h('p', { class: 'muted' }, 'Loading reports…'));
  if (state.tab === 'accounting') {
    draw();
  }
  try {
    state.catalog = await ctx.api.get(BASE);
  } catch (error) {
    if (!alive) return;
    body.replaceChildren(h('p', { class: 'error', role: 'alert' }, messageOf(error)));
    return;
  }
  if (!alive) return;
  if (state.tab === 'accounting') return;
  const wanted = state.catalog.find((r) => r.key === initial.key);
  if (wanted) {
    state.report = wanted;
    state.filters = mergeFilters(wanted, initial.filters);
  }
  draw();
}
