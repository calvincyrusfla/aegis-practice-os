# Video scripts: style guide

One narrated tutorial video per demo role. `associate.mjs` ("A day as an associate", Daniel
Okafor) is the pilot; the other seven roles follow it once it is approved. Render a script with:

```
node tools/videos/render.mjs --script tools/videos/scripts/<role>.mjs --base http://127.0.0.1:8711 --out dist/videos
```

## The contract

A script is an ES module `tools/videos/scripts/<role>.mjs` with a default export:

```js
export default {
  id: 'associate',                 // file names: associate.mp4, .srt, .chapters.txt, .transcript.md
  title: 'A day as an associate',  // title card
  role: 'Associate',               // title card
  sign_in_as: 'Daniel Okafor',     // the person on the demo sign-in screen (sign-in is not recorded)
  viewport: { width: 1920, height: 1080 },
  scenes: [{ id, chapter, narration, actions: [ ... ] }],
};
```

- `chapter` is short (two to five words). It is shown as a lower-third for three seconds and is the
  YouTube chapter title.
- `narration` is plain spoken English: no markdown, no symbols, no abbreviations the voice would
  spell out. Write numbers as they are said ("three hundred dollars", "six minute steps", "slash m"
  for `/m/`). Write keys as words ("Control plus Enter").
- `actions` run in order while the narration plays. A scene lasts the longer of the narration
  (plus 0.6 s) and the actions, so add `wait` steps where the viewer needs time to read.

Actions: `goto {hash}`, `click {role, name} | {text} | {selector}`, `type {label, text}`,
`press {key}`, `highlight {role|text|selector, ms}`, `scroll {to: 'top'|'bottom'|{text}}`,
`wait {ms}`, `open {url}` (same tab, for `/m/` and `/portal/...`).

## Length and tone

- **Five to eight minutes:** 10–14 scenes, 800–1,150 words of narration in total (150 words a
  minute). Aim for 60–100 words per scene; never more than 110.
- **One task per scene.** If the narration needs "and then" twice, split the scene.
- **Second person, warm and plain.** "You open Time review", not "the user navigates to". Short
  sentences. Say why a step matters, not only where to click.
- **Name the button as it reads on screen** ("click Release day"), so the viewer can follow along.
- Open with who you are and that every name is fictional demo data; close with a summary scene.

## Show how data flows between people

Every video should make the hand-offs visible, because that is what the firm buys:

- Say who sees the result next: "the responsible partner sees it on the pre-bill", "the client sees
  the invoice in the portal".
- End on the chain the role belongs to, for example: your time → partner review → invoice → client
  payment. Paralegals and clerks end on deadlines and filed emails reaching the team; billing ends
  on invoices and payments; partners end on approvals going back to the team.
- When one role's action creates work for another, show where it lands (a suggestion, a pre-bill,
  a trust request), not the other person's screen. The other person has their own video.

## Targets that survive a demo reset

- The data comes from the demo reset (seed 2026, anchor date = the recording day). Only rely on
  the fixed showcase items named in `docs/demo-edition.md` (for example "Response to motion to
  compel due", due today, assigned to Daniel Okafor) and on structure every reset creates (three
  suggestions per timekeeper, the role's tiles). Never hard-code a generated matter number,
  client name, amount or date.
- Target by role and name or by visible text from the views in `aegis/web/static/js/views/`
  (button names, tab labels, headings). Use a CSS selector only when the text is ambiguous; say why
  in a comment.
- Check that a name matches exactly one element. Some names are prefixes of others ("File" and
  "File an email"), and a label such as "Matter" also matches "Matching matters". Scope the
  selector to the dialog or card instead (`dialog.file-email .button--primary`).
- A button that opens a popover or dialog is only the first click. Follow it to the end (the top-bar
  "Start timer" opens a popover with its own "Start timer" button).
- To pick a matter without knowing its number, search "20" (every demo matter number starts with a
  year); the person's own matters are listed first.
- Change only the signed-in person's own data (their timer, suggestions, drafts, releases). Never
  verify, edit, complete or cancel a deadline, approve trust money or finalize a bill run in a role
  video unless that is the role's job and the other videos do not depend on it.
- If a dialog may or may not appear (for example "Some entries are blocked"), add a `press Escape`
  after it so the next scene starts clean.

## What not to show

- Installation, updates, the technician setup, the command line, `python -m aegis ...`, Settings →
  Reset demo data, server logs, or the Outbox.
- Sign-in (the renderer signs in before recording), real names, real courts or real rules.
- Error states, unfinished screens ("arrives in a later batch") and features of other roles.
