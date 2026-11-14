// Timer pill in the title bar: shows the running or paused timer and controls it.

import { formatHours } from '../format.js';
import { h, localIsoDate } from '../ui.js';
import { createMatterPicker } from './matter-picker.js';

const POLL_MS = 30000;

/** 3725 -> '1:02:05'; negative or missing values count as 0. */
export function formatElapsed(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  return hours + ':' + String(minutes).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
}

/**
 * Mount the pill into slot. ctx = {api: {get, post, patch, del}, navigate, toast}.
 * Returns {refresh, unmount}.
 */
export function mountTimerPill(slot, ctx) {
  const { api, navigate, toast } = ctx;
  let timer = null;
  let fetchedAt = 0;
  let tickHandle = null;
  let pollHandle = null;
  let popover = null;
  let busy = false;

  const elapsedNow = () => {
    if (!timer) return 0;
    const extra = timer.state === 'RUNNING' ? Math.floor((Date.now() - fetchedAt) / 1000) : 0;
    return (timer.elapsed_seconds ?? 0) + extra;
  };

  const showError = (error) => toast(error instanceof Error ? error.message : String(error), 'error');

  const setTimer = (next, keepPopover = false) => {
    timer = next && next.state !== 'STOPPED' ? next : null;
    fetchedAt = Date.now();
    render(keepPopover && timer !== null);
  };

  async function refresh() {
    try {
      const data = await api.get('/api/timers/current');
      setTimer(data ? data.timer : null);
    } catch (error) {
      if (!slot.isConnected) return;
      slot.replaceChildren(h('span', { class: 'timer-pill__error', title: error.message }, 'Timer unavailable'));
    }
  }

  async function act(work) {
    if (busy) return;
    busy = true;
    try {
      await work();
    } catch (error) {
      showError(error);
    } finally {
      busy = false;
    }
  }

  const start = (matterId = null, narrative = null) =>
    act(async () => {
      const body = {};
      if (matterId) body.matter_id = matterId;
      if (narrative) body.narrative = narrative;
      setTimer(await api.post('/api/timers/start', body));
    });

  const pauseOrResume = () =>
    act(async () => {
      const verb = timer.state === 'RUNNING' ? 'pause' : 'resume';
      setTimer(await api.post('/api/timers/' + timer.timer_id + '/' + verb, {}));
    });

  const stop = () =>
    act(async () => {
      const stopping = timer;
      const result = await api.post('/api/timers/' + stopping.timer_id + '/stop', {});
      const stopped = result && result.timer ? result.timer : stopping;
      let minutes = Math.max(1, Math.ceil((stopped.elapsed_seconds ?? 0) / 60));
      let entryDate = localIsoDate();
      try {
        const today = localIsoDate();
        const data = await api.get('/api/time/entries?from=' + today + '&to=' + today);
        const entry = (data?.entries ?? []).find((e) => e.entry_id === result?.entry_id);
        if (entry) {
          minutes = entry.billable_minutes ?? entry.actual_minutes ?? minutes;
          entryDate = entry.entry_date ?? entryDate;
        }
      } catch {
        // The draft is saved; the toast falls back to the timer's own minutes.
      }
      closePopover();
      setTimer(null);
      const where = stopped.matter_number ? ' on ' + stopped.matter_number : ' for ' + entryDate;
      toast('Saved as a draft: ' + formatHours(minutes) + ' h' + where, 'success', {
        label: 'Open Time',
        onClick: () => navigate('#/time'),
      });
    });

  const discard = () =>
    act(async () => {
      await api.del('/api/timers/' + timer.timer_id);
      closePopover();
      setTimer(null);
      toast('Timer discarded.', 'info');
    });

  const update = (changes) =>
    act(async () => {
      if (!timer) return;
      setTimer(await api.patch('/api/timers/' + timer.timer_id, changes), true);
    });

  function closePopover() {
    if (!popover) return;
    popover.remove();
    popover = null;
    document.removeEventListener('mousedown', onOutside);
    const pill = slot.querySelector('.timer-pill');
    if (pill) {
      pill.setAttribute('aria-expanded', 'false');
      pill.focus();
    }
  }

  function onOutside(event) {
    if (popover && !popover.contains(event.target) && !slot.contains(event.target)) closePopover();
  }

  function openPopover() {
    if (popover) {
      closePopover();
      return;
    }
    const current = timer;
    const picker = createMatterPicker({
      initialMatter: current?.matter_id
        ? { matter_id: current.matter_id, matter_number: current.matter_number, title: current.matter_title }
        : null,
      placeholder: 'Matter',
      onSelect: (matter) => {
        if (timer) update({ matter_id: matter.matter_id });
      },
    });
    const narrative = h('input', {
      type: 'text',
      class: 'input timer-popover__narrative',
      'aria-label': 'Narrative',
      placeholder: 'What are you working on?',
    });
    narrative.value = current?.narrative ?? '';
    narrative.addEventListener('change', () => {
      if (timer) update({ narrative: narrative.value });
    });

    const buttons = current
      ? [
          h(
            'button',
            { type: 'button', class: 'button', onclick: pauseOrResume },
            current.state === 'RUNNING' ? 'Pause' : 'Resume',
          ),
          h('button', { type: 'button', class: 'button button--primary', onclick: stop }, 'Stop'),
          h('button', { type: 'button', class: 'button', onclick: discard }, 'Discard'),
        ]
      : [
          h(
            'button',
            {
              type: 'button',
              class: 'button button--primary',
              onclick: () => start(picker.value?.matter_id ?? null, narrative.value.trim() || null),
            },
            'Start timer',
          ),
        ];

    popover = h(
      'div',
      { class: 'timer-popover', id: 'timer-popover', role: 'dialog', 'aria-label': 'Timer' },
      h('label', { class: 'timer-popover__label' }, 'Matter'),
      picker,
      h('label', { class: 'timer-popover__label' }, 'Narrative'),
      narrative,
      h('div', { class: 'timer-popover__actions' }, ...buttons),
    );
    popover.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closePopover();
      }
    });
    slot.append(popover);
    const pill = slot.querySelector('.timer-pill');
    if (pill) pill.setAttribute('aria-expanded', 'true');
    document.addEventListener('mousedown', onOutside);
    picker.input.focus();
  }

  function render(keepPopover = false) {
    const kept = keepPopover && popover ? popover : null;
    if (popover && !kept) {
      popover.remove();
      popover = null;
      document.removeEventListener('mousedown', onOutside);
    }
    const after = kept ? [kept] : [];
    if (!timer) {
      slot.replaceChildren(
        h(
          'button',
          {
            type: 'button',
            class: 'timer-pill timer-pill--idle',
            'aria-haspopup': 'dialog',
            'aria-expanded': 'false',
            onclick: openPopover,
          },
          'Start timer',
        ),
        ...after,
      );
      return;
    }
    const running = timer.state === 'RUNNING';
    slot.replaceChildren(
      h(
        'button',
        {
          type: 'button',
          class: 'timer-pill ' + (running ? 'timer-pill--running' : 'timer-pill--paused'),
          'aria-haspopup': 'dialog',
          'aria-expanded': 'false',
          onclick: openPopover,
        },
        h('span', { class: 'timer-pill__dot', 'aria-hidden': 'true' }),
        h('span', { class: 'timer-pill__state' }, running ? 'Running' : 'Paused'),
        h('span', { class: 'timer-pill__matter mono' }, timer.matter_number ?? 'No matter'),
        h('span', { class: 'timer-pill__elapsed mono tabular' }, formatElapsed(elapsedNow())),
      ),
      ...after,
    );
    if (kept) slot.querySelector('.timer-pill').setAttribute('aria-expanded', 'true');
  }

  function tick() {
    if (!timer || timer.state !== 'RUNNING') return;
    const node = slot.querySelector('.timer-pill__elapsed');
    if (node) node.textContent = formatElapsed(elapsedNow());
  }

  function unmount() {
    clearInterval(tickHandle);
    clearInterval(pollHandle);
    document.removeEventListener('mousedown', onOutside);
    slot.replaceChildren();
  }

  tickHandle = setInterval(tick, 1000);
  pollHandle = setInterval(() => {
    if (!slot.isConnected) {
      unmount();
      return;
    }
    if (!popover && !busy) refresh();
  }, POLL_MS);
  render();
  refresh();
  return { refresh, unmount, start };
}
