import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  accountActions,
  accountRow,
  accountStatusLabel,
  actionText,
  activityPath,
  activityRow,
  canManage,
  checkoutActionPath,
  checkoutActions,
  checkoutRow,
  checkoutStatusOptions,
  checkoutsPath,
  clientNames,
  clientOptions,
  contactOptions,
  disablePath,
  errorMessage,
  localUrl,
  methodLabel,
  money,
  openAsClientPath,
  text,
  todayIn,
  when,
} from '../../aegis/web/static/js/settings/portal-model.js';

const ZONE = 'America/New_York';

function noNullText(value) {
  const json = JSON.stringify(value);
  assert.ok(!/null|undefined|None/.test(json.replace(/"[a-zA-Z]+":/g, '')), json);
}

test('text hides null, undefined and None', () => {
  assert.equal(text(null, 'x'), 'x');
  assert.equal(text(undefined), '');
  assert.equal(text('None', '-'), '-');
  assert.equal(text('null'), '');
  assert.equal(text(' Dana '), 'Dana');
  assert.equal(text(0), '0');
});

test('permission check reads the permission list', () => {
  assert.equal(canManage(['record_payments']), true);
  assert.equal(canManage(['record_time']), false);
  assert.equal(canManage(undefined), false);
});

test('money and instants in the firm time zone', () => {
  assert.equal(money('1234.5'), '$1,234.50');
  assert.equal(money(null), '');
  assert.equal(money('abc'), '');
  assert.equal(when('2026-11-12T15:40:00Z', ZONE), 'Thu 12 Nov 2026, 10:40 AM');
  assert.equal(when('2026-12-08T03:00:00Z', ZONE), 'Mon 7 Dec 2026, 10:00 PM');
  assert.equal(when('2026-11-12T15:40:00Z', ''), 'Thu 12 Nov 2026, 3:40 PM');
  assert.equal(when(null, ZONE), '');
});

test('labels', () => {
  assert.equal(accountStatusLabel('INVITED'), 'Invited');
  assert.equal(accountStatusLabel('ACTIVE'), 'Active');
  assert.equal(accountStatusLabel('DISABLED'), 'Disabled');
  assert.equal(accountStatusLabel(null), 'Unknown');
  assert.equal(methodLabel('CARD'), 'Card');
  assert.equal(methodLabel('ACH'), 'ACH bank transfer');
  assert.deepEqual(
    checkoutStatusOptions().map((o) => o.value),
    ['PENDING', 'SETTLED', 'FAILED', 'RETURNED'],
  );
  assert.equal(checkoutStatusOptions()[0].label, 'Pending');
});

test('paths follow the API document', () => {
  assert.equal(disablePath('a b'), '/api/portal-accounts/a%20b/disable');
  assert.equal(openAsClientPath('x'), '/api/portal-accounts/x/open-as-client');
  assert.equal(activityPath(''), '/api/portal-activity?limit=100');
  assert.equal(activityPath('c1', 5000), '/api/portal-activity?client_id=c1&limit=1000');
  assert.equal(activityPath(null, 0), '/api/portal-activity?limit=100');
  assert.equal(checkoutsPath('settled'), '/api/checkouts?status=SETTLED');
  assert.equal(checkoutsPath('bogus'), '/api/checkouts?status=PENDING');
  assert.equal(checkoutActionPath('k', 'fail'), '/api/checkouts/k/fail');
});

test('localUrl only keeps same-site paths', () => {
  assert.equal(localUrl('/portal/#/signin/abc'), '/portal/#/signin/abc');
  assert.equal(localUrl('/portal/activate/tok'), '/portal/activate/tok');
  assert.equal(localUrl('//evil.example/x'), '');
  assert.equal(localUrl('https://evil.example/x'), '');
  assert.equal(localUrl('javascript:alert(1)'), '');
  assert.equal(localUrl(null), '');
});

test('errorMessage shows the API message', () => {
  assert.equal(errorMessage({ message: 'Only an active portal account can be opened as the client.' }),
    'Only an active portal account can be opened as the client.');
  assert.equal(errorMessage(null, 'Fallback'), 'Fallback');
});

test('account rows and actions', () => {
  const account = {
    account_id: 'a1', client_id: 'c1', client_name: 'Larkin Holdings', contact_id: 'p1',
    email: 'dana@larkin.example', display_name: 'Dana Larkin', status: 'INVITED',
    invited_at: '2026-10-02T14:12:00Z', activated_at: null, last_sign_in_at: null,
  };
  const row = accountRow(account, ZONE);
  assert.equal(row.client, 'Larkin Holdings');
  assert.equal(row.statusLabel, 'Invited');
  assert.equal(row.invited, 'Fri 2 Oct 2026, 10:12 AM');
  assert.equal(row.activated, 'Not yet');
  assert.equal(row.lastSignIn, 'Never');
  noNullText(row);
  noNullText(accountRow({}, ZONE));

  assert.deepEqual(accountActions(account, { canManage: true, isDemo: true }), {
    disable: true,
    openAsClient: false,
  });
  const active = { ...account, status: 'ACTIVE' };
  assert.equal(accountActions(active, { canManage: true, isDemo: true }).openAsClient, true);
  assert.equal(accountActions(active, { canManage: true, isDemo: false }).openAsClient, false);
  assert.equal(accountActions(active, { canManage: false, isDemo: true }).disable, false);
  assert.equal(accountActions({ ...account, status: 'DISABLED' }, { canManage: true }).disable, false);
});

