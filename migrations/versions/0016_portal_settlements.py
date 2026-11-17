"""Portal, checkout payments, email filing and contingency settlements (0016).

Adds portal accounts and their activity log, simulated checkout payments, filed emails, settlement
statements with their lines, and ``trust_disbursement_requests.settlement_line_id``. Guards live in
the database: portal activity is insert-only (``PORTAL_ACTIVITY_IMMUTABLE``), a checkout payment
moves ``PENDING`` to ``SETTLED`` or ``FAILED`` and ``SETTLED`` to ``RETURNED`` only
(``CHECKOUT_STATUS``), settlement lines change only while the statement is a draft
(``STATEMENT_LOCKED``), a statement leaves draft only when its lines balance
(``STATEMENT_UNBALANCED``) and moves forward only (``STATEMENT_STATUS``), and a payout that names a
statement line needs a signed statement on the same matter (``SETTLEMENT_NOT_SIGNED``) and may never
exceed the line (``SETTLEMENT_LINE_EXCEEDED``). Requests without a line are not affected.

Revision ID: 0016_portal_settlements
Revises: 0015_calendar_event_delete
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0016_portal_settlements"
down_revision: str | None = "0015_calendar_event_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = (
    "portal_accounts",
    "portal_activity",
    "checkout_payments",
    "checkout_payment_invoices",
    "filed_emails",
    "settlement_statements",
    "settlement_lines",
)

# Tables that may be updated, and tables that are insert-only.
MUTABLE = ("portal_accounts", "checkout_payments", "settlement_statements", "settlement_lines")
INSERT_ONLY = ("portal_activity", "checkout_payment_invoices", "filed_emails")

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("portal_accounts", "checkout_payments", "settlement_statements", "settlement_lines")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "portal_accounts": ("account_id",),
    "portal_activity": ("activity_id",),
    "checkout_payments": ("checkout_id",),
    "checkout_payment_invoices": ("checkout_id", "invoice_id"),
    "filed_emails": ("email_id",),
    "settlement_statements": ("statement_id",),
    "settlement_lines": ("line_id",),
}

FUNCTIONS = (
    "aegis_portal_activity_guard()",
    "aegis_checkout_guard()",
    "aegis_settlement_statement_guard()",
    "aegis_settlement_line_guard()",
    "aegis_settlement_payout_guard()",
)

PAYOUT_GUARD = "trust_disbursement_requests_settlement_guard"

# (trigger name, table, timing and events, function)
GUARDS = (
    ("portal_activity_guard", "portal_activity", "BEFORE UPDATE OR DELETE", "aegis_portal_activity_guard()"),
    ("checkout_payments_guard", "checkout_payments", "BEFORE UPDATE", "aegis_checkout_guard()"),
    (
        "settlement_statements_guard",
        "settlement_statements",
        "BEFORE INSERT OR UPDATE",
        "aegis_settlement_statement_guard()",
    ),
    (
        "settlement_lines_guard",
        "settlement_lines",
        "BEFORE INSERT OR UPDATE OR DELETE",
        "aegis_settlement_line_guard()",
    ),
    (
        PAYOUT_GUARD,
        "trust_disbursement_requests",
        "BEFORE INSERT OR UPDATE OF status, amount, matter_id, settlement_line_id",
        "aegis_settlement_payout_guard()",
    ),
)

PORTAL_STATUS = ("INVITED", "ACTIVE", "DISABLED")
ACTIVITY_KIND = ("SIGN_IN", "VIEW_INVOICE", "DOWNLOAD_INVOICE", "VIEW_TRUST_STATEMENT", "START_PAYMENT")
CHECKOUT_METHOD = ("CARD", "ACH")
CHECKOUT_STATUS = ("PENDING", "SETTLED", "FAILED", "RETURNED")
STATEMENT_STATUS = ("DRAFT", "SENT", "SIGNED", "VOID")
FEE_BASIS = ("PERCENT", "FIXED")
LINE_KIND = ("FEE", "COST", "LIEN", "OTHER_PAYEE", "CLIENT_NET")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"


def _user(column: str, *, required: bool = True) -> str:
    null = " NOT NULL" if required else ""
    return f"{column} uuid{null} REFERENCES users (user_id) ON DELETE RESTRICT"


CREATE_TABLES = (
    f"""
