# Demo edition

The rules for the seller's version of Aegis. Every feature batch that adds demo data follows
this document. Batch 1c writes the first generator (firm, people, clients, matters, trust
history); later batches extend it for their own tables.

## 1. Purpose

A fully working Aegis that:

- a sales rep presents live, following a sales script that relies on the showcase
  situations in section 8;
- a prospect can install and try alone on Windows, offline, with nothing to set up.

## 2. Edition switch

| Item | Rule |
|------|------|
| Setting | Environment variable `AEGIS_EDITION`, value `demo` or `production`. The demo installer sets `demo`. |
| Marker | In the demo edition the title bar shows a slim marker reading **Demo data**. Production shows nothing. |
| Code paths | Identical in both editions. Only two things differ: the data (generated, fictional) and the external services (replaced by simulators, section 9). |
| Network | The demo edition makes no network calls at all. Any adapter that would contact an outside service must be the simulator when `AEGIS_EDITION=demo`. |
| Guard | Demo-only commands (reset, scenario setup) refuse to run unless `AEGIS_EDITION=demo`, with error `DEMO_ONLY` and the message "This command only runs in the demo edition. Set AEGIS_EDITION=demo." |

## 3. Fictional data only

Every person, firm, company, insurer, court, county, state and case in demo data is
invented.

| Item | Rule |
|------|------|
| Jurisdiction | The State of Westmark (abbreviation `WM`). |
| Courts | Bayview County Circuit Court; U.S. District Court for the District of Westmark. |
| Deadline rules | The sample Westmark rule set, always labelled **Sample rules (demo)** in the app. |
| Never use | Real law firms, real companies, real people, real case names, real bar numbers, real court names other than the two above. |
| Bar numbers | Format `WM-` plus 6 digits, starting `WM-900001`. |
| Phone numbers | Form `(555) 555-01xx`, with `xx` from 00 to 99. The firm's main line is `(555) 555-0100`. |
| Email | Reserved domain `example.com` only, no subdomains. People: first initial, dot, last name, lower case (`e.vance@example.com`). Organisations: short name, lower case (`harborline@example.com`). |
| Addresses | Invented streets in Bayview, WM, with ZIP codes 99990–99999. Firm: 400 Harbor Street, Suite 1200, Bayview, WM 99991. |
| Tax IDs | Not generated, except where a feature needs one; then use `000-00-` plus 4 digits (SSN form) or `00-000` plus 4 digits (EIN form), which are never issued. |
| Generated names | Built from word lists of invented first names, last names and company words kept in the generator. The fixed names in this document are reserved: generated names must not repeat them. Every client name is unique. |

## 4. The firm

| Field | Value |
|-------|-------|
| Name | Hale & Whitcombe LLP |
| Office | Bayview, Westmark (one office) |
| Time zone | `America/New_York` |
| Fiscal year | Calendar year |
| Payment terms | Net 30 |
| Second-approval threshold for trust disbursements | $5,000.00 |
| Trust bank accounts | 1 pooled IOLTA account "Hale & Whitcombe IOLTA" (Bayview Harbor Bank, fictional); 1 separate interest-bearing account for the estate matter in showcase S5 |
| Operating bank account | 1, "Hale & Whitcombe Operating" (Bayview Harbor Bank) |
| Demo hold periods (firm setting, not a legal rule) | Check 5 days, ACH 3 days, card 2 days, wire 0 days |
| Work days | Monday to Friday, except New Year's Day, Independence Day, Thanksgiving Day and Christmas Day |

## 5. People

### 5.1 Role keys

The app's role keys, and the demo user who signs in as each one. Batch 1c defines the
permissions behind these keys. If any batch adds a role key, it adds a demo user for it in
the same batch. The sign-in screen in the demo edition shows **Sign in as** with one button
per role key, in the order below, signing in as the first user listed for that key.

| Role key | Who holds it in the demo | Sign in as |
|----------|-------------------------|------------|
| `MANAGING_PARTNER` | Eleanor Vance | Eleanor Vance |
| `PARTNER` | Thomas Whitcombe, Ruth Hale | Thomas Whitcombe |
| `OF_COUNSEL` | Gerald Ashby | Gerald Ashby |
| `ASSOCIATE` | Daniel Okafor, Priya Raman, Samuel Brandt, Lucia Ferreira | Daniel Okafor |
| `PARALEGAL` | Maya Chen, Jordan Pike, Rosa Delgado | Maya Chen |
| `LAW_CLERK` | Owen Marsh | Owen Marsh |
| `BILLING_ADMIN` | Hannah Kerr | Hannah Kerr |
| `BOOKKEEPER` | Victor Lund | Victor Lund |

