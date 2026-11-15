"""Trust rule 15: aegis_assert_trust_reconciled and the lock-month action. All data here is synthetic."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from aegis.errors import AegisError
from aegis.periods import lock_period
from tests.test_ar_schema import operating_account, owner_reason
from tests.test_audit_periods import _insert_trust_entry
from tests.test_permissions import World, acting, make_world
from tests.test_tenancy import rejected, seed_firm
from tests.test_trust_recon_schema import (
    insert_line,
    insert_reconciliation,
    insert_statement,
    seeded,
    sign_off,
)

SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))
CHECK = "SELECT aegis_assert_trust_reconciled(:f, :d)"


@pytest.mark.db
def test_unreconciled_trust_activity_is_refused(db_session: Session) -> None:
    seed = seeded(db_session)  # one deposit on 2026-09-15
    with rejected(db_session, "TRUST_NOT_RECONCILED: The Synthetic IOLTA trust account"):
        db_session.execute(text(CHECK), {"f": seed.firm, "d": SEPTEMBER[1]})
    with rejected(db_session, "not reconciled for November 2026"):
        db_session.execute(text(CHECK), {"f": seed.firm, "d": date(2026, 11, 30)})


@pytest.mark.db
def test_a_draft_reconciliation_is_not_enough_and_a_signed_off_one_is(db_session: Session) -> None:
    seed = seeded(db_session)
    statement = insert_statement(db_session, seed, period=SEPTEMBER, opening="0.00", closing="100.00")
    insert_line(db_session, seed, statement, "100.00", on=date(2026, 9, 15))
    reconciliation = insert_reconciliation(
        db_session,
        seed,
        statement,
        period_end=SEPTEMBER[1],
        bank_balance="100.00",
        journal="100.00",
        ledger="100.00",
    )
    with rejected(db_session, "TRUST_NOT_RECONCILED:"):
        db_session.execute(text(CHECK), {"f": seed.firm, "d": SEPTEMBER[1]})
    sign_off(db_session, seed, reconciliation)
    db_session.execute(text(CHECK), {"f": seed.firm, "d": SEPTEMBER[1]})


@pytest.mark.db
def test_a_firm_without_trust_activity_up_to_the_date_passes(db_session: Session) -> None:
    seed = seeded(db_session)  # its only entry is on 2026-09-15
    db_session.execute(text(CHECK), {"f": seed.firm, "d": date(2026, 8, 31)})
    other = seed_firm(db_session, "Firm B")
    db_session.execute(text(CHECK), {"f": other.firm, "d": date(2026, 8, 31)})


@pytest.mark.db
def test_an_account_whose_first_entry_is_after_the_month_is_ignored(db_session: Session) -> None:
    seed = seeded(db_session)
    operating_account(db_session, seed)  # not a trust account: never checked
    late = db_session.execute(
        text(
            "INSERT INTO bank_accounts (firm_id, kind, trust_type, bank_name, account_last4, display_name) "
            "VALUES (:f, 'TRUST', 'IOLTA', 'Bayview Harbor Bank', '0003', 'Late trust') "
            "RETURNING bank_account_id"
        ),
        {"f": seed.firm},
    ).scalar_one()
    owner_reason(db_session)
    db_session.execute(
        text(
            "INSERT INTO trust_ledger_entries (firm_id, matter_id, client_id, bank_account_id, entry_type, "
            "amount, running_balance, transaction_date, memo, created_by) "
            "VALUES (:f, :m, :c, :b, 'DEPOSIT', 50.00, 50.00, '2026-10-05', 'Synthetic late deposit', :u)"
        ),
        {"f": seed.firm, "m": seed.matter, "c": seed.client, "b": late, "u": seed.user},
    )
    statement = insert_statement(db_session, seed, period=SEPTEMBER, opening="0.00", closing="100.00")
    insert_line(db_session, seed, statement, "100.00", on=date(2026, 9, 15))
    reconciliation = insert_reconciliation(
        db_session,
        seed,
        statement,
        period_end=SEPTEMBER[1],
        bank_balance="100.00",
        journal="100.00",
        ledger="100.00",
    )
    sign_off(db_session, seed, reconciliation)
    # The late account has no entry on or before 30 September, so only the first account counts.
    db_session.execute(text(CHECK), {"f": seed.firm, "d": SEPTEMBER[1]})
    with rejected(db_session, "Late trust trust account is not reconciled for October 2026"):
        db_session.execute(text(CHECK), {"f": seed.firm, "d": date(2026, 10, 31)})


@pytest.fixture()
def world(db_engine: Engine) -> World:
    return make_world(db_engine)


@pytest.mark.db
def test_lock_period_refuses_until_a_signed_off_reconciliation_exists(
    db_engine: Engine, world: World
) -> None:
    mp = world.users["MANAGING_PARTNER"]
    _insert_trust_entry(db_engine, world, date(2026, 8, 15))
    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        with pytest.raises(AegisError) as caught:
            lock_period(session, mp, 2026, 8, "Month end close done", False)
        assert caught.value.code == "TRUST_NOT_RECONCILED"
        assert "August 2026" in caught.value.message

    with db_engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.reason', 'Synthetic reconciliation', true)"))
        statement = connection.execute(
            text(
                "INSERT INTO bank_statements (firm_id, bank_account_id, period_start, period_end, "
                "opening_balance, closing_balance, source, created_by) "
                "VALUES (:f, :b, '2026-08-01', '2026-08-31', 0, 100.00, 'SIMULATED', :u) "
                "RETURNING statement_id"
            ),
            {"f": world.firm, "b": world.bank, "u": mp},
        ).scalar_one()
        entry = connection.execute(
            text("SELECT entry_id FROM trust_ledger_entries WHERE bank_account_id = :b"), {"b": world.bank}
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO bank_statement_lines (firm_id, statement_id, posted_on, amount, description, "
                "matched_entry_id) VALUES (:f, :s, '2026-08-15', 100.00, 'Synthetic line', :e)"
            ),
            {"f": world.firm, "s": statement, "e": entry},
        )
        connection.execute(
            text(
                "INSERT INTO trust_reconciliations (firm_id, bank_account_id, period_end, statement_id, "
                "bank_balance, outstanding_deposits, outstanding_checks, adjusted_bank_balance, "
                "journal_balance, client_ledger_total, difference, status, signed_off_by, signed_off_at, "
                "created_by) VALUES (:f, :b, '2026-08-31', :s, 100.00, 0, 0, 100.00, 100.00, 100.00, 0, "
                "'SIGNED_OFF', :u, now(), :u)"
            ),
            {"f": world.firm, "b": world.bank, "s": statement, "u": mp},
        )

    with acting(db_engine, world, "MANAGING_PARTNER") as session:
        period = lock_period(session, mp, 2026, 8, "Month end close done", False)
        assert period.locked_at is not None
