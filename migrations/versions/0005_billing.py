"""Billing tables: expenses, matter billing terms, split payers, bill runs, pre-bills, invoices.

Adds expenses (with a guard like the time entry guard), per-matter billing terms, fee
milestones, split payers (percents must total 100 at commit), bill runs, pre-bills and their
lines, invoices and invoice lines (immutable once issued) and gapless per-year invoice numbers.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = (
    "expenses",
    "matter_billing_terms",
    "bill_runs",
    "prebills",
    "prebill_lines",
    "invoices",
    "invoice_lines",
    "matter_fee_milestones",
    "matter_split_payers",
    "invoice_number_counters",
)

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = (
    "expenses",
    "matter_billing_terms",
    "bill_runs",
    "prebills",
    "prebill_lines",
    "invoices",
)

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "expenses": ("expense_id",),
    "matter_billing_terms": ("matter_id",),
    "matter_fee_milestones": ("milestone_id",),
    "matter_split_payers": ("matter_id", "client_id"),
    "bill_runs": ("bill_run_id",),
    "prebills": ("prebill_id",),
    "prebill_lines": ("line_id",),
    "invoices": ("invoice_id",),
    "invoice_lines": ("invoice_line_id",),
    "invoice_number_counters": ("firm_id", "year"),
}

# The counters are only changed by aegis_next_invoice_number().
FULL_ACCESS = tuple(t for t in TABLES if t != "invoice_number_counters")

FUNCTIONS = (
    "aegis_next_invoice_number(uuid, date)",
    "aegis_invoice_guard()",
    "aegis_expense_guard()",
    "aegis_split_payers_check()",
)

EXPENSE_KIND = ("HARD", "SOFT")
EXPENSE_STATUS = ("DRAFT", "RELEASED", "BILLED", "WRITTEN_OFF")
FLAT_FEE_BILL_ON = ("OPENING", "COMPLETION", "MILESTONES")
INVOICE_LAYOUT = ("STANDARD_DETAIL", "SUMMARY_BY_TIMEKEEPER")
TRUST_APPLY_CONSENT = ("YES", "NO", "ASK")
BILL_RUN_STATUS = ("OPEN", "FINALIZING", "CLOSED")
PREBILL_STATE = ("BUILT", "ATTORNEY_REVIEW", "READY", "HELD", "FINALIZED")
PREBILL_LINE_SOURCE = ("TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT")
INVOICE_LINE_SOURCE = ("TIME", "EXPENSE", "FLAT_FEE", "HYBRID_FEE", "ADJUSTMENT", "CREDIT")
WRITEDOWN_REASON = (
    "COURTESY",
    "INEFFICIENCY",
    "CLIENT_GUIDELINE",
    "RATE_DISCOUNT",
    "DUPLICATE",
    "NON_BILLABLE_WORK",
    "OTHER",
)
INVOICE_STATUS = ("DRAFT", "ISSUED", "SENT", "VOID")
LEDES_FORMAT = ("NONE", "LEDES_1998B", "LEDES_1998BI")
SENT_VIA = ("EMAIL", "PORTAL", "EBILLING", "PRINT")
TIMEKEEPER_CLASS = ("PARTNER", "ASSOCIATE", "OF_COUNSEL", "PARALEGAL", "LAW_CLERK", "STAFF")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"
LEGACY = "legacy_source varchar(40),\n    legacy_id varchar(100)"

CREATE_TABLES = (
    f"""
CREATE TABLE expenses (
    expense_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    incurred_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    expense_date date NOT NULL,
    description text NOT NULL,
    quantity numeric(10,2) NOT NULL DEFAULT 1,
    unit_cost numeric(12,4),
    amount numeric(14,2) NOT NULL,
    expense_code varchar(10),
    kind varchar(30) NOT NULL DEFAULT 'HARD',
    is_billable boolean NOT NULL DEFAULT true,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    receipt_ref text,
    created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT expenses_amount_check CHECK (amount >= 0),
    CONSTRAINT expenses_kind_check CHECK ({_in("kind", EXPENSE_KIND)}),
    CONSTRAINT expenses_status_check CHECK ({_in("status", EXPENSE_STATUS)})
)""",
    f"""
