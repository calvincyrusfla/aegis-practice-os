// The guided tours: one short tour per role key (docs/demo-edition.md section 5.1) and the
// "firm in a nutshell" tour for prospects. Content only, no DOM: the engine in ./tour.js shows them
// and ./tour-model.js checks their shape. How to add or change a step: docs/guided-tour.md.
// Every target is a selector or a heading/tab text that exists in the current views; when a
// target is missing (a role without the section, an empty list) the engine shows a centred card.

export const ROLE_KEYS = [
  'MANAGING_PARTNER',
  'PARTNER',
  'OF_COUNSEL',
  'ASSOCIATE',
  'PARALEGAL',
  'LAW_CLERK',
  'BILLING_ADMIN',
  'BOOKKEEPER',
];

/** A target found by its visible text: the first element matching selector whose text contains text. */
function byText(selector, text) {
  return { selector, text };
}

const H1 = '#main h1';
const TAB = '[role="tab"]';
const NAV = (section) => '.nav a[data-section="' + section + '"]';
const TILE = (key) => '.dashboard__tile--' + key;

// ---- Steps shared by several tours ----

const WELCOME_NAV = {
  route: '#/dashboard',
  target: '.nav',
  title: 'Your sections',
  body: 'The menu shows only the sections your role uses. Everything here is fictional: '
    + 'Hale & Whitcombe LLP practises in the State of Westmark.',
  placement: 'right',
};

const END_STEP = {
  route: null,
  target: null,
  title: 'That is the tour',
  body: 'You can take it again from the user menu at any time. Ending a tour never changes any data.',
  placement: 'auto',
};

const MOBILE_STEP = {
  route: null,
  target: null,
  title: 'On the go',
  body: 'The mobile companion at /m/ runs your timer, takes a quick entry and shows today. '
    + 'Partners and the bookkeeper can approve trust requests there too.',
  placement: 'auto',
};

// ---- Role tours ----

const MANAGING_PARTNER = {
  id: 'role-managing-partner',
  role_keys: ['MANAGING_PARTNER'],
  title: 'Your day as managing partner',
  summary: 'The firm at a glance, the bill run, trust and the settings only you can change.',
  steps: [
    {
      route: '#/dashboard',
      targetText: byText(H1, 'Dashboard'),
      title: 'Good morning, Eleanor',
      body: 'The dashboard is the firm at a glance: receivables, unbilled time, trust and deadlines.',
      placement: 'bottom',
    },
    {
      route: '#/dashboard',
      target: TILE('ar_aging'),
      title: 'Receivables by age',
      body: 'See who owes the firm and for how long. Select View to open the receivables list.',
      placement: 'auto',
    },
    {
      route: '#/dashboard',
      target: TILE('realization'),
      title: 'Realization',
      body: 'How much of the time recorded is billed and collected, so pricing problems show early.',
      placement: 'auto',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Bill runs'),
      title: 'The month’s bill run',
      body: 'Every pre-bill of the run sits on one board. The Harborline pre-bill is waiting for '
        + 'attorney review with four guideline flags.',
      placement: 'bottom',
    },
    {
      route: '#/trust/approvals',
      targetText: byText(TAB, 'Approvals'),
      title: 'Trust approvals',
      body: 'Disbursements need a second approver. Lucia Ferreira’s $12,000.00 estate payment is waiting.',
      placement: 'bottom',
    },
    {
      route: '#/intake',
      targetText: byText(H1, 'Intake'),
      title: 'New business',
      body: 'Prospects move from conflict check to an opened matter. Corvane Freight LLC has an '
        + 'open conflict hit.',
      placement: 'bottom',
    },
    {
      route: '#/reports',
      target: '.reports__catalog',
      title: 'Reports',
      body: 'Productivity, realization, aging and trust reports, each one a click away.',
      placement: 'right',
    },
    {
      route: '#/settings',
      targetText: byText(H1, 'Settings'),
      title: 'Firm settings',
      body: 'Imports, the outbox and the client portal live here. Only the managing partner '
        + 'changes firm settings, users and period locks.',
      placement: 'bottom',
    },
  ],
};

