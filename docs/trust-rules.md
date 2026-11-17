# Trust accounting rules enforced by Aegis

This document describes how Aegis handles client trust money. It is written for review by a
trust-accounting lawyer or CPA before the trust features are built. Each rule says what
Aegis does and why.

Aegis does not yet apply any specific state's rules. Where the answer depends on the
state, the rule says it is configurable, and the open point is listed under
"Questions for the reviewer" at the end. Nothing here should be read as a statement of
what any state's rules require.

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Trust bank account | A bank account the firm holds client money in. Type is *pooled interest-bearing (IOLTA)* or *separate interest-bearing* (for one client). |
| Trust journal | The list of every movement in and out of one trust bank account, in date order. |
| Client ledger | The movements for one client, kept per matter. A matter's balance is the sum of its ledger rows. |
| Cleared | The firm has confirmed the funds are final in the bank. Until then they are *uncleared*. |
| Available balance | Cleared balance of a matter minus amounts already committed (approved but not yet posted disbursements). |
| Movement | A deposit, transfer to operating (application to an invoice), disbursement, refund, transfer between matters, or reversal. |

## Ledger rules

**Rule 1. Every client's money is tracked per matter in a ledger that is never edited.**
Each movement is a new row in the client ledger for one matter and a matching row in the
trust journal for the bank account. Rows are never updated or deleted.
*Reason:* the ledger is the firm's evidence of whose money it holds; an editable ledger
proves nothing.

**Rule 2. A matter's trust balance can never go below zero.**
Aegis refuses any disbursement, application or transfer that would make the matter's
available balance negative (error `TRUST_OVERDRAFT`). One client's money is never used to
cover another client or another matter, even when the pooled bank account has enough.
*Reason:* a negative matter balance means another client's money was spent.

**Rule 3. Every journal row belongs to exactly one matter, and the journal always equals the
sum of the ledgers.**
Aegis posts the journal row and the ledger row in one database transaction; neither exists
without the other.
*Reason:* this is what makes the monthly three-way reconciliation possible.

## Deposits

**Rule 4. A deposit records the payor, method, reference, received date and cleared date.**
Method is one of check, ACH, card, wire or cash. The reference is the check number,
transaction ID or similar. The payor may differ from the client (for example an insurer or
a family member) and is recorded as given.
*Reason:* the firm must be able to show where each deposit came from.

**Rule 5. Uncleared funds show on the ledger but cannot be disbursed or applied.**
An uncleared deposit appears in the matter balance, marked *uncleared*, and is excluded
from the available balance. Any attempt to disburse or apply it fails with
`FUNDS_NOT_CLEARED`. A user marks a deposit cleared, recording the date; Aegis suggests an
expected cleared date from a hold period the firm sets per payment method. The default
hold periods are a firm setting, not a legal rule (see the questions).
*Reason:* spending a deposit that later bounces spends other clients' money.

**Rule 6. A returned deposit is recorded as a reversing entry.**
If a cleared deposit is returned by the bank, Aegis posts a reversal naming the original
deposit. If this would make the matter negative, Aegis still records the bank's action,
flags the matter as overdrawn, and alerts the bookkeeper and responsible attorney.
*Reason:* the ledger must match the bank, and the shortfall must be visible immediately so
the firm can cover it.

## Applying trust to invoices

**Rule 7. Trust can be applied to an invoice only when the matter's engagement allows it.**
The engagement record carries a setting "Trust may be applied to invoices" (yes / no /
only after client approval). Aegis refuses an application the setting does not allow.
*Reason:* the firm may take client money only under the terms the client agreed to.

**Rule 8. An application moves cleared money only, to the matter's own invoice only.**
The amount cannot exceed the matter's available balance or the invoice's open balance.
*Reason:* trust money may pay only fees and costs that the same client owes on the same
matter.

**Rule 9. The client gets a notice of each application.**
Aegis creates a notice for every application, stating the matter, invoice, amount, date
and remaining trust balance, and records when and how it was sent. The content and timing
of notices are configurable (see the questions).
*Reason:* the client must know when their money is taken for fees.

## Disbursements

