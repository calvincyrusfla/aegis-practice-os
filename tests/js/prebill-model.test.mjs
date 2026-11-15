import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  canInclude,
  centsToText,
  groupLines,
  hasBlockFlag,
  lineNet,
  severityText,
  shownDescription,
  stateActions,
  stateLabel,
  toCents,
  validateWritedown,
  validateWritedownNote,
  warningText,
} from '../../aegis/web/static/js/billing/prebill-model.js';

test('toCents and centsToText use integer cents', () => {
  assert.equal(toCents('12.5'), 1250n);
  assert.equal(toCents('0.10'), 10n);
  assert.equal(toCents('-3.1'), -310n);
  assert.equal(toCents('.5'), 50n);
  assert.equal(toCents('7'), 700n);
  assert.equal(toCents('1.234'), null);
  assert.equal(toCents('abc'), null);
  assert.equal(toCents(''), null);
  assert.equal(toCents(null), null);
  assert.equal(centsToText(1250n), '12.50');
  assert.equal(centsToText(-5n), '-0.05');
  assert.equal(centsToText(0n), '0.00');
});

test('groupLines splits by source and sorts by date', () => {
  const lines = [
    { line_id: 'a', source: 'TIME', line_date: '2026-10-05' },
    { line_id: 'b', source: 'EXPENSE', line_date: '2026-10-03' },
    { line_id: 'c', source: 'TIME', line_date: '2026-10-01' },
    { line_id: 'd', source: 'FLAT_FEE', line_date: '2026-10-31' },
    { line_id: 'e', source: 'HYBRID_FEE', line_date: '2026-10-15' },
    { line_id: 'f', source: 'EXPENSE', line_date: '2026-10-02' },
    { line_id: 'g', source: 'ADJUSTMENT', line_date: '2026-10-02' },
  ];
  const groups = groupLines(lines);
  assert.deepEqual(groups.fees.map((l) => l.line_id), ['c', 'g', 'a']);
  assert.deepEqual(groups.expenses.map((l) => l.line_id), ['f', 'b']);
  assert.deepEqual(groups.fixed.map((l) => l.line_id), ['e', 'd']);
  assert.deepEqual(groupLines([]), { fees: [], expenses: [], fixed: [] });
  assert.deepEqual(groupLines(undefined), { fees: [], expenses: [], fixed: [] });
});

test('groupLines keeps input order for equal dates', () => {
  const lines = [
    { line_id: 'x', source: 'TIME', line_date: '2026-10-01' },
    { line_id: 'y', source: 'TIME', line_date: '2026-10-01' },
  ];
  assert.deepEqual(groupLines(lines).fees.map((l) => l.line_id), ['x', 'y']);
});

test('lineNet subtracts the write-down in cents', () => {
  assert.equal(lineNet({ amount: '375.00', writedown_amount: '25.00', included: true }), '350.00');
  assert.equal(lineNet({ amount: '0.30', writedown_amount: '0.10', included: true }), '0.20');
  assert.equal(lineNet({ amount: '100.00', writedown_amount: null, included: true }), '100.00');
  assert.equal(lineNet({ amount: '100.00', included: true }), '100.00');
  assert.equal(lineNet({ amount: '100.00', writedown_amount: '100.00', included: true }), '0.00');
  assert.equal(lineNet({ amount: '100.00', writedown_amount: '10.00', included: false }), '0.00');
  assert.equal(lineNet(null), '0.00');
});

test('validateWritedown checks amount then reason', () => {
  assert.equal(validateWritedown('25.00', '375.00', 'COURTESY'), null);
  assert.equal(validateWritedown('375', '375.00', 'COURTESY'), null);
  assert.equal(validateWritedown('375.01', '375.00', 'COURTESY'), 'Enter an amount up to $375.00.');
  assert.equal(validateWritedown('', '375.00', 'COURTESY'), 'Enter an amount up to $375.00.');
  assert.equal(validateWritedown('0', '375.00', 'COURTESY'), 'Enter an amount up to $375.00.');
  assert.equal(validateWritedown('-5', '375.00', 'COURTESY'), 'Enter an amount up to $375.00.');
  assert.equal(validateWritedown('abc', '1250.00', 'COURTESY'), 'Enter an amount up to $1,250.00.');
  assert.equal(validateWritedown('1.234', '375.00', 'COURTESY'), 'Enter an amount up to $375.00.');
  assert.equal(validateWritedown('25', '375.00', ''), 'Choose a reason.');
  assert.equal(validateWritedown('25', '375.00', null), 'Choose a reason.');
});