CREATE TABLE portal_accounts (
    account_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    contact_id uuid NOT NULL REFERENCES client_contacts (contact_id) ON DELETE RESTRICT,
    email citext NOT NULL,
    display_name varchar(200) NOT NULL,
    status varchar(20) NOT NULL DEFAULT 'INVITED',
    invite_token_hash char(64),
    {_user("invited_by")},
    invited_at timestamptz NOT NULL DEFAULT now(),
    activated_at timestamptz,
    last_sign_in_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT portal_accounts_contact_id_key UNIQUE (contact_id),
    CONSTRAINT portal_accounts_invite_token_hash_key UNIQUE (invite_token_hash),
    CONSTRAINT portal_accounts_status_check CHECK ({_in("status", PORTAL_STATUS)}),
    CONSTRAINT portal_accounts_activated_at_check CHECK (
        (status <> 'INVITED' OR activated_at IS NULL)
        AND (status <> 'ACTIVE' OR activated_at IS NOT NULL)
    )
)""",
    f"""
CREATE TABLE portal_activity (
    activity_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    account_id uuid NOT NULL REFERENCES portal_accounts (account_id) ON DELETE RESTRICT,
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    kind varchar(30) NOT NULL,
    object_id uuid,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT portal_activity_kind_check CHECK ({_in("kind", ACTIVITY_KIND)})
)""",
    f"""
CREATE TABLE checkout_payments (
    checkout_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    account_id uuid REFERENCES portal_accounts (account_id) ON DELETE RESTRICT,
    method varchar(10) NOT NULL,
    amount numeric(14,2) NOT NULL,
    fee_amount numeric(14,2) NOT NULL DEFAULT 0,
    status varchar(20) NOT NULL DEFAULT 'PENDING',
    payment_id uuid REFERENCES payments (payment_id) ON DELETE RESTRICT,
    failure_reason text,
    {_user("decided_by", required=False)},
    decided_at timestamptz,
    started_at timestamptz NOT NULL DEFAULT now(),
    {CREATED},
    {UPDATED},
    CONSTRAINT checkout_payments_payment_id_key UNIQUE (payment_id),
    CONSTRAINT checkout_payments_method_check CHECK ({_in("method", CHECKOUT_METHOD)}),
    CONSTRAINT checkout_payments_status_check CHECK ({_in("status", CHECKOUT_STATUS)}),
    CONSTRAINT checkout_payments_amount_check CHECK (amount > 0),
    CONSTRAINT checkout_payments_fee_amount_check CHECK (fee_amount >= 0),
    CONSTRAINT checkout_payments_payment_id_check CHECK (
        (payment_id IS NOT NULL) = (status IN ('SETTLED', 'RETURNED'))
    ),
    CONSTRAINT checkout_payments_failure_reason_check CHECK (
        (failure_reason IS NOT NULL) = (status = 'FAILED')
    )
)""",
    f"""
CREATE TABLE checkout_payment_invoices (
    {FIRM},
    checkout_id uuid NOT NULL REFERENCES checkout_payments (checkout_id) ON DELETE RESTRICT,
    invoice_id uuid NOT NULL REFERENCES invoices (invoice_id) ON DELETE RESTRICT,
    amount numeric(14,2) NOT NULL,
    PRIMARY KEY (checkout_id, invoice_id),
    CONSTRAINT checkout_payment_invoices_amount_check CHECK (amount > 0)
)""",
    f"""
CREATE TABLE filed_emails (
    email_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    {_user("filed_by")},
    message_id varchar(300) NOT NULL,
    from_address varchar(254) NOT NULL,
    from_name varchar(200),
    to_addresses text[] NOT NULL DEFAULT '{{}}',
    cc_addresses text[] NOT NULL DEFAULT '{{}}',
    subject varchar(300) NOT NULL,
    sent_at timestamptz NOT NULL,
    body_text text NOT NULL,
    attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
    word_count integer NOT NULL DEFAULT 0,
    signal_id uuid REFERENCES activity_signals (signal_id) ON DELETE RESTRICT,
    filed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT filed_emails_firm_id_matter_id_message_id_key UNIQUE (firm_id, matter_id, message_id),
    CONSTRAINT filed_emails_word_count_check CHECK (word_count >= 0)
)""",
    f"""
