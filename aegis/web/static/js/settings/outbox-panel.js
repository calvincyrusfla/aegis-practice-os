// Settings → Outbox: the messages the app would have emailed. Pure logic lives in ./outbox-model.js.

import { ensureStylesheet, firmTimeZone, h } from '../ui.js';
import {
  PAGE_SIZE,
  attachmentLinks,
  clampPage,
  kindLabel,
  kindOptions,
  listQuery,
  pageCount,
  peopleList,
  rangeLabel,
  rowOf,
  text,
} from './outbox-model.js';

function when(iso) {
  const raw = text(iso);
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  return date.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short', timeZone: firmTimeZone() });
}

export async function renderOutboxPanel(container, ctx) {
  ensureStylesheet('/css/views/outbox.css');
  let alive = true;
  let loadNo = 0;
  const state = { kind: '', page: 1, total: 0, messages: [], kinds: [], selectedId: '' };

  const kindSelect = h('select', { class: 'input', id: 'outbox-kind' });
  const kindField = h('div', { class: 'outbox__field' }, h('label', { for: 'outbox-kind' }, 'Kind'), kindSelect);
  const note = h(
    'p',
    { class: 'muted outbox__note' },
    'In the demo edition messages are recorded here, not sent. Nothing leaves Aegis.',
  );
  const status = h('p', { class: 'muted', role: 'status' });
  const listBox = h('div', { class: 'outbox__list' });
  const pager = h('div', { class: 'outbox__pager' });
  const detail = h('section', { class: 'outbox__detail', 'aria-label': 'Message', tabindex: '-1' });
  container.replaceChildren(
    h(
      'div',
      { class: 'outbox' },
      h('h2', {}, 'Outbox'),
      note,
      kindField,
      status,
      h('div', { class: 'outbox__layout' }, h('div', { class: 'outbox__left' }, listBox, pager), detail),
    ),
  );
  showEmptyDetail();

  function showEmptyDetail() {
    detail.replaceChildren(h('p', { class: 'muted' }, 'Select a message to read it.'));
  }

  function drawKinds() {
    kindSelect.replaceChildren(
      ...kindOptions([...state.kinds, state.kind]).map((o) =>
        h('option', { value: o.value, selected: o.value === state.kind }, o.label),
      ),
    );
    kindSelect.value = state.kind;
  }

  function drawList() {
    if (state.messages.length === 0) {
      listBox.replaceChildren(h('p', { class: 'muted' }, 'No messages.'));
    } else {
      const rows = state.messages.map((message) => {
        const row = rowOf(message);
        const open = h(
          'button',
          {
            type: 'button',
            class: 'outbox__open',
            'aria-pressed': String(row.id === state.selectedId),
            onclick: () => select(row.id),
          },
          row.subject,
        );
        return h(
          'tr',
          { class: row.id === state.selectedId ? 'outbox__row--selected' : '' },
          h('td', {}, when(row.createdAt)),
          h('td', {}, row.kind),
          h('td', { class: 'outbox__to' }, row.to),
          h('td', {}, open),
          h('td', { class: 'outbox__count' }, String(row.attachments)),
        );
      });
      listBox.replaceChildren(
        h(
          'table',
          { class: 'table outbox__table' },
          h('caption', { class: 'visually-hidden' }, 'Outbox messages'),
          h(
            'thead',
            {},
            h(
              'tr',
              {},
              ...['Date', 'Kind', 'To', 'Subject', 'Files'].map((label) => h('th', { scope: 'col' }, label)),
            ),
          ),
          h('tbody', {}, ...rows),
        ),
      );
    }
    const pages = pageCount(state.total, PAGE_SIZE);
    pager.replaceChildren(
      h('span', { class: 'muted' }, rangeLabel(state.page, state.total, PAGE_SIZE)),
      h(
        'button',
        { type: 'button', class: 'button', disabled: state.page <= 1, onclick: () => go(state.page - 1) },
        'Previous',
      ),
      h('span', {}, 'Page ' + state.page + ' of ' + pages),
      h(
        'button',
        { type: 'button', class: 'button', disabled: state.page >= pages, onclick: () => go(state.page + 1) },
        'Next',
      ),
    );
  }

  async function load() {
    const token = ++loadNo;
    status.textContent = 'Loading…';
    let data;
    try {
      data = await ctx.api.get('/api/outbox' + listQuery(state.kind, state.page));
    } catch (error) {
      if (!alive || token !== loadNo) return;
      status.textContent = '';
      listBox.replaceChildren(
        h('p', { class: 'error', role: 'alert' }, text(error?.message, 'The outbox could not be loaded.')),
      );
      pager.replaceChildren();
      return;
    }
    if (!alive || token !== loadNo) return;
    status.textContent = '';
    state.messages = Array.isArray(data?.messages) ? data.messages : [];
    state.total = Number(data?.total) || 0;
    const clamped = clampPage(state.page, state.total, PAGE_SIZE);
    if (clamped !== state.page && state.messages.length === 0 && state.total > 0) {
      state.page = clamped;
      await load();
      return;
    }
    state.kinds = [...new Set([...state.kinds, ...state.messages.map((m) => text(m?.kind)).filter(Boolean)])];
    drawKinds();
    drawList();
  }

  function go(page) {
    state.page = Math.max(1, page);
    load();
  }

  async function select(id) {
    if (!id) return;
    state.selectedId = id;
    drawList();
    detail.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    let message;
    try {
      message = await ctx.api.get('/api/outbox/' + encodeURIComponent(id));
    } catch (error) {
      if (alive && state.selectedId === id) {
        detail.replaceChildren(
          h('p', { class: 'error', role: 'alert' }, text(error?.message, 'The message could not be loaded.')),
        );
      }
      return;
    }
    if (!alive || state.selectedId !== id) return;
    drawDetail(message);
  }

  function drawDetail(message) {
    const cc = peopleList(message?.cc);
    const links = attachmentLinks(message);
    const rows = [
      ['Kind', kindLabel(message?.kind)],
      ['Date', when(message?.created_at)],
      ['From', text(message?.created_by_name, 'Aegis')],
      ['To', peopleList(message?.to) || 'No recipient'],
    ];
    if (cc) rows.push(['Cc', cc]);
    const attachments = links.length
      ? h(
          'ul',
          { class: 'outbox__files' },
          ...links.map((link) =>
            h('li', {}, h('a', { href: link.href, download: link.filename }, link.label)),
          ),
        )
      : h('p', { class: 'muted' }, 'No attachments.');
    detail.replaceChildren(
      h('h3', {}, text(message?.subject, '(no subject)')),
      h(
        'dl',
        { class: 'outbox__meta' },
        ...rows.flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, value || '—')]),
      ),
      h('pre', { class: 'outbox__body' }, text(message?.body, '(no text)')),
      h('h4', {}, 'Attachments'),
      attachments,
    );
  }

  kindSelect.addEventListener('change', () => {
    state.kind = kindSelect.value;
    state.page = 1;
    state.selectedId = '';
    showEmptyDetail();
    load();
  });

  drawKinds();
  await load();
  return () => {
    alive = false;
  };
}
