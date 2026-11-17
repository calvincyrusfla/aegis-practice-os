// Aegis front-end shell: sign-in screen, title bar, navigation per permission, hash routing that loads
// js/views/<route>.js, the timer pill, the command box and the guided tour (js/tour/).

import { ApiError, del, get, patch, post } from './api.js';
import { supportBannerText } from './branding.js';
import { cancelCommand, parseCommand, previewCommand, runCommand } from './command.js';
import { mountTimerPill } from './components/timer-pill.js';
import { initials } from './format.js';
import { debounce, h, toast } from './ui.js';

// Each section is shown when the user holds any one of its permissions.
export const SECTIONS = [
  {
    id: 'dashboard',
    label: 'Dashboard',
    anyOf: [
      'record_time',
      'view_all_matters',
      'view_firm_financials',
      'view_trust',
      'review_prebills',
      'manage_conflicts',
      'record_payments',
    ],
    contains:
      'The firm at a glance: receivables, unbilled time, trust, the bill run, deadlines, conflicts ' +
      'and portal activity.',
    arrives: 'Available now',
  },
  {
    id: 'my-day',
    label: 'My day',
    anyOf: ['record_time'],
    contains: 'Your running timer, today’s entries and what still needs releasing.',
    arrives: 'Arrives in batch 4c',
  },
  {
    id: 'time',
    label: 'Time',
    anyOf: ['record_time'],
    contains: 'Time entries by week, Time Review and releasing time for billing.',
    arrives: 'Arrives in batch 4c',
  },
  {
    id: 'review',
    label: 'Time review',
    anyOf: ['record_time'],
    contains: 'Your draft time with its guideline flags, ready to fix and release.',
    arrives: 'Arrives in batch 4c',
  },
  {
    id: 'matters',
    label: 'Matters',
    anyOf: ['view_all_matters', 'record_time'],
    contains: 'The matters you can see, with their clients, teams and budgets.',
    arrives: 'Arrives in a later batch',
  },
  {
    id: 'intake',
    label: 'Intake',
    anyOf: ['manage_conflicts', 'open_close_matters'],
    contains:
      'Prospects, their parties, conflict searches and resolution, engagement letters ' +
      'and opening the matter.',
    arrives: 'Available now',
  },
  {
    id: 'calendar',
    label: 'Calendar',
    anyOf: ['record_time', 'view_all_matters', 'manage_deadlines'],
    contains:
      'Deadlines from the Sample rules (demo), trial dates, hearings and meetings, ' +
      'with verification and the calendar sync log.',
    arrives: 'Available now',
  },
  {
    id: 'billing',
    label: 'Billing',
    anyOf: ['review_prebills'],
    contains: 'Bill runs with their pre-bill board, pre-bill review, finalizing and invoices.',
    arrives: 'Available now',
  },
  {
    id: 'trust',
    label: 'Trust',
    anyOf: ['view_trust'],
    contains: 'Trust balances, deposits, disbursements and three-way reconciliation.',
    arrives: 'Arrives in batch 6',
  },
  {
    id: 'reports',
    label: 'Reports',
    anyOf: ['run_reports'],
    contains: 'Firm, matter and timekeeper reports.',
    arrives: 'Arrives in batch 7',
  },
  {
    id: 'settings',
    label: 'Settings',
    anyOf: ['manage_firm_settings', 'reset_demo'],
    contains: 'Firm settings, users and roles, and resetting the demo data.',
    arrives: 'Arrives in a later batch',
  },
];

export function visibleSections(permissions) {
  const held = new Set(permissions);
  return SECTIONS.filter((section) => section.anyOf.some((perm) => held.has(perm)));
}

const API = { get, post, patch, del };

const root = () => document.getElementById('root');

function showError(container, error) {
  const message = error instanceof Error ? error.message : String(error);
  container.append(h('p', { class: 'error', role: 'alert' }, message));
}

function navigate(hash) {
  const target = String(hash ?? '').startsWith('#') ? String(hash) : '#/' + String(hash ?? '');
  if (window.location.hash === target) route();
  else window.location.hash = target;
}

