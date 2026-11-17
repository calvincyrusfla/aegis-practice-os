import { test } from 'node:test';
import assert from 'node:assert/strict';

import { SECTIONS, visibleSections } from '../../aegis/web/static/js/app.js';

const ids = (sections) => sections.map((section) => section.id);

test('SECTIONS lists Time review between Time and Matters, then Intake and Calendar', () => {
  assert.deepEqual(ids(SECTIONS), [
    'my-day',
    'time',
    'review',
    'matters',
    'intake',
    'calendar',
    'billing',
    'trust',
    'reports',
    'settings',
  ]);
  const review = SECTIONS.find((section) => section.id === 'review');
  assert.equal(review.label, 'Time review');
  assert.deepEqual(review.anyOf, ['record_time']);
});

test('Intake needs manage_conflicts or open_close_matters', () => {
  const intake = SECTIONS.find((section) => section.id === 'intake');
  assert.equal(intake.label, 'Intake');
  assert.deepEqual(intake.anyOf, ['manage_conflicts', 'open_close_matters']);
  assert.deepEqual(ids(visibleSections(['manage_conflicts'])), ['intake']);
  assert.deepEqual(ids(visibleSections(['open_close_matters'])), ['intake']);
});

test('Calendar needs record_time, view_all_matters or manage_deadlines', () => {
  const calendar = SECTIONS.find((section) => section.id === 'calendar');
  assert.equal(calendar.label, 'Calendar');
  assert.deepEqual(calendar.anyOf, ['record_time', 'view_all_matters', 'manage_deadlines']);
  assert.equal(calendar.arrives, 'Available now');
  assert.equal(
    calendar.contains,
    'Deadlines from the Sample rules (demo), trial dates, hearings and meetings, ' +
      'with verification and the calendar sync log.',
  );
  assert.deepEqual(ids(visibleSections(['manage_deadlines'])), ['calendar']);
});

test('Reports needs run_reports', () => {
  const reports = SECTIONS.find((section) => section.id === 'reports');
  assert.deepEqual(reports.anyOf, ['run_reports']);
  assert.deepEqual(ids(visibleSections(['run_reports'])), ['reports']);
});

test('visibleSections shows the time screens to people who record time', () => {
  assert.deepEqual(ids(visibleSections(['record_time'])), [
    'my-day',
    'time',
    'review',
    'matters',
    'calendar',
  ]);
});

test('visibleSections follows each permission', () => {
  assert.deepEqual(ids(visibleSections([])), []);
  assert.deepEqual(ids(visibleSections(['view_all_matters'])), ['matters', 'calendar']);
  assert.deepEqual(ids(visibleSections(['review_prebills', 'view_trust'])), ['billing', 'trust']);
  assert.deepEqual(ids(visibleSections(['reset_demo'])), ['settings']);
  assert.deepEqual(
    ids(
      visibleSections([
        'record_time',
        'manage_conflicts',
        'review_prebills',
        'view_trust',
        'run_reports',
        'manage_firm_settings',
      ]),
    ),
    ids(SECTIONS),
  );
});
