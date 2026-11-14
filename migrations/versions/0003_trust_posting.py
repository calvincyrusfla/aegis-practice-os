"""Trust posting: hold periods, clearances, disbursement requests and the posting functions.

After this revision the application role can no longer insert trust ledger rows directly.
Every trust movement goes through a SECURITY DEFINER function that locks the matter's
balance row first, so concurrent movements on one matter are serialised.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("trust_hold_periods", "trust_deposit_clearances", "trust_disbursement_requests")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "trust_hold_periods": ("firm_id", "payment_method"),
    "trust_deposit_clearances": ("clearance_id",),
    "trust_disbursement_requests": ("request_id",),
}

# Functions the application role may call.
PUBLIC_FUNCTIONS = (
    "aegis_trust_deposit(uuid, uuid, numeric, date, text, text, text, text)",
    "aegis_trust_clear_deposit(uuid, timestamptz)",
    "aegis_trust_request(uuid, uuid, text, numeric, text, text, text)",
    "aegis_trust_decide(uuid, boolean, text)",
    "aegis_trust_reverse(uuid, text)",
    "aegis_trust_available(uuid)",
)

# Helpers used inside the functions above only.
PRIVATE_FUNCTIONS = (
    "aegis_trust_fail(text, text)",
    "aegis_trust_money(numeric)",
    "aegis_trust_firm()",
    "aegis_trust_actor(uuid)",
    "aegis_trust_today(uuid)",
)

HOLD_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH")
REQUEST_ENTRY_TYPE = ("DISBURSEMENT", "REFUND", "INVOICE_APPLICATION", "TRANSFER_OUT")
REQUEST_STATUS = ("PENDING", "APPROVED", "REJECTED", "CANCELLED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
DEFINER = "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog"

CREATE_TABLES = (
    f"""
CREATE TABLE trust_hold_periods (
    {FIRM},
    payment_method varchar(30) NOT NULL,
    hold_days integer NOT NULL,
    PRIMARY KEY (firm_id, payment_method),
    CONSTRAINT trust_hold_periods_payment_method_check CHECK ({_in("payment_method", HOLD_METHOD)}),
    CONSTRAINT trust_hold_periods_hold_days_check CHECK (hold_days >= 0)
)""",
    f"""
CREATE TABLE trust_deposit_clearances (
    clearance_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    entry_id uuid NOT NULL REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    cleared_at timestamptz NOT NULL,
    cleared_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {CREATED},
    CONSTRAINT trust_deposit_clearances_entry_id_key UNIQUE (entry_id)
)""",
    f"""
CREATE TABLE trust_disbursement_requests (
    request_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT,
    amount numeric(14,2) NOT NULL,
    entry_type varchar(30) NOT NULL,
    payee varchar(200) NOT NULL,
    memo text NOT NULL,
    reference_number varchar(60),
    requested_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    requested_at timestamptz NOT NULL DEFAULT now(),
    status varchar(30) NOT NULL DEFAULT 'PENDING',
    decided_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    decided_at timestamptz,
    decision_note text,
    posted_entry_id uuid REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    CONSTRAINT trust_disbursement_requests_amount_check CHECK (amount > 0),
    CONSTRAINT trust_disbursement_requests_entry_type_check CHECK ({_in("entry_type", REQUEST_ENTRY_TYPE)}),
    CONSTRAINT trust_disbursement_requests_status_check CHECK ({_in("status", REQUEST_STATUS)}),
    CONSTRAINT trust_disbursement_requests_not_self_check CHECK (decided_by <> requested_by),
    CONSTRAINT trust_disbursement_requests_decision_state_check CHECK (
        (status = 'PENDING' AND decided_at IS NULL AND posted_entry_id IS NULL)
        OR (status = 'APPROVED' AND decided_at IS NOT NULL AND posted_entry_id IS NOT NULL)
        OR (status IN ('REJECTED', 'CANCELLED') AND decided_at IS NOT NULL AND posted_entry_id IS NULL)
    )
)""",
)

INDEXES = (
    "CREATE INDEX trust_deposit_clearances_firm_id_idx ON trust_deposit_clearances (firm_id)",
    "CREATE INDEX trust_disbursement_requests_firm_status_idx "
    "ON trust_disbursement_requests (firm_id, status)",
    "CREATE INDEX trust_disbursement_requests_matter_idx ON trust_disbursement_requests (matter_id)",
)

HELPERS = (
    """
