"""Load the billing setup that time pricing needs: client rounding and guidelines, and rate rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.billing.rates import RateRule, Scope
from aegis.core.timeunits import FIRM_DEFAULT_RULE, RoundingRule
from aegis.guidelines.rules import GuidelineSet
from aegis.models.billing_setup import ClientBillingSettings, GuidelineSetRow, RateRuleRow

Mode = Literal["up", "nearest", "down"]


@dataclass(frozen=True)
class ClientTimeSettings:
    rounding: RoundingRule = FIRM_DEFAULT_RULE
    guideline_set: GuidelineSet | None = None
    ledes_format: str = "NONE"


FIRM_DEFAULT_SETTINGS = ClientTimeSettings()


def load_client_settings(session: Session, client_id: UUID) -> ClientTimeSettings:
    """The client's rounding, guidelines and LEDES format; the firm default when none are stored."""
    row = session.get(ClientBillingSettings, client_id)
    if row is None:
        return FIRM_DEFAULT_SETTINGS
    rounding = RoundingRule(
        row.rounding_increment_minutes,
        cast(Mode, row.rounding_mode.lower()),
        row.minimum_minutes,
    )
    guideline_set: GuidelineSet | None = None
    if row.guideline_set_id is not None:
        set_row = session.get(GuidelineSetRow, row.guideline_set_id)
        if set_row is not None:
            guideline_set = GuidelineSet.from_dict(set_row.definition)
    return ClientTimeSettings(rounding, guideline_set, row.ledes_format)


def firm_rate_rules(session: Session) -> list[RateRule]:
    """All rate rules of the firm the session is limited to."""
    rows = session.execute(select(RateRuleRow).order_by(RateRuleRow.created_at, RateRuleRow.rule_id))
    return [
        RateRule(
            rule_id=row.rule_id,
            scope=cast(Scope, row.scope),
            rate=row.rate,
            effective_from=row.effective_from,
            effective_to=row.effective_to,
            client_id=row.client_id,
            matter_id=row.matter_id,
            timekeeper_id=row.timekeeper_id,
            timekeeper_class=row.timekeeper_class,
            task_code=row.task_code,
        )
        for row in rows.scalars()
    ]
