// Settings → Client portal: portal accounts, the portal activity log and the online payments desk
// (docs/api-portal-admin.md). Pure logic lives in ./portal-model.js.

import { confirmDialog, ensureStylesheet, h, toast } from '../ui.js';
import {
  accountActions,
  accountRow,
  accountsPath,
  actionText,
  activityPath,
  activityRow,
  canManage,
  checkoutActionPath,
  checkoutActions,
  checkoutRow,
  checkoutStatusLabel,
  checkoutStatusOptions,
  checkoutsPath,
  clientNames,
  clientOptions,
  contactOptions,
  disablePath,
  errorMessage,
  localUrl,
  openAsClientPath,
  text,
  todayIn,
} from './portal-model.js';

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

let idNo = 0;
function uid(prefix) {
  idNo += 1;
  return prefix + '-' + idNo;
}

function table(caption, headers, rows, emptyText) {
  if (rows.length === 0) return h('p', { class: 'muted' }, emptyText);
  return h(
    'div',
    { class: 'portal__scroll' },
    h(
      'table',
      { class: 'table portal__table' },
      h('caption', { class: 'visually-hidden' }, caption),
      h('thead', {}, h('tr', {}, ...headers.map((label) => h('th', { scope: 'col' }, label)))),
      h('tbody', {}, ...rows),
    ),
  );
}

function alertOf(error, fallback) {
  return h('p', { class: 'error', role: 'alert' }, errorMessage(error, fallback));
}

function selectField(id, label, options, value) {
  const select = h(
    'select',
    { class: 'input', id },
    ...options.map((o) => h('option', { value: o.value, selected: o.value === value }, o.label)),
  );
  select.value = value;
  return { select, wrap: h('div', { class: 'portal__field' }, h('label', { for: id }, label), select) };
}

/** Open a same-site url in a new tab. Opens the tab first (inside the click) so it is not blocked. */
async function openInNewTab(getUrl) {
  const win = window.open('about:blank', '_blank');
  let url = '';
  try {
    url = localUrl(await getUrl());
  } catch (error) {
    if (win) win.close();
    throw error;
  }
  if (!url) {
    if (win) win.close();
    throw new Error('The server did not return a link to open.');
  }
  if (win) {
    win.opener = null;
    win.location.replace(url);
  } else {
    toast('Your browser blocked the new tab.', 'info', {
      label: 'Open',
      onClick: () => window.open(url, '_blank', 'noopener'),
    });
  }
  return url;
}

