# Accounts receivable rules enforced by Aegis

This document describes how Aegis handles money clients owe the firm: open balances, aging,
payments, credits, write-offs, reminders and disputes. It is written for review by a lawyer
or accountant before the A/R features are built on top of the schema (migration 0006). Each
rule says what Aegis does and why. Trust money is covered in `docs/trust-rules.md`; this
document only says where the two meet (Rule 5).

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Open item | An invoice that is `ISSUED` or `SENT` and is not a credit memo. |
| Open balance | Invoice total minus applications minus adjustments. |
| Payment | Money received from a payer client, recorded once, with a method and a receiving account. |
| Application | An amount of one payment assigned to one invoice. |
| Unapplied cash | The part of a payment not yet applied to any invoice. |
| Adjustment | A credit or write-off that reduces one invoice's open balance. |
| Credit memo | An invoice with negative totals that points to the invoice it credits. |

## Balances and aging

**Rule 1. The open balance is the invoice total minus its applications minus its adjustments.**
Only invoices that are `ISSUED` or `SENT` and are not credit memos are open items. `DRAFT`
and `VOID` invoices are never open. A credit memo reduces A/R as its own negative document
and is not an open item; it is never applied to or adjusted.
*Reason:* one formula, computed by the database function `aegis_invoice_balance`, so every
screen and report shows the same number.

**Rule 2. Aging counts days since the invoice date, in buckets 0-30, 31-60, 61-90, 91-120 and over 120.**
The demo and the reports use the invoice date, not the due date. An invoice with a balance
of 0 is not aged.
*Reason:* one fixed starting point makes the buckets comparable across invoices with
different payment terms.

## Payments

**Rule 3. A payment is recorded against a payer client and goes into an operating account.**
The method is `CHECK`, `ACH`, `WIRE`, `CARD` or `CASH`. A payment may be applied to that
payer's open invoices across matters. The part not applied stays on the payment as unapplied
cash and can be applied later. A payment can never be applied for more than its amount, and
only to invoices billed to the payer (`PAYER_MISMATCH`).
*Reason:* money received is a fact that should be recorded once, even when the firm has not
yet decided which invoices it pays.

**Rule 4. By default a payment is applied to the oldest invoice first; the user may choose amounts per invoice instead.**
Oldest means earliest invoice date, then invoice number. An application may be less than the
invoice's open balance (a part payment) but never more (`OVER_APPLIED_INVOICE`).
*Reason:* oldest first is the usual expectation and keeps aging honest, while some clients
name the invoice they are paying.

**Rule 5. Applying trust to an invoice creates a payment with method `TRUST`, linked to the trust ledger entry.**
Trust rules 7 to 9 govern the application itself. The payment records the trust account the
money came from and the trust entry it belongs to, one payment per entry. It can pay only
invoices of the matter the trust entry belongs to (`TRUST_MATTER_MISMATCH`). It is never
returned like a bounced payment; it is reversed through the trust ledger
(`TRUST_PAYMENT_RETURN`).
*Reason:* trust money has its own controls, and A/R must not be a way around them.

**Rule 6. A returned payment (bounced check, ACH return) is marked `RETURNED` on the return date, all its applications are reversed, and the invoices are open again in their original aging bucket.**
Each application gets a dated reversal row; nothing is deleted. Because aging uses the
invoice date (Rule 2), the invoices return to the bucket they would have been in had the
payment never been applied. A returned payment cannot receive new applications
(`PAYMENT_RETURNED`) and cannot be returned twice.
*Reason:* the books must show both that the money arrived and that it was taken back, with
the dates.

## Credits and write-offs

**Rule 7. A credit or write-off reduces one invoice's open balance and needs a reason code and a note.**
`CREDIT` is for courtesy and billing errors. `WRITE_OFF` is for small balances,
uncollectible amounts and settlements. Reason codes are `COURTESY`, `BILLING_ERROR`,
`SMALL_BALANCE`, `UNCOLLECTIBLE`, `SETTLEMENT` and `OTHER`. A write-off needs the
`write_off` permission; a credit needs `record_payments`. Neither can exceed the open
balance (`OVER_ADJUSTED`). When the client needs a separate document, a credit memo is used
instead.
*Reason:* reducing what a client owes is a decision with a reason and an owner, and write-offs
are the more sensitive action.

