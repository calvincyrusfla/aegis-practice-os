// "A partner's day": the Partner tutorial video (Thomas Whitcombe, responsible attorney on the
// commercial and employment matters). Contract and style: tools/videos/scripts/README.md.
// Data: demo reset, seed 2026, anchor A = today (docs/demo-edition.md sections 7 and 8).
// What it changes: Thomas's own suggestions and drafts (accepted, released), one write-down and the
// Ready state on one of his own pre-bills in the open bill run. It never finalizes a run, never
// verifies, edits or completes a deadline (the verify form is opened and cancelled) and never
// resolves the S6 conflict hit (the resolve dialog is opened and cancelled).

// The open bill run's board column for pre-bills waiting for the responsible attorney.
const REVIEW_COLUMN = 'section[aria-labelledby="billing-col-ATTORNEY_REVIEW"]';

export default {
  id: 'partner',
  title: "A partner's day",
  role: 'Partner',
  sign_in_as: 'Thomas Whitcombe',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Start of the day',
      narration:
        'Good morning. In this video you spend a working day as Thomas Whitcombe, a partner at a small ' +
        'litigation firm who runs the commercial and employment matters. Every name you will see is ' +
        'fictional demo data. Your Dashboard opens with the firm’s money: what clients owe, what is ready ' +
        'to bill and how much of it is collected. The Bill run tile shows the pre-bills waiting for ' +
        'review, and the Conflicts tile lists new clients whose conflict check is still open.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--ar_aging', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--unbilled', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--conflicts', ms: 2400 },
      ],
    },
    {
      id: 'my-time',
      chapter: 'Your own time',
      narration:
        'Start with your own time, because a partner’s hours are billed like everyone else’s. Open Time ' +
        'review. Aegis has turned two calendar events and a filed email into three suggestions, each with ' +
        'the measured minutes, a narrative and the billing codes. Check the first one and press A to ' +
        'accept it. It becomes a draft that only you can see.',
      actions: [
        { do: 'goto', hash: '#/review' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.review__list', ms: 3000 },
        { do: 'press', key: 'a' },
        { do: 'wait', ms: 2000 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 2400 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'release',
      chapter: 'Release the day',
      narration:
        'When your drafts look right, click Release day, or press Control plus Enter. Released time is ' +
        'ready for billing. It lands on the matter’s pre-bill, next to the time your associates and ' +
        'paralegals released, and that pre-bill comes back to you for review. If a blocking guideline ' +
        'flag remains, Aegis asks for a reason first or keeps those entries as drafts.',
      actions: [
        { do: 'highlight', role: 'button', name: 'Release day', ms: 2200 },
        { do: 'press', key: 'Control+Enter' },
        { do: 'wait', ms: 3000 },
        // Closes "Some entries are blocked" if a draft has a blocking flag (they stay drafts).
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.review__bar', ms: 2600 },
      ],
    },
    {
      id: 'bill-run',
      chapter: 'The bill run',
      narration:
        'Now open Billing. The billing team opened the bill run for last month and built a pre-bill for ' +
        'every matter with released time. Open the run marked Open. The board has a column for each ' +
        'step. Attorney review is yours: each card names the matter, the client, the total and its ' +
        'reviewer, the responsible attorney.',
      actions: [
        { do: 'goto', hash: '#/billing' },
        { do: 'wait', ms: 1800 },
        // Run names depend on the render date; only the open run carries the gold Open pill.
        { do: 'click', selector: '.billing__runs tr:has(.pill--gold) .billing__link' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: REVIEW_COLUMN, ms: 3200 },
        { do: 'highlight', selector: `${REVIEW_COLUMN} .billing__card:has-text("Thomas Whitcombe")`, ms: 2400 },
      ],
    },
    {
      id: 'flags',
      chapter: 'Guideline flags',
      narration:
        'Look at the red note on a card, such as guideline flags. Aegis checks every line against the ' +
        'client’s billing guidelines: no block billing, task codes where the client wants them, no ' +
        'internal conferences between firm staff. In the pre-bill, a flagged line shows the rule and a ' +
        'suggestion under the entry. A blocking flag has to be fixed, written down or excluded before ' +
        'that line can be billed.',
      actions: [
        // The S4 Harborline pre-bill always carries flags; flag chips are the only ones with this text.
        { do: 'highlight', selector: '.billing__chip:has-text("guideline flag")', ms: 3200 },
        { do: 'wait', ms: 2500 },
      ],
    },
    {
      id: 'prebill',
      chapter: 'Review your pre-bill',
      narration:
        'Find a card in Attorney review with your name on it and click Review. The pre-bill opens beside ' +
        'the board. At the top you see the client, you as the reviewer, and the state. Below are the ' +
        'totals for fees, expenses and write-downs, and then every line: the date, the timekeeper, the ' +
        'hours, the rate and the amount, exactly as they will read on the invoice.',
      actions: [
        // Reviewer is the responsible attorney, so Thomas's cards carry his name; Review is the card's primary button.
        {
          do: 'click',
          selector: `${REVIEW_COLUMN} .billing__card:has-text("Thomas Whitcombe") .button--primary`,
        },
        { do: 'wait', ms: 2200 },
        { do: 'highlight', selector: '.prebill__facts', ms: 2400 },
        { do: 'highlight', selector: '.prebill__totals', ms: 2400 },
        { do: 'highlight', selector: '.prebill__lines', ms: 3000 },
      ],
    },
    {
      id: 'writedown',
      chapter: 'Write down with a reason',
      narration:
        'Some time should not reach the client at full value. Perhaps research took longer than it ' +
        'should have. Click Write down on the line. Enter the amount, here ten dollars, choose a reason, ' +
        'here Courtesy discount, and add a short note. Click Save write-down. The line now shows the ' +
        'amount taken off, the reason and the net, and the totals update. Every write-down keeps its ' +
        'reason, so the firm can see later why fees were reduced.',
      actions: [
        // "Change write-down" has a hyphen, so this matches only the plain Write down buttons.
        { do: 'click', selector: '.prebill__line-actions button:has-text("Write down")' },
        { do: 'wait', ms: 900 },
        { do: 'type', label: 'Amount (up to', text: '10.00' },
        // Tab moves to the Reason select; the first option after the placeholder is Courtesy discount.
        { do: 'press', key: 'Tab' },
        { do: 'press', key: 'ArrowDown' },
        { do: 'wait', ms: 600 },
        { do: 'type', label: 'Note (optional', text: 'Research took longer than planned' },
        { do: 'click', role: 'button', name: 'Save write-down' },
        { do: 'wait', ms: 2200 },
        { do: 'highlight', selector: '.prebill__writedown', ms: 2600 },
        { do: 'highlight', selector: '.prebill__totals', ms: 2400 },
      ],
    },
    {
      id: 'approve',
      chapter: 'Approve for billing',
      narration:
        'When the pre-bill reads the way you want the client to see it, click Ready. The state changes, ' +
        'and the card moves to the Ready to finalize column. That is your approval. The billing team ' +
        'finalizes the ready pre-bills into invoices and sends them. If something is not right yet, ' +
        'click Hold instead, and the pre-bill waits until you come back to it.',
      actions: [
        // In Attorney review the panel's only primary state button is Ready.
        { do: 'highlight', selector: '.prebill__actions', ms: 1800 },
        { do: 'click', selector: '.prebill__actions .button--primary' },
        { do: 'wait', ms: 2200 },
        { do: 'highlight', selector: '.prebill__facts', ms: 2200 },
        { do: 'highlight', selector: 'section[aria-labelledby="billing-col-READY"]', ms: 2800 },
        { do: 'click', role: 'button', name: 'Close pre-bill' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'matter',
      chapter: 'The matter at a glance',
      narration:
        'Now open Matters and tick Mine. It lists the matters where you are the responsible attorney. ' +
        'Open one. The Overview starts with the money: billed to date, collected to date, anything written ' +
        'off, unbilled time on an hourly matter, what the client still owes and how much of it is ' +
        'overdue, and the money held in trust with its minimum. One look tells you whether the client is ' +
        'keeping up.',
      actions: [
        { do: 'goto', hash: '#/matters' },
        { do: 'wait', ms: 1500 },
        // Mine means responsible attorney only, which is exactly Thomas's matters.
        { do: 'click', role: 'checkbox', name: 'Mine' },
        { do: 'wait', ms: 1800 },
        { do: 'click', selector: '.matters__table a.matters__mono' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.matters__facts', ms: 2000 },
        { do: 'highlight', selector: '.matters__tiles', ms: 4200 },
      ],
    },
    {
      id: 'deadline',
      chapter: 'A deadline to check',
      narration:
        'Next, the Calendar. Choose the Deadlines tab and tick Unverified only. Expert witness disclosure ' +
        'due is on one of your employment matters, and Priya Raman is assigned to it. Click it. The panel ' +
        'shows the matter, the due date, who it is assigned to and where the date comes from. This one ' +
        'was entered by hand, and the Verification line says it is not verified yet.',
      actions: [
        { do: 'goto', hash: '#/calendar/month' },
        { do: 'wait', ms: 1200 },
        { do: 'click', role: 'tab', name: 'Deadlines' },
        { do: 'wait', ms: 1500 },
        { do: 'click', role: 'checkbox', name: 'Unverified only' },
        { do: 'wait', ms: 1500 },
        { do: 'click', text: 'Expert witness disclosure due' },
        { do: 'wait', ms: 1500 },
        // A manual deadline has no rule section; the facts list holds Source and Verification.
        { do: 'highlight', selector: '.dl-panel__facts', ms: 3400 },
      ],
    },
    {
      id: 'verify',
      chapter: 'A second pair of eyes',
      narration:
        'A date that decides a case should never rest on one person. Someone on the team entered this ' +
        'deadline, so you check it as the second person. Click Verify. The form asks for the date you ' +
        'calculated yourself, from the trigger and the rule, not a copy of the one on screen. If your ' +
        'date differs, you add a note and the deadline is marked disputed. Cancel for now, until you ' +
        'have the case papers in front of you.',
      actions: [
        // Verify is the panel's primary button (shown because Thomas did not calculate this date).
        { do: 'click', selector: '.dl-panel__buttons .button--primary' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: 'dialog.dl-dialog', ms: 4000 },
        { do: 'wait', ms: 2500 },
        // The dialog's Cancel; a role/name target would also match "Cancel deadline" in the panel.
        { do: 'click', selector: 'dialog.dl-dialog .dialog__actions .button:not(.button--primary)' },
        { do: 'wait', ms: 800 },
        { do: 'click', role: 'button', name: 'Close the details' },
        { do: 'wait', ms: 800 },
      ],
    },
    {
      id: 'intake',
      chapter: 'A conflict hit',
      narration:
        'New work comes in through Intake. Open it. The card for Corvane Freight, a possible new client, ' +
        'shows a number: its open conflict hits. Open the card. Under Conflict search, the hit names ' +
        'Pellmont Builders, a current client of the firm, on the other side of this new matter. The team ' +
        'runs the search; deciding what a hit means is a partner’s job.',
      actions: [
        { do: 'goto', hash: '#/intake' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.intake__card:has-text("Corvane Freight")', ms: 2400 },
        { do: 'click', selector: '.intake__card:has-text("Corvane Freight")' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.intake__hit:has-text("Pellmont")', ms: 3200 },
      ],
    },
    {
      id: 'resolve',
      chapter: 'Clear or waive',
      narration:
        'Click Resolve on the Pellmont Builders hit. There are two ways to resolve a hit. Clear means it ' +
        'is not the same person or company, only a similar name, and you write down why. Waive means it ' +
        'is the same party and both clients have given informed written consent; you record who ' +
        'consented and when. A current client on the other side can only be waived. Until that consent ' +
        'arrives, cancel and leave the hit open, so everyone can see it still needs an answer.',
      actions: [
        // Scoped to the Pellmont hit; this only opens the dialog, which is cancelled below.
        { do: 'click', selector: '.intake__hit:has-text("Pellmont") button:has-text("Resolve")' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: 'dialog.intake__dialog', ms: 4500 },
        { do: 'wait', ms: 3500 },
        { do: 'click', selector: 'dialog.intake__dialog .dialog__actions .button:not(.button--primary)' },
        { do: 'wait', ms: 1000 },
        { do: 'highlight', selector: '.intake__hit:has-text("Pellmont")', ms: 2200 },
      ],
    },
    {
      id: 'flow',
      chapter: 'Where your review goes',
      narration:
        'That is a partner’s day. Here is where your part sits. Your associates and paralegals record ' +
        'and release their time. It reaches you on the pre-bill, where you write down what the client ' +
        'should not pay, check the guideline flags and mark it ready. The billing team turns your approval ' +
        'into an invoice, the client sees it in the client portal and pays it there, and the payment shows ' +
        'on the matter page. Your verified deadlines and conflict decisions go back to the team the same ' +
        'way. Your review is the bridge between the team’s time and the client’s invoice. Thank you for ' +
        'watching.',
      actions: [
        { do: 'open', url: '/#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 3000 },
        { do: 'wait', ms: 1500 },
      ],
    },
  ],
};