CREATE FUNCTION aegis_trust_fail(p_code text, p_message text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = p_code || ': ' || p_message;
END
$$
""",
    """
CREATE FUNCTION aegis_trust_money(p_amount numeric) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT '$' || to_char(p_amount, 'FM999,999,999,990.00')
$$
""",
    """
CREATE FUNCTION aegis_trust_firm() RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path = public, pg_catalog AS $$
DECLARE
    v_firm uuid := aegis_current_firm();
BEGIN
    IF v_firm IS NULL THEN
        PERFORM aegis_trust_fail('FIRM_REQUIRED', 'No firm is set for this session, so no trust '
            || 'movement can be posted. Open the session for a firm and try again.');
    END IF;
    RETURN v_firm;
END
$$
""",
    """
CREATE FUNCTION aegis_trust_actor(p_firm uuid) RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path = public, pg_catalog AS $$
DECLARE
    v_user uuid := nullif(current_setting('app.user_id', true), '')::uuid;
BEGIN
    IF v_user IS NULL OR NOT EXISTS (
        SELECT 1 FROM users WHERE user_id = v_user AND firm_id = p_firm AND status = 'ACTIVE'
    ) THEN
        PERFORM aegis_trust_fail('USER_REQUIRED', 'Trust movements must name the active user of '
            || 'this firm who makes them. Sign in as an active user and try again.');
    END IF;
    RETURN v_user;
END
$$
""",
    """
CREATE FUNCTION aegis_trust_today(p_firm uuid) RETURNS date
LANGUAGE sql STABLE SET search_path = public, pg_catalog AS $$
    SELECT (now() AT TIME ZONE timezone)::date FROM firms WHERE firm_id = p_firm
$$
""",
)

DEPOSIT_FUNCTION = f"""
CREATE FUNCTION aegis_trust_deposit(
    p_matter uuid, p_bank_account uuid, p_amount numeric, p_date date,
    p_method text, p_reference text, p_payor text, p_memo text
) RETURNS uuid
{DEFINER} AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_client uuid;
    v_number text;
    v_bal matter_trust_balances%ROWTYPE;
    v_cleared_at timestamptz;
    v_entry uuid;
BEGIN
    SELECT client_id, matter_number INTO v_client, v_number
    FROM matters WHERE matter_id = p_matter AND firm_id = v_firm;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('MATTER_NOT_FOUND', 'The matter was not found in this firm. '
            || 'Choose an existing matter.');
    END IF;
    IF p_amount IS NULL OR p_amount <= 0 OR p_amount <> round(p_amount, 2) THEN
        PERFORM aegis_trust_fail('INVALID_AMOUNT', 'A deposit must be more than $0.00 in whole cents. '
            || 'Correct the amount.');
    END IF;
    IF p_date IS NULL THEN
        PERFORM aegis_trust_fail('DATE_REQUIRED', 'A deposit needs the date it was received. '
            || 'Enter the date.');
    END IF;
    IF p_method IS NULL OR p_method NOT IN ('CHECK', 'ACH', 'WIRE', 'CARD', 'CASH', 'INTERNAL') THEN
        PERFORM aegis_trust_fail('INVALID_METHOD', 'The payment method must be check, ACH, wire, card, '
            || 'cash or internal. Choose one of these.');
    END IF;
    IF nullif(btrim(p_payor), '') IS NULL THEN
        PERFORM aegis_trust_fail('PAYOR_REQUIRED', 'A deposit must record who paid it. Enter the payor.');
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM bank_accounts
        WHERE bank_account_id = p_bank_account AND firm_id = v_firm AND kind = 'TRUST' AND is_active
    ) THEN
        PERFORM aegis_trust_fail('BANK_ACCOUNT_INVALID', 'Trust money can only go into an active trust '
            || 'bank account of this firm. Choose the trust account.');
    END IF;

    INSERT INTO matter_trust_balances (matter_id, firm_id, bank_account_id)
    VALUES (p_matter, v_firm, p_bank_account)
    ON CONFLICT (matter_id) DO NOTHING;
    SELECT * INTO v_bal FROM matter_trust_balances
    WHERE matter_id = p_matter AND firm_id = v_firm FOR UPDATE;
    IF v_bal.bank_account_id <> p_bank_account THEN
        PERFORM aegis_trust_fail('BANK_ACCOUNT_MISMATCH', 'Matter ' || v_number || ' holds its trust '
            || 'money in another bank account. Deposit into that account.');
    END IF;

    IF p_method IN ('WIRE', 'INTERNAL') THEN
        v_cleared_at := now();
    END IF;
    INSERT INTO trust_ledger_entries (
        firm_id, matter_id, client_id, bank_account_id, entry_type, amount, running_balance,
        transaction_date, cleared_at, payment_method, reference_number, payor_payee, memo, created_by
    ) VALUES (
        v_firm, p_matter, v_client, p_bank_account, 'DEPOSIT', p_amount, v_bal.balance + p_amount,
        p_date, v_cleared_at, p_method, nullif(btrim(p_reference), ''), btrim(p_payor),
        coalesce(nullif(btrim(p_memo), ''), 'Deposit'), v_user
    ) RETURNING entry_id INTO v_entry;

    IF v_cleared_at IS NOT NULL THEN
        INSERT INTO trust_deposit_clearances (firm_id, entry_id, cleared_at, cleared_by)
        VALUES (v_firm, v_entry, v_cleared_at, v_user);
    END IF;
    UPDATE matter_trust_balances
    SET balance = balance + p_amount,
        cleared_balance = cleared_balance + CASE WHEN v_cleared_at IS NULL THEN 0 ELSE p_amount END
    WHERE matter_id = p_matter;
    RETURN v_entry;
