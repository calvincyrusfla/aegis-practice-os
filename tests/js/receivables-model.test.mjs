import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  AGING_BUCKETS,
  PAYMENT_METHODS,
  allocationSummary,
  bucketLabel,
  nextSort,
  oldestFirst,
  oldestOrder,
  overdueText,
  parseCents,
  paymentMessage,
  postableAllocations,
  sortAging,
  validateAllocations,
} from '../../aegis/web/static/js/billing/receivables-model.js';

const row = (client_name, total) => ({ client_id: client_name, client_name, total, buckets: {}, disputed_invoices: 0 });

const item = (invoice_id, invoice_number, invoice_date, balance) => ({
  invoice_id,
  invoice_number,
  invoice_date,
  balance,
  total: balance,
});

test('buckets come in API order with display labels', () => {
  assert.deepEqual(AGING_BUCKETS, ['0-30', '31-60', '61-90', '91-120', 'over 120']);
  assert.deepEqual(AGING_BUCKETS.map(bucketLabel), ['0-30', '31-60', '61-90', '91-120', 'Over 120']);
  assert.equal(bucketLabel(null), '');
  assert.equal(bucketLabel(undefined), '');
  assert.deepEqual(
    PAYMENT_METHODS.map((m) => m.value),
    ['CHECK', 'ACH', 'WIRE', 'CARD', 'CASH'],
  );
});

test('parseCents reads decimal strings and refuses junk', () => {
  assert.equal(parseCents('1234.50'), 123450n);
  assert.equal(parseCents('$1,234.5'), 123450n);
  assert.equal(parseCents(' 7 '), 700n);
  assert.equal(parseCents(''), null);
  assert.equal(parseCents('abc'), null);
  assert.equal(parseCents(null), null);
});

test('sortAging sorts by client or total without changing the input', () => {
  const rows = [row('beta', '100.00'), row('Acme', '1200.00'), row('carter', '0.10'), row('Delta', '100.00')];
  const copy = [...rows];
  assert.deepEqual(
    sortAging(rows, 'client', 'asc').map((r) => r.client_name),
    ['Acme', 'beta', 'carter', 'Delta'],
  );
  assert.deepEqual(
    sortAging(rows, 'client', 'desc').map((r) => r.client_name),
    ['Delta', 'carter', 'beta', 'Acme'],
  );
  assert.deepEqual(
    sortAging(rows, 'total', 'desc').map((r) => r.client_name),
    ['Acme', 'beta', 'Delta', 'carter'],
  );
  assert.deepEqual(
    sortAging(rows, 'total', 'asc').map((r) => r.client_name),
    ['carter', 'beta', 'Delta', 'Acme'],
  );
  assert.deepEqual(rows, copy);
  assert.deepEqual(sortAging(undefined), []);
});

test('sortAging compares totals in cents, not as text', () => {
  const rows = [row('a', '900.00'), row('b', '10000.00'), row('c', '99.99')];
  assert.deepEqual(
    sortAging(rows, 'total', 'desc').map((r) => r.client_name),
    ['b', 'a', 'c'],
  );
});

test('nextSort flips the same key and starts a new one', () => {
  assert.deepEqual(nextSort({ key: 'client', dir: 'asc' }, 'client'), { key: 'client', dir: 'desc' });
  assert.deepEqual(nextSort({ key: 'client', dir: 'desc' }, 'client'), { key: 'client', dir: 'asc' });
  assert.deepEqual(nextSort({ key: 'client', dir: 'asc' }, 'total'), { key: 'total', dir: 'desc' });
  assert.deepEqual(nextSort(null, 'client'), { key: 'client', dir: 'asc' });
});

test('oldestOrder sorts by invoice date, then number', () => {
  const items = [
    item('c', 'INV-3', '2026-10-01', '1.00'),
    item('b', 'INV-2', '2026-09-01', '1.00'),
    item('a', 'INV-1', '2026-10-01', '1.00'),
  ];
  assert.deepEqual(
    oldestOrder(items).map((i) => i.invoice_id),
    ['b', 'a', 'c'],
  );
});

test('oldestFirst pays the oldest invoices first, min(remaining, balance)', () => {
  const items = [
    item('new', 'INV-0003', '2026-11-01', '300.00'),
    item('old', 'INV-0001', '2026-09-01', '100.00'),
    item('mid-b', 'INV-0005', '2026-10-01', '50.00'),
    item('mid-a', 'INV-0002', '2026-10-01', '75.25'),
  ];
  assert.deepEqual(oldestFirst('200.00', items), {
    allocations: [
      { invoice_id: 'old', amount: '100.00' },
      { invoice_id: 'mid-a', amount: '75.25' },
      { invoice_id: 'mid-b', amount: '24.75' },
    ],
    unapplied: '0.00',
  });
  assert.deepEqual(oldestFirst('1000', items), {
    allocations: [
      { invoice_id: 'old', amount: '100.00' },
      { invoice_id: 'mid-a', amount: '75.25' },
      { invoice_id: 'mid-b', amount: '50.00' },
      { invoice_id: 'new', amount: '300.00' },
    ],
    unapplied: '474.75',
  });
  assert.deepEqual(oldestFirst('', items), { allocations: [], unapplied: '0.00' });
  assert.deepEqual(oldestFirst('50', []), { allocations: [], unapplied: '50.00' });
});

