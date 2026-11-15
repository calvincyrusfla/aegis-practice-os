"""Accounts receivable: payments, payment applications, invoice adjustments, reminders and disputes.

Payments are received from a payer and applied to that payer's issued invoices. Applications and
adjustments are append-only: a mistake is corrected with a reversal row, and a returned payment is
reversed in one call by ``aegis_ar_return_payment``. The guards refuse over-applying an invoice or
a payment, applying to a draft, void or credit memo invoice, and dates in a locked period; the
invoice and payment rows are locked while an application is checked, so concurrent applications
cannot over-apply. ``aegis_invoice_balance(invoice)`` returns an invoice's open balance.

Revision ID: 0006_ar
Revises: 0005
Create Date: 2026-11-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_ar"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = (
    "payments",
    "payment_applications",
    "invoice_adjustments",
    "invoice_reminders",
    "invoice_disputes",
)

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("payments", "invoice_disputes")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "payments": ("payment_id",),
    "payment_applications": ("application_id",),
    "invoice_adjustments": ("adjustment_id",),
    "invoice_reminders": ("reminder_id",),
    "invoice_disputes": ("dispute_id",),
}

FUNCTIONS = (
    "aegis_ar_return_payment(uuid, date, text)",
    "aegis_payment_application_guard()",
    "aegis_invoice_adjustment_guard()",
    "aegis_payment_guard()",
    "aegis_invoice_reminder_guard()",
    "aegis_invoice_dispute_guard()",
    "aegis_invoice_balance(uuid)",
)

PAYMENT_METHOD = ("CHECK", "ACH", "WIRE", "CARD", "CASH", "TRUST")
PAYMENT_STATUS = ("RECEIVED", "RETURNED")
ADJUSTMENT_KIND = ("CREDIT", "WRITE_OFF")
ADJUSTMENT_REASON = ("COURTESY", "BILLING_ERROR", "SMALL_BALANCE", "UNCOLLECTIBLE", "SETTLEMENT", "OTHER")
REMINDER_CHANNEL = ("EMAIL", "PORTAL", "PRINT")
DISPUTE_STATUS = ("OPEN", "RESOLVED")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED_BY = "created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT"
INVOICE = "invoice_id uuid NOT NULL REFERENCES invoices (invoice_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"
LEGACY = "legacy_source varchar(40),\n    legacy_id varchar(100)"

CREATE_TABLES = (
    f"""
CREATE TABLE payments (
    payment_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    client_id uuid NOT NULL REFERENCES clients (client_id) ON DELETE RESTRICT,
    received_on date NOT NULL,
    method varchar(30) NOT NULL,
    reference_number varchar(100),
    amount numeric(14,2) NOT NULL,
    bank_account_id uuid NOT NULL REFERENCES bank_accounts (bank_account_id) ON DELETE RESTRICT,
    trust_entry_id uuid REFERENCES trust_ledger_entries (entry_id) ON DELETE RESTRICT,
    status varchar(30) NOT NULL DEFAULT 'RECEIVED',
    returned_on date,
    return_reason text,
    memo text,
    {CREATED_BY},
    {LEGACY},
    {CREATED},
    {UPDATED},
    CONSTRAINT payments_trust_entry_id_key UNIQUE (trust_entry_id),
    CONSTRAINT payments_method_check CHECK ({_in("method", PAYMENT_METHOD)}),
    CONSTRAINT payments_status_check CHECK ({_in("status", PAYMENT_STATUS)}),
    CONSTRAINT payments_amount_check CHECK (amount > 0),
    CONSTRAINT payments_trust_entry_check CHECK ((method = 'TRUST') = (trust_entry_id IS NOT NULL)),
    CONSTRAINT payments_returned_check CHECK (
        (status = 'RETURNED' AND returned_on IS NOT NULL AND return_reason IS NOT NULL
            AND returned_on >= received_on)
        OR (status <> 'RETURNED' AND returned_on IS NULL AND return_reason IS NULL)
    )
)""",
    f"""
