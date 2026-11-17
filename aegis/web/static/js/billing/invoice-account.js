// Invoice "Payments and balance" section: applications, adjustments, reminders, disputes, and the
// A/R actions (credit, write off, reminder, dispute, pay from trust).

import { h, confirmDialog } from '../ui.js';
import { formatMoney, formatDate } from '../format.js';

export const CREDIT_REASONS = [
  ['COURTESY', 'Courtesy'],
  ['BILLING_ERROR', 'Billing error'],
  ['OTHER', 'Other'],
];

export const WRITE_OFF_REASONS = [
  ['SMALL_BALANCE', 'Small balance'],
  ['UNCOLLECTIBLE', 'Uncollectible'],
  ['SETTLEMENT', 'Settlement'],
  ['OTHER', 'Other'],
];

/** Readable label for an adjustment reason code; an unknown code is returned as is. */
export function reasonLabel(code) {
  const found = [...CREDIT_REASONS, ...WRITE_OFF_REASONS].find(([c]) => c === code);
  return found ? found[1] : String(code ?? '');
}

/** Days overdue at which each reminder level becomes due (mirrors aegis/ar/allocation.py). */
export const REMINDER_DAYS = { 1: 15, 2: 45, 3: 75 };

function dayNumber(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso ?? ''));
  if (!match) return null;
  return Math.floor(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])) / 86400000);
}

/** Whole days past the due date, never negative; 0 when a date is missing. */
export function daysOverdue(dueDate, asOf) {
  const due = dayNumber(dueDate);
  const now = dayNumber(asOf);
  if (due === null || now === null) return 0;
  return Math.max(0, now - due);
}

/** Lowest reminder level that is due and not yet sent; null when none is due or the invoice is disputed. */
export function nextReminderLevel(dueDate, asOf, sentLevels = [], disputed = false) {
  if (disputed) return null;
  const sent = new Set(sentLevels);
  const overdue = daysOverdue(dueDate, asOf);
  for (const level of [1, 2, 3]) {
    if (overdue >= REMINDER_DAYS[level] && !sent.has(level)) return level;
  }
  return null;
}

function toCents(text) {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(String(text ?? '').trim());
  if (!match) return null;
  return BigInt(match[1]) * 100n + BigInt((match[2] ?? '').padEnd(2, '0') || '0');
}

/** Strip a leading $ and thousands commas from typed money. */
export function cleanAmount(text) {
  return String(text ?? '').trim().replace(/^\$/, '').replace(/,/g, '');
}

/** Check a typed amount: more than 0, at most 2 decimals, not above the balance. {ok, message}. */
export function validateAmount(text, balance) {
  const cents = toCents(cleanAmount(text));
  if (cents === null) return { ok: false, message: 'Enter an amount such as 50.00 (at most two decimals).' };
  if (cents <= 0n) return { ok: false, message: 'The amount must be more than 0.' };
  const max = toCents(balance);
  if (max !== null && cents > max) {
    return { ok: false, message: 'The amount cannot be more than the open balance of ' + formatMoney(balance) + '.' };
  }
  return { ok: true, message: '' };
}

/** The dispute whose status is OPEN, or null. */
export function openDispute(disputes) {
  return (disputes ?? []).find((d) => d.status === 'OPEN') ?? null;
}

/** Application rows are shown newest first; reversal rows are left out. */
export function visibleApplications(applications) {
  return (applications ?? []).filter((a) => !a.reverses_application_id);
}

export function trustStatusMessage(status) {
  if (status === 'PENDING') return 'Waiting for a second approver';
  if (status === 'POSTED') return 'Paid from trust';
  return String(status ?? '');
}

function hasPermission(permissions, name) {
  return permissions.includes(name);
}

