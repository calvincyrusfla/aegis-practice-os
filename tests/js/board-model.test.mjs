import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  billingHash,
  cardChips,
  centsToString,
  columns,
  defaultCutOff,
  moves,
  parseBillingHash,
  readyTotal,
  STATE_SHORT,
  sumMoney,
  toCents,
  unreleasedTimekeepers,
} from '../../aegis/web/static/js/billing/board-model.js';

const pb = (over) => ({
  prebill_id: over.matter_number,
  state: 'BUILT',
  total: '0.00',
  flag_count: 0,
  cap: null,
  split: [{ client_id: 'c', client_name: 'C', percent: '100.00' }],
  trust_available: '0.00',
  ...over,
});

test('columns groups by state, sorts by matter number and counts finalized', () => {
  const result = columns([
    pb({ matter_number: '2026-0030', state: 'READY' }),
    pb({ matter_number: '2026-0010', state: 'READY' }),
    pb({ matter_number: '2026-0020', state: 'BUILT' }),
    pb({ matter_number: '2026-0040', state: 'ATTORNEY_REVIEW' }),
    pb({ matter_number: '2026-0050', state: 'HELD' }),
    pb({ matter_number: '2026-0060', state: 'FINALIZED' }),
    pb({ matter_number: '2026-0070', state: 'FINALIZED' }),
  ]);
  assert.deepEqual(
    result.READY.map((p) => p.matter_number),
    ['2026-0010', '2026-0030'],
  );
  assert.equal(result.BUILT.length, 1);
  assert.equal(result.ATTORNEY_REVIEW.length, 1);
  assert.equal(result.HELD.length, 1);
  assert.equal(result.finalizedCount, 2);
  assert.deepEqual(columns([]), { BUILT: [], ATTORNEY_REVIEW: [], READY: [], HELD: [], finalizedCount: 0 });
});

test('moves follows the review flow and sends HELD back to BUILT', () => {
  assert.deepEqual(moves('BUILT'), { prev: null, next: 'ATTORNEY_REVIEW' });
  assert.deepEqual(moves('ATTORNEY_REVIEW'), { prev: 'BUILT', next: 'READY' });
  assert.deepEqual(moves('READY'), { prev: 'ATTORNEY_REVIEW', next: null });
  assert.deepEqual(moves('HELD'), { prev: null, next: 'BUILT' });
  assert.deepEqual(moves('FINALIZED'), { prev: null, next: null });
});

test('money sums in integer cents', () => {
  assert.equal(sumMoney(['0.10', '0.20']), '0.30');
  assert.equal(sumMoney(['120467.60', '30116.90']), '150584.50');
  assert.equal(sumMoney([]), '0.00');
  assert.equal(sumMoney(['-5.25', '1']), '-4.25');
  assert.equal(toCents('120467.60'), 12046760n);
  assert.equal(toCents('1.005'), 101n);
  assert.equal(centsToString(-5n), '-0.05');
  assert.throws(() => toCents('abc'), TypeError);
});

test('readyTotal adds only READY pre-bills', () => {
  const prebills = [
    pb({ matter_number: 'a', state: 'READY', total: '120467.60' }),
    pb({ matter_number: 'b', state: 'READY', total: '30116.90' }),
    pb({ matter_number: 'c', state: 'BUILT', total: '999.99' }),
  ];
  assert.equal(readyTotal(prebills), '150584.50');
  assert.equal(readyTotal([pb({ matter_number: 'x', state: 'READY', total: '0.10' }), pb({ matter_number: 'y', state: 'READY', total: '0.20' })]), '0.30');
  assert.equal(readyTotal([]), '0.00');
});

test('cardChips shows flags, cap, split and trust', () => {
  const chips = cardChips(
    pb({
      matter_number: 'm',
      flag_count: 2,
      cap: { cap: '50000.00', percent: '94.00', over_amount: '0.00' },
      split: [
        { client_id: 'a', client_name: 'A', percent: '80.00' },
        { client_id: 'b', client_name: 'B', percent: '20.00' },
      ],
      trust_available: '6000.00',
    }),
  );
  assert.deepEqual(chips, [
    { label: '2 guideline flags', tone: 'crimson' },
    { label: 'Cap 94%', tone: 'crimson' },
    { label: 'Split 80/20', tone: 'navy' },
    { label: 'Trust $6,000.00 available', tone: 'sage' },
  ]);
});

test('cardChips tones the cap gold-ink under 90 and leaves out empty chips', () => {
  assert.deepEqual(cardChips(pb({ matter_number: 'm', cap: { cap: '1.00', percent: '89.99', over_amount: '0.00' } })), [
    { label: 'Cap 89%', tone: 'gold-ink' },
  ]);
  assert.deepEqual(cardChips(pb({ matter_number: 'm', cap: { cap: '1.00', percent: '90.00', over_amount: '0.00' } })), [
    { label: 'Cap 90%', tone: 'crimson' },
  ]);
  assert.deepEqual(cardChips(pb({ matter_number: 'm', flag_count: 1 })), [{ label: '1 guideline flag', tone: 'crimson' }]);
  assert.deepEqual(cardChips(pb({ matter_number: 'm' })), []);
  assert.deepEqual(
    cardChips(
      pb({
        matter_number: 'm',
        split: [
          { percent: '66.67' },
          { percent: '33.33' },
        ],
      }),
    ),
    [{ label: 'Split 66.67/33.33', tone: 'navy' }],
  );
});

