import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';

import { firmTimeZone, firmToday, localIsoDate } from '../../aegis/web/static/js/ui.js';

function setZone(zone) {
  globalThis.document = { documentElement: { dataset: zone === null ? {} : { firmTimezone: zone } } };
}

function browserDate(moment) {
  const parts = new Intl.DateTimeFormat('en-CA', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(moment);
  const get = (type) => parts.find((p) => p.type === type).value;
  return get('year') + '-' + get('month') + '-' + get('day');
}

afterEach(() => {
  delete globalThis.document;
});

test('New York evening is still the previous day', () => {
  setZone('America/New_York');
  assert.equal(firmTimeZone(), 'America/New_York');
  assert.equal(firmToday(new Date('2026-11-17T03:30:00Z')), '2026-11-16');
});

test('Los Angeles evening is still the previous day', () => {
  setZone('America/Los_Angeles');
  assert.equal(firmToday(new Date('2026-11-17T07:30:00Z')), '2026-11-16');
  assert.equal(firmToday(new Date('2026-11-17T08:30:00Z')), '2026-11-17');
});

test('localIsoDate formats in the firm zone too', () => {
  setZone('America/New_York');
  assert.equal(localIsoDate(new Date('2026-11-17T03:30:00Z')), '2026-11-16');
});

test('without the attribute the browser zone is used', () => {
  setZone(null);
  const browser = Intl.DateTimeFormat().resolvedOptions().timeZone;
  assert.equal(firmTimeZone(), browser);
  const moment = new Date('2026-11-17T03:30:00Z');
  assert.equal(firmToday(moment), browserDate(moment));
});

test('without a document the browser zone is used', () => {
  const moment = new Date('2026-11-17T12:00:00Z');
  assert.equal(firmToday(moment), browserDate(moment));
});

test('an unknown zone name falls back to the browser zone', () => {
  setZone('Mars/Olympus');
  assert.equal(firmTimeZone(), Intl.DateTimeFormat().resolvedOptions().timeZone);
});

test('firmToday defaults to now', () => {
  setZone('UTC');
  assert.equal(firmToday(), new Date().toISOString().slice(0, 10));
});
