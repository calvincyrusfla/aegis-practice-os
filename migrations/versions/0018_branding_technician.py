"""Firm branding, technician accounts, support sessions and the technician activity log (0018).

Four firm-scoped tables with row-level security and the audit trigger. Branding is set only by the
technician. A technician sees settings, not client data, unless a managing partner approves a support
session. Guards raise with ``ERRCODE = 'P0001'`` and the message ``CODE: sentence``:

* ``SUPPORT_SESSION_STATUS``: a session starts as ``REQUESTED``, then moves to ``APPROVED``, ``DENIED``
  or ``EXPIRED``; an ``APPROVED`` session moves to ``ENDED`` or ``EXPIRED`` only.
* ``SUPPORT_APPROVER``: approving needs ``decided_by``, a user who holds the ``MANAGING_PARTNER`` role.
* ``SUPPORT_SESSION_WINDOW``: approving needs ``starts_at`` and ``expires_at = starts_at + minutes``.
* ``SUPPORT_SESSION_LOCKED``: the reason, length and technician of a session do not change once decided.
* ``TECHNICIAN_ACTIVITY_IMMUTABLE``: technician activity is insert-only.

The audit function is replaced so that it also leaves the passphrase hash, the TOTP secret and the
branding images out of ``audit_log``; the downgrade restores the version from 0002.

Revision ID: 0018_branding_technician
Revises: 0017_settlement_payouts
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_branding_technician"
down_revision: str | None = "0017_settlement_payouts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = ("technician_accounts", "firm_branding", "support_sessions", "technician_activity")

MUTABLE = ("technician_accounts", "firm_branding", "support_sessions")
INSERT_ONLY = ("technician_activity",)

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("technician_accounts", "firm_branding")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "technician_accounts": ("technician_id",),
    "firm_branding": ("firm_id",),
    "support_sessions": ("session_id",),
    "technician_activity": ("activity_id",),
}

FUNCTIONS = ("aegis_support_session_guard()", "aegis_technician_activity_guard()")

# (trigger name, table, timing and events, function)
GUARDS = (
    (
        "support_sessions_guard",
        "support_sessions",
        "BEFORE INSERT OR UPDATE",
        "aegis_support_session_guard()",
    ),
    (
        "technician_activity_guard",
        "technician_activity",
        "BEFORE UPDATE OR DELETE",
        "aegis_technician_activity_guard()",
    ),
)

TECHNICIAN_STATUS = ("ACTIVE", "DISABLED")
SESSION_STATUS = ("REQUESTED", "APPROVED", "DENIED", "ENDED", "EXPIRED")
LOGO_MIME = ("image/png", "image/svg+xml")
ICON_MIME = ("image/png", "image/x-icon", "image/vnd.microsoft.icon")
ACTIVITY_KIND = (
    "SIGN_IN",
    "SIGN_IN_FAILED",
    "SIGN_OUT",
    "SETTINGS_CHANGE",
    "SUPPORT_REQUESTED",
    "SUPPORT_APPROVED",
    "SUPPORT_DENIED",
    "SUPPORT_ENDED",
    "SUPPORT_EXPIRED",
    "DATA_VIEW",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"


def _user(column: str) -> str:
    return f"{column} uuid REFERENCES users (user_id) ON DELETE RESTRICT"


CREATE_TABLES = (
    f"""
CREATE TABLE technician_accounts (
    technician_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    username citext NOT NULL,
    display_name varchar(200) NOT NULL,
    passphrase_hash text NOT NULL,
    totp_secret_encrypted text NOT NULL,
    status varchar(10) NOT NULL DEFAULT 'ACTIVE',
    failed_attempts integer NOT NULL DEFAULT 0,
    locked_until timestamptz,
    last_sign_in_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT technician_accounts_firm_id_username_key UNIQUE (firm_id, username),
    CONSTRAINT technician_accounts_status_check CHECK ({_in("status", TECHNICIAN_STATUS)}),
    CONSTRAINT technician_accounts_failed_attempts_check CHECK (failed_attempts >= 0)
)""",
    f"""