CREATE TABLE payment_applications (
    application_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    payment_id uuid NOT NULL REFERENCES payments (payment_id) ON DELETE RESTRICT,
    {INVOICE},
    amount numeric(14,2) NOT NULL,
    applied_on date NOT NULL,
    reverses_application_id uuid REFERENCES payment_applications (application_id) ON DELETE RESTRICT,
    {CREATED_BY},
    {CREATED},
    CONSTRAINT payment_applications_reverses_application_id_key UNIQUE (reverses_application_id),
    CONSTRAINT payment_applications_amount_check CHECK (amount <> 0),
    CONSTRAINT payment_applications_reversal_check CHECK (
        (reverses_application_id IS NULL AND amount > 0)
        OR (reverses_application_id IS NOT NULL AND amount < 0)
    )
)""",
    f"""
CREATE TABLE invoice_adjustments (
    adjustment_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    {INVOICE},
    kind varchar(30) NOT NULL,
    amount numeric(14,2) NOT NULL,
    adjusted_on date NOT NULL,
    reason_code varchar(40) NOT NULL,
    note text NOT NULL,
    {CREATED_BY},
    {CREATED},
    CONSTRAINT invoice_adjustments_kind_check CHECK ({_in("kind", ADJUSTMENT_KIND)}),
    CONSTRAINT invoice_adjustments_amount_check CHECK (amount > 0),
    CONSTRAINT invoice_adjustments_reason_code_check CHECK ({_in("reason_code", ADJUSTMENT_REASON)})
)""",
    f"""
CREATE TABLE invoice_reminders (
    reminder_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    {INVOICE},
    level smallint NOT NULL,
    sent_on date NOT NULL,
    channel varchar(30) NOT NULL,
    {CREATED_BY},
    {CREATED},
    CONSTRAINT invoice_reminders_invoice_id_level_key UNIQUE (invoice_id, level),
    CONSTRAINT invoice_reminders_level_check CHECK (level BETWEEN 1 AND 3),
    CONSTRAINT invoice_reminders_channel_check CHECK ({_in("channel", REMINDER_CHANNEL)})
)""",
    f"""
CREATE TABLE invoice_disputes (
    dispute_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    {INVOICE},
    opened_on date NOT NULL,
    reason text NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'OPEN',
    resolved_on date,
    resolution text,
    {CREATED_BY},
    {CREATED},
    {UPDATED},
    CONSTRAINT invoice_disputes_status_check CHECK ({_in("status", DISPUTE_STATUS)}),
    CONSTRAINT invoice_disputes_resolved_check CHECK (
        (status = 'RESOLVED' AND resolved_on IS NOT NULL AND resolution IS NOT NULL
            AND resolved_on >= opened_on)
        OR (status <> 'RESOLVED' AND resolved_on IS NULL AND resolution IS NULL)
    )
)""",
)

INDEXES = (
    "CREATE INDEX payments_firm_client_received_idx ON payments (firm_id, client_id, received_on)",
    "CREATE UNIQUE INDEX payments_legacy_idx ON payments (firm_id, legacy_source, legacy_id) "
    "WHERE legacy_id IS NOT NULL",
    "CREATE INDEX payment_applications_invoice_id_idx ON payment_applications (invoice_id)",
    "CREATE INDEX payment_applications_payment_id_idx ON payment_applications (payment_id)",
    "CREATE INDEX invoice_adjustments_firm_invoice_idx ON invoice_adjustments (firm_id, invoice_id)",
    "CREATE INDEX invoice_reminders_firm_id_idx ON invoice_reminders (firm_id)",
    "CREATE INDEX invoice_disputes_firm_invoice_idx ON invoice_disputes (firm_id, invoice_id)",
    "CREATE UNIQUE INDEX invoice_disputes_open_idx ON invoice_disputes (invoice_id) WHERE status = 'OPEN'",
)

BALANCE_FUNCTION = """
CREATE FUNCTION aegis_invoice_balance(p_invoice uuid) RETURNS numeric
LANGUAGE sql STABLE AS $$
    SELECT i.total
        - COALESCE((SELECT sum(a.amount) FROM payment_applications a WHERE a.invoice_id = i.invoice_id), 0)
        - COALESCE((SELECT sum(d.amount) FROM invoice_adjustments d WHERE d.invoice_id = i.invoice_id), 0)
    FROM invoices i
    WHERE i.invoice_id = p_invoice
