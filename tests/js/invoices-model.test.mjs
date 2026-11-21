import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildQuery,
  statusLabel,
  canSend,
  canVoid,
  canCredit,
  parseCents,
  centsToText,
  creditValidation,
  remainingCredit,
  pageInfo,
  pageCount,
  EBILLING_REJECTED_LABEL,
  ebillingFilter,
  withEbillingFilter,
  ebillingPill,
} from '../../aegis/web/static/js/billing/invoices-model.js';

test('buildQuery passes the ebilling filter', () => {
  assert.equal(new URLSearchParams(buildQuery({ ebilling: 'rejected' }, 1)).get('ebilling'), 'rejected');
  assert.equal(new URLSearchParams(buildQuery({ ebilling: '' }, 1)).has('ebilling'), false);
});

test('the rejected checkbox maps to ebilling=rejected and keeps other filters', () => {
  assert.equal(EBILLING_REJECTED_LABEL, 'Rejected by e-billing only');
  assert.equal(ebillingFilter(true), 'rejected');
  assert.equal(ebillingFilter(false), '');
  const on = withEbillingFilter({ status: 'SENT', q: 'acme', ebilling: '' }, true);
  assert.deepEqual(on, { status: 'SENT', q: 'acme', ebilling: 'rejected' });
  const q = new URLSearchParams(buildQuery(on, 1));
  assert.equal(q.get('ebilling'), 'rejected');
  assert.equal(q.get('status'), 'SENT');
  assert.equal(q.get('page'), '1');
  const off = withEbillingFilter(on, false);
  assert.equal(new URLSearchParams(buildQuery(off, 1)).has('ebilling'), false);
  assert.equal(withEbillingFilter(null, true).ebilling, 'rejected');
});

test('ebillingPill labels the latest e-billing result', () => {
  const rejected = ebillingPill({ ebilling_status: 'REJECTED' });
  assert.equal(rejected.label, 'E-billing rejected');
  assert.match(rejected.className, /invoices__pill--ebilling-rejected/);
  assert.doesNotMatch(rejected.className, /muted/);
  const accepted = ebillingPill({ ebilling_status: 'ACCEPTED' });
  assert.equal(accepted.label, 'E-billing accepted');
  assert.match(accepted.className, /muted/);
  assert.equal(ebillingPill({ ebilling_status: 'SUBMITTED' }), null);
  assert.equal(ebillingPill({ ebilling_status: null }), null);
  assert.equal(ebillingPill(undefined), null);
});

test('buildQuery drops empty filters and adds paging', () => {
  assert.equal(buildQuery({}, 1), 'page=1&page_size=50');
  const q = new URLSearchParams(buildQuery({ status: 'SENT', from: '2026-01-01', to: '', q: ' acme ' }, 3));
  assert.equal(q.get('status'), 'SENT');
  assert.equal(q.get('from'), '2026-01-01');
  assert.equal(q.get('q'), 'acme');
  assert.equal(q.has('to'), false);
  assert.equal(q.get('page'), '3');
  assert.equal(buildQuery({}, 0), 'page=1&page_size=50');
});

test('statusLabel', () => {
  assert.equal(statusLabel({ status: 'ISSUED' }), 'Issued');
  assert.equal(statusLabel({ status: 'SENT' }), 'Sent');
  assert.equal(statusLabel({ status: 'VOID' }), 'Void');
  assert.equal(statusLabel({ status: 'ISSUED', credit_of_invoice_number: 'INV-26-0001' }), 'Credit memo');
});

test('canSend, canVoid, canCredit follow permissions and status', () => {
  const issued = { status: 'ISSUED' };
  const sent = { status: 'SENT' };
  const memo = { status: 'ISSUED', credit_of_invoice_number: 'INV-1' };
  assert.equal(canSend(issued, ['send_invoices']), true);
  assert.equal(canSend(sent, ['send_invoices']), false);
  assert.equal(canSend(issued, ['write_off']), false);
  assert.equal(canVoid(sent, ['write_off']), true);
  assert.equal(canVoid({ status: 'VOID' }, ['write_off']), false);
  assert.equal(canVoid(issued, []), false);
  assert.equal(canCredit(issued, ['write_off']), true);
  assert.equal(canCredit(memo, ['write_off']), false);
  assert.equal(canCredit(issued, undefined), false);
});

test('parseCents and centsToText use integers', () => {
  assert.equal(parseCents('125.50'), 12550);
  assert.equal(parseCents('$1,000'), 100000);
  assert.equal(parseCents('0.1'), 10);
  assert.equal(parseCents('1.234'), null);
  assert.equal(parseCents('-5'), null);
  assert.equal(parseCents(''), null);
  assert.equal(centsToText(12550), '125.50');
  assert.equal(centsToText(5), '0.05');
});

test('creditValidation', () => {
  assert.deepEqual(creditValidation('50', '100.00'), { ok: true, cents: 5000, message: '' });
  assert.equal(creditValidation('100.00', '100.00').ok, true);
  assert.equal(creditValidation('100.01', '100.00').ok, false);
  assert.equal(creditValidation('0', '100.00').ok, false);
  assert.equal(creditValidation('abc', '100.00').ok, false);
  assert.equal(creditValidation('1.999', '100.00').ok, false);
});

test('remainingCredit subtracts live credit memos', () => {
  const inv = {
    total: '500.00',
    credits: [
      { total: '-100.50', status: 'ISSUED' },
      { total: '-200.00', status: 'VOID' },
    ],
  };
  assert.equal(remainingCredit(inv), '399.50');
  assert.equal(remainingCredit({ total: '10.00' }), '10.00');
});

test('pageInfo and pageCount', () => {
  assert.equal(pageInfo(1240, 2, 50), 'Showing 51-100 of 1,240');
  assert.equal(pageInfo(1240, 25, 50), 'Showing 1,201-1,240 of 1,240');
  assert.equal(pageInfo(7, 1, 50), 'Showing 1-7 of 7');
  assert.equal(pageInfo(0, 1, 50), 'No invoices');
  assert.equal(pageCount(1240, 50), 25);
  assert.equal(pageCount(0, 50), 1);
});
