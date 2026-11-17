// Dashboard: the landing page. One GET /api/dashboard draws the tiles this user may see, in a
// responsive grid. Pure logic lives in ../dashboard/dashboard-model.js.

import { ensureStylesheet, h } from '../ui.js';
import {
  BUCKETS,
  TILES,
  agingBar,
  countText,
  hoursText,
  longDay,
  moneyWhole,
  percentText,
  periodText,
  stateLabel,
  text,
  tileOrder,
  trackedText,
  verificationBadge,
} from '../dashboard/dashboard-model.js';

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

function errorMessage(error, fallback) {
  return text(error?.message, fallback);
}

function link(href, label) {
  return h('a', { href, class: 'dashboard__link' }, label);
}

function stat(label, value) {
  return h(
    'div',
    { class: 'dashboard__stat' },
    h('span', { class: 'dashboard__stat-label' }, label),
    h('span', { class: 'dashboard__stat-value' }, value),
  );
}

function empty(message) {
  return h('p', { class: 'muted dashboard__empty' }, message);
}

function list(items) {
  return h('ul', { class: 'dashboard__list' }, items);
}

function arr(value) {
  return Array.isArray(value) ? value : [];
}

// ---- Tiles ----

const BUCKET_TONES = ['b1', 'b2', 'b3', 'b4', 'b5'];

function toneOf(bucket) {
  return BUCKET_TONES[Math.max(0, BUCKETS.indexOf(bucket))];
}

function arAging(data) {
  const rows = agingBar(data?.buckets);
  const any = rows.some((row) => row.pct > 0);
  const summary = rows.map((row) => row.label + ' ' + moneyWhole(row.amount)).join(', ');
  const bar = h(
    'div',
    { class: 'dashboard__bar', role: 'img', 'aria-label': 'A/R by age: ' + summary },
    rows
      .filter((row) => row.pct > 0)
      .map((row) =>
        h('span', {
          class: 'dashboard__segment dashboard__segment--' + toneOf(row.bucket),
          style: 'width: ' + row.pct + '%',
          title: row.label + ': ' + moneyWhole(row.amount),
        }),
      ),
  );
  const legend = h(
    'table',
    { class: 'dashboard__table' },
    h('caption', { class: 'visually-hidden' }, 'Receivables by age'),
    h(
      'thead',
      {},
      h(
        'tr',
        {},
        h('th', { scope: 'col' }, 'Age'),
        h('th', { scope: 'col', class: 'dashboard__num' }, 'Amount'),
        h('th', { scope: 'col', class: 'dashboard__num' }, 'Invoices'),
      ),
    ),
    h(
      'tbody',
      {},
      rows.map((row) =>
        h(
          'tr',
          {},
          h(
            'th',
            { scope: 'row' },
            h('span', {
              class: 'dashboard__swatch dashboard__swatch--' + toneOf(row.bucket),
              'aria-hidden': 'true',
            }),
            row.label,
          ),
          h('td', { class: 'dashboard__num' }, moneyWhole(row.amount)),
          h('td', { class: 'dashboard__num' }, String(row.count)),
        ),
      ),
    ),
  );
  return [
    h(
      'div',
      { class: 'dashboard__stats' },
      stat('Total owed', moneyWhole(data?.total)),
      stat('Overdue', moneyWhole(data?.overdue_total)),
    ),
    any ? bar : empty('Nothing is owed to the firm.'),
    legend,
  ];
}

function unbilled(data) {
  const people = arr(data?.by_timekeeper);
  const out = [
    h(
      'div',
      { class: 'dashboard__stats' },
      stat('Ready to bill', moneyWhole(data?.amount)),
      stat('Hours', hoursText(data?.minutes)),
    ),
  ];
  const oldest = longDay(data?.oldest_entry_date);
  if (oldest) out.push(h('p', { class: 'muted' }, 'Oldest entry: ' + oldest));
  out.push(h('p', { class: 'muted dashboard__tracked' }, trackedText(data?.tracked_minutes)));
  if (!people.length) {
    out.push(empty('No time ready to bill.'));
    return out;
  }
  out.push(
    h(
      'table',
      { class: 'dashboard__table' },
      h('caption', { class: 'visually-hidden' }, 'Top timekeepers by unbilled time'),
      h(
        'thead',
        {},
        h(
          'tr',
          {},
          h('th', { scope: 'col' }, 'Timekeeper'),
          h('th', { scope: 'col', class: 'dashboard__num' }, 'Hours'),
          h('th', { scope: 'col', class: 'dashboard__num' }, 'Value'),
        ),
      ),
      h(
        'tbody',
        {},
        people.map((p) =>
          h(
            'tr',
            {},
            h('th', { scope: 'row' }, text(p?.name, 'Unnamed timekeeper')),
            h('td', { class: 'dashboard__num' }, hoursText(p?.minutes)),
            h('td', { class: 'dashboard__num' }, moneyWhole(p?.amount)),
          ),
        ),
      ),
    ),
  );
  return out;
}

