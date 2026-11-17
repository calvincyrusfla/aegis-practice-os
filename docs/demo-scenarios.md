# Demo scenarios: the presenter's scripts

Scripts for the sales presenter. Each one starts from the demo data described in
`docs/demo-edition.md` (showcase situations in section 8) and uses the screens and buttons as they
are labelled in the app. Every person, firm and client named here is invented.

Dates in the data are relative to the anchor date A (normally the day the data was generated).
"Yesterday" means A−1 and "this month" means the month containing A. Amounts and counts that come
from the generator (for example how many pre-bills are in the run) differ slightly from one
anchor to another; the fixed figures named in this document are the same for every anchor.

## Before the meeting

1. **Reset the data.** Sign in, then use **Settings → Reset demo data** (seed 2026, anchor date
   today) and press **Reset**. It takes under a minute and ends every session. If that tab is not
   in your build yet, run `python -m aegis demo reset` on the demo computer instead
   (`docs/demo-edition.md` section 11). Do this before every meeting, because most scenarios
   change the data.
2. **Check the date.** Sign-in shows "Demo data" in the title bar. If it reads **Demo data from**
   followed by an old date, the data is stale: reset again. Check the computer's clock and time
   zone too (the firm works in `America/New_York`); the "today" suggestions and deadlines follow
   the anchor date.
3. **Open two browser windows** side by side: one for the firm (staff) and one for the client
   (portal, signing page). Use a normal window for the firm and a private window for the client so
   the two sessions do not mix.
4. **Open the phone screen** at `/m/` in a narrow window if you will run scenario 8.
5. Keep this document open on a second screen. Do not open the Outbox or other screens you have
   not rehearsed.
6. **Order.** Scenarios 1 to 11 can be run in any order. The data changes as you go (see each
   reset note). If you repeat a scenario, reset first.

Sign-in: on the first screen choose **Sign in as** followed by the name. There is one button per
role, so only the person named on that button can be chosen. Nothing needs a password. To change
person, use **Sign out** (top right) and choose another button.

## 1. Run the month's bill run

**Sign in as:** Hannah Kerr (Billing Administrator).
**Start on:** Billing (left menu), tab **Bill runs**.

1. Under the run list, open the run that is **Open** (last month's run, created on the 1st of this
   month). The board opens with the columns **Pre-bills built**, **Attorney review** and **Ready to
   finalize**.
2. Point at the three columns and the count on each. A card shows the matter and its chips.
3. In **Attorney review**, find the Harborline Mutual Insurance card with flags and press
   **Review**. The panel shows four flagged entries (block billing, missing task code, over 480
   minutes, internal conference). Press **Close**.
4. On any card in **Pre-bills built**, press **Attorney →**, then on the same card press
   **Ready →**. The card moves to **Ready to finalize**. (The arrows on a card are named after the
   next column.)
5. Press **Finalize N ready** (N is the number of ready pre-bills). The dialog "Finalize N ready
   pre-bills?" lists each matter and the total. Press **Finalize N**.
6. The message "Issued invoices …" appears with **Open Invoices**. Press it.
7. In **Invoices**, select one invoice and press **View PDF**.
8. Select a Harborline invoice and press **Download LEDES**. Open the file to show the LEDES lines.
   Only invoices of clients billed by LEDES have this button.

**What the audience should notice:** every pre-bill is built for the firm, nobody retypes time; the
guideline flags are caught before the client sees them; one click turns the ready pre-bills into
numbered invoices and the LEDES file.

**Reset note:** the pre-bills you moved are now **Finalized**; the invoices exist with new
numbers, and the time on them is marked billed. **Settings → Reset demo data** restores the run
as it was.

**30-second version:** Billing → open the Open run → Review the Harborline card with the flags →
**Finalize N ready** → **Finalize N** → **Open Invoices** → **Download LEDES**.

## 2. Release a day's time

**Sign in as:** Daniel Okafor (Senior Associate).
**Start on:** My day.

1. On My day, point at **Running timer**, **Today**, and the **Yesterday** card: "Not released.
   Release them so they can be billed."
