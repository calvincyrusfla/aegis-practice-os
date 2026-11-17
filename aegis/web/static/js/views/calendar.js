// Calendar: tabs for Month, Week, Deadlines and the Sync log. Pure logic lives in
// ../calendar/calendar-model.js. The deadline panel and the add/move dialogs are separate modules loaded
// with import(), so the calendar still works when one of them is missing.

import { ensureStylesheet, firmToday, h } from '../ui.js';
import {
  RULES_LABEL,
  addDays,
  groupByDate,
  instantLabel,
  itemTimeLabel,
  itemTone,
  longDay,
  monthGrid,
  parseIso,
  shiftMonth,
  shiftWeek,
  text,
  verificationBadge,
  weekGrid,
} from '../calendar/calendar-model.js';

const TABS = [
  ['month', 'Month'],
  ['week', 'Week'],
  ['deadlines', 'Deadlines'],
  ['sync', 'Sync log'],
];
const TAB_IDS = TABS.map(([tab]) => tab);
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTH_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];
const WHEN_FILTERS = [
  ['upcoming', 'Upcoming'],
  ['overdue', 'Overdue'],
  ['completed', 'Completed'],
];
const STATUS_LABELS = { OPEN: 'Open', COMPLETE: 'Complete', CANCELLED: 'Cancelled' };
const KIND_LABELS = { DEADLINE: 'Deadline', TRIGGER: 'Trigger', EVENT: 'Event' };
const EVENT_KIND_LABELS = { HEARING: 'Hearing', MEETING: 'Meeting', CALL: 'Call', OTHER: 'Other' };
const SYNC_PAGE = 50;
const SYNC_NOTE = 'Calendar sync is simulated in the demo edition: nothing is sent.';

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

