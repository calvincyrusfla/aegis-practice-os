import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  BOARD_COLUMNS,
  HIDDEN_MATTER_TEXT,
  allowedActions,
  buildTerms,
  columnFor,
  engagementText,
  groupByStatus,
  hitMatterText,
  kindBadge,
  openHitCount,
  parseAliases,
  prospectErrors,
  prospectPayload,
  resolutionErrors,
  resolutionOptions,
  resolutionPayload,
  scoreText,
  signingOpen,
  sortHits,
  statusLabel,
} from '../../aegis/web/static/js/intake/intake-model.js';

const ALL = ['manage_conflicts', 'open_close_matters'];

test('the board has its columns in order, Cleared and Waived together', () => {
  assert.deepEqual(
    BOARD_COLUMNS.map((c) => c.label),
    ['Draft', 'Conflict check', 'Cleared / Waived', 'Engagement sent', 'Engaged', 'Opened', 'Declined'],
  );
  assert.equal(columnFor('WAIVED'), 'CLEARED');
  assert.equal(columnFor('CLEARED'), 'CLEARED');
  assert.equal(columnFor('NOPE'), null);
  assert.equal(statusLabel('ENGAGEMENT_SENT'), 'Engagement sent');
});

test('groupByStatus puts each prospect in its column, newest first', () => {
  const groups = groupByStatus([
    { prospect_id: 'a', status: 'DRAFT', created_at: '2026-11-01T10:00:00Z' },
    { prospect_id: 'b', status: 'WAIVED', created_at: '2026-11-02T10:00:00Z' },
    { prospect_id: 'c', status: 'CLEARED', created_at: '2026-11-03T10:00:00Z' },
    { prospect_id: 'd', status: 'DECLINED', created_at: '2026-11-01T10:00:00Z' },
    { prospect_id: 'e', status: 'DRAFT', created_at: '2026-11-05T10:00:00Z' },
    { prospect_id: 'x', status: 'UNKNOWN' },
  ]);
  const by = Object.fromEntries(groups.map((g) => [g.key, g.prospects.map((p) => p.prospect_id)]));
  assert.deepEqual(by.DRAFT, ['e', 'a']);
  assert.deepEqual(by.CLEARED, ['c', 'b']);
  assert.deepEqual(by.DECLINED, ['d']);
  assert.deepEqual(by.OPENED, []);
  assert.equal(groups.length, 7);
  assert.deepEqual(groupByStatus(null).flatMap((g) => g.prospects), []);
});

test('kindBadge gives each hit kind its colour', () => {
  assert.deepEqual(kindBadge('CURRENT_CLIENT_ADVERSE'), { label: 'Current client on the other side', tone: 'red' });
  assert.deepEqual(kindBadge('FORMER_CLIENT_ADVERSE'), { label: 'Former client', tone: 'amber' });
  assert.deepEqual(kindBadge('ADVERSE_IN_OTHER_MATTER'), { label: 'Adverse elsewhere', tone: 'amber' });
  assert.deepEqual(kindBadge('SAME_PARTY_OTHER_SIDE'), { label: 'Same party other side', tone: 'amber' });
  assert.deepEqual(kindBadge('NAME_SIMILAR'), { label: 'Similar name', tone: 'grey' });
  assert.equal(kindBadge('SOMETHING_NEW').tone, 'grey');
  assert.equal(kindBadge(null).label, 'Hit');
});

test('sortHits puts the most serious first, then the highest score', () => {
  const hits = [
    { hit_id: 1, kind: 'NAME_SIMILAR', score: '0.95' },
    { hit_id: 2, kind: 'FORMER_CLIENT_ADVERSE', score: '0.80' },
    { hit_id: 3, kind: 'CURRENT_CLIENT_ADVERSE', score: '0.70' },
    { hit_id: 4, kind: 'FORMER_CLIENT_ADVERSE', score: '0.99' },
  ];
  assert.deepEqual(sortHits(hits).map((h) => h.hit_id), [3, 4, 2, 1]);
  assert.deepEqual(hits.map((h) => h.hit_id), [1, 2, 3, 4]);
});

