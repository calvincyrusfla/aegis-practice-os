// Matters: a searchable list and the matter page with Overview, Time, Billing, Trust, Deadlines, Emails and
// Settlements tabs. Pure logic lives in ../matters/matters-model.js. The hash holds the filters, the sort
// and the tab; changes to it are written with replaceState so the screen does not redraw.

import { debounce, ensureStylesheet, h, localIsoDate } from '../ui.js';
import {
  DEFAULT_FILTERS,
  MATTER_TABS,
  NO_ACCESS,
  NO_MATTER,
  STATUS_OPTIONS,
  TAB_IDS,
  TIME_STATUS_OPTIONS,
  arrangementLabel,
  dayLabel,
  daysLabel,
  defaultRange,
  errorKind,
  listHash,
  listQuery,
  matterHash,
  minutesOrBlank,
  moneyOrBlank,
  nextSort,
  parseMattersHash,
  responsibleOptions,
  sortMatters,
  statusLabel,
  text,
  timeQuery,
  titleCase,
  visibleColumns,
} from '../matters/matters-model.js';

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

function errorMessage(error, fallback) {
  return text(error?.message, fallback);
}

function errorP(error, fallback) {
  return h('p', { class: 'error', role: 'alert' }, errorMessage(error, fallback));
}

function disposeHandle(handle) {
  try {
    if (handle && typeof handle.dispose === 'function') handle.dispose();
  } catch (error) {
    console.error('Could not close the panel', error);
  }
}

function replaceHash(wanted) {
  if (typeof window === 'undefined' || !window.history || !window.history.replaceState) return;
  if (window.location.hash !== wanted) window.history.replaceState(null, '', wanted);
}

function cell(value, numeric = false) {
  return h('td', { class: numeric ? 'matters__num' : null }, value);
}

function headCell(head, numeric) {
  return h('th', { scope: 'col', class: numeric ? 'matters__num' : null }, head);
}

function table(label, heads, rows, numeric = []) {
  const head = h('tr', {}, heads.map((name, i) => headCell(name, numeric.includes(i))));
  return h(
    'div',
    { class: 'matters__scroll' },
    h('table', { class: 'matters__table', 'aria-label': label }, h('thead', {}, head), h('tbody', {}, rows)),
  );
}

function activate(open) {
  return (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    open();
  };
}

function list(value) {
  return Array.isArray(value) ? value.map((v) => text(v)).filter(Boolean).join(', ') : '';
}

function rowsOf(data, key) {
  if (Array.isArray(data)) return data;
  return Array.isArray(data?.[key]) ? data[key] : [];
}

function sentLabel(value) {
  return dayLabel(text(value).slice(0, 10));
}

function tile(name, value) {
  return h(
    'div',
    { class: 'matters__tile' },
    h('div', { class: 'matters__tile-value' }, value || '—'),
    h('div', { class: 'matters__tile-label' }, name),
  );
}

// Each item is [name, money] or [name, text, 'text'] for a value that is already worded.
function tiles(items) {
  const shownValue = ([, value, kind]) => (kind === 'text' ? text(value) : moneyOrBlank(value));
  const shown = items.filter((item) => shownValue(item) !== '');
  if (shown.length === 0) return null;
  const items_ = shown.map((item) => tile(item[0], shownValue(item)));
  return h('div', { class: 'matters__tiles' }, items_);
}

function pairs(items) {
  const shown = items.filter(([, value]) => text(value) !== '');
  if (shown.length === 0) return h('p', { class: 'muted' }, 'Nothing recorded.');
  const parts = shown.flatMap(([name, value]) => [h('dt', {}, name), h('dd', {}, text(value))]);
  return h('dl', { class: 'matters__facts' }, parts);
}

// Only hourly and hybrid matters have unbilled value; time on the others is tracked, not billed by the hour.
const HOURLY_ARRANGEMENTS = new Set(['HOURLY', 'HYBRID']);

function billedHourly(arrangement) {
  return HOURLY_ARRANGEMENTS.has(text(arrangement).toUpperCase());
}

function trackedLabel(minutes) {
  return 'Tracked ' + (minutesOrBlank(minutes) || '0.00') + ' h';
}