const PARTNER = {
  id: 'role-partner',
  role_keys: ['PARTNER'],
  title: 'Your day as a partner',
  summary: 'Your matters, pre-bill review, trust approvals and the deadlines your team must meet.',
  steps: [
    {
      route: '#/dashboard',
      targetText: byText(H1, 'Dashboard'),
      title: 'Welcome, Thomas',
      body: 'Your dashboard shows receivables, ready-to-bill time, trust and the deadlines ahead.',
      placement: 'bottom',
    },
    {
      route: '#/dashboard',
      target: TILE('deadlines'),
      title: 'Deadlines that matter',
      body: 'Unverified and upcoming deadlines are listed first, so nothing slips past the team.',
      placement: 'auto',
    },
    {
      route: '#/matters',
      targetText: byText(H1, 'Matters'),
      title: 'Your matters',
      body: 'Filter by status, practice area or responsible attorney. The Linden Row Properties '
        + 'matter is at 94% of its fee cap.',
      placement: 'bottom',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Bill runs'),
      title: 'Review pre-bills',
      body: 'Open a pre-bill from the board to fix narratives, write down time or approve it.',
      placement: 'bottom',
    },
    {
      route: '#/trust/approvals',
      targetText: byText(TAB, 'Approvals'),
      title: 'Approve trust payments',
      body: 'Ruth Hale may approve the $12,000.00 estate disbursement that Lucia Ferreira requested.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      target: H1,
      title: 'Your own time',
      body: 'Partners record time too. Time review shows today’s drafts with their guideline flags.',
      placement: 'bottom',
    },
    MOBILE_STEP,
  ],
};

const OF_COUNSEL = {
  id: 'role-of-counsel',
  role_keys: ['OF_COUNSEL'],
  title: 'Your day as of counsel',
  summary: 'Your matters and time, verifying deadlines, conflict checks and pre-bill review.',
  steps: [
    {
      route: '#/dashboard',
      targetText: byText(H1, 'Dashboard'),
      title: 'Welcome, Gerald',
      body: 'The dashboard gathers your deadlines, conflicts and the bill run in one place.',
      placement: 'bottom',
    },
    {
      route: '#/matters',
      targetText: byText(H1, 'Matters'),
      title: 'Every matter',
      body: 'You can see all of the firm’s matters. Open one for its time, billing, trust and deadlines.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/deadlines',
      targetText: byText(TAB, 'Deadlines'),
      title: 'Verify deadlines',
      body: 'A deadline is verified by someone other than the person who calculated it. '
        + 'Unverified ones carry a gold badge.',
      placement: 'bottom',
    },
    {
      route: '#/intake',
      targetText: byText('.intake__card-name', 'Corvane Freight'),
      title: 'Conflict checks',
      body: 'Corvane Freight LLC lists Pellmont Builders, Inc. as the other side, and Pellmont is a '
        + 'current client. Clear or waive the hit before the matter opens.',
      placement: 'right',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Bill runs'),
      title: 'Pre-bill review',
      body: 'Review the pre-bills on your matters before the invoices go out.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      target: H1,
      title: 'Release your time',
      body: 'Check today’s drafts, fix any flags and release the day so it can be billed.',
      placement: 'bottom',
    },
    END_STEP,
  ],
};

