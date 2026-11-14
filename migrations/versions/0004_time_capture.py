"""Time capture: time entries, timers, activity signals, rate rules, client billing settings
and guideline sets.

Every table is firm-scoped with row-level security and the audit trigger. A guard trigger on
time_entries refuses changes to billed time, deletes of anything but draft time, and time
dated in a locked accounting period.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "guideline_sets",
    "client_billing_settings",
    "rate_rules",
    "time_entries",
    "timers",
    "activity_signals",
)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "guideline_sets": ("set_id",),
    "client_billing_settings": ("client_id",),
    "rate_rules": ("rule_id",),
    "time_entries": ("entry_id",),
    "timers": ("timer_id",),
    "activity_signals": ("signal_id",),
}

FUNCTIONS = ("aegis_time_entry_guard()",)

ROUNDING_MODE = ("UP", "NEAREST", "DOWN")
LEDES_FORMAT = ("NONE", "LEDES_1998B", "LEDES_1998BI")
RATE_SCOPE = ("FIRM", "CLIENT", "MATTER")
TIMEKEEPER_CLASS = ("PARTNER", "ASSOCIATE", "OF_COUNSEL", "PARALEGAL", "LAW_CLERK", "STAFF")
TIME_STATUS = ("DRAFT", "RELEASED", "BILLED", "WRITTEN_OFF")
TIME_SOURCE = ("MANUAL", "TIMER", "SUGGESTION", "IMPORT", "DEMO")
TIMER_STATE = ("RUNNING", "PAUSED", "STOPPED")
SIGNAL_SOURCE = ("EMAIL", "DOCUMENT", "CALENDAR", "DEADLINE", "CALL")
SIGNAL_STATUS = ("OPEN", "ACCEPTED", "MERGED", "DISMISSED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"
LEGACY = "legacy_source varchar(40),\n    legacy_id varchar(100)"

CREATE_TABLES = (
    f"""
CREATE TABLE guideline_sets (
    set_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    name varchar(120) NOT NULL,
    definition jsonb NOT NULL,
    {CREATED},
    {UPDATED},
    CONSTRAINT guideline_sets_firm_id_name_key UNIQUE (firm_id, name)
)""",
    f"""
CREATE TABLE client_billing_settings (
    client_id uuid PRIMARY KEY REFERENCES clients (client_id) ON DELETE RESTRICT,
    {FIRM},
    rounding_increment_minutes integer NOT NULL DEFAULT 6,
    rounding_mode varchar(30) NOT NULL DEFAULT 'UP',
    minimum_minutes integer NOT NULL DEFAULT 0,
    guideline_set_id uuid REFERENCES guideline_sets (set_id) ON DELETE RESTRICT,
    ledes_format varchar(30) NOT NULL DEFAULT 'NONE',
    {UPDATED},
    CONSTRAINT client_billing_settings_rounding_increment_minutes_check CHECK (
        rounding_increment_minutes BETWEEN 1 AND 60
    ),
    CONSTRAINT client_billing_settings_rounding_mode_check CHECK ({_in("rounding_mode", ROUNDING_MODE)}),
    CONSTRAINT client_billing_settings_minimum_minutes_check CHECK (minimum_minutes >= 0),
    CONSTRAINT client_billing_settings_ledes_format_check CHECK ({_in("ledes_format", LEDES_FORMAT)})
)""",
    f"""
CREATE TABLE rate_rules (
    rule_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    scope varchar(30) NOT NULL,
    client_id uuid REFERENCES clients (client_id) ON DELETE RESTRICT,
    matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    timekeeper_id uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    timekeeper_class varchar(30),
    task_code varchar(10),
    rate numeric(12,4) NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    {CREATED},
    {UPDATED},
    CONSTRAINT rate_rules_scope_check CHECK ({_in("scope", RATE_SCOPE)}),
    CONSTRAINT rate_rules_timekeeper_class_check CHECK ({_in("timekeeper_class", TIMEKEEPER_CLASS)}),
    CONSTRAINT rate_rules_rate_check CHECK (rate >= 0),
    CONSTRAINT rate_rules_scope_shape_check CHECK (
        (scope = 'FIRM' AND client_id IS NULL AND matter_id IS NULL)
        OR (scope = 'CLIENT' AND client_id IS NOT NULL AND matter_id IS NULL)
        OR (scope = 'MATTER' AND client_id IS NOT NULL AND matter_id IS NOT NULL)
    ),
    CONSTRAINT rate_rules_one_timekeeper_check CHECK (
        NOT (timekeeper_id IS NOT NULL AND timekeeper_class IS NOT NULL)
    ),
    CONSTRAINT rate_rules_task_shape_check CHECK (
        task_code IS NULL
        OR (
            (timekeeper_class IS NULL OR scope = 'MATTER')
            AND (timekeeper_id IS NOT NULL OR scope <> 'FIRM')
        )
    ),
    CONSTRAINT rate_rules_effective_range_check CHECK (
        effective_to IS NULL OR effective_to >= effective_from
    )
)""",
    f"""