2. In the **Time Review** card press **Open Time Review** (or choose **Time review** in the left
   menu). The page lists today's suggestions: two from calendar events and one from a filed
   email.
3. Find the suggestion whose narrative begins "Review email from". It was made by an email filed
   to the matter. Press **Accept**. It becomes a draft entry.
4. On a calendar suggestion press **Edit**, change the minutes, then press **Accept**.
5. Press **Dismiss** on one suggestion that you do not want.
6. If a suggestion shows **Choose a matter**, pick the matter first; **Accept** is off until you
   do.
7. Press **File an email** to show how an email is filed to a matter by choosing one of the
   sample messages (optional).
8. Press **Release day**. If any draft shows a **BLOCK** flag, the dialog "Some entries are
   blocked" asks for a reason for each (at least 10 characters). Give one, or choose **Leave
   them as drafts**.
9. Go to Time. In the weekly grid the released entries read **Released**.

**What the audience should notice:** the timekeeper does not remember the day from scratch; the
filed email became a billable suggestion with a minutes estimate; nothing is billed until the
timekeeper accepts and releases it.

**Reset note:** the accepted entries are now drafts or released entries, and the dismissed
suggestion is gone. **Settings → Reset demo data** brings the three suggestions back.

**30-second version:** Time review → **Accept** the "Review email from" suggestion → **Edit** and
**Accept** a second one → **Release day**.

## 3. Clear a conflict and open a matter

**Sign in as:** Thomas Whitcombe (Partner).
**Start on:** Intake.

1. In the board, open the card **Corvane Freight LLC**. The number badge on the card is its open
   conflict hits.
2. Under **Conflict search** (it shows the existing result), find the hit for **Pellmont Builders,
   Inc.**, a current client. Say the kind aloud: it is the most serious kind, because the
   prospect's adverse party is a current client.
3. Press **Resolve**. In "Resolve hit" choose a resolution. For this walkthrough choose
   **Waived**, then fill **Consent given by** and **Consent date**. Choose **Cleared** instead
   if you want the shorter path: it asks only for a **Reason**.
4. Press **Resolve** (button of the dialog). The message "Hit resolved." appears. If other hits
   remain open, resolve them the same way.
5. In the **Engagement** card press **Send engagement letter** (it is off until every hit is
   resolved). The message says the letter is in **Settings → Outbox**.