`managing_partner` has every permission a partner has, plus firm settings, period lock and
user management.

### 5.2 Users

14 users: 12 timekeepers and 2 staff who are not timekeepers. Initials are the LEDES
timekeeper ID. Rates are the standard hourly rate for the whole 18-month history (no rate
changes in the base data).

| # | Name | Initials | Email | Role key | Title | Timekeeper | Standard rate | Bar number |
|---|------|----------|-------|----------|-------|-----------|---------------|------------|
| 1 | Eleanor Vance | EV | e.vance@example.com | `managing_partner` | Managing Partner | yes | 450.0000 | WM-900001 |
| 2 | Thomas Whitcombe | TW | t.whitcombe@example.com | `partner` | Partner | yes | 425.0000 | WM-900002 |
| 3 | Ruth Hale | RH | r.hale@example.com | `partner` | Partner | yes | 425.0000 | WM-900003 |
| 4 | Gerald Ashby | GA | g.ashby@example.com | `of_counsel` | Of Counsel | yes | 400.0000 | WM-900004 |
| 5 | Daniel Okafor | DO | d.okafor@example.com | `associate` | Senior Associate | yes | 300.0000 | WM-900005 |
| 6 | Priya Raman | PR | p.raman@example.com | `associate` | Associate | yes | 275.0000 | WM-900006 |
| 7 | Samuel Brandt | SB | s.brandt@example.com | `associate` | Associate | yes | 250.0000 | WM-900007 |
| 8 | Lucia Ferreira | LF | l.ferreira@example.com | `associate` | Associate | yes | 250.0000 | WM-900008 |
| 9 | Maya Chen | MC | m.chen@example.com | `paralegal` | Senior Paralegal | yes | 150.0000 | – |
| 10 | Jordan Pike | JP | j.pike@example.com | `paralegal` | Paralegal | yes | 140.0000 | – |
| 11 | Rosa Delgado | RD | r.delgado@example.com | `paralegal` | Paralegal | yes | 140.0000 | – |
| 12 | Owen Marsh | OM | o.marsh@example.com | `law_clerk` | Law Clerk | yes | 95.0000 | – |
| 13 | Hannah Kerr | HK | h.kerr@example.com | `billing_admin` | Billing Administrator | no | – | – |
| 14 | Victor Lund | VL | v.lund@example.com | `bookkeeper` | Bookkeeper | no | – | – |

Demo sign-in needs no password. Phone extensions are 555-0101 to 555-0114 in table order.

### 5.3 Daily work pattern (history)

On every work day (section 4) in the history window, each timekeeper records released time
as follows. The seeded random generator picks values inside the ranges.

| Who | Entries per day | Total minutes per day | Non-billable share |
|-----|-----------------|-----------------------|--------------------|
| Partners (EV, TW, RH) | 3–7 | 300–480 | 10–20% |
| Of counsel (GA) | 2–4, Tuesdays to Thursdays only | 120–300 | 5–10% |
| Associates (DO, PR, SB, LF) | 4–8 | 360–540 | 5–15% |
| Paralegals (MC, JP, RD) | 4–8 | 300–450 | 10–20% |
| Law clerk (OM) | 2–5, Mondays, Wednesdays, Fridays | 180–300 | 20–30% |

Each entry has a narrative from the generator's narrative templates for the matter's
practice area, and a UTBMS task and activity code on every litigation and insurance-defense
entry. Expenses: 2–6 per matter per active month (filing fees, copies, courier, mileage,
expert fees for litigation).

## 6. Clients and matters

### 6.1 Counts by practice area

45 clients and 90 matters, plus 2 prospects (section 6.4) who are not clients.

| Practice area | Clients | Matters | Matters per client | Responsible attorney | Working team |
|---------------|---------|---------|--------------------|----------------------|--------------|
| General civil litigation | 10 | 24 | 4 clients × 1, 4 × 3, 2 × 4 | Eleanor Vance | DO, PR, MC, JP, OM |
| Commercial transactions | 9 | 20 | 3 clients × 1, 4 × 2, 1 × 4, 1 × 5 | Thomas Whitcombe | SB, LF, RD |
| Estate and probate | 9 | 14 | 5 clients × 1, 3 × 2, 1 × 3 | Ruth Hale | LF, RD |
| Employment | 6 | 14 | 2 clients × 1, 2 × 2, 1 × 3, 1 × 5 | Thomas Whitcombe (with Gerald Ashby on all 14) | PR, JP |
| Insurance defense (Harborline group) | 5 | 12 | Harborline Mutual Insurance × 12; 4 insureds × 0 (split payors) | Ruth Hale | DO, SB, MC |
| Personal injury (contingency) | 4 | 4 | 4 clients × 1 | Eleanor Vance | PR, MC |
| Pro bono | 2 | 2 | 2 clients × 1 | Gerald Ashby | OM, JP |
| **Total** | **45** | **90** | | | |

