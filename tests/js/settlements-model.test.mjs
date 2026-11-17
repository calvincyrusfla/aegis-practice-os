import test from 'node:test';
import assert from 'node:assert/strict';

import {
  accountLabel,
  amountCents,
  canPayOut,
  clientNetCents,
  dayLabel,
  depositOptions,
  draftBody,
  errorText,
  feeText,
  formFromStatement,
  instantLabel,
  lineKindLabel,
  lineRemaining,
  linesTotal,
  moneyText,
  percentFee,
  percentFeeCents,
  percentOk,
  previewOf,
  signerFrom,
  sortedLines,
  statusLabel,
  text,
  validateDraft,
  validatePayout,
  validateSigner,
} from '../../aegis/web/static/js/trust/settlements-model.js';

// The fictional worked example of docs/trust-rules.md (showcase S10).
const S10 = {
  statement_id: 's1',
  matter_id: 'm1',
  status: 'SIGNED',
  gross_amount: '150000.00',
  fee_basis: 'PERCENT',
  fee_percent: '33.3333',
  fee_amount: '49999.95',
  client_net: '91381.45',
  deposit_entry_id: null,
  lines: [
    { line_id: 'l4', kind: 'CLIENT_NET', payee: 'Marguerite Dunleavy', description: 'Client net',
      amount: '91381.45', sort_order: 4, paid: '0.00', pending: '0.00', remaining: '91381.45' },
    { line_id: 'l1', kind: 'FEE', payee: 'Hale & Whitcombe LLP', description: "Attorney's fee",
      amount: '49999.95', sort_order: 1, paid: '0.00', pending: '0.00', remaining: '49999.95' },
    { line_id: 'l2', kind: 'COST', payee: 'Redwood Court Reporting', description: 'Costs',
      amount: '2418.60', sort_order: 2, paid: '2418.60', pending: '0.00', remaining: '0.00' },
    { line_id: 'l3', kind: 'LIEN', payee: 'Bayview Regional Clinic', description: 'Medical lien',
      amount: '6200.00', sort_order: 3, paid: '0.00', pending: '6200.00', remaining: '0.00' },
  ],
};

test('percent fee rounds half up to the cent like percent_of', () => {
  assert.equal(percentFee('150000.00', '33.3333'), '49999.95');
  assert.equal(percentFeeCents(15000000n, '33.3333'), 4999995n);
  assert.equal(percentFee('100.00', '33.333'), '33.33');
  assert.equal(percentFee('0.05', '50'), '0.03'); // 2.5 cents -> 3
  assert.equal(percentFee('0.01', '50'), '0.01'); // 0.5 cent -> 1
  assert.equal(percentFee('1000', '0'), '0.00');
  assert.equal(percentFee('1000', '100'), '1000.00');
  assert.equal(percentFee('1000', 'abc'), null);
  assert.equal(percentFee('x', '10'), null);
});

test('percentOk accepts 0 to 100 only', () => {
  assert.ok(percentOk('0'));
  assert.ok(percentOk('33.3333'));
  assert.ok(percentOk('100'));
  assert.ok(!percentOk('100.01'));
  assert.ok(!percentOk('-1'));
  assert.ok(!percentOk(''));
});

test('client net is gross minus fee and payees', () => {
  assert.equal(clientNetCents(15000000n, 4999995n, [241860n, 620000n]), 9138145n);
  assert.equal(clientNetCents(100n, 200n), -100n);
});

test('amountCents reads typed amounts', () => {
  assert.equal(amountCents('1,500.50'), 150050n);
  assert.equal(amountCents('.5'), 50n);
  assert.equal(amountCents('1.234'), null);
  assert.equal(amountCents(null), null);
});

test('status and line labels', () => {
  assert.equal(statusLabel('DRAFT'), 'Draft');
  assert.equal(statusLabel('SENT'), 'Sent for signature');
  assert.equal(statusLabel('SIGNED'), 'Signed');
  assert.equal(statusLabel('VOID'), 'Void');
  assert.equal(statusLabel(null), '');
  assert.equal(lineKindLabel('OTHER_PAYEE'), 'Other payee');
  assert.equal(lineKindLabel('CLIENT_NET'), 'Client net');
});

test('line remaining uses the server value, else amount - paid - pending', () => {
  assert.equal(lineRemaining(S10.lines[0]), '91381.45');
  assert.equal(lineRemaining({ amount: '100.00', paid: '30.00', pending: '20.00' }), '50.00');
  assert.equal(lineRemaining({ amount: '100.00', paid: '80.00', pending: '40.00' }), '0.00');
});

