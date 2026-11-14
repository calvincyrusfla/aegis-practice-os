import uuid
from datetime import UTC, datetime

from aegis.core.ids import is_uuid7, uuid7, uuid7_datetime


def test_version_and_variant():
    u = uuid7()
    assert u.version == 7
    assert u.variant == uuid.RFC_4122
    assert is_uuid7(u)
    assert not is_uuid7(uuid.uuid4())


def test_strictly_increasing():
    ids = [uuid7() for _ in range(10_000)]
    assert all(a < b for a, b in zip(ids, ids[1:], strict=False))


def test_embedded_time_is_now():
    delta = abs((datetime.now(UTC) - uuid7_datetime(uuid7())).total_seconds())
    assert delta < 2


def test_round_trip():
    u = uuid7()
    assert uuid.UUID(str(u)) == u