### 6.2 Billing arrangements

Every matter has exactly one arrangement.

| Arrangement | Matters | Where |
|-------------|---------|-------|
| Hourly, standard invoice | 62 | Civil litigation 24, commercial 16, estate 10, employment 12 |
| Hourly, LEDES 1998B with billing guidelines | 12 | All insurance defense |
| Flat fee | 6 | Estate 4 (will and trust packages), commercial 2 (entity formation) |
| Hybrid retainer (monthly flat amount plus hourly above a cap of hours) | 4 | Commercial 2, employment 2 |
| Contingency | 4 | All personal injury |
| Pro bono (time recorded, never billed) | 2 | Pro bono |
| **Total** | **90** | |

Within the 62 standard hourly matters, 8 have evergreen retainers held in trust with a
minimum balance of $5,000.00: 3 civil litigation, 3 employment, 2 commercial. Three of them
are below the minimum (showcase S2).

### 6.3 Harborline group and split billing

- Client **Harborline Mutual Insurance** (`harborline@example.com`) is the client of record on
  all 12 insurance-defense matters.
- 4 insureds are separate clients (invented individuals or small businesses). Each is the
  second payor on one matter. Split: insurer 80%, insured 20%, divided with
  `aegis.core.money.allocate()`.
- The other 8 matters are billed 100% to Harborline; their insureds are recorded as parties,
  not clients.
- Harborline billing guideline set: rate caps partner 395.0000, of counsel 375.0000,
  associate 250.0000, paralegal 125.0000; block billing not allowed; UTBMS task and activity
  codes required; no single entry over 480 minutes; travel billed at 50%; internal
  conferences between firm staff not billable. LEDES files are submitted to the simulated
  e-billing portal.

### 6.4 Matter states and special matters

| Item | Count | Detail |
|------|-------|--------|
| Open matters | 87 | |
| Closed matters | 3 | One civil litigation, one estate, one commercial. Closed on A−200, A−120 and A−35 (A = anchor, section 7). Each has trust balance zero and a final trust ledger. |
| Ethical wall | 1 | Commercial matter for client **Ostrander Marine Supply**. Samuel Brandt is screened from it: he cannot see it in lists, search, reports or the calendar. |
| Fee cap | 1 | Civil litigation matter for client **Linden Row Properties** (showcase S1). |
| Prospects mid-intake | 2 | **Corvane Freight LLC** (commercial; conflict hit, showcase S6) and **Iris Calloway** (employment; engagement letter sent for e-signature on A−1, not signed). |

### 6.5 Numbering

- Client numbers `CL-YYYY-NNNN`, where YYYY is the year the client was opened and NNNN runs
  from 0001 in opening order across the firm.
- Matter numbers `YYYY-NNNN-MMM`: the client's year and sequence, then the matter's sequence
  for that client from 001.
- Invoice numbers `INV-YY-NNNN`, YY the invoice year, NNNN from 1001 in invoice date order.
- Clients and matters are opened on work days spread across the history window; at least
  30 of the 45 clients exist from the first history day.

## 7. Relative dates

### 7.1 Definitions

| Symbol | Meaning |
|--------|---------|
| A | The anchor date. Default: today in `America/New_York` when generation starts. |
| A+N, A−N | A plus or minus N calendar days, not rolled for weekends unless stated. |
| M0 | The calendar month containing A. |
| M1 | The month just ended: the calendar month before M0, whatever day of M0 A falls on. |
| M2 | The calendar month before M1. |
| H | History start: the first day of the month 18 months before M0. |