CREATE TABLE matter_billing_terms (
    matter_id uuid PRIMARY KEY REFERENCES matters (matter_id) ON DELETE RESTRICT,
    {FIRM},
    flat_fee_amount numeric(14,2),
    flat_fee_bill_on varchar(30),
    hybrid_monthly_amount numeric(14,2),
    hybrid_included_minutes integer,
    budget_amount numeric(14,2),
    invoice_layout varchar(30) NOT NULL DEFAULT 'STANDARD_DETAIL',
    trust_apply_consent varchar(30) NOT NULL DEFAULT 'NO',
    {UPDATED},
    CONSTRAINT matter_billing_terms_flat_fee_amount_check CHECK (flat_fee_amount >= 0),
    CONSTRAINT matter_billing_terms_flat_fee_bill_on_check CHECK (
        {_in("flat_fee_bill_on", FLAT_FEE_BILL_ON)}
    ),
    CONSTRAINT matter_billing_terms_hybrid_monthly_amount_check CHECK (hybrid_monthly_amount >= 0),
    CONSTRAINT matter_billing_terms_hybrid_included_minutes_check CHECK (hybrid_included_minutes >= 0),
    CONSTRAINT matter_billing_terms_budget_amount_check CHECK (budget_amount >= 0),
    CONSTRAINT matter_billing_terms_invoice_layout_check CHECK ({_in("invoice_layout", INVOICE_LAYOUT)}),
    CONSTRAINT matter_billing_terms_trust_apply_consent_check CHECK (
        {_in("trust_apply_consent", TRUST_APPLY_CONSENT)}
    )
)""",
    f"""
CREATE TABLE bill_runs (
    bill_run_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    name varchar(200) NOT NULL,
    period_start date NOT NULL,
    cut_off date NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'OPEN',
    created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    closed_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT bill_runs_status_check CHECK ({_in("status", BILL_RUN_STATUS)})
)""",
    f"""
CREATE TABLE prebills (
    prebill_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    bill_run_id uuid NOT NULL REFERENCES bill_runs (bill_run_id) ON DELETE RESTRICT,
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    state varchar(30) NOT NULL DEFAULT 'BUILT',
    reviewer_id uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    fees_total numeric(14,2) NOT NULL DEFAULT 0,
    expenses_total numeric(14,2) NOT NULL DEFAULT 0,
    adjustments_total numeric(14,2) NOT NULL DEFAULT 0,
    total numeric(14,2) NOT NULL DEFAULT 0,
    flag_count integer NOT NULL DEFAULT 0,
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb,
    reviewed_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT prebills_bill_run_id_matter_id_key UNIQUE (bill_run_id, matter_id),
    CONSTRAINT prebills_state_check CHECK ({_in("state", PREBILL_STATE)}),
    CONSTRAINT prebills_flag_count_check CHECK (flag_count >= 0)
)""",
    f"""
CREATE TABLE prebill_lines (
    line_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    prebill_id uuid NOT NULL REFERENCES prebills (prebill_id) ON DELETE CASCADE,
    source varchar(30) NOT NULL,
    time_entry_id uuid REFERENCES time_entries (entry_id) ON DELETE RESTRICT,
    expense_id uuid REFERENCES expenses (expense_id) ON DELETE RESTRICT,
    line_date date NOT NULL,
    description text NOT NULL,
    quantity numeric(10,2) NOT NULL DEFAULT 1,
    rate numeric(12,4),
    amount numeric(14,2) NOT NULL,
    included boolean NOT NULL DEFAULT true,
    writedown_amount numeric(14,2) NOT NULL DEFAULT 0,
    writedown_reason varchar(30),
    writedown_note text,
    edited_description text,
    flags jsonb NOT NULL DEFAULT '[]'::jsonb,
    sort_order integer NOT NULL DEFAULT 0,
    {CREATED},
    {UPDATED},
    CONSTRAINT prebill_lines_source_check CHECK ({_in("source", PREBILL_LINE_SOURCE)}),
    CONSTRAINT prebill_lines_writedown_amount_check CHECK (writedown_amount >= 0),
    CONSTRAINT prebill_lines_writedown_reason_check CHECK ({_in("writedown_reason", WRITEDOWN_REASON)}),
    CONSTRAINT prebill_lines_writedown_needs_reason_check CHECK (
        writedown_amount = 0 OR writedown_reason IS NOT NULL
    ),
    CONSTRAINT prebill_lines_source_ref_check CHECK (
        (source = 'TIME' AND time_entry_id IS NOT NULL AND expense_id IS NULL)
        OR (source = 'EXPENSE' AND expense_id IS NOT NULL AND time_entry_id IS NULL)
        OR (source NOT IN ('TIME', 'EXPENSE') AND time_entry_id IS NULL AND expense_id IS NULL)
    )
)""",
    f"""
