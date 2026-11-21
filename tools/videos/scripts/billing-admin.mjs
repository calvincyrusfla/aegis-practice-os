// "A day in billing": the Billing Admin tutorial video (Hannah Kerr, Billing Manager).
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// The only change it makes is one write-down on one line of a pre-bill in the Pre-bills built column.
// It never moves a pre-bill, finalizes the run, sends, credits or voids an invoice, records or
// settles a payment, so the other role videos start from the same data.

// The rejected invoice (showcase S8, docs/demo-edition.md 7.2.2) is a full-share Harborline invoice
// of the M2 run. With the list searched for "Harborline", the newest rows are the M2 run invoices
// (the open run has no invoices and off-cycle invoices are never Harborline), and the list is
// ordered by date and then invoice number, newest first. S8 is the lowest-numbered 100% invoice of
// that date, so it is the last 100% row that shares the first row's date.
const ROW = '//tr[contains(concat(" ", @class, " "), " invoices__row ")]';
const S8_ROW = `xpath=(${ROW}[td[2] = (${ROW})[1]/td[2]][normalize-space(td[6]) = "100%"])[last()]`;

// Board columns are labelled by their heading id (billing-col-<STATE>, views/billing.js).
const column = (state) => `section.billing__column[aria-labelledby="billing-col-${state}"]`;

