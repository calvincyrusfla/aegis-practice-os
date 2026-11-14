"""Run a guideline set against a time entry."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from decimal import Decimal

from aegis.guidelines.rules import EntryDraft, Flag, GuidelineSet

_ORDER = {"BLOCK": 0, "WARN": 1, "ADJUST": 2}
MIN_REASON_CHARS = 10


@dataclass(frozen=True)
class CheckResult:
    flags: tuple[Flag, ...]
    blocking: bool
    final_rate: Decimal | None
    final_billable_minutes: int
    can_release: bool
    overrides: tuple[tuple[str, str], ...] = ()


def _sorted(flags: list[Flag]) -> tuple[Flag, ...]:
    return tuple(sorted(flags, key=lambda f: _ORDER[f.severity]))


def check_entry(entry: EntryDraft, guideline_set: GuidelineSet) -> CheckResult:
    flags: list[Flag] = []
    for rule in guideline_set.rules:
        flags.extend(rule.evaluate(entry))

    rates = [f.adjusted_rate for f in flags if f.adjusted_rate is not None]
    minutes = [
        f.adjusted_billable_minutes for f in flags if f.adjusted_billable_minutes is not None
    ]
    final_rate = min(rates) if rates else entry.rate
    final_minutes = min([entry.billable_minutes, *minutes])
    blocking = any(f.severity == "BLOCK" for f in flags)
    return CheckResult(
        flags=_sorted(flags),
        blocking=blocking,
        final_rate=final_rate,
        final_billable_minutes=final_minutes,
        can_release=not blocking,
    )


def override(result: CheckResult, rule_id: str, reason: str) -> CheckResult:
    """Downgrade the BLOCK flags of one rule to WARN and record why."""
    if len(reason.strip()) < MIN_REASON_CHARS:
        raise ValueError(
            f"Give a reason of at least {MIN_REASON_CHARS} characters to override a block."
        )
    if not any(f.rule_id == rule_id and f.severity == "BLOCK" for f in result.flags):
        raise ValueError(f"There is no blocking flag from rule {rule_id!r} to override.")
    flags = [
        dataclasses.replace(f, severity="WARN")
        if f.rule_id == rule_id and f.severity == "BLOCK"
        else f
        for f in result.flags
    ]
    blocking = any(f.severity == "BLOCK" for f in flags)
    return dataclasses.replace(
        result,
        flags=_sorted(flags),
        blocking=blocking,
        can_release=not blocking,
        overrides=(*result.overrides, (rule_id, reason.strip())),
    )