CREATE TABLE invoices (
    invoice_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    invoice_number varchar(20),
    bill_run_id uuid REFERENCES bill_runs (bill_run_id) ON DELETE RESTRICT,
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    bill_to_client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    split_percent numeric(5,2) NOT NULL DEFAULT 100,
    invoice_date date NOT NULL,
    due_date date NOT NULL,
    period_start date,
    period_end date,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    fees_total numeric(14,2) NOT NULL DEFAULT 0,
    expenses_total numeric(14,2) NOT NULL DEFAULT 0,
    adjustments_total numeric(14,2) NOT NULL DEFAULT 0,
    total numeric(14,2) NOT NULL DEFAULT 0,
    layout varchar(30) NOT NULL DEFAULT 'STANDARD_DETAIL',
    ledes_format varchar(30) NOT NULL DEFAULT 'NONE',
    issued_at timestamptz,
    issued_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    sent_at timestamptz,
    sent_via varchar(30),
    void_at timestamptz,
    void_reason text,
    credit_of_invoice_id uuid REFERENCES invoices (invoice_id) ON DELETE RESTRICT,
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT invoices_firm_id_invoice_number_key UNIQUE (firm_id, invoice_number),
    CONSTRAINT invoices_status_check CHECK ({_in("status", INVOICE_STATUS)}),
    CONSTRAINT invoices_layout_check CHECK ({_in("layout", INVOICE_LAYOUT)}),
    CONSTRAINT invoices_ledes_format_check CHECK ({_in("ledes_format", LEDES_FORMAT)}),
    CONSTRAINT invoices_sent_via_check CHECK ({_in("sent_via", SENT_VIA)}),
    CONSTRAINT invoices_split_percent_check CHECK (split_percent > 0 AND split_percent <= 100),
    CONSTRAINT invoices_due_date_check CHECK (due_date >= invoice_date),
    CONSTRAINT invoices_number_check CHECK (status = 'DRAFT' OR invoice_number IS NOT NULL),
    CONSTRAINT invoices_amounts_check CHECK (
        (credit_of_invoice_id IS NULL AND fees_total >= 0 AND expenses_total >= 0 AND total >= 0)
        OR (credit_of_invoice_id IS NOT NULL AND fees_total <= 0 AND expenses_total <= 0 AND total <= 0)
    )
)""",
    f"""
CREATE TABLE invoice_lines (
    invoice_line_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    invoice_id uuid NOT NULL REFERENCES invoices (invoice_id) ON DELETE CASCADE,
    source varchar(30) NOT NULL,
    time_entry_id uuid REFERENCES time_entries (entry_id) ON DELETE RESTRICT,
    expense_id uuid REFERENCES expenses (expense_id) ON DELETE RESTRICT,
    line_date date NOT NULL,
    timekeeper_id uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    timekeeper_name varchar(200),
    timekeeper_class varchar(30),
    description text NOT NULL,
    task_code varchar(10),
    activity_code varchar(10),
    expense_code varchar(10),
    quantity numeric(10,2) NOT NULL DEFAULT 1,
    rate numeric(12,4),
    amount numeric(14,2) NOT NULL,
    writedown_amount numeric(14,2) NOT NULL DEFAULT 0,
    sort_order integer NOT NULL DEFAULT 0,
    CONSTRAINT invoice_lines_source_check CHECK ({_in("source", INVOICE_LINE_SOURCE)}),
    CONSTRAINT invoice_lines_timekeeper_class_check CHECK ({_in("timekeeper_class", TIMEKEEPER_CLASS)})
)""",
    f"""
CREATE TABLE matter_fee_milestones (
    milestone_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    description text NOT NULL,
    amount numeric(14,2) NOT NULL,
    sequence integer NOT NULL,
    completed_on date,
    billed_invoice_id uuid REFERENCES invoices (invoice_id) ON DELETE RESTRICT,
    CONSTRAINT matter_fee_milestones_amount_check CHECK (amount >= 0)
)""",
    f"""