// ---- Sign-in ----

async function renderSignIn() {
  const panel = h('div', { class: 'card signin__panel' });
  const page = h('main', { class: 'signin', id: 'main' }, panel);
  root().replaceChildren(page);
  setPageTitle('Sign in');
  panel.append(h('h1', {}, 'Aegis Practice OS'));

  let options;
  try {
    options = await get('/api/demo/sign-in-options');
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.code === 'NOT_FOUND') {
      panel.append(
        h('p', { class: 'muted' }, 'Signing in with a password arrives in a later batch of Aegis.'),
      );
      return;
    }
    showError(panel, error);
    return;
  }

  panel.append(
    h('p', { class: 'muted' }, 'Demo data. Choose who to sign in as; every role sees a different Aegis.'),
  );
  const list = h('ul', { class: 'signin__list' });
  for (const option of options.options) {
    const button = h(
      'button',
      {
        type: 'button',
        class: 'button signin__option',
        'data-role-key': option.role_key,
        onclick: () => signIn(option.user_id, button, panel),
      },
      h(
        'span',
        { class: 'signin__who' },
        h('span', {}, 'Sign in as ' + option.full_name),
        h('span', { class: 'signin__title' }, option.title),
      ),
      h('span', { class: 'pill' }, option.role_label),
    );
    list.append(h('li', {}, button));
  }
  panel.append(list);
  const first = list.querySelector('button');
  if (first) first.focus();
}

async function signIn(userId, button, panel) {
  button.disabled = true;
  try {
    const me = await post('/api/session', { user_id: userId });
    renderShell(me);
  } catch (error) {
    button.disabled = false;
    showError(panel, error);
  }
}

async function signOut() {
  try {
    await del('/api/session');
  } finally {
    teardownShell();
    window.location.hash = '';
    renderSignIn();
  }
}

// ---- Shell ----

let currentMe = null;
let currentView = null;
let routeNo = 0;
let timerPill = null;

function renderCommandBox() {
  const preview = h('div', {
    id: 'command-preview',
    class: 'command-preview',
    role: 'status',
    'aria-live': 'polite',
    hidden: true,
  });
  const box = h('input', {
    id: 'command-box',
    class: 'command-box',
    type: 'search',
    placeholder: 'Search or run a command (Ctrl+K)',
    'aria-label': 'Command box',
    'aria-describedby': 'command-preview',
    autocomplete: 'off',
  });
  const showPreview = (text, kind = 'preview') => {
    if (!text) {
      preview.hidden = true;
      preview.textContent = '';
      preview.className = 'command-preview';
      return;
    }
    preview.textContent = text;
    preview.className = 'command-preview command-preview--' + kind;
    preview.hidden = false;
  };
  const commandCtx = { api: API, navigate, toast, showPreview };
  let running = false;

  box.addEventListener('keydown', async (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      livePreview.cancel();
      cancelCommand(commandCtx);
      if (box.value) box.value = '';
      else box.blur();
      return;
    }
    if (event.key !== 'Enter' || running) return;
    event.preventDefault();
    livePreview.cancel();
    if (!box.value.trim()) {
      cancelCommand(commandCtx);
      return;
    }
    running = true;
    try {
      const result = await runCommand(box.value, commandCtx);
      if (result.kind === 'go' || result.saved) {
        box.value = '';
        if (result.kind === 'go') box.blur();
      }
    } finally {
      running = false;
    }
  });
  // Show the preview while typing, so a single Enter saves once it is on screen.
  const livePreview = debounce((text) => {
    if (running || box.value !== text || parseCommand(text).kind !== 'time') return;
    previewCommand(text, {
      ...commandCtx,
      showPreview: (line, kind) => {
        if (box.value === text) showPreview(line, kind);
      },
    });
  }, 300);
  box.addEventListener('input', () => {
    cancelCommand(commandCtx);
    livePreview(box.value);
  });

  return h('div', { class: 'command' }, box, preview);
}