/** '#/calendar/week' -> 'week'; anything unknown -> 'month'. */
export function parseCalendarTab(hash) {
  const parts = text(hash).replace(/^#\/?/, '').split(/[/?]/);
  return parts[0] === 'calendar' && TAB_IDS.includes(parts[1]) ? parts[1] : 'month';
}

function errorMessage(error, fallback) {
  return text(error?.message, fallback);
}

function titleCase(value) {
  const raw = text(value).toLowerCase().replace(/_/g, ' ');
  return raw ? raw[0].toUpperCase() + raw.slice(1) : '';
}

/** Today in the given time zone; the firm's date from /api/me until the zone is known. */
function todayIn(timeZone) {
  const zone = text(timeZone);
  if (zone) {
    try {
      const parts = new Intl.DateTimeFormat('en-CA', {
        timeZone: zone,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
      }).formatToParts(new Date());
      const get = (type) => parts.find((p) => p.type === type)?.value ?? '';
      const iso = get('year') + '-' + get('month') + '-' + get('day');
      if (parseIso(iso)) return iso;
    } catch {
      // fall back to the firm's date from /api/me
    }
  }
  return firmToday();
}

function disposeHandle(handle) {
  try {
    if (handle && typeof handle.dispose === 'function') handle.dispose();
  } catch (error) {
    console.error('Could not close the panel', error);
  }
}

function kindLabel(kind) {
  return KIND_LABELS[text(kind).toUpperCase()] ?? titleCase(kind);
}

function pill(label, tone) {
  return h('span', { class: 'pill calendar__pill calendar__pill--' + tone }, label);
}

function badgeOf(item) {
  const badge = verificationBadge(item);
  return badge ? pill(badge.label, badge.tone) : null;
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/calendar.css');

  const hash = typeof window !== 'undefined' ? window.location.hash : '';
  const state = {
    tab: parseCalendarTab(hash),
    scope: 'mine',
    zone: '',
    rulesLabel: RULES_LABEL,
    cursor: firmToday(),
    when: 'upcoming',
    mine: false,
    unverified: false,
    syncOffset: 0,
  };
  let alive = true;
  let loadNo = 0;
  let sideNo = 0;
  let sideHandle = null;
  const can = (permission) => (ctx.me?.permissions ?? []).includes(permission);
  const today = () => todayIn(state.zone);

  const buttons = TABS.map(([tab, label]) =>
    h('button', { type: 'button', role: 'tab', id: 'calendar-tab-' + tab, class: 'calendar__tab' }, label),
  );
  const tabs = h('div', { class: 'calendar__tabs', role: 'tablist', 'aria-label': 'Calendar' }, buttons);
  const rulesBadge = pill(state.rulesLabel, 'gold');
  const addEventButton = can('manage_deadlines')
    ? h('button', { type: 'button', class: 'button', onclick: () => addEvent() }, 'Add trial date or trigger')
    : null;
  const addDeadlineButton = h(
    'button',
    {
      type: 'button',
      class: 'button button--primary',
      onclick: () => addDeadline(),
      disabled: !can('manage_deadlines'),
      title: can('manage_deadlines') ? null : 'Adding a deadline needs the manage deadlines permission.',
    },
    'Add deadline',
  );
  const header = h(
    'div',
    { class: 'calendar__header' },
    h('h1', { class: 'calendar__title' }, 'Calendar'),
    rulesBadge,
    h('div', { class: 'calendar__actions' }, addEventButton, addDeadlineButton),
  );
  const body = h('div', { class: 'calendar__body', role: 'tabpanel' });
  const side = h('aside', { class: 'calendar__side', 'aria-label': 'Details' });
  const root = h(
    'div',
    { class: 'calendar' },
    header,
    tabs,
    h('div', { class: 'calendar__layout' }, body, side),
  );
  container.replaceChildren(root);

  cleanup = () => {
    alive = false;
    loadNo += 1;
    sideNo += 1;
    disposeHandle(sideHandle);
    sideHandle = null;
  };

  buttons.forEach((button, i) => button.addEventListener('click', () => switchTab(TABS[i][0])));
  tabs.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const index = Math.max(0, TAB_IDS.indexOf(state.tab));
    const step = event.key === 'ArrowRight' ? 1 : TABS.length - 1;
    const next = (index + step) % TABS.length;
    switchTab(TAB_IDS[next]);
    buttons[next].focus();
  });

  function syncHash() {
    if (typeof window === 'undefined' || !window.history || !window.history.replaceState) return;
    const wanted = '#/calendar/' + state.tab;
    if (window.location.hash !== wanted) window.history.replaceState(null, '', wanted);
  }

  function drawTabs() {
    TABS.forEach(([tab], i) => {
      const selected = state.tab === tab;
      buttons[i].setAttribute('aria-selected', String(selected));
      buttons[i].tabIndex = selected ? 0 : -1;
      buttons[i].classList.toggle('calendar__tab--active', selected);
      if (selected) body.setAttribute('aria-labelledby', buttons[i].id);
    });
  }

  function switchTab(tab) {
    state.tab = TAB_IDS.includes(tab) ? tab : 'month';
    syncHash();
    drawTabs();
    reload(true);
  }

  function reload(showLoading = false) {
    if (!alive) return;
    if (showLoading) body.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    let work;
    if (state.tab === 'deadlines') work = showDeadlines();
    else if (state.tab === 'sync') work = showSyncLog();
    else work = showCalendar();
    Promise.resolve(work).catch((error) => {
      if (!alive) return;
      body.replaceChildren(
        h('p', { class: 'error', role: 'alert' }, errorMessage(error, 'Could not show this tab.')),
      );
    });
  }

  function showError(error, fallback) {
    body.replaceChildren(h('p', { class: 'error', role: 'alert' }, errorMessage(error, fallback)));
  }

  // ---- Month and week ----

  function rangeDays() {
    if (state.tab === 'week') return weekGrid(state.cursor, today());
    const date = parseIso(state.cursor) ?? parseIso(today());
    return monthGrid(date.getUTCFullYear(), date.getUTCMonth() + 1, today()).flat();
  }

  function periodLabel() {
    const date = parseIso(state.cursor) ?? parseIso(today());
    if (state.tab === 'week') {
      const days = weekGrid(state.cursor, today());
      return longDay(days[0].date) + ' – ' + longDay(days[6].date);
    }
    return MONTH_NAMES[date.getUTCMonth()] + ' ' + date.getUTCFullYear();
  }

  function move(delta) {
    if (delta === 0) {
      state.cursor = today();
    } else if (state.tab === 'week') {
      state.cursor = shiftWeek(state.cursor, delta);
    } else {
      const date = parseIso(state.cursor) ?? parseIso(today());
      const next = shiftMonth(date.getUTCFullYear(), date.getUTCMonth() + 1, delta);
      state.cursor = next.year + '-' + String(next.month).padStart(2, '0') + '-01';
    }
    reload(false);
  }

  async function showCalendar() {
    const token = ++loadNo;
    const days = rangeDays();
    const from = days[0].date;
    const to = days[days.length - 1].date;
    const query = '?from=' + from + '&to=' + to + '&scope=' + state.scope;
    let data;
    try {
      data = await ctx.api.get('/api/calendar' + query);
    } catch (error) {
      if (!alive || token !== loadNo) return;
      showError(error, 'Could not load the calendar.');
      return;
    }
    if (!alive || token !== loadNo) return;
    learnFirm(data);
    drawCalendar(Array.isArray(data?.items) ? data.items : []);
  }

  function learnFirm(data) {
    const zone = text(data?.firm_timezone);
    if (zone) state.zone = zone;
    state.rulesLabel = text(data?.rules_label, RULES_LABEL);
    rulesBadge.textContent = state.rulesLabel;
  }

  function toolbar() {
    const scopeButton = (scope, label) =>
      h(
        'button',
        {
          type: 'button',
          class: 'button calendar__toggle' + (state.scope === scope ? ' calendar__toggle--on' : ''),
          'aria-pressed': String(state.scope === scope),
          onclick: () => {
            if (state.scope === scope) return;
            state.scope = scope;
            reload(false);
          },
        },
        label,
      );
    return h(
      'div',
      { class: 'calendar__toolbar' },
      h(
        'div',
        { class: 'calendar__nav' },
        h('button', { type: 'button', class: 'button', onclick: () => move(-1) }, 'Previous'),
        h('button', { type: 'button', class: 'button', onclick: () => move(0) }, 'Today'),
        h('button', { type: 'button', class: 'button', onclick: () => move(1) }, 'Next'),
      ),
      h('h2', { class: 'calendar__period', 'aria-live': 'polite' }, periodLabel()),
      h(
        'div',
        { class: 'calendar__scope', role: 'group', 'aria-label': 'Whose calendar' },
        scopeButton('mine', 'Mine'),
        scopeButton('all', 'All'),
      ),
    );
  }

  function itemButton(item, dayIso) {
    const tone = itemTone(item, today());
    const title = text(item?.title, '(untitled)');
    const matter = text(item?.matter_number);
    const time = itemTimeLabel(item, state.zone);
    const label = [KIND_LABELS[item?.kind] ?? 'Item', title, time, longDay(dayIso)].join(', ');
    return h(
      'li',
      {},
      h(
        'button',
        {
          type: 'button',
          class: 'calendar__item calendar__item--' + tone,
          'aria-label': label,
          onclick: () => openItem(item),
        },
        h('span', { class: 'calendar__time' }, time),
        h('span', { class: 'calendar__item-title' }, title),
        matter ? h('span', { class: 'calendar__matter' }, matter) : null,
        badgeOf(item),
      ),
    );
  }

  function dayBox(day, items, week) {
    const list = items.length
      ? h('ul', { class: 'calendar__items' }, items.map((item) => itemButton(item, day.date)))
      : null;
    const classes = ['calendar__day'];
    if (!day.inMonth && !week) classes.push('calendar__day--outside');
    if (day.isToday) classes.push('calendar__day--today');
    if (day.isWeekend) classes.push('calendar__day--weekend');
    const heading = week ? longDay(day.date) : String(day.day);
    return h(
      'div',
      { class: classes.join(' '), role: 'gridcell', 'aria-label': longDay(day.date) },
      h('div', { class: 'calendar__day-number' }, heading),
      list,
      week && !list ? h('p', { class: 'muted calendar__empty' }, 'Nothing scheduled') : null,
    );
  }

  function drawCalendar(items) {
    const groups = groupByDate(items);
    const week = state.tab === 'week';
    const days = rangeDays();
    const rows = [];
    for (let i = 0; i < days.length; i += 7) {
      const cells = days.slice(i, i + 7).map((day) => dayBox(day, groups.get(day.date) ?? [], week));
      rows.push(h('div', { class: 'calendar__week', role: 'row' }, cells));
    }
    const head = h(
      'div',
      { class: 'calendar__weekdays', role: 'row' },
      WEEKDAYS.map((day) => h('div', { class: 'calendar__weekday', role: 'columnheader' }, day)),
    );
    const grid = h(
      'div',
      {
        class: 'calendar__grid' + (week ? ' calendar__grid--week' : ''),
        role: 'grid',
        'aria-label': periodLabel(),
      },
      week ? null : head,
      rows,
    );
    const zone = state.zone ? h('p', { class: 'muted calendar__zone' }, 'Times in ' + state.zone) : null;
    body.replaceChildren(toolbar(), grid, zone);
  }

  // ---- Deadlines ----

  function deadlineQuery() {
    const params = [];
    const now = today();
    if (state.when === 'completed') {
      params.push('status=COMPLETE');
    } else if (state.when === 'overdue') {
      params.push('status=OPEN', 'to=' + addDays(now, -1));
    } else {
      params.push('status=OPEN', 'from=' + now);
    }
    if (state.mine) params.push('assigned_to=me');
    if (state.unverified) params.push('verification=UNVERIFIED');
    return '?' + params.join('&');
  }

  async function showDeadlines() {
    const token = ++loadNo;
    await knowZone(token);
    if (!alive || token !== loadNo) return;
    let rows;
    try {
      rows = await ctx.api.get('/api/deadlines' + deadlineQuery());
    } catch (error) {
      if (!alive || token !== loadNo) return;
      body.replaceChildren(deadlineFilters(), errorParagraph(error, 'Could not load the deadlines.'));
      return;
    }
    if (!alive || token !== loadNo) return;
    drawDeadlines(Array.isArray(rows) ? rows : []);
  }

  function errorParagraph(error, fallback) {
    return h('p', { class: 'error', role: 'alert' }, errorMessage(error, fallback));
  }

  function deadlineFilters() {
    const whenButtons = WHEN_FILTERS.map(([when, label]) =>
      h(
        'button',
        {
          type: 'button',
          class: 'button calendar__toggle' + (state.when === when ? ' calendar__toggle--on' : ''),
          'aria-pressed': String(state.when === when),
          onclick: () => {
            if (state.when === when) return;
            state.when = when;
            reload(false);
          },
        },
        label,
      ),
    );
    const check = (id, label, key) =>
      h(
        'label',
        { class: 'calendar__check', for: id },
        h('input', {
          type: 'checkbox',
          id,
          checked: state[key],
          onchange: (event) => {
            state[key] = Boolean(event.target.checked);
            reload(false);
          },
        }),
        ' ',
        label,
      );
    return h(
      'div',
      { class: 'calendar__filters' },
      h('div', { class: 'calendar__scope', role: 'group', 'aria-label': 'Which deadlines' }, whenButtons),
      check('calendar-filter-mine', 'Mine', 'mine'),
      check('calendar-filter-unverified', 'Unverified only', 'unverified'),
    );
  }

  function deadlineRow(d) {
    const item = { ...d, kind: 'DEADLINE', date: d?.due_date };
    const tone = itemTone(item, today());
    const id = text(d?.deadline_id);
    const open = () => {
      if (id) openDeadline(id);
    };
    const status = text(d?.status).toUpperCase();
    return h(
      'tr',
      {
        class: 'calendar__row',
        tabindex: '0',
        'aria-label': 'Open the deadline ' + text(d?.title, '(untitled deadline)'),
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
        { class: 'calendar__nowrap' },
        h('span', { class: 'calendar__dot calendar__dot--' + tone, 'aria-hidden': 'true' }),
        longDay(d?.due_date) || text(d?.due_date),
      ),
      h('td', { class: 'calendar__wrap' }, text(d?.title, '(untitled deadline)')),
      h(
        'td',
        { class: 'calendar__wrap' },
        h('span', { class: 'calendar__mono' }, text(d?.matter_number)),
        ' ',
        text(d?.matter_title),
      ),
      h('td', { class: 'calendar__wrap' }, text(d?.assigned_to_name, 'Unassigned')),
      h('td', {}, text(d?.source).toUpperCase() === 'RULE' ? 'Rule' : 'Manual'),
      h('td', {}, badgeOf(item)),
      h('td', {}, STATUS_LABELS[status] ?? titleCase(status)),
    );
  }

  function drawDeadlines(rows) {
    let table;
    if (rows.length === 0) {
      table = h('p', { class: 'muted' }, 'No deadlines match these filters.');
    } else {
      const heads = ['Due', 'Deadline', 'Matter', 'Assigned to', 'Source', 'Verification', 'Status'];
      table = h(
        'div',
        { class: 'calendar__scroll' },
        h(
          'table',
          { class: 'calendar__table', 'aria-label': 'Deadlines' },
          h('thead', {}, h('tr', {}, heads.map((head) => h('th', { scope: 'col' }, head)))),
          h('tbody', {}, rows.map((d) => deadlineRow(d))),
        ),
      );
    }
    body.replaceChildren(deadlineFilters(), table);
  }

  // ---- Sync log ----

  async function knowZone(token) {
    if (state.zone) return;
    const now = firmToday();
    try {
      const data = await ctx.api.get('/api/calendar?from=' + now + '&to=' + now + '&scope=mine');
      if (alive && token === loadNo) learnFirm(data);
    } catch {
      // times fall back to UTC
    }
  }

  async function showSyncLog() {
    const token = ++loadNo;
    await knowZone(token);
    if (!alive || token !== loadNo) return;
    let data;
    try {
      data = await ctx.api.get('/api/calendar/sync-log?limit=' + SYNC_PAGE + '&offset=' + state.syncOffset);
    } catch (error) {
      if (!alive || token !== loadNo) return;
      body.replaceChildren(syncNote(), errorParagraph(error, 'Could not load the sync log.'));
      return;
    }
    if (!alive || token !== loadNo) return;
    drawSyncLog(Array.isArray(data?.entries) ? data.entries : [], Number(data?.total) || 0);
  }

  function syncNote() {
    return h('p', { class: 'calendar__note' }, SYNC_NOTE);
  }

  function drawSyncLog(entries, total) {
    const zone = state.zone || 'UTC';
    let table;
    if (entries.length === 0) {
      table = h('p', { class: 'muted' }, 'Nothing has been logged yet.');
    } else {
      table = h(
        'div',
        { class: 'calendar__scroll' },
        h(
          'table',
          { class: 'calendar__table', 'aria-label': 'Calendar sync log' },
          h(
            'thead',
            {},
            h(
              'tr',
              {},
              ['Logged at (' + zone + ')', 'Kind', 'Action', 'Summary'].map((head) =>
                h('th', { scope: 'col' }, head),
              ),
            ),
          ),
          h(
            'tbody',
            {},
            entries.map((entry) =>
              h(
                'tr',
                {},
                h('td', { class: 'calendar__nowrap' }, instantLabel(entry?.logged_at, zone)),
                h('td', {}, kindLabel(entry?.object_kind)),
                h('td', {}, titleCase(entry?.action)),
                h('td', { class: 'calendar__wrap' }, text(entry?.summary)),
              ),
            ),
          ),
        ),
      );
    }
    const first = total === 0 ? 0 : state.syncOffset + 1;
    const last = Math.min(total, state.syncOffset + entries.length);
    const page = (offset) => {
      state.syncOffset = Math.max(0, offset);
      reload(false);
    };
    const pager = h(
      'div',
      { class: 'calendar__pager' },
      h(
        'button',
        {
          type: 'button',
          class: 'button',
          disabled: state.syncOffset === 0,
          onclick: () => page(state.syncOffset - SYNC_PAGE),
        },
        'Previous',
      ),
      h('span', { class: 'muted' }, first + '–' + last + ' of ' + total),
      h(
        'button',
        {
          type: 'button',
          class: 'button',
          disabled: state.syncOffset + SYNC_PAGE >= total,
          onclick: () => page(state.syncOffset + SYNC_PAGE),
        },
        'Next',
      ),
    );
    body.replaceChildren(syncNote(), table, total > SYNC_PAGE ? pager : null);
  }

  // ---- Side panel ----

  function closeSide() {
    sideNo += 1;
    disposeHandle(sideHandle);
    sideHandle = null;
    side.replaceChildren();
    side.classList.remove('calendar__side--open');
  }

  function openSide(...content) {
    closeSide();
    const closeButton = h(
      'button',
      { type: 'button', class: 'calendar__close', 'aria-label': 'Close the details', onclick: closeSide },
      '×',
    );
    const slot = h('div', { class: 'calendar__side-body' }, content);
    side.replaceChildren(closeButton, slot);
    side.classList.add('calendar__side--open');
    return { slot, token: sideNo };
  }

  function openItem(item) {
    if (item?.kind === 'DEADLINE') {
      const id = text(item.id);
      if (id) openDeadline(id);
    } else if (item?.kind === 'TRIGGER') {
      openTrigger(item);
    } else {
      openEvent(item);
    }
  }

  async function openDeadline(deadlineId) {
    const { slot, token } = openSide(h('p', { class: 'muted' }, 'Loading the deadline…'));
    let mod;
    try {
      mod = await import('../calendar/deadline-panel.js');
    } catch {
      mod = null;
    }
    if (!alive || token !== sideNo) return;
    if (!mod || typeof mod.mountDeadlinePanel !== 'function') {
      slot.replaceChildren(
        h('p', {}, 'The deadline panel could not be loaded.'),
        h('p', { class: 'muted' }, 'Reload the page to try again.'),
      );
      return;
    }
    slot.replaceChildren();
    try {
      const handle = await mod.mountDeadlinePanel(slot, {
        api: ctx.api,
        me: ctx.me,
        toast: ctx.toast,
        deadlineId,
        onChanged: () => reload(false),
      });
      if (!alive || token !== sideNo) disposeHandle(handle);
      else sideHandle = handle;
    } catch (error) {
      if (!alive || token !== sideNo) return;
      const message = errorMessage(error, 'Could not show the deadline.');
      slot.replaceChildren(h('p', { class: 'error', role: 'alert' }, message));
    }
  }

  function detailList(pairs) {
    const shown = pairs.filter(([, value]) => text(value) !== '');
    return h(
      'dl',
      { class: 'calendar__details' },
      shown.flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, text(value))]),
    );
  }

  function openTrigger(item) {
    const title = text(item?.title, 'Trigger event');
    const moveButton = can('manage_deadlines')
      ? h(
          'button',
          { type: 'button', class: 'button button--primary', onclick: () => moveTrigger(item) },
          'Move date',
        )
      : null;
    openSide(
      h('h2', {}, title),
      detailList([
        ['Date', longDay(item?.date)],
        ['Matter', [text(item?.matter_number), text(item?.matter_title)].filter(Boolean).join(' ')],
        ['Type', titleCase(item?.event_type)],
      ]),
      moveButton
        ? h('div', { class: 'calendar__actions' }, moveButton)
        : h('p', { class: 'muted' }, 'Moving a trigger date needs the manage deadlines permission.'),
    );
  }

  function openEvent(item) {
    openSide(
      h('h2', {}, text(item?.title, '(untitled event)')),
      detailList([
        ['Date', longDay(item?.date)],
        ['Time', itemTimeLabel(item, state.zone)],
        ['Kind', EVENT_KIND_LABELS[text(item?.kind_detail).toUpperCase()] ?? titleCase(item?.kind_detail)],
        ['Location', item?.location],
        ['Matter', [text(item?.matter_number), text(item?.matter_title)].filter(Boolean).join(' ')],
      ]),
    );
  }

  // ---- Dialogs ----

  async function loadForms() {
    try {
      return await import('../calendar/deadline-forms.js');
    } catch {
      return null;
    }
  }

  async function runDialog(name, options) {
    const mod = await loadForms();
    if (!alive) return false;
    if (!mod || typeof mod[name] !== 'function') {
      ctx.toast('The deadline forms could not be loaded. Reload the page to try again.', 'error');
      return false;
    }
    try {
      const saved = await mod[name]({ api: ctx.api, toast: ctx.toast, onDone: () => {}, ...options });
      if (saved && alive) reload(false);
      return Boolean(saved);
    } catch (error) {
      if (alive) ctx.toast(errorMessage(error, 'Something went wrong.'), 'error');
      return false;
    }
  }

  function addEvent() {
    return runDialog('openAddEventDialog', {});
  }

  function addDeadline() {
    const date = state.tab === 'month' || state.tab === 'week' ? state.cursor : today();
    return runDialog('openAddDeadlineDialog', { date });
  }

  async function moveTrigger(item) {
    const saved = await runDialog('openMoveEventDialog', {
      eventId: text(item?.id),
      title: text(item?.title, 'Trigger event'),
      currentDate: text(item?.date),
    });
    if (saved && alive) closeSide();
  }

  drawTabs();
  syncHash();
  reload(true);
}
