// My day: timer, today's time against target, what needs releasing, recent matters.

import { h, ensureStylesheet, firmTimeZone, firmToday } from '../ui.js';
import { formatDate, formatHours } from '../format.js';
import {
  TARGET_MINUTES,
  greeting,
  progress,
  recentMatters,
  shiftDate,
  weekBars,
  weekDaysOf,
  yesterdayDrafts,
  dueLabel,
  myDayDeadlines,
} from '../time/my-day-model.js';
import { verificationBadge, text } from '../dashboard/dashboard-model.js';

let mounted = false;

function firstName(me) {
  const name = (me && (me.display_name ?? me.name ?? me.full_name)) || '';
  return String(name).trim().split(/\s+/)[0] || '';
}

function button(label, onClick, primary = false) {
  const b = h('button', { type: 'button', class: 'button my-day__button' + (primary ? ' button--primary' : '') }, label);
  b.addEventListener('click', onClick);
  return b;
}

/** The hour of the day (0-23) of the moment in the firm time zone. */
function firmHour(moment) {
  const format = new Intl.DateTimeFormat('en-US', {
    timeZone: firmTimeZone(),
    hour: 'numeric',
    hourCycle: 'h23',
  });
  const hour = Number(format.formatToParts(moment).find((p) => p.type === 'hour')?.value);
  return Number.isInteger(hour) ? hour % 24 : moment.getHours();
}

function hours(minutes) {
  return h('span', { class: 'my-day__num' }, formatHours(minutes) + ' h');
}

function entriesUrl(from, to) {
  return '/api/time/entries?from=' + from + '&to=' + to;
}

