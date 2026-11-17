import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  activityPath,
  activityRow,
  bannerText,
  canReadActivity,
  canSeeSupport,
  groupActivity,
  isManagingPartner,
  kindLabel,
  kindOptions,
  minutesLabel,
  sessionActionPath,
  sessionRow,
  sessionsPath,
  splitSessions,
  statusLabel,
  timeLeft,
} from '../../aegis/web/static/js/settings/support-model.js';

const ZONE = 'America/New_York';
const MP = { role_keys: ['MANAGING_PARTNER'], permissions: [] };
const AUDITOR = { role_keys: ['STAFF'], permissions: ['view_audit_log'] };
const STAFF = { role_keys: ['STAFF'], permissions: ['record_time'] };

function noNullText(value) {
  const json = JSON.stringify(value);
  assert.ok(!/null|undefined|None/.test(json.replace(/"[a-zA-Z]+":/g, '')), json);
}

const SESSION = {
  session_id: 'aaaa-1',
  technician_id: 'tech-1',
  technician_name: 'Sam Rivera',
  reason: 'Import failed on the second step; need to read the log.',
  requested_minutes: 120,
  status: 'APPROVED',
  requested_at: '2026-11-16T09:00:00Z',
  decided_by: 'mp-1',
  decided_by_name: 'Hannah Kerr',
  decided_at: '2026-11-16T09:05:00Z',
  decision_note: 'Go ahead',
  starts_at: '2026-11-16T09:05:00Z',
  expires_at: '2026-11-16T11:05:00Z',
  ended_by: null,
  ended_at: null,
};

test('who may see the tab and its parts', () => {
  assert.equal(isManagingPartner(MP), true);
  assert.equal(isManagingPartner(AUDITOR), false);
  assert.equal(canReadActivity(MP), true);
  assert.equal(canReadActivity(AUDITOR), true);
  assert.equal(canReadActivity(STAFF), false);
  assert.equal(canSeeSupport(STAFF), false);
  assert.equal(canSeeSupport(null), false);
  assert.equal(canSeeSupport(AUDITOR), true);
});

test('status and kind labels', () => {
  assert.equal(statusLabel('REQUESTED'), 'Waiting for your answer');
  assert.equal(statusLabel('approved'), 'Running');
  assert.equal(statusLabel(null), 'Unknown');
  assert.equal(statusLabel('None'), 'Unknown');
  assert.equal(kindLabel('DATA_VIEW'), 'Viewed client data');
  assert.equal(kindLabel(undefined), 'Activity');
  const options = kindOptions();
  assert.deepEqual(options[0], { value: '', label: 'All activity' });
  assert.equal(options.length, 11);
  noNullText(options);
});

test('minutesLabel', () => {
  assert.equal(minutesLabel(120), '2 hours');
  assert.equal(minutesLabel(90), '1 hour 30 minutes');
  assert.equal(minutesLabel(61), '1 hour 1 minute');
  assert.equal(minutesLabel(45), '45 minutes');
  assert.equal(minutesLabel(1), '1 minute');
  assert.equal(minutesLabel(0), '');
  assert.equal(minutesLabel(null), '');
  assert.equal(minutesLabel('abc'), '');
});

test('timeLeft', () => {
  const now = new Date('2026-11-16T10:00:00Z');
  assert.equal(timeLeft('2026-11-16T11:05:00Z', now), '1 hour 5 minutes left');
  assert.equal(timeLeft('2026-11-16T10:00:30Z', now), 'Less than a minute left');
  assert.equal(timeLeft('2026-11-16T09:00:00Z', now), 'Time is up');
  assert.equal(timeLeft(null, now), '');
  assert.equal(timeLeft('not a time', now), '');
});

test('paths', () => {
  assert.equal(sessionsPath(), '/api/support-sessions');
  assert.equal(sessionsPath('requested'), '/api/support-sessions?status=REQUESTED');
  assert.equal(sessionsPath('BOGUS'), '/api/support-sessions');
  assert.equal(sessionActionPath('a/b', 'approve'), '/api/support-sessions/a%2Fb/approve');
  assert.equal(activityPath(''), '/api/technician-activity?limit=200');
  assert.equal(activityPath('data_view', 50), '/api/technician-activity?kind=DATA_VIEW&limit=50');
  assert.equal(activityPath('NOPE', 5000), '/api/technician-activity?limit=1000');
});

test('splitSessions keeps the order given', () => {
  const list = [
    { session_id: '1', status: 'REQUESTED' },
    { session_id: '2', status: 'APPROVED' },
    { session_id: '3', status: 'DENIED' },
    { session_id: '4', status: 'REQUESTED' },
    { session_id: '5', status: 'EXPIRED' },
  ];
  const out = splitSessions(list);
  assert.deepEqual(out.pending.map((s) => s.session_id), ['1', '4']);
  assert.deepEqual(out.approved.map((s) => s.session_id), ['2']);
  assert.deepEqual(out.past.map((s) => s.session_id), ['3', '5']);
  assert.deepEqual(splitSessions(null), { pending: [], approved: [], past: [] });
});

