// "Keeping the books": the Bookkeeper tutorial video (Victor Lund).
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only looks. It never approves, rejects, clears, reverses, reconciles, signs off,
// locks or posts anything, so the other role videos start from the same data. The approval and the
// payment are explained, not done: S5 must stay pending for the partner videos, and Billing >
// Receivables is not open to the Bookkeeper role (the Billing section needs review_prebills), so the
// payment form is left to the billing administrator's video.
// Showcase items used (docs/demo-edition.md section 8): S2/S3 the retainer with a $1,850.00 cleared
// balance and an uncleared $7,500.00 check, S5 the $12,000 disbursement requested by Lucia Ferreira.
// Section 7.2: last month (M1) is reconciled and signed off; this month (M0) is still in progress.

export default {
  id: 'bookkeeper',
  title: 'Keeping the books',
  role: 'Bookkeeper',
  sign_in_as: 'Victor Lund',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'The morning view',
      narration:
        'Good morning. In this video you keep the books as Victor Lund, the bookkeeper of a small ' +
        'litigation firm. Every name you will see is fictional demo data. You do not record time. Your ' +
        'work starts where other people’s work ends: with the money that comes in, the money held for ' +
        'clients, and the books that have to agree. The Dashboard shows it first. The A slash R by age ' +
        'tile shows what clients owe the firm, and how long each invoice has been open.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__grid', ms: 2600 },
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 3200 },
      ],
    },
    {
      id: 'trust-tile',
      chapter: 'Client money at a glance',
      narration:
        'Next to it, the Trust tile shows how much client money the firm holds, and in which bank ' +
        'account. Trust money belongs to the client, not to the firm, until it is earned and moved. ' +
        'Below the accounts you see the low retainers: matters whose cleared balance has fallen under ' +
        'the minimum the client agreed to keep. The responsible partner asks those clients to top it up. ' +
        'The last line links to requests waiting for approval.',
      actions: [
        { do: 'highlight', selector: '.dashboard__tile--trust', ms: 3000 },
        { do: 'highlight', selector: '.dashboard__tile--trust .dashboard__subhead', ms: 2400 },
        // The list right after the "Low retainers" subhead (the demo always has three, S2).
        {
          do: 'highlight',
          selector: '.dashboard__tile--trust .dashboard__subhead + .dashboard__list',
          ms: 2600,
        },
      ],
    },
    {
      id: 'balances',
      chapter: 'Trust balances',
      narration:
        'Open Trust. The Balances tab starts with one card per trust account, and each card shows four ' +
        'numbers. Balance is everything posted. Cleared is the part the bank has actually collected. ' +
        'Pending is money that a request has already set aside. Available is what can still be used. ' +
        'Below the cards, the table shows the same four numbers for every matter that holds trust ' +
        'money, and the total at the bottom matches the accounts.',
      actions: [
        { do: 'goto', hash: '#/trust' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.trust__accounts', ms: 3200 },
        { do: 'highlight', selector: 'table[aria-label="Trust balances by matter"]', ms: 3200 },
      ],
    },
    {
      id: 'ledger',
      chapter: 'Cleared and uncleared',
      narration:
        'Click the matter marked Below minimum with a cleared balance of one thousand eight hundred and ' +
        'fifty dollars. Its ledger opens below. The client paid a new retainer by check yesterday, so the ' +
        'balance already includes it, but the check is marked Uncleared, with the day the bank expects ' +
        'to clear it. Until then, nobody can spend that money, because spending it early would use ' +
        'another client’s funds. When the bank confirms, you click Mark cleared.',
      actions: [
        // S2/S3: the only below-minimum matter whose cleared balance is $1,850.00.
        { do: 'click', selector: 'tr.trust__row:has(.pill--critical):has-text("1,850.00")' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.trust__stats', ms: 3000 },
        { do: 'highlight', selector: '.trust__ledger .pill--gold', ms: 3200 },
      ],
    },
    {
      id: 'approvals',
      chapter: 'Trust: second approval',
      narration:
        'Now choose the Approvals tab. One request is waiting: twelve thousand dollars to a beneficiary ' +
        'of an estate matter. Lucia Ferreira, an associate, asked for it today. Money leaves trust only ' +
        'after a second person approves it, and the note says nobody approves their own request. As the ' +
        'bookkeeper you may approve it, and so may the partners. Click Approve. The dialog repeats the ' +
        'amount, the payee and the matter, and warns that approving posts to the ledger.',
      actions: [
        { do: 'click', role: 'tab', name: 'Approvals' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', text: 'Nobody approves their own request.', ms: 2400 },
        { do: 'highlight', selector: 'table[aria-label="Requests waiting for approval"]', ms: 3000 },
        // S5 is the $12,000.00 request; Victor did not ask for it, so the Approve button shows.
        {
          do: 'click',
          selector: 'table[aria-label="Requests waiting for approval"] tr:has-text("12,000") .button--primary',
        },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: 'dialog.dialog', ms: 3000 },
      ],
    },
    {
      id: 'decide',
      chapter: 'Check before you approve',
      narration:
        'Before you confirm, check the request against the ledger: the matter holds enough cleared ' +
        'money, and the payee and purpose make sense. In this video we click Cancel, so the request ' +
        'stays waiting for the partners. When you do approve, the payment posts at once, the matter ' +
        'balance drops, and the request leaves this list for everyone.',
      actions: [
        { do: 'highlight', selector: 'dialog.dialog .dialog__body', ms: 3000 },
        // Cancel, not Approve: the partner videos need S5 to stay pending.
        { do: 'click', selector: 'dialog.dialog .dialog__actions .button:not(.button--primary)' },
        { do: 'wait', ms: 1500 },
        { do: 'press', key: 'Escape' },
      ],
    },
    {
      id: 'reconciliation',
      chapter: 'Three-way reconciliation',
      narration:
        'Choose the Reconciliation tab. Every month you prove that three numbers agree: the bank ' +
        'statement, the trust journal, and the total of all client ledgers. That is called a three-way ' +
        'reconciliation. The grid lists each trust account with its months, newest first. This month is ' +
        'still in progress. Last month is already reconciled and signed off. Click it to open its detail.',
      actions: [
        { do: 'click', role: 'tab', name: 'Reconciliation' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.recon__grid', ms: 3000 },
        // Months are newest first, so the first reconciled month is last month (M1).
        { do: 'click', selector: '.recon__month:has(.recon__pill--reconciled)' },
        { do: 'wait', ms: 2200 },
      ],
    },
    {
      id: 'in-transit',
      chapter: 'Items in transit',
      narration:
        'The detail shows the three balances side by side, and the Difference. A difference of zero ' +
        'means the books agree to the cent. The bank figure is adjusted first. Deposits in transit are ' +
        'money you recorded that the bank had not shown yet on the statement date. Checks in transit ' +
        'are checks the firm wrote that the payee had not cashed. Both tables list every item, so the ' +
        'gap between bank and books is explained line by line.',
      actions: [
        { do: 'highlight', selector: '.recon__balances', ms: 3400 },
        { do: 'highlight', selector: '.recon__detail h4:has-text("Deposits in transit")', ms: 2600 },
        { do: 'highlight', selector: '.recon__detail h4:has-text("Checks in transit")', ms: 2600 },
      ],
    },
    {
      id: 'lock',
      chapter: 'Why the month waits',
      narration:
        'Further down you find the client ledgers by matter and the bank statement lines, each marked ' +
        'matched or unmatched. Why does this matter? A month can be locked only after it reconciles. ' +
        'Locking closes the period so nobody can post into it any more, and that is the managing ' +
        'partner’s step, not yours. If the difference is not zero, you find the cause first, and only ' +
        'then is the month safe to close. We leave it as it is.',
      actions: [
        { do: 'scroll', to: { text: 'Client ledgers by matter' } },
        { do: 'wait', ms: 2000 },
        { do: 'scroll', to: { text: 'Bank statement lines' } },
        { do: 'wait', ms: 2400 },
        { do: 'scroll', to: 'top' },
        { do: 'highlight', selector: '.recon__balances', ms: 2400 },
      ],
    },
    {
      id: 'payments',
      chapter: 'Where payments come from',
      narration:
        'Back on the Dashboard, look again at the A slash R tile. Client payments reach the firm in two ' +
        'ways. A client can pay an invoice in the client portal, and the Portal activity tile shows what ' +
        'clients did there. A check or a wire is recorded by the billing administrator on the ' +
        'Receivables screen and applied to the oldest invoices first; their video shows that form. ' +
        'Either way, an invoice payment lands in operating, and this tile shrinks the next time you look.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 3000 },
        { do: 'highlight', selector: '.dashboard__tile--portal', ms: 3000 },
      ],
    },
    {
      id: 'accounting',
      chapter: 'Accounting sync',
      narration:
        'Now open Reports and choose the Accounting sync tab. The firm keeps its general ledger in an ' +
        'accounting system, QuickBooks Online or Xero, and you pick the one at the top. In the demo ' +
        'edition the sync is simulated, and the note says so: nothing leaves this computer. On the ' +
        'left, the months are listed newest first, each with whether it was posted. Click last month.',
      actions: [
        { do: 'goto', hash: '#/reports' },
        { do: 'wait', ms: 1800 },
        { do: 'click', role: 'tab', name: 'Accounting sync' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.acct__switch', ms: 2400 },
        { do: 'highlight', selector: '.acct__note', ms: 2400 },
        { do: 'highlight', selector: '.acct__months', ms: 2400 },
        // The list runs from last month backwards; the first button is last month.
        { do: 'click', selector: '.acct__month' },
        { do: 'wait', ms: 2200 },
      ],
    },
    {
      id: 'journal',
      chapter: 'The journal',
      narration:
        'This is the summary journal Aegis would post for that month: fees billed, payments received ' +
        'and trust money moved, by account code, with debits on one side and credits on the other. The ' +
        'line below tells you whether they balance. Aegis sends one summary per month instead of every ' +
        'single invoice, so your accounting system stays clean. We do not post today; the button waits ' +
        'until you are ready.',
      actions: [
        { do: 'highlight', selector: '.acct__detail', ms: 3600 },
        { do: 'highlight', selector: '.acct__check', ms: 2600 },
        { do: 'highlight', selector: '.acct__actions', ms: 2000 },
      ],
    },
    {
      id: 'flow',
      chapter: 'How the money flows',
      narration:
        'That is the bookkeeping day. Here is how the money flows. A client’s retainer goes into trust ' +
        'and stays the client’s money until it clears, and it is paid out only with a second approval. ' +
        'Time released by associates, paralegals and clerks becomes an invoice once a partner approves ' +
        'the pre-bill. The client pays it into operating, through the portal or by check. Each month ' +
        'you reconcile trust three ways, and the journal carries the totals into the books. Thank you ' +
        'for watching.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__grid', ms: 3500 },
        { do: 'wait', ms: 1500 },
      ],
    },
  ],
};