export async function render(container, ctx) {
  mounted = true;
  ensureStylesheet('/css/views/my-day.css');
  const get = typeof ctx.api.get === 'function' ? ctx.api.get : (path) => ctx.api(path);
  const now = new Date();
  const today = firmToday(now);
  const yesterday = shiftDate(today, -1);
  const week = weekDaysOf(today);
  const name = firstName(ctx.me);
  const heading = greeting(firmHour(now)) + (name ? ', ' + name : '');

  container.replaceChildren(
    h(
      'div',
      { class: 'my-day__head' },
      h('h1', {}, heading),
      h('span', { class: 'muted' }, formatDate(today, 'weekday')),
    ),
    h('p', { class: 'muted' }, 'Loading your day…'),
  );

  let review, weekData, yesterdayData, timerData, monthData;
  try {
    [review, weekData, yesterdayData, timerData, monthData] = await Promise.all([
      get('/api/review?date=' + today),
      get(entriesUrl(week[0], week[6])),
      get(entriesUrl(yesterday, yesterday)),
      get('/api/timers/current'),
      get(entriesUrl(shiftDate(today, -30), today)),
    ]);
  } catch (error) {
    if (!mounted) return;
    container.replaceChildren(
      h('h1', {}, heading),
      h('div', { class: 'card error', role: 'alert' }, error && error.message ? error.message : 'My day could not be loaded.'),
    );
    return;
  }
  if (!mounted) return;

  const target = review.target_minutes > 0 ? review.target_minutes : TARGET_MINUTES;
  const released = review.released_minutes ?? 0;
  const draft = review.draft_minutes ?? 0;
  const worked = released + draft;
  const todayTotals = (weekData.totals && weekData.totals.by_date && weekData.totals.by_date[today]) || {};
  const billable = todayTotals.billable_minutes ?? 0;
  const percent = progress(worked, target);
  const suggestions = (review.suggestions ?? []).filter((s) => !s.status || s.status === 'OPEN' || s.status === 'PENDING');
  const suggestionCount = review.suggestions ? (suggestions.length || review.suggestions.length) : 0;

  const meter = h('div', {
    class: 'my-day__meter',
    role: 'progressbar',
    'aria-label': 'Hours worked today against target',
    'aria-valuemin': '0',
    'aria-valuemax': '100',
    'aria-valuenow': String(percent),
  });
  const fill = h('div', { class: 'my-day__meter-fill' });
  fill.style.width = percent + '%';
  meter.append(fill);

  const todayTile = h(
    'section',
    { class: 'card' },
    h('h2', {}, 'Today'),
    h('div', { class: 'my-day__big' }, formatHours(worked) + ' h'),
    meter,
    h('div', { class: 'muted' }, 'of ' + formatHours(target) + ' h target · ', hours(billable), ' billable'),
  );

  const releasedTile = h(
    'section',
    { class: 'card' },
    h('h2', {}, 'Released and draft'),
    h(
      'div',
      { class: 'my-day__split' },
      h('div', {}, h('div', { class: 'my-day__big' }, formatHours(released) + ' h'), h('span', { class: 'pill pill--good' }, 'Released')),
      h('div', {}, h('div', { class: 'my-day__big' }, formatHours(draft) + ' h'), h('span', { class: 'pill' }, 'Draft')),
    ),
  );

  const reviewTile = h(
    'section',
    { class: 'card' },
    h('h2', {}, 'Time Review'),
    h('div', { class: 'my-day__big' }, String(suggestionCount)),
    h('p', { class: 'muted' }, suggestionCount === 0 ? 'No suggestions waiting.' : suggestionCount === 1 ? '1 suggestion to look at.' : suggestionCount + ' suggestions to look at.'),
    button('Open Time Review', () => ctx.navigate('#/review')),
  );

  const sections = [
    h(
      'div',
      { class: 'my-day__head' },
      h('h1', {}, heading),
      h('span', { class: 'muted' }, formatDate(today, 'weekday')),
    ),
    h('div', { class: 'my-day__tiles' }, todayTile, releasedTile, reviewTile),
  ];

  const timer = timerData && timerData.timer;
  if (timer) {
    const label = timer.matter_number ? timer.matter_number + ' ' + (timer.matter_title ?? '') : 'No matter chosen yet';
    sections.push(
      h(
        'section',
        { class: 'card my-day__timer' },
        h('h2', {}, 'Running timer'),
        h('span', { class: 'pill pill--gold' }, timer.state === 'PAUSED' ? 'Paused' : 'Running'),
        h('span', {}, label),
        hours(Math.floor((timer.elapsed_seconds ?? 0) / 60)),
        button('Go to timer', () => ctx.navigate('#/time')),
      ),
    );
  }

  const drafts = yesterdayDrafts(yesterdayData.entries);
  if (drafts.length > 0) {
    const day = formatDate(yesterday, 'weekday').split(' ')[0];
    const count = drafts.length === 1 ? '1 entry' : drafts.length + ' entries';
    sections.push(
      h(
        'section',
        { class: 'card my-day__warning', role: 'status' },
        h('h2', {}, 'Yesterday'),
        h('span', { class: 'pill pill--critical' }, 'Not released'),
        h('span', {}, count + ' from ' + day + (drafts.length === 1 ? ' is still a draft. ' : ' are still drafts. ') + 'Release them so they can be billed.'),
        ' ',
        button('Review yesterday', () => ctx.navigate('#/review?date=' + yesterday), true),
      ),
    );
  }

  const bars = weekBars(weekData.totals && weekData.totals.by_date, week);
  const barList = h('ul', { class: 'my-day__bars' });
  for (const bar of bars) {
    const f = h('div', { class: 'my-day__bar-fill' });
    f.style.width = bar.percentOfMax + '%';
    barList.append(
      h(
        'li',
        { class: 'my-day__bar' },
        h('span', { class: bar.date === today ? '' : 'muted' }, formatDate(bar.date, 'weekday')),
        h('div', { class: 'my-day__bar-track' }, f),
        h('span', { class: 'my-day__bar-value' }, formatHours(bar.minutes) + ' h'),
      ),
    );
  }
  sections.push(h('section', { class: 'card' }, h('h2', {}, 'This week'), barList));

  const recents = recentMatters(monthData.entries, 5);
  const matterList = h('ul', { class: 'my-day__matters' });
  for (const m of recents) {
    matterList.append(
      h(
        'li',
        {},
        h('span', {}, h('span', { class: 'my-day__num' }, m.matter_number ?? ''), ' ' + (m.matter_title ?? ''), h('span', { class: 'muted' }, m.client_name ? ' · ' + m.client_name : '')),
        button('Log time', () => ctx.navigate('#/time?matter=' + m.matter_id)),
      ),
    );
  }
  sections.push(
    h(
      'section',
      { class: 'card' },
      h('h2', {}, 'Recent matters'),
      recents.length === 0 ? h('p', { class: 'muted' }, 'No time logged in the last 30 days.') : matterList,
    ),
  );

  // Deadlines are optional here: a failure shows the empty state rather than hiding My day.
  let upcomingDeadlines = [];
  let overdueDeadlines = [];
  try {
    const base = '/api/deadlines?assigned_to=me&status=OPEN';
    const [soon, late] = await Promise.all([
      get(base + '&from=' + today + '&to=' + shiftDate(today, 7)),
      get(base + '&to=' + yesterday),
    ]);
    upcomingDeadlines = Array.isArray(soon) ? soon : [];
    overdueDeadlines = Array.isArray(late) ? late : [];
  } catch (error) {
    upcomingDeadlines = [];
    overdueDeadlines = [];
  }
  if (!mounted) return;

  const deadlineRows = myDayDeadlines(upcomingDeadlines, overdueDeadlines, 6, 3);
  const deadlineList = h('ul', { class: 'my-day__matters' });
  for (const d of deadlineRows) {
    const badge = verificationBadge(d.verification_status);
    const overdue = typeof d.due_date === 'string' && d.due_date < today;
    deadlineList.append(
      h(
        'li',
        {},
        h(
          'span',
          {},
          h('span', { class: 'my-day__num' }, dueLabel(d.due_date, today)),
          overdue ? h('span', { class: 'pill pill--critical' }, 'Overdue') : null,
          ' ' + text(d.title, '(untitled deadline)'),
          d.matter_number ? h('span', { class: 'muted' }, ' · ' + text(d.matter_number)) : null,
        ),
        h('span', { class: 'pill pill--' + badge.tone }, badge.label),
      ),
    );
  }
  const viewAll = h('a', { href: '#/calendar/deadlines' }, 'View all');
  sections.push(
    h(
      'section',
      { class: 'card' },
      h('h2', {}, 'Deadlines'),
      deadlineRows.length === 0 ? h('p', { class: 'muted' }, 'No deadlines in the next 7 days.') : deadlineList,
      viewAll,
    ),
  );

  container.replaceChildren(...sections);
}

export function unmount() {
  mounted = false;
}