export async function renderPortalPanel(container, ctx) {
  ensureStylesheet('/css/views/settings-portal.css');
  let alive = true;
  const permissions = ctx.me?.permissions ?? [];
  const allowed = canManage(permissions);
  const isDemo = Boolean(ctx.me?.is_demo);
  const api = ctx.api;

  const root = h('div', { class: 'portal' }, h('h2', {}, 'Client portal'));
  container.replaceChildren(root);
  if (!allowed) {
    root.append(
      h(
        'p',
        { class: 'muted' },
        'Portal access, activity and online payments need the record payments permission. '
          + 'Ask a managing partner to change your role.',
      ),
    );
    return () => {
      alive = false;
    };
  }

  const state = {
    zone: '',
    accounts: [],
    pickClients: [],
    activity: [],
    activityClient: '',
    checkouts: [],
    checkoutStatus: 'PENDING',
  };
  let activityNo = 0;
  let checkoutNo = 0;

  // ---- sections ----
  const accountsStatus = h('p', { class: 'muted', role: 'status' });
  const accountsBox = h('div', { class: 'portal__box' });
  const inviteButton = h('button', { type: 'button', class: 'button button--primary' }, 'Invite a contact');
  inviteButton.addEventListener('click', () => openInvite());
  const accountsSection = h(
    'section',
    { class: 'portal__section', 'aria-labelledby': 'portal-accounts-title' },
    h(
      'div',
      { class: 'portal__head' },
      h('h3', { id: 'portal-accounts-title' }, 'Portal accounts'),
      inviteButton,
    ),
    isDemo
      ? h(
          'p',
          { class: 'muted portal__note' },
          'Demo edition: invitations go to the Outbox, nothing is emailed.',
        )
      : null,
    accountsStatus,
    accountsBox,
  );

  const activityStatus = h('p', { class: 'muted', role: 'status' });
  const activityBox = h('div', { class: 'portal__box' });
  const activityFilter = h('div', { class: 'portal__filters' });
  const activitySection = h(
    'section',
    { class: 'portal__section', 'aria-labelledby': 'portal-activity-title' },
    h('h3', { id: 'portal-activity-title' }, 'Activity'),
    activityFilter,
    activityStatus,
    activityBox,
  );

  const checkoutStatus = h('p', { class: 'muted', role: 'status' });
  const checkoutBox = h('div', { class: 'portal__box' });
  const checkoutFilter = h('div', { class: 'portal__filters' });
  const checkoutSection = h(
    'section',
    { class: 'portal__section', 'aria-labelledby': 'portal-payments-title' },
    h('h3', { id: 'portal-payments-title' }, 'Online payments'),
    checkoutFilter,
    checkoutStatus,
    checkoutBox,
  );

  root.append(accountsSection, activitySection, checkoutSection);

  // ---- data ----
  async function lookUpZone() {
    try {
      const day = todayIn('UTC');
      const q = '?from=' + day + '&to=' + day + '&scope=mine';
      const cal = await api.get('/api/calendar' + q);
      state.zone = text(cal?.firm_timezone);
    } catch {
      state.zone = '';
    }
  }

  async function lookUpClients() {
    const [options, aging] = await Promise.all([
      api.get('/api/reports/options').catch(() => null),
      api.get('/api/ar/aging').catch(() => null),
    ]);
    state.pickClients = clientOptions(options?.clients, aging?.rows);
  }

  function allClients() {
    return clientOptions(
      state.pickClients.map((o) => ({ id: o.value, name: o.label })),
      state.accounts,
    );
  }

  async function loadAccounts() {
    accountsStatus.textContent = 'Loading…';
    try {
      const data = await api.get(accountsPath());
      if (!alive) return;
      state.accounts = Array.isArray(data) ? data : [];
      accountsStatus.textContent = '';
      drawAccounts();
      drawActivityFilter();
      drawActivity();
    } catch (error) {
      if (!alive) return;
      accountsStatus.textContent = '';
      accountsBox.replaceChildren(alertOf(error, 'Portal accounts could not be loaded.'));
    }
  }

  async function loadActivity() {
    const token = ++activityNo;
    activityStatus.textContent = 'Loading…';
    try {
      const data = await api.get(activityPath(state.activityClient));
      if (!alive || token !== activityNo) return;
      state.activity = Array.isArray(data) ? data : [];
      activityStatus.textContent = '';
      drawActivity();
    } catch (error) {
      if (!alive || token !== activityNo) return;
      activityStatus.textContent = '';
      activityBox.replaceChildren(alertOf(error, 'The activity log could not be loaded.'));
    }
  }

  async function loadCheckouts() {
    const token = ++checkoutNo;
    checkoutStatus.textContent = 'Loading…';
    try {
      const data = await api.get(checkoutsPath(state.checkoutStatus));
      if (!alive || token !== checkoutNo) return;
      state.checkouts = Array.isArray(data) ? data : [];
      checkoutStatus.textContent = '';
      drawCheckouts();
    } catch (error) {
      if (!alive || token !== checkoutNo) return;
      checkoutStatus.textContent = '';
      checkoutBox.replaceChildren(alertOf(error, 'Online payments could not be loaded.'));
    }
  }

  // ---- accounts ----
  function drawAccounts() {
    const rows = state.accounts.map((account) => {
      const row = accountRow(account, state.zone);
      const can = accountActions(account, { canManage: allowed, isDemo });
      const buttons = [];
      if (can.openAsClient) {
        buttons.push(
          h(
            'button',
            {
              type: 'button',
              class: 'button',
              'aria-label': 'Open the portal as ' + row.contact,
              onclick: () => openAsClient(row),
            },
            'Open as client',
          ),
        );
      }
      if (can.disable) {
        buttons.push(
          h(
            'button',
            {
              type: 'button',
              class: 'button',
              'aria-label': 'Disable portal access for ' + row.contact,
              onclick: () => disable(row),
            },
            'Disable',
          ),
        );
      }
      return h(
        'tr',
        {},
        h('td', {}, row.client),
        h('td', {}, row.contact),
        h('td', { class: 'portal__email' }, row.email || '—'),
        h(
          'td',
          {},
          h('span', { class: 'portal__badge portal__badge--' + row.status.toLowerCase() }, row.statusLabel),
        ),
        h('td', {}, row.invited),
        h('td', {}, row.activated),
        h('td', {}, row.lastSignIn),
        h('td', { class: 'portal__actions-cell' }, h('div', { class: 'portal__actions' }, buttons)),
      );
    });
    accountsBox.replaceChildren(
      table(
        'Portal accounts',
        ['Client', 'Contact', 'Email', 'Status', 'Invited', 'Activated', 'Last sign-in', 'Actions'],
        rows,
        'No one has been invited to the portal yet.',
      ),
    );
  }

  async function disable(row) {
    const { confirmed } = await confirmDialog({
      title: 'Disable portal access?',
      body: row.contact + ' (' + row.client + ') will no longer be able to sign in, and an unused invitation '
        + 'link stops working.',
      confirmLabel: 'Disable',
    });
    if (!confirmed || !alive) return;
    try {
      await api.post(disablePath(row.id));
      toast('Portal access disabled for ' + row.contact + '.', 'success');
      await loadAccounts();
    } catch (error) {
      toast(errorMessage(error), 'error');
    }
  }

  async function openAsClient(row) {
    try {
      await openInNewTab(async () => (await api.post(openAsClientPath(row.id)))?.url);
      toast('Opened the portal as ' + row.contact + ' in a new tab.', 'success');
    } catch (error) {
      toast(errorMessage(error), 'error');
    }
  }

  // ---- invite dialog ----
  function openInvite() {
    const previous = document.activeElement;
    const titleId = uid('portal-invite-title');
    const clients = allClients();
    let clientId = clients[0]?.value ?? '';
    const client = selectField(uid('portal-invite-client'), 'Client', clients, clientId);
    const contactSlot = h('div', {});
    const message = h('div', { role: 'status', class: 'portal__invite-result' });
    const cancel = h('button', { type: 'button', class: 'button' }, 'Close');
    const send = h('button', { type: 'submit', class: 'button button--primary' }, 'Send invitation');
    let contact = null;

    function drawContacts() {
      const options = contactOptions(clientId, state.accounts);
      if (options.length === 0) {
        contact = null;
        contactSlot.replaceChildren(
          h('p', { class: 'muted' }, 'No contacts with an email address are listed for this client.'),
        );
        send.disabled = true;
        return;
      }
      contact = selectField(uid('portal-invite-contact'), 'Contact', options, options[0].value);
      contactSlot.replaceChildren(contact.wrap);
      send.disabled = false;
    }

    const form = h(
      'form',
      { class: 'portal__invite-form' },
      clients.length
        ? client.wrap
        : h('p', { class: 'muted' }, 'No clients are available to pick.'),
      contactSlot,
      h(
        'p',
        { class: 'muted portal__note' },
        'Inviting a contact who already has an account sends a fresh link; the old link stops working.',
      ),
      message,
      h('div', { class: 'dialog__actions' }, cancel, send),
    );
    const dialog = h(
      'dialog',
      { class: 'dialog portal__dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, 'Invite a contact to the portal'),
      form,
    );

    const close = () => {
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
    };

    client.select.addEventListener('change', () => {
      clientId = client.select.value;
      drawContacts();
    });
    cancel.addEventListener('click', close);
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      close();
    });
    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== 'Tab') return;
      const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => !node.disabled);
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (!contact || send.disabled) return;
      send.disabled = true;
      message.replaceChildren();
      try {
        const invited = await api.post(accountsPath(), { contact_id: contact.select.value });
        const name = text(invited?.display_name, 'The contact');
        const email = text(invited?.email);
        toast('Invitation for ' + name + ' queued in the Outbox.', 'success');
        const link = isDemo ? localUrl(invited?.invite_link) : '';
        message.replaceChildren(
          h('p', {}, 'Invitation queued for ' + name + (email ? ' (' + email + ')' : '') + '.'),
          link
            ? h(
                'p',
                {},
                'Demo edition: ',
                h(
                  'a',
                  { href: link, target: '_blank', rel: 'noopener' },
                  'open the invitation link in a new tab',
                ),
                '.',
              )
            : null,
        );
        await loadAccounts();
      } catch (error) {
        message.replaceChildren(h('p', { class: 'error', role: 'alert' }, errorMessage(error)));
      } finally {
        send.disabled = !contact;
      }
    });

    drawContacts();
    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    (clients.length ? client.select : cancel).focus();
  }

  // ---- activity ----
  function drawActivityFilter() {
    const options = [{ value: '', label: 'All clients' }, ...allClients()];
    const known = options.some((o) => o.value === state.activityClient);
    if (state.activityClient && !known) state.activityClient = '';
    const field = selectField('portal-activity-client', 'Client', options, state.activityClient);
    field.select.addEventListener('change', () => {
      state.activityClient = field.select.value;
      loadActivity();
    });
    activityFilter.replaceChildren(field.wrap);
  }

  function drawActivity() {
    const picked = state.pickClients.map((o) => ({ id: o.value, name: o.label }));
    const names = clientNames(picked, state.accounts);
    const rows = state.activity.map((item) => {
      const row = activityRow(item, state.zone, names);
      return h(
        'tr',
        {},
        h('td', {}, row.when),
        h('td', {}, row.client),
        h('td', {}, row.account),
        h('td', {}, row.label),
      );
    });
    const headers = ['Time', 'Client', 'Account', 'What happened'];
    activityBox.replaceChildren(table('Portal activity, newest first', headers, rows, 'No activity yet.'));
  }

  // ---- checkouts ----
  function drawCheckoutFilter() {
    const options = checkoutStatusOptions();
    const field = selectField('portal-checkout-status', 'Status', options, state.checkoutStatus);
    field.select.addEventListener('change', () => {
      state.checkoutStatus = field.select.value;
      loadCheckouts();
    });
    checkoutFilter.replaceChildren(field.wrap);
  }

  function drawCheckouts() {
    const rows = state.checkouts.map((checkout) => {
      const row = checkoutRow(checkout, state.zone);
      const buttons = checkoutActions(checkout, permissions).map((action) => {
        const words = actionText(action, row);
        return h(
          'button',
          {
            type: 'button',
            class: 'button',
            'aria-label': words.label + ' the payment of ' + row.amount + ' from ' + row.client,
            onclick: () => act(action, row),
          },
          words.label,
        );
      });
      const status = h(
        'span',
        { class: 'portal__badge portal__badge--' + row.status.toLowerCase() },
        row.statusLabel,
      );
      return h(
        'tr',
        {},
        h('td', {}, row.started),
        h('td', {}, row.client, row.invoices ? h('div', { class: 'muted portal__sub' }, row.invoices) : null),
        h('td', {}, row.method),
        h('td', { class: 'portal__money' }, row.amount),
        h('td', { class: 'portal__money' }, row.fee),
        h('td', {}, status, row.reason ? h('div', { class: 'muted portal__sub' }, row.reason) : null),
        h(
          'td',
          {},
          row.decidedBy,
          row.decidedAt ? h('div', { class: 'muted portal__sub' }, row.decidedAt) : null,
        ),
        h('td', { class: 'portal__actions-cell' }, h('div', { class: 'portal__actions' }, buttons)),
      );
    });
    checkoutBox.replaceChildren(
      table(
        'Online payments',
        ['Started', 'Client', 'Method', 'Amount', 'Fee', 'Status', 'Decided by', 'Actions'],
        rows,
        'No ' + checkoutStatusLabel(state.checkoutStatus).toLowerCase() + ' payments.',
      ),
    );
  }

  async function act(action, row) {
    const words = actionText(action, row);
    if (!words) return;
    const { confirmed, reason } = await confirmDialog({
      title: words.title,
      body: words.body,
      confirmLabel: words.confirm,
      requireReason: words.needsReason,
      minReasonLength: 3,
    });
    if (!confirmed || !alive) return;
    try {
      const path = checkoutActionPath(row.id, action);
      if (words.needsReason) await api.post(path, { reason });
      else await api.post(path);
      toast(words.done, 'success');
      await loadCheckouts();
    } catch (error) {
      toast(errorMessage(error), 'error');
    }
  }

  // ---- start ----
  drawCheckoutFilter();
  drawActivityFilter();
  await Promise.all([lookUpZone(), lookUpClients()]);
  if (!alive) return () => {};
  await Promise.all([loadAccounts(), loadActivity(), loadCheckouts()]);
  return () => {
    alive = false;
  };
}