END
$$
"""

CLEAR_FUNCTION = f"""
CREATE FUNCTION aegis_trust_clear_deposit(p_entry uuid, p_cleared_at timestamptz) RETURNS void
{DEFINER} AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_entry trust_ledger_entries%ROWTYPE;
    v_bal matter_trust_balances%ROWTYPE;
BEGIN
    SELECT * INTO v_entry FROM trust_ledger_entries WHERE entry_id = p_entry AND firm_id = v_firm;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('ENTRY_NOT_FOUND', 'The trust entry was not found in this firm. '
            || 'Choose an existing entry.');
    END IF;
    SELECT * INTO v_bal FROM matter_trust_balances
    WHERE matter_id = v_entry.matter_id AND firm_id = v_firm FOR UPDATE;
    IF v_entry.entry_type NOT IN ('DEPOSIT', 'TRANSFER_IN') THEN
        PERFORM aegis_trust_fail('NOT_A_DEPOSIT', 'Only deposits can be marked cleared. '
            || 'Choose the deposit entry.');
    END IF;
    IF EXISTS (SELECT 1 FROM trust_deposit_clearances WHERE entry_id = p_entry) THEN
        PERFORM aegis_trust_fail('ALREADY_CLEARED', 'This deposit is already marked cleared. '
            || 'Nothing more is needed.');
    END IF;
    IF EXISTS (SELECT 1 FROM trust_ledger_entries WHERE reverses_entry_id = p_entry) THEN
        PERFORM aegis_trust_fail('ALREADY_REVERSED', 'This deposit was reversed, so it cannot be '
            || 'marked cleared. Record a new deposit if the money arrived after all.');
    END IF;
    INSERT INTO trust_deposit_clearances (firm_id, entry_id, cleared_at, cleared_by)
    VALUES (v_firm, p_entry, coalesce(p_cleared_at, now()), v_user);
    UPDATE matter_trust_balances SET cleared_balance = cleared_balance + v_entry.amount
    WHERE matter_id = v_entry.matter_id;