$$
"""

# The payment row is locked before the invoice row everywhere (here and in the return function),
# so concurrent applications and returns wait for each other instead of deadlocking.
APPLICATION_GUARD_FUNCTION = """
CREATE FUNCTION aegis_payment_application_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_payment payments%ROWTYPE;
    v_invoice invoices%ROWTYPE;
    v_reversed payment_applications%ROWTYPE;
    v_trust_matter uuid;
    v_balance numeric;
    v_applied numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'APPLICATION_IMMUTABLE: Payment '
            || 'applications cannot be changed or deleted. Record a reversal of the application instead.';
    END IF;
    SELECT * INTO v_payment FROM payments WHERE payment_id = NEW.payment_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'PAYMENT_NOT_FOUND: The payment to apply does not exist in this firm.';
    END IF;
    SELECT * INTO v_invoice FROM invoices WHERE invoice_id = NEW.invoice_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'INVOICE_NOT_FOUND: The invoice to apply the payment to does not exist in this firm.';
    END IF;
    IF v_payment.status <> 'RECEIVED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYMENT_RETURNED: This payment was '
            || 'returned, so it cannot be applied to invoices.';
    END IF;
    IF NEW.reverses_application_id IS NULL
        AND (v_invoice.status NOT IN ('ISSUED', 'SENT') OR v_invoice.credit_of_invoice_id IS NOT NULL) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_NOT_OPEN: Payments can only be '
            || 'applied to issued or sent invoices, not to drafts, void invoices or credit memos.';
    END IF;
    IF v_invoice.bill_to_client_id <> v_payment.client_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYER_MISMATCH: This invoice is billed '
            || 'to another client than the one who made the payment.';
    END IF;
    IF v_payment.method = 'TRUST' THEN
        SELECT matter_id INTO v_trust_matter FROM trust_ledger_entries
        WHERE entry_id = v_payment.trust_entry_id;
        IF v_trust_matter IS DISTINCT FROM v_invoice.matter_id THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'TRUST_MATTER_MISMATCH: Trust money '
                || 'can only pay invoices of the matter it is held for.';
        END IF;
    END IF;
    PERFORM aegis_assert_period_open(NEW.firm_id, NEW.applied_on);
    IF NEW.applied_on < v_payment.received_on OR NEW.applied_on < v_invoice.invoice_date THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'APPLIED_TOO_EARLY: A payment cannot be '
            || 'applied before it was received or before the invoice date.';
    END IF;

    IF NEW.reverses_application_id IS NOT NULL THEN
        SELECT * INTO v_reversed FROM payment_applications
        WHERE application_id = NEW.reverses_application_id;
        IF NOT FOUND
            OR v_reversed.reverses_application_id IS NOT NULL
            OR v_reversed.payment_id <> NEW.payment_id
            OR v_reversed.invoice_id <> NEW.invoice_id
            OR NEW.amount <> -v_reversed.amount THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'REVERSAL_MISMATCH: A reversal must '
                || 'name an application of the same payment and invoice and undo exactly its amount.';
        END IF;
        RETURN NEW;
    END IF;

    v_balance := aegis_invoice_balance(NEW.invoice_id);
    IF NEW.amount > v_balance THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'OVER_APPLIED_INVOICE: The amount is more '
            || 'than the open balance of the invoice (' || v_balance::text || ').';
    END IF;
    SELECT COALESCE(sum(amount), 0) INTO v_applied FROM payment_applications
    WHERE payment_id = NEW.payment_id;
    IF v_applied + NEW.amount > v_payment.amount THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'OVER_APPLIED_PAYMENT: The amount is more '
            || 'than is left of the payment (' || (v_payment.amount - v_applied)::text || ').';
    END IF;
    RETURN NEW;
END
$$
"""

ADJUSTMENT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_invoice_adjustment_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_invoice invoices%ROWTYPE;
    v_balance numeric;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ADJUSTMENT_IMMUTABLE: Invoice '
            || 'adjustments cannot be changed or deleted.';
    END IF;
    SELECT * INTO v_invoice FROM invoices WHERE invoice_id = NEW.invoice_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'INVOICE_NOT_FOUND: The invoice to adjust does not exist in this firm.';
    END IF;
    IF v_invoice.status NOT IN ('ISSUED', 'SENT') OR v_invoice.credit_of_invoice_id IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_NOT_OPEN: Only issued or sent '
            || 'invoices can be credited or written off, not drafts, void invoices or credit memos.';
    END IF;
    PERFORM aegis_assert_period_open(NEW.firm_id, NEW.adjusted_on);
    IF NEW.adjusted_on < v_invoice.invoice_date THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ADJUSTED_TOO_EARLY: An invoice cannot be '
            || 'adjusted before its invoice date.';
    END IF;
    v_balance := aegis_invoice_balance(NEW.invoice_id);
    IF NEW.amount > v_balance THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'OVER_ADJUSTED: The amount is more than '
            || 'the open balance of the invoice (' || v_balance::text || ').';
    END IF;
    RETURN NEW;
END
$$
"""