6. Press **Engagement letter (PDF)** to show the letter.
7. Press **Open the signing page (the client's view)**. In the client window, type the client's
   full name in **Type your full name to sign** and press **Sign**.
8. Return to the firm window. The Engagement status reads signed (Completed).
9. Press **Open the matter**. The message "Matter … opened." appears with a link to the new
   matter.

**What the audience should notice:** the conflict was found by similarity as well as exact
name; the firm cannot send the letter until a person with the right permission records why the
hit does not block the work; the signature is recorded with name and time; the matter opens from
the intake, with nothing typed twice.

**Reset note:** Corvane Freight LLC becomes a client with a new matter, and the hit is marked
resolved. **Settings → Reset demo data** makes it a prospect with an unresolved hit again.

**30-second version:** Intake → **Corvane Freight LLC** → **Resolve** the Pellmont Builders hit →
**Send engagement letter** → **Open the signing page** → **Sign** → **Open the matter**.

## 4. Move a trial date

**Sign in as:** Thomas Whitcombe (Partner).
**Start on:** Calendar, tab **Month**.

1. Page forward to the month that holds the trial date (it falls on a Monday, six to seven
   weeks after today). Select the item marked **Trigger** titled "Trial date". The side panel
   shows the date, the matter and the type.
2. Open the **Deadlines** tab and show that the matter has seven trial deadlines (witness list,
   exhibit list, motions in limine, jury instructions, pretrial conference and others). Each
   deadline shows its rule ("Sample rules (demo)") and how the date was worked out.
   Return to the trigger.
3. Press **Move date**. The dialog "Move Trial date" shows the current date. Enter a **New
   date** one or two weeks later and press **Preview**.
4. The list "Deadlines affected by the move" shows each deadline with its change and any warning.
   Say that completed deadlines and deadlines set by hand keep their dates.
5. Press **Confirm move**. The message "Event moved to …" appears.
6. Open the **Deadlines** tab and turn on **Unverified only**. The moved deadlines are there, back
   to **Unverified**.
7. Open one moved deadline and point at **Where the date comes from** and **Date changes**.
8. Sign out and sign in as Eleanor Vance (Managing Partner). Open the same deadline (Calendar →
   **Deadlines** tab) and press **Verify**. In "Verify deadline", work out the date yourself
   from the trigger and the rule and type it into **Date you calculated**, then press **Verify**.
   The message "Deadline verified." appears.

**What the audience should notice:** one date changed and every dependent date changed with it;
the preview came before any change; every moved date needs a second person's check, and the
person who calculated it cannot be the one who verifies it.

**Reset note:** the trial date and its deadlines have new dates, with a log of the change.
**Settings → Reset demo data** restores the original date and the status of the deadlines.

**30-second version:** Calendar → select "Trial date" → **Move date** → **Preview** → **Confirm
move** → the Deadlines tab with **Unverified only** shows what to re-check → sign in as Eleanor
Vance and press **Verify**.

## 5. Reconcile trust

**Sign in as:** Victor Lund (Bookkeeper), then Eleanor Vance (Managing Partner) for the lock.
**Start on:** Trust, tab **Reconciliation**.

1. Under **Three-way reconciliation** each trust account lists its months. Open last month on
   **Hale & Whitcombe IOLTA**. It reads signed off.
2. Show the three totals that must agree: **Bank statement, adjusted**, **Trust journal**,
   **Client ledgers**, and the line **Difference**. It is zero.
3. Point at **Deposits in transit** and **Checks in transit**: money that the books have but the
   bank has not yet shown. They are part of why the adjusted bank figure equals the journal.
4. Scroll to **Bank statement lines** and the **Matched** column.
5. Press **Redo** to show that a signed reconciliation can be done again, then in the dialog
   "Redo this reconciliation?" press **Redo**. A new draft starts and the signed version stays on
   record. Press **Sign off** to finish it.
6. Sign out and sign in as Eleanor Vance. Open the same month and press **Lock month**.
   The dialog says no entries can be posted to a locked month. Give a reason and confirm. The
   page reads "This month is locked."
7. Optional: Trust → **Balances**, pick a matter and show that nothing can be posted into a
   locked month.

**What the audience should notice:** the three records agree to the cent; in-transit items are
listed, not hidden; a signed reconciliation is never overwritten; locking a month stops anyone
posting into it.

**Reset note:** the redo adds a second reconciliation for last month and the lock closes that
month. **Settings → Reset demo data** restores the original signed reconciliation and unlocks
the month.

**30-second version:** Trust → **Reconciliation** → open last month → show **Difference** at zero
and the in-transit lines → sign in as Eleanor Vance → **Lock month**.

## 6. Collect a payment through the portal

**Sign in as:** Hannah Kerr (Billing Administrator) in the firm window.
**Start on:** Settings, tab **Client portal**.

1. In the **Portal accounts** table find an account with an active status. The client that was
   billed twelve days ago has one (see scenario 7 for the "viewed" log). Press **Open as client**
   on its row. The portal opens in a new tab: use the client window.
2. In the client window, the portal shows **Invoices**. Select the open invoice and show its
   lines. Press **Download PDF**.
3. Press **Pay online**. The "Pay online" dialog lists **Open invoices** with **Balance** and
   **Amount**. Choose a **Payment method** (card or ACH) and note the **Processing fee**. The firm
   bears the fee; it does not reduce what the client is credited.
4. Press the pay button at the bottom of the dialog. The page now reads **Online payment** with a
   status of pending.
5. In the same page, as the presenter, press **Settle**. (This page only shows **Settle**,
   **Fail** and **Return** when the firm user is signed in, so the audience understands that the
   outcome is chosen by the presenter, not the client.) The status changes to settled.
6. Back in the firm window, open Billing → **Receivables**. The invoice is paid and its balance is
   zero.
7. In Settings → **Client portal**, open **Online payments** to show the payment and who decided.
8. Optional: press **Return** on the settled payment (a reason is requested). The invoice goes
   back to open.

**What the audience should notice:** the client sees only their own bills; the payment is applied
to the right invoice with no keying; the card fee is tracked against the firm's operating account,
never taken from the client's money; a returned payment reopens the invoice.

**Reset note:** the invoice is paid (or reopened, if you pressed **Return**), a portal payment
record and a receipt exist. **Settings → Reset demo data** restores the unpaid invoice.

**30-second version:** Settings → **Client portal** → **Open as client** → open invoice →
**Pay online** → pay → **Settle** → Billing → **Receivables**.

## 7. The S9 view: the client viewed the invoice

**Sign in as:** Hannah Kerr (Billing Administrator).
**Start on:** Billing, tab **Invoices**.

1. Find the unpaid invoice dated twelve days ago.
2. Say that the client viewed this invoice in the portal two days ago at 3:20 pm. In Settings →
   **Client portal**, open **Activity**: the newest row for that client reads as a sign-in at
   3:19 pm and a view of the invoice at 3:20 pm.
3. Say: "When the client says they never saw the bill, the firm can show when they did."

**What the audience should notice:** portal activity is recorded with time and item, and rows are
never edited.

**Reset note:** nothing changes in the data. **30-second version:** Settings → **Client portal** →
**Activity** → find the 3:20 pm view of the invoice.

## 8. Approve a trust disbursement on the phone (S5)

**Sign in as:** Thomas Whitcombe (Partner), on the phone screen `/m/`.
**Start on:** `/m/`, then choose **Sign in as Thomas Whitcombe**.

Ruth Hale (the estate's responsible attorney) may also approve, but the sign-in screen lists only
the first partner. Thomas Whitcombe has the same approval permission, and the app only refuses
the person who asked for the payment.

1. At the bottom of the phone screen choose **Approvals**.
2. The request waiting: **$12,000.00** from the estate matter, requested by **Lucia Ferreira**
   today, to a beneficiary. Point at the payee and purpose. It is over the $5,000.00 limit, so it
   needs a second person.
3. Press **Approve**, then confirm with **Approve** in the dialog. The message "Disbursement
   approved." appears. The request leaves the list.
4. Optional: press **Reject** on a different request and show that it asks for **A reason**.
5. Open the desktop app as Thomas Whitcombe and show Trust → **Balances**: the estate matter's
   balance fell by $12,000.00.

**What the audience should notice:** the person who requests a payment cannot approve it; the
same rules apply on the phone as at the desk; the approval posts to the ledger.

**Reset note:** the disbursement is posted and the estate's cleared balance drops from $48,250.00
to $36,250.00. **Settings → Reset demo data** restores the pending request.

**30-second version:** `/m/` → **Approvals** → **Approve** → **Approve**.

## 9. The closing statement (S10)

**Sign in as:** Eleanor Vance (Managing Partner).
**Start on:** Trust, tab **Settlements**.

1. In the list **Closing statements**, open the statement for the personal injury matter (gross
   $150,000.00). The page shows **Gross settlement**, **Sent for signature** and the lines table:
   fee $49,999.95 (33.3333%), costs $2,418.60, the Bayview Regional Clinic medical lien
   $6,200.00 and the client's net $91,381.45. The total of the lines equals the gross.
2. Say: "Until the client signs, no payout can name a line." Press **Open signing page**.
3. In the client window, type the client's full name and press **Sign**. Return to the firm
   window and reload the statement. Its status is Signed.
4. On the **Bayview Regional Clinic** line press **Pay out**. In the dialog "Pay out: Bayview
   Regional Clinic" choose the **Trust bank account**, change the **Amount** to **6,300.00** and
   press **Request payout**. The dialog refuses it: "That is more than the $6,200.00 left on
   this line."
5. Set the amount back to **6,200.00** and press **Request payout**. The message says the payout
   was requested and waits for approval (it is over $5,000.00).
6. Sign in as Thomas Whitcombe, open Trust → **Approvals**, and approve it. (Eleanor Vance made
   the request, so she cannot.)

**What the audience should notice:** the statement is locked once it is signed; a payout can
never exceed its line; large payouts need a second person; the client's net is not touched by
the lien payout.

**Reset note:** the statement is signed and the lien is paid; the trust balance drops by
$6,200.00. **Settings → Reset demo data** restores the unsigned statement.

**30-second version:** Trust → **Settlements** → open the statement → **Open signing page** →
**Sign** → **Pay out** on the lien → try 6,300.00 (refused) → 6,200.00.

## 10. The fee cap (S1)

**Sign in as:** Eleanor Vance (Managing Partner).
**Start on:** Billing, tab **Bill runs**.

1. Open the **Open** run. On the board, find the Linden Row Properties card. Its chip reads
   **Cap 94%**.
2. Press **Review**. The panel reads "Fee cap $25,000.00: 94%" and the warning "Fees have reached
   90% of the fee cap."
3. Say that the meter counts fees already billed plus released time not yet billed: $23,500.00
   of $25,000.00.
4. Open Matters, search for Linden Row Properties and open its matter. The details show **Fee
   cap** with $25,000.00.

**What the audience should notice:** the warning shows before the invoice goes out, not after the
cap is passed.

**Reset note:** nothing changes unless you move or finalize the pre-bill. **Settings → Reset demo
data** restores any change.

**30-second version:** Billing → open run → Linden Row card (**Cap 94%**) → **Review**.

## 11. Technician and branding

**Sign in as:** the demo technician at `/tech/` (the installer shows the generated username,
passphrase and authenticator secret once), plus Eleanor Vance in the firm window.
**Start on:** `/tech/`.

This scenario needs the technician screens. If `/tech/` is not in your build yet, skip it. The
button names below follow `docs/technician-and-branding.md`; check them on the screen once.

1. Sign in at `/tech/` with the username, passphrase and the 6-digit authenticator code.
2. Open **Settings → Technician → Branding**. Change the **App name**, **Primary colour** and
   **Accent colour**. A live preview shows the sign-in screen and the title bar as you type.
3. Enter a colour with poor contrast. The change is refused with the contrast message (the text
   on a colour must pass 4.5 to 1).
4. Save with a good colour. The firm's name replaces "Aegis" wherever users see it.
5. Say that no firm user, even the managing partner, can change branding or see the technician in
   any user list.
6. Try to open a matter or invoice: the technician has no client data.
7. Press to request a **support session**: give a reason and a length (the default is 4 hours).
8. In the firm window, as Eleanor Vance, find the request and approve it. The technician can now
   open client data read-only; a banner states when the session ends.
9. In the firm window, end the session. The technician loses access at once.

**What the audience should notice:** the vendor sees settings, not client data, until the managing
partner approves a timed, read-only session; everything the technician does is logged.

**Reset note:** the branding stays as saved unless you reset the demo data; **Settings → Reset
demo data** restores the default branding. Technician accounts stay.

**30-second version:** `/tech/` → **Settings → Technician → Branding** → change colours with the
live preview → request a support session → Eleanor Vance approves.

## If something goes wrong

- **A button is off (grey).** The person signed in lacks the permission. Check the name in the
  top bar and sign in as the person named in the script.
- **The data does not look like this script** (a different count, an old date, a scenario already
  played). Run **Settings → Reset demo data**, or `python -m aegis demo reset`, then start again.
  Never try to fix it by hand in front of the audience.
- **An error with the code `DEMO_ONLY`.** The computer is not in the demo edition. Set
  `AEGIS_EDITION=demo` and restart.
- **The portal or signing page does not open.** Your browser blocked the new tab. Allow pop-ups
  for the demo address, or copy the link from the button into the client window.
- **The pending payment never changes.** Press **Settle** in the checkout page only when the firm
  user is signed in on the same computer; the page refreshes every five seconds.
- **A deadline will not verify.** The person who calculated a deadline cannot verify it. Sign in as
  someone else.
- **You made a mistake mid-script.** Say "let me show that again", reset after the meeting
  and continue with a scenario that does not depend on it.
- **Nothing works.** Close the app and start it again. Aegis never resets by itself, so the data
  is as you left it.
