"""The firm's own calendar day: "today" for business dates is the firm's time zone, not the server's."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from aegis.config import ConfigError, load_settings
from aegis.models.platform import Firm

FALLBACK_TIMEZONE = "America/New_York"


def _zone(name: str | None) -> ZoneInfo | None:
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _default_zone() -> ZoneInfo:
    try:
        name: str | None = load_settings().default_firm_timezone
    except ConfigError:
        name = None
    return _zone(name) or ZoneInfo(FALLBACK_TIMEZONE)


def firm_zone(session: Session, firm_id: UUID) -> ZoneInfo:
    """The firm's time zone: firms.timezone, else the configured default, else America/New_York."""
    name = session.execute(select(Firm.timezone).where(Firm.firm_id == firm_id)).scalar_one_or_none()
    return _zone(name) or _default_zone()


def firm_today(session: Session, firm_id: UUID, now: datetime | None = None) -> date:
    """The calendar date it is for the firm. ``now`` (an aware instant) is for tests."""
    instant = datetime.now(UTC) if now is None else now
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(firm_zone(session, firm_id)).date()