PAYMENT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_payment_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_changeable text[] := ARRAY['status', 'returned_on', 'return_reason', 'memo', 'updated_at'];
    v_kind text;
    v_entry_bank uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYMENT_IMMUTABLE: Payments cannot be '
            || 'deleted. Return the payment instead.';
    END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.received_on);
        IF NEW.returned_on IS NOT NULL THEN
            PERFORM aegis_assert_period_open(NEW.firm_id, NEW.returned_on);
        END IF;
        IF NEW.method = 'TRUST' THEN
            -- A trust payment without a trust entry is refused by payments_trust_entry_check.
            IF NEW.trust_entry_id IS NOT NULL THEN
                SELECT bank_account_id INTO v_entry_bank FROM trust_ledger_entries
                WHERE entry_id = NEW.trust_entry_id;
                IF v_entry_bank IS DISTINCT FROM NEW.bank_account_id THEN
                    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'BANK_ACCOUNT_MISMATCH: A trust '
                        || 'payment must name the trust account its trust entry came from.';
                END IF;
            END IF;
        ELSE
            SELECT kind INTO v_kind FROM bank_accounts WHERE bank_account_id = NEW.bank_account_id;
            IF v_kind IS DISTINCT FROM 'OPERATING' THEN
                RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'BANK_ACCOUNT_MISMATCH: Payments '
                    || 'other than trust payments must be deposited to an operating account.';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW) - v_changeable) IS DISTINCT FROM (to_jsonb(OLD) - v_changeable)
        OR (NEW.status IS DISTINCT FROM OLD.status
            AND NOT (OLD.status = 'RECEIVED' AND NEW.status = 'RETURNED'))
        OR (OLD.status = 'RETURNED' AND (NEW.returned_on IS DISTINCT FROM OLD.returned_on
            OR NEW.return_reason IS DISTINCT FROM OLD.return_reason)) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYMENT_IMMUTABLE: Only the memo of a '
            || 'payment can change, and a received payment can be marked returned once.';
    END IF;
    IF OLD.status = 'RECEIVED' AND NEW.status = 'RETURNED' THEN
        IF NEW.method = 'TRUST' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'TRUST_PAYMENT_RETURN: A payment from '
                || 'trust cannot be returned here: trust reversals go through the trust ledger.';
        END IF;
        IF EXISTS (
            SELECT 1 FROM payment_applications a
            WHERE a.payment_id = NEW.payment_id AND a.amount > 0
                AND NOT EXISTS (
                    SELECT 1 FROM payment_applications r WHERE r.reverses_application_id = a.application_id
                )
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYMENT_APPLIED: This payment is still '
                || 'applied to invoices. Return it with aegis_ar_return_payment, which reverses them.';
        END IF;
    END IF;
    IF NEW.returned_on IS NOT NULL AND NEW.returned_on IS DISTINCT FROM OLD.returned_on THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.returned_on);
    END IF;
    RETURN NEW;
END
$$
"""

REMINDER_GUARD_FUNCTION = """
CREATE FUNCTION aegis_invoice_reminder_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_invoice invoices%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'REMINDER_IMMUTABLE: Payment reminders '
            || 'that were sent cannot be changed or deleted.';
    END IF;
    SELECT * INTO v_invoice FROM invoices WHERE invoice_id = NEW.invoice_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'INVOICE_NOT_FOUND: The invoice to remind about does not exist in this firm.';
    END IF;
    IF v_invoice.status NOT IN ('ISSUED', 'SENT') OR v_invoice.credit_of_invoice_id IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_NOT_OPEN: Reminders can only be '
            || 'sent for issued or sent invoices.';
    END IF;
    PERFORM aegis_assert_period_open(NEW.firm_id, NEW.sent_on);
    IF aegis_invoice_balance(NEW.invoice_id) <= 0 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_PAID: This invoice has no open '
            || 'balance, so no reminder is sent.';
    END IF;
    IF EXISTS (SELECT 1 FROM invoice_disputes WHERE invoice_id = NEW.invoice_id AND status = 'OPEN') THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVOICE_DISPUTED: This invoice has an '
            || 'open dispute. Resolve the dispute before sending a reminder.';
    END IF;
    RETURN NEW;
