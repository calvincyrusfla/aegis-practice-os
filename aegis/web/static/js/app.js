// Aegis front-end shell: sign-in screen, title bar, navigation per permission, hash routing.

import { ApiError, del, get, post } from './api.js';
import { initials } from './format.js';

// Each section is shown when the user holds any one of its permissions.
export const SECTIONS = [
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
    id: 'matters',
    label: 'Matters',
    anyOf: ['view_all_matters', 'record_time'],
    contains: 'The matters you can see, with their clients, teams and budgets.',
    arrives: 'Arrives in a later batch',
  },
  {
    id: 'billing',
    label: 'Billing',
    anyOf: ['review_prebills'],
    contains: 'Prebills, bill runs, invoices and payments.',
    arrives: 'Arrives in batch 5',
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

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const root = () => document.getElementById('root');

function showError(container, error) {
  const message = error instanceof Error ? error.message : String(error);
  container.append(el('p', { class: 'error', role: 'alert' }, message));
}

// ---- Sign-in ----

async function renderSignIn() {
  const panel = el('div', { class: 'card signin__panel' });
  const page = el('main', { class: 'signin', id: 'main' }, panel);
  root().replaceChildren(page);
  panel.append(el('h1', {}, 'Aegis Practice OS'));

  let options;
  try {
    options = await get('/api/demo/sign-in-options');
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.code === 'NOT_FOUND') {
      panel.append(
        el('p', { class: 'muted' }, 'Signing in with a password arrives in a later batch of Aegis.'),
      );
      return;
    }
    showError(panel, error);
    return;
  }

  panel.append(
    el('p', { class: 'muted' }, 'Demo data. Choose who to sign in as; every role sees a different Aegis.'),
  );
  const list = el('ul', { class: 'signin__list' });
  for (const option of options.options) {
    const button = el(
      'button',
      {
        type: 'button',
        class: 'button signin__option',
        'data-role-key': option.role_key,
        onclick: () => signIn(option.user_id, button, panel),
      },
      el(
        'span',
        { class: 'signin__who' },
        el('span', {}, 'Sign in as ' + option.full_name),
        el('span', { class: 'signin__title' }, option.title),
      ),
      el('span', { class: 'pill' }, option.role_label),
    );
    list.append(el('li', {}, button));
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
    window.location.hash = '';
    renderSignIn();
  }
}

// ---- Shell ----

let currentMe = null;

function renderTitleBar(me) {
  const menuList = el(
    'ul',
    { class: 'user-menu__list', id: 'user-menu', role: 'menu', hidden: true },
    el(
      'li',
      { role: 'none' },
      el('button', { type: 'button', class: 'button', role: 'menuitem', onclick: signOut }, 'Sign out'),
    ),
  );
  const menuButton = el(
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
    el('span', { class: 'avatar', 'aria-hidden': 'true' }, initials(me.full_name)),
    el('span', {}, me.full_name),
  );
  menuList.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      menuList.hidden = true;
      menuButton.setAttribute('aria-expanded', 'false');
      menuButton.focus();
    }
  });

  return el(
    'header',
    { class: 'titlebar', role: 'banner' },
    el('span', { class: 'titlebar__name' }, 'AEGIS'),
    me.is_demo ? el('span', { class: 'demo-marker' }, 'Demo data') : null,
    el('span', { class: 'titlebar__spacer' }),
    el('input', {
      id: 'command-box',
      class: 'command-box',
      type: 'search',
      placeholder: 'Search or run a command (Ctrl+K)',
      'aria-label': 'Command box',
    }),
    el('div', { id: 'timer-slot', class: 'timer-slot', 'aria-label': 'Timer' }),
    el('div', { class: 'user-menu' }, menuButton, menuList),
  );
}

function renderNav(sections) {
  const list = el('ul');
  for (const section of sections) {
    list.append(el('li', {}, el('a', { href: '#/' + section.id, 'data-section': section.id }, section.label)));
  }
  return el('nav', { class: 'nav', 'aria-label': 'Sections' }, list);
}

function renderShell(me) {
  currentMe = me;
  const sections = visibleSections(me.permissions);
  const main = el('main', { class: 'main', id: 'main', tabindex: '-1' });
  const app = el('div', { class: 'app' }, renderTitleBar(me), renderNav(sections), main);
  root().replaceChildren(app);
  route();
}

function route() {
  if (!currentMe) return;
  const sections = visibleSections(currentMe.permissions);
  const main = document.getElementById('main');
  if (!main) return;
  const wanted = window.location.hash.replace(/^#\/?/, '');
  const section = sections.find((s) => s.id === wanted) ?? sections[0];

  for (const link of document.querySelectorAll('.nav a')) {
    if (section && link.dataset.section === section.id) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }

  if (!section) {
    main.replaceChildren(
      el(
        'div',
        { class: 'card' },
        el('h1', {}, 'Nothing to show yet'),
        el('p', { class: 'muted' }, 'Your role has no sections. Ask a managing partner to change your role.'),
      ),
    );
    return;
  }
  main.replaceChildren(
    el('h1', {}, section.label),
    el(
      'div',
      { class: 'card' },
      el('h2', {}, 'Coming soon'),
      el('p', {}, section.contains),
      el('p', { class: 'muted' }, section.arrives),
    ),
  );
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
