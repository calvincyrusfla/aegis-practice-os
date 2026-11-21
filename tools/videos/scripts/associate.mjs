// "A day as an associate": the pilot tutorial video (Daniel Okafor, Senior Associate).
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only changes Daniel's own time (his timer, his suggestions, his drafts); it never
// verifies, edits or completes a deadline, so the other role videos start from the same data.

export default {
  id: 'associate',
  title: 'A day as an associate',
  role: 'Associate',
  sign_in_as: 'Daniel Okafor',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Start of the day',
      narration:
        'Good morning. In this video you spend a working day as Daniel Okafor, a senior associate at a ' +
        'small litigation firm. Every name you will see is fictional demo data. Your day starts on the ' +
        'Dashboard. The My day tile shows your draft time, your open suggestions and whether a timer is ' +
        'running. Next to it, the Deadlines tile lists what is overdue and what falls in the next seven ' +
        'days. One of them is due today, so that is where you go first.',
      actions: [
        { do: 'goto', hash: '#/dashboard' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 2400 },
        { do: 'highlight', selector: '.dashboard__tile--deadlines', ms: 2400 },
      ],
    },
    {
      id: 'deadline',
      chapter: 'Today’s deadline',
      narration:
        'Open the Calendar and choose the Deadlines tab. Response to motion to compel due is assigned to ' +
        'you, and it is due today. Click it, and the deadline panel opens. It shows the matter, the ' +
        'client, the due date, who it is assigned to, and where the date comes from. This date was ' +
        'calculated from a trigger event, the motion served on your client, using the sample rules for ' +
        'the demo. In the demo edition, dates never come from real court rules, so do not rely on them ' +
        'for a real case.',
      actions: [
        { do: 'goto', hash: '#/calendar/month' },
        { do: 'wait', ms: 1200 },
        { do: 'click', role: 'tab', name: 'Deadlines' },
        { do: 'wait', ms: 1500 },
        { do: 'click', text: 'Response to motion to compel due' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.dl-panel__facts', ms: 2400 },
        { do: 'highlight', selector: '.dl-panel__rule', ms: 2600 },
      ],
    },
    {
      id: 'verify',
      chapter: 'A second pair of eyes',
      narration:
        'Below the rule, look at the Verification line and the Verifications list. A calculated deadline ' +
        'is not trusted until a second person checks it. The person who calculated a date can never ' +
        'verify it themselves. That matters because a missed response deadline can cost your client the ' +
        'motion. When a colleague has checked the date, you see their name and when they did it. Close ' +
        'the panel. You know what is due; now you can start the work.',
      actions: [
        { do: 'scroll', to: { text: 'Verifications' } },
        { do: 'highlight', selector: '.dl-panel__history', ms: 2800 },
        { do: 'wait', ms: 1500 },
        { do: 'click', role: 'button', name: 'Close the details' },
      ],
    },
    {
      id: 'timer',
      chapter: 'Start a timer',
      narration:
        'Go to My day. It greets you by name and shows today’s hours against your target. To time the ' +
        'work, click Start timer in the top bar. A small panel opens. Search for the matter, pick it ' +
        'from the list, where your own matters come first, and add a short narrative. Click Start timer, ' +
        'and the pill in the top bar starts counting. When the phone rings, open the pill and press ' +
        'Pause. The time waits for you, and nothing is lost.',
      actions: [
        { do: 'goto', hash: '#/my-day' },
        { do: 'wait', ms: 1500 },
        // The idle pill only opens the timer popover; the popover has its own Start timer button.
        { do: 'click', selector: '.timer-pill--idle' },
        { do: 'wait', ms: 600 },
        // Every demo matter number starts with its year, so "20" lists Daniel's own matters first.
        // The popover focuses its Matter search box; keys go there (a label lookup for "Matter" is ambiguous).
        { do: 'click', selector: '#timer-popover .matter-picker__input' },
        { do: 'press', key: '2' },
        { do: 'press', key: '0' },
        { do: 'wait', ms: 1200 },
        { do: 'press', key: 'Enter' },
        { do: 'type', label: 'Narrative', text: 'Draft response to motion to compel' },
        { do: 'click', selector: '#timer-popover .button--primary' },
        { do: 'wait', ms: 3500 },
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
        'Now open Time review. You do not have to remember your day from scratch. Aegis has already ' +
        'turned your activity into suggestions: two from calendar events, such as a call or a meeting, ' +
        'and one from an email that was filed to a matter. Each card shows where it came from, the ' +
        'measured minutes, a suggested narrative and the billing codes. The tiles at the top show what ' +
        'you have released, your target, what is suggested, and any guideline flags.',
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
        'Time review is built for the keyboard. The hint line spells it out. J and K move between ' +
        'suggestions. A accepts, E edits, D dismisses, and Control plus Enter releases the day. Move ' +
        'down with J, back up with K, and press A to accept the first suggestion. It leaves the list and ' +
        'becomes a draft entry under Drafts today. Nothing is billed yet; a draft is only yours.',
      actions: [
        { do: 'highlight', selector: '.review__hint', ms: 3200 },
        { do: 'press', key: 'j' },
        { do: 'wait', ms: 900 },
        { do: 'press', key: 'k' },
        { do: 'wait', ms: 900 },
        { do: 'press', key: 'a' },
        { do: 'wait', ms: 2000 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 2200 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'edit',
      chapter: 'Edit a narrative',
      narration:
        'The next suggestion needs better words. Press E to edit it. The narrative becomes a text box, ' +
        'and you can also change the minutes or the matter. Write what you actually did, in a way the ' +
        'client will understand on the invoice. One task per entry keeps the narrative clear. Then click ' +
        'Accept, and the edited entry joins your drafts.',
      actions: [
        { do: 'press', key: 'e' },
        { do: 'wait', ms: 900 },
        { do: 'click', selector: '.review__card--focused textarea' },
        { do: 'press', key: 'Control+A' },
        { do: 'type', label: 'Narrative', text: 'Telephone conference with client regarding discovery responses' },
        { do: 'wait', ms: 500 },
        { do: 'click', selector: '.review__card--focused .button--primary' },
        { do: 'wait', ms: 1800 },
      ],
    },
    {
      id: 'flags',
      chapter: 'Guideline flags',
      narration:
        'Look at the Guideline flags tile and at the drafts below it. Many clients have billing ' +
        'guidelines, and Aegis checks every draft against them. A flag would say, for example, that the ' +
        'entry lumps several tasks together, which is called block billing, or that a task code is ' +
        'missing. Today your drafts are clean, so the tile reads No flags. Most flags are ' +
        'reminders to fix before release. A blocking flag stops the entry until you fix it or give a ' +
        'reason. Catching it here means the partner and the client never have to.',
      actions: [
        { do: 'highlight', text: 'Guideline flags', ms: 2600 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 3200 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'file-email',
      chapter: 'File an email',
      narration:
        'Some of your work happens in email. Click File an email. In the demo edition you can click Use ' +
        'a sample email instead of choosing a file from your computer. Aegis reads the email, shows the ' +
        'sender, the date and a preview, and suggests the matter it belongs to, here from the matter ' +
        'number in the subject. The suggested matter is already chosen. Click File. The email is stored ' +
        'on the matter for everyone on the team, and a new time suggestion appears in your list, with ' +
        'minutes estimated from the length of the email.',
      actions: [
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
      id: 'release',
      chapter: 'Release the day',
      narration:
        'When your drafts look right, press Control plus Enter, or click Release day. Released means you ' +
        'are done with that time. It leaves your drafts and becomes ready for billing. Next, the ' +
        'responsible partner sees it on the matter’s pre-bill, where they can review, adjust or write ' +
        'down entries before the invoice goes out. Draft time never reaches a pre-bill, so a client is ' +
        'never billed for work you have not released. If a blocking flag remains, Aegis asks you for a ' +
        'reason first, or lets you leave those entries as drafts.',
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
      id: 'matters',
      chapter: 'The matter page',
      narration:
        'Now open Matters. As an associate you already see only the matters you work on, so there is ' +
        'nothing to filter. Type a word from the client’s name into the Search box, such as Brightwell, ' +
        'and open that matter. The Time tab lists the matter’s entries, ' +
        'including any time you released on it, with the timekeeper, the minutes and the status. The ' +
        'Deadlines tab shows every deadline on the matter, with its verification. Everyone on the team ' +
        'sees the same page, so nobody has to ask where things stand.',
      actions: [
        { do: 'goto', hash: '#/matters' },
        { do: 'wait', ms: 1500 },
        { do: 'type', label: 'Search', text: 'Brightwell' },
        { do: 'wait', ms: 1800 },
        { do: 'click', selector: 'tr:has-text("Brightwell") a.matters__mono' },
        { do: 'wait', ms: 1800 },
        { do: 'click', role: 'tab', name: 'Time' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.matters__panel', ms: 3000 },
        { do: 'click', role: 'tab', name: 'Deadlines' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.matters__panel', ms: 2800 },
      ],
    },
    {
      id: 'command',
      chapter: 'Jump anywhere',
      narration:
        'You do not need the menu to get around. Press Control plus K to put the cursor in the command ' +
        'box. Type go, then a place, such as go my day, and press Enter. You can also log time from ' +
        'here: t, the hours, a word from the matter and the narrative; check the preview line and press ' +
        'Enter. My day now shows your paused timer, ready to resume.',
      actions: [
        { do: 'press', key: 'Control+K' },
        { do: 'wait', ms: 600 },
        { do: 'type', label: 'Command box', text: 'go my day' },
        { do: 'wait', ms: 500 },
        { do: 'press', key: 'Enter' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.my-day__head', ms: 2600 },
      ],
    },
    {
      id: 'mobile',
      chapter: 'Between hearings',
      narration:
        'Between hearings you will often have only your phone. The mobile companion lives at slash m. It ' +
        'shows your timer and a quick entry form. Search for the matter and pick it, set the minutes ' +
        'with the plus and minus buttons, which move in six minute steps, write a short narrative, and ' +
        'tap Save as draft. The entry waits in Time review on your desk, like everything else, until you ' +
        'release it.',
      actions: [
        { do: 'open', url: '/m/#timer' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', text: 'Quick entry', ms: 1800 },
        // "Matter" would also match the "Matching matters" list by label, so type into the box directly.
        { do: 'click', selector: '#m-entry-matter-q' },
        { do: 'press', key: '2' },
        { do: 'press', key: '0' },
        { do: 'wait', ms: 1200 },
        { do: 'click', selector: '#m-entry-matter-results li:first-child .m-result' },
        { do: 'click', role: 'button', name: 'Six minutes more' },
        { do: 'click', role: 'button', name: 'Six minutes more' },
        { do: 'type', label: 'Narrative', text: 'Call with opposing counsel about the hearing schedule' },
        { do: 'click', role: 'button', name: 'Save as draft' },
        { do: 'wait', ms: 2000 },
      ],
    },
    {
      id: 'flow',
      chapter: 'Where your time goes',
      narration:
        'That is the whole day. Here is where your work travels next. Your time starts as suggestions ' +
        'and drafts that only you see. When you release it, the responsible partner reviews it on the ' +
        'pre-bill. The billing team turns the approved pre-bills into invoices. The client sees the ' +
        'invoice in the client portal and pays it there, and the payment is recorded against the ' +
        'matter. Every step uses the same entries you wrote this morning, so nobody types them again. ' +
        'Thank you for watching.',
      actions: [
        { do: 'open', url: '/#/dashboard' },
        { do: 'wait', ms: 2000 },
        { do: 'highlight', selector: '.dashboard__tile--my_day', ms: 3000 },
        { do: 'wait', ms: 1500 },
      ],
    },
  ],
};