CREATE TABLE firm_branding (
    firm_id uuid PRIMARY KEY REFERENCES firms (firm_id) ON DELETE RESTRICT,
    app_name varchar(60) NOT NULL DEFAULT 'Aegis',
    short_name varchar(24),
    logo bytea,
    logo_mime varchar(30),
    icon bytea,
    icon_mime varchar(30),
    primary_color char(7),
    accent_color char(7),
    letterhead jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    portal_name varchar(80),
    email_sender_name varchar(80),
    hide_powered_by boolean NOT NULL DEFAULT false,
    updated_by_technician uuid REFERENCES technician_accounts (technician_id) ON DELETE RESTRICT,
    {UPDATED},
    CONSTRAINT firm_branding_logo_mime_check CHECK (logo_mime IS NULL OR {_in("logo_mime", LOGO_MIME)}),
    CONSTRAINT firm_branding_icon_mime_check CHECK (icon_mime IS NULL OR {_in("icon_mime", ICON_MIME)}),
    CONSTRAINT firm_branding_logo_mime_pair_check CHECK ((logo IS NULL) = (logo_mime IS NULL)),
    CONSTRAINT firm_branding_icon_mime_pair_check CHECK ((icon IS NULL) = (icon_mime IS NULL)),
    CONSTRAINT firm_branding_logo_size_check CHECK (octet_length(logo) <= 524288),
    CONSTRAINT firm_branding_primary_color_check CHECK (primary_color ~ '^#[0-9A-Fa-f]{{6}}$'),
    CONSTRAINT firm_branding_accent_color_check CHECK (accent_color ~ '^#[0-9A-Fa-f]{{6}}$')
)""",
    f"""
CREATE TABLE support_sessions (
    session_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    technician_id uuid NOT NULL REFERENCES technician_accounts (technician_id) ON DELETE RESTRICT,
    reason text NOT NULL,
    requested_minutes integer NOT NULL DEFAULT 240,
    status varchar(10) NOT NULL DEFAULT 'REQUESTED',
    requested_at timestamptz NOT NULL DEFAULT now(),
    {_user("decided_by")},
    decided_at timestamptz,
    decision_note text,
    starts_at timestamptz,
    expires_at timestamptz,
    {_user("ended_by")},
    ended_at timestamptz,
    CONSTRAINT support_sessions_reason_check CHECK (length(reason) >= 10),
    CONSTRAINT support_sessions_requested_minutes_check CHECK (requested_minutes BETWEEN 30 AND 480),
    CONSTRAINT support_sessions_status_check CHECK ({_in("status", SESSION_STATUS)}),
    CONSTRAINT support_sessions_window_check CHECK (
        (starts_at IS NULL) = (expires_at IS NULL)
        AND (expires_at IS NULL OR expires_at = starts_at + requested_minutes * interval '1 minute')
    ),
    CONSTRAINT support_sessions_approved_check CHECK (
        status <> 'APPROVED'
        OR (decided_by IS NOT NULL AND starts_at IS NOT NULL AND expires_at IS NOT NULL)
    )
)""",
    f"""
