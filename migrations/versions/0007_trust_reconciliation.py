"""Trust reconciliation: bank statements, statement lines and monthly three-way reconciliations.

A bank statement belongs to a trust account and is immutable once recorded. Its lines are
insert-only; the only change allowed is matching a line to a ledger entry, once. A reconciliation
compares the adjusted bank balance, the trust journal and the client ledger total for one month.
It can be signed off only when it balances and its statement adds up; a signed-off reconciliation
is final, and a newer reconciliation of the same account and month must supersede the earlier one.

Revision ID: 0007_trust_reconciliation
Revises: 0006_ar
Create Date: 2026-11-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_trust_reconciliation"
down_revision: str | None = "0006_ar"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = ("bank_statements", "bank_statement_lines", "trust_reconciliations")

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("trust_reconciliations",)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "bank_statements": ("statement_id",),
    "bank_statement_lines": ("line_id",),
    "trust_reconciliations": ("reconciliation_id",),
}

FUNCTIONS = (
    "aegis_bank_statement_guard()",
    "aegis_bank_statement_line_guard()",
    "aegis_trust_reconciliation_guard()",
)

GUARDS = {
    "bank_statements": "aegis_bank_statement_guard()",
    "bank_statement_lines": "aegis_bank_statement_line_guard()",
    "trust_reconciliations": "aegis_trust_reconciliation_guard()",
}

STATEMENT_SOURCE = ("SIMULATED", "IMPORTED")
RECONCILIATION_STATUS = ("DRAFT", "SIGNED_OFF")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED_BY = "created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT"
BANK = "bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"

CREATE_TABLES = (
    f"""
CREATE TABLE bank_statements (
    statement_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    {BANK},
    period_start date NOT NULL,
    period_end date NOT NULL,
    opening_balance numeric(14,2) NOT NULL,
    closing_balance numeric(14,2) NOT NULL,
    source varchar(30) NOT NULL,
    {CREATED_BY},
    {CREATED},
    CONSTRAINT bank_statements_bank_account_id_period_end_key UNIQUE (bank_account_id, period_end),
    CONSTRAINT bank_statements_source_check CHECK ({_in("source", STATEMENT_SOURCE)}),
    CONSTRAINT bank_statements_period_check CHECK (period_end >= period_start)
)""",
    f"""
CREATE TABLE bank_statement_lines (
    line_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    statement_id uuid NOT NULL REFERENCES bank_statements (statement_id) ON DELETE RESTRICT,
    posted_on date NOT NULL,
    amount numeric(14,2) NOT NULL,
    description text NOT NULL,
    reference varchar(100),
    matched_entry_id uuid REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    {CREATED},
    CONSTRAINT bank_statement_lines_matched_entry_id_key UNIQUE (matched_entry_id),
    CONSTRAINT bank_statement_lines_amount_check CHECK (amount <> 0)
)""",
    f"""
CREATE TABLE trust_reconciliations (
    reconciliation_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    {BANK},
    period_end date NOT NULL,
    statement_id uuid NOT NULL REFERENCES bank_statements (statement_id) ON DELETE RESTRICT,
    bank_balance numeric(14,2) NOT NULL,
    outstanding_deposits numeric(14,2) NOT NULL,
    outstanding_checks numeric(14,2) NOT NULL,
    adjusted_bank_balance numeric(14,2) NOT NULL,
    journal_balance numeric(14,2) NOT NULL,
    client_ledger_total numeric(14,2) NOT NULL,
    difference numeric(14,2) NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    signed_off_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    signed_off_at timestamptz,
    supersedes_id uuid REFERENCES trust_reconciliations (reconciliation_id) ON DELETE RESTRICT,
    {CREATED_BY},
    {CREATED},
    {UPDATED},
    CONSTRAINT trust_reconciliations_status_check CHECK ({_in("status", RECONCILIATION_STATUS)}),
    CONSTRAINT trust_reconciliations_signed_off_check CHECK (
        (status = 'SIGNED_OFF' AND signed_off_by IS NOT NULL AND signed_off_at IS NOT NULL)
        OR (status <> 'SIGNED_OFF' AND signed_off_by IS NULL AND signed_off_at IS NULL)
    ),
    CONSTRAINT trust_reconciliations_adjusted_check CHECK (
        adjusted_bank_balance = bank_balance + outstanding_deposits - outstanding_checks
    ),
    CONSTRAINT trust_reconciliations_difference_check CHECK (
        difference = greatest(
            abs(adjusted_bank_balance - journal_balance), abs(journal_balance - client_ledger_total)
        )
    )
)""",
)

INDEXES = (
    "CREATE INDEX bank_statements_firm_id_idx ON bank_statements (firm_id)",
    "CREATE INDEX bank_statement_lines_statement_id_idx ON bank_statement_lines (statement_id)",
    "CREATE INDEX bank_statement_lines_firm_id_idx ON bank_statement_lines (firm_id)",
    "CREATE INDEX trust_reconciliations_firm_account_idx "
    "ON trust_reconciliations (firm_id, bank_account_id, period_end)",
    "CREATE INDEX trust_reconciliations_statement_id_idx ON trust_reconciliations (statement_id)",
    "CREATE INDEX trust_reconciliations_supersedes_id_idx ON trust_reconciliations (supersedes_id)",
)

STATEMENT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_bank_statement_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_kind text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_IMMUTABLE: A bank statement '
            || 'cannot be changed or deleted once it is recorded.';
    END IF;
    SELECT kind INTO v_kind FROM bank_accounts
    WHERE bank_account_id = NEW.bank_account_id AND firm_id = NEW.firm_id;
    IF v_kind IS DISTINCT FROM 'TRUST' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_NOT_TRUST: A statement can only '
            || 'be recorded for a trust bank account of this firm.';
    END IF;
    PERFORM aegis_assert_period_open(NEW.firm_id, NEW.period_end);
    RETURN NEW;
END
$$
"""

