import test from 'node:test';
import assert from 'node:assert/strict';

import {
  availableAmount,
  errorText,
  filterMatters,
  isBelowMinimum,
  isSelfApproval,
  joinPresent,
  ledgerRow,
  parseCents,
  parseTrustHash,
  presentText,
  rejectionNoteOk,
  requestResultText,
  totalsOf,
  trustHash,
  validateDeposit,
  validateRequest,
  whoText,
} from '../../aegis/web/static/js/trust/trust-model.js';

test('availableAmount is cleared minus pending', () => {
  assert.equal(availableAmount('180000.00', '6000.00'), '174000.00');
  assert.equal(availableAmount('0.10', '0.30'), '-0.20');
});

test('isBelowMinimum needs evergreen and a cleared balance under 5000.00', () => {
  assert.equal(isBelowMinimum({ evergreen: true, balance: '4999.99', cleared_balance: '4999.99' }), true);
  assert.equal(isBelowMinimum({ evergreen: true, balance: '5000.00', cleared_balance: '5000.00' }), false);
  assert.equal(isBelowMinimum({ evergreen: false, balance: '10.00', cleared_balance: '10.00' }), false);
  assert.equal(isBelowMinimum(null), false);
  // Demo matter 2025-0002-001: most of the money is a 7,500.00 check that has not cleared.
  assert.equal(isBelowMinimum({ evergreen: true, balance: '9350.00', cleared_balance: '1850.00' }), true);
  assert.equal(isBelowMinimum({ evergreen: true, balance: '3200.00', cleared_balance: '3200.00' }), true);
  assert.equal(isBelowMinimum({ evergreen: true, balance: '640.00', cleared_balance: '640.00' }), true);
  assert.equal(isBelowMinimum({ evergreen: true, balance: '4000.00', cleared_balance: '6000.00' }), false);
});

test('whoText skips a missing payor, memo or reference', () => {
  assert.equal(whoText({ payor_payee: 'Acme Corp', memo: 'Retainer', reference: '1042' }), 'Acme Corp — Retainer — Ref 1042');
  assert.equal(whoText({ payor_payee: null, memo: 'Retainer', reference: null }), 'Retainer');
  assert.equal(whoText({ payor_payee: 'None', memo: '', reference: undefined }), '');
  assert.equal(whoText({ memo: 'Fee', reference: 'None' }), 'Fee');
  assert.equal(whoText(null), '');
  assert.equal(presentText('None'), '');
  assert.equal(presentText(' x '), 'x');
  assert.equal(joinPresent(['a', null, 'null', 'b'], ' · '), 'a · b');
});

test('filterMatters and totalsOf', () => {
  const matters = [
    { bank_account_id: 'a', balance: '10.50', cleared_balance: '10.00', pending_amount: '2.00' },
    { bank_account_id: 'b', balance: '5.00', cleared_balance: '5.00', pending_amount: '0.00' },
  ];
  assert.equal(filterMatters(matters, 'a').length, 1);
  assert.equal(filterMatters(matters, '').length, 2);
  assert.deepEqual(totalsOf(matters), { balance: '15.50', cleared: '15.00', pending: '2.00', available: '13.00' });
});

test('ledgerRow shows sign, running balance and state', () => {
  const dep = ledgerRow({
    entry_id: '1', entry_type: 'DEPOSIT', amount: '20000.00', running_balance: '20000.00',
    cleared: null, expected_cleared: '2026-11-20',
  });
  assert.equal(dep.sign, '+');
  assert.equal(dep.amount, '20000.00');
  assert.equal(dep.state, 'uncleared');
  assert.equal(dep.expectedCleared, '2026-11-20');
  assert.equal(dep.canClear, true);
  const out = ledgerRow({ entry_id: '2', entry_type: 'DISBURSEMENT', amount: '-100.00', reversed_by_entry_id: '3' });
  assert.equal(out.sign, '-');
  assert.equal(out.amount, '100.00');
  assert.equal(out.state, 'reversed');
  assert.equal(out.canReverse, false);
  const rev = ledgerRow({ entry_id: '3', entry_type: 'REVERSAL', amount: '100.00', reverses_entry_id: '2' });
  assert.equal(rev.state, 'reversal');
  assert.equal(rev.reverses, '2');
  assert.equal(rev.canReverse, false);
  const ok = ledgerRow({ entry_id: '4', entry_type: 'DEPOSIT', amount: '5.00', cleared: '2026-11-18' });
  assert.equal(ok.state, 'cleared');
  assert.equal(ok.expectedCleared, null);
});

test('parseCents accepts plain amounts only', () => {
  assert.equal(parseCents('12.5'), 1250n);
  assert.equal(parseCents('abc'), null);
  assert.equal(parseCents('-3'), null);
  assert.equal(parseCents(''), null);
});

test('validateDeposit', () => {
  const good = {
    amount: '10.00', payor: 'Acme', method: 'CHECK', received_on: '2026-11-15', bank_account_id: 'x',
  };
  assert.deepEqual(validateDeposit(good), []);
  assert.equal(validateDeposit({ ...good, amount: '0.00' }).length, 1);
  assert.equal(validateDeposit({ ...good, payor: ' ' }).length, 1);
  assert.equal(validateDeposit({}).length, 5);
});

test('validateRequest', () => {
  const good = { amount: '100.00', entry_type: 'REFUND', payee: 'Acme', memo: 'Back' };
  assert.deepEqual(validateRequest(good, '100.00'), []);
  assert.equal(validateRequest(good, '99.99').length, 1);
  assert.equal(validateRequest({ ...good, memo: '' }).length, 1);
  assert.equal(validateRequest({ ...good, amount: '-1' }).length, 1);
});

test('isSelfApproval compares the requester with me', () => {
  assert.equal(isSelfApproval({ requested_by: 'u1' }, { user_id: 'u1' }), true);
  assert.equal(isSelfApproval({ requested_by: 'u1' }, { user_id: 'u2' }), false);
  assert.equal(isSelfApproval({ requested_by: 'u1' }, null), false);
});

test('notes, results and errors', () => {
  assert.equal(rejectionNoteOk('  '), false);
  assert.equal(rejectionNoteOk('No'), true);
  assert.equal(requestResultText({ status: 'PENDING' }), 'Waiting for a second approver');
  assert.equal(requestResultText({ status: 'APPROVED' }), 'Posted to the ledger.');
  assert.equal(errorText({ code: 'TRUST_OVERDRAFT', message: 'Too much' }), 'TRUST_OVERDRAFT: Too much');
  assert.equal(errorText({ code: 'HTTP_500', message: 'Bad' }), 'Bad');
});

test('trust hash round trip', () => {
  assert.deepEqual(parseTrustHash('#/trust'), { tab: 'balances', matterId: null });
  assert.deepEqual(parseTrustHash('#/trust?tab=approvals'), { tab: 'approvals', matterId: null });
  assert.deepEqual(parseTrustHash('#/trust/reconciliation'), { tab: 'reconciliation', matterId: null });
  assert.deepEqual(parseTrustHash('#/trust?matter=m1'), { tab: 'balances', matterId: 'm1' });
  assert.equal(trustHash({ tab: 'approvals' }), '#/trust?tab=approvals');
  assert.equal(trustHash({ matterId: 'm1' }), '#/trust?matter=m1');
  assert.equal(trustHash({}), '#/trust');
});
