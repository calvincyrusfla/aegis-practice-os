import test from 'node:test';
import assert from 'node:assert/strict';
import {
  centsToString,
  fee,
  longDate,
  methodLabel,
  moneyFromCents,
  presenterActions,
  statusLabel,
  text,
  toCents,
  validateAllocations,
} from '../../aegis/web/static/js/portal/checkout-model.js';

test('text hides null-like values', () => {
  assert.equal(text(null, 'x'), 'x');
  assert.equal(text('None'), '');
  assert.equal(text(' a '), 'a');
});

test('cents parsing and formatting', () => {
  assert.equal(toCents('12.5'), 1250);
  assert.equal(toCents('1,234.56'), 123456);
  assert.equal(toCents('abc'), null);
  assert.equal(toCents('1.234'), null);
  assert.equal(centsToString(5), '0.05');
  assert.equal(moneyFromCents(123456), '$1,234.56');
});

test('fee: card 2.9% + 0.30 rounded to cents', () => {
  assert.equal(fee('CARD', '100.00'), '3.20');
  assert.equal(fee('CARD', '1340.00'), '39.16');
  assert.equal(fee('CARD', '0.50'), '0.31');
  assert.equal(fee('card', '0.01'), '0.30');
});

test('fee: ACH 0.8% capped at 5.00', () => {
  assert.equal(fee('ACH', '100.00'), '0.80');
  assert.equal(fee('ACH', '625.00'), '5.00');
  assert.equal(fee('ACH', '10000.00'), '5.00');
  assert.equal(fee('ACH', '0.69'), '0.01');
});

test('fee: invalid input gives null', () => {
  assert.equal(fee('CASH', '10'), null);
  assert.equal(fee('CARD', '0'), null);
  assert.equal(fee('CARD', 'x'), null);
});

test('status and method labels', () => {
  assert.equal(statusLabel('PENDING'), 'Pending');
  assert.equal(statusLabel('FAILED', 'Card declined'), 'Failed: Card declined');
  assert.equal(statusLabel('SETTLED'), 'Settled');
  assert.equal(statusLabel('RETURNED'), 'Returned');
  assert.equal(statusLabel(null), 'Unknown');
  assert.equal(methodLabel('ACH'), 'Bank transfer (ACH)');
});

test('validateAllocations', () => {
  const rows = [
    { invoice_id: 'a', invoice_number: 'INV-1', balance: '100.00', selected: true, amount: '40' },
    { invoice_id: 'b', invoice_number: 'INV-2', balance: '50.00', selected: false, amount: '50.00' },
  ];
  const ok = validateAllocations(rows);
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.allocations, [{ invoice_id: 'a', amount: '40.00' }]);
  assert.equal(ok.totalCents, 4000);
  assert.equal(validateAllocations([]).ok, false);
  assert.equal(validateAllocations([{ ...rows[0], selected: false }]).ok, false);
  assert.equal(validateAllocations([{ ...rows[0], amount: '0' }]).ok, false);
  assert.equal(validateAllocations([{ ...rows[0], amount: '' }]).ok, false);
  const high = validateAllocations([{ ...rows[0], amount: '100.01' }]);
  assert.equal(high.ok, false);
  assert.match(high.error, /\$100\.00/);
});

test('longDate and presenter actions', () => {
  assert.equal(longDate('2026-12-07'), 'Mon 7 Dec 2026');
  assert.equal(longDate(null), '');
  assert.deepEqual(presenterActions('PENDING'), { settle: true, fail: true, return: false });
  assert.deepEqual(presenterActions('SETTLED'), { settle: false, fail: false, return: true });
  assert.deepEqual(presenterActions('FAILED'), { settle: false, fail: false, return: false });
});