test('pay out only on a signed statement with money left on the line', () => {
  assert.ok(canPayOut(S10, S10.lines[0]));
  assert.ok(!canPayOut(S10, S10.lines[2]));
  assert.ok(!canPayOut({ ...S10, status: 'SENT' }, S10.lines[0]));
});

test('lines are sorted and total the gross', () => {
  assert.deepEqual(sortedLines(S10).map((l) => l.line_id), ['l1', 'l2', 'l3', 'l4']);
  assert.deepEqual(linesTotal(S10), { total: '150000.00', balanced: true });
  assert.equal(linesTotal({ ...S10, gross_amount: '1.00' }).balanced, false);
});

test('fee text', () => {
  assert.equal(feeText(S10), '33.3333% ($49,999.95)');
  const whole = { fee_basis: 'PERCENT', fee_percent: '33.0000', fee_amount: '33.00' };
  assert.equal(feeText(whole), '33% ($33.00)');
  const fixed = { fee_basis: 'FIXED', fee_percent: null, fee_amount: '10000.00' };
  assert.equal(feeText(fixed), 'Fixed $10,000.00');
});

test('text never shows null, undefined or None', () => {
  assert.equal(text(null), '');
  assert.equal(text(undefined), '');
  assert.equal(text('None'), '');
  assert.equal(text('null', '-'), '-');
  assert.equal(text(' a '), 'a');
  assert.equal(moneyText(null), '');
  assert.equal(moneyText('1234.5'), '$1,234.50');
});

test('dates read like Mon 7 Dec 2026', () => {
  assert.equal(dayLabel('2026-12-07'), 'Mon 7 Dec 2026');
  assert.equal(dayLabel(null), '');
  assert.equal(instantLabel('2026-11-16T15:02:11Z'), 'Mon 16 Nov 2026');
  assert.equal(instantLabel('2026-11-17T03:00:00Z', 'America/Los_Angeles'), 'Mon 16 Nov 2026');
  assert.equal(instantLabel(null), '');
});

test('preview computes the client net live and flags a negative net', () => {
  const form = {
    gross: '150000.00',
    fee_basis: 'PERCENT',
    fee_percent: '33.3333',
    payees: [
      { kind: 'COST', payee: 'Redwood Court Reporting', description: '', amount: '2418.60' },
      { kind: 'LIEN', payee: 'Bayview Regional Clinic', description: '', amount: '6200.00' },
      { kind: 'COST', payee: '', description: '', amount: '' },
    ],
  };
  const p = previewOf(form);
  assert.equal(p.fee, '49999.95');
  assert.equal(p.net, '91381.45');
  assert.equal(p.negative, false);
  const over = previewOf({
    gross: '100',
    fee_basis: 'FIXED',
    fee_amount: '90',
    payees: [{ amount: '20', payee: 'X' }],
  });
  assert.equal(over.net, '-10.00');
  assert.equal(over.negative, true);
  assert.equal(previewOf({ gross: '', fee_basis: 'PERCENT', fee_percent: '10' }).net, null);
});

test('validateDraft and draftBody follow the API', () => {
  const form = {
    matter_id: 'm1',
    deposit_entry_id: '',
    gross: '150,000.00',
    fee_basis: 'PERCENT',
    fee_percent: '33.3333',
    fee_amount: '1',
    payees: [
      { kind: 'COST', payee: 'Redwood Court Reporting', description: 'Filing costs', amount: '2418.60' },
      { kind: 'LIEN', payee: '', description: '', amount: '' },
    ],
  };
  assert.deepEqual(validateDraft(form), []);
  assert.deepEqual(draftBody(form), {
    matter_id: 'm1',
    gross: '150000.00',
    fee_percent: '33.3333',
    payees: [
      { kind: 'COST', payee: 'Redwood Court Reporting', description: 'Filing costs', amount: '2418.60' },
    ],
  });
  const fixedForm = { ...form, fee_basis: 'FIXED', fee_amount: '5000', deposit_entry_id: 'd1' };
  const fixed = draftBody(fixedForm, { withMatter: false });
  assert.equal(fixed.matter_id, undefined);
  assert.equal(fixed.fee_amount, '5000');
  assert.equal(fixed.fee_percent, undefined);
  assert.equal(fixed.deposit_entry_id, 'd1');
  const bad = validateDraft({ matter_id: '', gross: '0', fee_basis: 'PERCENT', fee_percent: '120', payees: [
    { kind: 'COST', payee: '', description: 'x', amount: 'abc' },
  ] });
  assert.equal(bad.length, 5);
});

