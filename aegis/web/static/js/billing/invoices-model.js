// Pure logic for the invoices panel (no DOM). Money is handled as integer cents parsed from strings.

export const PAGE_SIZE = 50;

export const SEND_CHOICES = [
  { via: 'EMAIL', label: 'Email' },
  { via: 'PORTAL', label: 'Portal' },
  { via: 'EBILLING', label: 'E-billing' },
  { via: 'PRINT', label: 'Print' },
];

const STATUS_LABELS = { DRAFT: 'Draft', ISSUED: 'Issued', SENT: 'Sent', VOID: 'Void' };

/** Query string (no leading '?') for GET /api/billing/invoices; empty filters are left out. */
export function buildQuery(filters = {}, page = 1, pageSize = PAGE_SIZE) {
  const params = new URLSearchParams();
  const f = filters ?? {};
  for (const key of ['status', 'client_id', 'matter_id', 'from', 'to', 'q', 'ebilling']) {
    const value = String(f[key] ?? '').trim();
    if (value) params.set(key, value);
  }
  const pageNumber = Number.isInteger(page) && page >= 1 ? page : 1;
  params.set('page', String(pageNumber));
  params.set('page_size', String(pageSize));
  return params.toString();
}

/** Text for the status pill: 'Credit memo' when the invoice credits another one. */
export function statusLabel(invoice) {
  if (invoice && invoice.credit_of_invoice_number) return 'Credit memo';
  return STATUS_LABELS[invoice?.status] ?? String(invoice?.status ?? '');
}

export const EBILLING_REJECTED_LABEL = 'Rejected by e-billing only';

/** The `ebilling` filter value for the 'Rejected by e-billing only' checkbox: 'rejected' or ''. */
export function ebillingFilter(checked) {
  return checked ? 'rejected' : '';
}

/** The filters after the checkbox changes: ebilling set or cleared, other filters kept. */
export function withEbillingFilter(filters, checked) {
  return { ...(filters ?? {}), ebilling: ebillingFilter(checked) };
}

/** Pill for the latest e-billing result of a listed invoice: {label, className}, or null for none. */
export function ebillingPill(invoice) {
  const status = invoice?.ebilling_status;
  if (status === 'REJECTED') {
    return { label: 'E-billing rejected', className: 'invoices__pill invoices__pill--ebilling-rejected' };
  }
  if (status === 'ACCEPTED') {
    return { label: 'E-billing accepted', className: 'invoices__pill invoices__pill--ebilling-accepted muted' };
  }
  return null;
}

function holds(permissions, name) {
  return Array.isArray(permissions) && permissions.includes(name);
}

function isLive(invoice) {
  return invoice?.status === 'ISSUED' || invoice?.status === 'SENT';
}

export function canSend(invoice, permissions) {
  return holds(permissions, 'send_invoices') && invoice?.status === 'ISSUED';
}

export function canVoid(invoice, permissions) {
  return holds(permissions, 'write_off') && isLive(invoice);
}

export function canCredit(invoice, permissions) {
  return holds(permissions, 'write_off') && isLive(invoice) && !invoice.credit_of_invoice_number;
}

/** '1234.5' -> 123450; null when the text is not a plain amount with at most two decimals. */
export function parseCents(text) {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(String(text ?? '').trim().replace(/^\$/, '').replace(/,/g, ''));
  if (!match) return null;
  return Number(match[1]) * 100 + Number((match[2] ?? '').padEnd(2, '0') || '0');
}

/** Cents back to a decimal string with two places: 12550 -> '125.50'. */
export function centsToText(cents) {
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  return sign + Math.floor(abs / 100) + '.' + String(abs % 100).padStart(2, '0');
}

/** Check a credit amount against the most that can be credited. Returns {ok, cents, message}. */
export function creditValidation(amountText, invoiceTotal) {
  const cents = parseCents(amountText);
  if (cents === null) {
    return { ok: false, cents: null, message: 'Enter an amount in dollars, such as 125.50.' };
  }
  if (cents <= 0) return { ok: false, cents, message: 'The credit must be more than zero.' };
  const limit = parseCents(invoiceTotal);
  if (limit !== null && cents > limit) {
    return { ok: false, cents, message: 'The credit cannot be more than ' + centsToText(limit) + '.' };
  }
  return { ok: true, cents, message: '' };
}

/** What can still be credited, as a decimal string: the total less earlier (non-void) credit memos. */
export function remainingCredit(invoice) {
  let cents = parseCents(String(invoice?.total ?? '').replace(/^-/, '')) ?? 0;
  for (const credit of invoice?.credits ?? []) {
    if (credit.status === 'VOID') continue;
    cents -= parseCents(String(credit.total ?? '').replace(/^-/, '')) ?? 0;
  }
  return centsToText(Math.max(0, cents));
}

/** 'Showing 51-100 of 1,240'. */
export function pageInfo(totalCount, page, pageSize) {
  const total = Number(totalCount) || 0;
  if (total === 0) return 'No invoices';
  const size = Number(pageSize) || PAGE_SIZE;
  const start = (Math.max(1, Number(page) || 1) - 1) * size + 1;
  const end = Math.min(start + size - 1, total);
  const fmt = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return 'Showing ' + fmt(start) + '-' + fmt(end) + ' of ' + fmt(total);
}

/** Number of pages for a result set (at least 1). */
export function pageCount(totalCount, pageSize) {
  const size = Number(pageSize) || PAGE_SIZE;
  return Math.max(1, Math.ceil((Number(totalCount) || 0) / size));
}