test('validateWritedownNote requires a note for OTHER only', () => {
  assert.equal(validateWritedownNote('OTHER', ''), 'Add a note for the reason Other.');
  assert.equal(validateWritedownNote('OTHER', '   '), 'Add a note for the reason Other.');
  assert.equal(validateWritedownNote('OTHER', 'Agreed with client'), null);
  assert.equal(validateWritedownNote('COURTESY', ''), null);
});

test('warningText passes the message through and falls back by code', () => {
  assert.equal(warningText({ code: 'FEE_CAP_90', message: 'Fees are at 92% of the cap.' }), 'Fees are at 92% of the cap.');
  assert.equal(warningText({ code: 'FEE_CAP_90' }), 'Fees have reached 90% of the fee cap.');
  assert.equal(warningText({ code: 'FEE_CAP_75', message: '' }), 'Check the fee cap on this matter.');
  assert.equal(warningText({ code: 'BUDGET_80' }), 'Check the budget on this matter.');
  assert.equal(warningText({ code: 'BUDGET_OVER' }), 'Fees are over the budget.');
  assert.equal(warningText({}), 'Check this pre-bill before it is finalized.');
  assert.equal(warningText(null), 'Check this pre-bill before it is finalized.');
});

test('stateActions lists the next states with labels', () => {
  assert.deepEqual(stateActions('BUILT'), [
    { state: 'ATTORNEY_REVIEW', label: 'Send to attorney review' },
    { state: 'READY', label: 'Ready' },
    { state: 'HELD', label: 'Hold' },
  ]);
  assert.deepEqual(
    stateActions('ATTORNEY_REVIEW').map((a) => a.state),
    ['READY', 'HELD', 'BUILT'],
  );
  assert.deepEqual(
    stateActions('READY').map((a) => a.label),
    ['Send to attorney review', 'Hold', 'Back to built'],
  );
  assert.deepEqual(
    stateActions('HELD').map((a) => a.state),
    ['BUILT', 'ATTORNEY_REVIEW', 'READY'],
  );
  assert.deepEqual(stateActions('FINALIZED'), []);
  assert.deepEqual(stateActions('NOPE'), []);
  for (const state of ['BUILT', 'ATTORNEY_REVIEW', 'READY', 'HELD']) {
    assert.ok(!stateActions(state).some((a) => a.state === state));
  }
});

test('stateLabel gives pill text', () => {
  assert.equal(stateLabel('ATTORNEY_REVIEW'), 'Attorney review');
  assert.equal(stateLabel('FINALIZED'), 'Finalized');
  assert.equal(stateLabel('ODD'), 'ODD');
});

test('severityText and hasBlockFlag', () => {
  assert.equal(severityText('BLOCK'), 'Blocks billing');
  assert.equal(severityText('warn'), 'Warning');
  assert.equal(severityText('INFO'), 'Note');
  assert.equal(severityText(undefined), 'Note');
  assert.equal(hasBlockFlag({ flags: [{ severity: 'WARN' }, { severity: 'BLOCK' }] }), true);
  assert.equal(hasBlockFlag({ flags: [{ severity: 'WARN' }] }), false);
  assert.equal(hasBlockFlag({ flags: [] }), false);
  assert.equal(hasBlockFlag({}), false);
});

test('shownDescription prefers the edited text', () => {
  assert.equal(shownDescription({ description: 'Draft motion', edited_description: 'Draft motion to dismiss' }), 'Draft motion to dismiss');
  assert.equal(shownDescription({ description: 'Draft motion', edited_description: null }), 'Draft motion');
  assert.equal(shownDescription({ description: 'Draft motion', edited_description: '  ' }), 'Draft motion');
  assert.equal(shownDescription(null), '');
});

test('the panel module loads and exports renderPrebillPanel', async () => {
  const panel = await import('../../aegis/web/static/js/billing/prebill-panel.js');
  assert.equal(typeof panel.renderPrebillPanel, 'function');
});

test('canInclude only for excluded lines with a charge', () => {
  assert.equal(canInclude({ included: false, amount: '50.00' }), true);
  assert.equal(canInclude({ included: false, amount: '0.00' }), false);
  assert.equal(canInclude({ included: true, amount: '50.00' }), false);
  assert.equal(canInclude(null), false);
});