const ASSOCIATE = {
  id: 'role-associate',
  role_keys: ['ASSOCIATE'],
  title: 'Your day as an associate',
  summary: 'Your timer and drafts, today’s deadlines, your matters and releasing time.',
  steps: [
    {
      route: '#/my-day',
      target: H1,
      title: 'Good morning, Daniel',
      body: 'My day starts with your running timer, today’s entries and what still needs releasing.',
      placement: 'bottom',
    },
    {
      route: '#/my-day',
      targetText: byText('h2', 'This week'),
      title: 'Your week',
      body: 'A bar for each day shows how your hours are building against your target.',
      placement: 'auto',
    },
    {
      route: '#/calendar/month',
      targetText: byText('.calendar__pill', 'Sample rules (demo)'),
      title: 'Today’s deadlines',
      body: 'Daniel Okafor’s response to the motion to compel is due today. Dates come from the '
        + 'Sample rules (demo), never from real court rules.',
      placement: 'bottom',
    },
    {
      route: '#/matters',
      targetText: byText('label', 'Mine'),
      title: 'Your matters',
      body: 'Tick Mine to see only the matters you work on, with their next deadline.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      target: H1,
      title: 'Time review',
      body: 'Each draft shows its guideline flags, such as block billing or a missing task code.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      targetText: byText('button', 'Release day'),
      title: 'Release the day',
      body: 'When the drafts look right, release the day and it is ready for the bill run.',
      placement: 'left',
    },
    MOBILE_STEP,
  ],
};

const PARALEGAL = {
  id: 'role-paralegal',
  role_keys: ['PARALEGAL'],
  title: 'Your day as a paralegal',
  summary: 'Deadlines and trial dates, your time, filed emails and trust requests.',
  steps: [
    {
      route: '#/my-day',
      target: H1,
      title: 'Good morning, Maya',
      body: 'My day shows your running timer, today’s entries and yesterday’s drafts.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/month',
      targetText: byText(H1, 'Calendar'),
      title: 'The calendar',
      body: 'Deadlines, trial dates, hearings and meetings for the matters you can see.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/month',
      targetText: byText('button', 'Add trial date or trigger'),
      title: 'Trial dates drive deadlines',
      body: 'Add or move a trial date and the Sample rules (demo) recompute the witness list, '
        + 'exhibit list and pretrial deadlines.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/deadlines',
      targetText: byText(TAB, 'Deadlines'),
      title: 'The deadline list',
      body: 'Filter upcoming, overdue or completed deadlines and mark them done as you file.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      targetText: byText('button', 'File an email'),
      title: 'File an email',
      body: 'File a client email to its matter and turn the work into a time entry.',
      placement: 'bottom',
    },
    {
      route: '#/trust',
      targetText: byText(TAB, 'Balances'),
      title: 'Trust requests',
      body: 'Open a matter’s ledger to request a disbursement. A partner or the bookkeeper approves it.',
      placement: 'bottom',
    },
    END_STEP,
  ],
};

const LAW_CLERK = {
  id: 'role-law-clerk',
  role_keys: ['LAW_CLERK'],
  title: 'Your day as a law clerk',
  summary: 'Recording and releasing your time, your matters and the calendar.',
  steps: [
    {
      route: '#/my-day',
      target: H1,
      title: 'Good morning, Owen',
      body: 'My day is your home: the running timer, today’s entries and what is still a draft.',
      placement: 'bottom',
    },
    {
      route: '#/my-day',
      targetText: byText('h2', 'Today'),
      title: 'Today’s entries',
      body: 'Each research memo or cite check you record shows up here as you go.',
      placement: 'auto',
    },
    {
      route: '#/time',
      target: NAV('time'),
      title: 'Your week of time',
      body: 'Time shows your entries by week. Select several and release them together.',
      placement: 'right',
    },
    {
      route: '#/review',
      target: H1,
      title: 'Time review',
      body: 'Fix any guideline flags on your drafts, then release the day.',
      placement: 'bottom',
    },
    {
      route: '#/matters',
      targetText: byText(H1, 'Matters'),
      title: 'Your matters',
      body: 'The matters you work on, with their clients and next deadlines.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/month',
      targetText: byText(H1, 'Calendar'),
      title: 'What is coming up',
      body: 'Hearings and deadlines on your matters, so research lands before it is needed.',
      placement: 'bottom',
    },
    END_STEP,
  ],
};