function renderTitleBar(me) {
  const closeMenu = () => {
    menuList.hidden = true;
    menuButton.setAttribute('aria-expanded', 'false');
  };
  const menuList = h(
    'ul',
    { class: 'user-menu__list', id: 'user-menu', role: 'menu', hidden: true },
    h(
      'li',
      { role: 'none' },
      h(
        'button',
        {
          type: 'button',
          class: 'button',
          role: 'menuitem',
          onclick: () => {
            closeMenu();
            chooseTour(me);
          },
        },
        'Take the tour',
      ),
    ),
    h(
      'li',
      { role: 'none' },
      h('button', { type: 'button', class: 'button', role: 'menuitem', onclick: signOut }, 'Sign out'),
    ),
  );
  const menuButton = h(
    'button',
    {
      type: 'button',
      class: 'user-menu__button',
      'aria-haspopup': 'menu',
      'aria-expanded': 'false',
      'aria-controls': 'user-menu',
      onclick: () => {
        const open = menuList.hidden;
        menuList.hidden = !open;
        menuButton.setAttribute('aria-expanded', String(open));
        if (open) menuList.querySelector('button').focus();
      },
    },
    h('span', { class: 'avatar', 'aria-hidden': 'true' }, initials(me.full_name)),
    h('span', {}, me.full_name),
  );
  menuList.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      menuList.hidden = true;
      menuButton.setAttribute('aria-expanded', 'false');
      menuButton.focus();
    }
  });

  return h(
    'header',
    { class: 'titlebar', role: 'banner' },
    h('span', { class: 'titlebar__name' }, 'AEGIS'),
    me.is_demo ? h('span', { class: 'demo-marker' }, 'Demo data') : null,
    h('span', { class: 'titlebar__spacer' }),
    renderCommandBox(),
    h('div', { id: 'timer-slot', class: 'timer-slot', 'aria-label': 'Timer' }),
    h('div', { class: 'user-menu' }, menuButton, menuList),
  );
}

function renderNav(sections) {
  const list = h('ul');
  for (const section of sections) {
    list.append(h('li', {}, h('a', { href: '#/' + section.id, 'data-section': section.id }, section.label)));
  }
  return h('nav', { class: 'nav', 'aria-label': 'Sections' }, list);
}

// ---- Guided tour ----
// The tour modules are loaded with import(), so a missing or broken module never breaks the app.

const TOUR_OFFERED_KEY = 'aegis.tour.offered';
const OVERVIEW_TOUR_ID = 'firm-overview';

let tourModules = null;
let tourController = null;
let tourOffer = null;
let tourResumeTried = false;

async function loadTours() {
  if (tourModules) return tourModules;
  try {
    const [engine, catalog, model] = await Promise.all([
      import('./tour/tour.js'),
      import('./tour/tours.js'),
      import('./tour/tour-model.js'),
    ]);
    const ready =
      typeof engine.startTour === 'function' &&
      typeof engine.resumeTour === 'function' &&
      Array.isArray(catalog.TOURS) &&
      typeof model.toursForRoles === 'function';
    if (!ready) return null;
    tourModules = {
      startTour: engine.startTour,
      resumeTour: engine.resumeTour,
      TOURS: catalog.TOURS,
      toursForRoles: model.toursForRoles,
    };
    return tourModules;
  } catch (error) {
    console.error('The guided tour could not be loaded', error);
    return null;
  }
}

/** The tours this user may take: the role tour(s) first, then the firm overview. */
function tourChoices(modules, me) {
  const tours = modules.toursForRoles(modules.TOURS, me?.role_keys ?? []);
  const roleTours = tours.filter((tour) => tour.id !== OVERVIEW_TOUR_ID);
  const overview = tours.filter((tour) => tour.id === OVERVIEW_TOUR_ID);
  return [...roleTours, ...overview];
}

function stopTour() {
  if (tourController) {
    try {
      tourController.stop();
    } catch (error) {
      console.error('Could not stop the tour', error);
    }
  }
  tourController = null;
}

function runTour(modules, tour) {
  closeTourOffer();
  stopTour();
  tourController = modules.startTour(tour, {
    navigate,
    onEnd: () => {
      tourController = null;
    },
  });
}

