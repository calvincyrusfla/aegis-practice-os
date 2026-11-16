"""Trust import posting: one function that lets the Timeslips import write trust history.

The application role cannot insert ledger rows, clearances or trust balances (trust money moves
only through the ``aegis_trust_*`` functions), and the normal posting path would hold large
disbursements for approval. ``aegis_trust_import_history`` takes the history rows already in
posting order and writes them in one call, keeping ``matter_trust_balances`` in step and refusing
any row that would take a matter below zero (``TRUST_NEGATIVE``).

Revision ID: 0011_trust_import_posting
Revises: 0010_timeslips_imports
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_trust_import_posting"
down_revision: str | None = "0010_timeslips_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "aegis_trust_import_history(uuid, jsonb)"

IMPORT_FUNCTION = """
CREATE FUNCTION aegis_trust_import_history(p_bank_account uuid, p_rows jsonb) RETURNS SETOF uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_row jsonb;
    v_matter uuid;
    v_client uuid;
    v_number text;
    v_type text;
    v_amount numeric;
    v_date date;
    v_cleared timestamptz;
    v_created timestamptz;
    v_bal matter_trust_balances%ROWTYPE;
    v_running numeric;
    v_entry uuid;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM bank_accounts
        WHERE bank_account_id = p_bank_account AND firm_id = v_firm AND kind = 'TRUST'
    ) THEN
        PERFORM aegis_trust_fail('BANK_ACCOUNT_INVALID', 'Imported trust history can only go into a '
            || 'trust bank account of this firm. Choose the trust account.');
    END IF;
    IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
        PERFORM aegis_trust_fail('INVALID_ROWS', 'The trust history must be a list of rows. '
            || 'Correct the import.');
    END IF;

    FOR v_row IN
        SELECT e.value FROM jsonb_array_elements(p_rows) WITH ORDINALITY AS e(value, n) ORDER BY e.n
    LOOP
        v_matter := (v_row ->> 'matter_id')::uuid;
        v_type := v_row ->> 'entry_type';
        v_amount := (v_row ->> 'amount')::numeric;
        v_date := (v_row ->> 'transaction_date')::date;
        v_cleared := (v_row ->> 'cleared_at')::timestamptz;
        v_created := coalesce((v_row ->> 'created_at')::timestamptz, clock_timestamp());

        SELECT client_id, matter_number INTO v_client, v_number
        FROM matters WHERE matter_id = v_matter AND firm_id = v_firm;
        IF NOT FOUND THEN
            PERFORM aegis_trust_fail('MATTER_NOT_FOUND', 'The matter was not found in this firm. '
                || 'Choose an existing matter.');
        END IF;
        IF v_type IS NULL OR v_type NOT IN ('DEPOSIT', 'DISBURSEMENT', 'REFUND', 'INVOICE_APPLICATION') THEN
            PERFORM aegis_trust_fail('INVALID_ENTRY_TYPE', 'Imported trust history can hold deposits, '
                || 'disbursements, refunds and invoice applications only.');
        END IF;
        IF v_amount IS NULL OR v_amount = 0 OR v_amount <> round(v_amount, 2)
            OR (v_type = 'DEPOSIT' AND v_amount < 0)
            OR (v_type <> 'DEPOSIT' AND v_amount > 0) THEN
            PERFORM aegis_trust_fail('INVALID_AMOUNT', 'The amount must be in whole cents, positive for '
                || 'a deposit and negative for money out. Correct the amount.');
        END IF;
        IF v_date IS NULL THEN
            PERFORM aegis_trust_fail('DATE_REQUIRED', 'Every trust row needs its date. Enter the date.');
        END IF;
        PERFORM aegis_assert_period_open(v_firm, v_date);

        INSERT INTO matter_trust_balances (matter_id, firm_id, bank_account_id)
        VALUES (v_matter, v_firm, p_bank_account)
        ON CONFLICT (matter_id) DO NOTHING;
        SELECT * INTO v_bal FROM matter_trust_balances
        WHERE matter_id = v_matter AND firm_id = v_firm FOR UPDATE;
        IF v_bal.bank_account_id <> p_bank_account THEN
            PERFORM aegis_trust_fail('BANK_ACCOUNT_MISMATCH', 'Matter ' || v_number || ' holds its '
                || 'trust money in another bank account. Use that account.');
        END IF;
        v_running := v_bal.balance + v_amount;
        IF v_running < 0 THEN
            PERFORM aegis_trust_fail('TRUST_NEGATIVE', 'A row takes the trust balance of matter '
                || v_number || ' below zero. Check the amount and the order of the trust rows.');
        END IF;

        INSERT INTO trust_ledger_entries (
            firm_id, matter_id, client_id, bank_account_id, entry_type, amount, running_balance,
            transaction_date, cleared_at, payment_method, reference_number, payor_payee, memo,
            created_by, created_at
        ) VALUES (
            v_firm, v_matter, v_client, p_bank_account, v_type, v_amount, v_running, v_date,
            CASE WHEN v_type = 'DEPOSIT' THEN v_cleared END,
            nullif(v_row ->> 'payment_method', ''), nullif(v_row ->> 'reference_number', ''),
            nullif(v_row ->> 'payor_payee', ''), coalesce(nullif(v_row ->> 'memo', ''), 'Imported'),
            v_user, v_created
        ) RETURNING entry_id INTO v_entry;

        IF v_type = 'DEPOSIT' AND v_cleared IS NOT NULL THEN
            INSERT INTO trust_deposit_clearances (firm_id, entry_id, cleared_at, cleared_by)
            VALUES (v_firm, v_entry, v_cleared, v_user);
        END IF;
        UPDATE matter_trust_balances
        SET balance = v_running,
            cleared_balance = cleared_balance
                + CASE WHEN v_type = 'DEPOSIT' AND v_cleared IS NULL THEN 0 ELSE v_amount END
        WHERE matter_id = v_matter;
        RETURN NEXT v_entry;
    END LOOP;
    RETURN;
END
$$
"""


def upgrade() -> None:
    op.execute(IMPORT_FUNCTION)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO aegis_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
