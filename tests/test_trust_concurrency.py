"""Concurrent drawdowns on one matter never overdraw trust. All data here is synthetic."""

from __future__ import annotations

import threading
from collections import Counter
from decimal import Decimal

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from tests.test_trust_posting import (
    assert_ledger_consistent,
    available,
    deposit,
    error_code,
    make_trust_world,
    owner_rows,
    request,
)

pytestmark = pytest.mark.db

THREADS = 50


def test_fifty_concurrent_drawdowns_never_overdraw(db_engine: Engine) -> None:
    world = make_trust_world(db_engine, "Synthetic Concurrency Firm")
    deposit(db_engine, world, "10000.00", method="WIRE")
    assert available(db_engine, world).available == Decimal("10000.00")

    barrier = threading.Barrier(THREADS)
    outcomes: list[str] = []
    outcomes_lock = threading.Lock()

    def draw() -> None:
        # Wait before opening the session so no thread holds a pooled connection at the barrier.
        barrier.wait(timeout=60)
        try:
            request(db_engine, world, "1000.00")
        except DBAPIError as exc:
            result = error_code(exc)
        except Exception as exc:  # recorded so the assertion below shows it
            result = type(exc).__name__
        else:
            result = "OK"
        with outcomes_lock:
            outcomes.append(result)

    threads = [threading.Thread(target=draw) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=180)
    assert not any(thread.is_alive() for thread in threads)

    assert Counter(outcomes) == Counter({"OK": 10, "TRUST_OVERDRAFT": 40})
    final = available(db_engine, world)
    assert (final.balance, final.cleared_balance, final.pending_amount, final.available) == (
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    )
    rows = owner_rows(
        db_engine,
        "SELECT amount, running_balance FROM trust_ledger_entries "
        "WHERE matter_id = :m AND entry_type = 'DISBURSEMENT'",
        m=world.matter,
    )
    assert all(row.amount == Decimal("-1000.00") for row in rows)
    # Serialised posting: the ten rows step the balance down 9,000.00, 8,000.00, ... 0.00.
    expected = [Decimal(1000 * n).quantize(Decimal("0.01")) for n in range(10)]
    assert sorted(row.running_balance for row in rows) == expected
    approved = owner_rows(
        db_engine,
        "SELECT count(*) AS n FROM trust_disbursement_requests WHERE matter_id = :m AND status = 'APPROVED'",
        m=world.matter,
    )
    assert approved[0].n == 10
    assert_ledger_consistent(db_engine, world)
