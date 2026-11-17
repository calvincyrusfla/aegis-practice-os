# Portal, online payment, email filing and mobile rules enforced by Aegis

This document describes the client portal, online payments, filing of emails to matters and
the mobile companion. It is written for review by a lawyer before these features are built.
Each rule says what Aegis does and why. Trust statements are covered in
`docs/trust-rules.md`, A/R payments in `docs/ar-rules.md`, and the simulators in
`docs/demo-edition.md` section 9.

Aegis does not yet apply any specific jurisdiction's rules. Where the answer depends on the
jurisdiction, it is listed under "Open questions for a lawyer" at the end.

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Client contact | A person at a client with a name and an email address (`client_contacts`). |
| Portal account | The sign-in of one client contact to the client portal. |
| Invitation | An outbox message with a one-time link that lets a contact set up a portal account. |
| Portal activity | The log of what a portal user did: sign-in, view, download, payment start. |
| Checkout payment | An online payment started in the portal, pending until it is settled, failed or returned. |
| Filed email | An email stored against a matter. |

## Portal accounts and invitations

**Rule 1. Only a client contact with an email address can get a portal account, and only by invitation.**
A user with `record_payments` invites the contact. Nobody can register on their own.
*Reason:* the firm decides who may see a client's records.

**Rule 2. The invitation is an outbox message with a one-time link that expires and works once.**
In the demo edition nothing is sent; the message is shown in Settings -> Outbox
(`docs/intake-rules.md` Rule 9). Inviting again voids the earlier link.
*Reason:* a link in an email must not stay usable forever.

**Rule 3. A portal account belongs to one client contact and one client, and the firm can disable it at any time.**
A disabled account cannot sign in; its activity stays on record. Changing or removing the
contact's email address disables the account until it is invited again.
*Reason:* access must end when the firm or the client says it should.

## What a portal user can see and do

**Rule 4. A portal user sees only their own client's invoices (open and paid, with PDFs), payments, and trust statements for that client's matters.**
A trust statement shows deposits, disbursements and the balance as of a date for one matter.
Draft, void and credit-memo handling follows the invoice status shown to the firm: `DRAFT`
and `VOID` invoices are never shown.
*Reason:* the client may see what they were billed and what was done with their money.

**Rule 5. A portal user never sees time entries before billing, other clients, notes or firm-only fields.**
Every portal query is limited to the account's own client in the database, not only in the
page. Matters behind an ethical wall for the responsible users are still shown to the client
whose matter it is, but without internal notes.
*Reason:* the portal shows the client its own records and nothing about the firm's work in progress or other clients.

**Rule 6. A portal user can pay open invoices online and download their own PDFs; nothing else can be changed.**
The portal cannot edit invoices, balances, contact data or trust records.
*Reason:* the client's view must not be a way to alter the books.

## Portal activity

**Rule 7. Every portal sign-in, view, download and payment start is logged with the contact, the item and the time.**
The firm sees the log on the invoice and on the client (for example "viewed invoice X on A-2
at 15:20", demo showcase S9). Portal activity rows are never edited or deleted.
*Reason:* the firm can show when a client was given a bill or a statement.

## Online payments

**Rule 8. Pay opens a checkout for chosen open invoices of the client, and the checkout is PENDING until the presenter chooses Settle, Fail or Return.**
In the demo edition this is a local simulated card or ACH page; nothing leaves the computer.
The method is `CARD` or `ACH`. The amount of each invoice cannot be more than its open balance.
*Reason:* the demo must show every outcome of a payment without a payment provider.

**Rule 9. Settle posts an A/R payment, Fail records a declined attempt and posts nothing, and Return is possible only after Settle.**
Settle records a payment (`docs/ar-rules.md` Rule 3) for the payer client and applies it to the
chosen invoices. Fail leaves balances untouched. Return uses the normal returned-payment
process (`docs/ar-rules.md` Rule 6), so applications are reversed and invoices are open again.
A checkout is settled, failed or returned at most once.
*Reason:* the portal payment must have exactly the same effect on the books as any other payment.

**Rule 10. The card fee is 2.9% of the amount plus $0.30; the ACH fee is 0.8% of the amount, capped at $5.00.**
Fees are rounded to the cent. The firm bears the fee: it is recorded against the operating
account and never reduces what the client is credited.
*Reason:* the client's payment must credit the invoice in full, in line with the rule that fees are never taken from client money (`docs/trust-rules.md` Rule 12).

**Rule 11. Online payments go to operating, never to trust.**
A client who wants to fund a retainer pays by another route and the firm deposits it under
the trust rules.
*Reason:* trust deposits need payor, method and clearing records the portal does not collect.

## Email filing

**Rule 12. A user with `record_time` files an email to a matter by uploading an .eml file; in the demo edition a simulated "file from inbox" does the same.**
The user must be able to see the matter (ethical walls apply).
*Reason:* correspondence belongs in the matter record, filed by someone accountable.

**Rule 13. Aegis suggests the matter in this order: a matter number in the subject (for example "[2025-0003-003]"), then sender or recipient addresses that belong to the matter's client contacts or parties, then client names in the subject.**
The user confirms or changes the matter before filing. A suggestion is never filed without
confirmation.
*Reason:* the matter number is the most precise signal and a client name the least.

**Rule 14. Filing stores the headers, the plain-text body and the attachment names and sizes.**
Attachment contents are not stored. The stored email is never edited.
*Reason:* the record shows what was sent and received without turning Aegis into a file store.

**Rule 15. Filing creates an EMAIL activity signal for the filing user, which Time Review shows as a suggestion.**
The narrative is "Review email from <sender> re: <subject>". Minutes are estimated from the
body length at 6 minutes per 250 words, at least 6 and at most 30. It is only a suggestion:
nothing becomes a time entry until the user accepts it.
*Reason:* filing is often the only trace of time spent, but the timekeeper decides what is billed.

## Mobile companion

**Rule 16. The mobile companion offers phone-sized screens to a signed-in firm user: a running timer and quick time entry, today's entries, and approvals.**
Approvals are trust disbursement approvals, shown only to users with `trust_approve_disbursement`.
*Reason:* timekeepers record time when it happens, and approvers should not wait for a desk.

**Rule 17. The mobile companion uses the same API and the same permissions as the desktop app.**
Nobody can do on the phone what they cannot do at the desk, and the rule that nobody approves
their own disbursement (`docs/trust-rules.md` Rule 11) applies unchanged.
*Reason:* a second set of rules would be a way around the first.

## Open questions for a lawyer

1. **Card fees.** May the firm pass card or ACH fees on to clients in Westmark, and what must
   the engagement letter say?
2. **Retention of filed emails.** How long must filed emails and attachment names be kept
   after a matter closes?
3. **Portal activity.** How long should portal activity be kept, and may the client see it?
4. **Portal access.** Is an emailed one-time link enough to identify a client contact, or is
   stronger verification expected?
5. **Disputed or returned online payments.** Are there notice duties to the client when an
   online payment fails or is returned?
6. **Email privacy.** Do emails from or to third parties need special handling when filed?
7. **Mobile approvals.** Is approving a trust disbursement from a phone acceptable?
8. **Anything missing.** Are there portal or payment controls a reviewer would expect that are
   not in the rules above?
