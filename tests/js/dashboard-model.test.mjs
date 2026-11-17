import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  BUCKETS,
  BUCKET_LABELS,
  TILES,
  TILE_KEYS,
  agingBar,
  countText,
  hoursText,
  longDay,
  moneyWhole,
  percentText,
  periodText,
  stateLabel,
  text,
  tileOrder,
  trackedText,
  verificationBadge,
} from '../../aegis/web/static/js/dashboard/dashboard-model.js';

const ALL_TILES = Object.fromEntries(TILE_KEYS.map((key) => [key, {}]));

test('buckets run youngest to oldest with plain labels', () => {
  assert.deepEqual(BUCKETS, ['0-30', '31-60', '61-90', '91-120', '120+']);
  assert.equal(BUCKET_LABELS['120+'], 'Over 120 days');
  assert.equal(BUCKET_LABELS['0-30'], '0–30 days');
});

test('agingBar puts the buckets in order whatever order the API sends', () => {
  const rows = agingBar([
    { bucket: '120+', amount: '250.00', count: 1 },
    { bucket: '0-30', amount: '500.00', count: 3 },
    { bucket: '61-90', amount: '250.00', count: 2 },
  ]);
  assert.deepEqual(rows.map((r) => r.bucket), BUCKETS);
  assert.deepEqual(rows.map((r) => r.pct), [50, 0, 25, 0, 25]);
  assert.deepEqual(rows.map((r) => r.count), [3, 0, 2, 0, 1]);
  assert.equal(rows[1].amount, '0');
  assert.equal('cents' in rows[0], false);
});

test('agingBar widths add up to exactly 100', () => {
  const rows = agingBar([
    { bucket: '0-30', amount: '1.00', count: 1 },
    { bucket: '31-60', amount: '1.00', count: 1 },
    { bucket: '61-90', amount: '1.00', count: 1 },
  ]);
  const sum = rows.reduce((total, r) => total + r.pct * 10, 0);
  assert.equal(sum, 1000);
  assert.deepEqual(rows.slice(0, 3).map((r) => r.pct).sort(), [33.3, 33.3, 33.4]);
});

test('agingBar is all zero when nothing is owed or the data is missing', () => {
  assert.deepEqual(agingBar([]).map((r) => r.pct), [0, 0, 0, 0, 0]);
  assert.deepEqual(agingBar(null).map((r) => r.pct), [0, 0, 0, 0, 0]);
  const negative = agingBar([{ bucket: '0-30', amount: '-5.00', count: 1 }]);
  assert.deepEqual(negative.map((r) => r.pct), [0, 0, 0, 0, 0]);
});

test('tileOrder keeps only the tiles present', () => {
  assert.deepEqual(tileOrder({ deadlines: {} }, []), ['deadlines']);
  assert.deepEqual(tileOrder({}, ['view_firm_financials']), []);
  assert.deepEqual(tileOrder(null, []), []);
  const order = tileOrder({ bill_run: null, deadlines: {} }, ['review_prebills']);
  assert.deepEqual(order, ['bill_run', 'deadlines']);
});

test('tileOrder puts the firm financials first for those who see them', () => {
  assert.deepEqual(tileOrder(ALL_TILES, ['view_firm_financials', 'record_time']), TILE_KEYS);
});

test('tileOrder leads with My day and Deadlines for a timekeeper', () => {
  const order = tileOrder({ my_day: {}, deadlines: {}, unbilled: {} }, ['record_time']);
  assert.deepEqual(order, ['my_day', 'deadlines', 'unbilled']);
});

test('tileOrder leads with the tile of each role', () => {
  assert.deepEqual(tileOrder(ALL_TILES, ['view_trust']).slice(0, 1), ['trust']);
  assert.deepEqual(tileOrder(ALL_TILES, ['manage_conflicts']).slice(0, 1), ['conflicts']);
  assert.deepEqual(tileOrder(ALL_TILES, ['record_payments']).slice(0, 1), ['portal']);
  const both = tileOrder(ALL_TILES, ['review_prebills', 'view_trust']);
  assert.deepEqual(both.slice(0, 2), ['bill_run', 'trust']);
  assert.equal(tileOrder(ALL_TILES, ['view_trust']).length, TILE_KEYS.length);
});

