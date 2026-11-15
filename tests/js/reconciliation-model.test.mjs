import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  adjustedBalance,
  buildMonthGrid,
  canLock,
  canReconcile,
  canRedo,
  canSignOff,
  formatStamp,
  fullMonthLabel,
  statusLabel,
  groupOutstanding,
  matchSummary,
  monthLabel,
  monthsBetween,
  periodOf,
  signOffText,
  stateClass,
  stateLabel,
} from '../../aegis/web/static/js/trust/reconciliation-model.js';

const PERM = ['trust_reconcile'];

test('monthsBetween runs newest first across a year boundary', () => {
  assert.deepEqual(monthsBetween('2025-11-03', '2026-02-15'), ['2026-02', '2026-01', '2025-12', '2025-11']);
});

test('state labels and pill classes', () => {
  assert.equal(stateLabel('no_activity'), 'No activity');
  assert.equal(stateClass('no_activity'), 'recon__pill recon__pill--no-activity');
  assert.equal(stateClass('reconciled'), 'recon__pill recon__pill--reconciled');
  assert.equal(stateLabel('draft'), 'Draft');
  assert.equal(stateLabel('missing'), 'Missing');
});

test('buildMonthGrid sorts newest first and fills gaps', () => {
  const grid = buildMonthGrid({
    months: [
      { month: '2026-09', period_end: '2026-09-30', state: 'reconciled', reconciliation_id: 'a' },
      { month: '2026-11', period_end: '2026-11-30', state: 'missing', reconciliation_id: null },
    ],
  });
  assert.deepEqual(grid.map((m) => m.month), ['2026-11', '2026-10', '2026-09']);
  assert.equal(grid[1].state, 'no_activity');
  assert.equal(grid[2].stateLabel, 'Reconciled');
  assert.equal(grid[0].reconciliation_id, null);
  assert.deepEqual(buildMonthGrid({ months: [] }), []);
});

test('monthLabel', () => {
  assert.equal(monthLabel('2026-11'), 'Nov 2026');
  assert.equal(monthLabel('bad'), 'bad');
});

test('adjustedBalance is done in cents', () => {
  assert.equal(adjustedBalance('1000.10', '200.20', '50.05'), '1150.25');
  assert.equal(adjustedBalance('0.10', '0.20', '0.00'), '0.30');
  assert.equal(adjustedBalance('10.00', '0', '25.50'), '-15.50');
});

test('sign off needs DRAFT, zero difference and permission', () => {
  const draft = { status: 'DRAFT', difference: '0.00' };
  assert.equal(canSignOff(draft, PERM), true);
  assert.equal(canSignOff(draft, []), false);
  assert.equal(canSignOff({ status: 'DRAFT', difference: '0.01' }, PERM), false);
  assert.equal(canSignOff({ status: 'RECONCILED', difference: '0.00' }, PERM), false);
  assert.equal(canSignOff(null, PERM), false);
});

test('redo, reconcile and lock follow status and permission', () => {
  assert.equal(canRedo({ status: 'RECONCILED' }, PERM), true);
  assert.equal(canRedo({ status: 'DRAFT' }, PERM), false);
  assert.equal(canReconcile({ state: 'missing' }, PERM), true);
  assert.equal(canReconcile({ state: 'draft' }, PERM), false);
  assert.equal(canReconcile({ state: 'missing' }, []), false);
  assert.equal(canLock(['lock_periods']), true);
  assert.equal(canLock(PERM), false);
});

test('groupOutstanding splits by kind with totals', () => {
  const g = groupOutstanding([
    { kind: 'deposit', amount: '100.10' },
    { kind: 'check', amount: '20.05' },
    { kind: 'deposit', amount: '0.20' },
  ]);
  assert.equal(g.deposits.length, 2);
  assert.equal(g.checks.length, 1);
  assert.equal(g.depositsTotal, '100.30');
  assert.equal(g.checksTotal, '20.05');
  assert.equal(groupOutstanding(null).depositsTotal, '0.00');
});

test('matchSummary counts lines', () => {
  assert.deepEqual(matchSummary([{ matched: true }, { matched: false }, { matched: false }]), { matched: 1, unmatched: 2 });
});

test('sign-off wording', () => {
  assert.equal(formatStamp('2026-11-10T21:00:00+00:00'), '10 Nov 2026 at 16:00');
  assert.equal(formatStamp('2026-07-10T20:00:00Z'), '10 Jul 2026 at 16:00');
  assert.equal(
    signOffText({ signed_off_by_name: 'Victor Lund', signed_off_at: '2026-11-10T16:00:00' }),
    'Signed off by Victor Lund on 10 Nov 2026 at 16:00',
  );
  assert.equal(signOffText({ signed_off_by_name: null }), '');
});

test('status and month headings are readable', () => {
  assert.equal(statusLabel('SIGNED_OFF'), 'Signed off');
  assert.equal(statusLabel('DRAFT'), 'Draft');
  assert.equal(fullMonthLabel('2026-10'), 'October 2026');
  assert.equal(fullMonthLabel('junk'), 'junk');
});

test('current and later months without a reconciliation are in progress', () => {
  const account = {
    months: [
      { month: '2026-10', period_end: '2026-10-31', state: 'missing', reconciliation_id: null },
      { month: '2026-11', period_end: '2026-11-30', state: 'missing', reconciliation_id: null },
    ],
  };
  const grid = buildMonthGrid(account, '2026-11-15');
  assert.equal(grid[0].stateLabel, 'Month in progress');
  assert.equal(grid[0].pillClass, 'recon__pill recon__pill--in-progress');
  assert.equal(canReconcile(grid[0], PERM), false);
  assert.equal(grid[1].stateLabel, 'Missing');
});

test('periodOf', () => {
  assert.deepEqual(periodOf('2026-11-30'), { year: 2026, month: 11 });
  assert.throws(() => periodOf('x'));
});