/** E-billing submissions under the account section, for invoices whose client bills by LEDES. */
async function showEbilling(box, ctx, invoiceId, invoice) {
  try {
    const known = invoice ?? (await ctx.api.get('/api/billing/invoices/' + encodeURIComponent(invoiceId)));
    if (!known || !known.ledes_format || known.ledes_format === 'NONE') return;
    const { renderEbillingSection } = await import('./ebilling-panel.js');
    await renderEbillingSection(box, { api: ctx.api, invoice: known, me: ctx.me, toast: ctx.toast });
  } catch (error) {
    const message = error?.message || 'The e-billing submissions could not be loaded.';
    box.replaceChildren(h('p', { class: 'muted' }, message));
  }
}

export async function renderInvoiceAccount(
  container,
  ctx,
  invoiceId,
  { onChanged = null, dueDate = null, invoice = null } = {},
) {
  const permissions = ctx.me?.permissions ?? [];
  const canRecord = hasPermission(permissions, 'record_payments');
  const canWriteOff = hasPermission(permissions, 'write_off');
  const base = '/api/ar/invoices/' + encodeURIComponent(invoiceId);
  const ebillingBox = h('section', { class: 'ebilling', 'aria-label': 'E-billing' });
  let account = null;

  const fail = (error) => ctx.toast(error?.message ?? 'Something went wrong.', 'error');

  async function load() {
    try {
      account = await ctx.api.get(base + '/account');
    } catch (error) {
      account = null;
      fail(error);
    }
    draw();
  }

  async function changed() {
    await load();
    if (onChanged) await onChanged();
  }

  /** Show a dialog until the form validates (or the user cancels). Returns {confirmed, reason} or null. */
  async function ask(options, validate) {
    for (;;) {
      const result = await confirmDialog(options);
      if (!result.confirmed) return null;
      const problem = validate ? validate() : '';
      if (!problem) return result;
      ctx.toast(problem, 'error');
    }
  }

  async function send(path, payload, success) {
    try {
      const result = await ctx.api.post(base + path, payload);
      ctx.toast(success(result), 'success');
    } catch (error) {
      fail(error);
    }
    await changed();
  }

  const labelled = (id, text, control) => h('div', { class: 'invoice-account__field' }, h('label', { for: id }, text), control);
  const dateField = (id, value) => h('input', { class: 'input', type: 'date', id, value });
  const select = (id, options) =>
    h('select', { class: 'input', id }, options.map(([value, label]) => h('option', { value }, label)));

  async function doAdjust(kind) {
    const isWriteOff = kind === 'write-off';
    const reasons = isWriteOff ? WRITE_OFF_REASONS : CREDIT_REASONS;
    const amount = h('input', { class: 'input invoices__amount', id: 'ia-amount', inputmode: 'decimal', value: account.balance });
    const date = dateField('ia-date', account.as_of);
    const code = select('ia-code', reasons);
    const note = h('textarea', { class: 'input', id: 'ia-note', rows: '2' });
    const body = h(
      'div',
      null,
      h('p', null, 'Open balance ' + formatMoney(account.balance) + '.'),
      labelled('ia-amount', 'Amount', amount),
      labelled('ia-date', 'Date', date),
      labelled('ia-code', 'Reason', code),
      labelled('ia-note', 'Note (required)', note),
    );
    const result = await ask(
      { title: isWriteOff ? 'Write off' : 'Credit', body, confirmLabel: isWriteOff ? 'Write off' : 'Apply credit' },
      () => {
        const check = validateAmount(amount.value, account.balance);
        if (!check.ok) return check.message;
        if (!date.value) return 'Choose a date.';
        if (!note.value.trim()) return 'A note is required.';
        return '';
      },
    );
    if (!result) return;
    await send(
      '/' + kind,
      { amount: cleanAmount(amount.value), adjusted_on: date.value, reason_code: code.value, note: note.value.trim() },
      () => (isWriteOff ? 'Write-off recorded.' : 'Credit recorded.'),
    );
  }

  async function doReminder() {
    const level = nextReminderLevel(dueDate, account.as_of, account.reminders.map((r) => r.level), !!openDispute(account.disputes));
    const date = dateField('ia-date', account.as_of);
    const levelSelect = select('ia-level', [
      ['', level ? 'Next due (level ' + level + ')' : 'Let the system choose'],
      ['1', 'Level 1'],
      ['2', 'Level 2'],
      ['3', 'Level 3'],
    ]);
    const channel = select('ia-channel', [
      ['EMAIL', 'Email'],
      ['PORTAL', 'Portal'],
      ['PRINT', 'Print'],
    ]);
    const body = h(
      'div',
      null,
      h('p', null, level ? 'Level ' + level + ' is due.' : 'No reminder looks due; the system will check.'),
      labelled('ia-date', 'Sent on', date),
      labelled('ia-level', 'Level', levelSelect),
      labelled('ia-channel', 'Channel', channel),
    );
    const result = await ask({ title: 'Send reminder', body, confirmLabel: 'Send reminder' }, () =>
      date.value ? '' : 'Choose a date.',
    );
    if (!result) return;
    const payload = { sent_on: date.value, channel: channel.value };
    if (levelSelect.value) payload.level = Number(levelSelect.value);
    await send('/reminders', payload, (r) => 'Level ' + (r?.level ?? '') + ' reminder recorded.');
  }

  async function doOpenDispute() {
    const date = dateField('ia-date', account.as_of);
    const reason = h('textarea', { class: 'input', id: 'ia-reason', rows: '2' });
    const body = h('div', null, labelled('ia-date', 'Opened on', date), labelled('ia-reason', 'Reason', reason));
    const result = await ask({ title: 'Open dispute', body, confirmLabel: 'Open dispute' }, () => {
      if (!date.value) return 'Choose a date.';
      return reason.value.trim() ? '' : 'A reason is required.';
    });
    if (!result) return;
    await send('/disputes', { opened_on: date.value, reason: reason.value.trim() }, () => 'Dispute opened.');
  }

  async function doResolveDispute(dispute) {
    const date = dateField('ia-date', account.as_of);
    const resolution = h('textarea', { class: 'input', id: 'ia-resolution', rows: '2' });
    const body = h('div', null, labelled('ia-date', 'Resolved on', date), labelled('ia-resolution', 'Resolution', resolution));
    const result = await ask({ title: 'Resolve dispute', body, confirmLabel: 'Resolve' }, () => {
      if (!date.value) return 'Choose a date.';
      return resolution.value.trim() ? '' : 'A resolution is required.';
    });
    if (!result) return;
    try {
      await ctx.api.post('/api/ar/disputes/' + encodeURIComponent(dispute.dispute_id) + '/resolve', {
        resolved_on: date.value,
        resolution: resolution.value.trim(),
      });
      ctx.toast('Dispute resolved.', 'success');
    } catch (error) {
      fail(error);
    }
    await changed();
  }

  async function doTrust() {
    const amount = h('input', { class: 'input invoices__amount', id: 'ia-amount', inputmode: 'decimal', value: account.balance });
    const date = dateField('ia-date', account.as_of);
    const approved = h('input', { type: 'checkbox', id: 'ia-approved' });
    const body = h(
      'div',
      null,
      h('p', null, 'Open balance ' + formatMoney(account.balance) + '. Uses trust money of this matter.'),
      labelled('ia-amount', 'Amount', amount),
      labelled('ia-date', 'Date', date),
      h('div', null, approved, h('label', { for: 'ia-approved' }, ' Client approved')),
    );
    const result = await ask({ title: 'Pay from trust', body, confirmLabel: 'Pay from trust' }, () => {
      const check = validateAmount(amount.value, account.balance);
      if (!check.ok) return check.message;
      return date.value ? '' : 'Choose a date.';
    });
    if (!result) return;
    await send(
      '/trust-application',
      { amount: cleanAmount(amount.value), applied_on: date.value, client_approved: approved.checked },
      (r) => trustStatusMessage(r?.status),
    );
  }

  function draw() {
    if (!account) {
      const missing = h('p', { class: 'muted' }, 'The payments and balance could not be loaded.');
      container.replaceChildren(missing, ebillingBox);
      return;
    }
    const dispute = openDispute(account.disputes);
    const hasBalance = toCents(account.balance) > 0n;
    const button = (label, handler) => h('button', { type: 'button', class: 'button', onclick: handler }, label);
    const actions = [];
    if (canRecord && hasBalance) {
      actions.push(button('Credit', () => doAdjust('credit')));
      if (canWriteOff) actions.push(button('Write off', () => doAdjust('write-off')));
      actions.push(button('Reminder', doReminder));
      actions.push(dispute ? button('Resolve dispute', () => doResolveDispute(dispute)) : button('Open dispute', doOpenDispute));
      actions.push(button('Pay from trust', doTrust));
    } else if (canRecord && dispute) {
      actions.push(button('Resolve dispute', () => doResolveDispute(dispute)));
    }

    const table = (caption, heads, rows) =>
      rows.length === 0
        ? null
        : h(
            'table',
            { class: 'invoices__lines invoice-account__table' },
            h('caption', { class: 'invoice-account__caption' }, caption),
            h('thead', null, h('tr', null, heads.map((t) => h('th', { scope: 'col' }, t)))),
            h('tbody', null, rows),
          );
    const num = (text) => h('td', { class: 'invoices__num' }, text);
    const money = (text) => h('td', { class: 'invoices__num invoices__money' }, formatMoney(text));

    const applications = visibleApplications(account.applications).map((a) =>
      h(
        'tr',
        null,
        num(formatDate(a.applied_on)),
        h('td', null, a.method ?? ''),
        h('td', null, a.reference_number ?? ''),
        money(a.amount),
        h('td', null, a.payment_status === 'RETURNED' ? h('span', { class: 'invoices__pill invoices__pill--void' }, 'Returned') : ''),
      ),
    );
    const adjustments = account.adjustments.map((a) =>
      h(
        'tr',
        null,
        num(formatDate(a.adjusted_on)),
        h('td', null, a.kind === 'WRITE_OFF' ? 'Write-off' : 'Credit'),
        h('td', null, reasonLabel(a.reason_code)),
        h('td', { class: 'invoice-account__text' }, a.note ?? ''),
        money(a.amount),
      ),
    );
    const reminders = account.reminders.map((r) =>
      h('tr', null, num(formatDate(r.sent_on)), h('td', null, 'Level ' + r.level), h('td', null, r.channel)),
    );
    const disputes = account.disputes.map((d) =>
      h(
        'tr',
        null,
        num(formatDate(d.opened_on)),
        h('td', null, d.status === 'OPEN' ? 'Open' : 'Resolved'),
        h('td', { class: 'invoice-account__text' }, d.reason + (d.resolution ? ' → ' + d.resolution : '')),
        num(d.resolved_on ? formatDate(d.resolved_on) : ''),
      ),
    );

    container.replaceChildren(
      ...[
        h('h3', null, 'Payments and balance'),
        h(
          'dl',
          { class: 'invoices__totals' },
          ...[
            ['Total', account.total],
            ['Paid', account.paid],
            ['Credits and write-offs', account.adjusted],
          ].flatMap(([label, value]) => [h('dt', null, label), h('dd', { class: 'invoices__money' }, formatMoney(value))]),
          h('dt', null, 'Open balance'),
          h(
            'dd',
            { class: 'invoices__money' },
            formatMoney(account.balance),
            account.bucket ? h('span', { class: 'invoice-account__bucket' }, ' ' + account.bucket + ' days') : null,
            dispute ? h('span', { class: 'invoices__pill invoices__pill--void invoice-account__disputed' }, 'Disputed') : null,
          ),
        ),
        actions.length > 0 ? h('div', { class: 'invoices__actions' }, ...actions) : null,
        table('Payments applied', ['Date', 'Method', 'Reference', 'Amount', ''], applications),
        table('Credits and write-offs', ['Date', 'Type', 'Reason', 'Note', 'Amount'], adjustments),
        table('Reminders', ['Sent', 'Level', 'Channel'], reminders),
        table('Disputes', ['Opened', 'Status', 'Reason', 'Resolved'], disputes),
        ebillingBox,
      ].filter(Boolean),
    );
  }

  await load();
  await showEbilling(ebillingBox, ctx, invoiceId, invoice);
}