CREATE TABLE technician_activity (
    activity_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    technician_id uuid REFERENCES technician_accounts (technician_id) ON DELETE RESTRICT,
    session_id uuid REFERENCES support_sessions (session_id) ON DELETE RESTRICT,
    kind varchar(30) NOT NULL,
    detail text NOT NULL,
    path text,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT technician_activity_kind_check CHECK ({_in("kind", ACTIVITY_KIND)})
)""",
)

INDEXES = (
    "CREATE UNIQUE INDEX support_sessions_open_key ON support_sessions (technician_id) "
    "WHERE status IN ('REQUESTED', 'APPROVED')",
    "CREATE INDEX support_sessions_firm_status_idx ON support_sessions (firm_id, status)",
    "CREATE INDEX technician_activity_firm_idx ON technician_activity (firm_id, occurred_at)",
    "CREATE INDEX technician_activity_technician_idx ON technician_activity (technician_id)",
    "CREATE INDEX technician_activity_session_idx ON technician_activity (session_id)",
)

SESSION_GUARD_FUNCTION = """
CREATE FUNCTION aegis_support_session_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'REQUESTED' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'SUPPORT_SESSION_STATUS: A support session starts as requested.';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'REQUESTED' AND (
        NEW.reason <> OLD.reason
        OR NEW.requested_minutes <> OLD.requested_minutes
        OR NEW.technician_id <> OLD.technician_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'SUPPORT_SESSION_LOCKED: A decided support session cannot change its request.';
    END IF;
    IF NEW.status <> OLD.status THEN
        IF NOT (
            (OLD.status = 'REQUESTED' AND NEW.status IN ('APPROVED', 'DENIED', 'EXPIRED'))
            OR (OLD.status = 'APPROVED' AND NEW.status IN ('ENDED', 'EXPIRED'))
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SUPPORT_SESSION_STATUS: A session moves '
                || 'from requested to approved, denied or expired, and from approved to ended or expired.';
        END IF;
        IF NEW.status = 'APPROVED' THEN
            IF NEW.decided_by IS NULL OR NOT EXISTS (
                SELECT 1 FROM user_roles ur JOIN roles r ON r.role_id = ur.role_id
                WHERE ur.user_id = NEW.decided_by AND ur.firm_id = NEW.firm_id
                  AND r.firm_id = NEW.firm_id AND r.role_key = 'MANAGING_PARTNER'
            ) THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SUPPORT_APPROVER: Only a managing '
                    || 'partner can approve a support session.';
            END IF;
            IF NEW.starts_at IS NULL OR NEW.expires_at IS NULL
               OR NEW.expires_at <> NEW.starts_at + NEW.requested_minutes * interval '1 minute' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SUPPORT_SESSION_WINDOW: An approved '
                    || 'session needs a start and an end that is the start plus the requested minutes.';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

ACTIVITY_GUARD_FUNCTION = """
CREATE FUNCTION aegis_technician_activity_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001',
        MESSAGE = 'TECHNICIAN_ACTIVITY_IMMUTABLE: Technician activity cannot be changed or deleted.';
END
$$
"""

AUDIT_FUNCTION_TEMPLATE = """
CREATE OR REPLACE FUNCTION aegis_audit_row() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_old jsonb;
    v_new jsonb;
    v_row jsonb;
    v_parts text[] := ARRAY[]::text[];
    v_i integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        v_old := to_jsonb(OLD) - %(hidden)s;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        v_new := to_jsonb(NEW) - %(hidden)s;
    END IF;
    v_row := COALESCE(v_new, v_old);
    FOR v_i IN 0 .. TG_NARGS - 1 LOOP
        v_parts := v_parts || (v_row ->> TG_ARGV[v_i]);
    END LOOP;
    INSERT INTO audit_log (firm_id, table_name, row_id, action, "before", "after", actor_user_id, reason)
    VALUES (
        (v_row ->> 'firm_id')::uuid,
        TG_TABLE_NAME,
        array_to_string(v_parts, ':'),
        TG_OP,
        v_old,
        v_new,
        nullif(current_setting('app.user_id', true), '')::uuid,
        nullif(current_setting('app.reason', true), '')
    );
    RETURN NULL;
END
$$
"""

AUDIT_FUNCTION_NEW = AUDIT_FUNCTION_TEMPLATE % {
    "hidden": "ARRAY['tax_id_encrypted', 'passphrase_hash', 'totp_secret_encrypted', 'logo', 'icon']"
}
AUDIT_FUNCTION_OLD = AUDIT_FUNCTION_TEMPLATE % {"hidden": "'tax_id_encrypted'::text"}


def upgrade() -> None:
    op.execute(AUDIT_FUNCTION_NEW)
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
    op.execute(SESSION_GUARD_FUNCTION)
    op.execute(ACTIVITY_GUARD_FUNCTION)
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
    op.execute(AUDIT_FUNCTION_OLD)