## Corrections and period lock

**Rule 8. Applications and adjustments are append-only; a mistake is corrected by a reversal, never by an edit.**
The database refuses updates and deletes (`APPLICATION_IMMUTABLE`, `ADJUSTMENT_IMMUTABLE`).
A reversal is a new row with the opposite amount that names the row it reverses, each row
reversed at most once. A payment row changes only from `RECEIVED` to `RETURNED`
(`PAYMENT_IMMUTABLE`).
*Reason:* the history of who applied what and when is the evidence behind every balance.

**Rule 9. Payments, applications, adjustments, reminders and dispute dates cannot fall in a locked period.**
This covers the payment received and returned dates, the application and adjustment dates,
the reminder sent date and the dispute opened and resolved dates (`PERIOD_LOCKED`). An
application or adjustment cannot be dated before the payment was received or before the
invoice date (`APPLIED_TOO_EARLY`).
*Reason:* a closed month must not change after it has been reported.

## Reminders and disputes

**Rule 10. Payment reminders go out at three levels, once per level per invoice, and stop while a dispute is open or once the invoice is paid.**
The firm defaults are level 1 at 15 days overdue, level 2 at 45 and level 3 at 75, counted
from the due date. The channel is email, portal or print. The database refuses a reminder
for an invoice with a balance of 0 (`INVOICE_PAID`) or an open dispute
(`INVOICE_DISPUTED`).
*Reason:* chasing a client for an amount they have paid or are disputing damages the
relationship and may be improper.

**Rule 11. An invoice has at most one open dispute; it pauses reminders, is shown on the invoice and in aging, and is resolved with a note.**
Resolving a dispute needs a resolution note and a resolved date not before the opened date.
After it is resolved, a new dispute may be opened. A dispute does not change the balance;
a credit or write-off does.
*Reason:* the firm needs to see at a glance which unpaid invoices are contested and why.

## Concurrency

**Rule 12. Two users applying money to the same invoice at the same time can never over-apply it.**
The database locks the invoice row (and the payment row) before checking the balance, so
the second application waits and is then checked against the balance the first one left.
The same lock protects adjustments.
*Reason:* the checks in Rules 3, 4 and 7 are only true if they cannot race.

## Open questions for a lawyer or accountant

Aegis does not yet apply any specific state's or firm-policy answer to these. Please answer
them and say which answers differ by state.

1. **Late fees and interest.** May the firm charge interest or late fees on overdue
   invoices? What must the engagement letter say, and what limits apply?
2. **Unapplied cash and overpayments.** How long may unapplied cash stay on a payment? When
   a client overpays, must the firm refund it, and when does unclaimed money have to be
   reported to the state?
3. **Payments that belong in trust.** If a client pays an advance or a cost deposit to
   operating by mistake, what must the firm do, and how soon?
4. **Write-off approval.** Should write-offs above an amount need a second approver, and is
   a settlement write-off a reportable event for the client?
5. **Returned payments and trust.** When a trust-funded payment is questioned, what must be
   recorded, and who must be told?
6. **Aging basis.** Is invoice date acceptable for aging and collection reports, or do
   auditors expect due date?
7. **Reminder content and timing.** Are the default levels and days acceptable, and are
   there rules about wording, frequency or contact with represented or disputing clients?
8. **Disputes.** Are fee disputes subject to a mandatory process (for example bar
   arbitration) that should pause collection beyond what Rule 11 does?
9. **Record retention.** How long must payment, application, adjustment, reminder and
   dispute records be kept?
10. **Anything missing.** Are there A/R controls a reviewer or auditor would expect that are
    not in the rules above?