CREATE TABLE settlement_statements (
    statement_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    status varchar(10) NOT NULL DEFAULT 'DRAFT',
    gross_amount numeric(14,2) NOT NULL,
    fee_basis varchar(10) NOT NULL,
    fee_percent numeric(7,4),
    fee_amount numeric(14,2) NOT NULL,
    client_net numeric(14,2) NOT NULL,
    deposit_entry_id uuid REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    signature_request_id uuid REFERENCES signature_requests (request_id) ON DELETE RESTRICT,
    {_user("prepared_by")},
    sent_at timestamptz,
    signed_at timestamptz,
    void_reason text,
    {CREATED},
    {UPDATED},
    CONSTRAINT settlement_statements_status_check CHECK ({_in("status", STATEMENT_STATUS)}),
    CONSTRAINT settlement_statements_fee_basis_check CHECK ({_in("fee_basis", FEE_BASIS)}),
    CONSTRAINT settlement_statements_gross_amount_check CHECK (gross_amount > 0),
    CONSTRAINT settlement_statements_fee_amount_check CHECK (fee_amount >= 0),
    CONSTRAINT settlement_statements_client_net_check CHECK (client_net >= 0),
    CONSTRAINT settlement_statements_fee_percent_check CHECK (
        (fee_percent IS NOT NULL) = (fee_basis = 'PERCENT')
    ),
    CONSTRAINT settlement_statements_fee_percent_range_check CHECK (
        fee_percent IS NULL OR (fee_percent >= 0 AND fee_percent <= 100)
    ),
    CONSTRAINT settlement_statements_signature_request_check CHECK (
        signature_request_id IS NOT NULL OR status NOT IN ('SENT', 'SIGNED')
    ),
    CONSTRAINT settlement_statements_signed_at_check CHECK ((signed_at IS NOT NULL) = (status = 'SIGNED'))
)""",
    f"""
CREATE TABLE settlement_lines (
    line_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    statement_id uuid NOT NULL REFERENCES settlement_statements (statement_id) ON DELETE RESTRICT,
    kind varchar(20) NOT NULL,
    payee varchar(200) NOT NULL,
    description text NOT NULL DEFAULT '',
    amount numeric(14,2) NOT NULL,
    sort_order integer NOT NULL DEFAULT 0,
    {CREATED},
    {UPDATED},
    CONSTRAINT settlement_lines_kind_check CHECK ({_in("kind", LINE_KIND)}),
    CONSTRAINT settlement_lines_amount_check CHECK (amount >= 0)
)""",
)

ADD_LINE_COLUMN = (
    "ALTER TABLE trust_disbursement_requests "
    "ADD COLUMN settlement_line_id uuid REFERENCES settlement_lines (line_id) ON DELETE RESTRICT"
)

INDEXES = (
    "CREATE INDEX portal_accounts_firm_client_idx ON portal_accounts (firm_id, client_id)",
    "CREATE INDEX portal_activity_firm_client_idx ON portal_activity (firm_id, client_id, occurred_at)",
    "CREATE INDEX portal_activity_account_idx ON portal_activity (account_id)",
    "CREATE INDEX checkout_payments_firm_client_idx ON checkout_payments (firm_id, client_id)",
    "CREATE INDEX checkout_payment_invoices_invoice_idx ON checkout_payment_invoices (invoice_id)",
    "CREATE INDEX filed_emails_firm_matter_idx ON filed_emails (firm_id, matter_id)",
    "CREATE INDEX settlement_statements_firm_matter_idx ON settlement_statements (firm_id, matter_id)",
    "CREATE INDEX settlement_lines_statement_idx ON settlement_lines (statement_id)",
    "CREATE INDEX trust_disbursement_requests_settlement_line_idx "
    "ON trust_disbursement_requests (settlement_line_id)",
)

PORTAL_ACTIVITY_GUARD_FUNCTION = """
CREATE FUNCTION aegis_portal_activity_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001',
        MESSAGE = 'PORTAL_ACTIVITY_IMMUTABLE: Portal activity cannot be changed or deleted.';
END
$$
"""

CHECKOUT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_checkout_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status <> OLD.status AND NOT (
        (OLD.status = 'PENDING' AND NEW.status IN ('SETTLED', 'FAILED'))
        OR (OLD.status = 'SETTLED' AND NEW.status = 'RETURNED')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CHECKOUT_STATUS: A checkout payment can '
            || 'only go from pending to settled or failed, or from settled to returned.';
    END IF;
    RETURN NEW;
END
$$
"""