const BILLING_ADMIN = {
  id: 'role-billing-admin',
  role_keys: ['BILLING_ADMIN'],
  title: 'Your day as billing administrator',
  summary: 'The bill run, invoices, receivables, the client portal and billing reports.',
  steps: [
    {
      route: '#/dashboard',
      target: TILE('bill_run'),
      title: 'Welcome, Hannah',
      body: 'The bill run tile shows how far this month’s run has come and what is still in review.',
      placement: 'auto',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Bill runs'),
      title: 'The pre-bill board',
      body: 'Open the run to see each pre-bill by state. Harborline waits for attorney review with '
        + 'four guideline flags.',
      placement: 'bottom',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Invoices'),
      title: 'Invoices',
      body: 'Send by email, portal, e-billing or print. Harborline’s LEDES invoice was rejected '
        + 'for a rate over the guideline cap.',
      placement: 'bottom',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Receivables'),
      title: 'Receivables',
      body: 'Aging by client, payments, reminders and disputes all start here.',
      placement: 'bottom',
    },
    {
      route: '#/settings/portal',
      targetText: byText(TAB, 'Client portal'),
      title: 'The client portal',
      body: 'Invite client contacts and watch online payments come in. In the demo nothing is emailed.',
      placement: 'bottom',
    },
    {
      route: '#/reports',
      target: '.reports__catalog',
      title: 'Billing reports',
      body: 'The billing register, realization, aging and collections, ready to export.',
      placement: 'right',
    },
    END_STEP,
  ],
};

const BOOKKEEPER = {
  id: 'role-bookkeeper',
  role_keys: ['BOOKKEEPER'],
  title: 'Your day as bookkeeper',
  summary: 'Trust deposits and approvals, three-way reconciliation, settlements and payments.',
  steps: [
    {
      route: '#/dashboard',
      target: TILE('trust'),
      title: 'Welcome, Victor',
      body: 'The trust tile shows the balance in trust, low retainers and requests waiting for you.',
      placement: 'auto',
    },
    {
      route: '#/trust',
      targetText: byText(TAB, 'Balances'),
      title: 'Balances and deposits',
      body: 'Open a matter’s ledger to record a deposit or mark a check cleared. A $7,500.00 check '
        + 'from yesterday has not cleared yet.',
      placement: 'bottom',
    },
    {
      route: '#/trust/approvals',
      targetText: byText(TAB, 'Approvals'),
      title: 'Second approval',
      body: 'Approve or deny disbursement requests. Nobody approves their own request.',
      placement: 'bottom',
    },
    {
      route: '#/trust/reconciliation',
      targetText: byText('h2', 'Three-way reconciliation'),
      title: 'Three-way reconciliation',
      body: 'The bank statement, the trust journal and the client ledgers must agree each month.',
      placement: 'bottom',
    },
    {
      route: '#/trust/settlements',
      targetText: byText('h2', 'Closing statements'),
      title: 'Settlements',
      body: 'The personal injury settlement’s closing statement is out for the client’s signature.',
      placement: 'bottom',
    },
    {
      route: '#/reports',
      target: '.reports__catalog',
      title: 'Trust reports',
      body: 'The trust ledger, journal and reconciliation summary for your monthly file.',
      placement: 'right',
    },
    MOBILE_STEP,
  ],
};

// ---- The firm in a nutshell (for prospects, about 10 minutes) ----