test('open hits, score text and the matter of a hit', () => {
  assert.equal(openHitCount([{ resolution: 'OPEN' }, { resolution: 'CLEARED' }, { resolution: null }]), 2);
  assert.equal(scoreText('0.912'), '91%');
  assert.equal(scoreText(1), '100%');
  assert.equal(scoreText(null), '');
  assert.equal(hitMatterText({ hidden: true, matter_number: '2026-0001-001' }), HIDDEN_MATTER_TEXT);
  assert.equal(
    hitMatterText({ matter_number: '2026-0001-001', matter_title: 'Lease', client_name: 'Acme' }),
    '2026-0001-001 Lease (Acme)',
  );
  assert.equal(hitMatterText({ client_name: 'Acme' }), 'Acme');
  assert.equal(hitMatterText({}), 'No matter');
});

test('a hit on a current client with no matter shows the open matter count', () => {
  assert.equal(
    hitMatterText({ client_name: 'Acme', open_matter_count: 3 }),
    'Current client · 3 open matters',
  );
  assert.equal(hitMatterText({ client_name: 'Acme', open_matter_count: 1 }), 'Current client · 1 open matter');
  assert.equal(hitMatterText({ client_name: 'Acme', open_matter_count: 0 }), 'Current client · 0 open matters');
  assert.equal(
    hitMatterText({ matter_number: '2026-0001-001', client_name: 'Acme', open_matter_count: 3 }),
    '2026-0001-001 (Acme)',
  );
  assert.equal(hitMatterText({ hidden: true, open_matter_count: 3 }), HIDDEN_MATTER_TEXT);
});

test('the prospect payload sends the contact name', () => {
  const body = prospectPayload({ kind: 'ORGANIZATION', name: 'Acme', contact_name: ' Ann Lee ' });
  assert.equal(body.contact_name, 'Ann Lee');
  assert.equal(prospectPayload({ kind: 'PERSON', name: 'Bo' }).contact_name, null);
});

test('a current client on the other side can only be waived', () => {
  assert.deepEqual(resolutionOptions({ kind: 'CURRENT_CLIENT_ADVERSE' }), ['WAIVED']);
  assert.deepEqual(resolutionOptions({ kind: 'NAME_SIMILAR' }), ['CLEARED', 'WAIVED']);
  const current = { kind: 'CURRENT_CLIENT_ADVERSE' };
  assert.deepEqual(resolutionErrors(current, { resolution: 'CLEARED', reason: 'Different' }), [
    'This hit can only be waived.',
  ]);
});

test('resolution needs a reason, and a waiver needs who and when', () => {
  const hit = { kind: 'NAME_SIMILAR' };
  assert.deepEqual(resolutionErrors(hit, { resolution: 'CLEARED', reason: 'Different company' }), []);
  assert.deepEqual(resolutionErrors(hit, { resolution: 'CLEARED', reason: '  ' }), ['Give a reason.']);
  assert.deepEqual(resolutionErrors(hit, { resolution: 'WAIVED', reason: 'Consent', consent_by: '', consent_on: '' }), [
    'Say who gave consent.',
    'Give the date consent was given.',
  ]);
  assert.deepEqual(
    resolutionPayload({ resolution: 'WAIVED', reason: ' ok ', consent_by: ' Ann ', consent_on: '2026-11-10' }),
    { resolution: 'WAIVED', reason: 'ok', consent_by: 'Ann', consent_on: '2026-11-10' },
  );
  assert.deepEqual(resolutionPayload({ resolution: 'CLEARED', reason: 'x', consent_by: 'Ann' }), {
    resolution: 'CLEARED',
    reason: 'x',
  });
});

