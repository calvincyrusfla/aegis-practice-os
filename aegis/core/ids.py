"""UUIDv7 (RFC 9562) generation: time ordered, strictly increasing within a process."""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def _seed() -> int:
    # Seed in the lower half so a burst has room before the counter overflows.
    return secrets.randbelow(1 << 11)


def uuid7() -> uuid.UUID:
    """A new UUIDv7. IDs from one process are strictly increasing."""
    global _last_ms, _counter
    with _lock:
        now_ms = time.time_ns() // 1_000_000
        if now_ms > _last_ms:
            _last_ms = now_ms
            _counter = _seed()
        else:
            _counter += 1
            if _counter > 0xFFF:
                _last_ms += 1
                _counter = _seed()
        ms, counter = _last_ms, _counter
    rand_b = secrets.randbits(62)
    value = (ms << 80) | (0x7 << 76) | (counter << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)


def uuid7_datetime(u: uuid.UUID) -> datetime:
    """The UTC time embedded in a UUIDv7."""
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=u.int >> 80)


def is_uuid7(u: uuid.UUID) -> bool:
    return isinstance(u, uuid.UUID) and u.version == 7 and u.variant == uuid.RFC_4122
