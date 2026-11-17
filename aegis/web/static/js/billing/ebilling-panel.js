// E-billing submissions of one invoice to the simulated LEDES portal (showcase S8).
// Routes: GET and POST /api/invoices/{id}/ebilling-submissions (docs/api-invoices.md).

import { h } from '../ui.js';

const STATUS = {
  SUBMITTED: ['Submitted', 'invoices__pill'],
  ACCEPTED: ['Accepted', 'invoices__pill invoices__pill--sent'],
  REJECTED: ['Rejected', 'invoices__pill invoices__pill--void'],
};

const HEADS = ['Line', 'Timekeeper', 'Codes', 'Rate', 'Result', 'Notes'];

const text = (value) => (value === null || value === undefined ? '' : String(value));

/** 'ACCEPTED' -> 'Accepted'; unknown values are shown as they are, nothing for an empty value. */
export function statusLabel(status) {
  return STATUS[status]?.[0] ?? text(status);
}

/** True when the invoice's client is billed by LEDES, so it can go to the e-billing portal. */
export function billsByLedes(invoice) {
  const format = text(invoice?.ledes_format);
  return format !== '' && format !== 'NONE';
}

/** An instant as '13 Nov 2026, 4:40 PM' in the given time zone (the browser's when none is given). */
export function instantText(value, timeZone) {
  const raw = text(value);
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  const options = { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' };
  const zone = text(timeZone);
  try {
    return date.toLocaleString('en-GB', zone ? { ...options, timeZone: zone } : options);
  } catch {
    return date.toLocaleString('en-GB', options);
  }
}

/** The submit button shows unless the newest submission was accepted. */
export function canResubmit(submissions) {
  const newest = Array.isArray(submissions) ? submissions[0] : null;
  return !newest || newest.status !== 'ACCEPTED';
}

function lineRows(results) {
  return (Array.isArray(results) ? results : []).map((r) =>
    h(
      'tr',
      null,
      h('td', { class: 'invoices__num' }, text(r.line)),
      h('td', null, text(r.timekeeper)),
      h('td', null, [text(r.task_code), text(r.activity_code)].filter(Boolean).join(' / ')),
      h('td', { class: 'invoices__num invoices__money' }, text(r.rate)),
      h('td', null, r.status === 'FAILED' ? 'Failed' : 'Passed'),
      h('td', { class: 'invoice-account__text' }, (Array.isArray(r.messages) ? r.messages : []).join(' ')),
    ),
  );
}

function submissionItem(submission, timeZone) {
  const [label, pillClass] = STATUS[submission.status] ?? [statusLabel(submission.status), 'invoices__pill'];
  const by = text(submission.submitted_by_name);
  const decided = text(submission.decided_at);
  const results = Array.isArray(submission.line_results) ? submission.line_results : [];
  const failed = results.filter((r) => r.status === 'FAILED').length;
  const details =
    results.length === 0
      ? null
      : h(
          'details',
          null,
          h('summary', null, 'Line results (' + results.length + ' lines, ' + failed + ' failed)'),
          h(
            'table',
            { class: 'invoices__lines invoice-account__table' },
            h('caption', { class: 'invoice-account__caption' }, 'Portal check per line'),
            h('thead', null, h('tr', null, HEADS.map((t) => h('th', { scope: 'col' }, t)))),
            h('tbody', null, lineRows(results)),
          ),
        );
  return h(
    'li',
    { class: 'ebilling__item' },
    h(
      'p',
      null,
      h('span', { class: pillClass }, label),
      ' Submitted ' + instantText(submission.submitted_at, timeZone),
      by ? ' by ' + by : '',
      text(submission.portal_name) ? ' to ' + text(submission.portal_name) : '',
      decided && submission.status !== 'SUBMITTED' ? '; decided ' + instantText(decided, timeZone) : '',
      '.',
    ),
    submission.reason ? h('p', { class: 'ebilling__reason', role: 'note' }, text(submission.reason)) : null,
    details,
  );
}

/**
 * Show an invoice's e-billing submissions and, for LEDES clients, a "Submit to e-billing portal" button.
 * `api` has get/post returning JSON; `invoice` needs invoice_id, status and ledes_format; `me` the user.
 */
export async function renderEbillingSection(container, { api, invoice, me, toast = null } = {}) {
  if (!invoice || !billsByLedes(invoice)) {
    container.replaceChildren();
    return;
  }
  const url = '/api/invoices/' + encodeURIComponent(invoice.invoice_id) + '/ebilling-submissions';
  const canSend = (me?.permissions ?? []).includes('send_invoices');
  const sendable = invoice.status === 'ISSUED' || invoice.status === 'SENT';
  const timeZone = me?.firm_timezone ?? me?.timezone ?? '';
  const status = h('p', { class: 'ebilling__status', role: 'status', 'aria-live': 'polite' });
  let submissions = [];
  let error = '';
  let busy = false;

  const say = (message, kind) => {
    if (toast) toast(message, kind);
    else status.textContent = message;
  };

  async function load() {
    try {
      const body = await api.get(url);
      submissions = Array.isArray(body?.submissions) ? body.submissions : [];
      error = '';
    } catch (e) {
      submissions = [];
      error = e?.message || 'The e-billing submissions could not be loaded.';
    }
    draw();
  }

  async function submit() {
    if (busy) return;
    busy = true;
    draw();
    try {
      const result = await api.post(url, {});
      if (result?.status === 'ACCEPTED') say('The e-billing portal accepted the invoice.', 'success');
      else say('The e-billing portal rejected the invoice: ' + text(result?.reason), 'error');
    } catch (e) {
      say(e?.message || 'The invoice could not be submitted. Try again.', 'error');
    }
    busy = false;
    await load();
  }

  function draw() {
    let label = 'Submit to e-billing portal';
    if (busy) label = 'Submitting…';
    else if (submissions.length) label = 'Submit again to e-billing portal';
    const attrs = { type: 'button', class: 'button', onclick: submit, disabled: busy };
    if (busy) attrs['aria-busy'] = 'true';
    const button = canSend && sendable && canResubmit(submissions) ? h('button', attrs, label) : null;
    let body;
    if (error) {
      body = h('p', { class: 'muted' }, error);
    } else if (submissions.length === 0) {
      body = h('p', { class: 'muted' }, 'Not submitted to the e-billing portal yet.');
    } else {
      const items = submissions.map((s) => submissionItem(s, timeZone));
      body = h('ol', { class: 'ebilling__list', reversed: true }, items);
    }
    container.replaceChildren(
      ...[
        h('h3', { id: 'ebilling-heading-' + invoice.invoice_id }, 'E-billing'),
        body,
        button ? h('div', { class: 'invoices__actions' }, button) : null,
        status,
      ].filter(Boolean),
    );
  }

  draw();
  await load();
}
