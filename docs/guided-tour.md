# Guided tour

The guided tour walks a user through the screens they use every day. It is part of the demo edition
(`docs/demo-edition.md` section 12) and uses only the fictional firm Hale & Whitcombe LLP in the
State of Westmark. A tour only shows the screens and never changes any data.

The tours are content only, in `aegis/web/static/js/tour/tours.js`. The engine that shows them is
`aegis/web/static/js/tour/tour.js` (`startTour`, `resumeTour`, `TOUR_STORAGE_KEY`). The shape check
is `validateTour` in `aegis/web/static/js/tour/tour-model.js`. The tests are in
`tests/js/tours.test.mjs`.

## Who sees which tour

`toursFor(role_keys)` returns the tours whose `role_keys` share a key with the user's roles: the
user's own role tour first, then the firm overview. The role keys are the ones in
`docs/demo-edition.md` section 5.1.

| Tour id | Role key | Demo user | What it covers (steps) |
|---------|----------|-----------|------------------------|
| `role-managing-partner` | MANAGING_PARTNER | Eleanor Vance | Dashboard, A/R by age, realization, the bill run, trust approvals, intake, reports, firm settings (8) |
| `role-partner` | PARTNER | Thomas Whitcombe | Dashboard, deadlines tile, matters and the Linden Row fee cap, pre-bill review, trust approvals, own time, mobile (7) |
| `role-of-counsel` | OF_COUNSEL | Gerald Ashby | Dashboard, all matters, verifying deadlines, the Corvane Freight conflict hit, pre-bills, releasing time (7) |
| `role-associate` | ASSOCIATE | Daniel Okafor | My day, the week, today's deadlines (Sample rules (demo)), Mine matters, time review, Release day, mobile (7) |
| `role-paralegal` | PARALEGAL | Maya Chen | My day, the calendar, trial dates and dependent deadlines, the deadline list, filing an email, trust requests (7) |
| `role-law-clerk` | LAW_CLERK | Owen Marsh | My day, today's entries, the Time week, time review, matters, the calendar (7) |
| `role-billing-admin` | BILLING_ADMIN | Hannah Kerr | Bill run tile, pre-bill board, invoices and the LEDES rejection, receivables, the client portal, billing reports (7) |
| `role-bookkeeper` | BOOKKEEPER | Victor Lund | Trust tile, balances and the uncleared deposit, approvals, three-way reconciliation, settlements, trust reports, mobile (7) |
| `firm-overview` | every role key | anyone, for prospects | "The firm in a nutshell", about 10 minutes (15 steps, below) |

The firm overview visits: Dashboard, Matters (fee cap), Calendar (Sample rules (demo)), Time
review, Billing (bill runs and receivables), Trust (three-way reconciliation and settlements),
Intake (the conflict hit on Corvane Freight LLC, showcase S6), Reports, the client portal
(Settings -> Client portal -> Open as client) and the mobile companion at `/m/`. A presenter
usually signs in as Eleanor Vance for it, since she sees every section.

When a step's screen or target is not available to the user (a section their role does not see,
an empty list), the engine shows that step as a centred card with "This part of the screen is not
available right now." and carries on.

## How to start a tour

Batch 13b adds **Take the tour** to the user menu. It lists the tours from `toursFor` for the
signed-in user; choosing one calls `startTour(tour, { navigate, onEnd })`. If the page reloads in
the middle of a tour, `resumeTour(TOURS, { navigate })` continues it from the step saved under
`TOUR_STORAGE_KEY`.

In the bubble: **Next** or Enter or the right arrow moves on, **Back** or the left arrow goes back,
**End tour** or Esc ends it. Focus stays in the bubble, the step text is announced (aria-live) and
animation is off when the user prefers reduced motion.

## How to add or change a step

A tour is `{ id, role_keys, title, summary, steps }`. A step is:

| Field | Meaning |
|-------|---------|
| `route` | The hash to open first, such as `#/calendar/month`, or `null` to stay on the current screen. |
| `target` | A CSS selector for the element to point at, or `null` for a centred card. |
| `targetText` | Instead of `target`: `{ selector, text }`, the first element matching `selector` whose text contains `text`. |
| `title` | A short title. |
| `body` | Plain text, 1-3 short sentences. |
| `placement` | `top`, `bottom`, `left`, `right` or `auto`. |
| `wait_ms` | Optional; how long to wait for the target after navigating (default 600, at most 5000). |

1. Open the view file in `aegis/web/static/js/views/` and find the heading, tab label or button text
   you want to point at. Prefer `targetText` on a heading (`#main h1`) or a tab (`[role="tab"]`)
   over a chain of class names, which change more often. Nav links have
   `.nav a[data-section="<id>"]`; dashboard tiles have `.dashboard__tile--<key>`.
2. Use a real route. The known routes are listed in `KNOWN_ROUTES` in `tests/js/tours.test.mjs`
   (the section ids in `SECTIONS` in `js/app.js`, plus the tabs a view reads from the hash such as
   `#/calendar/month`, `#/trust/settlements` and `#/settings/portal`). Add a route there only when
   the view really reads it.
3. Write the body warmly and plainly, name the demo people and showcase situations where it helps
   (for example "Daniel Okafor's response to the motion to compel is due today."), and never show
   "null" or "undefined". Keep lines in `tours.js` under 110 characters.
4. Keep role tours at 6-10 steps and the firm overview at 12-16. Make sure the route is a section the
   role can see (`docs/permissions.md`); the engine copes when it cannot, but the step is then wasted.
5. Run `node --test tests/js/tours.test.mjs`. It checks every tour with `validateTour`, unique ids,
   that every role key has its tour, the step counts and that every route is known.

To add a tour for a new role key, add the key to `ROLE_KEYS` in `tours.js` and to the test's list
together with its demo user in `docs/demo-edition.md`, then add the tour to `TOURS`.