END
$$
"""

REQUEST_FUNCTION = f"""
CREATE FUNCTION aegis_trust_request(
    p_matter uuid, p_bank_account uuid, p_entry_type text, p_amount numeric,
    p_payee text, p_memo text, p_reference text
) RETURNS uuid
{DEFINER} AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_client uuid;
    v_number text;
    v_bal matter_trust_balances%ROWTYPE;
    v_total numeric := 0;
    v_available numeric := 0;
    v_threshold numeric;
    v_entry uuid;
    v_request uuid;
BEGIN
    SELECT client_id, matter_number INTO v_client, v_number
    FROM matters WHERE matter_id = p_matter AND firm_id = v_firm;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('MATTER_NOT_FOUND', 'The matter was not found in this firm. '
            || 'Choose an existing matter.');
    END IF;
    IF p_entry_type IS NULL
        OR p_entry_type NOT IN ('DISBURSEMENT', 'REFUND', 'INVOICE_APPLICATION', 'TRANSFER_OUT') THEN
        PERFORM aegis_trust_fail('INVALID_ENTRY_TYPE', 'Money can leave trust only as a disbursement, '
            || 'refund, invoice application or transfer out. Choose one of these.');
    END IF;
    IF p_amount IS NULL OR p_amount <= 0 OR p_amount <> round(p_amount, 2) THEN
        PERFORM aegis_trust_fail('INVALID_AMOUNT', 'The amount must be more than $0.00 in whole cents. '
            || 'Correct the amount.');
    END IF;
    IF nullif(btrim(p_payee), '') IS NULL THEN
        PERFORM aegis_trust_fail('PAYEE_REQUIRED', 'Name who receives the money. Enter the payee.');
    END IF;
    IF nullif(btrim(p_memo), '') IS NULL THEN
        PERFORM aegis_trust_fail('MEMO_REQUIRED', 'Say what the money is for. Enter a memo.');
    END IF;

    SELECT * INTO v_bal FROM matter_trust_balances
    WHERE matter_id = p_matter AND firm_id = v_firm FOR UPDATE;
    IF FOUND THEN
        IF v_bal.bank_account_id <> p_bank_account THEN
            PERFORM aegis_trust_fail('BANK_ACCOUNT_MISMATCH', 'Matter ' || v_number || ' holds its '
                || 'trust money in another bank account. Pay from that account.');
        END IF;
        v_total := v_bal.balance - v_bal.pending_amount;
        v_available := greatest(v_bal.cleared_balance - v_bal.pending_amount, 0);
    END IF;
    IF p_amount > v_total THEN
        PERFORM aegis_trust_fail('TRUST_OVERDRAFT', 'This payment would take matter ' || v_number
            || ' below zero in trust. The available balance is ' || aegis_trust_money(v_available)
            || '. Reduce the amount or deposit funds first.');
    END IF;
    IF p_amount > v_available THEN
        PERFORM aegis_trust_fail('FUNDS_NOT_CLEARED', 'Only ' || aegis_trust_money(v_available)
            || ' of the trust money of matter ' || v_number || ' has cleared, and uncleared deposits '
            || 'cannot be paid out. Mark the deposit cleared once the bank confirms it, or reduce '
            || 'the amount.');
    END IF;

    SELECT disbursement_approval_threshold INTO v_threshold FROM firms WHERE firm_id = v_firm;
    IF p_amount < v_threshold THEN
        INSERT INTO trust_ledger_entries (
            firm_id, matter_id, client_id, bank_account_id, entry_type, amount, running_balance,
            transaction_date, reference_number, payor_payee, memo, created_by
        ) VALUES (
            v_firm, p_matter, v_client, p_bank_account, p_entry_type, -p_amount, v_bal.balance - p_amount,
            aegis_trust_today(v_firm), nullif(btrim(p_reference), ''), btrim(p_payee), btrim(p_memo), v_user
        ) RETURNING entry_id INTO v_entry;
        UPDATE matter_trust_balances
        SET balance = balance - p_amount, cleared_balance = cleared_balance - p_amount
        WHERE matter_id = p_matter;
        INSERT INTO trust_disbursement_requests (
            firm_id, matter_id, bank_account_id, amount, entry_type, payee, memo, reference_number,
            requested_by, status, decided_at, decision_note, posted_entry_id
        ) VALUES (
            v_firm, p_matter, p_bank_account, p_amount, p_entry_type, btrim(p_payee), btrim(p_memo),
            nullif(btrim(p_reference), ''), v_user, 'APPROVED', now(),
            'Below the approval threshold; posted at once.', v_entry
        ) RETURNING request_id INTO v_request;
    ELSE
        INSERT INTO trust_disbursement_requests (
            firm_id, matter_id, bank_account_id, amount, entry_type, payee, memo, reference_number,
            requested_by
        ) VALUES (
            v_firm, p_matter, p_bank_account, p_amount, p_entry_type, btrim(p_payee), btrim(p_memo),
            nullif(btrim(p_reference), ''), v_user
        ) RETURNING request_id INTO v_request;
        UPDATE matter_trust_balances SET pending_amount = pending_amount + p_amount
        WHERE matter_id = p_matter;
    END IF;
    RETURN v_request;
