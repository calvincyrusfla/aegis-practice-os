"""Timeslips imports: one row per import attempt and the uploaded files it was staged from.

A firm has at most one unfinished import (staged, dry run ok, dry run failed or failed); starting
a new one replaces it. A committed import is final: it and its files cannot be changed or deleted
(``IMPORT_ALREADY_COMMITTED``).

Revision ID: 0010_timeslips_imports
Revises: 0009_accounting_sync
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_timeslips_imports"
down_revision: str | None = "0009_accounting_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = ("timeslips_imports", "timeslips_import_files")

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("timeslips_imports",)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "timeslips_imports": ("import_id",),
    "timeslips_import_files": ("file_id",),
}

FUNCTIONS = (
    "aegis_timeslips_import_guard()",
    "aegis_timeslips_import_file_guard()",
)

GUARDS = {
    "timeslips_imports": "aegis_timeslips_import_guard()",
    "timeslips_import_files": "aegis_timeslips_import_file_guard()",
}

IMPORT_STATUS = ("STAGED", "DRY_RUN_OK", "DRY_RUN_FAILED", "COMMITTED", "FAILED")
UNFINISHED = ("STAGED", "DRY_RUN_OK", "DRY_RUN_FAILED", "FAILED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED_BY = "created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"

CREATE_TABLES = (
    f"""
CREATE TABLE timeslips_imports (
    import_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    status varchar(30) NOT NULL DEFAULT 'STAGED',
    cutover date NOT NULL,
    operating_bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id)
        ON DELETE RESTRICT,
    trust_bank_account_id uuid REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT,
    counts jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    issues jsonb NOT NULL DEFAULT '[]'::jsonb,
    tieout jsonb,
    {CREATED_BY},
    {CREATED},
    {UPDATED},
    committed_at timestamptz,
    CONSTRAINT timeslips_imports_status_check CHECK ({_in("status", IMPORT_STATUS)}),
    CONSTRAINT timeslips_imports_cutover_check CHECK (
        cutover = (date_trunc('month', cutover) + interval '1 month - 1 day')::date
    )
)""",
    f"""
CREATE TABLE timeslips_import_files (
    file_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    import_id uuid NOT NULL REFERENCES timeslips_imports (import_id) ON DELETE CASCADE,
    filename varchar(200) NOT NULL,
    sha256 char(64) NOT NULL,
    size_bytes integer NOT NULL,
    content bytea NOT NULL,
    {CREATED},
    CONSTRAINT timeslips_import_files_import_id_filename_key UNIQUE (import_id, filename),
    CONSTRAINT timeslips_import_files_size_check CHECK (size_bytes >= 0)
)""",
)

INDEXES = (
    "CREATE UNIQUE INDEX timeslips_imports_unfinished_idx "
    f"ON timeslips_imports (firm_id) WHERE {_in('status', UNFINISHED)}",
    "CREATE INDEX timeslips_imports_firm_id_idx ON timeslips_imports (firm_id, created_at)",
    "CREATE INDEX timeslips_import_files_firm_id_idx ON timeslips_import_files (firm_id)",
)

IMPORT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_timeslips_import_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.status = 'COMMITTED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'IMPORT_ALREADY_COMMITTED: A committed '
            || 'Timeslips import is final and cannot be changed or deleted.';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$
"""

FILE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_timeslips_import_file_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT status INTO v_status FROM timeslips_imports WHERE import_id = OLD.import_id;
    ELSE
        SELECT status INTO v_status FROM timeslips_imports
        WHERE import_id = NEW.import_id AND firm_id = NEW.firm_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'IMPORT_NOT_FOUND: The import of this file does not exist in this firm.';
        END IF;
    END IF;
    IF v_status = 'COMMITTED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'IMPORT_ALREADY_COMMITTED: The files of '
            || 'a committed Timeslips import cannot be changed or deleted.';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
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
    for ddl in (IMPORT_GUARD_FUNCTION, FILE_GUARD_FUNCTION):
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
