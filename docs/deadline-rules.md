# Deadline rules enforced by Aegis

This document describes how Aegis tracks court deadlines: where a deadline comes from, how it
is calculated from a trigger event, what happens when a date moves, and how a second person
checks it. It is written for review by a lawyer before the deadline features are built.

The rule set in the demo is always labelled **"Sample rules (demo)"**. It is fictional and is
never presented as real law. Nothing here should be read as a statement of any court's actual
rules. Questions that depend on the jurisdiction are listed under "Open questions for a lawyer".

## Terms

| Term | Meaning in Aegis |
|------|------------------|
| Deadline | A date by which something must be done on a matter. |
| Trigger event | A dated event on a matter (such as service of a complaint) from which deadlines are calculated. |
| Rule set | A named set of rules that turns trigger events into deadlines. |
| Court day | A day on which the sample court is open: Monday to Friday, except sample court holidays. |
| Cascade | The recalculation of dependent deadlines when a trigger date moves. |
| Verification | A second person's independent check of a deadline's date. |

## Sources

**Rule 1. A deadline is `RULE` (calculated from a trigger event by the sample rule set) or
`MANUAL` (entered by a person). Every `RULE` deadline stores the rule set, rule, court, trigger
event, computed date and a plain-words explanation of the arithmetic.**
*Reason:* anyone looking at a date later must be able to see where it came from and redo the
sum by hand.

## Trigger events

**Rule 2. A trigger event is `TRIAL_DATE` (at most one per matter), `COMPLAINT_SERVED`,
`AMENDED_COMPLAINT_SERVED`, `MOTION_SERVED` (with a subject such as "motion to compel") or
`DISCOVERY_SERVED`; each has a court and a date.**
*Reason:* the court decides which rules apply, and a matter has only one trial date at a time.

## Counting

**Rule 3. Days are counted as calendar days or court days, and a computed date that is not a
court day rolls forward to the next court day.**
Court days are Monday to Friday except the sample court holidays listed below. A fixed-date
holiday on a Saturday is observed the Friday before; on a Sunday, the Monday after. Court-day
counting skips non-court days while counting; calendar counting counts every day and then rolls.
*Reason:* a deadline must never fall on a day the court is closed, and the explanation must show
each adjustment.

## Cascade

**Rule 4. Moving a trigger date recomputes every `OPEN` `RULE` deadline that depends on it,
after the user confirms a preview.**
The preview shows each deadline's old date and new date and which deadlines are kept. A
`COMPLETE` or `CANCELLED` deadline never moves. A deadline whose date was overridden by hand
keeps its date and is listed as kept. A deadline that would move into the past is flagged in the
preview. Every move is logged with old date, new date, who and when.
*Reason:* a changed trial date silently leaving old deadlines behind is the classic way to miss
one; nothing may move without the user seeing it.

## Overrides

**Rule 5. A person may set a `RULE` deadline to a date different from the computed one only with
a reason, and the computed date stays recorded.**
*Reason:* the firm may know of an order or agreement that the rules do not, and the difference
must stay visible.

## Second-person verification

**Rule 6. Every new or moved deadline starts `UNVERIFIED`; another person with
`verify_deadlines` checks it by entering the date they calculated independently.**
A match records `VERIFIED`. A different date records `DISPUTED` with a note. The person who
calculated a deadline can never verify it. Any later date change resets it to `UNVERIFIED`.
Verifications are kept forever.
*Reason:* a missed deadline is among the most serious errors a firm can make, and a second,
independent calculation catches arithmetic slips.

## Completion and cancellation

**Rule 7. An `OPEN` deadline becomes `COMPLETE` (who and when) or `CANCELLED` (with a reason);
neither goes back, and a closed deadline's date cannot change.**
*Reason:* the record of what was done, and when, must not be rewritten.

## Calendar

**Rule 8. The calendar shows deadlines, trigger events and calendar events (hearings, meetings,
calls) for the matters the user can see; walled users never see a walled matter's deadlines.**
*Reason:* an ethical wall must hide the matter everywhere, including from the calendar.

## Calendar sync simulator

**Rule 9. Every create, update or delete of a deadline, trigger event or calendar event is
written to a calendar sync log shown in the app; nothing is sent anywhere.**
See `docs/demo-edition.md` section 9.
*Reason:* the demo shows what an outside calendar would receive without connecting to one.

