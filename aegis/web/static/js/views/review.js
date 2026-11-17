// Time Review: the end-of-day inbox. Pure logic lives in ../time/review-model.js.

import { ApiError } from '../api.js';
import { formatDate, formatHours } from '../format.js';
import { h, ensureStylesheet, firmTimeZone, firmToday } from '../ui.js';
import { createMatterPicker } from '../components/matter-picker.js';
import { canMerge, dayBar, mergeNarrative, nextIndex, previewBillable, suggestedMinutes } from '../time/review-model.js';

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

let cleanup = null;

function todayIso() {
  return firmToday();
}

function longHeading(iso) {
  const short = formatDate(iso, 'weekday'); // 'Fri 13 Nov'
  const [y, m, d] = iso.split('-').map(Number);
  const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return weekday + short.slice(3) + ' · Time review';
}

function clock(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-US', {
    timeZone: firmTimeZone(),
    hour: 'numeric',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(d);
}

function codes(s) {
  return [s.suggested_task_code, s.suggested_activity_code].filter(Boolean).join(' / ');
}

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/review.css');
  const state = {
    date: todayIso(),
    review: null,
    focus: 0,
    selected: new Set(),
    editing: new Map(), // signal_id -> {narrative, minutes, matter_id}
    busy: false,
  };

  const root = h('div', { class: 'review' });
  container.replaceChildren(root);

  const fail = (error) => ctx.toast(error instanceof ApiError ? error.message : String(error.message || error), 'error');
  const open = () => (state.review ? state.review.suggestions.filter((s) => s.status === 'OPEN') : []);

  async function load() {
    try {
      state.review = await ctx.api.get('/api/review?date=' + encodeURIComponent(state.date));
      const ids = new Set(open().map((s) => s.signal_id));
      for (const id of [...state.selected]) if (!ids.has(id)) state.selected.delete(id);
      for (const id of [...state.editing.keys()]) if (!ids.has(id)) state.editing.delete(id);
      state.focus = Math.min(state.focus, Math.max(0, open().length - 1));
    } catch (error) {
      fail(error);
    }
    draw();
  }

  async function act(fn, doneMessage) {
    if (state.busy) return;
    state.busy = true;
    try {
      await fn();
      if (doneMessage) ctx.toast(doneMessage, 'success');
    } catch (error) {
      fail(error);
    }
    state.busy = false;
    await load();
  }

  const post = (path, body) => ctx.api.post(path, body);

  function accept(s) {
    const edit = state.editing.get(s.signal_id);
    const matterId = (edit && edit.matter_id) || s.matter_id;
    if (!matterId) {
      ctx.toast('Choose a matter first.', 'error');
      return;
    }
    const body = { matter_id: matterId, task_code: s.suggested_task_code, activity_code: s.suggested_activity_code };
    if (edit) {
      body.narrative = edit.narrative;
      const minutes = Number.parseInt(edit.minutes, 10);
      if (Number.isInteger(minutes) && minutes >= 0) body.minutes = minutes;
    }
    return act(() => post('/api/review/suggestions/' + s.signal_id + '/accept', body), 'Added to your drafts.');
  }

  function dismiss(s) {
    return act(() => post('/api/review/suggestions/' + s.signal_id + '/dismiss'), 'Suggestion dismissed.');
  }

  function startEdit(s) {
    if (!state.editing.has(s.signal_id)) {
      state.editing.set(s.signal_id, {
        narrative: s.suggested_narrative || s.title || '',
        minutes: String(suggestedMinutes(s) ?? 0),
        matter_id: s.matter_id,
      });
    }
    draw();
  }

  function merge() {
    const picked = open().filter((s) => state.selected.has(s.signal_id));
    if (!canMerge(picked)) {
      ctx.toast('Select two or more open suggestions to merge.', 'error');
      return;
    }
    const matterId = (picked.find((s) => s.matter_id) || {}).matter_id || null;
    // Merged time is one task, so the narrative starts as the first one; edit it if it needs to say more.
    const narrative = window.prompt('Narrative for the merged entry (one task, not a list):', mergeNarrative(picked));
    if (narrative === null || !narrative.trim()) return;
    const first = picked[0];
    return act(
      () =>
        post('/api/review/suggestions/merge', {
          signal_ids: picked.map((s) => s.signal_id),
          matter_id: matterId,
          narrative: narrative.trim(),
          task_code: first.suggested_task_code,
          activity_code: first.suggested_activity_code,
        }),
      'Merged into one draft.',
    );
  }

  function overrideDialog(blocked) {
    return new Promise((resolve) => {
      const dialog = h('dialog', { class: 'review__dialog' });
      const fields = blocked.map((b) => {
        const area = h('textarea', { rows: '2', 'aria-label': 'Reason for override' });
        return { b, area };
      });
      const error = h('p', { class: 'review__error', role: 'alert' });
      const finish = (value) => {
        dialog.close();
        dialog.remove();
        resolve(value);
      };
      const submit = h('button', { type: 'button', class: 'button button--primary' }, 'Release with override');
      submit.addEventListener('click', () => {
        const overrides = {};
        for (const { b, area } of fields) {
          const reason = area.value.trim();
          if (reason.length < 10) {
            error.textContent = 'Each reason needs at least 10 characters.';
            area.focus();
            return;
          }
          overrides[b.entry_id] = {};
          for (const f of b.flags) if (f.severity === 'BLOCK') overrides[b.entry_id][f.rule_id] = reason;
        }
        finish(overrides);
      });
      const cancel = h('button', { type: 'button', class: 'button' }, 'Leave them as drafts');
      cancel.addEventListener('click', () => finish(null));
      dialog.addEventListener('cancel', () => resolve(null));
      dialog.append(
        h('h2', {}, 'Some entries are blocked'),
        h('p', {}, 'The client’s guidelines block these entries. Give a reason to release them anyway.'),
        ...fields.map(({ b, area }) => {
          const d = (state.review.drafts || []).find((x) => x.entry_id === b.entry_id);
          return h(
            'div',
            {},
            h('strong', {}, d ? d.matter_number + ' · ' + d.narrative : b.entry_id),
            h('ul', {}, ...b.flags.map((f) => h('li', {}, f.message))),
            area,
          );
        }),
        error,
        h('div', { class: 'review__actions' }, submit, cancel),
      );
      document.body.append(dialog);
      dialog.showModal();
    });
  }

  async function releaseDay() {
    if (state.busy) return;
    state.busy = true;
    try {
      const result = await post('/api/time/release-day', { date: state.date });
      let released = result.released.length;
      if (result.blocked.length > 0) {
        const overrides = await overrideDialog(result.blocked);
        if (overrides) {
          const again = await post('/api/time/release', {
            entry_ids: result.blocked.map((b) => b.entry_id),
            overrides,
          });
          released += again.released.length;
          if (again.blocked.length > 0) ctx.toast(again.blocked.length + ' entries are still blocked.', 'error');
        }
      }
      ctx.toast(released + (released === 1 ? ' entry released.' : ' entries released.'), 'success');
    } catch (error) {
      fail(error);
    }
    state.busy = false;
    await load();
  }

  async function openFileEmail() {
    try {
      const { openFileEmailDialog } = await import('../time/file-email.js');
      openFileEmailDialog({
        api: ctx.api,
        toast: ctx.toast,
        demo: Boolean(ctx.me?.is_demo),
        onFiled: () => load(),
      });
    } catch (error) {
      fail(error);
    }
  }

  function tile(label, value, note, extra) {
    return h(
      'div',
      { class: 'review__tile' + (extra && extra.critical ? ' review__tile--critical' : '') },
      h('div', { class: 'review__tile-label' }, label),
      h('div', { class: 'review__tile-value' }, value),
      h('div', { class: 'review__tile-note' }, note),
      extra && extra.meter !== undefined
        ? h(
            'div',
            { class: 'review__meter', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(extra.meter), 'aria-label': 'Released against target' },
            h('div', { class: 'review__meter-fill', style: 'width:' + extra.meter + '%' }),
          )
        : null,
    );
  }

  function card(s, index) {
    const edit = state.editing.get(s.signal_id);
    const measured = suggestedMinutes(s);
    const minutes = edit ? Number.parseInt(edit.minutes, 10) || 0 : measured ?? 0;
    const billable = previewBillable(minutes);
    const hasMatter = Boolean((edit && edit.matter_id) || s.matter_id);

    const check = h('input', { type: 'checkbox', 'aria-label': 'Select suggestion' });
    check.checked = state.selected.has(s.signal_id);
    check.addEventListener('change', () => {
      if (check.checked) state.selected.add(s.signal_id);
      else state.selected.delete(s.signal_id);
      draw();
    });

    let narrative = h('p', { class: 'review__narrative' }, s.suggested_narrative || s.title);
    let matterLine;
    let minutesEl = null;
    if (edit) {
      narrative = h('textarea', { class: 'review__narrative-input', rows: '2', 'aria-label': 'Narrative' });
      narrative.value = edit.narrative;
      narrative.addEventListener('input', () => (edit.narrative = narrative.value));
      minutesEl = h('input', { class: 'review__minutes-input', type: 'number', min: '0', 'aria-label': 'Minutes' });
      minutesEl.value = edit.minutes;
      minutesEl.addEventListener('change', () => {
        edit.minutes = minutesEl.value;
        draw();
      });
      const picker = createMatterPicker({
        value: edit.matter_id,
        onSelect: (matter) => {
          edit.matter_id = matter ? matter.matter_id : null;
          draw();
        },
      });
      matterLine = h('div', { class: 'review__meta' }, picker.element || picker.el || picker);
    } else if (hasMatter) {
      matterLine = h('div', { class: 'review__meta' }, s.matter_number + ' · ' + s.client_name + ' · ', h('span', { class: 'review__codes' }, codes(s) || 'no codes'));
    } else {
      matterLine = h('div', { class: 'review__meta review__need-matter' }, 'Choose a matter');
    }

    const acceptBtn = h('button', { type: 'button', class: 'button button--primary' }, 'Accept');
    acceptBtn.disabled = !hasMatter;
    acceptBtn.addEventListener('click', () => accept(s));
    const editBtn = h('button', { type: 'button', class: 'button' }, 'Edit');
    editBtn.addEventListener('click', () => startEdit(s));
    const dismissBtn = h('button', { type: 'button', class: 'button' }, 'Dismiss');
    dismissBtn.addEventListener('click', () => dismiss(s));

    return h(
      'li',
      { class: 'review__card' + (index === state.focus ? ' review__card--focused' : ''), 'data-signal': s.signal_id },
      check,
      h(
        'div',
        {},
        h('div', { class: 'review__source' }, s.source + ' · ' + clock(s.occurred_at) + (measured !== null ? ' · ' + measured + ' min measured' : '')),
        narrative,
        matterLine,
        h('div', { class: 'review__actions' }, acceptBtn, editBtn, dismissBtn, minutesEl),
      ),
      h('div', { class: 'review__bill' }, formatHours(billable), h('div', { class: 'review__meta' }, measured !== null ? measured + ' min → ' + formatHours(billable) : '')),
    );
  }

  function draw() {
    if (!state.review) {
      root.replaceChildren(h('p', { class: 'muted' }, 'Loading your review…'));
      return;
    }
    const bar = dayBar(state.review);
    const suggestions = open();
    const picker = h('input', { type: 'date', 'aria-label': 'Review date' });
    picker.value = state.date;
    picker.addEventListener('change', () => {
      if (!picker.value) return;
      state.date = picker.value;
      state.focus = 0;
      state.selected.clear();
      load();
    });

    const mergeBtn = h('button', { type: 'button', class: 'button' }, 'Merge selected');
    mergeBtn.disabled = !canMerge(suggestions.filter((s) => state.selected.has(s.signal_id)));
    mergeBtn.addEventListener('click', merge);
    const releaseBtn = h('button', { type: 'button', class: 'button button--primary' }, 'Release day');
    releaseBtn.addEventListener('click', releaseDay);

    let fileEmailBtn = null;
    if ((ctx.me?.permissions ?? []).includes('record_time')) {
      fileEmailBtn = h('button', { type: 'button', class: 'button review__file-email' }, 'File an email');
      fileEmailBtn.addEventListener('click', openFileEmail);
    }

    const drafts = state.review.drafts || [];
    root.replaceChildren(
      h('div', { class: 'review__head' }, h('h1', {}, longHeading(state.review.date)), picker, fileEmailBtn),
      h(
        'div',
        { class: 'review__bar' },
        tile('Released', formatHours(bar.releasedMinutes) + ' h', 'of ' + formatHours(bar.targetMinutes) + ' h target', { meter: bar.meterPct }),
        tile('Target', formatHours(bar.targetMinutes) + ' h', 'for the day'),
        tile('Suggested', formatHours(bar.suggestedMinutes) + ' h', bar.suggestedCount + ' items from today’s activity'),
        tile('Guideline flags', String(bar.flagCount), 'fix before release', { critical: bar.flagCount > 0 }),
      ),
      h('div', { class: 'review__toolbar' }, mergeBtn, releaseBtn, h('span', { class: 'review__hint' }, 'Ctrl+Enter releases the day · J/K move · A accept · E edit · D dismiss · X select · M merge')),
      suggestions.length === 0
        ? h('p', { class: 'muted' }, 'No suggestions left for this day.')
        : h('ul', { class: 'review__list' }, ...suggestions.map(card)),
      h(
        'section',
        { class: 'review__drafts' },
        h('h2', {}, 'Drafts today'),
        drafts.length === 0
          ? h('p', { class: 'muted' }, 'No drafts yet.')
          : h(
              'div',
              {},
              ...drafts.map((d) =>
                h(
                  'a',
                  { class: 'review__draft review__link', href: '#/time' },
                  h('span', {}, d.matter_number + ' · ' + d.client_name),
                  h('span', { class: 'review__draft-hours' }, formatHours(d.billable_minutes) + ' h'),
                  h('span', {}, d.narrative),
                  d.flag_count > 0
                    ? h('span', { class: 'review__pill review__pill--flag' }, d.flag_count + (d.flag_count === 1 ? ' flag' : ' flags'))
                    : h('span', { class: 'review__pill' }, 'No flags'),
                ),
              ),
            ),
      ),
    );
  }

  function onKey(event) {
    if (event.key === 'Enter' && event.ctrlKey) {
      event.preventDefault();
      releaseDay();
      return;
    }
    const t = event.target;
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return;
    if (document.querySelector('dialog[open]')) return;
    const list = open();
    const current = list[state.focus];
    const key = event.key.toLowerCase();
    if (key === 'j' || key === 'k') {
      state.focus = nextIndex(state.focus, key === 'j' ? 1 : -1, list.length);
      draw();
      const el = root.querySelector('.review__card--focused');
      if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
    } else if (key === 'm') merge();
    else if (!current) return;
    else if (key === 'a') accept(current);
    else if (key === 'e') startEdit(current);
    else if (key === 'd') dismiss(current);
    else if (key === 'x') {
      if (state.selected.has(current.signal_id)) state.selected.delete(current.signal_id);
      else state.selected.add(current.signal_id);
      draw();
    } else return;
    event.preventDefault();
  }

  document.addEventListener('keydown', onKey);
  cleanup = () => document.removeEventListener('keydown', onKey);
  draw();
  await load();
}
