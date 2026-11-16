"""Deadlines: trigger events, deadlines, verifications, change log, calendar events and sync log.

A deadline closes once (``OPEN`` to ``COMPLETE`` or ``CANCELLED``). Moving the due date resets its
verification. Only a second person can verify a deadline, and only through a verification row.
Verifications, the change log and the calendar sync log are insert-only. The rule set is the
"Sample rules (demo)" and is never presented as real law.

Revision ID: 0014_deadlines
Revises: 0013_prospect_contact
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_deadlines"
down_revision: str | None = "0013_prospect_contact"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = (
    "matter_events",
    "deadlines",
    "deadline_verifications",
    "deadline_changes",
    "calendar_events",
    "calendar_sync_log",
)

# Tables that may be updated, and tables that are insert-only.
MUTABLE = ("matter_events", "deadlines", "calendar_events")
INSERT_ONLY = ("deadline_verifications", "deadline_changes", "calendar_sync_log")

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("matter_events", "deadlines", "calendar_events")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "matter_events": ("event_id",),
    "deadlines": ("deadline_id",),
    "deadline_verifications": ("verification_id",),
    "deadline_changes": ("change_id",),
    "calendar_events": ("calendar_event_id",),
    "calendar_sync_log": ("log_id",),
}

FUNCTIONS = (
    "aegis_deadline_guard()",
    "aegis_verification_guard()",
    "aegis_verification_apply()",
    "aegis_change_log_guard()",
    "aegis_sync_log_guard()",
)

# (trigger name, table, timing and events, function)
GUARDS = (
    ("deadlines_guard", "deadlines", "BEFORE UPDATE", "aegis_deadline_guard()"),
    (
        "deadline_verifications_guard",
        "deadline_verifications",
        "BEFORE INSERT OR UPDATE OR DELETE",
        "aegis_verification_guard()",
    ),
    ("deadline_verifications_apply", "deadline_verifications", "AFTER INSERT", "aegis_verification_apply()"),
    ("deadline_changes_guard", "deadline_changes", "BEFORE UPDATE OR DELETE", "aegis_change_log_guard()"),
    ("calendar_sync_log_guard", "calendar_sync_log", "BEFORE UPDATE OR DELETE", "aegis_sync_log_guard()"),
)

EVENT_TYPE = (
    "TRIAL_DATE",
    "COMPLAINT_SERVED",
    "AMENDED_COMPLAINT_SERVED",
    "MOTION_SERVED",
    "DISCOVERY_SERVED",
)
COURT_CODE = ("WM_CIRCUIT_BAYVIEW", "WM_DISTRICT")
DEADLINE_SOURCE = ("RULE", "MANUAL")
DEADLINE_STATUS = ("OPEN", "COMPLETE", "CANCELLED")
VERIFICATION_STATUS = ("UNVERIFIED", "VERIFIED", "DISPUTED")
VERIFICATION_OUTCOME = ("CONFIRMED", "DISPUTED")
CHANGE_REASON = ("CASCADE", "OVERRIDE", "MANUAL_EDIT")
CALENDAR_KIND = ("HEARING", "MEETING", "CALL", "OTHER")
SYNC_OBJECT_KIND = ("DEADLINE", "MATTER_EVENT", "CALENDAR_EVENT")
SYNC_ACTION = ("CREATE", "UPDATE", "DELETE")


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
CREATE TABLE matter_events (
    event_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    event_type varchar(40) NOT NULL,
    court_code varchar(40) NOT NULL,
    event_date date NOT NULL,
    subject varchar(200),
    rule_set_code varchar(40) NOT NULL DEFAULT 'WM-SAMPLE-2026',
    {_user("created_by")},
    {CREATED},
    {UPDATED},
    CONSTRAINT matter_events_event_type_check CHECK ({_in("event_type", EVENT_TYPE)}),
    CONSTRAINT matter_events_court_code_check CHECK ({_in("court_code", COURT_CODE)})
)""",
    f"""
CREATE TABLE deadlines (
    deadline_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    title varchar(200) NOT NULL,
    due_date date NOT NULL,
    source varchar(10) NOT NULL,
    event_id uuid REFERENCES matter_events (event_id) ON DELETE RESTRICT,
    rule_set_code varchar(40),
    rule_code varchar(40),
    court_code varchar(40),
    computed_due_date date,
    explanation text,
    override_reason text,
    {_user("assigned_to", required=False)},
    {_user("calculated_by")},
    status varchar(10) NOT NULL DEFAULT 'OPEN',
    completed_at timestamptz,
    {_user("completed_by", required=False)},
    cancel_reason text,
    verification_status varchar(12) NOT NULL DEFAULT 'UNVERIFIED',
    {CREATED},
    {UPDATED},
    CONSTRAINT deadlines_source_check CHECK ({_in("source", DEADLINE_SOURCE)}),
    CONSTRAINT deadlines_status_check CHECK ({_in("status", DEADLINE_STATUS)}),
    CONSTRAINT deadlines_verification_status_check CHECK (
        {_in("verification_status", VERIFICATION_STATUS)}
    ),
    CONSTRAINT deadlines_rule_fields_check CHECK (
        source <> 'RULE' OR (
            event_id IS NOT NULL AND rule_set_code IS NOT NULL AND rule_code IS NOT NULL
            AND court_code IS NOT NULL AND computed_due_date IS NOT NULL
        )
    ),
    CONSTRAINT deadlines_manual_fields_check CHECK (
        source <> 'MANUAL' OR (event_id IS NULL AND rule_code IS NULL AND computed_due_date IS NULL)
    ),
    CONSTRAINT deadlines_override_reason_check CHECK (
        source <> 'RULE' OR due_date = computed_due_date OR override_reason IS NOT NULL
    ),
    CONSTRAINT deadlines_completed_check CHECK (
        (completed_at IS NOT NULL) = (status = 'COMPLETE')
        AND (completed_by IS NOT NULL) = (status = 'COMPLETE')
    ),
    CONSTRAINT deadlines_cancel_reason_check CHECK ((cancel_reason IS NOT NULL) = (status = 'CANCELLED'))
)""",
    f"""
CREATE TABLE deadline_verifications (
    verification_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    deadline_id uuid NOT NULL REFERENCES deadlines (deadline_id) ON DELETE RESTRICT,
    {_user("verified_by")},
    verified_at timestamptz NOT NULL DEFAULT now(),
    checked_due_date date NOT NULL,
    outcome varchar(10) NOT NULL,
    note text,
    CONSTRAINT deadline_verifications_outcome_check CHECK ({_in("outcome", VERIFICATION_OUTCOME)}),
    CONSTRAINT deadline_verifications_note_check CHECK (outcome <> 'DISPUTED' OR note IS NOT NULL)
)""",
    f"""
CREATE TABLE deadline_changes (
    change_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    deadline_id uuid NOT NULL REFERENCES deadlines (deadline_id) ON DELETE RESTRICT,
    event_id uuid REFERENCES matter_events (event_id) ON DELETE RESTRICT,
    old_due_date date NOT NULL,
    new_due_date date NOT NULL,
    reason varchar(20) NOT NULL,
    note text,
    {_user("changed_by")},
    changed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT deadline_changes_reason_check CHECK ({_in("reason", CHANGE_REASON)})
)""",
    f"""
CREATE TABLE calendar_events (
    calendar_event_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    {_user("owner_user_id")},
    kind varchar(10) NOT NULL,
    title varchar(200) NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL,
    all_day boolean NOT NULL DEFAULT false,
    location varchar(200),
    {CREATED},
    {UPDATED},
    CONSTRAINT calendar_events_kind_check CHECK ({_in("kind", CALENDAR_KIND)}),
    CONSTRAINT calendar_events_ends_at_check CHECK (ends_at >= starts_at)
)""",
    f"""
CREATE TABLE calendar_sync_log (
    log_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    object_kind varchar(20) NOT NULL,
    object_id uuid NOT NULL,
    action varchar(10) NOT NULL,
    summary text NOT NULL,
    provider varchar(20) NOT NULL DEFAULT 'SIMULATED',
    logged_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT calendar_sync_log_object_kind_check CHECK ({_in("object_kind", SYNC_OBJECT_KIND)}),
    CONSTRAINT calendar_sync_log_action_check CHECK ({_in("action", SYNC_ACTION)})
)""",
)

