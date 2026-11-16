import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  amountOrBlank,
  buildMonthList,
  centsToDecimal,
  journalTotals,
  lastMonthOf,
  monthLabel,
  postButtonLabel,
  splitMonth,
  targetLabel,
  toCents,
} from '../../aegis/web/static/js/reports/accounting-model.js';

test('target labels', () => {
  assert.equal(targetLabel('QBO'), 'QuickBooks Online');
  assert.equal(targetLabel('XERO'), 'Xero');
  assert.equal(postButtonLabel('XERO'), 'Post to Xero');
});

test('month helpers', () => {
  assert.equal(monthLabel('2026-10'), 'October 2026');
  assert.deepEqual(splitMonth('2026-01'), { year: 2026, month: 1 });
  assert.equal(lastMonthOf('2026-11-13'), '2026-10');
  assert.equal(lastMonthOf('2027-01-04'), '2026-12');
});

test('buildMonthList covers 18 months newest first and marks posted', () => {
  const runs = [
    { run_id: 'a', status: 'POSTED', period_start: '2026-10-01', posted_at: '2026-11-02T10:00:00Z' },
    { run_id: 'b', status: 'FAILED', period_start: '2026-09-01', posted_at: null },
  ];
  const list = buildMonthList(runs, '2026-11-13');
  assert.equal(list.length, 18);
  assert.equal(list[0].month, '2026-10');
  assert.equal(list[0].posted, true);
  assert.equal(list[0].stateLabel, 'Posted');
  assert.equal(list[0].runId, 'a');
  assert.equal(list[1].month, '2026-09');
  assert.equal(list[1].posted, false);
  assert.equal(list[1].stateLabel, 'Not posted');
  assert.equal(list[17].month, '2025-05');
});

test('buildMonthList extends back to an older run', () => {
  const runs = [{ run_id: 'o', status: 'POSTED', period_start: '2025-02-01', posted_at: null }];
  const list = buildMonthList(runs, '2026-11-13');
  assert.equal(list[list.length - 1].month, '2025-02');
});

test('cents arithmetic and balance', () => {
  assert.equal(toCents('1234.50'), 123450);
  assert.equal(toCents('-1.5'), -150);
  assert.equal(toCents(null), 0);
  assert.equal(centsToDecimal(123450), '1234.50');
  const lines = [
    { debit: '0.10', credit: '0.00' },
    { debit: '0.20', credit: '0.00' },
    { debit: '0.00', credit: '0.30' },
  ];
  assert.deepEqual(journalTotals(lines), { debits: 30, credits: 30, balanced: true });
  assert.equal(journalTotals([{ debit: '5.00', credit: '0' }]).balanced, false);
  assert.equal(journalTotals(null).balanced, true);
});

test('amountOrBlank hides zero', () => {
  assert.equal(amountOrBlank('0.00'), '');
  assert.equal(amountOrBlank('12.00'), '12.00');
});
