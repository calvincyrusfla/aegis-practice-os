"""The single time pricing pipeline: rounding, rate, guidelines, amount. Pure functions, no database."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from aegis.billing.rates import RateQuery, RateRule, resolve_rate
from aegis.core.money import amount_for_minutes
from aegis.core.timeunits import billable_minutes
from aegis.errors import AegisError
from aegis.guidelines.check import MIN_REASON_CHARS, check_entry, override
from aegis.guidelines.rules import EntryDraft, Flag
from aegis.time.settings import ClientTimeSettings

ZERO_AMOUNT = Decimal("0.00")


class OverrideReasonRequired(AegisError):
    """A blocked guideline rule was overridden without a reason of 10 or more characters."""

    def __init__(self, rule_id: str) -> None:
        super().__init__(
            "OVERRIDE_REASON_REQUIRED",
            f"Give a reason of at least {MIN_REASON_CHARS} characters to override the "
            f"blocking guideline rule '{rule_id}'.",
        )


@dataclass(frozen=True)
class EntryFields:
    matter_id: UUID
    client_id: UUID
    entry_date: date
    actual_minutes: int
    narrative: str
    task_code: str | None = None
    activity_code: str | None = None
    is_billable: bool = True
    is_travel: bool = False


@dataclass(frozen=True)
class TimekeeperFacts:
    timekeeper_id: UUID
    timekeeper_class: str | None
    default_rate: Decimal | None = None


@dataclass(frozen=True)
class PricedEntry:
    billable_minutes: int
    rate: Decimal
    amount: Decimal
    rate_source: str
    rounding_dict: dict[str, Any]
    flags: tuple[Flag, ...]
    can_release: bool
    overrides: tuple[tuple[str, str], ...] = ()

    @property
    def override_reason(self) -> str | None:
        if not self.overrides:
            return None
        return "; ".join(reason for _rule, reason in self.overrides)


def flag_json(flag: Flag) -> dict[str, Any]:
    return {
        "rule_id": flag.rule_id,
        "severity": flag.severity,
        "message": flag.message,
        "field": flag.field,
        "suggestion": flag.suggestion,
    }


def _draft(
    fields: EntryFields,
    settings: ClientTimeSettings,
    rounded: int,
    tk_class: str | None,
    rate: Decimal | None,
) -> EntryDraft:
    return EntryDraft(
        narrative=fields.narrative,
        actual_minutes=fields.actual_minutes,
        billable_minutes=rounded,
        timekeeper_class=tk_class or "",
        task_code=fields.task_code,
        activity_code=fields.activity_code,
        is_travel=fields.is_travel,
        rate=rate,
        entry_date=fields.entry_date,
        rounding=settings.rounding,
    )


def preview(
    fields: EntryFields, settings: ClientTimeSettings, timekeeper_class: str | None = None
) -> tuple[int, tuple[Flag, ...]]:
    """Billable minutes after rounding, and the guideline flags known without a rate."""
    rounded = billable_minutes(fields.actual_minutes, settings.rounding)
    if settings.guideline_set is None:
        return rounded, ()
    draft = _draft(fields, settings, rounded, timekeeper_class, None)
    return rounded, check_entry(draft, settings.guideline_set).flags


def price(
    fields: EntryFields,
    settings: ClientTimeSettings,
    rules: list[RateRule],
    timekeeper: TimekeeperFacts,
    team_rate_override: Decimal | None = None,
    overrides: Mapping[str, str] | None = None,
) -> PricedEntry:
    """Rate, final billable minutes and amount for one entry.

    Raises a RateError when no single rate applies and OverrideReasonRequired when a BLOCK is
    overridden with a short reason. ``overrides`` maps a guideline rule id to the reason.
    """
    rounded = billable_minutes(fields.actual_minutes, settings.rounding)
    resolved = resolve_rate(
        rules,
        RateQuery(
            on=fields.entry_date,
            timekeeper_id=timekeeper.timekeeper_id,
            timekeeper_class=timekeeper.timekeeper_class,
            client_id=fields.client_id,
            matter_id=fields.matter_id,
            task_code=fields.task_code,
            default_rate=timekeeper.default_rate,
            team_rate_override=team_rate_override,
        ),
    )
    final_rate = resolved.rate
    final_minutes = rounded
    flags: tuple[Flag, ...] = ()
    can_release = True
    applied: tuple[tuple[str, str], ...] = ()
    if settings.guideline_set is not None:
        draft = _draft(fields, settings, rounded, timekeeper.timekeeper_class, resolved.rate)
        result = check_entry(draft, settings.guideline_set)
        for rule_id, reason in (overrides or {}).items():
            if not any(f.rule_id == rule_id and f.severity == "BLOCK" for f in result.flags):
                continue
            if len(reason.strip()) < MIN_REASON_CHARS:
                raise OverrideReasonRequired(rule_id)
            result = override(result, rule_id, reason)
        flags = result.flags
        can_release = result.can_release
        applied = result.overrides
        if result.final_rate is not None:
            final_rate = result.final_rate
        final_minutes = result.final_billable_minutes
    source = resolved.source
    if final_rate != resolved.rate:
        source = f"{source}, capped at {final_rate} by the client's billing guidelines"
    amount = amount_for_minutes(final_minutes, final_rate) if fields.is_billable else ZERO_AMOUNT
    rule = settings.rounding
    rounding_dict = {
        "increment_minutes": rule.increment_minutes,
        "mode": rule.mode,
        "minimum_minutes": rule.minimum_minutes,
        "actual_minutes": fields.actual_minutes,
        "rounded_minutes": rounded,
        "billable_minutes": final_minutes,
    }
    return PricedEntry(
        billable_minutes=final_minutes,
        rate=final_rate,
        amount=amount,
        rate_source=source,
        rounding_dict=rounding_dict,
        flags=flags,
        can_release=can_release,
        overrides=applied,
    )
