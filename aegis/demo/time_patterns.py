"""Demo time patterns: daily work plans, narratives with UTBMS codes and Time Review suggestions.

Pure Python (docs/demo-edition.md sections 5.3, 6 and 7.3): no database. Batch 4b writes these
plans into the time tables.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from aegis.demo.dates import DemoCalendar, local_instant, month_end, work_days

CIVIL = "General civil litigation"
COMMERCIAL = "Commercial transactions"
ESTATE = "Estate and probate"
EMPLOYMENT = "Employment"
INSURANCE = "Insurance defense"
INJURY = "Personal injury"
PRO_BONO = "Pro bono"

CODED_AREAS = frozenset({CIVIL, EMPLOYMENT, INSURANCE, INJURY})
SHOWCASE_S4 = "S4"
TRAVEL_PROBABILITY = 0.02
ODD_PAIR_PROBABILITY = 0.3


@dataclass(frozen=True)
class TimekeeperInfo:
    key: str  # LEDES initials, e.g. 'EV'
    role_key: str  # MANAGING_PARTNER, PARTNER, OF_COUNSEL, ASSOCIATE, PARALEGAL, LAW_CLERK


@dataclass(frozen=True)
class MatterInfo:
    key: str  # matter number
    practice_area: str
    billing_arrangement: str
    opened: date
    closed: date | None
    team: tuple[str, ...]  # timekeeper keys working on it (responsible attorney first)


@dataclass(frozen=True)
class EntryPlan:
    timekeeper: str
    matter: str
    entry_date: date
    minutes: int
    narrative: str
    task_code: str | None
    activity_code: str | None
    is_billable: bool
    is_travel: bool
    released: bool
    showcase: str | None = None


@dataclass(frozen=True)
class SuggestionPlan:
    timekeeper: str
    matter: str
    source: str  # 'CALENDAR' | 'EMAIL'
    occurred_at: datetime
    measured_minutes: int
    title: str
    suggested_narrative: str
    suggested_task_code: str | None
    suggested_activity_code: str | None


@dataclass(frozen=True)
class DayPattern:
    """Section 5.3: entries per day, total minutes per day, non-billable share in percent."""

    entries: tuple[int, int]
    minutes: tuple[int, int]
    non_billable_pct: tuple[int, int]
    weekdays: frozenset[int] | None = None  # Monday = 0; None means every work day


PATTERNS: dict[str, DayPattern] = {
    "MANAGING_PARTNER": DayPattern((3, 7), (300, 480), (10, 20)),
    "PARTNER": DayPattern((3, 7), (300, 480), (10, 20)),
    "OF_COUNSEL": DayPattern((2, 4), (120, 300), (5, 10), frozenset({1, 2, 3})),
    "ASSOCIATE": DayPattern((4, 8), (360, 540), (5, 15)),
    "PARALEGAL": DayPattern((4, 8), (300, 450), (10, 20)),
    "LAW_CLERK": DayPattern((2, 5), (180, 300), (20, 30), frozenset({0, 2, 4})),
}

# Section 7.3 drafts: (entries, total minutes).
DRAFTS_YESTERDAY = ((3, 6), (180, 420))
DRAFTS_TODAY = ((1, 3), (30, 150))

Template = tuple[str, str | None, str | None]

INITIALS = "ABCDEGHJKLMNPRSTW"
SURNAMES = (
    "Okonkwo", "Gallard", "Thistlewood", "Marrow", "Quenby", "Ardell", "Fenwick", "Halloran",
    "Pruett", "Lindqvist", "Strand", "Kesterson", "Morrow", "Blakeney", "Corwin", "Delacroix",
    "Ellery", "Farrant", "Gilroy", "Harwell", "Ivers", "Jessop", "Kincaid", "Lowther",
)
COMPANIES = (
    "Dunmore Logistics", "Cobalt Ridge Supply", "Westmark Fabrication", "Tidewater Grain Co.",
    "Brightwell Staffing", "Larkspur Holdings", "Penrose Electric", "Kestrel Marine Services",
)

_LITIGATION_COMMON: tuple[Template, ...] = (
    ("Interview fact witness {witness} about the events at issue to confirm the timeline alleged "
     "in the complaint", "L110", "A108"),
    ("Research Westmark case law on the economic loss rule to assess whether the negligence count "
     "survives", "L120", "A102"),
    ("Prepare case assessment memorandum weighing litigation risk against early resolution",
     "L120", "A103"),
    ("Analyze opposing party's initial disclosures to identify witnesses not yet interviewed",
     "L120", "A104"),
    ("Retain damages expert {expert} and define the scope of the expert's assignment", "L130", "A108"),
    ("Review draft report from expert {expert} to test its assumptions against the produced records",
     "L130", "A104"),
    ("Prepare mediation position statement setting out the client's damages model", "L160", "A103"),
    ("Telephone conference with opposing counsel {counsel} on a possible settlement framework",
     "L160", "A107"),
    ("Draft answer and affirmative defenses to the complaint to meet the responsive pleading deadline",
     "L210", "A103"),
    ("Revise amended complaint to add the breach of warranty count supported by the new invoices",
     "L210", "A103"),
    ("Prepare joint case management report required by the scheduling order", "L230", "A103"),
    ("Attend scheduling conference before the Bayview County Circuit Court to set discovery deadlines",
     "L230", "A109"),
    ("Draft motion for summary judgment on the statute of limitations defense", "L240", "A103"),
    ("Research the summary judgment standard on causation to support the opposition brief",
     "L240", "A102"),
    ("Draft motion to extend the expert disclosure deadline because the records arrived late",
     "L250", "A103"),
    ("Draft second set of interrogatories to {company} seeking its maintenance records",
     "L310", "A103"),
    ("Review responses to requests for admission from {company} to identify facts now undisputed",
     "L310", "A104"),
    ("Organize client documents for production and apply the agreed Bates numbering", "L320", "A110"),
    ("Review documents produced by {company} for references to the disputed change orders",
     "L320", "A104"),
    ("Prepare outline for the deposition of {witness} covering the inspection reports", "L330", "A101"),
    ("Attend deposition of {witness} to examine the witness on the inspection reports", "L330", "A109"),
    ("Draft motion to compel complete answers to the first set of interrogatories", "L350", "A103"),
    ("Prepare witness {witness} for trial testimony on the project timeline", "L410", "A101"),
    ("Draft motion in limine to exclude evidence of the unrelated prior claim", "L430", "A103"),
    ("Prepare trial exhibit list and cross-check each exhibit against the produced documents",
     "L440", "A110"),
    ("Report to client {person} on the court's ruling on the motion to dismiss and the next steps",
     "L190", "A106"),
)

_TRAVEL: tuple[Template, ...] = (
    ("Travel to/from Bayview County Circuit Court for the scheduling conference", "L230", "A111"),
    ("Travel to/from opposing counsel's office for the deposition of {witness}", "L330", "A111"),
    ("Travel to/from {company} offices to inspect the damaged equipment", "L110", "A111"),
    ("Travel to/from the U.S. District Court for the District of Westmark for the motion hearing",
     "L240", "A111"),
)

TEMPLATES: dict[str, tuple[Template, ...]] = {
    CIVIL: _LITIGATION_COMMON + (
        ("Plan discovery assignments with the paralegal team so the document review finishes before "
         "the cutoff", "L310", "A105"),
        ("Draft lien foreclosure count after confirming the construction lien was recorded on time",
         "L210", "A103"),
        ("Analyze the contract indemnity clause to decide whether to tender the claim to {company}",
         "L120", "A104"),
    ),
    EMPLOYMENT: _LITIGATION_COMMON + (
        ("Review personnel records for {person} to test the stated reason for termination",
         "L110", "A104"),
        ("Draft position statement to the Westmark Human Rights Commission on the discrimination charge",
         "L210", "A103"),
        ("Research Westmark wage and hour law on overtime exemptions for the shift supervisors",
         "L120", "A102"),
        ("Analyze payroll data to calculate exposure on the unpaid overtime claim", "L120", "A104"),
        ("Draft confidential settlement and release agreement for the separating employee",
         "L160", "A103"),
        ("Advise human resources director {person} on preserving the personnel records",
         "L110", "A106"),
    ),
    INSURANCE: _LITIGATION_COMMON + (
        ("Prepare initial case analysis report for the Harborline claims professional on liability "
         "and exposure", "L120", "A103"),
        ("Review Harborline claim notes to build the chronology of the loss", "L110", "A104"),
        ("Report to Harborline claims adjuster {person} on the insured's deposition and its effect on "
         "the reserve", "L190", "A108"),
        ("Analyze the additional insured endorsement to advise the carrier on tender of defense",
         "L120", "A104"),
        ("Prepare defense budget through mediation as required by the Harborline guidelines",
         "L120", "A101"),
        ("Interview the insured's site manager {witness} about the maintenance log for the loading dock",
         "L110", "A108"),
    ),
    INJURY: _LITIGATION_COMMON + (
        ("Review medical records from Bayview Regional Clinic to document the course of treatment",
         "L110", "A104"),
        ("Prepare demand package for the liability carrier summarizing injuries and medical expenses",
         "L160", "A103"),
        ("Calculate medical lien amounts to state the client's net recovery under the settlement offer",
         "L160", "A104"),
        ("Meet with client to explain the settlement offer and the fee under the contingency agreement",
         "L160", "A106"),
        ("Request the accident report and photographs from the Bayview County Sheriff's Office",
         "L110", "A108"),
        ("Analyze comparative fault exposure based on the intersection camera footage", "L120", "A104"),
    ),
    COMMERCIAL: tuple(
        (text, None, None)
        for text in (
            "Draft asset purchase agreement schedules listing the assumed contracts",
            "Revise the indemnification article of the purchase agreement after the buyer's markup",
            "Review title commitment for the warehouse parcel to clear exceptions before closing",
            "Prepare closing checklist for the asset purchase so each deliverable has an owner",
            "Negotiate the rent escalation clause with landlord's counsel {counsel} for the lease renewal",
            "Draft vendor supply agreement with {company} setting delivery and acceptance terms",
            "Review the lender's loan commitment to confirm the covenants match the term sheet",
            "Draft secretary's certificate and board resolutions approving the credit facility",
            "Prepare joint venture operating agreement allocating the capital contributions",
            "Research Westmark bulk sales requirements that may apply to the asset transfer",
            "Draft articles of organization for the new Westmark limited liability company",
            "Prepare operating agreement for the new company with the members' voting thresholds",
            "Review the target's material contracts for change of control consent requirements",
            "Draft disclosure schedules for the seller's representations on pending claims",
            "Revise nondisclosure agreement with {company} to narrow the definition of confidential "
            "information",
            "Prepare lien search summary for the target to identify existing secured creditors",
            "Draft assignment and assumption agreement for the transferred customer contracts",
            "Advise chief financial officer {person} on the working capital adjustment mechanism",
            "Draft promissory note and security agreement for the seller financing",
            "Review the landlord's estoppel certificate to confirm the lease has no defaults",
            "Prepare signature packets for the closing so the parties can sign remotely",
            "Draft memorandum on the client's options to terminate the distribution agreement with "
            "{company}",
            "Revise the limitation of liability in the master services agreement after the counterparty's "
            "comments",
            "Telephone conference with {counsel}, counsel for {company}, on open points in the supply "
            "agreement",
            "Prepare certificate of amendment for filing with the Westmark Secretary of State after "
            "closing",
            "Review annual report requirements for the client's subsidiaries to avoid administrative "
            "dissolution",
        )
    ),
    ESTATE: tuple(
        (text, None, None)
        for text in (
            "Draft petition for probate and appointment of the personal representative",
            "Prepare inventory of estate assets from the bank and brokerage statements",
            "Draft notice to creditors for publication as required by the Westmark probate code",
            "Review the decedent's will to identify specific bequests before planning the distribution",
            "Prepare estate accounting for the period since appointment for the beneficiaries",
            "Advise personal representative {person} on the timing of the final distribution",
            "Draft revocable trust agreement implementing the client's plan for the grandchildren",
            "Draft pour-over will coordinated with the client's revocable trust",
            "Prepare durable power of attorney and health care directive for the client's signature",
            "Meet with client {person} to go through the draft estate plan and confirm the trustees",
            "Research Westmark law on the elective share to evaluate the surviving spouse's claim",
            "Prepare deed transferring the residence into the revocable trust",
            "Draft guardianship petition for the protected person with the supporting medical affidavit",
            "Review the trust instrument to determine the trustee's authority to sell the rental property",
            "Prepare beneficiary receipts and releases for the partial distribution",
            "Draft response to beneficiary {person} explaining the trust's investment approach",
            "Calculate trustee fees under the trust instrument for the annual accounting",
            "Prepare estate tax worksheet from the asset valuations to decide whether a return is due",
            "Telephone conference with appraiser {expert} on the valuation date for the real estate",
            "Draft motion for approval of the final accounting and discharge of the personal "
            "representative",
            "Review life insurance beneficiary designations to confirm they match the estate plan",
            "Prepare trust funding instructions for each account the client holds",
            "Draft affidavit of heirship for the property that passes by intestacy",
            "Attend probate hearing in Bayview County Circuit Court on the petition for appointment",
            "Prepare estate closing statement showing each beneficiary's share",
        )
    ),
    PRO_BONO: tuple(
        (text, None, None)
        for text in (
            "Interview client to gather the facts of the eviction notice and the rent payment history",
            "Draft answer to the eviction complaint raising the landlord's failure to repair",
            "Research the Westmark tenant protection statute on retaliatory eviction",
            "Prepare client for the hearing by walking through the expected questions",
            "Attend eviction hearing in Bayview County Circuit Court to present the repair defense",
            "Review the lease and rent receipts to confirm the amount actually owed",
            "Draft settlement proposal to landlord's counsel {counsel} offering a payment plan",
            "Prepare fee waiver application so the client can appeal without cost",
            "Draft request for reasonable accommodation to the housing authority for the client's "
            "disability",
            "Review the housing authority's denial of benefits to find the appeal deadline",
            "Prepare appeal of the benefits denial with the supporting medical records",
            "Telephone conference with housing authority caseworker {person} on the status of the voucher",
            "Draft declaration of the client describing the conditions in the unit",
            "Research Westmark expungement eligibility for the client's prior offense",
            "Prepare expungement petition with the certified court records",
            "Advise client on the effect of the protective order on the custody schedule",
            "Draft motion to set aside the default judgment because the client was never served",
            "Review photographs of the unit conditions to select exhibits for the hearing",
            "Prepare exhibit binder for the hearing with the repair requests and photographs",
            "Meet with volunteer interpreter {person} to plan the client's testimony in Spanish",
            "Draft stipulation with the landlord setting the move-out date and waiving back rent",
            "Research federal fair housing rules on reasonable accommodation requests",
            "Prepare summary of the client's income for the legal aid eligibility review",
            "Review the court's order on the motion to set aside to explain next steps to the client",
            "Draft request to the clerk for a certified copy of the dismissal order",
        )
    ),
}

# Section 8, S4: the four flagged entries on one Harborline matter in M1.
_S4_BLOCK = (
    "Review deposition transcript of {witness}; draft summary for Harborline claims; telephone "
    "conference with insured on the summary",
    "L330",
    "A104",
)
_S4_NO_TASK = ("Analyze the plaintiff's medical expense summary to assess the damages claim", None, "A104")
_S4_LONG = ("Attend deposition of the plaintiff's treating physician {witness} on causation", "L330", "A109")
_S4_INTERNAL = (
    "Internal conference with the defense team on the deposition strategy for the insured's site "
    "manager",
    "L120",
    "A105",
)
S4_LONG_MINUTES = 540

_CALENDAR_CODED: tuple[tuple[str, Template], ...] = (
    ("Call with {person} (client)",
     ("Telephone conference with client representative {person} on the strategy for the upcoming "
      "depositions", "L120", "A106")),
    ("Call with opposing counsel {counsel}",
     ("Telephone conference with opposing counsel {counsel} on the proposed discovery schedule",
      "L310", "A107")),
    ("Meeting with {witness} (witness)",
     ("Meet with witness {witness} to prepare for the deposition on the inspection reports",
      "L330", "A101")),
)
_EMAIL_CODED: tuple[tuple[str, Template], ...] = (
    ("Email to {person} (client) re: settlement offer",
     ("Report to client representative {person} on the settlement offer and the recommended response",
      "L160", "A106")),
    ("Email to {counsel} re: deposition schedule",
     ("Confer with opposing counsel {counsel} on dates for the remaining depositions", "L330", "A107")),
)
_EMAIL_HARBORLINE: tuple[tuple[str, Template], ...] = (
    ("Email to Harborline claims re: deposition schedule",
     ("Report to Harborline claims on the deposition schedule and the expected defense costs",
      "L330", "A108")),
)
_CALENDAR_PLAIN: tuple[tuple[str, Template], ...] = (
    ("Call with {person} (client)",
     ("Telephone conference with client {person} on the open points before signing", None, None)),
    ("Meeting with {counsel} (counsel for the other side)",
     ("Meet with {counsel} to negotiate the remaining open terms", None, None)),
)
_EMAIL_PLAIN: tuple[tuple[str, Template], ...] = (
    ("Email to {person} (client) re: draft documents",
     ("Send client {person} the revised draft documents with an explanation of the changes",
      None, None)),
)


def _name(rng: random.Random) -> str:
    return f"{rng.choice(INITIALS)}. {rng.choice(SURNAMES)}"


def _slots(rng: random.Random) -> dict[str, str]:
    return {
        "person": _name(rng),
        "counsel": _name(rng),
        "witness": _name(rng),
        "expert": _name(rng),
        "company": rng.choice(COMPANIES),
    }


def _fill(rng: random.Random, template: Template) -> Template:
    text, task, activity = template
    return text.format(**_slots(rng)), task, activity


def _is_open(matter: MatterInfo, day: date) -> bool:
    return matter.opened <= day and (matter.closed is None or matter.closed >= day)


def _options(matters: Sequence[MatterInfo], key: str, day: date) -> list[MatterInfo]:
    return [m for m in matters if key in m.team and _is_open(m, day)]


def _split(rng: random.Random, total: int, parts: int) -> list[int]:
    """Split ``total`` minutes into ``parts`` entries of at least 12 minutes, in multiples of 6."""
    units, remainder = divmod(total, 6)
    extra = units - 2 * parts
    weights = [rng.uniform(0.5, 1.5) for _ in range(parts)]
    scale = sum(weights)
    alloc = [int(extra * w / scale) for w in weights]
    left = extra - sum(alloc)
    start = rng.randrange(parts)
    for step in range(left):
        alloc[(start + step) % parts] += 1
    result = [6 * (2 + a) for a in alloc]
    result[0] += remainder
    return result


def _odd_tweak(rng: random.Random, minutes: list[int]) -> None:
    """Move a few minutes between pairs of entries so some are not multiples of 6 (total unchanged)."""
    for i in range(0, len(minutes) - 1, 2):
        if rng.random() < ODD_PAIR_PROBABILITY:
            delta = rng.randint(1, 5)
            if minutes[i + 1] - delta >= 6:
                minutes[i] += delta
                minutes[i + 1] -= delta


def _total(rng: random.Random, low: int, high: int, entries: int) -> int:
    return 6 * rng.randint(max(-(-low // 6), 2 * entries), high // 6)


def _day_minutes(rng: random.Random, pattern: DayPattern) -> list[tuple[int, bool]]:
    """(minutes, is_billable) for one released day."""
    count = rng.randint(*pattern.entries)
    total = _total(rng, pattern.minutes[0], pattern.minutes[1], count)
    low_pct, high_pct = pattern.non_billable_pct
    low_nb = -(-total * low_pct // 100)
    high_nb = total * high_pct // 100
    span = range(low_nb, high_nb + 1)
    candidates = [m for m in span if m % 6 == 0] or list(span)
    non_billable = rng.choice(candidates)
    billable = _split(rng, total - non_billable, count - 1)
    _odd_tweak(rng, billable)
    result: list[tuple[int, bool]] = [(m, True) for m in billable]
    result.insert(rng.randrange(count), (non_billable, False))
    return result


def _draft_minutes(rng: random.Random, spec: tuple[tuple[int, int], tuple[int, int]]) -> list[int]:
    (low_n, high_n), (low_m, high_m) = spec
    count = rng.randint(low_n, high_n)
    minutes = _split(rng, _total(rng, low_m, high_m, count), count)
    _odd_tweak(rng, minutes)
    return minutes


def _entry(
    rng: random.Random,
    key: str,
    options: list[MatterInfo],
    day: date,
    minutes: int,
    billable: bool,
    released: bool,
) -> EntryPlan:
    pool = options
    if not billable:
        paid = [m for m in options if m.practice_area != PRO_BONO]
        pool = paid or options
    matter = rng.choice(pool)
    area = matter.practice_area
    travel = billable and area in CODED_AREAS and rng.random() < TRAVEL_PROBABILITY
    templates = _TRAVEL if travel else TEMPLATES.get(area, TEMPLATES[COMMERCIAL])
    narrative, task, activity = _fill(rng, rng.choice(templates))
    return EntryPlan(
        timekeeper=key,
        matter=matter.key,
        entry_date=day,
        minutes=minutes,
        narrative=narrative,
        task_code=task,
        activity_code=activity,
        is_billable=billable or area == PRO_BONO,
        is_travel=travel,
        released=released,
    )


def harborline_showcase_matter(calendar: DemoCalendar, matters: Sequence[MatterInfo]) -> MatterInfo | None:
    """The insurance-defense (Harborline) matter that carries the S4 entries: open for all of M1."""
    end = month_end(calendar.M1)
    for matter in sorted(matters, key=lambda m: m.key):
        if (
            matter.practice_area == INSURANCE
            and matter.team
            and matter.opened <= calendar.M1
            and (matter.closed is None or matter.closed > end)
        ):
            return matter
    return None


def _showcase_slots(
    calendar: DemoCalendar,
    timekeepers: Sequence[TimekeeperInfo],
    matter: MatterInfo | None,
) -> dict[tuple[str, date], Template]:
    if matter is None:
        return {}
    keys = {t.key: t.role_key for t in timekeepers}
    team = [k for k in matter.team if k in keys]
    if not team:
        return {}
    days = work_days(calendar.M1, month_end(calendar.M1))
    lead = team[0]
    associate = next((k for k in team if keys[k] == "ASSOCIATE"), lead)
    return {
        (lead, days[2]): _S4_BLOCK,
        (lead, days[6]): _S4_NO_TASK,
        (associate, days[10]): _S4_LONG,
        (lead, days[14]): _S4_INTERNAL,
    }


def plan_time(
    seed: int,
    calendar: DemoCalendar,
    timekeepers: Sequence[TimekeeperInfo],
    matters: Sequence[MatterInfo],
) -> list[EntryPlan]:
    """Released history H..A-2 (section 5.3), drafts on A-1 and A (section 7.3), and the S4 entries."""
    rng = random.Random(f"{seed}:time_patterns")
    ordered_matters = sorted(matters, key=lambda m: m.key)
    showcase_matter = harborline_showcase_matter(calendar, ordered_matters)
    showcase = _showcase_slots(calendar, timekeepers, showcase_matter)
    last_released = calendar.offset(-2)
    released_days = [d for d in calendar.history_work_days() if d <= last_released]
    plans: list[EntryPlan] = []

    for tk in sorted(timekeepers, key=lambda t: t.key):
        pattern = PATTERNS.get(tk.role_key)
        if pattern is None:
            continue
        for day in released_days:
            if pattern.weekdays is not None and day.weekday() not in pattern.weekdays:
                continue
            options = _options(ordered_matters, tk.key, day)
            if not options:
                continue
            day_plans = [
                _entry(rng, tk.key, options, day, minutes, billable, True)
                for minutes, billable in _day_minutes(rng, pattern)
            ]
            special = showcase.get((tk.key, day))
            if special is not None and showcase_matter is not None:
                day_plans = _apply_showcase(rng, day_plans, special, showcase_matter)
            plans.extend(day_plans)

        for day, spec in ((calendar.offset(-1), DRAFTS_YESTERDAY), (calendar.A, DRAFTS_TODAY)):
            options = _options(ordered_matters, tk.key, day)
            if not options:
                continue
            for minutes in _draft_minutes(rng, spec):
                plans.append(_entry(rng, tk.key, options, day, minutes, True, False))
    return plans


def _apply_showcase(
    rng: random.Random, day_plans: list[EntryPlan], special: Template, matter: MatterInfo
) -> list[EntryPlan]:
    narrative, task, activity = _fill(rng, special)
    if special is _S4_LONG:
        base = day_plans[0]
        return [
            EntryPlan(
                timekeeper=base.timekeeper,
                matter=matter.key,
                entry_date=base.entry_date,
                minutes=S4_LONG_MINUTES,
                narrative=narrative,
                task_code=task,
                activity_code=activity,
                is_billable=True,
                is_travel=False,
                released=True,
                showcase=SHOWCASE_S4,
            )
        ]
    index = next((i for i, p in enumerate(day_plans) if p.is_billable), 0)
    base = day_plans[index]
    replaced = EntryPlan(
        timekeeper=base.timekeeper,
        matter=matter.key,
        entry_date=base.entry_date,
        minutes=base.minutes,
        narrative=narrative,
        task_code=task,
        activity_code=activity,
        is_billable=True,
        is_travel=False,
        released=True,
        showcase=SHOWCASE_S4,
    )
    return day_plans[:index] + [replaced] + day_plans[index + 1 :]


def plan_suggestions(
    seed: int,
    calendar: DemoCalendar,
    timekeepers: Sequence[TimekeeperInfo],
    matters: Sequence[MatterInfo],
) -> list[SuggestionPlan]:
    """Time Review suggestions on A (section 7.3): 2 calendar and 1 email each, Eleanor Vance 4 and 2."""
    rng = random.Random(f"{seed}:suggestions")
    ordered_matters = sorted(matters, key=lambda m: m.key)
    day = calendar.A
    plans: list[SuggestionPlan] = []
    for tk in sorted(timekeepers, key=lambda t: t.key):
        options = _options(ordered_matters, tk.key, day)
        if not options:
            continue
        calendar_count, email_count = (4, 2) if tk.key == "EV" else (2, 1)
        hours = sorted(rng.sample(range(8, 18), calendar_count + email_count))
        sources = ["CALENDAR"] * calendar_count + ["EMAIL"] * email_count
        rng.shuffle(sources)
        for hour, source in zip(hours, sources, strict=True):
            matter = rng.choice(options)
            pool = _suggestion_pool(matter.practice_area, source)
            title_template, narrative_template = rng.choice(pool)
            slots = _slots(rng)
            title = title_template.format(**slots)
            text, task, activity = narrative_template
            plans.append(
                SuggestionPlan(
                    timekeeper=tk.key,
                    matter=matter.key,
                    source=source,
                    occurred_at=local_instant(day, hour, 5 * rng.randrange(12)),
                    measured_minutes=rng.randint(4, 95),
                    title=title,
                    suggested_narrative=text.format(**slots),
                    suggested_task_code=task,
                    suggested_activity_code=activity,
                )
            )
    return plans


def _suggestion_pool(area: str, source: str) -> tuple[tuple[str, Template], ...]:
    if area not in CODED_AREAS:
        return _CALENDAR_PLAIN if source == "CALENDAR" else _EMAIL_PLAIN
    if source == "CALENDAR":
        return _CALENDAR_CODED
    return _EMAIL_HARBORLINE + _EMAIL_CODED if area == INSURANCE else _EMAIL_CODED


__all__ = [
    "EntryPlan",
    "MatterInfo",
    "SuggestionPlan",
    "TimekeeperInfo",
    "harborline_showcase_matter",
    "plan_suggestions",
    "plan_time",
]