const FIRM_OVERVIEW = {
  id: 'firm-overview',
  role_keys: [...ROLE_KEYS],
  title: 'The firm in a nutshell',
  summary: 'A 10-minute walk through Hale & Whitcombe LLP: matters, deadlines, time, billing, '
    + 'trust, intake, reports, the client portal and the mobile companion.',
  steps: [
    {
      route: '#/dashboard',
      target: null,
      title: 'Welcome to Hale & Whitcombe LLP',
      body: 'A fictional firm of 14 people in the State of Westmark. In ten minutes you will see '
        + 'a whole month of its work.',
      placement: 'auto',
    },
    {
      route: '#/dashboard',
      targetText: byText(H1, 'Dashboard'),
      title: 'The firm at a glance',
      body: 'Receivables, ready-to-bill time, trust, the bill run and deadlines on one screen.',
      placement: 'bottom',
    },
    {
      route: '#/matters',
      targetText: byText(H1, 'Matters'),
      title: 'Matters',
      body: 'Every matter with its client, team and budget. Linden Row Properties is at 94% of its fee cap.',
      placement: 'bottom',
    },
    {
      route: '#/calendar/month',
      targetText: byText('.calendar__pill', 'Sample rules (demo)'),
      title: 'Deadlines from court rules',
      body: 'Dates are computed by the Sample rules (demo). Move a trial date and its dependent '
        + 'deadlines follow.',
      placement: 'bottom',
    },
    {
      route: '#/review',
      target: H1,
      title: 'Time review',
      body: 'Lawyers check the day’s drafts against client guidelines before they release them.',
      placement: 'bottom',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Bill runs'),
      title: 'The bill run',
      body: 'The whole month’s pre-bills on one board, from draft to sent invoices.',
      placement: 'bottom',
    },
    {
      route: '#/billing',
      targetText: byText(TAB, 'Receivables'),
      title: 'Getting paid',
      body: 'Aging by client, payments, reminders and write-offs, all with an audit trail.',
      placement: 'bottom',
    },
    {
      route: '#/trust/reconciliation',
      targetText: byText('h2', 'Three-way reconciliation'),
      title: 'Trust you can prove',
      body: 'Bank, journal and client ledgers reconcile every month, and the month locks when signed off.',
      placement: 'bottom',
    },
    {
      route: '#/trust/settlements',
      targetText: byText('h2', 'Closing statements'),
      title: 'Settlements',
      body: 'A $150,000.00 settlement with its fee, costs and medical lien, out for the client’s signature.',
      placement: 'bottom',
    },
    {
      route: '#/intake',
      targetText: byText('.intake__card-name', 'Corvane Freight'),
      title: 'Conflict checks',
      body: 'Corvane Freight LLC wants to sue Pellmont Builders, Inc., a current client. '
        + 'Intake catches the hit before any work starts.',
      placement: 'right',
    },
    {
      route: '#/reports',
      target: '.reports__catalog',
      title: 'Reports',
      body: 'Time, billing and trust reports, with the accounting sync for the firm’s books.',
      placement: 'right',
    },
    {
      route: '#/settings/portal',
      targetText: byText(TAB, 'Client portal'),
      title: 'The client portal',
      body: 'Clients see their invoices and pay online. Settings shows who has access.',
      placement: 'bottom',
    },
    {
      route: '#/settings/portal',
      targetText: byText('button', 'Open as client'),
      title: 'Open as client',
      body: 'Open the portal exactly as a client sees it, and try a simulated card payment.',
      placement: 'left',
    },
    MOBILE_STEP,
    {
      route: null,
      target: null,
      title: 'Thank you',
      body: 'That is the firm in a nutshell. Sign in as any role to see its own short tour.',
      placement: 'auto',
    },
  ],
};

export const TOURS = [
  MANAGING_PARTNER,
  PARTNER,
  OF_COUNSEL,
  ASSOCIATE,
  PARALEGAL,
  LAW_CLERK,
  BILLING_ADMIN,
  BOOKKEEPER,
  FIRM_OVERVIEW,
];

/** The tours a user with these role keys may take, role tours first. */
export function toursFor(roleKeys) {
  const held = new Set(Array.isArray(roleKeys) ? roleKeys.map((k) => String(k).toUpperCase()) : []);
  return TOURS.filter((tour) => tour.role_keys.some((key) => held.has(key)));
}

/** The tour with this id, or null. */
export function tourById(id) {
  return TOURS.find((tour) => tour.id === id) ?? null;
}