CREATE TABLE matter_split_payers (
    matter_id uuid NOT NULL REFERENCES matters (matter_id) ON DELETE RESTRICT,
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    {FIRM},
    percent numeric(5,2) NOT NULL,
    is_primary boolean NOT NULL DEFAULT false,
    PRIMARY KEY (matter_id, client_id),
    CONSTRAINT matter_split_payers_percent_check CHECK (percent > 0 AND percent <= 100)
)""",
    f"""
CREATE TABLE invoice_number_counters (
    {FIRM},
    year integer NOT NULL,
    last_number integer NOT NULL DEFAULT 1000,
    PRIMARY KEY (firm_id, year)
)""",
)

INDEXES = (
    "CREATE INDEX expenses_firm_matter_status_idx ON expenses (firm_id, matter_id, status)",
    "CREATE UNIQUE INDEX expenses_legacy_idx ON expenses (firm_id, legacy_source, legacy_id) "
    "WHERE legacy_id IS NOT NULL",
    "CREATE INDEX matter_billing_terms_firm_id_idx ON matter_billing_terms (firm_id)",
    "CREATE INDEX bill_runs_firm_cut_off_idx ON bill_runs (firm_id, cut_off)",
    "CREATE INDEX prebills_firm_id_idx ON prebills (firm_id)",
    "CREATE INDEX prebill_lines_firm_prebill_idx ON prebill_lines (firm_id, prebill_id)",
    "CREATE INDEX invoices_firm_matter_idx ON invoices (firm_id, matter_id)",
    "CREATE INDEX invoices_firm_status_date_idx ON invoices (firm_id, status, invoice_date)",
    "CREATE UNIQUE INDEX invoices_legacy_idx ON invoices (firm_id, legacy_source, legacy_id) "
    "WHERE legacy_id IS NOT NULL",
    "CREATE INDEX invoice_lines_firm_invoice_idx ON invoice_lines (firm_id, invoice_id)",
    "CREATE INDEX matter_fee_milestones_firm_matter_idx ON matter_fee_milestones (firm_id, matter_id)",
    "CREATE INDEX matter_split_payers_firm_id_idx ON matter_split_payers (firm_id)",
)

EXPENSE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_expense_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND OLD.status = 'BILLED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'EXPENSE_BILLED: This expense is on an '
            || 'invoice, so it cannot be changed or deleted. Correct it with an adjustment or credit '
            || 'on the invoice instead.';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'EXPENSE_NOT_DRAFT: Only draft expenses '
                || 'can be deleted. Released expenses are corrected or written off instead.';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT'
        OR NEW.expense_date IS DISTINCT FROM OLD.expense_date
        OR (OLD.status = 'DRAFT' AND NEW.status IS DISTINCT FROM 'DRAFT') THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.expense_date);
    END IF;
    RETURN NEW;
END
$$
"""

INVOICE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_invoice_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_status text;
    v_changeable text[] := ARRAY['status', 'sent_at', 'sent_via', 'void_at', 'void_reason', 'updated_at'];
BEGIN
    IF TG_TABLE_NAME = 'invoice_lines' THEN
        IF TG_OP <> 'INSERT' THEN
            SELECT status INTO v_status FROM invoices WHERE invoice_id = OLD.invoice_id;
            IF v_status IS NOT NULL AND v_status <> 'DRAFT' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_ISSUED: This invoice has '
                    || 'been issued, so its lines cannot be changed or deleted. Void the invoice and '
                    || 'issue a credit memo or a new invoice instead.';
            END IF;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            SELECT status INTO v_status FROM invoices WHERE invoice_id = NEW.invoice_id;
            IF v_status IS NOT NULL AND v_status <> 'DRAFT' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_ISSUED: This invoice has '
                    || 'been issued, so its lines cannot be changed or deleted. Void the invoice and '
                    || 'issue a credit memo or a new invoice instead.';
            END IF;
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END IF;

    IF TG_OP = 'DELETE' THEN
        IF OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_ISSUED: This invoice has been '
                || 'issued, so it cannot be deleted. Void it and issue a credit memo or a new invoice '
                || 'instead.';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.invoice_date);
        RETURN NEW;
    END IF;
    IF OLD.status <> 'DRAFT' THEN
        IF OLD.status = 'VOID'
            OR NOT (
                (OLD.status = 'ISSUED' AND NEW.status IN ('ISSUED', 'SENT', 'VOID'))
                OR (OLD.status = 'SENT' AND NEW.status IN ('SENT', 'VOID'))
            )
            OR (to_jsonb(NEW) - v_changeable) IS DISTINCT FROM (to_jsonb(OLD) - v_changeable) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_ISSUED: This invoice has been '
                || 'issued, so only its status (issued, sent, void) and its sent and void details can '
                || 'change. Void it and issue a credit memo or a new invoice instead.';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.status <> 'DRAFT' OR NEW.invoice_date IS DISTINCT FROM OLD.invoice_date THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.invoice_date);
    END IF;
    RETURN NEW;
