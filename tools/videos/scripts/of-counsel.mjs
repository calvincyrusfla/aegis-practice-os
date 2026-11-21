// "Of counsel at the firm": the tutorial video for Gerald Ashby (Of Counsel).
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only changes Gerald's own time (his timer, his suggestions, his drafts). It never
// resolves a conflict hit, opens a matter, verifies or edits a deadline or moves a pre-bill, so the
// other role videos start from the same data.
//
// Pre-bills: without run_bill_runs, Gerald sees only the pre-bills where he is the reviewer
// (aegis/billing/runs.py _visible_prebills), and the demo makes the responsible attorney the
// reviewer. The bill run scenes therefore never click a card; they show the board and the hint line,
// which exist whether his columns hold cards or read None.

export default {
  id: 'of-counsel',
  title: 'Of counsel at the firm',
  role: 'Of Counsel',
  sign_in_as: 'Gerald Ashby',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Start of the day',
      narration:
        'Welcome. In this video you work as Gerald Ashby, of counsel at a small litigation firm. Every ' +
        'name you will see is fictional demo data. Your day starts on the Dashboard. The My day tile ' +
        'shows your own draft time and suggestions. The Bill run tile shows where this month’s billing ' +
        'stands, the Conflicts tile counts conflict hits still waiting for a decision, and the Deadlines ' +
        'tile lists what is overdue and what falls in the next seven days.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 2200 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 2200 },
        { do: 'highlight', selector: '.dashboard__tile--conflicts', ms: 2200 },
        { do: 'highlight', selector: '.dashboard__tile--deadlines', ms: 2200 },
      ],
    },
    {
      id: 'matters',
      chapter: 'The matters you are on',
      narration:
        'Open Matters. As of counsel you can see every matter in the firm, not only your own. Tick Mine, ' +
        'and the list keeps only the matters where you are the responsible attorney: here, the firm’s ' +
        'pro bono work. The employment matters you advise on stay in the full list, because Thomas ' +
        'Whitcombe is responsible for them. Open one of your matters and choose the Time tab. It lists ' +
        'every entry on the matter, with the timekeeper, the minutes and the status, so the whole team ' +
        'sees the same picture.',
      actions: [
        { do: 'goto', hash: '#/matters' },
        { do: 'wait', ms: 1500 },
        // "Mine" as a label would also match other text on the page; the checkbox has its own id.
        { do: 'click', selector: '#matters-mine' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.matters__results', ms: 2600 },
        { do: 'click', selector: '.matters__results a.matters__mono' },
        { do: 'wait', ms: 1800 },
        { do: 'click', role: 'tab', name: 'Time' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.matters__panel', ms: 3000 },
      ],
    },
    {
      id: 'timer',
      chapter: 'Start a timer',
      narration:
        'When you start work, time it. Click Start timer in the top bar. A small panel opens. Search for ' +
        'the matter and pick it from the list, where your own matters come first, then add a short ' +
        'narrative. Click Start timer, and the pill in the top bar starts counting. If a call interrupts ' +
        'you, open the pill and press Pause. The time waits for you, and nothing is lost.',
      actions: [
        { do: 'goto', hash: '#/my-day' },
        { do: 'wait', ms: 1500 },
        // The idle pill only opens the timer popover; the popover has its own Start timer button.
        { do: 'click', selector: '.timer-pill--idle' },
        { do: 'wait', ms: 600 },
        // Every demo matter number starts with its year, so "20" lists Gerald's own matters first.
        // The popover's Matter search box is targeted directly (a label lookup for "Matter" is ambiguous).
        { do: 'click', selector: '#timer-popover .matter-picker__input' },
        { do: 'press', key: '2' },
        { do: 'press', key: '0' },
        { do: 'wait', ms: 1200 },
        { do: 'press', key: 'Enter' },
        { do: 'type', label: 'Narrative', text: 'Review draft settlement agreement and advise team' },
        { do: 'click', selector: '#timer-popover .button--primary' },
        { do: 'wait', ms: 3000 },
        { do: 'highlight', selector: '.timer-pill', ms: 1800 },
        { do: 'click', selector: '.timer-pill--running' },
        { do: 'wait', ms: 600 },
        { do: 'click', role: 'button', name: 'Pause' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: '.timer-pill--paused', ms: 1800 },
      ],
    },
    {
      id: 'review',
      chapter: 'Time review',
      narration:
        'Now open Time review. You do not have to rebuild your day from memory. Aegis has already turned ' +
        'your activity into suggestions: two from calendar events, such as a meeting or a call, and one ' +
        'from an email that was filed to a matter. Each card shows where it came from, the measured ' +
        'minutes, a suggested narrative and the billing codes. The tiles at the top show what you have ' +
        'released, your target, what is suggested and any guideline flags.',
      actions: [
        { do: 'goto', hash: '#/review' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.review__list', ms: 3000 },
        { do: 'highlight', selector: '.review__bar', ms: 2800 },
      ],
    },
    {
      id: 'keys',
      chapter: 'Work with the keyboard',
      narration:
        'Time review is built for the keyboard, and the hint line spells it out. J and K move between ' +
        'suggestions. A accepts, E edits, D dismisses, and Control plus Enter releases the day. Move ' +
        'down with J, back up with K, and press A to accept the first suggestion. It leaves the list and ' +
        'becomes a draft entry under Drafts today. A draft is still only yours; nobody bills it yet.',
      actions: [
        { do: 'highlight', selector: '.review__hint', ms: 3200 },
        { do: 'press', key: 'j' },
        { do: 'wait', ms: 900 },
        { do: 'press', key: 'k' },
        { do: 'wait', ms: 900 },
        { do: 'press', key: 'a' },
        { do: 'wait', ms: 2000 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 2400 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'release',
      chapter: 'Release your time',
      narration:
        'When your drafts look right, press Control plus Enter, or click Release day. Released time ' +
        'leaves your drafts and is ready for billing. Next, the responsible attorney sees it on the ' +
        'matter’s pre-bill: Thomas Whitcombe for the employment matters, or you yourself on a matter ' +
        'you are responsible for. Draft time never reaches a pre-bill. If a blocking guideline flag ' +
        'remains, Aegis asks you for a reason first, or lets you leave those entries as drafts.',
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
      id: 'prebills',
      chapter: 'Pre-bills you review',
      narration:
        'Open Billing. The Bill runs tab lists the firm’s monthly runs, newest first. Open the top one, ' +
        'last month’s run, which is still open. The board sorts pre-bills into columns: Pre-bills built, ' +
        'Attorney review, Ready to finalize and Held. You do not see the whole firm’s pre-bills here. A ' +
        'pre-bill appears for you only when you are its reviewing attorney, which in this firm is the ' +
        'responsible attorney on the matter. A column with nothing for you simply reads None.',
      actions: [
        { do: 'goto', hash: '#/billing' },
        { do: 'wait', ms: 1500 },
        { do: 'click', role: 'tab', name: 'Bill runs' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.billing__runs', ms: 2400 },
        // Runs are listed by cut-off, newest first, so the first row is last month's open run;
        // its name changes with the render date, so the row's link is targeted by position.
        { do: 'click', selector: '.billing__runs tbody tr:first-child .billing__link' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.billing__run-head', ms: 2200 },
        { do: 'highlight', selector: '.billing__board', ms: 3200 },
      ],
    },
    {
      id: 'prebill-review',
      chapter: 'Reviewing a pre-bill',
      narration:
        'When a pre-bill is waiting for you, click Review on its card, or press Enter on it, as the hint ' +
        'line below the board says. The pre-bill opens beside the board with every line. You can write a ' +
        'line down with a reason, exclude it, or edit its description so the client understands it. ' +
        'Then move the card to Ready to finalize. Finalizing the run is not your step: the billing ' +
        'administrator turns the ready pre-bills into invoices.',
      actions: [
        { do: 'highlight', selector: '.billing__hint', ms: 3200 },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: '.billing__board', ms: 2800 },
      ],
    },
    {
      id: 'intake',
      chapter: 'New clients and conflicts',
      narration:
        'New work starts in Intake. Before the firm takes on a client, someone has to check that it does ' +
        'not conflict with a current client, and as of counsel you may make that call. The board groups ' +
        'prospects by where they are in intake. A number on a card counts its open conflict hits. ' +
        'Corvane Freight has one, so open it.',
      actions: [
        { do: 'goto', hash: '#/intake' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.intake__board', ms: 2600 },
        { do: 'highlight', selector: 'a.intake__card:has-text("Corvane Freight")', ms: 2000 },
        { do: 'click', selector: 'a.intake__card:has-text("Corvane Freight")' },
        { do: 'wait', ms: 1800 },
      ],
    },
    {
      id: 'conflict',
      chapter: 'A conflict hit',
      narration:
        'Corvane Freight lists Pellmont Builders as the adverse party, and Pellmont is a current client ' +
        'of the firm. The Conflict search card shows the hit, the matter it matched and how close the ' +
        'names are. It stays open until someone with the right to decide clears it, or waives it with ' +
        'the client’s recorded consent. You would click Resolve and give your reason. The decision and ' +
        'your name are kept with the hit, so the partners can see later who decided and why.',
      actions: [
        { do: 'highlight', selector: '.intake__parties', ms: 2600 },
        { do: 'highlight', selector: '.intake__hits', ms: 3400 },
        { do: 'wait', ms: 1500 },
      ],
    },
    {
      id: 'engagement',
      chapter: 'Opening the matter',
      narration:
        'Go back to all prospects and open Iris Calloway. Her intake is further along: the engagement ' +
        'letter went out for her signature. The Engagement card shows that it is sent and not signed yet. ' +
        'Once she signs, an Open the matter button appears here, and you may click it yourself. The new ' +
        'matter then shows up in Matters for the whole team, ready for time and deadlines.',
      actions: [
        { do: 'goto', hash: '#/intake' },
        { do: 'wait', ms: 1500 },
        { do: 'click', selector: 'a.intake__card:has-text("Iris Calloway")' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: 'section[aria-labelledby="intake-engagement"]', ms: 3400 },
      ],
    },
    {
      id: 'deadlines',
      chapter: 'Calendar and deadlines',
      narration:
        'Open the Calendar and choose the Deadlines tab. You see the deadlines on every matter you can ' +
        'see. Tick Unverified only to find the dates nobody has checked yet. Expert witness disclosure ' +
        'due is on an employment matter, assigned to Priya Raman. Click it, and the deadline panel opens ' +
        'with the matter, the due date and who it is assigned to.',
      actions: [
        { do: 'goto', hash: '#/calendar/month' },
        { do: 'wait', ms: 1200 },
        { do: 'click', role: 'tab', name: 'Deadlines' },
        { do: 'wait', ms: 1500 },
        // Only a filter (nothing is saved); the checkbox is targeted by its id in calendar.js.
        { do: 'click', selector: '#calendar-filter-unverified' },
        { do: 'wait', ms: 1500 },
        { do: 'click', text: 'Expert witness disclosure due' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dl-panel__facts', ms: 2600 },
      ],
    },
    {
      id: 'verify',
      chapter: 'A second pair of eyes',
      narration:
        'A deadline is not trusted until a second person checks it, and the person who calculated a date ' +
        'can never verify it. You did not calculate this one, so the Verify button is yours to use once ' +
        'you have checked the date against the source. Your name and the time are then kept in the ' +
        'Verifications list. For now, close the panel and leave it for the team.',
      actions: [
        { do: 'highlight', selector: '.dl-panel__actions', ms: 2600 },
        { do: 'scroll', to: { text: 'Verifications' } },
        { do: 'highlight', selector: '.dl-panel__history', ms: 2600 },
        { do: 'wait', ms: 1000 },
        { do: 'click', role: 'button', name: 'Close the details' },
      ],
    },
    {
      id: 'flow',
      chapter: 'Where your work goes',
      narration:
        'That is your day. Here is where your work travels next. Your time starts as suggestions and ' +
        'drafts that only you see. When you release it, the responsible attorney reviews it on the ' +
        'pre-bill, and on your own matters that is you. The billing administrator turns the ready ' +
        'pre-bills into invoices, and the client sees and pays them in the client portal. Your conflict ' +
        'decisions and opened matters give the team new work, and your verifications protect their ' +
        'deadlines. Thank you for watching.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 2600 },
        { do: 'highlight', selector: '.dashboard__tile--bill_run', ms: 2400 },
        { do: 'wait', ms: 1000 },
      ],
    },
  ],
};
