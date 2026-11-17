"""Payouts from a settlement line (0017).

Adds ``aegis_trust_request_for_line(line_id, bank_account_id, amount, memo)``. It loads the line and
its statement (which must be ``SIGNED``, else ``SETTLEMENT_NOT_SIGNED``), calls ``aegis_trust_request``
for the statement's matter as a ``DISBURSEMENT`` to the line's payee, and sets
``settlement_line_id`` on the new request in the same call. The payout guard of 0016 then checks the
line limit (``SETTLEMENT_LINE_EXCEEDED``), also for requests below the approval threshold that post
at once; a refused payout rolls the whole call back.

Revision ID: 0017_settlement_payouts
Revises: 0016_portal_settlements
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017_settlement_payouts"
down_revision: str | None = "0016_portal_settlements"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SIGNATURE = "aegis_trust_request_for_line(uuid, uuid, numeric, text)"

FUNCTION = """
CREATE FUNCTION aegis_trust_request_for_line(
    p_line uuid, p_bank_account uuid, p_amount numeric, p_memo text
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_line record;
    v_request uuid;
BEGIN
    SELECT sl.payee AS payee, ss.status AS status, ss.matter_id AS matter_id
    INTO v_line
    FROM settlement_lines sl JOIN settlement_statements ss ON ss.statement_id = sl.statement_id
    WHERE sl.line_id = p_line AND sl.firm_id = v_firm;
    IF NOT FOUND OR v_line.status <> 'SIGNED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SETTLEMENT_NOT_SIGNED: A payout from a '
            || 'settlement line needs a signed statement on the same matter.';
    END IF;
    v_request := aegis_trust_request(
        v_line.matter_id, p_bank_account, 'DISBURSEMENT', p_amount, v_line.payee, p_memo, NULL
    );
    UPDATE trust_disbursement_requests SET settlement_line_id = p_line WHERE request_id = v_request;
    RETURN v_request;
END
$$
"""


def upgrade() -> None:
    op.execute(FUNCTION)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO aegis_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
