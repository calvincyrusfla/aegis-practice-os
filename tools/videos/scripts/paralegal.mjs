// "A paralegal's day": tutorial video for Maya Chen, Senior Paralegal.
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only changes Maya's own time (accepting a suggestion, filing a sample email, releasing).
// The deadline and trust dialogs are opened and cancelled, never submitted, so no deadline, trigger
// event (and so never the S7 trial date) or trust request is created, and the other role videos
// start from the same data.

export default {
  id: 'paralegal',
  title: 'A paralegal’s day',
  role: 'Paralegal',
  sign_in_as: 'Maya Chen',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Start of the day',
      narration:
        'Good morning. In this video you spend a working day as Maya Chen, a senior paralegal at a ' +
        'small litigation firm. Every name you will see is fictional demo data. You are the person who ' +
        'keeps the case calendar honest, so your day starts on the Dashboard. The My day tile shows ' +
        'your draft time and open suggestions. The Deadlines tile lists what is overdue and what falls ' +
        'in the next seven days. The dates you calculate end up here, in front of the attorneys.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--deadlines', ms: 2600 },
      ],
    },
    {
      id: 'calendar',
      chapter: 'The case calendar',
      narration:
        'Open the Calendar. The Month tab shows every deadline and trigger event on one grid, and the ' +
        'gold badge at the top names the rule set. In the demo it reads Sample rules (demo), because the ' +
        'demo edition never uses real court rules. Paralegals, associates and attorneys can all add ' +
        'deadlines, so the calendar belongs to the whole team. You are the one who most often turns a ' +
        'court paper into dates.',
      actions: [
        { do: 'goto', hash: '#/calendar/month' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', text: 'Sample rules (demo)', ms: 2600 },
        { do: 'highlight', selector: '.calendar__tabs', ms: 2200 },
      ],
    },
    {
      id: 'trigger',
      chapter: 'A trigger event',
      narration:
        'Most deadlines start from a trigger event, such as a complaint or a motion being served. Click ' +
        'Add trial date or trigger. Choose the matter, the kind of trigger, the court and the date, and ' +
        'say who the work is assigned to. Aegis then calculates every dependent deadline from the Sample ' +
        'rules, and lists them for you before you close the dialog. Today you only look, so close the dialog. ' +
        'Nothing is added.',
      actions: [
        { do: 'click', role: 'button', name: 'Add trial date or trigger' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: 'dialog.dl-dialog .dl-form__fields', ms: 3200 },
        { do: 'highlight', selector: 'dialog.dl-dialog .dl-rules-label', ms: 2200 },
        // The matter typeahead list is open and covers Cancel: the first Escape closes it, the second the dialog.
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 400 },
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'manual',
      chapter: 'A single deadline',
      narration:
        'For a date that no rule produces, such as a mediation statement that the judge ordered, click ' +
        'Add deadline. Pick the matter, give it a clear title and a due date, and assign it to someone. ' +
        'Click Add deadline in the dialog to save it. It joins the calendar at once, and the person it is ' +
        'assigned to sees it on their own dashboard. For now, close the dialog and carry on.',
      actions: [
        { do: 'click', selector: '.calendar__actions .button--primary' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: 'dialog.dl-dialog .dl-form__fields', ms: 3200 },
        // Same matter typeahead list as above: close it first, then the dialog.
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 400 },
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'badges',
      chapter: 'Verification badges',
      narration:
        'Now choose the Deadlines tab. Every row shows its due date, the matter, who it is assigned to, ' +
        'and whether it came from a rule or was added by hand. Look at the Verification column. A badge ' +
        'says whether a second person has checked the date. Unverified means nobody has yet. Verified ' +
        'means a colleague confirmed it. Use the Unverified only filter to see what still waits for a ' +
        'check.',
      actions: [
        { do: 'click', role: 'tab', name: 'Deadlines' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.calendar__table', ms: 3000 },
        { do: 'highlight', text: 'Unverified only', ms: 2400 },
      ],
    },
    {
      id: 'second-pair',
      chapter: 'Why a second person',
      narration:
        'Click any deadline to open its panel. It shows the rule, how the date was worked out, and the ' +
        'verification history. A date you calculated is never trusted until a different person checks ' +
        'it. You can never verify your own work. That is deliberate: a missed deadline can cost a client ' +
        'the case. An attorney verifies your dates, and until then the badge keeps the doubt in plain ' +
        'sight. Close the panel when you are done.',
      actions: [
        { do: 'click', selector: '.calendar__row' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.dl-panel__rule', ms: 2600 },
        { do: 'scroll', to: { text: 'Verifications' } },
        { do: 'highlight', selector: '.dl-panel__history', ms: 2800 },
        { do: 'click', role: 'button', name: 'Close the details' },
        { do: 'wait', ms: 800 },
      ],
    },
    {
      id: 'file-email',
      chapter: 'File an email',
      narration:
        'Court papers often arrive by email. Open Time review and click File an email. In the demo ' +
        'edition you can click Use a sample email. Aegis reads the sender, the date and a preview, and ' +
        'suggests the matter from the number in the subject. Click File. The email is stored on the ' +
        'matter for the whole team, so the attorney can read what you read, and a new time suggestion ' +
        'appears for you.',
      actions: [
        { do: 'goto', hash: '#/review' },
        { do: 'wait', ms: 1800 },
        { do: 'click', role: 'button', name: 'File an email' },
        { do: 'wait', ms: 1000 },
        { do: 'click', role: 'button', name: 'Use a sample email' },
        { do: 'wait', ms: 2500 },
        { do: 'highlight', selector: 'dialog.file-email .file-email__email', ms: 2400 },
        { do: 'highlight', selector: 'ul[aria-label="Suggested matters"]', ms: 2400 },
        // The dialog's primary button is File; a role/name target would also match "File an email".
        { do: 'click', selector: 'dialog.file-email .file-email__actions .button--primary' },
        { do: 'wait', ms: 2500 },
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: '.review__list', ms: 2600 },
      ],
    },
    {
      id: 'accept',
      chapter: 'Record your time',
      narration:
        'Your time starts as suggestions, built from your calendar and your filed emails. Each card shows ' +
        'where it came from, the minutes, a suggested narrative and the billing codes. Press J to move ' +
        'down and K to move back up. Press A to accept the first suggestion. It leaves the list and ' +
        'becomes a draft under Drafts today. A draft is only yours, and nothing is billed yet.',
      actions: [
        { do: 'highlight', selector: '.review__hint', ms: 2800 },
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
      chapter: 'Release the day',
      narration:
        'When your drafts look right, press Control plus Enter, or click Release day. Released time ' +
        'leaves your drafts and becomes ready for billing. The responsible partner then sees it on the ' +
        'matter’s pre-bill, where they can review it, adjust it or write it down before an invoice goes ' +
        'out. Draft time never reaches a pre-bill, so a client is never billed for work you have not ' +
        'released.',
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
      id: 'trust',
      chapter: 'A trust request',
      narration:
        'Paralegals can ask for money to be paid out of a client’s trust account, but cannot approve it. ' +
        'Open Trust and choose a matter. The ledger shows the balance, what has cleared, any pending ' +
        'requests and what is available. Click Request disbursement. Enter the amount, the payee and what ' +
        'it is for, and click Send request. Nobody approves their own request, so a partner or the ' +
        'bookkeeper decides. Today, click Cancel.',
      actions: [
        { do: 'goto', hash: '#/trust/balances' },
        { do: 'wait', ms: 1800 },
        { do: 'click', selector: 'tr.trust__row' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.trust__stats', ms: 2400 },
        { do: 'click', role: 'button', name: 'Request disbursement' },
        { do: 'wait', ms: 1200 },
        { do: 'highlight', selector: 'dialog.trust__dialog', ms: 3600 },
        { do: 'click', selector: 'dialog.trust__dialog .dialog__actions .button:not(.button--primary)' },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'mobile',
      chapter: 'Away from your desk',
      narration:
        'At the courthouse you will often have only your phone. The mobile companion lives at slash m. ' +
        'The Timer card starts a timer, and the Quick entry form below it saves a short entry for ' +
        'today. You search for the matter, set the minutes in six minute steps, write a narrative, and ' +
        'save it as a draft. It then waits in Time review on your desk, like everything else.',
      actions: [
        { do: 'open', url: '/m/#timer' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', text: 'Timer', ms: 2200 },
        { do: 'highlight', text: 'Quick entry', ms: 2600 },
        { do: 'wait', ms: 800 },
      ],
    },
    {
      id: 'flow',
      chapter: 'Where your work goes',
      narration:
        'That is the whole day. Here is where your work travels next. The deadlines you calculate go to ' +
        'an attorney, who verifies them, and then they appear on the calendar and dashboard of everyone ' +
        'on the matter. The emails you file become part of the matter file. Your trust requests wait for ' +
        'a partner or the bookkeeper to approve. Your released time reaches the partner’s pre-bill, ' +
        'then an invoice. Thank you for watching.',
      actions: [
        { do: 'open', url: '/#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--deadlines', ms: 3000 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 2600 },
        { do: 'wait', ms: 1000 },
      ],
    },
  ],
};