function realization(data) {
  const period = periodText(data?.period_from, data?.period_to);
  return [
    h(
      'div',
      { class: 'dashboard__stats' },
      stat('Billing realization', percentText(data?.billing_realization_pct)),
      stat('Collection realization', percentText(data?.collection_realization_pct)),
    ),
    h(
      'p',
      { class: 'muted' },
      'Standard value ' + moneyWhole(data?.standard_value) + ', billed ' + moneyWhole(data?.billed) +
        ', collected ' + moneyWhole(data?.collected) + '.',
    ),
    period ? h('p', { class: 'muted' }, 'Period: ' + period) : null,
  ];
}

function trust(data) {
  const accounts = arr(data?.accounts);
  const low = arr(data?.low_retainers);
  const pending = Number.isInteger(data?.pending_approvals) ? data.pending_approvals : 0;
  const pendingLine = pending
    ? h('p', {}, link('#/trust/approvals', countText(pending, 'request') + ' waiting for approval'))
    : empty('No requests waiting for approval.');
  return [
    h('div', { class: 'dashboard__stats' }, stat('Total in trust', moneyWhole(data?.total_balance))),
    accounts.length
      ? list(
          accounts.map((a) =>
            h(
              'li',
              { class: 'dashboard__row' },
              h('span', {}, text(a?.name, 'Unnamed account')),
              h('span', { class: 'dashboard__num' }, moneyWhole(a?.balance)),
            ),
          ),
        )
      : empty('No trust accounts.'),
    h('h3', { class: 'dashboard__subhead' }, 'Low retainers'),
    low.length
      ? list(
          low.map((r) => {
            const label = [text(r?.matter_number), text(r?.client_name)].filter(Boolean).join(' · ');
            const detail = moneyWhole(r?.cleared_balance) + ' cleared, minimum ' + moneyWhole(r?.minimum);
            const id = text(r?.matter_id);
            return h(
              'li',
              { class: 'dashboard__row' },
              id ? link('#/matters/' + encodeURIComponent(id) + '/trust', label || 'Matter') : label,
              h('span', { class: 'dashboard__num' }, detail),
            );
          }),
        )
      : empty('No retainers are below their minimum.'),
    pendingLine,
  ];
}

function billRun(data) {
  if (!data) return [empty('No bill run is open.')];
  const states = arr(data.by_state);
  const period = text(data.period);
  return [
    h(
      'div',
      { class: 'dashboard__stats' },
      stat('Status', stateLabel(data.status)),
      stat('Pre-bills total', moneyWhole(data.prebills_total)),
    ),
    period ? h('p', { class: 'muted' }, 'Period: ' + period) : null,
    states.length
      ? list(
          states.map((s) =>
            h(
              'li',
              { class: 'dashboard__row' },
              h('span', {}, stateLabel(s?.state)),
              h('span', { class: 'dashboard__num' }, String(Number.isInteger(s?.count) ? s.count : 0)),
            ),
          ),
        )
      : empty('No pre-bills in this run yet.'),
  ];
}

function deadlineList(items, emptyText) {
  if (!items.length) return empty(emptyText);
  return list(
    items.map((d) => {
      const badge = verificationBadge(d?.verification_status);
      const meta = [text(d?.matter_number), text(d?.assigned_to_name)].filter(Boolean).join(' · ');
      return h(
        'li',
        { class: 'dashboard__deadline' },
        h('span', { class: 'dashboard__date' }, longDay(d?.due_date, 'No date')),
        h('span', { class: 'dashboard__deadline-title' }, text(d?.title, '(untitled deadline)')),
        meta ? h('span', { class: 'muted dashboard__meta' }, meta) : null,
        h('span', { class: 'pill pill--' + badge.tone }, badge.label),
      );
    }),
  );
}

function deadlines(data) {
  return [
    h('h3', { class: 'dashboard__subhead' }, 'Overdue'),
    deadlineList(arr(data?.overdue), 'No overdue deadlines.'),
    h('h3', { class: 'dashboard__subhead' }, 'Next 7 days'),
    deadlineList(arr(data?.next_7_days), 'No deadlines in the next 7 days.'),
  ];
}