function readFlag(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeFlag(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // No storage (private window): the card may show again next time, which is harmless.
  }
}

function tourTitle(tour) {
  return typeof tour?.title === 'string' && tour.title.trim() ? tour.title : 'Guided tour';
}

/** A small dialog listing the tours this user may take. */
function pickTour(tours) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const titleId = 'tour-picker-title';
    let done = false;
    const finish = (tour) => {
      if (done) return;
      done = true;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (!tour && previous && typeof previous.focus === 'function') previous.focus();
      resolve(tour);
    };
    const items = tours.map((tour) => {
      const summary = typeof tour.summary === 'string' && tour.summary.trim() ? tour.summary : null;
      return h(
        'li',
        {},
        h(
          'button',
          { type: 'button', class: 'button tour-picker__choice', onclick: () => finish(tour) },
          h('span', { class: 'tour-picker__name' }, tourTitle(tour)),
          summary ? h('span', { class: 'muted tour-picker__summary' }, summary) : null,
        ),
      );
    });
    const cancel = h('button', { type: 'button', class: 'button', onclick: () => finish(null) }, 'Cancel');
    const dialog = h(
      'dialog',
      { class: 'dialog tour-picker', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, 'Take the tour'),
      h('p', { class: 'dialog__body' }, 'Choose a tour. You can end it at any time with Escape.'),
      h('ul', { class: 'tour-picker__list' }, ...items),
      h('div', { class: 'dialog__actions' }, cancel),
    );
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(null);
    });
    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    const first = dialog.querySelector('.tour-picker__choice') ?? cancel;
    first.focus();
  });
}

async function chooseTour(me) {
  const modules = await loadTours();
  if (!modules) {
    toast('The guided tour is not available right now.', 'error');
    return;
  }
  const tours = tourChoices(modules, me);
  if (tours.length === 0) {
    toast('There is no tour for your role yet.', 'info');
    return;
  }
  const tour = await pickTour(tours);
  if (tour && currentMe) runTour(modules, tour);
}

function closeTourOffer() {
  if (tourOffer) tourOffer.remove();
  tourOffer = null;
}

/** The first sign-in of a browser in the demo edition: a small card offering the tour. */
function offerTour(modules, me) {
  if (!me.is_demo || readFlag(TOUR_OFFERED_KEY)) return;
  const tour = tourChoices(modules, me)[0];
  if (!tour) return;
  writeFlag(TOUR_OFFERED_KEY, '1');
  closeTourOffer();
  const start = h(
    'button',
    { type: 'button', class: 'button button--primary', onclick: () => runTour(modules, tour) },
    'Start',
  );
  const later = h('button', { type: 'button', class: 'button', onclick: closeTourOffer }, 'Not now');
  tourOffer = h(
    'aside',
    {
      class: 'card tour-offer',
      role: 'complementary',
      'aria-labelledby': 'tour-offer-title',
      style: 'position: fixed; right: 16px; bottom: 16px; z-index: 50; max-width: 320px;',
    },
    h('p', { class: 'tour-offer__text', id: 'tour-offer-title' }, 'New here? Take the 5-minute tour.'),
    h('div', { class: 'tour-offer__actions' }, start, later),
  );
  document.body.append(tourOffer);
}

async function initTour(me) {
  const modules = await loadTours();
  if (!modules || currentMe !== me) return;
  if (!tourResumeTried) {
    tourResumeTried = true;
    const resumed = modules.resumeTour(modules.TOURS, {
      navigate,
      onEnd: () => {
        tourController = null;
      },
    });
    if (resumed) {
      tourController = resumed;
      return;
    }
  }
  offerTour(modules, me);
}

// ---- Views ----

function unmountView() {
  const view = currentView;
  currentView = null;
  if (view && typeof view.unmount === 'function') {
    try {
      view.unmount();
    } catch (error) {
      console.error('Could not unmount the view', error);
    }
  }
}

function teardownShell() {
  unmountView();
  if (timerPill) timerPill.unmount();
  timerPill = null;
  stopTour();
  closeTourOffer();
  currentMe = null;
}