test('oldestFirst does not drift with cents', () => {
  const items = [item('a', '1', '2026-01-01', '0.10'), item('b', '2', '2026-01-02', '0.20')];
  assert.deepEqual(oldestFirst('0.30', items), {
    allocations: [
      { invoice_id: 'a', amount: '0.10' },
      { invoice_id: 'b', amount: '0.20' },
    ],
    unapplied: '0.00',
  });
});

test('allocationSummary adds applied and works out unapplied', () => {
  assert.deepEqual(allocationSummary('100.00', [{ amount: '60.00' }, { amount: '0.10' }, { amount: '' }]), {
    applied: '60.10',
    unapplied: '39.90',
  });
  assert.deepEqual(allocationSummary('10', [{ amount: '12' }]), { applied: '12.00', unapplied: '-2.00' });
  assert.deepEqual(allocationSummary('', []), { applied: '0.00', unapplied: '0.00' });
});

test('validateAllocations accepts a good split', () => {
  const items = [item('a', 'INV-1', '2026-01-01', '100.00'), item('b', 'INV-2', '2026-02-01', '50.00')];
  assert.deepEqual(
    validateAllocations('120.00', [
      { invoice_id: 'a', amount: '100.00' },
      { invoice_id: 'b', amount: '0.00' },
    ], items),
    [],
  );
  assert.deepEqual(validateAllocations('120.00', [], items), []);
});

test('validateAllocations refuses more than the amount or a balance', () => {
  const items = [item('a', 'INV-1', '2026-01-01', '100.00'), item('b', 'INV-2', '2026-02-01', '50.00')];
  assert.deepEqual(
    validateAllocations('100.00', [
      { invoice_id: 'a', amount: '60.00' },
      { invoice_id: 'b', amount: '50.00' },
    ], items),
    ['The allocations add up to $110.00, more than the payment of $100.00.'],
  );
  assert.deepEqual(validateAllocations('500.00', [{ invoice_id: 'b', amount: '50.01' }], items), [
    'The amount for invoice INV-2 is more than its balance of $50.00.',
  ]);
});

test('validateAllocations reports a bad amount, junk and unknown invoices', () => {
  const items = [item('a', 'INV-1', '2026-01-01', '100.00')];
  assert.deepEqual(validateAllocations('', [], items), ['Enter the payment amount.']);
  assert.deepEqual(validateAllocations('0', [], items), ['The payment amount must be more than $0.00.']);
  assert.deepEqual(validateAllocations('10', [{ invoice_id: 'a', amount: 'x' }], items), [
    'The amount for invoice INV-1 is not a number.',
  ]);
  assert.deepEqual(validateAllocations('10', [{ invoice_id: 'a', amount: '-1' }], items), [
    'The amount for invoice INV-1 cannot be negative.',
  ]);
  assert.deepEqual(validateAllocations('10', [{ invoice_id: 'zzz', amount: '1' }], items), [
    'An allocation names an invoice that is not open for this client.',
  ]);
});

test('postableAllocations keeps positive amounts, normalised', () => {
  assert.deepEqual(
    postableAllocations([
      { invoice_id: 'a', amount: '60' },
      { invoice_id: 'b', amount: '0.00' },
      { invoice_id: 'c', amount: '' },
      { invoice_id: 'd', amount: '1,000.5' },
    ]),
    [
      { invoice_id: 'a', amount: '60.00' },
      { invoice_id: 'd', amount: '1000.50' },
    ],
  );
});

test('paymentMessage sums the applications', () => {
  assert.equal(
    paymentMessage({
      payment_id: 'p',
      applications: [
        { invoice_id: 'a', amount: '60.00' },
        { invoice_id: 'b', amount: '1000.00' },
      ],
      unapplied: '40.00',
    }),
    'Payment recorded: $1,060.00 applied, $40.00 unapplied',
  );
  assert.equal(paymentMessage({ applications: [], unapplied: '100.00' }), 'Payment recorded: $0.00 applied, $100.00 unapplied');
  assert.equal(paymentMessage(null), 'Payment recorded: $0.00 applied, $0.00 unapplied');
});

test('overdueText shows positive days only and never "null"', () => {
  assert.equal(overdueText(13), '13');
  assert.equal(overdueText(0), '');
  assert.equal(overdueText(-4), '');
  assert.equal(overdueText(null), '');
  assert.equal(overdueText(undefined), '');
});

test('the receivables panel module loads and exports renderReceivablesPanel', async () => {
  const mod = await import('../../aegis/web/static/js/billing/receivables-panel.js');
  assert.equal(typeof mod.renderReceivablesPanel, 'function');
});