END
$$
"""

NEXT_NUMBER_FUNCTION = """
CREATE FUNCTION aegis_next_invoice_number(p_firm uuid, p_date date) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_current uuid := aegis_current_firm();
    v_year integer;
    v_number integer;
BEGIN
    IF p_firm IS NULL OR p_date IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'INVALID_ARGUMENT: A firm and an invoice date are required.';
    END IF;
    IF v_current IS NOT NULL AND v_current <> p_firm THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'FIRM_MISMATCH: Invoice numbers can only be taken for the current firm.';
    END IF;
    v_year := extract(year FROM p_date)::integer;
    INSERT INTO invoice_number_counters (firm_id, year) VALUES (p_firm, v_year)
    ON CONFLICT (firm_id, year) DO NOTHING;
    -- The row lock is held until the caller's transaction ends, so numbers are gapless.
    SELECT c.last_number INTO v_number
    FROM invoice_number_counters c
    WHERE c.firm_id = p_firm AND c.year = v_year
    FOR UPDATE;
    v_number := v_number + 1;
    UPDATE invoice_number_counters c SET last_number = v_number
    WHERE c.firm_id = p_firm AND c.year = v_year;
    RETURN 'INV-' || lpad((v_year % 100)::text, 2, '0') || '-'
        || CASE WHEN v_number > 9999 THEN v_number::text ELSE lpad(v_number::text, 4, '0') END;
END
$$
"""

SPLIT_CHECK_FUNCTION = """
CREATE FUNCTION aegis_split_payers_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_matters uuid[] := ARRAY[]::uuid[];
    v_matter uuid;
    v_count integer;
    v_total numeric;
BEGIN
    IF TG_OP <> 'DELETE' THEN
        v_matters := v_matters || NEW.matter_id;
    END IF;
    IF TG_OP <> 'INSERT' THEN
        v_matters := v_matters || OLD.matter_id;
    END IF;
    FOREACH v_matter IN ARRAY v_matters LOOP
        SELECT count(*), COALESCE(sum(percent), 0) INTO v_count, v_total
        FROM matter_split_payers WHERE matter_id = v_matter;
        IF v_count > 0 AND v_total <> 100 THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SPLIT_NOT_100: The split payer '
                || 'percentages for this matter add up to ' || v_total::text || ', not 100.00. '
                || 'Adjust the shares so they total 100.00.';
        END IF;
    END LOOP;
    RETURN NULL;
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
    op.execute(EXPENSE_GUARD_FUNCTION)
    op.execute(
        "CREATE TRIGGER expenses_guard BEFORE INSERT OR UPDATE OR DELETE ON expenses "
        "FOR EACH ROW EXECUTE FUNCTION aegis_expense_guard()"
    )
    op.execute(INVOICE_GUARD_FUNCTION)
    for table in ("invoices", "invoice_lines"):
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aegis_invoice_guard()"
        )
    op.execute(SPLIT_CHECK_FUNCTION)
    op.execute(
        "CREATE CONSTRAINT TRIGGER matter_split_payers_total AFTER INSERT OR UPDATE OR DELETE "
        "ON matter_split_payers DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION aegis_split_payers_check()"
    )
    op.execute(NEXT_NUMBER_FUNCTION)

    # The application role and row-level security. The guards limit what may change.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(FULL_ACCESS)} TO aegis_app")
    op.execute("GRANT SELECT ON invoice_number_counters TO aegis_app")
    op.execute("GRANT EXECUTE ON FUNCTION aegis_next_invoice_number(uuid, date) TO aegis_app")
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