CREATE TABLE time_entries (
    entry_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    timekeeper_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    entry_date date NOT NULL,
    actual_minutes integer NOT NULL,
    billable_minutes integer NOT NULL,
    narrative text NOT NULL,
    task_code varchar(10),
    activity_code varchar(10),
    is_billable boolean NOT NULL DEFAULT true,
    is_travel boolean NOT NULL DEFAULT false,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    rate numeric(12,4),
    amount numeric(14,2),
    rate_source text,
    rounding jsonb,
    guideline_flags jsonb NOT NULL DEFAULT '[]'::jsonb,
    override_reason text,
    source varchar(30) NOT NULL DEFAULT 'MANUAL',
    released_at timestamptz,
    released_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT time_entries_actual_minutes_check CHECK (actual_minutes >= 0),
    CONSTRAINT time_entries_billable_minutes_check CHECK (billable_minutes >= 0),
    CONSTRAINT time_entries_status_check CHECK ({_in("status", TIME_STATUS)}),
    CONSTRAINT time_entries_source_check CHECK ({_in("source", TIME_SOURCE)}),
    CONSTRAINT time_entries_released_state_check CHECK (
        status = 'DRAFT'
        OR (
            released_at IS NOT NULL AND released_by IS NOT NULL
            AND rate IS NOT NULL AND amount IS NOT NULL
        )
    )
)""",
    f"""
CREATE TABLE timers (
    timer_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    user_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    narrative text,
    state varchar(30) NOT NULL,
    started_at timestamptz,
    accumulated_seconds integer NOT NULL DEFAULT 0,
    entry_id uuid REFERENCES time_entries (entry_id) ON DELETE RESTRICT,
    {CREATED},
    {UPDATED},
    CONSTRAINT timers_state_check CHECK ({_in("state", TIMER_STATE)}),
    CONSTRAINT timers_started_at_check CHECK ((state = 'RUNNING') = (started_at IS NOT NULL)),
    CONSTRAINT timers_accumulated_seconds_check CHECK (accumulated_seconds >= 0)
)""",
    f"""
CREATE TABLE activity_signals (
    signal_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    user_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    source varchar(30) NOT NULL,
    occurred_at timestamptz NOT NULL,
    measured_minutes integer,
    title varchar(200) NOT NULL,
    detail text,
    suggested_narrative text,
    suggested_task_code varchar(10),
    suggested_activity_code varchar(10),
    status varchar(30) NOT NULL DEFAULT 'OPEN',
    entry_id uuid REFERENCES time_entries (entry_id) ON DELETE RESTRICT,
    decided_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT activity_signals_source_check CHECK ({_in("source", SIGNAL_SOURCE)}),
    CONSTRAINT activity_signals_status_check CHECK ({_in("status", SIGNAL_STATUS)}),
    CONSTRAINT activity_signals_measured_minutes_check CHECK (measured_minutes >= 0)
)""",
)

INDEXES = (
    "CREATE INDEX client_billing_settings_firm_id_idx ON client_billing_settings (firm_id)",
    "CREATE INDEX rate_rules_firm_scope_idx ON rate_rules (firm_id, scope)",
    "CREATE INDEX time_entries_firm_timekeeper_date_idx "
    "ON time_entries (firm_id, timekeeper_id, entry_date)",
    "CREATE INDEX time_entries_firm_matter_status_idx ON time_entries (firm_id, matter_id, status)",
    "CREATE UNIQUE INDEX time_entries_legacy_idx ON time_entries (firm_id, legacy_source, legacy_id) "
    "WHERE legacy_id IS NOT NULL",
    "CREATE INDEX timers_firm_user_idx ON timers (firm_id, user_id)",
    "CREATE UNIQUE INDEX timers_one_running_idx ON timers (user_id) WHERE state = 'RUNNING'",
    "CREATE INDEX activity_signals_firm_user_status_idx "
    "ON activity_signals (firm_id, user_id, status, occurred_at)",
)

GUARD_FUNCTION = """
CREATE FUNCTION aegis_time_entry_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.status = 'BILLED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ENTRY_BILLED: This time entry is on an '
            || 'invoice, so it cannot be changed or deleted. Correct it with an adjustment or credit '
            || 'on the invoice instead.';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ENTRY_NOT_DRAFT: Only draft time can '
                || 'be deleted. Released time is corrected or written off instead.';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT'
        OR NEW.entry_date IS DISTINCT FROM OLD.entry_date
        OR (OLD.status = 'DRAFT' AND NEW.status IS DISTINCT FROM 'DRAFT') THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.entry_date);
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

    # Triggers: updated_at, audit log, and the time entry guard.
    for table in TABLES:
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
    op.execute(GUARD_FUNCTION)
    op.execute(
        "CREATE TRIGGER time_entries_guard BEFORE INSERT OR UPDATE OR DELETE ON time_entries "
        "FOR EACH ROW EXECUTE FUNCTION aegis_time_entry_guard()"
    )

    # The application role and row-level security. The guard trigger limits what may change.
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
