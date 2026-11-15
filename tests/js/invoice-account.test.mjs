import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CREDIT_REASONS,
  WRITE_OFF_REASONS,
  daysOverdue,
  nextReminderLevel,
  validateAmount,
  cleanAmount,
  openDispute,
  visibleApplications,
  trustStatusMessage,
  reasonLabel,
} from '../../aegis/web/static/js/billing/invoice-account.js';

test('reminder level edges at 15, 45 and 75 days', () => {
  const due = '2026-10-01';
  assert.equal(nextReminderLevel(due, '2026-10-15'), null);
  assert.equal(nextReminderLevel(due, '2026-10-16'), 1);
  assert.equal(nextReminderLevel(due, '2026-11-14', [1]), null);
  assert.equal(nextReminderLevel(due, '2026-11-15', [1]), 2);
  assert.equal(nextReminderLevel(due, '2026-12-14', [1, 2]), null);
  assert.equal(nextReminderLevel(due, '2026-12-15', [1, 2]), 3);
});

test('reminder level: disputed, all sent, not yet due', () => {
  assert.equal(nextReminderLevel('2026-01-01', '2026-12-01', [], true), null);
  assert.equal(nextReminderLevel('2026-01-01', '2026-12-01', [1, 2, 3]), null);
  assert.equal(nextReminderLevel('2026-12-01', '2026-11-01'), null);
  assert.equal(nextReminderLevel('2026-01-01', '2026-12-01', [2]), 1);
  assert.equal(daysOverdue('2026-12-01', '2026-11-01'), 0);
});

test('amount validation', () => {
  assert.equal(validateAmount('50.00', '400.00').ok, true);
  assert.equal(validateAmount('400.00', '400.00').ok, true);
  assert.equal(validateAmount('$1,000.5', '2000.00').ok, true);
  assert.equal(validateAmount('400.01', '400.00').ok, false);
  assert.equal(validateAmount('0', '400.00').ok, false);
  assert.equal(validateAmount('0.00', '400.00').ok, false);
  assert.equal(validateAmount('-5', '400.00').ok, false);
  assert.equal(validateAmount('1.234', '400.00').ok, false);
  assert.equal(validateAmount('abc', '400.00').ok, false);
  assert.equal(validateAmount('', '400.00').ok, false);
  assert.equal(cleanAmount(' $1,234.50 '), '1234.50');
});

test('reason code lists', () => {
  assert.deepEqual(CREDIT_REASONS.map(([c]) => c), ['COURTESY', 'BILLING_ERROR', 'OTHER']);
  assert.deepEqual(WRITE_OFF_REASONS.map(([c]) => c), ['SMALL_BALANCE', 'UNCOLLECTIBLE', 'SETTLEMENT', 'OTHER']);
  assert.equal(CREDIT_REASONS[1][1], 'Billing error');
});

test('reason label lookup', () => {
  assert.equal(reasonLabel('COURTESY'), 'Courtesy');
  assert.equal(reasonLabel('BILLING_ERROR'), 'Billing error');
  assert.equal(reasonLabel('SMALL_BALANCE'), 'Small balance');
  assert.equal(reasonLabel('UNCOLLECTIBLE'), 'Uncollectible');
  assert.equal(reasonLabel('SETTLEMENT'), 'Settlement');
  assert.equal(reasonLabel('OTHER'), 'Other');
  assert.equal(reasonLabel('MYSTERY'), 'MYSTERY');
});

test('dispute, applications and trust status helpers', () => {
  assert.equal(openDispute([{ status: 'RESOLVED' }]), null);
  assert.equal(openDispute([{ status: 'RESOLVED' }, { status: 'OPEN', dispute_id: 'd' }]).dispute_id, 'd');
  assert.equal(visibleApplications([{ a: 1 }, { reverses_application_id: 'x' }]).length, 1);
  assert.equal(trustStatusMessage('PENDING'), 'Waiting for a second approver');
  assert.equal(trustStatusMessage('POSTED'), 'Paid from trust');
});