test('defaultCutOff is the last day of the previous month', () => {
  assert.equal(defaultCutOff('2026-11-14'), '2026-10-31');
  assert.equal(defaultCutOff('2026-03-01'), '2026-02-28');
  assert.equal(defaultCutOff('2024-03-31'), '2024-02-29');
  assert.equal(defaultCutOff('2027-01-05'), '2026-12-31');
  assert.equal(defaultCutOff(new Date(2026, 10, 14)), '2026-10-31');
  assert.throws(() => defaultCutOff('soon'), TypeError);
});

const parsed = (over) => ({ tab: 'runs', runId: null, prebillId: null, invoiceId: null, clientId: null, ...over });

test('parseBillingHash reads tab, run and pre-bill', () => {
  assert.deepEqual(parseBillingHash('#/billing'), parsed({}));
  assert.deepEqual(parseBillingHash('#/billing?tab=invoices'), parsed({ tab: 'invoices' }));
  assert.deepEqual(parseBillingHash('#/billing?run=r1&prebill=p1'), parsed({ runId: 'r1', prebillId: 'p1' }));
  assert.deepEqual(parseBillingHash('#/billing?prebill=p1'), parsed({}));
  assert.deepEqual(parseBillingHash('#/billing?tab=invoices&invoice=i1'), parsed({ tab: 'invoices', invoiceId: 'i1' }));
  assert.deepEqual(parseBillingHash(undefined), parsed({}));
});

test('parseBillingHash reads the receivables tab and its client', () => {
  assert.deepEqual(parseBillingHash('#/billing?tab=receivables'), parsed({ tab: 'receivables' }));
  assert.deepEqual(parseBillingHash('#/billing?tab=receivables&client=c1'), parsed({ tab: 'receivables', clientId: 'c1' }));
  assert.deepEqual(parseBillingHash('#/billing/receivables?client=c1'), parsed({ tab: 'receivables', clientId: 'c1' }));
  assert.deepEqual(parseBillingHash('#/billing?tab=receivables&run=r1&invoice=i1'), parsed({ tab: 'receivables' }));
  assert.deepEqual(parseBillingHash('#/billing?client=c1'), parsed({}));
  assert.deepEqual(parseBillingHash('#/billing?tab=nonsense'), parsed({}));
});

test('billingHash is the inverse of parseBillingHash', () => {
  assert.equal(billingHash({}), '#/billing');
  assert.equal(billingHash({ tab: 'invoices' }), '#/billing?tab=invoices');
  assert.equal(billingHash({ runId: 'r1', prebillId: 'p1' }), '#/billing?run=r1&prebill=p1');
  assert.equal(billingHash({ tab: 'receivables' }), '#/billing?tab=receivables');
  assert.equal(billingHash({ tab: 'receivables', clientId: 'c1', runId: 'r1' }), '#/billing?tab=receivables&client=c1');
  for (const hash of [
    '#/billing',
    '#/billing?tab=invoices',
    '#/billing?run=r1',
    '#/billing?run=r1&prebill=p1',
    '#/billing?tab=receivables',
    '#/billing?tab=receivables&client=c1',
  ]) {
    assert.equal(billingHash(parseBillingHash(hash)), hash);
  }
});

test('billingHash keeps the section part of the hash at #/billing', () => {
  for (const state of [{ tab: 'receivables', clientId: 'c1' }, { tab: 'invoices', invoiceId: 'i1' }, { runId: 'r1' }]) {
    assert.match(billingHash(state), /^#\/billing(\?|$)/);
  }
});

test('the billing view loads and exports render and unmount', async () => {
  const view = await import('../../aegis/web/static/js/views/billing.js');
  assert.equal(typeof view.render, 'function');
  assert.equal(typeof view.unmount, 'function');
  view.unmount();
});

test('unreleasedTimekeepers counts distinct timekeepers', () => {
  assert.equal(
    unreleasedTimekeepers([
      { timekeeper_id: 'a', date: '2026-10-30', minutes: 60 },
      { timekeeper_id: 'a', date: '2026-10-31', minutes: 30 },
      { timekeeper_id: 'b', date: '2026-10-31', minutes: 12 },
    ]),
    2,
  );
  assert.equal(unreleasedTimekeepers(undefined), 0);
});

test('no STATE_SHORT value reads Review', () => {
  assert.equal(STATE_SHORT.ATTORNEY_REVIEW, 'Attorney');
  for (const value of Object.values(STATE_SHORT)) assert.notEqual(value, 'Review');
});