test('sessionRow for a running session', () => {
  const row = sessionRow(SESSION, ZONE, new Date('2026-11-16T10:00:00Z'));
  assert.equal(row.technician, 'Sam Rivera');
  assert.equal(row.length, '2 hours');
  assert.equal(row.statusLabel, 'Running');
  assert.equal(row.left, '1 hour 5 minutes left');
  assert.equal(row.decidedBy, 'Hannah Kerr');
  assert.ok(row.endsAt.includes('6:05'), row.endsAt);
  assert.equal(row.outcome, '');
  noNullText(row);
});

test('sessionRow never shows null', () => {
  const row = sessionRow({ status: 'DENIED', decided_by_name: null, reason: 'None' }, ZONE);
  assert.equal(row.technician, 'Your technician');
  assert.equal(row.reason, 'No reason given.');
  assert.equal(row.length, 'Length not given');
  assert.equal(row.outcome, 'Denied');
  noNullText(row);
  noNullText(sessionRow(null, ''));
  assert.equal(sessionRow({ status: 'ENDED' }, ZONE).outcome, 'Ended early');
});

test('activityRow', () => {
  const row = activityRow(
    {
      activity_id: 'x',
      technician_name: null,
      kind: 'SIGN_IN_FAILED',
      detail: 'Unknown username',
      path: null,
    },
    ZONE,
  );
  assert.equal(row.technician, 'Unknown technician');
  assert.equal(row.kindLabel, 'Failed sign-in');
  assert.equal(row.path, '');
  noNullText(row);
});

test('groupActivity gathers DATA_VIEW rows by session, newest first', () => {
  const rows = [
    { activity_id: '1', kind: 'DATA_VIEW', session_id: 's1', technician_name: 'Sam Rivera',
      path: '/api/clients/7', occurred_at: '2026-11-16T10:30:00Z' },
    { activity_id: '2', kind: 'DATA_VIEW', session_id: 's1', technician_name: 'Sam Rivera',
      path: '/api/clients', occurred_at: '2026-11-16T10:20:00Z' },
    { activity_id: '3', kind: 'SETTINGS_CHANGE', session_id: null, technician_name: 'Sam Rivera',
      detail: 'Changed the firm name', occurred_at: '2026-11-16T10:10:00Z' },
    { activity_id: '4', kind: 'DATA_VIEW', session_id: 's1', technician_name: 'Sam Rivera',
      path: '/api/invoices', occurred_at: '2026-11-16T10:05:00Z' },
    { activity_id: '5', kind: 'SUPPORT_APPROVED', session_id: 's1', technician_name: 'Sam Rivera',
      occurred_at: '2026-11-16T09:05:00Z' },
    { activity_id: '6', kind: 'DATA_VIEW', session_id: null, path: '/x',
      occurred_at: '2026-11-16T09:00:00Z' },
  ];
  const out = groupActivity(rows, ZONE);
  assert.deepEqual(out.map((e) => e.type), ['group', 'row', 'row', 'row']);
  const group = out[0];
  assert.equal(group.sessionId, 's1');
  assert.equal(group.count, 3);
  assert.deepEqual(group.rows.map((r) => r.id), ['1', '2', '4']);
  assert.equal(group.summary, 'Sam Rivera viewed 3 client-data screens during one support session');
  assert.equal(out[1].row.id, '3');
  noNullText(out);
  assert.deepEqual(groupActivity(null), []);
});

test('bannerText', () => {
  assert.equal(bannerText([], ZONE), '');
  assert.equal(bannerText([{ status: 'REQUESTED' }], ZONE), '');
  const words = bannerText([SESSION], ZONE);
  assert.ok(words.startsWith('Support session running: Sam Rivera can view client data until '), words);
});

test('the panel module loads and settings keeps lines short', async () => {
  const panel = await import('../../aegis/web/static/js/settings/support-panel.js');
  assert.equal(typeof panel.renderSupportPanel, 'function');
  const view = await import('../../aegis/web/static/js/views/settings.js');
  assert.deepEqual(view.visibleTabs(STAFF).map((t) => t.id), ['import', 'outbox', 'portal']);
  assert.ok(view.visibleTabs(MP).some((t) => t.id === 'support'));
  assert.ok(view.visibleTabs(AUDITOR).some((t) => t.id === 'support'));
  assert.ok(!view.visibleTabs(undefined).some((t) => t.id === 'support'));
  const files = [
    'aegis/web/static/js/settings/support-panel.js',
    'aegis/web/static/js/settings/support-model.js',
    'aegis/web/static/js/views/settings.js',
  ];
  for (const file of files) {
    const lines = readFileSync(new URL('../../' + file, import.meta.url), 'utf8').split('\n');
    lines.forEach((line, i) => assert.ok(line.length < 110, file + ':' + (i + 1) + ' is too long'));
  }
});
