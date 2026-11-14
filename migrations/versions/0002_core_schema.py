"""Core schema: firms, users and roles, clients and parties, matters, trust tables.

Adds row-level security (one firm per session), audit triggers, the UUIDv7 default
function and the structure of the accounting period lock.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "firms",
    "users",
    "roles",
    "user_roles",
    "accounting_periods",
    "audit_log",
    "clients",
    "client_contacts",
    "parties",
    "matters",
    "matter_parties",
    "matter_team",
    "ethical_walls",
    "bank_accounts",
    "matter_trust_balances",
    "trust_ledger_entries",
)

FUNCTIONS = (
    "aegis_audit_row()",
    "aegis_touch_updated_at()",
    "aegis_set_normalized_name()",
    "aegis_trust_period_check()",
    "aegis_assert_period_open(uuid, date)",
    "aegis_normalize_name(text)",
    "aegis_current_firm()",
    "aegis_uuid7()",
)

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = (
    "firms",
    "users",
    "clients",
    "client_contacts",
    "parties",
    "matters",
    "bank_accounts",
    "matter_trust_balances",
)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "users": ("user_id",),
    "roles": ("role_id",),
    "user_roles": ("user_id", "role_id"),
    "clients": ("client_id",),
    "client_contacts": ("contact_id",),
    "parties": ("party_id",),
    "matters": ("matter_id",),
    "matter_parties": ("matter_id", "party_id", "role"),
    "matter_team": ("matter_id", "user_id"),
    "ethical_walls": ("wall_id",),
    "bank_accounts": ("bank_account_id",),
    "accounting_periods": ("period_id",),
    "trust_ledger_entries": ("entry_id",),
}

LEGACY_TABLES = ("users", "clients", "client_contacts", "matters")

USER_STATUS = ("ACTIVE", "INACTIVE")
TIMEKEEPER_CLASS = ("PARTNER", "ASSOCIATE", "OF_COUNSEL", "PARALEGAL", "LAW_CLERK", "STAFF")
ROLE_KEY = (
    "MANAGING_PARTNER",
    "PARTNER",
    "OF_COUNSEL",
    "ASSOCIATE",
    "PARALEGAL",
    "LAW_CLERK",
    "BILLING_ADMIN",
    "BOOKKEEPER",
)
AUDIT_ACTION = ("INSERT", "UPDATE", "DELETE")
CLIENT_TYPE = ("INDIVIDUAL", "CORPORATE", "GOVERNMENT", "ESTATE_TRUST")
CLIENT_STATUS = ("PROSPECT", "ACTIVE", "INACTIVE", "ARCHIVED", "CONFLICT_BLOCKED")
PARTY_KIND = ("PERSON", "ORGANIZATION")
BILLING_ARRANGEMENT = ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO")
MATTER_STATUS = ("INTAKE", "OPEN", "PENDING_SETTLEMENT", "STAYED", "CLOSED")
MATTER_PARTY_ROLE = (
    "CLIENT",
    "ADVERSE_PARTY",
    "OPPOSING_COUNSEL",
    "INSURER",
    "CO_DEFENDANT",
    "WITNESS",
    "JUDGE",
    "RELATED_ENTITY",
)
TEAM_ROLE = ("RESPONSIBLE", "MEMBER", "BILLING_CONTACT")
BANK_KIND = ("TRUST", "OPERATING")
TRUST_TYPE = ("IOLTA", "SEPARATE_INTEREST")
ENTRY_TYPE = (
    "DEPOSIT",
    "INVOICE_APPLICATION",
    "DISBURSEMENT",
    "REFUND",
    "REVERSAL",
    "TRANSFER_IN",
    "TRANSFER_OUT",
)
PAYMENT_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH", "INTERNAL")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"
LEGACY = "legacy_source varchar(40),\n    legacy_id varchar(100)"

UUID7_FUNCTION = """
CREATE FUNCTION aegis_uuid7() RETURNS uuid
LANGUAGE plpgsql VOLATILE AS $$
-- UUIDv7 (RFC 9562): 48-bit epoch milliseconds, version 7, variant 10, random rest.
-- Python code uses aegis.core.ids.uuid7; this is the column default for SQL inserts.
DECLARE
    v_ms bigint := floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint;
    v_rnd bytea := gen_random_bytes(10);
