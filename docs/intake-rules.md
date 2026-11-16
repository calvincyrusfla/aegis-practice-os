# Intake rules enforced by Aegis

This document describes how Aegis takes a new matter from first contact to an open matter:
the prospect, the conflict search, the engagement letter and its e-signature. It is written
for review by a lawyer before the intake features are built. Each rule says what Aegis does
and why.

Aegis does not yet apply any specific jurisdiction's conflict or engagement rules. Where the
answer depends on the jurisdiction, it is listed under "Open questions for a lawyer" at the
end. Nothing here should be read as a statement of what any bar's rules require.

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Prospect | A person or organization the firm may take on, with a proposed matter. It becomes a client only when the matter is opened. |
| Intake | The record of a prospect, its proposed matter and its parties. |
| Party | Any person or organization connected to the proposed matter, with a role. |
| Conflict search | A run that compares every name on the intake with every party the firm knows. |
| Hit | One possible match found by a search. |
| Engagement letter | The letter that sets out the terms of the work, sent for signature. |

## Prospect lifecycle

**Rule 1. A prospect moves through fixed statuses: `DRAFT`, `CONFLICT_CHECK`, then `CLEARED`,
`WAIVED` or `DECLINED`, then `ENGAGEMENT_SENT`, `ENGAGED` and `OPENED`.**
`ENGAGED` means the letter is signed; `OPENED` means the matter exists. A declined prospect
keeps its record and its search history. `ENGAGEMENT_SENT` goes back to `CLEARED` or `WAIVED`
(whichever it was) when the letter is declined or voided. No other move is allowed.
*Reason:* the firm must be able to show, later, what it knew and decided before it took the
work, including for work it turned down.

## What an intake records

**Rule 2. An intake records the prospect, the proposed matter and every connected party.**
It holds:

- the prospect (person or organization) and contact details;
- the proposed matter: title, practice area, responsible attorney, and billing arrangement
  with its terms;
- every party connected to it with a role: adverse party, opposing counsel, related entity,
  insurer, co-defendant, witness;
- former names and aliases for the prospect and for each party.

*Reason:* a conflict search is only as good as the names it is given; aliases and former
names are where conflicts hide.

## Conflict search

**Rule 3. A search checks every name of the prospect and its parties against everything the
firm knows, by exact normalized name and by similarity.**
It searches all parties of the firm: clients, matter parties of open and closed matters,
related entities and prior prospects. Names are compared by normalized name
(`aegis_normalize_name`) and by similarity score. A hit records the matched name, the
existing role and matter, a score and a kind:

| Kind | Meaning |
|------|---------|
| `CURRENT_CLIENT_ADVERSE` | The prospect's adverse party is a current client. The most serious kind. |
| `FORMER_CLIENT_ADVERSE` | The adverse party is a former client. |
| `ADVERSE_IN_OTHER_MATTER` | The prospect or a party is adverse to the firm's client in another matter. |
| `SAME_PARTY_OTHER_SIDE` | The same party appears on the other side of another matter. |
| `NAME_SIMILAR` | Similar but not identical. For review only. |

*Reason:* matching only exact names misses spelling variants, and similarity alone buries
the serious hits; the kind lets the reviewer start with the worst.

**Rule 4. Every hit must be resolved before the engagement letter can be sent.**
A user with `manage_conflicts` resolves each hit as one of:

- `CLEARED`: not the same person or entity. A reason is required.
- `WAIVED`: informed written consent was obtained. Who consented and when are required.

A `CURRENT_CLIENT_ADVERSE` hit can only be waived, never cleared as a similar name, when the
normalized names are equal. Aegis refuses to send the letter while any hit is unresolved.
*Reason:* an unreviewed hit is the firm's blind spot; equal names on a current client are
presumed to be the same party until a lawyer obtains consent.

**Rule 5. Searches are kept, and a changed intake needs a new search.**
Each run is stored with its search terms, who ran it and when. Adding a party or a name
after the last search requires a new search before the letter is sent. The check is by
coverage of names, not by status: Aegis sends the letter only when the latest search's
stored terms include every current normalized name and alias of the prospect and of each
of its parties, whatever the prospect's status says. Removing a party leaves nothing
unsearched, so it does not need a new search. The contact person who signs for an
organization is not a searched name.
*Reason:* the record shows exactly what was checked, and a name that was never searched is
the same as no search.

## Engagement and e-signature

**Rule 6. The engagement letter is generated from the matter terms and sent for e-signature.**
It states the scope, the fee arrangement in plain words, the retainer and trust terms, the
billing frequency and termination. Signing moves the prospect to `ENGAGED`; declining
returns it to `CLEARED` or `WAIVED` with the reason.
*Reason:* the letter and the matter's billing terms must say the same thing, so one is
produced from the other.

**Rule 7. Opening the matter happens only from an `ENGAGED` prospect.**
Opening creates the client (if new), the matter with its number, team and parties, its
billing terms and, for retainers, the expected trust deposit. It links the prospect to the
matter and the status becomes `OPENED`. The conflict history stays attached to the matter.
*Reason:* no matter exists before a signed engagement, and the conflict record must outlive
the intake screen.

**Rule 8. In the demo edition a local e-signature simulator replaces the provider.**
See `docs/demo-edition.md` section 9. A local signing page shows the PDF with Sign and
Decline. The result records the signer's name, the time and "simulated" as the method.
Nothing leaves the computer. In a real deployment an e-signature provider replaces it.
*Reason:* the demo must work offline, and the simulated method keeps a demo signature from
being mistaken for a real one.

**Rule 9. In the demo edition an email outbox simulator replaces sending.**
Every message the app would send (engagement letters, invoices, reminders, trust notices,
portal invites) is stored with recipients, subject, body and attachments and shown in
Settings -> Outbox. Nothing is sent.
*Reason:* the demo makes no network calls, and the outbox lets a presenter show what a
client would receive.

## Ethical walls

**Rule 10. A matter opened from intake can be walled at opening, and walled users never see
the prospect, its parties or its hits.**
The wall (`ethical_walls`, see `docs/permissions.md`) applies to the intake as well as the
matter.
*Reason:* the conflict record can itself contain what the wall exists to protect.

## Open questions for a lawyer

1. **Retention of declined prospects.** How long should the firm keep the record and search
   history of a prospect it declined or that never engaged?
2. **Former-client conflicts.** Does a `FORMER_CLIENT_ADVERSE` hit need informed consent in
   Westmark, or only when the matters are substantially related?
3. **Waiver form.** What must the written consent contain, and must it be kept as a document
   in Aegis?
4. **Similarity threshold.** What score should count as a `NAME_SIMILAR` hit, so that review
   is useful without being overwhelming?
5. **Prospect confidentiality.** What duties apply to a declined prospect's information, and
   should it be hidden from other matters' teams?
6. **Letter contents.** Which terms must an engagement letter contain for each billing
   arrangement, including contingency and advance fees?
7. **Signature validity.** Which e-signature methods are acceptable for an engagement letter
   in Westmark?
8. **Anything missing.** Are there intake controls a reviewer would expect that are not in
   the rules above?