test('activity rows look up the client name', () => {
  const names = clientNames([{ id: 'c1', name: 'Larkin Holdings' }]);
  const row = activityRow(
    {
      activity_id: 'v1', occurred_at: '2026-11-12T15:41:00Z', account_id: 'a1', account_name: 'Dana Larkin',
      client_id: 'c1', kind: 'VIEW_INVOICE', object_id: 'i1', label: 'Viewed invoice INV-26-1608',
    },
    ZONE,
    names,
  );
  assert.deepEqual(row, {
    id: 'v1',
    when: 'Thu 12 Nov 2026, 10:41 AM',
    client: 'Larkin Holdings',
    account: 'Dana Larkin',
    label: 'Viewed invoice INV-26-1608',
  });
  noNullText(activityRow({ client_id: null, account_name: null }, ZONE));
});

test('checkout rows and actions', () => {
  const pending = {
    checkout_id: 'k1', client_id: 'c1', client_name: 'Larkin Holdings', account_id: null, method: 'CARD',
    amount: '1234.00', fee_amount: '36.09', status: 'PENDING', payment_id: null, failure_reason: null,
    decided_by: null, decided_by_name: null, decided_at: null, started_at: '2026-11-16T14:58:40Z',
    invoices: [{ invoice_id: 'i1', invoice_number: 'INV-26-1608', amount: '1234.00' }],
  };
  const row = checkoutRow(pending, ZONE);
  assert.equal(row.amount, '$1,234.00');
  assert.equal(row.fee, '$36.09');
  assert.equal(row.method, 'Card');
  assert.equal(row.started, 'Mon 16 Nov 2026, 9:58 AM');
  assert.equal(row.decidedBy, 'Not yet');
  assert.equal(row.invoices, 'INV-26-1608');
  noNullText(row);
  noNullText(checkoutRow({}, ZONE));

  const perms = ['record_payments'];
  assert.deepEqual(checkoutActions(pending, perms), ['settle', 'fail']);
  assert.deepEqual(checkoutActions({ status: 'SETTLED' }, perms), ['return']);
  assert.deepEqual(checkoutActions({ status: 'FAILED' }, perms), []);
  assert.deepEqual(checkoutActions(pending, ['view_billing']), []);
  assert.deepEqual(checkoutActions(pending, undefined), []);
});

test('action text asks for a reason only to fail or return', () => {
  const row = { amount: '$100.00', client: 'Larkin Holdings' };
  assert.equal(actionText('settle', row).needsReason, false);
  assert.equal(actionText('fail', row).needsReason, true);
  assert.equal(actionText('return', row).needsReason, true);
  assert.match(actionText('settle', row).body, /\$100\.00 from Larkin Holdings/);
  assert.equal(actionText('nope', row), null);
});

test('client and contact pickers', () => {
  const person = (clientId, clientName, contactId, name, email) => ({
    client_id: clientId, client_name: clientName, contact_id: contactId, display_name: name, email,
  });
  const accounts = [
    person('c2', 'Osei Partners', 'p2', 'Kwame Osei', 'k@o.example'),
    person('c1', 'Larkin Holdings', 'p1', 'Dana Larkin', 'd@l.example'),
    person('c1', 'Larkin Holdings', 'p3', 'No Mail', null),
  ];
  assert.deepEqual(clientOptions([{ id: 'c3', name: 'Abbot & Lane' }], accounts), [
    { value: 'c3', label: 'Abbot & Lane' },
    { value: 'c1', label: 'Larkin Holdings' },
    { value: 'c2', label: 'Osei Partners' },
  ]);
  assert.deepEqual(contactOptions('c1', accounts), [{ value: 'p1', label: 'Dana Larkin (d@l.example)' }]);
  assert.deepEqual(contactOptions('', accounts), []);
  assert.deepEqual(contactOptions('c9', accounts), []);
});

test('todayIn uses the firm zone', () => {
  const now = new Date('2026-11-17T03:00:00Z');
  assert.equal(todayIn(ZONE, now), '2026-11-16');
  assert.equal(todayIn('', now), '2026-11-17');
  assert.equal(todayIn('Not/AZone', now), '2026-11-17');
});

test('the portal panel module loads and settings lists the tab', async () => {
  const panel = await import('../../aegis/web/static/js/settings/portal-panel.js');
  assert.equal(typeof panel.renderPortalPanel, 'function');
  const view = await import('../../aegis/web/static/js/views/settings.js');
  assert.equal(typeof view.render, 'function');
});
