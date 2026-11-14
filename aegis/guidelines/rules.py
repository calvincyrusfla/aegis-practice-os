"""Client billing rules. Pure Python: no database, no I/O."""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Protocol

from aegis.core.money import to_rate
from aegis.core.timeunits import FIRM_DEFAULT_RULE, RoundingRule, billable_minutes

Severity = Literal["BLOCK", "WARN", "ADJUST"]
FlagField = Literal["narrative", "task_code", "activity_code", "minutes", "rate"]


@dataclass(frozen=True)
class Flag:
    rule_id: str
    severity: Severity
    message: str
    field: FlagField
    suggestion: str | None = None
    adjusted_rate: Decimal | None = None
    adjusted_billable_minutes: int | None = None


@dataclass(frozen=True)
class EntryDraft:
    narrative: str
    actual_minutes: int
    billable_minutes: int
    timekeeper_class: str
    task_code: str | None = None
    activity_code: str | None = None
    is_travel: bool = False
    rate: Decimal | None = None
    entry_date: date | None = None
    rounding: RoundingRule = FIRM_DEFAULT_RULE


class Rule(Protocol):
    @property
    def rule_id(self) -> str: ...

    @property
    def severity(self) -> Severity: ...

    def evaluate(self, entry: EntryDraft) -> list[Flag]: ...


def _norm_class(name: str) -> str:
    return re.sub(r"[\s_\-]+", " ", name.strip().lower())


def _has_word(text: str, word: str) -> bool:
    """Case-insensitive match at a word start (so 'email' also finds 'emails')."""
    return re.search(r"(?<!\w)" + re.escape(word), text, re.IGNORECASE) is not None


@dataclass(frozen=True)
class RequireCodes:
    task: bool = True
    activity: bool = True
    rule_id: str = "require_codes"
    severity: Severity = "BLOCK"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        flags: list[Flag] = []
        if self.task and not (entry.task_code or "").strip():
            flags.append(
                Flag(
                    self.rule_id,
                    self.severity,
                    "This entry has no UTBMS task code. Pick the task code "
                    "(for example L240 for dispositive motions) before releasing it.",
                    "task_code",
                    suggestion="Add a UTBMS task code.",
                )
            )
        if self.activity and not (entry.activity_code or "").strip():
            flags.append(
                Flag(
                    self.rule_id,
                    self.severity,
                    "This entry has no UTBMS activity code. Pick the activity code "
                    "(for example A103 for drafting) before releasing it.",
                    "activity_code",
                    suggestion="Add a UTBMS activity code.",
                )
            )
        return flags


@dataclass(frozen=True)
class MaxMinutesForActivity:
    max_minutes: int
    activity_codes: frozenset[str] = frozenset()
    keywords: tuple[str, ...] = ("email", "e-mail", "letter", "correspondence")
    rule_id: str = "max_minutes_for_activity"
    severity: Severity = "WARN"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        code = (entry.activity_code or "").strip().upper()
        by_code = code != "" and code in {c.upper() for c in self.activity_codes}
        by_word = any(_has_word(entry.narrative, k) for k in self.keywords)
        if not (by_code or by_word):
            return []
        if entry.billable_minutes <= self.max_minutes:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"This kind of entry is limited to {self.max_minutes} minutes, but "
                f"{entry.billable_minutes} are being billed. Reduce the time to "
                f"{self.max_minutes} minutes or less, or explain why it took longer.",
                "minutes",
                suggestion=f"Bill at most {self.max_minutes} minutes.",
            )
        ]


@dataclass(frozen=True)
class BannedPhrases:
    phrases: tuple[str, ...]
    rule_id: str = "banned_phrases"
    severity: Severity = "WARN"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        flags: list[Flag] = []
        for phrase in self.phrases:
            pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
            if re.search(pattern, entry.narrative, re.IGNORECASE):
                flags.append(
                    Flag(
                        self.rule_id,
                        self.severity,
                        f"The phrase \"{phrase}\" is too vague for this client. "
                        "Rewrite the narrative to say what you did and why.",
                        "narrative",
                        suggestion="Name the task, the document or the person involved.",
                    )
                )
        return flags


_WORK_VERBS = re.compile(
    r"(?<!\w)(?:draft|revis|review|research|analy[sz]|prepar|attend|call|telephon|"
    r"e-?mail|correspond|confer|meet|travel|fil(?:e|ed|es|ing)(?!\w)|"
    r"serve(?:d|s)?(?!\w)|serving|edit|outline)",
    re.IGNORECASE,
)
_CLAUSE_SPLIT = re.compile(r";|\n|\s/\s|\s+and then\s+", re.IGNORECASE)


def split_suggestion(narrative: str) -> list[str]:
    """The task clauses of a narrative, so each can be entered on its own."""
    return [c.strip() for c in _CLAUSE_SPLIT.split(narrative) if c.strip()]


@dataclass(frozen=True)
class BlockBilling:
    max_tasks: int = 1
    rule_id: str = "block_billing"
    severity: Severity = "BLOCK"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        clauses = split_suggestion(entry.narrative)
        tasks = [c for c in clauses if _WORK_VERBS.search(c)]
        if len(tasks) <= self.max_tasks:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"Block-billed: {len(tasks)} tasks in one entry. "
                "Split it so each task has its own time.",
                "narrative",
                suggestion="Enter separately: " + " | ".join(tasks),
            )
        ]