export default {
  id: 'billing-admin',
  title: 'A day in billing',
  role: 'Billing Admin',
  sign_in_as: 'Hannah Kerr',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Start of the day',
      narration:
        'Good morning. In this video you spend a working day as Hannah Kerr, the billing manager at a ' +
        'small litigation firm. Every name you will see is fictional demo data. Your day starts on the ' +
        'Dashboard. A slash R by age shows what clients owe, sorted by how old it is. Ready to bill ' +
        'shows released time that is not on an invoice yet. Realization compares what the work was ' +
        'worth with what was billed and collected. The Bill run tile shows this month’s open run.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--unbilled', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--realization', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 2400 },
      ],
    },
    {
      id: 'run',
      chapter: 'The open bill run',
      narration:
        'Open Billing. The Bill runs tab lists every run; the older ones are closed and the newest one ' +
        'is still open. Click its name. The board holds one pre-bill for every matter with time to bill. ' +
        'That time comes from the associates and paralegals: when they release their day in Time review, ' +
        'it lands here. Draft time never does. Each column is a state: Pre-bills built, Attorney review, ' +
        'Ready to finalize, and Held.',
      actions: [
        { do: 'goto', hash: '#/billing' },
        { do: 'wait', ms: 1500 },
        { do: 'click', role: 'tab', name: 'Bill runs' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: 'table.billing__runs', ms: 2400 },
        // Only the current run is open; the older runs are closed.
        { do: 'click', selector: 'table.billing__runs tbody tr:has-text("Open") button.billing__link' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.billing__board', ms: 2600 },
        { do: 'highlight', selector: column('BUILT'), ms: 1800 },
        { do: 'highlight', selector: column('ATTORNEY_REVIEW'), ms: 1800 },
        { do: 'highlight', selector: column('READY'), ms: 1800 },
      ],
    },
    {
      id: 'writedown',
      chapter: 'Write down a line',
      narration:
        'Click Review on a card in the Pre-bills built column. The pre-bill opens beside the board, with ' +
        'its totals, its payer and every line: the date, the timekeeper, the narrative, the hours and the ' +
        'rate. Say the client should not pay for part of a line. Click Write down, enter ten dollars, and ' +
        'choose a reason, here Courtesy discount. A reason is always required, so the partner and the ' +
        'reports can see why the fee went down. Click Save write-down.',
      actions: [
        { do: 'click', selector: `${column('BUILT')} article.billing__card .button--primary` },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.prebill__totals', ms: 2000 },
        { do: 'highlight', selector: '.prebill__line', ms: 2400 },
        // The line's own button; "Write down" alone would also match "Write-downs" in the totals.
        { do: 'click', selector: '.prebill__line-actions button:text-is("Write down")' },
        { do: 'wait', ms: 800 },
        { do: 'type', label: 'Amount (up to', text: '10.00' },
        // Typing into the native select picks the option by its label; Enter confirms it.
        { do: 'type', label: 'Reason', text: 'Courtesy' },
        { do: 'press', key: 'Enter' },
        { do: 'wait', ms: 600 },
        { do: 'click', role: 'button', name: 'Save write-down' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.prebill__writedown', ms: 2200 },
        { do: 'click', role: 'button', name: 'Close pre-bill' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'flags',
      chapter: 'Guideline flags',
      narration:
        'Some cards carry a red chip that counts guideline flags. Review one in the Attorney review ' +
        'column. Insurance clients such as Harborline Mutual Insurance send billing guidelines, and ' +
        'Aegis checks every line against them. Under a flagged line you see why: a narrative that lumps ' +
        'several tasks together, a missing task code, a very long entry or an internal conference. You ' +
        'do not have to guess what the client will reject. The responsible partner decides each one ' +
        'before the bill goes out.',
      actions: [
        {
          do: 'click',
          selector: `${column('ATTORNEY_REVIEW')} article.billing__card:has-text("guideline flag") .button--primary`,
        },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.prebill__facts', ms: 2000 },
        { do: 'highlight', selector: '.prebill__flags', ms: 3200 },
        { do: 'click', role: 'button', name: 'Close pre-bill' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'cap',
      chapter: 'A fee cap',
      narration:
        'Now review the Linden Row Properties card. This matter has a fee cap of twenty five thousand ' +
        'dollars, and it is close to it. The line at the top of the pre-bill shows the cap and how much ' +
        'of it is used, counting what was billed before and the time on this pre-bill. When a pre-bill ' +
        'would go over, Aegis shows the amount over. That is the moment to talk to the partner, before ' +
        'the client sees a bill above what was agreed.',
      actions: [
        { do: 'click', selector: 'article.billing__card:has-text("Linden Row") .button--primary' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.prebill__cap', ms: 3200 },
        { do: 'highlight', selector: '.prebill__totals', ms: 2000 },
      ],
    },
    {
      id: 'approve',
      chapter: 'Partner approval',
      narration:
        'The buttons under the totals move a pre-bill between states. You build it and send it to ' +
        'Attorney review. The responsible partner reads it there, makes their changes and approves it, ' +
        'and it moves to Ready to finalize. When the run is done, Finalize issues numbered invoices for ' +
        'every ready pre-bill at once. You only finalize when every partner has signed off, so today you ' +
        'leave the run open.',
      actions: [
        { do: 'highlight', selector: '.prebill__actions', ms: 3000 },
        { do: 'click', role: 'button', name: 'Close pre-bill' },
        { do: 'wait', ms: 1000 },
        { do: 'highlight', selector: column('READY'), ms: 2600 },
        { do: 'highlight', selector: '.billing__run-actions', ms: 2400 },
      ],
    },
    {
      id: 'invoices',
      chapter: 'An insurance invoice',
      narration:
        'Choose the Invoices tab. You can filter by status and dates, or search by invoice, client or ' +
        'matter. Search for Harborline and open one of its invoices from an earlier bill run. The ' +
        'detail shows the lines and the totals. Click View PDF to see what the client reads. Insurance ' +
        'clients also need a LEDES file, a standard format their billing systems read, so you can ' +
        'download it here as well.',
      actions: [
        { do: 'click', role: 'tab', name: 'Invoices' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.invoices__filters', ms: 2000 },
        { do: 'type', label: 'Search', text: 'Harborline' },
        { do: 'wait', ms: 2000 },
        { do: 'click', selector: S8_ROW },
        { do: 'wait', ms: 2200 },
        { do: 'highlight', selector: '.invoices__detail', ms: 2400 },
        { do: 'highlight', role: 'link', name: 'View PDF', ms: 2000 },
        { do: 'highlight', role: 'link', name: 'Download LEDES', ms: 2000 },
      ],
    },
    {
      id: 'ebilling',
      chapter: 'An e-billing rejection',
      narration:
        'Scroll down to E-billing. You submitted this invoice to the client’s e-billing portal, and the ' +
        'portal sent it back as Rejected. The reason is plain: Rate four hundred twenty five for ' +
        'timekeeper R H exceeds the guideline cap of three hundred ninety five. One of Ruth Hale’s lines ' +
        'was billed at her standard rate. Agree the correction with her, for example a credit for the ' +
        'difference, then click Submit again. Every attempt stays listed here.',
      actions: [
        { do: 'highlight', selector: 'section.ebilling', ms: 2400 },
        { do: 'highlight', selector: '.ebilling__reason', ms: 3600 },
        { do: 'highlight', selector: '.ebilling__list', ms: 2000 },
      ],
    },
    {
      id: 'receivables',
      chapter: 'Receivables',
      narration:
        'Choose the Receivables tab. Aging by client shows every open balance in five columns, from ' +
        'zero to thirty days up to over one hundred twenty, with totals at the bottom. Money that sits ' +
        'longer is harder to collect, so you work from the right. A red Disputed pill marks a client ' +
        'that has questioned an invoice. Click that client’s name to open its account.',
      actions: [
        { do: 'click', role: 'tab', name: 'Receivables' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.receivables__aging', ms: 3200 },
        { do: 'highlight', selector: '.receivables__totals', ms: 2000 },
        { do: 'highlight', selector: '.receivables__pill--disputed', ms: 2000 },
        // The only open dispute in the demo data, so this row is always the same client.
        { do: 'click', selector: 'tr.receivables__row:has(.receivables__pill--disputed) button.receivables__link' },
        { do: 'wait', ms: 1800 },
      ],
    },
    {
      id: 'account',
      chapter: 'A client account',
      narration:
        'The account lists the client’s open invoices, oldest first, with the total, the balance, the ' +
        'age bucket and the days overdue. When a client pays part of an invoice, the balance drops and ' +
        'the rest stays open, as on the client in the thirty one to sixty column. Each invoice keeps its ' +
        'payments, the reminders you sent and any dispute, so you know what was said before you call. ' +
        'Record payment posts a check or a transfer you received.',
      actions: [
        { do: 'highlight', selector: '#receivables-client-title', ms: 1600 },
        { do: 'highlight', selector: '.receivables__items', ms: 3400 },
        { do: 'highlight', selector: '.receivables__aging', ms: 2400 },
        { do: 'highlight', role: 'button', name: 'Record payment', ms: 2000 },
      ],
    },
    {
      id: 'payments',
      chapter: 'Online payments',
      narration:
        'Clients can also pay online. Open Settings and choose the Client portal tab. It lists the portal ' +
        'accounts, what clients looked at, and Online payments. When a client clicks Pay on an invoice in ' +
        'the portal, the payment appears here as Pending. Once the money arrives, you click Settle, and ' +
        'Aegis posts the payment to that invoice, so the balance in Receivables goes down with no typing.',
      actions: [
        { do: 'goto', hash: '#/settings' },
        { do: 'wait', ms: 1500 },
        { do: 'click', role: 'tab', name: 'Client portal' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '#portal-activity-title', ms: 2000 },
        { do: 'scroll', to: { text: 'Online payments' } },
        { do: 'highlight', selector: '#portal-payments-title', ms: 3000 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'reports',
      chapter: 'Reports',
      narration:
        'For the monthly numbers, open Reports and choose A slash R aging. Click Run, and the report ' +
        'lists every open invoice by client and age. Realization works the same way and shows how much ' +
        'of the standard value was billed and collected. When the managing partner wants the figures in ' +
        'a spreadsheet, click Export CSV.',
      actions: [
        { do: 'goto', hash: '#/reports' },
        { do: 'wait', ms: 1500 },
        { do: 'click', selector: '.reports__item-title:text-is("A/R aging")' },
        { do: 'wait', ms: 1500 },
        // "Run" as a role name would also match report buttons whose description mentions a run.
        { do: 'click', selector: 'button[type="submit"].button--primary:text-is("Run")' },
        { do: 'wait', ms: 2500 },
        { do: 'highlight', role: 'link', name: 'Export CSV', ms: 2400 },
        { do: 'highlight', selector: '.reports__item-title:text-is("Realization")', ms: 2000 },
      ],
    },
    {
      id: 'flow',
      chapter: 'How the money flows',
      narration:
        'That is the billing day. Here is the whole chain you look after. Lawyers release their time. It ' +
        'lands on a pre-bill, where you tidy it and the partner approves it. Finalizing turns it into an ' +
        'invoice, which goes to the client by email, or to an e-billing portal for insurers. The client ' +
        'pays, the payment shows in Receivables, and the Accounting sync tab passes the totals to the ' +
        'firm’s books. Nobody types the same number twice. Thank you for watching.',
      actions: [
        { do: 'click', role: 'tab', name: 'Accounting sync' },
        { do: 'wait', ms: 2500 },
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 2400 },
        { do: 'wait', ms: 1500 },
      ],
    },
  ],
};
