// Settings: a row of tabs, each lazy-loading its panel module (Import from Timeslips, Outbox,
// Client portal, Support access, Reset demo data, in ../settings/); more tabs are added to TABS. A tab
// with visible(me) is shown only to users it returns true for.

import { ensureStylesheet, h } from '../ui.js';

const TABS = [
  {
    id: 'import',
    label: 'Import from Timeslips',
    load: () => import('../settings/import-panel.js'),
    entry: 'renderImportPanel',
  },
  {
    id: 'outbox',
    label: 'Outbox',
    load: () => import('../settings/outbox-panel.js'),
    entry: 'renderOutboxPanel',
  },
  {
    id: 'portal',
    label: 'Client portal',
    load: () => import('../settings/portal-panel.js'),
    entry: 'renderPortalPanel',
  },
  {
    id: 'support',
    label: 'Support access',
    load: () => import('../settings/support-panel.js'),
    entry: 'renderSupportPanel',
    visible: (me) => hasRole(me, 'MANAGING_PARTNER') || hasPermission(me, 'view_audit_log'),
  },
  {
    id: 'demo',
    label: 'Reset demo data',
    load: () => import('../settings/demo-panel.js'),
    entry: 'renderDemoPanel',
    visible: (me) => me?.is_demo === true && hasPermission(me, 'reset_demo'),
  },
];

function hasRole(me, role) {
  return Array.isArray(me?.role_keys) && me.role_keys.includes(role);
}

function hasPermission(me, permission) {
  return Array.isArray(me?.permissions) && me.permissions.includes(permission);
}

/** The tabs this user may see (a tab without visible() is shown to everyone). */
export function visibleTabs(me) {
  return TABS.filter((tab) => typeof tab.visible !== 'function' || tab.visible(me));
}

let cleanup = null;

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error ?? 'Something went wrong.');
}

/** Update the hash without firing hashchange, so the view is not re-rendered. */
function setHash(hash) {
  if (window.location.hash === hash) return;
  window.history.replaceState(null, '', hash);
}

function tabFromHash(tabs) {
  const part = window.location.hash.replace(/^#\/?/, '').split(/[?]/)[0].split('/')[1] ?? '';
  return tabs.find((tab) => tab.id === part) ?? tabs[0];
}

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/import.css');
  let alive = true;
  let panelCleanup = null;
  let loadNo = 0;
  const stopPanel = () => {
    if (typeof panelCleanup === 'function') {
      try {
        panelCleanup();
      } catch (error) {
        console.error('Could not unmount the settings panel', error);
      }
    }
    panelCleanup = null;
  };
  cleanup = () => {
    alive = false;
    stopPanel();
  };

  const tabs = visibleTabs(ctx?.me);
  let current = tabFromHash(tabs);
  const buttons = new Map();
  for (const tab of tabs) {
    buttons.set(
      tab.id,
      h(
        'button',
        {
          type: 'button',
          role: 'tab',
          id: 'settings-tab-' + tab.id,
          class: 'settings__tab',
          'aria-controls': 'settings-panel',
          onclick: () => choose(tab),
        },
        tab.label,
      ),
    );
  }
  const tablist = h(
    'div',
    { class: 'settings__tabs', role: 'tablist', 'aria-label': 'Settings' },
    ...buttons.values(),
  );
  tablist.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
    const index = tabs.indexOf(current);
    const step = event.key === 'ArrowRight' ? 1 : -1;
    const next = tabs[(index + step + tabs.length) % tabs.length];
    event.preventDefault();
    choose(next);
    buttons.get(next.id).focus();
  });
  const body = h('div', { class: 'settings__body', role: 'tabpanel', id: 'settings-panel', tabindex: '-1' });
  container.replaceChildren(h('div', { class: 'settings' }, h('h1', {}, 'Settings'), tablist, body));

  function setTabs() {
    for (const tab of tabs) {
      const button = buttons.get(tab.id);
      const on = tab === current;
      button.setAttribute('aria-selected', String(on));
      button.setAttribute('tabindex', on ? '0' : '-1');
      button.classList.toggle('settings__tab--active', on);
      if (on) body.setAttribute('aria-labelledby', button.id);
    }
  }

  function choose(tab) {
    if (tab === current) return;
    current = tab;
    setHash('#/settings/' + tab.id);
    draw();
  }

  async function draw() {
    setTabs();
    stopPanel();
    const token = ++loadNo;
    const tab = current;
    const pane = h('div', { class: 'settings__pane' }, h('p', { class: 'muted' }, 'Loading…'));
    body.replaceChildren(pane);
    let module;
    try {
      module = await tab.load();
    } catch {
      module = null;
    }
    if (!alive || token !== loadNo) return;
    if (!module || typeof module[tab.entry] !== 'function') {
      pane.replaceChildren(h('p', { class: 'error', role: 'alert' }, tab.label + ' could not be loaded'));
      return;
    }
    pane.replaceChildren();
    try {
      const result = await module[tab.entry](pane, ctx);
      let stop = null;
      if (typeof result === 'function') stop = result;
      else if (result && typeof result.unmount === 'function') stop = () => result.unmount();
      if (!alive || token !== loadNo) {
        if (stop) stop();
        return;
      }
      panelCleanup = stop;
    } catch (error) {
      if (alive && token === loadNo) {
        pane.replaceChildren(h('p', { class: 'error', role: 'alert' }, messageOf(error)));
      }
    }
  }

  await draw();
}