function field(id, name, control) {
  return h('div', { class: 'matters__field' }, h('label', { for: id }, name), control);
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/matters.css');
  const route = parseMattersHash(typeof window !== 'undefined' ? window.location.hash : '');
  let alive = true;
  let loadNo = 0;
  let handle = null;
  const timers = [];
  cleanup = () => {
    alive = false;
    loadNo += 1;
    for (const timer of timers) timer.cancel();
    disposeHandle(handle);
    handle = null;
  };
  const root = h('div', { class: 'matters' });
  container.replaceChildren(root);
  if (route.kind === 'matter') await renderMatter(route);
  else await renderList(route);

  // ---- List ----

  async function renderList(start) {
    const filterState = { ...DEFAULT_FILTERS, ...start.filters };
    const state = { filters: filterState, sort: start.sort, rows: [], areas: [] };
    const known = { areas: new Set(), people: new Map() };
    const search = h('input', {
      type: 'search',
      id: 'matters-search',
      class: 'matters__search',
      value: state.filters.q,
      placeholder: 'Number, title or client',
    });
    const statusOptions = STATUS_OPTIONS.map(([id, name]) =>
      h('option', { value: id, selected: id === state.filters.status }, name),
    );
    const status = h(
      'select',
      { id: 'matters-status', onchange: (e) => change({ status: e.target.value }) },
      statusOptions,
    );
    const area = h('select', { id: 'matters-area', onchange: (e) => change({ area: e.target.value }) });
    const resp = h('select', {
      id: 'matters-resp',
      onchange: (e) => change({ resp: e.target.value, mine: false }),
    });
    const mine = h('input', {
      type: 'checkbox',
      id: 'matters-mine',
      checked: state.filters.mine,
      onchange: (e) => change({ mine: Boolean(e.target.checked) }),
    });
    const filters = h(
      'div',
      { class: 'matters__filters', role: 'search' },
      field('matters-search', 'Search', search),
      field('matters-status', 'Status', status),
      field('matters-area', 'Practice area', area),
      field('matters-resp', 'Responsible', resp),
      h(
        'div',
        { class: 'matters__field matters__field--check' },
        mine,
        h('label', { for: 'matters-mine' }, 'Mine'),
      ),
    );
    const results = h('div', { class: 'matters__results', 'aria-live': 'polite' });
    root.replaceChildren(h('h1', { class: 'matters__title' }, 'Matters'), filters, results);

    const debounced = debounce(() => change({ q: search.value.trim() }), 300);
    timers.push(debounced);
    search.addEventListener('input', debounced);
    search.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter') return;
      debounced.cancel();
      change({ q: search.value.trim() });
    });

    function fillSelects() {
      for (const a of state.areas) known.areas.add(a);
      if (state.filters.area) known.areas.add(state.filters.area);
      for (const [id, name] of responsibleOptions(state.rows)) known.people.set(id, name);
      const areas = [...known.areas].sort((a, b) => a.localeCompare(b));
      area.replaceChildren(
        h('option', { value: '' }, 'All practice areas'),
        areas.map((a) => h('option', { value: a, selected: a === state.filters.area }, a)),
      );
      const people = [...known.people.entries()].sort((a, b) => a[1].localeCompare(b[1]));
      const wanted = state.filters.resp;
      const unknown = wanted && !known.people.has(wanted);
      const extra = unknown ? h('option', { value: wanted, selected: true }, 'Selected user') : null;
      resp.replaceChildren(
        h('option', { value: '' }, 'Anyone'),
        people.map(([id, name]) => h('option', { value: id, selected: id === wanted }, name)),
        extra,
      );
      resp.disabled = state.filters.mine;
    }

    function change(patch) {
      state.filters = { ...state.filters, ...patch };
      mine.checked = state.filters.mine;
      replaceHash(listHash(state.filters, state.sort));
      load();
    }

    function sortBy(key) {
      state.sort = nextSort(state.sort, key);
      replaceHash(listHash(state.filters, state.sort));
      draw();
    }

    async function load() {
      const token = ++loadNo;
      results.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
      let data;
      try {
        data = await ctx.api.get('/api/matters' + listQuery(state.filters));
      } catch (error) {
        if (!alive || token !== loadNo) return;
        if (errorKind(error) === 'forbidden') results.replaceChildren(h('p', { class: 'muted' }, NO_ACCESS));
        else results.replaceChildren(errorP(error, 'Could not load the matters.'));
        return;
      }
      if (!alive || token !== loadNo) return;
      state.rows = Array.isArray(data?.matters) ? data.matters : [];
      const areas = Array.isArray(data?.practice_areas) ? data.practice_areas : [];
      state.areas = areas.map((a) => text(a)).filter(Boolean);
      fillSelects();
      draw();
    }

    function sortHead(column) {
      const active = state.sort.key === column.key;
      const ascending = state.sort.dir === 'asc';
      const arrow = active ? (ascending ? ' ▲' : ' ▼') : '';
      const sortState = active ? (ascending ? 'ascending' : 'descending') : 'none';
      const button = h(
        'button',
        {
          type: 'button',
          class: 'matters__sort',
          'aria-label': 'Sort by ' + column.label,
          onclick: () => sortBy(column.key),
        },
        column.label + arrow,
      );
      const numeric = column.kind === 'money';
      const cls = numeric ? 'matters__num' : null;
      return h('th', { scope: 'col', 'aria-sort': sortState, class: cls }, button);
    }

    function rowCells(row, columns) {
      return columns.map((column) => {
        const value = row?.[column.key];
        if (column.key === 'matter_number') {
          const link = h(
            'a',
            { class: 'matters__mono', href: matterHash(text(row?.matter_id)) },
            text(value, '(no number)'),
          );
          return cell(link);
        }
        if (column.key === 'unbilled_amount' && !billedHourly(row?.billing_arrangement)) {
          return cell(h('span', { class: 'muted' }, trackedLabel(row?.tracked_minutes)), true);
        }
        if (column.kind === 'money') return cell(moneyOrBlank(value), true);
        if (column.kind === 'date') {
          const when = dayLabel(value);
          const title = text(row?.next_deadline_title);
          const sub = when && title ? h('span', { class: 'muted matters__sub' }, title) : null;
          return cell(when ? [when, sub] : '');
        }
        return cell(text(value));
      });
    }

    function draw() {
      if (state.rows.length === 0) {
        results.replaceChildren(h('p', { class: 'muted' }, 'No matters match these filters.'));
        return;
      }
      const columns = visibleColumns(state.rows);
      const sorted = sortMatters(state.rows, state.sort.key, state.sort.dir);
      const count = state.rows.length + (state.rows.length === 1 ? ' matter' : ' matters');
      results.replaceChildren(
        h('p', { class: 'muted matters__count' }, count),
        h(
          'div',
          { class: 'matters__scroll' },
          h(
            'table',
            { class: 'matters__table', 'aria-label': 'Matters' },
            h('thead', {}, h('tr', {}, columns.map((c) => sortHead(c)))),
            h('tbody', {}, sorted.map((row) => h('tr', {}, rowCells(row, columns)))),
          ),
        ),
      );
    }

    fillSelects();
    await load();
  }

  // ---- Matter page ----

  async function renderMatter(start) {
    const state = { tab: start.tab };
    const backLink = () => h('p', {}, h('a', { href: listHash() }, '← All matters'));
    root.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    const token = ++loadNo;
    let detail;
    try {
      detail = await ctx.api.get('/api/matters/' + encodeURIComponent(start.id));
    } catch (error) {
      if (!alive || token !== loadNo) return;
      const kind = errorKind(error);
      const note =
        kind === 'other'
          ? errorP(error, 'Could not load this matter.')
          : h('p', { class: 'muted', role: 'alert' }, NO_MATTER);
      root.replaceChildren(backLink(), note);
      return;
    }
    if (!alive || token !== loadNo) return;
    const id = text(detail?.matter_id, start.id);
    const base = '/api/matters/' + encodeURIComponent(id);

    const buttons = MATTER_TABS.map(([tab, name]) =>
      h(
        'button',
        {
          type: 'button',
          role: 'tab',
          id: 'matters-tab-' + tab,
          class: 'matters__tab',
          'aria-controls': 'matters-panel',
          onclick: () => switchTab(tab),
        },
        name,
      ),
    );
    const tabs = h('div', { class: 'matters__tabs', role: 'tablist', 'aria-label': 'Matter' }, buttons);
    tabs.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      const index = Math.max(0, TAB_IDS.indexOf(state.tab));
      const step = event.key === 'ArrowRight' ? 1 : TAB_IDS.length - 1;
      const next = (index + step) % TAB_IDS.length;
      switchTab(TAB_IDS[next]);
      buttons[next].focus();
    });
    const panel = h('div', { class: 'matters__panel', role: 'tabpanel', id: 'matters-panel' });
    root.replaceChildren(backLink(), header(), tabs, panel);

    function header() {
      const facts = [
        ['Client', detail?.client_name],
        ['Practice area', detail?.practice_area],
        ['Arrangement', arrangementLabel(detail?.billing_arrangement)],
        ['Responsible', detail?.responsible_attorney_name],
      ];
      const shown = facts.filter(([, value]) => text(value) !== '');
      const parts = shown.flatMap(([name, value]) => [h('dt', {}, name), h('dd', {}, text(value))]);
      const number = h('span', { class: 'matters__mono' }, text(detail?.matter_number));
      const statusClass = 'pill matters__pill matters__pill--' + text(detail?.status).toLowerCase();
      return h(
        'div',
        { class: 'matters__header' },
        h('h1', { class: 'matters__title' }, number, ' ', text(detail?.title, '(untitled matter)')),
        text(detail?.status) ? h('span', { class: statusClass }, statusLabel(detail?.status)) : null,
        h('dl', { class: 'matters__facts' }, parts),
      );
    }

    function drawTabs() {
      MATTER_TABS.forEach(([tab], i) => {
        const selected = state.tab === tab;
        buttons[i].setAttribute('aria-selected', String(selected));
        buttons[i].tabIndex = selected ? 0 : -1;
        buttons[i].classList.toggle('matters__tab--active', selected);
        if (selected) panel.setAttribute('aria-labelledby', buttons[i].id);
      });
    }

    function switchTab(tab) {
      state.tab = TAB_IDS.includes(tab) ? tab : 'overview';
      replaceHash(matterHash(id, state.tab));
      drawTabs();
      showTab();
    }

    function denied() {
      return h('p', { class: 'muted', role: 'status' }, NO_ACCESS);
    }

    async function fetchInto(path, fallback, draw) {
      const tabToken = ++loadNo;
      disposeHandle(handle);
      handle = null;
      panel.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
      let data;
      try {
        data = await ctx.api.get(path);
      } catch (error) {
        if (!alive || tabToken !== loadNo) return;
        panel.replaceChildren(errorKind(error) === 'forbidden' ? denied() : errorP(error, fallback));
        return;
      }
      if (!alive || tabToken !== loadNo) return;
      draw(data);
    }

    const TABS_SHOWN = {
      time: () => showTime(),
      billing: () => showBilling(),
      trust: () => showTrust(),
      deadlines: () => showDeadlines(),
      emails: () => showEmails(),
      settlements: () => showSettlements(),
    };

    function showTab() {
      const work = TABS_SHOWN[state.tab];
      if (!work) {
        loadNo += 1;
        disposeHandle(handle);
        handle = null;
        panel.replaceChildren(overview());
        return;
      }
      Promise.resolve(work()).catch((error) => {
        if (alive) panel.replaceChildren(errorP(error, 'Could not show this tab.'));
      });
    }

    // Overview

    function section(name, ...content) {
      const heading = 'matters-h-' + name.toLowerCase().replace(/\W+/g, '-');
      return h('section', { 'aria-labelledby': heading }, h('h2', { id: heading }, name), content);
    }

    function overview() {
      const t = detail?.totals ?? {};
      const team = Array.isArray(detail?.team) ? detail.team : [];
      const parties = Array.isArray(detail?.parties) ? detail.parties : [];
      const terms = detail?.billing_terms ?? {};
      const counts = detail?.counts ?? {};
      const percent = text(detail?.contingency_percent);
      const days = Number(terms.payment_terms_days);
      const payers = Number(terms.split_payers_count);
      const teamRows = team.map((m) =>
        h('tr', {}, cell(text(m?.name)), cell(titleCase(m?.team_role)), cell(moneyOrBlank(m?.rate), true)),
      );
      const partyRows = parties.map((p) => h('tr', {}, cell(text(p?.name)), cell(titleCase(p?.role))));
      return h(
        'div',
        { class: 'matters__overview' },
        tiles([
          ['Billed to date', t.billed_to_date],
          ['Collected to date', t.collected_to_date],
          ['Written off', t.written_off],
          billedHourly(detail?.billing_arrangement)
            ? ['Unbilled', t.unbilled_amount]
            : ['Not billed by the hour', trackedLabel(detail?.tracked_minutes), 'text'],
          ['A/R balance', t.ar_balance],
          ['A/R overdue', t.ar_overdue],
          ['Trust balance', t.trust_balance],
          ['Trust cleared', t.trust_cleared_balance],
          ['Trust minimum', t.trust_minimum],
        ]),
        section(
          'Team',
          team.length
            ? table('Team', ['Name', 'Role', 'Rate'], teamRows, [2])
            : h('p', { class: 'muted' }, 'No team members yet.'),
        ),
        section(
          'Parties',
          parties.length
            ? table('Parties', ['Name', 'Role'], partyRows)
            : h('p', { class: 'muted' }, 'No parties recorded.'),
        ),
        section(
          'Billing terms',
          pairs([
            ['Arrangement', arrangementLabel(terms.arrangement ?? detail?.billing_arrangement)],
            ['Rates from', titleCase(terms.rates_source)],
            ['Payment terms', days > 0 ? days + ' days' : ''],
            ['Split payers', payers > 0 ? payers : ''],
            ['Fee cap', moneyOrBlank(detail?.fee_cap_amount)],
            ['Contingency', percent ? percent + '%' : ''],
            ['Claim number', detail?.claim_number],
            ['Opened', dayLabel(detail?.opened_date)],
            ['Closed', dayLabel(detail?.closed_date)],
          ]),
        ),
        section(
          'At a glance',
          pairs([
            ['Open deadlines', counts.open_deadlines ?? ''],
            ['Filed emails', counts.filed_emails ?? ''],
            ['Open invoices', counts.open_invoices ?? ''],
            ['Settlements', counts.settlements ?? ''],
          ]),
        ),
      );
    }

    // Time

    const timeState = { range: defaultRange(localIsoDate()), status: 'ALL' };

    function showTime() {
      const query = timeQuery(timeState.range, timeState.status);
      return fetchInto(base + '/time' + query, 'Could not load the time entries.', drawTime);
    }

    function dateField(idName, name, key) {
      const input = h('input', {
        type: 'date',
        id: idName,
        value: timeState.range[key],
        onchange: (e) => {
          timeState.range = { ...timeState.range, [key]: e.target.value };
          showTab();
        },
      });
      return field(idName, name, input);
    }

    function timeFilters() {
      const options = TIME_STATUS_OPTIONS.map(([v, n]) =>
        h('option', { value: v, selected: v === timeState.status }, n),
      );
      const select = h(
        'select',
        {
          id: 'matters-time-status',
          onchange: (e) => {
            timeState.status = e.target.value;
            showTab();
          },
        },
        options,
      );
      return h(
        'div',
        { class: 'matters__filters' },
        dateField('matters-time-from', 'From', 'from'),
        dateField('matters-time-to', 'To', 'to'),
        field('matters-time-status', 'Status', select),
      );
    }

    function drawTime(data) {
      const entries = rowsOf(data, 'entries');
      const totals = data?.totals ?? {};
      const hours = minutesOrBlank(Number(totals.minutes));
      const parts = [hours ? hours + ' hours' : '', moneyOrBlank(totals.amount)];
      const summary = parts.filter(Boolean).join(' · ');
      const heads = ['Date', 'Timekeeper', 'Hours', 'Narrative', 'Status', 'Rate', 'Amount', 'Invoice'];
      const rows = entries.map((e) =>
        h(
          'tr',
          {},
          cell(dayLabel(e?.entry_date)),
          cell(text(e?.timekeeper_name)),
          cell(minutesOrBlank(Number(e?.billable_minutes ?? e?.minutes)), true),
          cell(text(e?.narrative)),
          cell(titleCase(e?.status)),
          cell(moneyOrBlank(e?.rate), true),
          cell(moneyOrBlank(e?.amount), true),
          cell(text(e?.invoice_number)),
        ),
      );
      panel.replaceChildren(
        timeFilters(),
        entries.length
          ? table('Time entries', heads, rows, [2, 5, 6])
          : h('p', { class: 'muted' }, 'No time entries match these filters.'),
        summary ? h('p', { class: 'matters__totals' }, 'Total: ' + summary) : null,
      );
    }

    // Billing

    function showBilling() {
      return fetchInto(base + '/invoices', 'Could not load the invoices.', (data) => {
        const invoices = rowsOf(data, 'invoices');
        if (invoices.length === 0) {
          panel.replaceChildren(h('p', { class: 'muted' }, 'No invoices for this matter yet.'));
          return;
        }
        const heads = [
          'Invoice', 'Date', 'Due', 'Total', 'Paid', 'Adjusted', 'Balance', 'Status', 'Past due',
        ];
        const rows = invoices.map((inv) => {
          const link = h(
            'a',
            { class: 'matters__mono', href: '#/billing', title: 'Open Billing' },
            text(inv?.invoice_number, '(draft)'),
          );
          return h(
            'tr',
            {},
            cell(link),
            cell(dayLabel(inv?.invoice_date)),
            cell(dayLabel(inv?.due_date)),
            cell(moneyOrBlank(inv?.total), true),
            cell(moneyOrBlank(inv?.paid), true),
            cell(moneyOrBlank(inv?.adjusted), true),
            cell(moneyOrBlank(inv?.balance), true),
            cell(titleCase(inv?.status)),
            cell(daysLabel(inv?.days_past_due)),
          );
        });
        const total = moneyOrBlank(data?.totals?.balance);
        panel.replaceChildren(
          table('Invoices', heads, rows, [3, 4, 5, 6]),
          total ? h('p', { class: 'matters__totals' }, 'Balance: ' + total) : null,
        );
      });
    }

    // Trust

    function showTrust() {
      const path = '/api/trust/matters/' + encodeURIComponent(id) + '/ledger';
      return fetchInto(path, 'Could not load the trust ledger.', (data) => {
        const entries = rowsOf(data, 'entries');
        const heads = ['Date', 'Type', 'Payor or payee', 'Memo', 'Amount', 'Balance', 'Cleared'];
        const rows = entries.map((e) => {
          const expected = dayLabel(e?.expected_cleared);
          const cleared = dayLabel(e?.cleared) || (expected ? 'Expected ' + expected : '');
          return h(
            'tr',
            {},
            cell(dayLabel(e?.transaction_date)),
            cell(titleCase(e?.entry_type)),
            cell(text(e?.payor_payee)),
            cell(text(e?.memo)),
            cell(moneyOrBlank(e?.amount), true),
            cell(moneyOrBlank(e?.running_balance), true),
            cell(cleared),
          );
        });
        panel.replaceChildren(
          tiles([
            ['Balance', data?.balance],
            ['Cleared balance', data?.cleared_balance],
          ]),
          entries.length
            ? table('Trust ledger', heads, rows, [4, 5])
            : h('p', { class: 'muted' }, 'Nothing has been held in trust for this matter.'),
          h('p', {}, h('a', { href: '#/trust' }, 'Open Trust')),
        );
      });
    }

    // Deadlines

    function showDeadlines() {
      const path = '/api/deadlines?matter_id=' + encodeURIComponent(id);
      return fetchInto(path, 'Could not load the deadlines.', (data) => {
        const deadlines = rowsOf(data, 'deadlines');
        if (deadlines.length === 0) {
          panel.replaceChildren(h('p', { class: 'muted' }, 'No deadlines for this matter.'));
          return;
        }
        const slot = h('div', { class: 'matters__detail', 'aria-live': 'polite' });
        const rows = deadlines.map((d) => {
          const did = text(d?.deadline_id);
          const open = () => {
            if (did) openDeadline(did, slot);
          };
          return h(
            'tr',
            {
              class: 'matters__row',
              tabindex: '0',
              'aria-label': 'Open the deadline ' + text(d?.title, '(untitled deadline)'),
              onclick: open,
              onkeydown: activate(open),
            },
            cell(dayLabel(d?.due_date)),
            cell(text(d?.title, '(untitled deadline)')),
            cell(text(d?.assigned_to_name, 'Unassigned')),
            cell(titleCase(d?.verification)),
            cell(titleCase(d?.status)),
          );
        });
        const heads = ['Due', 'Deadline', 'Assigned to', 'Verification', 'Status'];
        panel.replaceChildren(table('Deadlines', heads, rows), slot);
      });
    }

    async function openDeadline(deadlineId, slot) {
      const myToken = ++loadNo;
      disposeHandle(handle);
      handle = null;
      slot.replaceChildren(h('p', { class: 'muted' }, 'Loading the deadline…'));
      let mod;
      try {
        mod = await import('../calendar/deadline-panel.js');
      } catch {
        mod = null;
      }
      if (!alive || myToken !== loadNo) return;
      if (!mod || typeof mod.mountDeadlinePanel !== 'function') {
        const note = 'The deadline panel could not be loaded. Reload the page to try again.';
        slot.replaceChildren(h('p', {}, note));
        return;
      }
      slot.replaceChildren();
      try {
        const mounted = await mod.mountDeadlinePanel(slot, {
          api: ctx.api,
          me: ctx.me,
          toast: ctx.toast,
          deadlineId,
          onChanged: () => {},
        });
        if (!alive || myToken !== loadNo) disposeHandle(mounted);
        else handle = mounted;
      } catch (error) {
        if (alive && myToken === loadNo) slot.replaceChildren(errorP(error, 'Could not show the deadline.'));
      }
    }

    // Emails

    function showEmails() {
      return fetchInto(base + '/emails', 'Could not load the emails.', (data) => {
        const emails = rowsOf(data, 'emails');
        if (emails.length === 0) {
          panel.replaceChildren(h('p', { class: 'muted' }, 'No emails are filed to this matter.'));
          return;
        }
        const slot = h('div', { class: 'matters__detail', 'aria-live': 'polite' });
        const rows = emails.map((m) => {
          const eid = text(m?.email_id);
          const open = () => {
            if (eid) openEmail(eid, slot);
          };
          return h(
            'tr',
            {
              class: 'matters__row',
              tabindex: '0',
              'aria-label': 'Open the email ' + text(m?.subject, '(no subject)'),
              onclick: open,
              onkeydown: activate(open),
            },
            cell(text(m?.subject, '(no subject)')),
            cell(text(m?.from_name) || text(m?.from_address)),
            cell(sentLabel(m?.sent_at)),
          );
        });
        panel.replaceChildren(table('Filed emails', ['Subject', 'From', 'Sent'], rows), slot);
      });
    }

    async function openEmail(emailId, slot) {
      const myToken = ++loadNo;
      slot.replaceChildren(h('p', { class: 'muted' }, 'Loading the email…'));
      let mail;
      try {
        mail = await ctx.api.get('/api/emails/' + encodeURIComponent(emailId));
      } catch (error) {
        if (!alive || myToken !== loadNo) return;
        const shown = errorKind(error) === 'forbidden' ? denied() : errorP(error, 'Could not load the email.');
        slot.replaceChildren(shown);
        return;
      }
      if (!alive || myToken !== loadNo) return;
      const from = [text(mail?.from_name), text(mail?.from_address)].filter(Boolean).join(' · ');
      const body = text(mail?.body_text);
      slot.replaceChildren(
        h('h2', {}, text(mail?.subject, '(no subject)')),
        pairs([
          ['From', from],
          ['To', list(mail?.to_addresses)],
          ['Cc', list(mail?.cc_addresses)],
          ['Sent', sentLabel(mail?.sent_at)],
          ['Attachments', list(mail?.attachments)],
        ]),
        body
          ? h('pre', { class: 'matters__body' }, body)
          : h('p', { class: 'muted' }, 'This email has no text.'),
      );
    }

    // Settlements

    function showSettlements() {
      const path = '/api/settlements?matter_id=' + encodeURIComponent(id);
      return fetchInto(path, 'Could not load the settlements.', (data) => {
        const statements = rowsOf(data, 'statements');
        const link = h('p', {}, h('a', { href: '#/trust/settlements' }, 'Open settlements in Trust'));
        if (statements.length === 0) {
          panel.replaceChildren(h('p', { class: 'muted' }, 'No closing statements for this matter.'), link);
          return;
        }
        const rows = statements.map((s) =>
          h(
            'tr',
            {},
            cell(sentLabel(s?.created_at)),
            cell(titleCase(s?.status)),
            cell(moneyOrBlank(s?.gross_amount), true),
            cell(moneyOrBlank(s?.fee_amount), true),
            cell(moneyOrBlank(s?.client_net), true),
          ),
        );
        const heads = ['Created', 'Status', 'Gross', 'Fee', 'Client net'];
        panel.replaceChildren(table('Closing statements', heads, rows, [2, 3, 4]), link);
      });
    }

    drawTabs();
    replaceHash(matterHash(id, state.tab));
    showTab();
  }
}