END
$$
"""

DECIDE_FUNCTION = f"""
CREATE FUNCTION aegis_trust_decide(p_request uuid, p_approve boolean, p_note text) RETURNS uuid
{DEFINER} AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_matter uuid;
    v_client uuid;
    v_bal matter_trust_balances%ROWTYPE;
    v_req trust_disbursement_requests%ROWTYPE;
    v_entry uuid;
BEGIN
    SELECT matter_id INTO v_matter FROM trust_disbursement_requests
    WHERE request_id = p_request AND firm_id = v_firm;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('REQUEST_NOT_FOUND', 'The disbursement request was not found in this '
            || 'firm. Choose an existing request.');
    END IF;
    SELECT * INTO v_bal FROM matter_trust_balances
    WHERE matter_id = v_matter AND firm_id = v_firm FOR UPDATE;
    SELECT * INTO v_req FROM trust_disbursement_requests WHERE request_id = p_request FOR UPDATE;
    IF v_req.requested_by = v_user THEN
        PERFORM aegis_trust_fail('SELF_APPROVAL', 'You requested this disbursement, so you cannot '
            || 'approve or reject it. Ask another authorised user to decide it.');
    END IF;
    IF v_req.status <> 'PENDING' THEN
        PERFORM aegis_trust_fail('NOT_PENDING', 'This request is already ' || lower(v_req.status)
            || ', so it cannot be decided again.');
    END IF;
    IF p_approve IS NULL THEN
        PERFORM aegis_trust_fail('DECISION_REQUIRED', 'Choose to approve or reject the request.');
    END IF;

    IF p_approve THEN
        IF v_req.amount > v_bal.cleared_balance THEN
            PERFORM aegis_trust_fail('FUNDS_NOT_CLEARED', 'Only ' || aegis_trust_money(v_bal.cleared_balance)
                || ' of this matter''s trust money has cleared. Wait for the deposit to clear.');
        END IF;
        SELECT client_id INTO v_client FROM matters WHERE matter_id = v_matter;
        INSERT INTO trust_ledger_entries (
            firm_id, matter_id, client_id, bank_account_id, entry_type, amount, running_balance,
            transaction_date, reference_number, payor_payee, memo, created_by
        ) VALUES (
            v_firm, v_matter, v_client, v_req.bank_account_id, v_req.entry_type, -v_req.amount,
            v_bal.balance - v_req.amount, aegis_trust_today(v_firm), v_req.reference_number,
            v_req.payee, v_req.memo, v_user
        ) RETURNING entry_id INTO v_entry;
        UPDATE matter_trust_balances
        SET balance = balance - v_req.amount,
            cleared_balance = cleared_balance - v_req.amount,
            pending_amount = pending_amount - v_req.amount
        WHERE matter_id = v_matter;
        UPDATE trust_disbursement_requests
        SET status = 'APPROVED', decided_by = v_user, decided_at = now(), decision_note = p_note,
            posted_entry_id = v_entry
        WHERE request_id = p_request;
        RETURN v_entry;
    END IF;

    UPDATE matter_trust_balances SET pending_amount = pending_amount - v_req.amount
    WHERE matter_id = v_matter;
    UPDATE trust_disbursement_requests
    SET status = 'REJECTED', decided_by = v_user, decided_at = now(), decision_note = p_note
    WHERE request_id = p_request;
    RETURN NULL;
