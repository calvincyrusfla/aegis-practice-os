"""Trust rule 15: a month cannot be locked while a trust account is unreconciled.

Adds aegis_assert_trust_reconciled(firm, period_end), called by the lock-month action. There is
deliberately no trigger on accounting_periods: test fixtures and the demo generator set locked_at with
raw SQL, and the rule belongs to the user action.

Revision ID: 0008_trust_lock_rule
Revises: 0007_trust_reconciliation
Create Date: 2026-11-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_trust_lock_rule"
down_revision: str | None = "0007_trust_reconciliation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ASSERT_FUNCTION = """
CREATE FUNCTION aegis_assert_trust_reconciled(p_firm uuid, p_period_end date) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_account record;
BEGIN
    FOR v_account IN
        SELECT bank_account_id, display_name FROM bank_accounts
        WHERE firm_id = p_firm AND kind = 'TRUST'
        ORDER BY display_name, bank_account_id
    LOOP
        IF EXISTS (
            SELECT 1 FROM trust_ledger_entries e
            WHERE e.firm_id = p_firm
                AND e.bank_account_id = v_account.bank_account_id
                AND e.transaction_date <= p_period_end
        ) AND NOT EXISTS (
            SELECT 1 FROM trust_reconciliations r
            WHERE r.firm_id = p_firm
                AND r.bank_account_id = v_account.bank_account_id
                AND r.period_end = p_period_end
                AND r.status = 'SIGNED_OFF'
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'TRUST_NOT_RECONCILED: The '
                || v_account.display_name || ' trust account is not reconciled for '
                || to_char(p_period_end, 'FMMonth YYYY')
                || '. Reconcile and sign it off before locking the month.';
        END IF;
    END LOOP;
END
$$
"""


def upgrade() -> None:
    op.execute(ASSERT_FUNCTION)
    op.execute("GRANT EXECUTE ON FUNCTION aegis_assert_trust_reconciled(uuid, date) TO aegis_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS aegis_assert_trust_reconciled(uuid, date)")