test('formFromStatement rebuilds the draft form', () => {
  const form = formFromStatement(S10);
  assert.equal(form.gross, '150000.00');
  assert.equal(form.fee_basis, 'PERCENT');
  assert.equal(form.fee_percent, '33.3333');
  assert.equal(form.deposit_entry_id, '');
  assert.deepEqual(form.payees.map((p) => p.kind), ['COST', 'LIEN']);
  assert.equal(formFromStatement(null).fee_basis, 'PERCENT');
});

test('validatePayout refuses more than the remaining', () => {
  assert.deepEqual(validatePayout({ bank_account_id: 'b1', amount: '6200.00' }, '6200.00'), []);
  assert.equal(validatePayout({ bank_account_id: 'b1', amount: '6200.01' }, '6200.00').length, 1);
  assert.equal(validatePayout({ bank_account_id: '', amount: '0' }, '6200.00').length, 2);
});

test('validateSigner', () => {
  const signer = { signer_name: 'M. Dunleavy', signer_email: 'm.dunleavy@example.com' };
  assert.deepEqual(validateSigner(signer), []);
  assert.equal(validateSigner({ signer_name: '', signer_email: 'nope' }).length, 2);
});

test('account label uses name, bank name and last four', () => {
  assert.equal(
    accountLabel({ name: 'IOLTA Trust', bank_name: 'First Bank', account_last4: '4421' }),
    'IOLTA Trust · First Bank ····4421',
  );
  assert.equal(accountLabel({ name: 'IOLTA Trust', bank_name: null, account_last4: null }), 'IOLTA Trust');
  assert.equal(accountLabel({}), 'Trust account');
});

test('signer prefill takes an active portal contact, else the client name', () => {
  const accounts = [
    { status: 'DISABLED', email: 'old@example.com', display_name: 'Old Contact' },
    { status: 'ACTIVE', email: 'dana@larkin.example', display_name: 'Dana Larkin' },
  ];
  assert.deepEqual(signerFrom(accounts, 'Larkin Holdings'), {
    signer_name: 'Dana Larkin',
    signer_email: 'dana@larkin.example',
  });
  assert.deepEqual(signerFrom(null, 'Larkin Holdings'), { signer_name: 'Larkin Holdings', signer_email: '' });
});

test('deposit options list unreversed deposits', () => {
  const ledger = {
    entries: [
      { entry_id: 'd1', entry_type: 'DEPOSIT', transaction_date: '2026-11-13', amount: '150000.00',
        payor_payee: 'Harbor Mutual Insurance' },
      { entry_id: 'd2', entry_type: 'DEPOSIT', transaction_date: '2026-11-10', amount: '10.00',
        payor_payee: null, reversed_by_entry_id: 'r1' },
      { entry_id: 'x', entry_type: 'DISBURSEMENT', transaction_date: '2026-11-14', amount: '-5.00' },
    ],
  };
  assert.deepEqual(depositOptions(ledger), [
    { entry_id: 'd1', label: 'Fri 13 Nov 2026 · $150,000.00 · Harbor Mutual Insurance' },
  ]);
});

test('the panel module loads and the Settlements tab is kept in the hash', async () => {
  const panel = await import('../../aegis/web/static/js/trust/settlements-panel.js');
  assert.equal(typeof panel.renderSettlementsPanel, 'function');
  await import('../../aegis/web/static/js/views/trust.js');
  const { parseTrustHash, trustHash } = await import('../../aegis/web/static/js/trust/trust-model.js');
  assert.deepEqual(parseTrustHash('#/trust?tab=settlements'), { tab: 'settlements', matterId: null });
  assert.equal(trustHash({ tab: 'settlements' }), '#/trust?tab=settlements');
});

test('errorText shows the API message plainly', () => {
  assert.equal(
    errorText({ code: 'SETTLEMENT_LINE_EXCEEDED', message: 'The payouts would exceed the line.' }),
    'The payouts would exceed the line.',
  );
  assert.equal(errorText({ code: 'NEGATIVE_NET', message: null }), 'NEGATIVE_NET');
  assert.equal(errorText(null), 'Something went wrong.');
});