LINE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_bank_statement_line_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_statement bank_statements%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'LINE_IMMUTABLE: A statement line '
            || 'cannot be deleted.';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW) - 'matched_entry_id') IS DISTINCT FROM (to_jsonb(OLD) - 'matched_entry_id')
            OR OLD.matched_entry_id IS NOT NULL
            OR NEW.matched_entry_id IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'LINE_IMMUTABLE: A statement line '
                || 'cannot be changed. Only an unmatched line can be matched to a ledger entry, once.';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO v_statement FROM bank_statements
    WHERE statement_id = NEW.statement_id AND firm_id = NEW.firm_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'STATEMENT_NOT_FOUND: The statement of this line does not exist in this firm.';
    END IF;
    IF NEW.posted_on < v_statement.period_start OR NEW.posted_on > v_statement.period_end THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'LINE_OUTSIDE_PERIOD: The line is dated '
            || 'outside the period of its statement.';
    END IF;
    RETURN NEW;
END
$$
"""

RECONCILIATION_GUARD_FUNCTION = """
CREATE FUNCTION aegis_trust_reconciliation_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_statement bank_statements%ROWTYPE;
    v_lines numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'SIGNED_OFF' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RECONCILIATION_SIGNED_OFF: A signed-off '
                || 'reconciliation cannot be deleted.';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'SIGNED_OFF' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RECONCILIATION_SIGNED_OFF: A signed-off '
            || 'reconciliation cannot be changed. Record a new reconciliation that supersedes it.';
    END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.period_end);
    END IF;

    SELECT * INTO v_statement FROM bank_statements
    WHERE statement_id = NEW.statement_id AND firm_id = NEW.firm_id;
    IF NOT FOUND
        OR v_statement.bank_account_id <> NEW.bank_account_id
        OR v_statement.period_end <> NEW.period_end THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_MISMATCH: The statement must be '
            || 'the one of the same trust account and period end as the reconciliation.';
    END IF;

    IF NEW.status = 'SIGNED_OFF' THEN
        IF NEW.difference <> 0 THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RECONCILIATION_DIFFERENCE: A '
                || 'reconciliation with a difference of ' || NEW.difference::text
                || ' cannot be signed off.';
        END IF;
        SELECT COALESCE(sum(amount), 0) INTO v_lines FROM bank_statement_lines
        WHERE statement_id = NEW.statement_id;
        IF v_statement.opening_balance + v_lines <> v_statement.closing_balance THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'STATEMENT_DOES_NOT_ADD_UP: The opening '
                || 'balance plus the statement lines does not equal the closing balance.';
        END IF;
        IF EXISTS (
            SELECT 1 FROM trust_reconciliations r
            WHERE r.firm_id = NEW.firm_id
                AND r.bank_account_id = NEW.bank_account_id
                AND r.status = 'SIGNED_OFF'
                AND r.reconciliation_id <> NEW.reconciliation_id
                AND r.reconciliation_id IS DISTINCT FROM NEW.supersedes_id
                AND date_trunc('month', r.period_end) = date_trunc('month', NEW.period_end)
                AND NOT EXISTS (
                    SELECT 1 FROM trust_reconciliations s
                    WHERE s.supersedes_id = r.reconciliation_id AND s.status = 'SIGNED_OFF'
                )
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RECONCILIATION_EXISTS: This account '
                || 'and month already has a signed-off reconciliation. Supersede it instead.';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    for ddl in CREATE_TABLES:
        op.execute(ddl)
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
    for ddl in (STATEMENT_GUARD_FUNCTION, LINE_GUARD_FUNCTION, RECONCILIATION_GUARD_FUNCTION):
        op.execute(ddl)
    for table, function in GUARDS.items():
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )

    # The application role and row-level security. The guards limit what may change.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TABLES)} TO aegis_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_firm_isolation ON {table} FOR ALL TO aegis_app "
            "USING (firm_id = aegis_current_firm()) WITH CHECK (firm_id = aegis_current_firm())"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
