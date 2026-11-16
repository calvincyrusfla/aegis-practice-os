import { test } from 'node:test';
import assert from 'node:assert/strict';

import { SECTIONS, visibleSections } from '../../aegis/web/static/js/app.js';

const ids = (sections) => sections.map((section) => section.id);

test('SECTIONS lists Time review between Time and Matters', () => {
  assert.deepEqual(ids(SECTIONS), ['my-day', 'time', 'review', 'matters', 'billing', 'trust', 'reports', 'settings']);
  const review = SECTIONS.find((section) => section.id === 'review');
  assert.equal(review.label, 'Time review');
  assert.deepEqual(review.anyOf, ['record_time']);
});

test('Reports needs run_reports', () => {
  const reports = SECTIONS.find((section) => section.id === 'reports');
  assert.deepEqual(reports.anyOf, ['run_reports']);
  assert.deepEqual(ids(visibleSections(['run_reports'])), ['reports']);
});

test('visibleSections shows the time screens to people who record time', () => {
  assert.deepEqual(ids(visibleSections(['record_time'])), ['my-day', 'time', 'review', 'matters']);
});

test('visibleSections follows each permission', () => {
  assert.deepEqual(ids(visibleSections([])), []);
  assert.deepEqual(ids(visibleSections(['view_all_matters'])), ['matters']);
  assert.deepEqual(ids(visibleSections(['review_prebills', 'view_trust'])), ['billing', 'trust']);
  assert.deepEqual(ids(visibleSections(['reset_demo'])), ['settings']);
  assert.deepEqual(
    ids(visibleSections(['record_time', 'review_prebills', 'view_trust', 'run_reports', 'manage_firm_settings'])),
    ids(SECTIONS),
  );
});
