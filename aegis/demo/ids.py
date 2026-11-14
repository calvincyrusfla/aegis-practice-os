"""Deterministic identifiers for the demo data (docs/demo-edition.md section 10). Pure functions."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime, timedelta

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MILLISECOND = timedelta(milliseconds=1)


def module_rng(seed: int, module_name: str) -> random.Random:
    """The seeded generator of one generator module."""
    return random.Random(f"{seed}:{module_name}")


def deterministic_uuid7(instant: datetime, rng: random.Random) -> uuid.UUID:
    """An RFC 9562 UUIDv7 from the instant's milliseconds and random bits drawn from ``rng``."""
    if instant.tzinfo is None:
        raise ValueError("The instant must have a time zone.")
    millis = (instant - _EPOCH) // _MILLISECOND
    rand_a = rng.getrandbits(12)
    rand_b = rng.getrandbits(62)
    value = (millis << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)