BEGIN
    v_rnd := set_byte(v_rnd, 0, (get_byte(v_rnd, 0) & 15) | 112);
    v_rnd := set_byte(v_rnd, 2, (get_byte(v_rnd, 2) & 63) | 128);
    RETURN encode(substring(int8send(v_ms) FROM 3) || v_rnd, 'hex')::uuid;
END
$$
"""

CURRENT_FIRM_FUNCTION = """
CREATE FUNCTION aegis_current_firm() RETURNS uuid
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.firm_id', true), '')::uuid
$$
"""

TOUCH_FUNCTION = """
CREATE FUNCTION aegis_touch_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END
$$
"""

# Entity words removed from the end of a party name (after punctuation becomes spaces).
ENTITY_WORDS = (
    "llc|l l c|inc|incorporated|corp|corporation|co|company|ltd|lp|l p|llp|l l p|pa|p a|pc|p c|pllc|p l l c"
)

NORMALIZE_FUNCTION = rf"""
CREATE FUNCTION aegis_normalize_name(p_name text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT btrim(regexp_replace(
        btrim(regexp_replace(regexp_replace(lower(p_name), '[^\w\s]', ' ', 'g'), '\s+', ' ', 'g')),
        '( ({ENTITY_WORDS}))+$',
        '',
        'g'
    ))
$$
"""

NORMALIZE_TRIGGER_FUNCTION = """
CREATE FUNCTION aegis_set_normalized_name() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.normalized_name := aegis_normalize_name(NEW.name);
    RETURN NEW;
END
$$
"""

AUDIT_FUNCTION = """
CREATE FUNCTION aegis_audit_row() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_old jsonb;
    v_new jsonb;
    v_row jsonb;
    v_parts text[] := ARRAY[]::text[];
    v_i integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        v_old := to_jsonb(OLD) - 'tax_id_encrypted'::text;
    END IF;
    IF TG_OP <> 'DELETE' THEN
        v_new := to_jsonb(NEW) - 'tax_id_encrypted'::text;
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

PERIOD_FUNCTION = """
CREATE FUNCTION aegis_assert_period_open(p_firm uuid, p_date date) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_start date;
    v_end date;
BEGIN
    SELECT period_start, period_end INTO v_start, v_end
    FROM accounting_periods
    WHERE firm_id = p_firm AND locked_at IS NOT NULL AND p_date BETWEEN period_start AND period_end
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PERIOD_LOCKED: The accounting period '
            || v_start::text || ' to ' || v_end::text || ' is locked, so nothing dated '
            || p_date::text || ' can be posted. Use a date in an open period or ask a managing '
            || 'partner to unlock the period.';
    END IF;
END
$$
"""

PERIOD_TRIGGER_FUNCTION = """
CREATE FUNCTION aegis_trust_period_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM aegis_assert_period_open(NEW.firm_id, NEW.transaction_date);
    RETURN NEW;
END
$$
"""

CREATE_TABLES = (
    f"""
CREATE TABLE firms (
    firm_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    name varchar(200) NOT NULL,
    timezone varchar(64) NOT NULL DEFAULT 'America/New_York',
    currency char(3) NOT NULL DEFAULT 'USD',
    disbursement_approval_threshold numeric(14,2) NOT NULL DEFAULT 5000.00,
    {CREATED},
    {UPDATED},
    CONSTRAINT firms_currency_check CHECK (currency = 'USD')
)""",
    f"""
CREATE TABLE users (
    user_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    email citext NOT NULL,
    full_name varchar(200) NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'ACTIVE',
    is_timekeeper boolean NOT NULL DEFAULT false,
    timekeeper_class varchar(30),
    default_rate numeric(12,4),
    bar_number varchar(40),
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT users_firm_id_email_key UNIQUE (firm_id, email),
    CONSTRAINT users_status_check CHECK ({_in("status", USER_STATUS)}),
    CONSTRAINT users_timekeeper_class_check CHECK ({_in("timekeeper_class", TIMEKEEPER_CLASS)})
)""",
    f"""
CREATE TABLE roles (
    role_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    role_key varchar(30) NOT NULL,
    name varchar(100) NOT NULL,
    {CREATED},
    CONSTRAINT roles_firm_id_role_key_key UNIQUE (firm_id, role_key),
    CONSTRAINT roles_role_key_check CHECK ({_in("role_key", ROLE_KEY)})
)""",
    f"""
CREATE TABLE user_roles (
    user_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    role_id uuid NOT NULL REFERENCES roles (role_id) ON DELETE RESTRICT,
    {FIRM},
    PRIMARY KEY (user_id, role_id)
)""",
    f"""
CREATE TABLE accounting_periods (
    period_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    period_start date NOT NULL,
    period_end date NOT NULL,
    locked_at timestamptz,
    locked_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    {CREATED},
    CONSTRAINT accounting_periods_firm_id_period_start_key UNIQUE (firm_id, period_start),
    CONSTRAINT accounting_periods_period_order_check CHECK (period_end > period_start)
)""",
    f"""
CREATE TABLE audit_log (
    audit_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    table_name varchar(63) NOT NULL,
    row_id text NOT NULL,
    action varchar(30) NOT NULL,
    "before" jsonb,
    "after" jsonb,
    actor_user_id uuid,
    reason text,
    at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT audit_log_action_check CHECK ({_in("action", AUDIT_ACTION)})
)""",
    f"""
CREATE TABLE clients (
    client_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_number varchar(20) NOT NULL,
    client_type varchar(30) NOT NULL,
    legal_name varchar(200) NOT NULL,
    display_name varchar(200),
    status varchar(30) NOT NULL,
    originating_attorney_id uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    payment_terms_days integer NOT NULL DEFAULT 30,
    tax_id_encrypted bytea,
    tax_id_last4 char(4),
    notes text,
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT clients_firm_id_client_number_key UNIQUE (firm_id, client_number),
    CONSTRAINT clients_client_type_check CHECK ({_in("client_type", CLIENT_TYPE)}),
    CONSTRAINT clients_status_check CHECK ({_in("status", CLIENT_STATUS)}),
    CONSTRAINT clients_payment_terms_days_check CHECK (payment_terms_days >= 0)
)""",
    f"""
CREATE TABLE client_contacts (
    contact_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE CASCADE,
    full_name varchar(200) NOT NULL,
    role_title varchar(100),
    email citext,
    phone varchar(40),
    address_line1 varchar(200),
    address_line2 varchar(200),
    city varchar(100),
    region varchar(100),
    postal_code varchar(20),
    country char(2) NOT NULL DEFAULT 'US',
    is_primary boolean NOT NULL DEFAULT false,
    receives_invoices boolean NOT NULL DEFAULT false,
    {LEGACY},
    {CREATED},
    {UPDATED}
)""",
    f"""
CREATE TABLE parties (
    party_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    name varchar(200) NOT NULL,
    normalized_name varchar(200) NOT NULL,
    kind varchar(30) NOT NULL,
    {CREATED},
    {UPDATED},
    CONSTRAINT parties_kind_check CHECK ({_in("kind", PARTY_KIND)})
)""",
    f"""
CREATE TABLE matters (
    matter_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    matter_number varchar(30) NOT NULL,
    title varchar(200) NOT NULL,
    practice_area varchar(60) NOT NULL,
    billing_arrangement varchar(30) NOT NULL,
    status varchar(30) NOT NULL,
    responsible_attorney_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    opened_date date,
    closed_date date,
    engagement_signed_at timestamptz,
    fee_cap_amount numeric(14,2),
    contingency_percent numeric(5,2),
    claim_number varchar(60),
    jurisdiction_code varchar(50),
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT matters_firm_id_matter_number_key UNIQUE (firm_id, matter_number),
    CONSTRAINT matters_billing_arrangement_check CHECK ({_in("billing_arrangement", BILLING_ARRANGEMENT)}),
    CONSTRAINT matters_status_check CHECK ({_in("status", MATTER_STATUS)}),
    CONSTRAINT matters_closed_date_check CHECK (closed_date IS NULL OR status = 'CLOSED')
)""",
    f"""
CREATE TABLE matter_parties (
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    party_id uuid NOT NULL REFERENCES parties (party_id) ON DELETE RESTRICT,
    {FIRM},
    role varchar(30) NOT NULL,
    PRIMARY KEY (matter_id, party_id, role),
    CONSTRAINT matter_parties_role_check CHECK ({_in("role", MATTER_PARTY_ROLE)})
)""",
    f"""
CREATE TABLE matter_team (
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    user_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {FIRM},
    team_role varchar(30) NOT NULL,
    rate_override numeric(12,4),
    PRIMARY KEY (matter_id, user_id),
    CONSTRAINT matter_team_team_role_check CHECK ({_in("team_role", TEAM_ROLE)})
)""",
    f"""
CREATE TABLE ethical_walls (
    wall_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    user_id uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    reason text NOT NULL,
    created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {CREATED},
    CONSTRAINT ethical_walls_matter_id_user_id_key UNIQUE (matter_id, user_id)
)""",
    f"""
CREATE TABLE bank_accounts (
    bank_account_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    kind varchar(30) NOT NULL,
    trust_type varchar(30),
    bank_name varchar(120) NOT NULL,
    account_last4 char(4) NOT NULL,
    display_name varchar(120) NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    {CREATED},
    {UPDATED},
    CONSTRAINT bank_accounts_kind_check CHECK ({_in("kind", BANK_KIND)}),
    CONSTRAINT bank_accounts_trust_type_check CHECK ({_in("trust_type", TRUST_TYPE)}),
    CONSTRAINT bank_accounts_trust_type_rule_check CHECK (
        (kind = 'TRUST' AND trust_type IS NOT NULL) OR (kind = 'OPERATING' AND trust_type IS NULL)
    )
)""",
    f"""
CREATE TABLE matter_trust_balances (
    matter_id uuid PRIMARY KEY REFERENCES matters (matter_id) ON DELETE RESTRICT,
    {FIRM},
    bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT,
    balance numeric(14,2) NOT NULL DEFAULT 0,
    cleared_balance numeric(14,2) NOT NULL DEFAULT 0,
    {UPDATED},
    CONSTRAINT matter_trust_balances_balance_check CHECK (balance >= 0),
    CONSTRAINT matter_trust_balances_cleared_balance_range_check CHECK (
        cleared_balance >= 0 AND cleared_balance <= balance
    )
)""",
    f"""
CREATE TABLE trust_ledger_entries (
    entry_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT,
    entry_type varchar(30) NOT NULL,
    amount numeric(14,2) NOT NULL,
    running_balance numeric(14,2) NOT NULL,
    transaction_date date NOT NULL,
    cleared_at timestamptz,
    payment_method varchar(30),
    reference_number varchar(60),
    payor_payee varchar(200),
    memo text NOT NULL,
    reverses_entry_id uuid REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {CREATED},
    CONSTRAINT trust_ledger_entries_entry_type_check CHECK ({_in("entry_type", ENTRY_TYPE)}),
    CONSTRAINT trust_ledger_entries_payment_method_check CHECK ({_in("payment_method", PAYMENT_METHOD)}),
    CONSTRAINT trust_ledger_entries_amount_nonzero_check CHECK (amount <> 0),
    CONSTRAINT trust_ledger_entries_running_balance_check CHECK (running_balance >= 0),
    CONSTRAINT trust_ledger_entries_amount_sign_check CHECK (
        (entry_type IN ('DEPOSIT', 'TRANSFER_IN') AND amount > 0)
        OR (entry_type IN ('INVOICE_APPLICATION', 'DISBURSEMENT', 'REFUND', 'TRANSFER_OUT') AND amount < 0)
        OR (entry_type = 'REVERSAL' AND reverses_entry_id IS NOT NULL)
    )
)""",
)

INDEXES = (
    "CREATE INDEX user_roles_firm_id_idx ON user_roles (firm_id)",
    "CREATE INDEX audit_log_firm_table_row_idx ON audit_log (firm_id, table_name, row_id)",
    "CREATE INDEX client_contacts_firm_client_idx ON client_contacts (firm_id, client_id)",
    "CREATE INDEX parties_firm_id_idx ON parties (firm_id)",
    "CREATE INDEX parties_normalized_name_trgm_idx ON parties USING gin (normalized_name gin_trgm_ops)",
    "CREATE INDEX matters_firm_client_idx ON matters (firm_id, client_id)",
    "CREATE INDEX matter_parties_firm_party_idx ON matter_parties (firm_id, party_id)",
    "CREATE INDEX matter_team_firm_user_idx ON matter_team (firm_id, user_id)",
    "CREATE INDEX ethical_walls_firm_id_idx ON ethical_walls (firm_id)",
    "CREATE INDEX bank_accounts_firm_id_idx ON bank_accounts (firm_id)",
    "CREATE INDEX matter_trust_balances_firm_bank_idx ON matter_trust_balances (firm_id, bank_account_id)",
    "CREATE INDEX trust_ledger_entries_firm_id_idx ON trust_ledger_entries (firm_id)",
    "CREATE INDEX trust_ledger_entries_matter_created_idx ON trust_ledger_entries (matter_id, created_at)",
)

CREATE_ROLE = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aegis_app') THEN
        CREATE ROLE aegis_app NOLOGIN;
    END IF;
END
$$
"""

FULL_ACCESS = (
    "firms",
    "users",
    "roles",
    "user_roles",
    "accounting_periods",
    "clients",
    "client_contacts",
    "parties",
    "matters",
    "matter_parties",
    "matter_team",
    "ethical_walls",
    "bank_accounts",
)


def upgrade() -> None:
    op.execute(UUID7_FUNCTION)
    op.execute(CURRENT_FIRM_FUNCTION)
    op.execute(TOUCH_FUNCTION)
    op.execute(NORMALIZE_FUNCTION)
    op.execute(NORMALIZE_TRIGGER_FUNCTION)
    for ddl in CREATE_TABLES:
        op.execute(ddl)
    for ddl in INDEXES:
        op.execute(ddl)
    for table in LEGACY_TABLES:
        op.execute(
            f"CREATE UNIQUE INDEX {table}_legacy_idx ON {table} (firm_id, legacy_source, legacy_id) "
            "WHERE legacy_id IS NOT NULL"
        )

    # Triggers: updated_at, normalized party names, audit log, period lock.
    for table in TOUCHED:
        op.execute(
            f"CREATE TRIGGER {table}_touch BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aegis_touch_updated_at()"
        )
    op.execute(
        "CREATE TRIGGER parties_normalize BEFORE INSERT OR UPDATE OF name ON parties "
        "FOR EACH ROW EXECUTE FUNCTION aegis_set_normalized_name()"
    )
    op.execute(AUDIT_FUNCTION)
    for table, key_columns in AUDITED.items():
        args = ", ".join(repr(column) for column in key_columns)
        op.execute(
            f"CREATE TRIGGER {table}_audit AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION aegis_audit_row({args})"
        )
    op.execute(PERIOD_FUNCTION)
    op.execute(PERIOD_TRIGGER_FUNCTION)
    op.execute(
        "CREATE TRIGGER trust_ledger_entries_period_lock BEFORE INSERT ON trust_ledger_entries "
        "FOR EACH ROW EXECUTE FUNCTION aegis_trust_period_check()"
    )

    # The application role and row-level security.
    op.execute(CREATE_ROLE)
    op.execute("GRANT USAGE ON SCHEMA public TO aegis_app")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(FULL_ACCESS)} TO aegis_app")
    op.execute("GRANT SELECT, INSERT ON trust_ledger_entries, audit_log TO aegis_app")
    op.execute("GRANT SELECT ON matter_trust_balances TO aegis_app")
    op.execute(
        "GRANT EXECUTE ON FUNCTION aegis_uuid7(), aegis_current_firm(), aegis_normalize_name(text), "
        "aegis_assert_period_open(uuid, date) TO aegis_app"
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_firm_isolation ON {table} FOR ALL TO aegis_app "
            "USING (firm_id = aegis_current_firm()) WITH CHECK (firm_id = aegis_current_firm())"
        )


def downgrade() -> None:
    # The aegis_app role is shared by the whole cluster, so it is not dropped.
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