The history covers H to A inclusive: 18 full months (H's month through M1) plus M0 up to A.
Nothing is ever dated after A except future deadlines, calendar events, expected cleared
dates and the trial date. All instants are simulated at fixed local times on the relevant
dates; the generator never reads the wall clock (except for the default anchor and
`generated_at`).

| Anchor A | M0 | M1 | H |
|----------|----|----|---|
| 2026-11-13 | Nov 2026 | Oct 2026 | 2025-05-01 |
| 2026-11-30 | Nov 2026 | Oct 2026 | 2025-05-01 |
| 2026-12-01 | Dec 2026 | Nov 2026 | 2025-06-01 |
| 2027-01-04 | Jan 2027 | Dec 2026 | 2025-07-01 |

### 7.2 Months, bill runs and period locks

| Months | Bill run | Period lock | Trust reconciliation |
|--------|----------|-------------|----------------------|
| H's month through M2 (17 months) | Completed. Invoices dated the last day of the month, sent on the 8th of the next month. | Locked | Done for every trust account, signed off by Victor Lund on the 10th of the next month |
| M1 | **In progress**, created on the first day of M0 at 09:00 local. No invoices issued from it. | Open | Done and signed off by Victor Lund on the 10th of M0, or on A if A is before the 10th |
| M0 | None | Open | None |

The M1 bill run contains one pre-bill for every open, billable matter with released,
unbilled time or expenses dated on or before the last day of M1. Pre-bills are sorted by
matter number and given states by position `i` (0-based) in that order:
`i mod 10` 0–3 → *attorney review*, 4–6 → *ready*, 7–9 → *pre-bill built*. Exception: the
showcase pre-bill S4 is always *attorney review*. Draft (unreleased) time is never in a
pre-bill; if A−1 falls in M1, the bill run shows a warning "Unreleased time in this period"
for it.

Payment of completed runs: invoices from runs before M2 are paid in full between 10 and 45
days after sending, except the invoices listed in 7.4. Invoices from the M2 run are paid
for 60% of them (first 60% by invoice number), the rest open.

#### 7.2.1 How the generator stores billing history (`aegis/demo/billing_history.py`)

- **Bill runs:** one CLOSED bill run per month from H's month through M2. Each is created on the
  1st of the next month at 09:00 local by Hannah Kerr and closed on the 8th at 10:00.
- **Pre-bills and invoices:** pre-bills are built with the same code as the app
  (`prebill_inputs_from_rows`, `build_prebill`) and stored FINALIZED. Invoices come from
  `invoice_rows`, one per payer for split matters, dated the last day of the month, issued two
  days after the run is created and SENT on the 8th (`EBILLING` for LEDES clients, `EMAIL`
  otherwise).
- **Invoice numbers:** assigned in one final pass in (invoice date, matter number, primary payer
  first) order, `INV-YY-NNNN` from 1001 per year. `invoice_number_counters` holds the last number
  of each year.
- **Time and expenses:** billed time and expenses are BILLED. Time and expenses dated in M1 and
  M0 stay RELEASED for the M1 run, except those taken by off-cycle invoices (7.4).
- **The M1 run (`aegis/demo/billing_current.py`):** one OPEN bill run, created by Hannah Kerr on
  the 1st of M0 at 09:00. Its pre-bills are built with the same code as the app and given states
  by position: in each group of ten, 0-3 attorney review, 4-6 ready, 7-9 pre-bill built; S4 is
  always attorney review. It has no invoices.
- **Period locks:** `accounting_periods` has one row per month from H's month through M0. The
  months H through M2 are locked by Eleanor Vance on the 10th of the next month at 17:00; M1 and
  M0 stay open. The locks are written last, after all other billing rows.

#### 7.2.2 E-billing (`aegis/demo/ebilling_history.py`)

- **Accepted submissions:** every SENT Harborline Mutual Insurance LEDES invoice of a completed run
  (H through M2) except the S8 invoice is submitted to the Simulated LEDES portal by Hannah Kerr
  at its sent instant and accepted 4 minutes later.
- **Showcase S8:** one Harborline invoice of the M2 run (a full-share invoice first) is submitted on
  A−6 at 16:40 and rejected on A−5 at 09:05 with "Rate 425.00 for timekeeper RH exceeds the
  guideline cap of 395.00." It is the only rejected submission.
- **The S8 line:** the Harborline caps lower every generated rate, so the generator sets the rate
  of one Ruth Hale fee line on that invoice to her standard 425.0000 (class PARTNER), as if billed
  before the cap was applied. Its amount and the invoice totals do not change. Only when no M2
  Harborline invoice has a Ruth Hale line is the first fee line of the chosen invoice given to her.
- **Decisions:** the stored LEDES text comes from the same writer as the LEDES download, and the
  status, reason and line results from `aegis.billing.ebilling.review_ledes`, the code the app runs.

### 7.3 Time and deadlines

| Item | Date | Detail |
|------|------|--------|
| Released time | Work days H to A−2 | Section 5.3 pattern. All entries dated A−2 or earlier are released. |
| Unreleased time, yesterday | A−1 (even if a weekend) | Every timekeeper: 3–6 draft entries, 180–420 minutes in total. |
| Unreleased time, today | A | Every timekeeper: 1–3 draft entries, 30–150 minutes in total. |
| Time Review suggestions | A | Every timekeeper: 3 suggestions (2 from simulated calendar events dated A, 1 from a filed email dated A). Eleanor Vance: 6. None accepted yet. |
| Deadline due today | A | Civil litigation: "Response to motion to compel due", assigned to Daniel Okafor, open. |
| Deadline in 3 days | First court day on or after A+3 | Employment: "Expert witness disclosure due", assigned to Priya Raman, open. |
| Deadline in 6 days | First court day on or after A+6 | Insurance defense: "Answer to amended complaint due", assigned to Samuel Brandt, open. |
| Other upcoming deadlines | Court days, A+7 to A+120 | 25 deadlines spread across open litigation, employment and insurance matters. |
| Past deadlines | H to A−1 | 120 deadlines, all marked complete on or before their due date. |
| Trial date (showcase S7) | First Monday on or after A+45 | Civil litigation matter; its dependent deadlines are computed from the trial date by the Sample rules (demo), which roll weekend dates to the next work day. |

#### 7.3.1 How the generator stores time (`aegis/demo/time_data.py`)

- **Guideline sets:** "Harborline Mutual Insurance" (`harborline_example()`) and "Firm standard"
  (`sales_demo_extras()`, WARN rules only).
- **Client billing settings:** one row per client. Harborline and its 4 insureds: 6 minutes up,
  `LEDES_1998B`, the Harborline set. 8 other clients (seeded choice among commercial and
  employment clients): 15 minutes up, 2 of them with a 15-minute minimum. Every other client:
  6 minutes up with "Firm standard".
- **Rate rules:** one FIRM rule per timekeeper (the standard rate of section 5.2, effective from
  H) and no other rules in the base data. Rate increases arrive with a later showcase.
- **Time entries:** source `DEMO`. Released entries (dated H to A−2) are released at 18:00 firm
  time on their date by the timekeeper and carry rate, amount, `rate_source` and `rounding`;
  `amount` is the amount for the final billable minutes (after guideline ADJUST results) at the
  final rate. Drafts (A−1 and A) carry billable minutes and the guideline preview only. The four
  showcase S4 entries are released with their BLOCK flags stored and the override reason
  "Released before the Harborline guideline update".
- **Suggestions and timer:** today's suggestions are `activity_signals` with status `OPEN`.
  Eleanor Vance has one RUNNING timer on one of her matters, started at 09:12 on A firm time
  (one hour before generation when generating earlier that day) with the narrative
  "Prepare for client strategy call".

#### 7.3.2 How the generator stores deadlines (`aegis/demo/deadline_history.py`)

- **Counts:** 3 fixed deadlines, 25 other open ones (A+7 to A+120), 120 past ones (H to A−1) and
  the 7 trial deadlines of S7, which come on top of those. All use matters that are open
  litigation matters (civil, employment, insurance) opened at least 45 days before A.
- **Court days:** the Sample rules (demo) court days are all days except weekends and the sample
  court holidays. Only the deadline due on A may fall on a non-court day; every other deadline
  (including all past and other upcoming ones) falls on a court day.
- **Fixed three:** "Response to motion to compel due" (due A, Daniel Okafor, civil), "Expert witness
  disclosure due" (first court day on or after A+3, Priya Raman, employment, manual, unverified)
  and "Answer to amended complaint due" (first court day on or after A+6, Samuel Brandt, insurance,
  on a matter that does not wall him off). The first and the third are `RULE` deadlines when a
  trigger event (`MOTION_SERVED`, subject "motion to compel", or `AMENDED_COMPLAINT_SERVED`, both
  in Bayview County Circuit Court) can produce exactly that date with the Sample rules (demo); the
  generator searches for the event date. The third can always be produced this way; the first
  is `MANUAL` with the same title when A is not a court day.
- **Others:** about a third are `RULE` (complaint, discovery or motion served) with their own
  trigger event and a date computed by the calculator; the rest are `MANUAL` with litigation
  titles. Past ones are all `COMPLETE`, completed on or before the due date by 17:00 firm time, and
  all `VERIFIED`. Of the 25 open ones, 5 stay `UNVERIFIED` and 1 is `DISPUTED` with a note.
- **People:** the deadline is calculated by an associate or paralegal on the matter team. A
  different user with `verify_deadlines` verifies it: usually the responsible attorney, sometimes
  a team associate. The verification is `CONFIRMED` with `checked_due_date` equal to the due date.
- **Write order:** deadlines are inserted `OPEN` and `UNVERIFIED`, then the verification rows (a
  database trigger sets the status), then the finished deadlines are updated to `COMPLETE`.
- **Showcase S7:** one other open civil litigation matter gets a `TRIAL_DATE` event on the first
  Monday on or after A+45 and the seven trial deadlines from `compute_deadlines`. Those due before
  A are `COMPLETE`; the rest are `VERIFIED`, except "Pretrial conference", which is overridden by
  hand to one court day later (override reason "Scheduling order set the conference one day
  later", one `OVERRIDE` row in `deadline_changes`) and stays `UNVERIFIED`.
- **Calendar:** every `OPEN` calendar suggestion dated A becomes a calendar event with the same
  owner, matter, title and start, lasting its measured minutes. About 30 more hearings, meetings
  and calls fall between A−14 and A+30 at work hours, including a hearing on the S7 pretrial
  conference date.
- **Sync log:** one `CREATE` row (provider `SIMULATED`) per deadline, trigger event and calendar
  event, logged at the instant the object was created.

#### 7.3.3 Portal and filed emails (`aegis/demo/portal_history.py`)

- **Portal accounts:** one per client, for its primary contact (who always has an `example.com`
  address), invited by Victor Lund. The client of the A−12 off-cycle invoice (showcase S9) and 8
  other clients (seeded choice among clients with sent invoices) are `ACTIVE`: invited on a work
  day between A−200 and A−30 and activated exactly one day later; the invitation link is used, so
  they keep no token hash. 3 more clients are `INVITED` between A−25 and A−3: a token hash is set,
  there is no activation and no activity. Only clients that existed before the invitation qualify.
- **Portal activity:** each active account has 2 to 4 visits on work days within the last 60 days
  (A−60 to A−1, after activation), at 09:00–16:59 firm time. A visit is a `SIGN_IN` followed by 1
  or 2 views: `VIEW_INVOICE` of one of the client's invoices sent before the visit, or
  `VIEW_TRUST_STATEMENT` of one of its matters with trust entries (`object_id` is the matter).
  `last_sign_in_at` is the latest sign-in.
- **Showcase S9:** the S9 account signs in on A−2 at 15:19 firm time and views the A−12 invoice
  at 15:20. It is the only view of that invoice, and the S9 account has no other activity on A−2.
- **No checkout payments** in the base data; they are started live in the demo.
- **Filed emails behind the suggestions:** every `OPEN` `EMAIL` activity signal dated A has one
  `filed_emails` row with `signal_id` set, on the signal's matter, filed by the signal's user at
  the signal's instant and sent 5 to 40 minutes earlier. The sender is the primary contact of the
  matter's client, the recipient the filing user. The subject is "Re: <topic> [<matter number>]".
  The plain-text body is built from fictional sentences to an exact word count, so that the filing
  estimate (6 minutes per started 250 words, 6 to 30) gives the signal's measured minutes rounded
  up to 6 and kept within 6 to 30; it matches the measured minutes exactly when they are 6, 12,
  18, 24 or 30. The Message-ID has the form `<demo-YYYYMMDD-NNNN@example.com>`.
- **Earlier filed emails:** 60 more on seeded work days from H to A−1, without a signal, each on a
  matter open that day and filed by a team member who is not walled off, 40 to 900 words, about a
  quarter with one attachment name and size (no contents).

### 7.4 Open invoices and payments

A/R ages by days since invoice date, buckets 0–30, 31–60, 61–90, 91–120, over 120.
These off-cycle invoices are generated at fixed offsets so every bucket always has one,
whatever A is. Their totals come from the entries and expenses they bill (target range
shown), never from a typed amount.

| Invoice date | Bucket | Target total | State |
|--------------|--------|--------------|-------|
| A−12 | 0–30 | $4,000–$6,000 | Open, unpaid; viewed in the client portal on A−2 at 15:20 local (showcase S9) |
| A−40 | 31–60 | $6,000–$9,000 | Partly paid: $3,000.00 received on A−20 |
| A−75 | 61–90 | $9,000–$13,000 | Open; client dispute opened on A−60, still open |
| A−105 | 91–120 | $2,000–$4,000 | Open; two reminders sent, on A−75 and A−45 |
| A−150 | over 120 | $1,000–$2,500 | Open; three reminders sent, on A−120, A−90, A−60 |

Each off-cycle invoice bills one hourly matter (no fee cap, no split payers, not a LEDES client,
not S4), chosen in a seeded order. It takes that matter's released, unbilled entries dated before
the invoice date, oldest first, until the fee total is inside the target range. It has no bill run
and no stored pre-bill, is issued at 15:00 and sent by email at 16:00 on its date, and is numbered
in date order together with the run invoices. Payments, reminders, the dispute and the portal view
are added with A/R (batch 6).

Other payment situations:

| Situation | Dates |
|-----------|-------|
| Late payment | One completed-run invoice paid in full 95 days after its invoice date |
| Returned payment | ACH payment of an invoice received A−52, returned (insufficient funds) on A−48; the invoice is open again and sits in its normal aging bucket |
| Credit | One $250.00 courtesy credit applied to a civil litigation invoice dated in M2 |

### 7.5 Trust history

- Deposits, applications, disbursements and refunds across the trust-holding matters for the
  whole window, posted by the trust rules in `docs/trust-rules.md`.
- Trust-holding open matters at A: the 8 evergreen-retainer matters, the 4 hybrid-retainer
  matters, 3 estate matters (one in the separate interest-bearing account), and the
  personal injury matter in settlement: 16 matters.
- Every past month reconciles to the cent across bank statement, trust journal and client
  ledgers (rule 14 of the trust rules). The generator produces a simulated bank statement
  per account per month to make this true.

#### 7.5.1 Settlement (`aegis/demo/settlement_history.py`)

- One `settlement_statements` row for showcase S10, on the personal injury matter that holds the
  $150,000.00 deposit from Cormorant Casualty Insurance Co. (`deposit_entry_id` is that entry).
- Lines come from `aegis.settlements.calc.build_statement`: fee 33.3333% = $49,999.95 (payee the
  firm), costs $2,418.60, Bayview Regional Clinic medical lien $6,200.00, client net $91,381.45.
- Prepared by the responsible attorney on A−2 and sent on A−1 at 10:00 firm-local time with a
  `signature_requests` row (`CLOSING_STATEMENT`, `SIMULATED`, status `SENT`, PDF from
  `aegis/settlements/pdf.py`). Not signed; no payout requests.
- Written the way the 0016 guards require: draft with its lines first, then the request, then SENT.

## 8. Showcase situations

The sales script relies on these. Each one must exist after every reset, for any anchor.

| # | Situation | Exact content |
|---|-----------|---------------|
| S1 | Matter at 94% of its fee cap | Linden Row Properties matter, fee cap $25,000.00. Billed plus released unbilled fees total exactly $23,500.00 at A. The generator thins the matter's generated time evenly to about $22,000.00 and adds 1 to 6 released entries in M1 and M0 that make up the exact remainder, so the meter shows billed plus unbilled fees. |
| S2 | Three retainers below minimum | Three evergreen-retainer matters (one civil litigation, one employment, one commercial), minimum $5,000.00, cleared balances $3,200.00, $1,850.00 and $640.00. |
| S3 | Uncleared deposit | Check for $7,500.00 received A−1 on the civil litigation matter whose retainer is $1,850.00; not cleared; expected cleared date A+4. |
| S4 | Pre-bill with guideline flags | Harborline matter in the M1 bill run, state *attorney review*, with 4 flagged entries: one block-billed narrative, one missing UTBMS task code, one entry over 480 minutes, one internal conference. |
| S5 | Disbursement waiting for second approval | $12,000.00 to a beneficiary from the estate matter held in the separate interest-bearing account (cleared balance $48,250.00), requested on A by Lucia Ferreira, waiting for approval; Ruth Hale may approve. |
| S6 | Conflict hit on a prospect | Prospect Corvane Freight LLC lists adverse party Pellmont Builders, Inc., which is a current commercial client; the conflict search shows the hit, unresolved. |
| S7 | Trial date whose move cascades deadlines | Civil litigation matter with the trial date in 7.3 and at least 5 dependent deadlines (witness list, exhibit list, motions in limine, jury instructions, pretrial conference) from the Sample rules (demo). |
| S8 | E-billing rejection for a rate cap | Harborline LEDES invoice from the M2 run, submitted A−6, rejected by the simulated portal on A−5: "Rate 425.00 for timekeeper RH exceeds the guideline cap of 395.00." |
| S9 | Client viewed an invoice in the portal | The A−12 invoice in 7.4. |
| S10 | Contingency settlement in progress | One personal injury matter: settlement deposit $150,000.00 received A−8 by wire, cleared A−8. Closing statement drafted: fee 33.3333% via `percent_of` = $49,999.95, costs $2,418.60, medical lien $6,200.00 (Bayview Regional Clinic, fictional), client net $91,381.45. Sent for client e-signature on A−1, not signed. No payouts yet. |

If a showcase conflicts with a general rule in this document, the showcase wins.

## 9. Simulators

None of these contacts any outside service. Each records what it would have done in a table
that the app can show.

| Service | Simulator | Behaviour |
|---------|-----------|-----------|
| Email | In-app outbox | Every message the app would send (invoices, reminders, trust notices, portal invites) is stored with recipients, subject, body and attachments, and shown in Settings → Outbox. Nothing is sent. |
| Payments | Simulated card/ACH checkout | The portal's Pay button opens a local checkout page. A payment waits as *pending* until the presenter chooses **Settle**, **Fail** or **Return** (in the checkout page or on the payment record). Settle posts the payment; Fail records a declined attempt; Return posts a returned-payment reversal. Card fees are recorded against operating. |
| E-signature | Simulated signing page | A local page shows the document with a **Sign** and a **Decline** button; the result is recorded with signer name and time. |
| Calendar sync | Simulated calendar view | Deadlines and events appear in an in-app calendar as if synced; changes are logged, not sent. |
| Court rules | Sample Westmark rule set | A local rule set for the two Westmark courts, labelled **Sample rules (demo)**. Never presented as real law. |
| Accounting sync | Simulated journal log | The QuickBooks Online/Xero summary sync writes the journal it would post to a log shown in the app. |
| E-billing portal | Simulated LEDES portal | Accepts or rejects submitted LEDES files by the client's guideline rules (rate caps, required codes); records the result and reason. |

## 10. Determinism

- The same seed and anchor produce identical data: every row, every ID, every amount.
- Default seed `2026`.
- Each generator module uses its own `random.Random` seeded from the string
  `f"{seed}:{module_name}"`, so adding a module does not change the data of others.
- IDs are UUIDv7 built deterministically from the record's simulated creation instant and
  random bits from the module's seeded generator.
- Only `generated_at` in the demo state (section 11) may differ between two runs.

## 11. Reset

Two ways to reset, running the same code:

- **Settings → Reset demo data** (all role keys). A dialog shows the current seed and
  anchor, with fields *Seed* (default 2026) and *Anchor date* (default today), and a
  **Reset** button.
- Command line: `python -m aegis demo reset [--seed N] [--anchor YYYY-MM-DD]`.
  Omitting `--seed` uses 2026. Omitting `--anchor` uses today in `America/New_York` when
  the command starts.

What reset does, in order, inside one database transaction:

1. Refuse with `DEMO_ONLY` unless `AEGIS_EDITION=demo` (command exit code 2).
2. Drop every schema the Aegis migrations create (all business tables, audit log, simulator
   tables, demo state) and recreate them by running all migrations to the latest one.
3. Run the generator with the seed and anchor.
4. Write the single-row demo state: `seed`, `anchor_date`, `generator_version`,
   `generated_at` (TIMESTAMPTZ), `scenario` (null after a plain reset).
5. Commit. If any step fails, everything rolls back and the previous data stays as it was;
   the error says which step failed.

After reset every signed-in session is ended and the app returns to the sign-in screen.
Settings → About shows "Demo data: seed 2026, anchor 13 Nov 2026, generated 13 Nov 2026
09:14" from the demo state.

- **Speed:** reset finishes in under 60 seconds on a Windows 11 machine with 4 cores, 8 GB RAM
  and an SSD. The generator may bulk-insert rows for speed, but the data must pass the same
  rules the services enforce, and audit rows are written for generated history.
- **Stale data:** if the app starts and the stored anchor is before today, the marker reads
  **Demo data from 13 Nov 2026** and Settings suggests a reset. Aegis never resets on its own,
  so a prospect's own changes are kept.
- **Guided scenarios:** each scenario starts from a known state: a reset with seed 2026 and
  anchor today, followed by that scenario's setup step, with `scenario` set to its name.

## 12. Guided tour (final batch)

- A short tour per role key.
- Scripted scenarios: run the month's bill run; release a day's time; clear a conflict and
  open a matter; move a trial date; reconcile trust; collect a payment through the portal.

## 13. What each feature batch adds

1. Generator code for its own tables, following sections 3–11.
2. The showcase situations for its feature (adding rows to section 8 in the same change).
3. Tests that the generated data passes the feature's own rules, for at least the default
   seed with two anchors: one early in a month and one on the last day of a month.
4. Tests that the same seed and anchor give identical data.