END
$$
"""

REVERSE_FUNCTION = f"""
CREATE FUNCTION aegis_trust_reverse(p_entry uuid, p_reason text) RETURNS uuid
{DEFINER} AS $$
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_user uuid := aegis_trust_actor(v_firm);
    v_orig trust_ledger_entries%ROWTYPE;
    v_bal matter_trust_balances%ROWTYPE;
    v_number text;
    v_amount numeric;
    v_cleared_delta numeric := 0;
    v_balance numeric;
    v_cleared numeric;
    v_date date;
    v_entry uuid;
BEGIN
    IF length(btrim(coalesce(p_reason, ''))) < 10 THEN
        PERFORM aegis_trust_fail('REASON_REQUIRED', 'A reversal needs a reason of at least 10 '
            || 'characters. Say why the entry is being reversed.');
    END IF;
    SELECT * INTO v_orig FROM trust_ledger_entries WHERE entry_id = p_entry AND firm_id = v_firm;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('ENTRY_NOT_FOUND', 'The trust entry was not found in this firm. '
            || 'Choose an existing entry.');
    END IF;
    SELECT matter_number INTO v_number FROM matters WHERE matter_id = v_orig.matter_id;
    SELECT * INTO v_bal FROM matter_trust_balances
    WHERE matter_id = v_orig.matter_id AND firm_id = v_firm FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM aegis_trust_fail('BALANCE_MISSING', 'Matter ' || v_number || ' has no trust balance '
            || 'record, so the entry cannot be reversed. Ask support to check the ledger.');
    END IF;
    IF v_orig.entry_type = 'REVERSAL' THEN
        PERFORM aegis_trust_fail('CANNOT_REVERSE_REVERSAL', 'A reversal cannot itself be reversed. '
            || 'Post the corrected entry as a new movement.');
    END IF;
    IF EXISTS (SELECT 1 FROM trust_ledger_entries WHERE reverses_entry_id = p_entry) THEN
        PERFORM aegis_trust_fail('ALREADY_REVERSED', 'This entry was already reversed. '
            || 'Post the corrected entry as a new movement.');
    END IF;

    v_amount := -v_orig.amount;
    IF v_orig.amount < 0 OR EXISTS (SELECT 1 FROM trust_deposit_clearances WHERE entry_id = p_entry) THEN
        v_cleared_delta := v_amount;
    END IF;
    v_balance := v_bal.balance + v_amount;
    v_cleared := v_bal.cleared_balance + v_cleared_delta;
    IF v_balance < 0 OR v_cleared < v_bal.pending_amount OR v_cleared > v_balance THEN
        PERFORM aegis_trust_fail('TRUST_OVERDRAFT', 'Reversing this entry would take matter ' || v_number
            || ' below zero in trust. The available balance is '
            || aegis_trust_money(greatest(v_bal.cleared_balance - v_bal.pending_amount, 0))
            || '. Cover the shortfall first.');
    END IF;

    v_date := v_orig.transaction_date;
    IF EXISTS (
        SELECT 1 FROM accounting_periods
        WHERE firm_id = v_firm AND locked_at IS NOT NULL AND v_date BETWEEN period_start AND period_end
    ) THEN
        v_date := aegis_trust_today(v_firm);
    END IF;
    INSERT INTO trust_ledger_entries (
        firm_id, matter_id, client_id, bank_account_id, entry_type, amount, running_balance,
        transaction_date, payment_method, reference_number, payor_payee, memo, reverses_entry_id, created_by
    ) VALUES (
        v_firm, v_orig.matter_id, v_orig.client_id, v_orig.bank_account_id, 'REVERSAL', v_amount, v_balance,
        v_date, v_orig.payment_method, v_orig.reference_number, v_orig.payor_payee, btrim(p_reason),
        p_entry, v_user
    ) RETURNING entry_id INTO v_entry;
    UPDATE matter_trust_balances SET balance = v_balance, cleared_balance = v_cleared
    WHERE matter_id = v_orig.matter_id;
    RETURN v_entry;
