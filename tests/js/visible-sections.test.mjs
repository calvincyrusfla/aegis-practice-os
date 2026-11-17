import { test } from 'node:test';
import assert from 'node:assert/strict';

import { SECTIONS, visibleSections } from '../../aegis/web/static/js/app.js';

const ids = (sections) => sections.map((section) => section.id);

test('SECTIONS starts with the Dashboard, then Time review between Time and Matters', () => {
  assert.deepEqual(ids(SECTIONS), [
    'dashboard',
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

test('Dashboard is the landing page for every role that sees the firm', () => {
  const dashboard = SECTIONS[0];
  assert.equal(dashboard.id, 'dashboard');
  assert.equal(dashboard.label, 'Dashboard');
  assert.deepEqual(dashboard.anyOf, [
    'record_time',
    'view_all_matters',
    'view_firm_financials',
    'view_trust',
    'review_prebills',
    'manage_conflicts',
    'record_payments',
  ]);
  assert.equal(dashboard.arrives, 'Available now');
  assert.equal(
    dashboard.contains,
    'The firm at a glance: receivables, unbilled time, trust, the bill run, deadlines, conflicts ' +
      'and portal activity.',
  );
  for (const permission of dashboard.anyOf) {
    assert.equal(visibleSections([permission])[0].id, 'dashboard', permission);
  }
  assert.deepEqual(ids(visibleSections(['view_firm_financials'])), ['dashboard']);
  assert.deepEqual(ids(visibleSections(['record_payments'])), ['dashboard']);
  assert.deepEqual(ids(visibleSections(['manage_deadlines'])), ['calendar']);
});

test('Intake needs manage_conflicts or open_close_matters', () => {
  const intake = SECTIONS.find((section) => section.id === 'intake');
  assert.equal(intake.label, 'Intake');
  assert.deepEqual(intake.anyOf, ['manage_conflicts', 'open_close_matters']);
  assert.deepEqual(ids(visibleSections(['manage_conflicts'])), ['dashboard', 'intake']);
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

test('visibleSections shows the dashboard and time screens to people who record time', () => {
  assert.deepEqual(ids(visibleSections(['record_time'])), [
    'dashboard',
    'my-day',
    'time',
    'review',
    'matters',
    'calendar',
  ]);
});

test('visibleSections follows each permission', () => {
  assert.deepEqual(ids(visibleSections([])), []);
  assert.deepEqual(ids(visibleSections(['view_all_matters'])), ['dashboard', 'matters', 'calendar']);
  assert.deepEqual(ids(visibleSections(['review_prebills', 'view_trust'])), [
    'dashboard',
    'billing',
    'trust',
  ]);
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