**Rule 10. Disbursements above a firm-set threshold need a second approver.**
The firm sets the threshold amount. Below it, one authorised user may post the
disbursement. At or above it, the disbursement waits in *pending approval* until a second
authorised user approves it. Amounts in pending approval are committed and reduce the
available balance.
*Reason:* two people seeing a large payment out of trust prevents both mistakes and theft.

**Rule 11. Nobody approves their own disbursement.**
The approver must be a different user from the person who requested it. Aegis enforces
this; there is no override.
*Reason:* a second approval is worthless if it can be the same person.

**Rule 12. Card processing fees and bank fees are never taken from trust.**
When a client pays into trust by card, the full amount is credited to the client ledger and
the processing fee is charged to the firm's operating account. Bank service charges on the
trust account are recorded against the firm, never against a client ledger.
*Reason:* fees are the firm's cost, and taking them from trust reduces a client's money
without authority.

## Corrections

**Rule 13. Mistakes are corrected with a reversing entry that names the original.**
A reversal has the same amount with the opposite sign, the same matter and bank account,
a link to the original row, the user, the date and a required reason. The corrected entry
is then posted as a new row. If the original is dated in a locked month, the reversal is
dated in the current open month.
*Reason:* the history must show what happened, including the mistake.

## Monthly reconciliation

**Rule 14. Every month, each trust bank account gets a three-way reconciliation.**
Aegis compares, as of the last day of the month:
1. the bank statement balance, adjusted for outstanding deposits and outstanding checks;
2. the trust journal balance for that account;
3. the sum of all client ledger balances for that account.

All three must be equal to the cent.
*Reason:* agreement of all three is the standard proof that the firm holds exactly the
money its records say it holds for clients.

**Rule 15. Any difference blocks closing the month.**
The month cannot be locked while any trust account for that month is unreconciled or shows
a difference. Aegis lists each difference and the items that may explain it.
Aegis enforces this when a user locks a month: the lock is refused while any trust account
with activity in or before that month lacks a signed-off reconciliation for it.
*Reason:* a difference left until later becomes hard to trace.

**Rule 16. A named person signs off each reconciliation.**
The sign-off records the user, the date and time, and the three balances. A signed-off
reconciliation cannot be changed; if a later correction affects that month, a new
reconciliation is made and the earlier one is kept.
*Reason:* someone must be accountable for each month's result.

## Closing matters

**Rule 17. A matter cannot close while it holds trust money.**
Closing is refused while the matter's trust balance (cleared or uncleared) is not zero.
Remaining funds are first refunded to the client or disbursed as the client directs.
*Reason:* closed matters are not watched, so money left in them is forgotten.

**Rule 18. The client gets a final trust ledger when a matter closes.**
Aegis produces a final ledger statement listing every movement on the matter and the zero
closing balance.
*Reason:* the client should see how all of their money was handled.

## Contingency settlements (phase 2)

**Rule 19. Settlement funds are deposited to trust and follow the deposit rules.**
The settlement deposit is recorded against the matter like any deposit and cannot be paid
out until cleared.
*Reason:* settlement funds are client money until the split is final.

**Rule 20. A closing statement is prepared and signed by the client before payout.**
The statement shows the gross settlement, the fee and how it was calculated, each cost,
each lien or third-party payment, and the client's net amount. The client signs it
(e-signature or wet signature recorded in Aegis).
*Reason:* the client must agree to the split before money leaves trust.

**Rule 21. Settlement disbursements are checked against the signed closing statement.**
Each payout must match a line on the signed statement. Aegis refuses payouts that do not
match or that exceed the line, and rules 10 and 11 still apply.
*Reason:* the statement is only a protection if the payouts follow it.

### Closing statement detail

**Statement lines.** A closing statement has these lines, each with a description and an amount:

| Line kind | Meaning |
|-----------|---------|
| Gross settlement | The total settlement received. Exactly one. |
| Fee | The firm's fee: a percent of the gross (calculated with `percent_of`, rounded to the cent) or a fixed amount. |
| Cost | A cost the firm advanced and is repaid from the settlement. Any number. |
| Lien or other payee | A lien, third-party payment or other payee, with the payee's name. Any number. |
| Client net | Not entered; always calculated. |