END
$$
"""

DISPUTE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_invoice_dispute_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_changeable text[] := ARRAY['status', 'resolved_on', 'resolution', 'updated_at'];
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPUTE_IMMUTABLE: Invoice disputes '
            || 'cannot be deleted. Resolve the dispute instead.';
    END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.opened_on);
        IF NEW.resolved_on IS NOT NULL THEN
            PERFORM aegis_assert_period_open(NEW.firm_id, NEW.resolved_on);
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'OPEN'
        OR (to_jsonb(NEW) - v_changeable) IS DISTINCT FROM (to_jsonb(OLD) - v_changeable) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'DISPUTE_IMMUTABLE: Only an open dispute '
            || 'can change, and only by being resolved.';
    END IF;
    IF NEW.resolved_on IS NOT NULL THEN
        PERFORM aegis_assert_period_open(NEW.firm_id, NEW.resolved_on);
    END IF;
    RETURN NEW;
END
$$
"""

RETURN_FUNCTION = """
CREATE FUNCTION aegis_ar_return_payment(p_payment uuid, p_returned_on date, p_reason text) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER AS $$
DECLARE
    v_payment payments%ROWTYPE;
    v_application record;
    v_user uuid := nullif(current_setting('app.user_id', true), '')::uuid;
BEGIN
    IF p_payment IS NULL OR p_returned_on IS NULL OR nullif(btrim(p_reason), '') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'INVALID_ARGUMENT: A payment, a return '
            || 'date and a reason are required.';
    END IF;
    SELECT * INTO v_payment FROM payments WHERE payment_id = p_payment FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001',
            MESSAGE = 'PAYMENT_NOT_FOUND: The payment to return does not exist in this firm.';
    END IF;
    IF v_payment.method = 'TRUST' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'TRUST_PAYMENT_RETURN: A payment from '
            || 'trust cannot be returned here: trust reversals go through the trust ledger.';
    END IF;
    IF v_payment.status <> 'RECEIVED' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PAYMENT_RETURNED: This payment was '
            || 'already returned.';
    END IF;
    FOR v_application IN
        SELECT a.application_id, a.invoice_id, a.amount
        FROM payment_applications a
        WHERE a.payment_id = p_payment AND a.amount > 0
            AND NOT EXISTS (
                SELECT 1 FROM payment_applications r WHERE r.reverses_application_id = a.application_id
            )
        ORDER BY a.application_id
    LOOP
        INSERT INTO payment_applications (
            firm_id, payment_id, invoice_id, amount, applied_on, reverses_application_id, created_by
        ) VALUES (
            v_payment.firm_id, p_payment, v_application.invoice_id, -v_application.amount, p_returned_on,
            v_application.application_id, COALESCE(v_user, v_payment.created_by)
        );
    END LOOP;
    UPDATE payments
    SET status = 'RETURNED', returned_on = p_returned_on, return_reason = p_reason
    WHERE payment_id = p_payment;
END
$$
"""

GUARDS = {
    "payments": "aegis_payment_guard()",
    "payment_applications": "aegis_payment_application_guard()",
    "invoice_adjustments": "aegis_invoice_adjustment_guard()",
    "invoice_reminders": "aegis_invoice_reminder_guard()",
    "invoice_disputes": "aegis_invoice_dispute_guard()",
}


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
    op.execute(BALANCE_FUNCTION)
    for ddl in (
        APPLICATION_GUARD_FUNCTION,
        ADJUSTMENT_GUARD_FUNCTION,
        PAYMENT_GUARD_FUNCTION,
        REMINDER_GUARD_FUNCTION,
        DISPUTE_GUARD_FUNCTION,
    ):
        op.execute(ddl)
    for table, function in GUARDS.items():
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    op.execute(RETURN_FUNCTION)

    # The application role and row-level security. The guards limit what may change.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TABLES)} TO aegis_app")
    op.execute("GRANT EXECUTE ON FUNCTION aegis_invoice_balance(uuid) TO aegis_app")
    op.execute("GRANT EXECUTE ON FUNCTION aegis_ar_return_payment(uuid, date, text) TO aegis_app")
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
