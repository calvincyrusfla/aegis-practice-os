"""Accounting sync: the chart of accounts, sync runs and the summary journal lines.

The simulated QuickBooks Online / Xero sync posts one summary journal per month and target. A run
starts as a draft; its lines are recorded and then it is posted. Posting checks that the run's totals
are the sums of its lines (``RUN_TOTALS_MISMATCH``), and a CHECK constraint that the totals are equal.
A posted run is final (``RUN_POSTED``) and so are its lines (``JOURNAL_POSTED``). At most one run per
firm, target and period end is posted.

Runs are not refused in a locked period: the month is locked first and synced afterwards, and a run
changes nothing in the books of Aegis itself.

Revision ID: 0009_accounting_sync
Revises: 0008_trust_lock_rule
Create Date: 2026-11-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_accounting_sync"
down_revision: str | None = "0008_trust_lock_rule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = ("accounting_accounts", "accounting_sync_runs", "accounting_journal_lines")

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("accounting_accounts",)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "accounting_accounts": ("account_id",),
    "accounting_sync_runs": ("run_id",),
    "accounting_journal_lines": ("line_id",),
}

FUNCTIONS = (
    "aegis_accounting_run_guard()",
    "aegis_accounting_line_guard()",
)

GUARDS = {
    "accounting_sync_runs": "aegis_accounting_run_guard()",
    "accounting_journal_lines": "aegis_accounting_line_guard()",
}

ACCOUNT_KIND = ("ASSET", "LIABILITY", "EQUITY", "INCOME", "EXPENSE", "CONTRA_INCOME")
SYNC_TARGET = ("QBO", "XERO")
RUN_STATUS = ("DRAFT", "POSTED", "FAILED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED_BY = "created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"

CREATE_TABLES = (
    f"""
CREATE TABLE accounting_accounts (
    account_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    code varchar(20) NOT NULL,
    name varchar(200) NOT NULL,
    kind varchar(30) NOT NULL,
    target_ref varchar(100),
    {CREATED},
    {UPDATED},
    CONSTRAINT accounting_accounts_firm_id_code_key UNIQUE (firm_id, code),
    CONSTRAINT accounting_accounts_kind_check CHECK ({_in("kind", ACCOUNT_KIND)})
)""",
    f"""
CREATE TABLE accounting_sync_runs (
    run_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    target varchar(30) NOT NULL,
    period_start date NOT NULL,
    period_end date NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    total_debits numeric(14,2) NOT NULL DEFAULT 0,
    total_credits numeric(14,2) NOT NULL DEFAULT 0,
    message text,
    {CREATED_BY},
    {CREATED},
    posted_at timestamptz,
    CONSTRAINT accounting_sync_runs_target_check CHECK ({_in("target", SYNC_TARGET)}),
    CONSTRAINT accounting_sync_runs_status_check CHECK ({_in("status", RUN_STATUS)}),
    CONSTRAINT accounting_sync_runs_period_check CHECK (period_end >= period_start),
    CONSTRAINT accounting_sync_runs_balanced_check CHECK (
        status <> 'POSTED' OR total_debits = total_credits
    ),
    CONSTRAINT accounting_sync_runs_posted_check CHECK (
        (status = 'POSTED' AND posted_at IS NOT NULL) OR (status <> 'POSTED' AND posted_at IS NULL)
    )
)""",
    f"""
CREATE TABLE accounting_journal_lines (
    line_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    run_id uuid NOT NULL REFERENCES accounting_sync_runs (run_id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES accounting_accounts (account_id) ON DELETE RESTRICT,
    debit numeric(14,2) NOT NULL DEFAULT 0,
    credit numeric(14,2) NOT NULL DEFAULT 0,
    memo text NOT NULL,
    dimension varchar(100),
    sort_order integer NOT NULL DEFAULT 0,
    {CREATED},
    CONSTRAINT accounting_journal_lines_debit_check CHECK (debit >= 0),
    CONSTRAINT accounting_journal_lines_credit_check CHECK (credit >= 0),
    CONSTRAINT accounting_journal_lines_one_side_check CHECK ((debit > 0) <> (credit > 0))
)""",
)

INDEXES = (
    "CREATE UNIQUE INDEX accounting_sync_runs_posted_idx "
    "ON accounting_sync_runs (firm_id, target, period_end) WHERE status = 'POSTED'",
    "CREATE INDEX accounting_sync_runs_firm_period_idx ON accounting_sync_runs (firm_id, period_end)",
    "CREATE INDEX accounting_journal_lines_run_id_idx ON accounting_journal_lines (run_id, sort_order)",
    "CREATE INDEX accounting_journal_lines_account_id_idx ON accounting_journal_lines (account_id)",
    "CREATE INDEX accounting_journal_lines_firm_id_idx ON accounting_journal_lines (firm_id)",
)

# A BEFORE trigger runs ahead of the CHECK constraints, so the guard leaves the balance of the
# totals to accounting_sync_runs_balanced_check and only compares the totals with the lines.
RUN_GUARD_FUNCTION = """
CREATE FUNCTION aegis_accounting_run_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_debits numeric;
    v_credits numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.status = 'POSTED' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RUN_POSTED: A posted sync run '
                || 'cannot be deleted.';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'POSTED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RUN_POSTED: A posted sync run '
            || 'cannot be changed.';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.status = 'POSTED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RUN_NOT_DRAFT: A sync run starts as a '
            || 'draft. Record its lines, then post it.';
    END IF;
    IF NEW.status = 'POSTED' THEN
        SELECT COALESCE(sum(debit), 0), COALESCE(sum(credit), 0) INTO v_debits, v_credits
        FROM accounting_journal_lines WHERE run_id = NEW.run_id;
        IF v_debits <> NEW.total_debits OR v_credits <> NEW.total_credits THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RUN_TOTALS_MISMATCH: The totals of '
                || 'the run are not the sums of its journal lines.';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

LINE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_accounting_line_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_status text;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT status INTO v_status FROM accounting_sync_runs WHERE run_id = OLD.run_id;
        IF v_status = 'POSTED' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'JOURNAL_POSTED: The journal lines '
                || 'of a posted sync run cannot be changed or deleted.';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT status INTO v_status FROM accounting_sync_runs
    WHERE run_id = NEW.run_id AND firm_id = NEW.firm_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'RUN_NOT_FOUND: The sync run of this line does not exist in this firm.';
    END IF;
    IF v_status = 'POSTED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'JOURNAL_POSTED: A line cannot be added '
            || 'to a posted sync run.';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accounting_accounts WHERE account_id = NEW.account_id AND firm_id = NEW.firm_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'ACCOUNT_NOT_FOUND: The account of this line does not exist in this firm.';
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
    for ddl in (RUN_GUARD_FUNCTION, LINE_GUARD_FUNCTION):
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