**Statement statuses.** `DRAFT`, then `SENT` (sent for client e-signature as a signature
request with document kind `CLOSING_STATEMENT`), then `SIGNED`; or `VOID`. A `DRAFT` may be
sent or voided; a `SENT` statement is `SIGNED` when the client signs, or returned to `DRAFT`
or voided when the client declines. A `SIGNED` statement stays as it is; to change it, void it
and prepare a new one.
*Reason:* the client signs one exact version, and that version must not change afterwards.

**Client-net calculation.** Client net is the gross settlement minus the fee, minus every
cost, minus every lien or other payee. It must be at least 0; Aegis refuses to send a
statement whose client net is below 0. All amounts are in cents, so the figures add up exactly.
*Reason:* the client's share is whatever is left, and it cannot be negative.

**Lines are locked after DRAFT.** Lines can be added, changed or removed only while the
statement is `DRAFT`. Once it is `SENT`, `SIGNED` or `VOID`, the database refuses any change to
its lines.
*Reason:* what the client was shown and what the firm pays out must be the same lines.

**How payouts are checked.** A trust disbursement request for the matter that names a
statement line must name a line of a `SIGNED` statement of that matter (not a gross, client
net-only or void statement line, and not a line of a `DRAFT`, `SENT` or `VOID` statement). The
request amount, added to all other pending-approval and approved requests for the same line,
can never exceed the line amount. Rejected and cancelled requests do not count. One request
names one line. Rules 10 and 11 still apply to each request.
*Reason:* every payout traces to one line the client signed, and the sum paid on a line can
never pass what the client agreed to, even when requests are made at the same time.

**Worked example (demo showcase S10).** A personal injury matter settles for a gross of
$150,000.00, received by wire and cleared.

| Line | Calculation | Amount |
|------|-------------|-------:|
| Gross settlement | | $150,000.00 |
| Fee | 33.3333% of gross via `percent_of` | $49,999.95 |
| Costs | advanced costs | $2,418.60 |
| Medical lien | Bayview Regional Clinic (fictional) | $6,200.00 |
| Client net | 150,000.00 - 49,999.95 - 2,418.60 - 6,200.00 | $91,381.45 |

Until the client signs, no payout can name a line. After signing, a request of $6,200.00 to
Bayview Regional Clinic matches the lien line exactly. A second request of $0.01 for that line
is refused because the line is already used up; a request of $91,381.46 for the client's net
is refused because it is above the line.

## Bank account types

**Rule 22. Both pooled interest-bearing (IOLTA) and separate interest-bearing trust accounts
are supported.**
Each trust bank account has a type. A separate interest-bearing account belongs to one
client; interest earned is recorded to that client's ledger. For a pooled account, interest
handling follows the account's settings (see the questions).
*Reason:* firms use both kinds, and interest belongs to different parties in each.

## Questions for the reviewer

Please answer these for the first state (Florida is the likely first state) and say which
answers differ in other states you know of. Aegis will make each of these configurable per
firm until the answers are settled.

1. **Which rules apply first.** Which state's trust accounting rules should Aegis follow
   first, and which published rules, guides or audit checklists should we build against?
2. **Hold periods by payment method.** How long should Aegis treat funds as uncleared for a
   check, ACH, card payment and wire? Is "cleared" a fixed period, or confirmation from the
   bank?
3. **Notices for trust applications.** What must a notice to the client contain when trust
   is applied to an invoice, and how soon must it be sent? Is advance notice or consent
   required?
4. **Record retention.** How long must trust records (ledgers, journals, bank statements,
   reconciliations, notices) be kept after a matter closes or after the transaction?
5. **Flat fees paid in advance.** In that state, must a flat fee paid in advance be
   deposited to trust until earned, or may it go to operating on receipt? Does the
   engagement wording change this?
6. **Reconciliation sign-off.** Who may sign off a monthly reconciliation (a lawyer, any
   authorised person), how often is required, and what must be kept with it?
7. **Unidentified or unclaimed funds.** How should funds be handled when the firm cannot
   tell whose they are, or when a client cannot be found to receive a refund?
8. **Pooled-account interest.** Is the interest on a pooled (IOLTA) account paid to a state
   program by the bank, and does the firm need to record it?
9. **Anything missing.** Are there trust controls a reviewer or auditor would expect that
   are not in the rules above?
