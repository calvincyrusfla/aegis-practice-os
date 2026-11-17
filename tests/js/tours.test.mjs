import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { ROLE_KEYS, TOURS, tourById, toursFor } from '../../aegis/web/static/js/tour/tours.js';

const TOURS_FILE = new URL('../../aegis/web/static/js/tour/tours.js', import.meta.url);

// tour-model.js is built in parallel with these tours; skip its check (not fail) until it lands.
let validateTour = null;
let modelMissing = '';
try {
  ({ validateTour } = await import('../../aegis/web/static/js/tour/tour-model.js'));
  if (typeof validateTour !== 'function') modelMissing = 'tour-model.js does not export validateTour';
} catch (error) {
  modelMissing = 'tour-model.js could not be imported (' + (error?.code ?? error?.message ?? error) + ')';
}

const ROLE_KEYS_IN_DOCS = [
  'MANAGING_PARTNER',
  'PARTNER',
  'OF_COUNSEL',
  'ASSOCIATE',
  'PARALEGAL',
  'LAW_CLERK',
  'BILLING_ADMIN',
  'BOOKKEEPER',
];

// The section hashes the app routes (js/app.js SECTIONS, with the tabs each view reads from the hash).
const KNOWN_ROUTES = new Set([
  '#/dashboard',
  '#/my-day',
  '#/time',
  '#/review',
  '#/matters',
  '#/intake',
  '#/calendar/month',
  '#/calendar/week',
  '#/calendar/deadlines',
  '#/calendar/sync',
  '#/billing',
  '#/trust',
  '#/trust/approvals',
  '#/trust/reconciliation',
  '#/trust/settlements',
  '#/reports',
  '#/settings',
  '#/settings/import',
  '#/settings/outbox',
  '#/settings/portal',
]);

const PLACEMENTS = new Set(['top', 'bottom', 'left', 'right', 'auto']);

/** Errors from validateTour, whatever shape it returns them in (array, {ok, errors}, boolean or throw). */
function modelErrors(tour) {
  let result;
  try {
    result = validateTour(tour);
  } catch (error) {
    return [String(error?.message ?? error)];
  }
  if (result === true || result === undefined || result === null) return [];
  if (result === false) return ['invalid'];
  if (Array.isArray(result)) return result.map(String);
  if (typeof result === 'object') {
    const errors = Array.isArray(result.errors) ? result.errors.map(String) : [];
    if (result.ok === false || result.valid === false) return errors.length ? errors : ['invalid'];
    return errors;
  }
  return [];
}

test('every tour passes validateTour from tour-model.js', { skip: modelMissing || false }, () => {
  for (const tour of TOURS) assert.deepEqual(modelErrors(tour), [], tour.id);
});

test('tour ids are unique and lookups find them', () => {
  const ids = TOURS.map((tour) => tour.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const id of ids) assert.equal(tourById(id)?.id, id);
  assert.equal(tourById('no-such-tour'), null);
});

test('every role key has exactly one role tour of 6-10 steps', () => {
  assert.deepEqual(ROLE_KEYS, ROLE_KEYS_IN_DOCS);
  for (const key of ROLE_KEYS_IN_DOCS) {
    const own = TOURS.filter((tour) => tour.id !== 'firm-overview' && tour.role_keys.includes(key));
    assert.equal(own.length, 1, key);
    assert.ok(own[0].steps.length >= 6 && own[0].steps.length <= 10, key + ': ' + own[0].steps.length);
  }
});

test('the firm overview is for every role and has 12-16 steps', () => {
  const tour = tourById('firm-overview');
  assert.ok(tour);
  assert.deepEqual([...tour.role_keys].sort(), [...ROLE_KEYS_IN_DOCS].sort());
  assert.ok(tour.steps.length >= 12 && tour.steps.length <= 16, String(tour.steps.length));
  const routes = new Set(tour.steps.map((step) => step.route));
  for (const route of [
    '#/dashboard',
    '#/matters',
    '#/calendar/month',
    '#/review',
    '#/billing',
    '#/trust/reconciliation',
    '#/trust/settlements',
    '#/intake',
    '#/reports',
    '#/settings/portal',
  ]) {
    assert.ok(routes.has(route), route);
  }
  const words = JSON.stringify(tour.steps);
  for (const phrase of ['Sample rules (demo)', 'Corvane Freight', 'Open as client', '/m/']) {
    assert.ok(words.includes(phrase), phrase);
  }
});

test('every role key is covered by toursFor', () => {
  for (const key of ROLE_KEYS_IN_DOCS) {
    const ids = toursFor([key]).map((tour) => tour.id);
    assert.equal(ids.length, 2, key);
    assert.ok(ids.includes('firm-overview'), key);
  }
  assert.deepEqual(toursFor([]), []);
  assert.deepEqual(toursFor(null), []);
});

test('every route is a known section hash or null', () => {
  for (const tour of TOURS) {
    for (const [i, step] of tour.steps.entries()) {
      const where = tour.id + ' step ' + (i + 1) + ': ' + step.route;
      assert.ok(step.route === null || KNOWN_ROUTES.has(step.route), where);
    }
  }
});

test('every step has a title, a short body, a placement and one kind of target', () => {
  for (const tour of TOURS) {
    assert.ok(typeof tour.title === 'string' && tour.title.trim(), tour.id);
    assert.ok(typeof tour.summary === 'string' && tour.summary.trim(), tour.id);
    for (const [i, step] of tour.steps.entries()) {
      const where = tour.id + ' step ' + (i + 1);
      assert.ok(typeof step.title === 'string' && step.title.trim(), where);
      assert.ok(typeof step.body === 'string' && step.body.trim(), where);
      assert.ok(step.body.length <= 240, where + ' body is too long');
      const sentences = step.body.split(/[.!?](?:\s|$)/).filter((s) => s.trim()).length;
      assert.ok(sentences >= 1 && sentences <= 3, where + ' has ' + sentences + ' sentences');
      assert.ok(PLACEMENTS.has(step.placement), where);
      const hasText = step.targetText !== undefined;
      if (hasText) {
        assert.equal(step.target, undefined, where + ' has both target and targetText');
        assert.ok(typeof step.targetText.selector === 'string' && step.targetText.selector, where);
        assert.ok(typeof step.targetText.text === 'string' && step.targetText.text, where);
      } else {
        assert.ok(step.target === null || (typeof step.target === 'string' && step.target), where);
      }
      if (step.wait_ms !== undefined) assert.ok(step.wait_ms > 0 && step.wait_ms <= 5000, where);
    }
  }
});

test('no tour text shows null or undefined, and the file keeps lines under 110 characters', () => {
  const words = JSON.stringify(TOURS);
  assert.ok(!/\bnull\b|\bundefined\b/i.test(words.replace(/:null/g, '')), 'null or undefined in tour text');
  const lines = readFileSync(TOURS_FILE, 'utf8').split('\n');
  for (const [i, line] of lines.entries()) assert.ok(line.length < 110, 'tours.js line ' + (i + 1));
});
