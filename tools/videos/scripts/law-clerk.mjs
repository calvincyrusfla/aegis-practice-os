// "Law clerk basics": the Law Clerk tutorial video (Owen Marsh). Shorter and beginner-friendly.
// Contract and style: tools/videos/scripts/README.md. Data: demo reset, seed 2026, anchor A = today.
// Every action only changes Owen's own time (his timer, one quick draft, his suggestions and drafts).
// It never touches deadlines, matters, invoices or trust money, so the other role videos start from
// the same data. A law clerk has no view_all_matters permission (docs/permissions.md), so the
// Matters list shows only the matters Owen works on; the script never opens a named matter.

export default {
  id: 'law-clerk',
  title: 'Law clerk basics',
  role: 'Law Clerk',
  sign_in_as: 'Owen Marsh',
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'start',
      chapter: 'Welcome to your day',
      narration:
        'Welcome. In this short video you spend a day as Owen Marsh, a law clerk at a small litigation ' +
        'firm. Every name you will see is fictional demo data. Your job is research and drafting for the ' +
        'attorneys, and Aegis helps you record that time. You start on My day. It greets you by name and ' +
        'shows today’s hours against your target, how much is released, and how much is still a draft.',
      actions: [
        { do: 'goto', hash: '#/my-day' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.my-day__head', ms: 2200 },
        { do: 'highlight', selector: '.my-day__tiles', ms: 3000 },
      ],
    },
    {
      id: 'matters',
      chapter: 'Your matters',
      narration:
        'Open Matters. You see only the matters you are on, and that is by design. A law clerk works ' +
        'where the attorneys ask for help, so the list is short and nothing else is in your way. Some ' +
        'matters may be hidden from you on purpose, for example when the firm has put up an ethical ' +
        'wall. You also see only your own time, never a colleague’s. If you need access to another ' +
        'matter, ask the responsible attorney.',
      actions: [
        { do: 'goto', hash: '#/matters' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.matters__results', ms: 3500 },
      ],
    },
    {
      id: 'timer',
      chapter: 'Start a timer',
      narration:
        'Now time some work. Click Start timer in the top bar. A small panel opens. Search for the ' +
        'matter, pick it from the list, and add a short narrative. Click Start timer, and the pill in ' +
        'the top bar starts counting. It follows you from screen to screen. If you are interrupted, open ' +
        'the pill and press Pause. The time waits for you, and nothing is lost.',
      actions: [
        { do: 'wait', ms: 300 },
        // The idle pill only opens the timer popover; the popover has its own Start timer button.
        { do: 'click', selector: '.timer-pill--idle' },
        { do: 'wait', ms: 600 },
        // Every demo matter number starts with its year, so "20" lists Owen's own matters.
        { do: 'click', selector: '#timer-popover .matter-picker__input' },
        { do: 'press', key: '2' },
        { do: 'press', key: '0' },
        { do: 'wait', ms: 1200 },
        { do: 'press', key: 'Enter' },
        { do: 'type', label: 'Narrative', text: 'Research case law on discovery sanctions' },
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
      id: 'command',
      chapter: 'The command box',
      narration:
        'Here is a faster way to move around. Press Control plus K to put the cursor in the command ' +
        'box at the top. Type go, then a place, such as go review, and press Enter. You land on Time ' +
        'review without touching the menu. Other places work the same way: go time, go my day, go ' +
        'matters. You can use the command box from any screen, which makes it the quickest way to get ' +
        'around once you are used to it.',
      actions: [
        { do: 'press', key: 'Control+K' },
        { do: 'wait', ms: 600 },
        { do: 'type', label: 'Command box', text: 'go review' },
        { do: 'wait', ms: 600 },
        { do: 'press', key: 'Enter' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.review__list', ms: 2000 },
      ],
    },
    {
      id: 'quick-entry',
      chapter: 'A quick time entry',
      narration:
        'The command box also logs time. Press Control plus K again and type t, then the hours, then a ' +
        'word from the matter, then what you did. For example, t zero point three, the matter number ' +
        'starting with twenty, and a few words. Write eighteen m for minutes if you prefer. A preview ' +
        'line shows the matter and the minutes. Press Enter to save. It becomes a draft that only you ' +
        'can see.',
      actions: [
        { do: 'press', key: 'Control+K' },
        { do: 'wait', ms: 600 },
        // The matter word is "20": every demo matter number starts with its year, and the best match wins.
        { do: 'type', label: 'Command box', text: 't 0.3 20 Review exhibits for hearing binder' },
        { do: 'wait', ms: 2200 },
        { do: 'press', key: 'Enter' },
        { do: 'wait', ms: 1500 },
        // A second Enter saves if the first only showed the preview; otherwise it is harmless.
        { do: 'press', key: 'Enter' },
        { do: 'wait', ms: 2000 },
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 800 },
      ],
    },
    {
      id: 'review',
      chapter: 'Time review',
      narration:
        'Back on Time review, you do not have to remember your day from scratch. Aegis has turned your ' +
        'activity into suggestions: calendar events such as a call or a meeting, and emails that were ' +
        'filed to a matter. Each card shows where it came from, the measured minutes, a suggested ' +
        'narrative and the billing codes. The tiles at the top show what you have released, your ' +
        'target, and what is suggested.',
      actions: [
        { do: 'goto', hash: '#/review' },
        { do: 'wait', ms: 1500 },
        { do: 'highlight', selector: '.review__list', ms: 3000 },
        { do: 'highlight', selector: '.review__bar', ms: 2600 },
      ],
    },
    {
      id: 'accept',
      chapter: 'Accept a suggestion',
      narration:
        'Time review is built for the keyboard. The hint line lists the keys. J and K move between ' +
        'suggestions, A accepts, E edits and D dismisses. Press A to accept the focused suggestion. It ' +
        'leaves the list and becomes a draft entry under Drafts today, together with the quick entry ' +
        'you just made. Nothing is billed yet. A draft belongs to you alone.',
      actions: [
        { do: 'highlight', selector: '.review__hint', ms: 3000 },
        { do: 'press', key: 'a' },
        { do: 'wait', ms: 2000 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 2600 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'flags',
      chapter: 'Guideline flags',
      narration:
        'Look at the Guideline flags tile and at your drafts. Many clients have billing guidelines, and ' +
        'Aegis checks every draft against them. A flag might say that an entry lumps several tasks ' +
        'together, or that a task code is missing. Fix it now, while you remember the work, and the ' +
        'partner and the client never have to raise it. If the tile shows no flags, you are ready to ' +
        'release.',
      actions: [
        { do: 'highlight', text: 'Guideline flags', ms: 2800 },
        { do: 'scroll', to: { text: 'Drafts today' } },
        { do: 'highlight', selector: '.review__drafts', ms: 3000 },
        { do: 'scroll', to: 'top' },
      ],
    },
    {
      id: 'release',
      chapter: 'Release your day',
      narration:
        'When your drafts look right, press Control plus Enter, or click Release day. Released means you ' +
        'are done with that time. It leaves your drafts and becomes ready for billing. If a blocking ' +
        'flag remains, Aegis asks for a reason first, or lets you leave those entries as drafts. Draft ' +
        'time never reaches the invoice, so a client is never billed for work you have not released.',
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
      id: 'week',
      chapter: 'The Time week',
      narration:
        'Now open Time. This is your week at a glance. Across the top, each day shows hours worked, ' +
        'hours billable, and how much is released or still a draft. Below, every entry is listed by ' +
        'day. Use Previous week and Next week to look around, and This week to come back. If you forgot ' +
        'something on Tuesday, add it here, then release that day on its own.',
      actions: [
        { do: 'goto', hash: '#/time' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.time-strip', ms: 3200 },
        { do: 'highlight', selector: '.time-nav', ms: 2200 },
        { do: 'highlight', selector: '.time-table', ms: 3000 },
      ],
    },
    {
      id: 'flow',
      chapter: 'Where your time goes',
      narration:
        'Here is where your time travels next. Once you release it, the responsible partner sees it on ' +
        'the matter’s pre-bill, where they review, adjust or write down entries. The billing team then ' +
        'turns approved pre-bills into invoices, and the client sees the invoice in the client portal. ' +
        'Every step uses the entries you wrote, so nobody types them again. Your attorneys can only ' +
        'bill what you record, so a complete day matters.',
      actions: [
        { do: 'goto', hash: '#/my-day' },
        { do: 'wait', ms: 1800 },
        { do: 'highlight', selector: '.my-day__tiles', ms: 3500 },
        { do: 'wait', ms: 1000 },
      ],
    },
    {
      id: 'tour',
      chapter: 'Take the tour',
      narration:
        'One last tip. If you want a guided walk through these screens again, click your name at the ' +
        'top right and choose Take the tour. The tour for the law clerk role covers My day, the ' +
        'Time week, Time review, matters and the calendar, and you can repeat it whenever you like. ' +
        'Thank you for watching.',
      actions: [
        { do: 'click', selector: '.user-menu__button' },
        { do: 'wait', ms: 800 },
        { do: 'highlight', role: 'menuitem', name: 'Take the tour', ms: 3500 },
        { do: 'press', key: 'Escape' },
        { do: 'wait', ms: 800 },
      ],
    },
  ],
};