/** The firm's IANA time zone from /api/me, read by ui.js for "today" (before any view renders). */
function setFirmTimezone(me) {
  const zone = typeof me?.firm_timezone === 'string' ? me.firm_timezone.trim() : '';
  if (zone) document.documentElement.dataset.firmTimezone = zone;
  else delete document.documentElement.dataset.firmTimezone;
}

function setPageTitle(page) {
  document.title = page ? page + ' · Aegis' : 'Aegis';
}

function renderShell(me) {
  teardownShell();
  setFirmTimezone(me);
  currentMe = me;
  const sections = visibleSections(me.permissions);
  const main = h('main', { class: 'main', id: 'main', tabindex: '-1' });
  const app = h('div', { class: 'app' }, renderTitleBar(me), renderNav(sections), main);
  const bannerText = supportBannerText(me.support_session);
  const banner = bannerText
    ? h('div', { class: 'support-banner', id: 'support-banner', role: 'status' }, bannerText)
    : null;
  root().replaceChildren(...(banner ? [app, banner] : [app]));
  const slot = document.getElementById('timer-slot');
  if (slot && (me.permissions ?? []).includes('record_time')) {
    timerPill = mountTimerPill(slot, { me, api: API, navigate, toast });
  }
  route();
  initTour(me);
}

function placeholderCard(section) {
  return [
    h('h1', {}, section.label),
    h(
      'div',
      { class: 'card' },
      h('h2', {}, 'Coming soon'),
      h('p', {}, section.contains),
      h('p', { class: 'muted' }, section.arrives),
    ),
  ];
}

function errorCard(section, error) {
  const message = error instanceof Error ? error.message : String(error);
  return [
    h('h1', {}, section.label),
    h(
      'div',
      { class: 'card' },
      h('h2', {}, 'This screen could not be shown'),
      h('p', { class: 'error', role: 'alert' }, message),
    ),
  ];
}

/** A dynamic import of a module that does not exist rejects with a TypeError (fetch failed). */
function isModuleMissing(error) {
  return error instanceof TypeError;
}

async function route() {
  if (!currentMe) return;
  const sections = visibleSections(currentMe.permissions);
  const main = document.getElementById('main');
  if (!main) return;
  const wanted = window.location.hash.replace(/^#\/?/, '').split(/[/?]/)[0];
  const section = sections.find((s) => s.id === wanted) ?? sections[0];

  setPageTitle(section ? section.label : '');

  for (const link of document.querySelectorAll('.nav a')) {
    if (section && link.dataset.section === section.id) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }

  unmountView();
  const thisRoute = ++routeNo;

  if (!section) {
    main.replaceChildren(
      h(
        'div',
        { class: 'card' },
        h('h1', {}, 'Nothing to show yet'),
        h('p', { class: 'muted' }, 'Your role has no sections. Ask a managing partner to change your role.'),
      ),
    );
    return;
  }

  let view;
  try {
    view = await import('./views/' + section.id + '.js');
  } catch (error) {
    if (thisRoute !== routeNo) return;
    if (isModuleMissing(error)) main.replaceChildren(...placeholderCard(section));
    else main.replaceChildren(...errorCard(section, error));
    return;
  }
  if (thisRoute !== routeNo) return;
  if (!view || typeof view.render !== 'function') {
    main.replaceChildren(...placeholderCard(section));
    return;
  }

  main.replaceChildren();
  currentView = view;
  const ctx = { me: currentMe, api: API, navigate, toast };
  try {
    await view.render(main, ctx);
  } catch (error) {
    if (thisRoute !== routeNo) return;
    main.replaceChildren(...errorCard(section, error));
  }
}

// ---- Start ----

async function start() {
  try {
    const me = await get('/api/me');
    renderShell(me);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      await renderSignIn();
      return;
    }
    const main = document.getElementById('main') ?? root();
    main.replaceChildren();
    showError(main, error);
  }
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  window.addEventListener('hashchange', route);
  window.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      const box = document.getElementById('command-box');
      if (box) {
        event.preventDefault();
        box.focus();
      }
    }
  });
  start();
}