INDEXES = (
    "CREATE UNIQUE INDEX matter_events_one_trial_date_idx ON matter_events (matter_id) "
    "WHERE event_type = 'TRIAL_DATE'",
    "CREATE INDEX matter_events_firm_matter_idx ON matter_events (firm_id, matter_id)",
    "CREATE INDEX deadlines_firm_due_date_idx ON deadlines (firm_id, due_date)",
    "CREATE INDEX deadlines_event_idx ON deadlines (event_id)",
    "CREATE INDEX deadline_verifications_firm_deadline_idx ON deadline_verifications (firm_id, deadline_id)",
    "CREATE INDEX deadline_changes_firm_deadline_idx ON deadline_changes (firm_id, deadline_id)",
    "CREATE INDEX calendar_events_firm_starts_idx ON calendar_events (firm_id, starts_at)",
    "CREATE INDEX calendar_sync_log_firm_logged_idx ON calendar_sync_log (firm_id, logged_at)",
)

DEADLINE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_deadline_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status <> OLD.status AND NOT (
        OLD.status = 'OPEN' AND NEW.status IN ('COMPLETE', 'CANCELLED')
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DEADLINE_STATUS: A deadline can only '
            || 'go from open to complete or from open to cancelled.';
    END IF;
    IF NEW.due_date <> OLD.due_date AND OLD.status <> 'OPEN' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'DEADLINE_CLOSED: The due date of a completed or cancelled deadline cannot change.';
    END IF;
    IF NEW.verification_status <> OLD.verification_status AND pg_trigger_depth() <= 1 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VERIFICATION_ONLY_BY_ROW: Verification '
            || 'status changes only when a verification is recorded.';
    END IF;
    IF NEW.due_date <> OLD.due_date THEN
        NEW.verification_status := 'UNVERIFIED';
    END IF;
    RETURN NEW;
END
$$
"""

VERIFICATION_GUARD_FUNCTION = """
CREATE FUNCTION aegis_verification_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    d record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'VERIFICATION_IMMUTABLE: Deadline verifications cannot be changed or deleted.';
    END IF;
    SELECT status, calculated_by, due_date INTO d FROM deadlines WHERE deadline_id = NEW.deadline_id;
    IF NOT FOUND OR d.status <> 'OPEN' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'DEADLINE_CLOSED: Only an open deadline can be verified.';
    END IF;
    IF NEW.verified_by = d.calculated_by THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SAME_PERSON: The person who calculated '
            || 'a deadline cannot verify it.';
    END IF;
    IF NEW.outcome = 'CONFIRMED' AND NEW.checked_due_date <> d.due_date THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'VERIFY_MISMATCH: The checked due date '
            || 'differs from the due date on the deadline.';
    END IF;
    RETURN NEW;
END
$$
"""

VERIFICATION_APPLY_FUNCTION = """
CREATE FUNCTION aegis_verification_apply() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE deadlines
    SET verification_status = CASE NEW.outcome WHEN 'CONFIRMED' THEN 'VERIFIED' ELSE 'DISPUTED' END
    WHERE deadline_id = NEW.deadline_id;
    RETURN NEW;
END
$$
"""

CHANGE_LOG_GUARD_FUNCTION = """
CREATE FUNCTION aegis_change_log_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001',
        MESSAGE = 'CHANGE_LOG_IMMUTABLE: Deadline changes cannot be changed or deleted.';
END
$$
"""

SYNC_LOG_GUARD_FUNCTION = """
CREATE FUNCTION aegis_sync_log_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001',
        MESSAGE = 'SYNC_LOG_IMMUTABLE: Calendar sync log entries cannot be changed or deleted.';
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
    for ddl in (
        DEADLINE_GUARD_FUNCTION,
        VERIFICATION_GUARD_FUNCTION,
        VERIFICATION_APPLY_FUNCTION,
        CHANGE_LOG_GUARD_FUNCTION,
        SYNC_LOG_GUARD_FUNCTION,
    ):
        op.execute(ddl)
    for name, table, timing, function in GUARDS:
        op.execute(f"CREATE TRIGGER {name} {timing} ON {table} FOR EACH ROW EXECUTE FUNCTION {function}")

    # The application role and row-level security. The guards limit what may change.
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(MUTABLE)} TO aegis_app")
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(INSERT_ONLY)} TO aegis_app")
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