test('every tile has a heading, an explanation and a View link', () => {
  for (const key of TILE_KEYS) {
    assert.ok(TILES[key].title, key);
    assert.ok(TILES[key].explain, key);
    assert.match(TILES[key].href, /^#\//, key);
  }
  assert.equal(TILES.deadlines.href, '#/calendar/deadlines');
  assert.equal(TILES.my_day.href, '#/review');
  assert.equal(TILES.conflicts.href, '#/intake');
  assert.equal(TILES.portal.href, '#/settings');
  assert.equal(TILES.bill_run.href, '#/billing');
  assert.equal(TILES.unbilled.title, 'Ready to bill');
});

test('trackedText names the arrangements and says the time is not billed by the hour', () => {
  assert.equal(
    trackedText(150),
    'Tracked on flat-fee, contingency and pro bono matters: 2.50 hours (not billed by the hour)',
  );
  assert.equal(
    trackedText(null),
    'Tracked on flat-fee, contingency and pro bono matters: 0.00 hours (not billed by the hour)',
  );
});

test('moneyWhole shows whole dollars with thousands separators', () => {
  assert.equal(moneyWhole('1234.56'), '$1,235');
  assert.equal(moneyWhole('1234.49'), '$1,234');
  assert.equal(moneyWhole('1234567'), '$1,234,567');
  assert.equal(moneyWhole('-12.40'), '-$12');
  assert.equal(moneyWhole('-0.20'), '$0');
  assert.equal(moneyWhole(null), '$0');
  assert.equal(moneyWhole('None'), '$0');
  assert.equal(moneyWhole('abc', ''), '');
});

test('text never returns null, undefined or None', () => {
  assert.equal(text(null), '');
  assert.equal(text(undefined, 'x'), 'x');
  assert.equal(text('None', 'x'), 'x');
  assert.equal(text(' Hart '), 'Hart');
  assert.equal(text(0), '0');
});

test('percentText, hoursText and countText', () => {
  assert.equal(percentText(87.456), '87.5%');
  assert.equal(percentText('92'), '92.0%');
  assert.equal(percentText(null), 'Not available');
  assert.equal(hoursText(90), '1.50 hours');
  assert.equal(hoursText(60), '1.00 hour');
  assert.equal(hoursText(null), '0.00 hours');
  assert.equal(countText(1, 'request'), '1 request');
  assert.equal(countText(3, 'request'), '3 requests');
  assert.equal(countText(undefined, 'open hit'), '0 open hits');
});

test('dates read like Mon 7 Dec 2026', () => {
  assert.equal(longDay('2026-12-07'), 'Mon 7 Dec 2026');
  assert.equal(longDay('2026-12-07T09:30:00Z'), 'Mon 7 Dec 2026');
  assert.equal(longDay(null, 'No date'), 'No date');
  assert.equal(longDay('2026-02-30'), '');
  assert.equal(periodText('2025-11-01', '2026-10-31'), 'Sat 1 Nov 2025 to Sat 31 Oct 2026');
  assert.equal(periodText(null, null), '');
});

test('stateLabel and verificationBadge', () => {
  assert.equal(stateLabel('IN_REVIEW'), 'In review');
  assert.equal(stateLabel(null), 'Unknown');
  assert.deepEqual(verificationBadge('VERIFIED'), { label: 'Verified', tone: 'good' });
  assert.deepEqual(verificationBadge('disputed'), { label: 'Disputed', tone: 'critical' });
  assert.deepEqual(verificationBadge(null), { label: 'Unverified', tone: 'gold' });
});