function conflicts(data) {
  const hits = Number.isInteger(data?.unresolved_hits) ? data.unresolved_hits : 0;
  const prospects = arr(data?.prospects);
  return [
    h('div', { class: 'dashboard__stats' }, stat('Unresolved hits', String(hits))),
    prospects.length
      ? list(
          prospects.map((p) =>
            h(
              'li',
              { class: 'dashboard__row' },
              h('span', {}, text(p?.name, 'Unnamed prospect')),
              h(
                'span',
                { class: 'muted' },
                [stateLabel(p?.status), countText(p?.open_hits, 'open hit')].join(' · '),
              ),
            ),
          ),
        )
      : empty('No prospects with open conflict hits.'),
  ];
}

function portal(data) {
  const recent = arr(data?.recent);
  const pending = Number.isInteger(data?.pending_checkouts) ? data.pending_checkouts : 0;
  return [
    h('div', { class: 'dashboard__stats' }, stat('Pending checkouts', String(pending))),
    recent.length
      ? list(
          recent.map((r) =>
            h(
              'li',
              { class: 'dashboard__row' },
              h(
                'span',
                {},
                [text(r?.client_name), text(r?.label)].filter(Boolean).join(': ') || 'Portal activity',
              ),
              h('span', { class: 'muted' }, longDay(r?.occurred_at)),
            ),
          ),
        )
      : empty('No recent portal activity.'),
  ];
}

function myDay(data) {
  const timer = data?.running_timer;
  const suggestions = Number.isInteger(data?.open_suggestions) ? data.open_suggestions : 0;
  let timerLine;
  if (timer) {
    const matter = text(timer.matter_number, 'a matter');
    const started = text(timer.started_at);
    const time = /T(\d{2}:\d{2})/.exec(started)?.[1];
    timerLine = h('p', {}, 'Timer running on ' + matter + (time ? ' since ' + time : '') + '.');
  } else {
    timerLine = empty('No timer running.');
  }
  return [
    h(
      'div',
      { class: 'dashboard__stats' },
      stat('Draft today', hoursText(data?.draft_minutes_today)),
      stat('Draft yesterday', hoursText(data?.draft_minutes_yesterday)),
      stat('Open suggestions', String(suggestions)),
    ),
    timerLine,
  ];
}

const DRAWERS = {
  ar_aging: arAging,
  unbilled,
  realization,
  trust,
  bill_run: billRun,
  deadlines,
  conflicts,
  portal,
  my_day: myDay,
};

function tile(key, data) {
  const info = TILES[key];
  const headingId = 'dashboard-tile-' + key;
  let content;
  try {
    content = DRAWERS[key](data);
  } catch (error) {
    console.error('Could not draw the tile ' + key, error);
    content = [h('p', { class: 'error' }, 'This tile could not be shown.')];
  }
  return h(
    'section',
    { class: 'card dashboard__tile dashboard__tile--' + key, 'aria-labelledby': headingId },
    h(
      'div',
      { class: 'dashboard__tile-head' },
      h('h2', { id: headingId, class: 'dashboard__tile-title' }, info.title),
      h(
        'a',
        { href: info.href, class: 'dashboard__view', 'aria-label': 'View ' + info.title },
        'View',
      ),
    ),
    h('p', { class: 'muted dashboard__explain' }, info.explain),
    content,
  );
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/dashboard.css');
  let alive = true;
  cleanup = () => {
    alive = false;
  };

  const body = h('div', { class: 'dashboard__body' }, h('p', { class: 'muted' }, 'Loading…'));
  const root = h('div', { class: 'dashboard' }, h('h1', { class: 'dashboard__title' }, 'Dashboard'), body);
  container.replaceChildren(root);

  let data;
  try {
    data = await ctx.api.get('/api/dashboard');
  } catch (error) {
    if (!alive) return;
    body.replaceChildren(
      h('p', { class: 'error', role: 'alert' }, errorMessage(error, 'Could not load the dashboard.')),
    );
    return;
  }
  if (!alive) return;

  const tiles = data?.tiles && typeof data.tiles === 'object' ? data.tiles : {};
  const keys = tileOrder(tiles, ctx.me?.permissions ?? []);
  const asOf = longDay(data?.as_of);
  const firm = text(data?.firm_name);
  const note = [firm, asOf ? 'As of ' + asOf : ''].filter(Boolean).join(' · ');
  body.replaceChildren(
    note ? h('p', { class: 'muted dashboard__asof' }, note) : null,
    keys.length
      ? h('div', { class: 'dashboard__grid' }, keys.map((key) => tile(key, tiles[key])))
      : h('p', { class: 'muted' }, 'There is nothing on the dashboard for your role yet.'),
  );
}