## Labelling

**Rule 10. The sample rule set is always shown as "Sample rules (demo)"; a real deployment would
load a licensed court rules service instead.**
*Reason:* nothing in the sample rules is a statement of any court's actual rules, and nobody
should rely on them as if it were.

## Sample rules (demo)

Rule set code `WM-SAMPLE-2026`, label "Sample rules (demo)".

Courts:

| Code | Name |
|------|------|
| WM_CIRCUIT_BAYVIEW | Bayview County Circuit Court |
| WM_DISTRICT | U.S. District Court for the District of Westmark |

Trigger types: `TRIAL_DATE`, `COMPLAINT_SERVED`, `AMENDED_COMPLAINT_SERVED`, `MOTION_SERVED`,
`DISCOVERY_SERVED`.

Offsets are in days; negative means before the trigger. Counting is `CALENDAR` unless marked
`COURT`. Citation labels are fictional.

### Trial date rules

| Rule code | Title | Bayview offset | Bayview citation | District offset | District citation |
|-----------|-------|---------------:|------------------|----------------:|-------------------|
| EXPERT_DISCLOSURE | Expert witness disclosure due | -90 | Sample Rule 26.4 | -90 | Sample L.R. 26.4 |
| DISCOVERY_CUTOFF | Discovery cutoff | -60 | Sample Rule 26.9 | -60 | Sample L.R. 26.9 |
| WITNESS_LIST | Witness list due | -30 | Sample Rule 16.2(a) | -28 | Sample L.R. 16.2(a) |
| EXHIBIT_LIST | Exhibit list due | -30 | Sample Rule 16.2(b) | -28 | Sample L.R. 16.2(b) |
| MOTIONS_IN_LIMINE | Motions in limine due | -21 | Sample Rule 16.3 | -14 | Sample L.R. 16.3 |
| PRETRIAL_CONFERENCE | Pretrial conference | -14 | Sample Rule 16.1 | -10 | Sample L.R. 16.1 |
| JURY_INSTRUCTIONS | Proposed jury instructions due | -7 | Sample Rule 51.1 | -7 | Sample L.R. 51.1 |

All trial date rules count `CALENDAR` days.

### Other trigger rules (both courts)

| Trigger | Rule code | Title | Offset |
|---------|-----------|-------|-------:|
| COMPLAINT_SERVED | ANSWER_DUE | Answer to complaint due | +21 |
| AMENDED_COMPLAINT_SERVED | ANSWER_AMENDED | Answer to amended complaint due | +14 |
| DISCOVERY_SERVED | DISCOVERY_RESPONSES | Discovery responses due | +30 |

### Motion response rule

`MOTION_SERVED` gives `RESPONSE_TO_MOTION`, titled "Response to {subject} due", where subject
is the event's subject, for example "motion to compel". Without a subject the title is
"Response to motion due".

| Court | Offset | Counting |
|-------|-------:|----------|
| WM_CIRCUIT_BAYVIEW | +14 | CALENDAR |
| WM_DISTRICT | +10 | COURT |

### Court days and holidays

Court days are Monday to Friday except these sample court holidays:

| Holiday | Date |
|---------|------|
| New Year's Day | Jan 1 |
| Martin Luther King Jr. Day | 3rd Monday of January |
| Memorial Day | last Monday of May |
| Independence Day | Jul 4 |
| Labor Day | 1st Monday of September |
| Thanksgiving | 4th Thursday of November, and the Friday after |
| Christmas Day | Dec 25 |

A fixed-date holiday on a Saturday is observed the Friday before; on a Sunday, the Monday after.

### Rolling

A computed date that is not a court day rolls forward to the next court day, for both counting
methods. `COURT` counting skips non-court days while counting.

## Open questions for a lawyer

- Does service by mail add days in Westmark, and if so how many for each kind of service?
- How far ahead of a deadline should reminders go out, and to whom?
- Should verification be required before a deadline is relied on (for example before it can be
  completed, or before it shows as confirmed on the calendar)?
- Should a deadline that would roll forward past a holiday instead roll backward when it is a
  "due before" date such as a filing cutoff?
