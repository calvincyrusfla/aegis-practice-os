// "Running the firm": the Managing Partner tutorial video (Eleanor Vance).
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only looks. It never approves, rejects, finalizes, resolves, voids or locks anything,
// and it never starts or ends a support session, so the other role videos start from the same data.
// Showcase items used (docs/demo-edition.md section 8): S1 Linden Row Properties fee cap, S5 the
// $12,000 disbursement requested by Lucia Ferreira, S6 Corvane Freight LLC, S10 the closing statement.

export default {
  id: 'managing-partner',
  title: 'Running the firm',
  role: 'Managing Partner',
  sign_in_as: 'Eleanor Vance',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'The morning view',
      narration:
        'Good morning. In this video you run the firm as Eleanor Vance, the managing partner. Every name ' +
        'you will see is fictional demo data. You start on the Dashboard, because it answers one question: ' +
        'what needs me today? Each tile shows one part of the firm, with a short line that explains it and ' +
        'a View link that takes you to the full screen. Nothing here is typed in by hand. Every number ' +
        'comes from the work your team has already recorded.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__asof', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__grid', ms: 3000 },
      ],
    },
    {
      id: 'money',
      chapter: 'Where the money stands',
      narration:
        'Start with the money tiles. A slash R by age shows what clients owe the firm, split by how long ' +
        'each invoice has been open. Ready to bill is hourly time that your team has released but nobody ' +
        'has invoiced yet, with the biggest timekeepers listed below. Realization tells you how much of ' +
        'the standard value of the work was billed, and how much of that was collected. Together they ' +
        'show whether work becomes invoices, and invoices become cash.',
      actions: [
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 2800 },
        { do: 'highlight', selector: '.dashboard__tile--unbilled', ms: 2800 },
        { do: 'highlight', selector: '.dashboard__tile--realization', ms: 2800 },
      ],
    },
    {
      id: 'attention',
      chapter: 'What needs a decision',
      narration:
        'The next tiles are things waiting for a person. Trust shows client money held for the firm and ' +
        'lists any retainer that has fallen below its minimum, with a link to requests waiting for ' +
        'approval. Bill run shows the open run and how many pre-bills sit in each stage. Deadlines lists ' +
        'what is overdue and what falls in the next seven days. Conflicts counts the prospects with a hit ' +
        'still to resolve. Portal activity shows what clients did lately in the client portal.',
      actions: [
        { do: 'highlight', selector: '.dashboard__tile--trust', ms: 2600 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 2600 },
        { do: 'highlight', selector: '.dashboard__tile--deadlines', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--conflicts', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--portal', ms: 2200 },
      ],
    },
    {
      id: 'billrun',
      chapter: 'The open bill run',
      narration:
        'Click View on the Bill run tile, or choose Billing. On the Bill runs tab, the older runs are ' +
        'closed, and one run is open. Open it. Each card is one matter, with its client, its reviewer and ' +
        'the total. The columns are the stages of review. Your associates, paralegals and clerks released ' +
        'this time from Time review, and the billing administrator opened the run. Now each responsible ' +
        'partner reviews their matters, and so can you.',
      actions: [
        { do: 'goto', hash: '#/billing' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.billing__runs', ms: 2400 },
        // Only one run is open in the demo; the closed runs have a different pill.
        { do: 'click', selector: '.billing__runs tr:has(.pill--gold) .billing__link' },
        { do: 'wait', ms: 2200 },
        { do: 'highlight', selector: '.billing__board', ms: 3000 },
      ],
    },
    {
      id: 'prebill',
      chapter: 'Review a pre-bill',
      narration:
        'Find the card for Linden Row Properties and click Review. The pre-bill opens beside the board. ' +
        'Below the warnings you see every line that will reach the invoice: the date, who did the work, ' +
        'the narrative, the hours and the rate. These are the entries people released, so you are reading ' +
        'their own words. The warning at the top matters most here. This matter has a fee cap, and the ' +
        'meter shows how much of it is already used, counting what was billed before.',
      actions: [
        { do: 'click', selector: '.billing__card:has-text("Linden Row") button:has-text("Review")' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.prebill__cap', ms: 3200 },
        { do: 'highlight', selector: '.prebill__lines', ms: 3000 },
      ],
    },
    {
      id: 'decide',
      chapter: 'Approve as the partner',
      narration:
        'This is your call as the responsible partner. You can write an entry down, with a reason, so the ' +
        'client pays less than the time shows. You can exclude a line, or edit its description so the ' +
        'client understands it. Then you move the pre-bill along with the state buttons, until it is ' +
        'Ready. We will not change anything in this video. When the pre-bill is Ready, the billing ' +
        'administrator finalizes it into an invoice, and the client sees that invoice in the portal.',
      actions: [
        { do: 'highlight', selector: '.prebill__actions', ms: 3400 },
        { do: 'highlight', selector: '.prebill__totals', ms: 2800 },
        { do: 'click', selector: '.prebill__close' },
        { do: 'wait', ms: 1200 },
      ],
    },
    {
      id: 'trust-approval',
      chapter: 'Trust: second approval',
      narration:
        'Now open Trust, and then the Approvals tab. One request is waiting: twelve thousand dollars to a ' +
        'beneficiary, paid from an estate matter. It was requested today by Lucia Ferreira, an associate. ' +
        'Money leaves trust only when a second person approves it. The note on the page says nobody ' +
        'approves their own request, so Lucia could never approve this herself. You can, because you did ' +
        'not ask for it. Approving posts it to the ledger, so we leave it waiting for now.',
      actions: [
        { do: 'goto', hash: '#/trust' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.trust__accounts', ms: 2600 },
        { do: 'click', role: 'tab', name: 'Approvals' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', text: 'Nobody approves their own request.', ms: 2400 },
        { do: 'highlight', selector: 'table[aria-label="Requests waiting for approval"]', ms: 3400 },
      ],
    },
    {
      id: 'closing-statement',
      chapter: 'The closing statement',
      narration:
        'Choose the Settlements tab. A personal injury case has settled, and the settlement money sits in ' +
        'trust. The closing statement shows the gross amount, the firm’s percentage fee, the costs, and a ' +
        'medical lien owed to a clinic. What remains is the client net, the amount the client takes home. ' +
        'Open the statement. It was sent to the client to sign, and no payout can name a line until they ' +
        'do. After that, the bookkeeper or a paralegal pays each line, and the second approval applies again.',
      actions: [
        { do: 'click', role: 'tab', name: 'Settlements' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.stl__table', ms: 2600 },
        // The demo creates exactly one closing statement; take the first row to be safe.
        { do: 'click', selector: '.stl__row >> nth=0' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.stl__facts', ms: 2800 },
        { do: 'highlight', selector: 'table[aria-label="Statement lines"]', ms: 3400 },
      ],
    },
    {
      id: 'intake',
      chapter: 'Intake and conflicts',
      narration:
        'Open Intake. Each card is a prospect, a possible new client, moving from first contact toward an ' +
        'engagement letter. Corvane Freight carries a small badge, which is an open conflict hit. Open it. ' +
        'In the conflict search, one of the adverse parties matches a current client of the firm. A paralegal ' +
        'ran the search at intake, but only a partner, of counsel or you can resolve a hit, because ' +
        'taking a case against a client is a decision for the partners. We only look today.',
      actions: [
        { do: 'goto', hash: '#/intake' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.intake__board', ms: 2400 },
        { do: 'click', selector: 'a.intake__card:has-text("Corvane")' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.intake__parties', ms: 2600 },
        { do: 'highlight', selector: '.intake__hits', ms: 3400 },
      ],
    },
    {
      id: 'realization',
      chapter: 'Reports: realization',
      narration:
        'Open Reports. The catalog on the left lists the standard reports. Choose Realization and click ' +
        'Run. It compares what your timekeepers’ work was worth at standard rates with what was billed ' +
        'and what was collected. A gap between worth and billed means write-downs, and a gap between ' +
        'billed and collected means slow payers. You can narrow the report by person, client or period, ' +
        'and export it, so the numbers you see here are the ones you can share.',
      actions: [
        { do: 'goto', hash: '#/reports' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.reports__catalog', ms: 2200 },
        { do: 'click', selector: '.reports__item-title:text-is("Realization")' },
        { do: 'wait', ms: 1200 },
        { do: 'click', selector: '.reports__form .button--primary' },
        { do: 'wait', ms: 2500 },
        { do: 'highlight', selector: '.reports__results', ms: 3200 },
      ],
    },
    {
      id: 'ar-aging',
      chapter: 'Reports: A/R aging',
      narration:
        'Now choose A slash R aging and click Run. It lists every client with an unpaid invoice, grouped by ' +
        'how old the invoice is. The oldest column is the one to watch, because money gets harder to ' +
        'collect with every month. This is the same data as the tile on your Dashboard, with the detail ' +
        'behind it. The billing administrator and the bookkeeper use it to decide who gets a reminder, ' +
        'and you use it to see whether that follow-up is working.',
      actions: [
        { do: 'click', selector: '.reports__item-title:text-is("A/R aging")' },
        { do: 'wait', ms: 1200 },
        { do: 'click', selector: '.reports__form .button--primary' },
        { do: 'wait', ms: 2500 },
        { do: 'highlight', selector: '.reports__results', ms: 3400 },
      ],
    },
    {
      id: 'support',
      chapter: 'Technician support access',
      narration:
        'Last, open Settings and choose Support access. Only you can see this tab, together with people ' +
        'who may read the audit log. Your technician normally sees settings only, never client data. If ' +
        'they need to look at a problem, they ask for a support session with a reason. You see the request ' +
        'under Waiting for your answer, and you approve or deny it. An approved session is read only, ' +
        'it has a time limit, and you can end it at any moment. Every screen the technician opens is ' +
        'recorded under Technician activity. There is nothing to approve today, so we only read.',
      actions: [
        { do: 'goto', hash: '#/settings/support' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.support__intro', ms: 3000 },
        { do: 'highlight', selector: '#support-sessions-title', ms: 2600 },
        { do: 'highlight', selector: '#support-activity-title', ms: 2600 },
      ],
    },
    {
      id: 'flow',
      chapter: 'How the firm fits together',
      narration:
        'That is the firm from the top. Time starts with your associates, paralegals and clerks, who ' +
        'release it. The responsible partners review it on the pre-bill, and the billing administrator ' +
        'turns it into an invoice. The client pays in the portal, and the bookkeeper records the payment. ' +
        'Trust money moves only with a second approval, and prospects become clients only after the ' +
        'conflicts are settled. You watch all of it from one Dashboard. Thank you for watching.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__grid', ms: 3500 },
        { do: 'wait', ms: 1500 },
      ],
    },
  ],
};