END
$$
"""

AVAILABLE_FUNCTION = f"""
CREATE FUNCTION aegis_trust_available(p_matter uuid)
RETURNS TABLE (balance numeric, cleared_balance numeric, pending_amount numeric, available numeric)
{DEFINER} AS $$
#variable_conflict use_column
DECLARE
    v_firm uuid := aegis_trust_firm();
    v_bal matter_trust_balances%ROWTYPE;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM matters m WHERE m.matter_id = p_matter AND m.firm_id = v_firm) THEN
        PERFORM aegis_trust_fail('MATTER_NOT_FOUND', 'The matter was not found in this firm. '
            || 'Choose an existing matter.');
    END IF;
    SELECT * INTO v_bal FROM matter_trust_balances b
    WHERE b.matter_id = p_matter AND b.firm_id = v_firm FOR SHARE;
    IF NOT FOUND THEN
        RETURN QUERY SELECT 0.00::numeric, 0.00::numeric, 0.00::numeric, 0.00::numeric;
        RETURN;
    END IF;
    RETURN QUERY SELECT v_bal.balance, v_bal.cleared_balance, v_bal.pending_amount,
        greatest(v_bal.cleared_balance - v_bal.pending_amount, 0.00::numeric);
END
$$
"""

POSTING_FUNCTIONS = (
    DEPOSIT_FUNCTION,
    CLEAR_FUNCTION,
    REQUEST_FUNCTION,
    DECIDE_FUNCTION,
    REVERSE_FUNCTION,
    AVAILABLE_FUNCTION,
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE matter_trust_balances ADD COLUMN pending_amount numeric(14,2) NOT NULL DEFAULT 0, "
        "ADD CONSTRAINT matter_trust_balances_pending_amount_check CHECK (pending_amount >= 0)"
    )
    for ddl in CREATE_TABLES:
        op.execute(ddl)
    for ddl in INDEXES:
        op.execute(ddl)
    for table, key_columns in AUDITED.items():
        args = ", ".join(repr(column) for column in key_columns)
        op.execute(
            f"CREATE TRIGGER {table}_audit AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION aegis_audit_row({args})"
        )

    for ddl in HELPERS:
        op.execute(ddl)
    for ddl in POSTING_FUNCTIONS:
        op.execute(ddl)
    for function in PRIVATE_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for function in PUBLIC_FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO aegis_app")

    # Ledger rows are written only by the functions above.
    op.execute("REVOKE INSERT ON trust_ledger_entries FROM aegis_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON trust_hold_periods TO aegis_app")
    op.execute("GRANT SELECT ON trust_deposit_clearances, trust_disbursement_requests TO aegis_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_firm_isolation ON {table} FOR ALL TO aegis_app "
            "USING (firm_id = aegis_current_firm()) WITH CHECK (firm_id = aegis_current_firm())"
        )


def downgrade() -> None:
    for function in PUBLIC_FUNCTIONS + PRIVATE_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    op.execute(
        "ALTER TABLE matter_trust_balances "
        "DROP CONSTRAINT IF EXISTS matter_trust_balances_pending_amount_check"
    )
    op.execute("ALTER TABLE matter_trust_balances DROP COLUMN IF EXISTS pending_amount")
    op.execute("GRANT INSERT ON trust_ledger_entries TO aegis_app")