STATEMENT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_settlement_statement_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_fee_count integer;
    v_fee_sum numeric;
    v_net_count integer;
    v_net_sum numeric;
    v_total numeric;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'DRAFT' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'STATEMENT_STATUS: A settlement statement starts as a draft.';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'DRAFT' AND (
        NEW.matter_id <> OLD.matter_id
        OR NEW.gross_amount <> OLD.gross_amount
        OR NEW.fee_basis <> OLD.fee_basis
        OR NEW.fee_percent IS DISTINCT FROM OLD.fee_percent
        OR NEW.fee_amount <> OLD.fee_amount
        OR NEW.client_net <> OLD.client_net
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_LOCKED: The amounts of a '
            || 'statement that has left draft cannot change.';
    END IF;
    IF NEW.status <> OLD.status THEN
        IF NOT (
            (OLD.status = 'DRAFT' AND NEW.status IN ('SENT', 'VOID'))
            OR (OLD.status = 'SENT' AND NEW.status IN ('SIGNED', 'VOID'))
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_STATUS: A statement moves '
                || 'from draft to sent to signed, or from draft or sent to void.';
        END IF;
        IF OLD.status = 'DRAFT' AND NEW.status = 'SENT' THEN
            SELECT count(*) FILTER (WHERE kind = 'FEE'),
                   coalesce(sum(amount) FILTER (WHERE kind = 'FEE'), 0),
                   count(*) FILTER (WHERE kind = 'CLIENT_NET'),
                   coalesce(sum(amount) FILTER (WHERE kind = 'CLIENT_NET'), 0),
                   coalesce(sum(amount), 0)
            INTO v_fee_count, v_fee_sum, v_net_count, v_net_sum, v_total
            FROM settlement_lines WHERE statement_id = NEW.statement_id;
            IF v_fee_count <> 1 OR v_fee_sum <> NEW.fee_amount THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_UNBALANCED: The statement '
                    || 'needs exactly one fee line equal to the fee.';
            END IF;
            IF v_net_count <> 1 OR v_net_sum <> NEW.client_net THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_UNBALANCED: The statement '
                    || 'needs exactly one client net line equal to the client net.';
            END IF;
            IF v_total <> NEW.gross_amount THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_UNBALANCED: The lines '
                    || 'must add up to the gross settlement.';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

LINE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_settlement_line_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_status text;
BEGIN
    SELECT status INTO v_status FROM settlement_statements
    WHERE statement_id = CASE WHEN TG_OP = 'DELETE' THEN OLD.statement_id ELSE NEW.statement_id END;
    IF v_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'STATEMENT_LOCKED: Lines change only while the statement is a draft.';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.statement_id <> OLD.statement_id THEN
        SELECT status INTO v_status FROM settlement_statements WHERE statement_id = OLD.statement_id;
        IF v_status IS DISTINCT FROM 'DRAFT' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'STATEMENT_LOCKED: Lines change only while the statement is a draft.';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$
"""

PAYOUT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_settlement_payout_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_line record;
    v_others numeric;
BEGIN
    IF NEW.settlement_line_id IS NULL OR NEW.status NOT IN ('PENDING', 'APPROVED') THEN
        RETURN NEW;
    END IF;
    SELECT sl.amount AS amount, ss.status AS status, ss.matter_id AS matter_id
    INTO v_line
    FROM settlement_lines sl JOIN settlement_statements ss ON ss.statement_id = sl.statement_id
    WHERE sl.line_id = NEW.settlement_line_id
    FOR UPDATE OF sl;
    IF NOT FOUND OR v_line.status <> 'SIGNED' OR v_line.matter_id <> NEW.matter_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SETTLEMENT_NOT_SIGNED: A payout from a '
            || 'settlement line needs a signed statement on the same matter.';
    END IF;
    SELECT coalesce(sum(amount), 0) INTO v_others FROM trust_disbursement_requests
    WHERE settlement_line_id = NEW.settlement_line_id
      AND status IN ('PENDING', 'APPROVED')
      AND request_id <> NEW.request_id;
    IF v_others + NEW.amount > v_line.amount THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SETTLEMENT_LINE_EXCEEDED: The pending and '
            || 'approved payouts for this line would add up to more than the line amount.';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    for ddl in CREATE_TABLES:
        op.execute(ddl)
    op.execute(ADD_LINE_COLUMN)
    for ddl in INDEXES:
        op.execute(ddl)

    # Triggers: updated_at, audit log, and the guards.
    for table in TOUCHED:
        op.execute(
            f"CREATE TRIGGER {table}_touch BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aegis_touch_updated_at()"
        )
    for table, key_columns in AUDITED.items():
        args = ", ".join(repr(column) for column in key_columns)
        op.execute(
            f"CREATE TRIGGER {table}_audit AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION aegis_audit_row({args})"
        )
    for ddl in (
        PORTAL_ACTIVITY_GUARD_FUNCTION,
        CHECKOUT_GUARD_FUNCTION,
        STATEMENT_GUARD_FUNCTION,
        LINE_GUARD_FUNCTION,
        PAYOUT_GUARD_FUNCTION,
    ):
        op.execute(ddl)
    for name, table, timing, function in GUARDS:
        op.execute(f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}")

    # The application role and row-level security. The guards limit what may change.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(MUTABLE)} TO aegis_app")
    op.execute("GRANT DELETE ON settlement_lines TO aegis_app")
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(INSERT_ONLY)} TO aegis_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_firm_isolation ON {table} FOR ALL TO aegis_app "
            "USING (firm_id = aegis_current_firm()) WITH CHECK (firm_id = aegis_current_firm())"
        )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER IF EXISTS {PAYOUT_GUARD} ON trust_disbursement_requests")
    op.execute("ALTER TABLE trust_disbursement_requests DROP COLUMN IF EXISTS settlement_line_id")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
