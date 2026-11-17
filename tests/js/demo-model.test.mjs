import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  CONFIRM_TEXT,
  DEFAULT_SEED,
  PROGRESS_TEXT,
  RUNNING_TEXT,
  afterReset,
  canResetDemo,
  defaultAnchor,
  doneText,
  formatDay,
  formatStamp,
  parseIsoDate,
  resetErrorMessage,
  resetRequest,
  stateSummary,
  text,
} from '../../aegis/web/static/js/settings/demo-model.js';

const EMPTY = /null|undefined|None|NaN/;

test('the confirm and progress wording', () => {
  assert.equal(
    CONFIRM_TEXT,
    'This replaces all demo data. Everyone using the demo will see the fresh data.',
  );
  assert.match(PROGRESS_TEXT, /minute/);
  assert.equal(DEFAULT_SEED, 2026);
});

test('text drops empty values and their spellings', () => {
  assert.equal(text(null), '');
  assert.equal(text(undefined), '');
  assert.equal(text('None'), '');
  assert.equal(text(' 2026 '), '2026');
});

test('canResetDemo needs the demo edition and reset_demo', () => {
  assert.equal(canResetDemo({ is_demo: true, permissions: ['reset_demo'] }), true);
  assert.equal(canResetDemo({ is_demo: false, permissions: ['reset_demo'] }), false);
  assert.equal(canResetDemo({ is_demo: true, permissions: ['record_time'] }), false);
  assert.equal(canResetDemo({ is_demo: true }), false);
  assert.equal(canResetDemo(null), false);
});

test('parseIsoDate accepts only real YYYY-MM-DD dates', () => {
  assert.equal(parseIsoDate('2026-11-13'), '2026-11-13');
  assert.equal(parseIsoDate('2026-02-30'), null);
  assert.equal(parseIsoDate('13/11/2026'), null);
  assert.equal(parseIsoDate(''), null);
  assert.equal(parseIsoDate(null), null);
});

test('defaultAnchor uses firm_today, then the browser day', () => {
  assert.equal(defaultAnchor({ firm_today: '2026-11-17' }), '2026-11-17');
  assert.equal(defaultAnchor({}, new Date(2026, 0, 5, 12)), '2026-01-05');
  assert.equal(defaultAnchor({ firm_today: 'nonsense' }, new Date(2026, 0, 5, 12)), '2026-01-05');
  assert.equal(defaultAnchor(null, new Date(2026, 11, 31, 12)), '2026-12-31');
});

test('formatDay and formatStamp read dates as written', () => {
  assert.equal(formatDay('2026-11-13'), '13 Nov 2026');
  assert.equal(formatDay(null), '');
  assert.equal(formatStamp('2026-11-13T09:14:55.1-05:00'), '13 Nov 2026 09:14');
  assert.equal(formatStamp('2026-11-13'), '13 Nov 2026');
  assert.equal(formatStamp('soon'), '');
});

test('stateSummary shows seed, anchor and generated time', () => {
  const state = { seed: 2026, anchor: '2026-11-13', generated_at: '2026-11-13T09:14:00-05:00' };
  assert.equal(
    stateSummary(state),
    'Demo data: seed 2026, anchor 13 Nov 2026, generated 13 Nov 2026 09:14.',
  );
  assert.equal(stateSummary({ seed: 7, anchor: null, generated_at: null }), 'Demo data: seed 7.');
  assert.doesNotMatch(stateSummary({ seed: null, anchor: 'None' }), EMPTY);
  assert.doesNotMatch(stateSummary(null), EMPTY);
});

test('resetRequest checks the seed and the anchor', () => {
  assert.deepEqual(resetRequest({ seed: '2026', anchor: '2026-11-13' }), {
    ok: true,
    body: { seed: 2026, anchor: '2026-11-13' },
  });
  assert.deepEqual(resetRequest({ seed: '', anchor: '' }), { ok: true, body: { seed: 2026 } });
  assert.deepEqual(resetRequest({ seed: '41' }), { ok: true, body: { seed: 41 } });
  const badSeed = resetRequest({ seed: '-3', anchor: '2026-11-13' });
  assert.equal(badSeed.ok, false);
  assert.equal(badSeed.field, 'seed');
  const badAnchor = resetRequest({ seed: '2026', anchor: '2026-13-01' });
  assert.equal(badAnchor.ok, false);
  assert.equal(badAnchor.field, 'anchor');
  assert.match(badAnchor.error, /YYYY-MM-DD/);
});

test('resetErrorMessage shows RESET_RUNNING plainly', () => {
  assert.equal(resetErrorMessage({ code: 'RESET_RUNNING', message: 'busy' }), RUNNING_TEXT);
  assert.equal(resetErrorMessage({ code: 'RESET_FAILED', message: 'Step 2 failed.' }), 'Step 2 failed.');
  assert.equal(resetErrorMessage(null), 'The demo data could not be reset.');
  assert.equal(resetErrorMessage({ message: 'None' }), 'The demo data could not be reset.');
});

test('afterReset sends the user to sign in when the server says so', () => {
  assert.equal(afterReset({ sign_in_again: true }), 'sign-in');
  assert.equal(afterReset({ sign_in_again: false }), 'reload');
  assert.equal(afterReset(null), 'reload');
});

test('doneText never shows empty values', () => {
  assert.equal(doneText({ took_seconds: 38.24 }), 'The demo data was reset in 38.2 seconds. Reloading…');
  assert.doesNotMatch(doneText({}), EMPTY);
  assert.doesNotMatch(doneText(null), EMPTY);
});