test('the prospect payload splits aliases and keeps only the terms of the arrangement', () => {
  assert.deepEqual(parseAliases('Acme, Acme Inc.\nACME;  '), ['Acme', 'Acme Inc.', 'ACME']);
  const body = prospectPayload({
    kind: 'ORGANIZATION',
    name: ' Corvane Freight LLC ',
    aliases: 'Corvane',
    email: '',
    city: 'Westmark',
    practice_area: 'Litigation',
    matter_title: 'Cargo claim',
    responsible_attorney_id: 'u1',
    billing_arrangement: 'FLAT_FEE',
    terms: { flat_fee_amount: '5000', contingency_percent: '30', payment_terms_days: '30', scope: '' },
  });
  assert.equal(body.name, 'Corvane Freight LLC');
  assert.deepEqual(body.aliases, ['Corvane']);
  assert.equal(body.email, null);
  assert.equal(body.city, 'Westmark');
  assert.deepEqual(body.terms, { flat_fee_amount: '5000', payment_terms_days: 30 });
  assert.deepEqual(buildTerms('PRO_BONO', { scope: 'Advice', retainer_amount: '1' }), { scope: 'Advice' });
  assert.deepEqual(prospectErrors({ name: '' }), ['Give the prospect a name.']);
  assert.deepEqual(prospectErrors({ name: 'A', email: 'bad' }), ['The email address is not valid.']);
});

test('allowedActions: the letter can be sent only when every hit is resolved', () => {
  const search = { hits: [{ resolution: 'OPEN' }, { resolution: 'CLEARED' }] };
  const open = allowedActions({ status: 'CONFLICT_CHECK' }, { search, permissions: ALL });
  assert.equal(open.sendEngagement, false);
  assert.equal(open.sendBlockedReason, 'Resolve every hit first (1 open).');
  assert.equal(open.resolve, true);
  assert.equal(open.edit, true);

  const none = allowedActions({ status: 'DRAFT' }, { search: null, permissions: ALL });
  assert.equal(none.sendEngagement, false);
  assert.equal(none.sendBlockedReason, 'Run a conflict search first.');

  const done = { hits: [{ resolution: 'WAIVED' }] };
  const ready = allowedActions({ status: 'WAIVED' }, { search: done, permissions: ALL });
  assert.equal(ready.sendEngagement, true);
  assert.equal(ready.showSend, true);
  assert.equal(ready.openMatter, false);
});

test('allowedActions follows the status and the permissions', () => {
  const engaged = allowedActions({ status: 'ENGAGED' }, { search: { hits: [] }, permissions: ALL });
  assert.equal(engaged.openMatter, true);
  assert.equal(engaged.edit, false);
  assert.equal(engaged.showSend, false);
  assert.equal(engaged.showEngagement, true);

  const noOpen = allowedActions({ status: 'ENGAGED' }, { permissions: ['manage_conflicts'] });
  assert.equal(noOpen.openMatter, false);

  const noConflicts = allowedActions({ status: 'CONFLICT_CHECK' }, { permissions: ['open_close_matters'] });
  assert.equal(noConflicts.resolve, false);

  const nobody = allowedActions({ status: 'DRAFT' }, { permissions: [] });
  assert.equal(nobody.edit, false);
  assert.equal(nobody.runSearch, false);
  assert.equal(nobody.showSend, false);
});

test('engagementText follows the signature request status', () => {
  assert.equal(engagementText(null), 'Not sent');
  assert.equal(engagementText({ status: 'SENT' }), 'Waiting for signature');
  assert.equal(engagementText({ status: 'SIGNED', signer_name: 'Mara Corvane' }), 'Signed by Mara Corvane');
  assert.equal(engagementText({ status: 'SIGNED' }), 'Signed');
  assert.equal(engagementText({ status: 'DECLINED', decline_reason: 'Fee too high' }), 'Declined: Fee too high');
  assert.equal(engagementText({ status: 'DECLINED' }), 'Declined');
});

test('the intake view module loads and exports render and unmount', async () => {
  const view = await import('../../aegis/web/static/js/views/intake.js');
  assert.equal(typeof view.render, 'function');
  assert.equal(typeof view.unmount, 'function');
});

test('the signing link is offered only while the letter is sent', () => {
  assert.equal(signingOpen({ status: 'SENT', signing_url: '/sign/abc' }), true);
  assert.equal(signingOpen({ status: 'SIGNED', signing_url: '/sign/abc' }), false);
  assert.equal(signingOpen({ status: 'DECLINED', signing_url: '/sign/abc' }), false);
  assert.equal(signingOpen({ status: 'SENT' }), false);
  assert.equal(signingOpen(null), false);
});