@dataclass(frozen=True)
class NonBillableActivity:
    keywords: tuple[str, ...] = ("internal conference", "office conference", "intra-office")
    activity_codes: frozenset[str] = frozenset()
    rule_id: str = "non_billable_activity"
    severity: Severity = "BLOCK"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        code = (entry.activity_code or "").strip().upper()
        by_code = code != "" and code in {c.upper() for c in self.activity_codes}
        hit = next((k for k in self.keywords if k.lower() in entry.narrative.lower()), None)
        if not (by_code or hit):
            return []
        what = f"\"{hit}\"" if hit else f"activity code {code}"
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"This client does not pay for {what}. Mark the entry non-billable "
                "or remove it from the bill.",
                "narrative",
                suggestion="Mark the entry non-billable.",
            )
        ]


@dataclass(frozen=True)
class RateCap:
    timekeeper_class: str
    max_rate: Decimal
    rule_id: str = "rate_cap"
    severity: Severity = "ADJUST"

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_rate", to_rate(self.max_rate))

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        if entry.rate is None:
            return []
        if _norm_class(entry.timekeeper_class) != _norm_class(self.timekeeper_class):
            return []
        if entry.rate <= self.max_rate:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"The rate {entry.rate} is above this client's cap of {self.max_rate} "
                f"for {self.timekeeper_class}. The rate was lowered to {self.max_rate}.",
                "rate",
                suggestion=f"Bill at {self.max_rate} or less.",
                adjusted_rate=self.max_rate,
            )
        ]


@dataclass(frozen=True)
class TravelPercent:
    percent: Decimal
    rule_id: str = "travel_percent"
    severity: Severity = "ADJUST"

    def __post_init__(self) -> None:
        object.__setattr__(self, "percent", to_rate(self.percent))

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        if not entry.is_travel:
            return []
        raw = Decimal(entry.billable_minutes) * self.percent / 100
        whole = int(raw.to_integral_value(rounding="ROUND_CEILING"))
        increment = entry.rounding.increment_minutes
        adjusted = billable_minutes(whole, RoundingRule(increment, "up", 0))
        if adjusted >= entry.billable_minutes:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"Travel time is billed at {self.percent.normalize():f}% for this client. "
                f"Billable time was lowered from {entry.billable_minutes} to "
                f"{adjusted} minutes.",
                "minutes",
                suggestion=f"Bill {adjusted} minutes for travel.",
                adjusted_billable_minutes=adjusted,
            )
        ]


@dataclass(frozen=True)
class MinNarrativeLength:
    min_chars: int
    rule_id: str = "min_narrative_length"
    severity: Severity = "WARN"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        if len(entry.narrative.strip()) >= self.min_chars:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"The narrative is too short. Write at least {self.min_chars} "
                "characters describing the work.",
                "narrative",
                suggestion="Say what you did, for whom and why.",
            )
        ]


@dataclass(frozen=True)
class MaxMinutesPerEntry:
    max_minutes: int
    rule_id: str = "max_minutes_per_entry"
    severity: Severity = "BLOCK"

    def evaluate(self, entry: EntryDraft) -> list[Flag]:
        if entry.billable_minutes <= self.max_minutes:
            return []
        return [
            Flag(
                self.rule_id,
                self.severity,
                f"One entry cannot bill more than {self.max_minutes} minutes, but this "
                f"one bills {entry.billable_minutes}. Split it into separate entries.",
                "minutes",
                suggestion=f"Keep each entry at {self.max_minutes} minutes or less.",
            )
        ]


RULE_TYPES: dict[str, type[Any]] = {
    cls.__name__: cls
    for cls in (
        RequireCodes,
        MaxMinutesForActivity,
        BannedPhrases,
        BlockBilling,
        NonBillableActivity,
        RateCap,
        TravelPercent,
        MinNarrativeLength,
        MaxMinutesPerEntry,
    )
}

_FROZENSET_FIELDS = {"activity_codes"}
_TUPLE_FIELDS = {"keywords", "phrases"}
_DECIMAL_FIELDS = {"max_rate", "percent"}


def rule_to_dict(rule: Rule) -> dict[str, Any]:
    data: dict[str, Any] = {"type": type(rule).__name__}
    for f in dataclasses.fields(rule):  # type: ignore[arg-type]
        value = getattr(rule, f.name)
        if isinstance(value, frozenset):
            value = sorted(value)
        elif isinstance(value, tuple):
            value = list(value)
        elif isinstance(value, Decimal):
            value = str(value)
        data[f.name] = value
    return data


def rule_from_dict(data: dict[str, Any]) -> Rule:
    if "type" not in data:
        raise ValueError("A rule needs a 'type' naming its rule class")
    kind = data["type"]
    cls = RULE_TYPES.get(kind)
    if cls is None:
        known = ", ".join(sorted(RULE_TYPES))
        raise ValueError(f"Unknown guideline rule type {kind!r}. Known types: {known}")
    kwargs: dict[str, Any] = {}
    for name, value in data.items():
        if name == "type":
            continue
        if name in _FROZENSET_FIELDS:
            value = frozenset(value)
        elif name in _TUPLE_FIELDS:
            value = tuple(value)
        elif name in _DECIMAL_FIELDS:
            value = Decimal(value) if not isinstance(value, Decimal) else value
        kwargs[name] = value
    try:
        rule: Rule = cls(**kwargs)
    except TypeError as exc:
        raise ValueError(f"Cannot build rule {kind!r}: {exc}") from None
    return rule


@dataclass(frozen=True)
class GuidelineSet:
    set_id: str
    name: str
    rules: tuple[Rule, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "set_id": self.set_id,
            "name": self.name,
            "rules": [rule_to_dict(r) for r in self.rules],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GuidelineSet:
        return cls(
            set_id=data["set_id"],
            name=data["name"],
            rules=tuple(rule_from_dict(r) for r in data.get("rules", [])),
        )
