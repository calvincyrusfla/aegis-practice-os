"""E-billing submissions: LEDES files sent to the simulated e-billing portal (0020).

One firm-scoped table with row-level security and the audit trigger. The simulated portal decides at
once, so a submission is written with its decision. Rows are insert-only: ``aegis_app`` has SELECT and
INSERT only, and the guard raises ``EBILLING_SUBMISSION_IMMUTABLE`` (``ERRCODE = 'P0001'``) on update
or delete. A fixed invoice is sent again as a new submission.

Revision ID: 0020_ebilling_submissions
Revises: 0019_support_viewer
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020_ebilling_submissions"
down_revision: str | None = "0019_support_viewer"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ebilling_submissions"
STATUS = ("SUBMITTED", "ACCEPTED", "REJECTED")
FUNCTION = "aegis_ebilling_submission_guard()"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


CREATE_TABLE = f"""
CREATE TABLE ebilling_submissions (
    submission_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT,
    invoice_id uuid NOT NULL REFERENCES invoices (invoice_id) ON DELETE RESTRICT,
    portal_name varchar(80) NOT NULL DEFAULT 'Simulated LEDES portal',
    ledes_text text NOT NULL,
    submitted_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    submitted_at timestamptz NOT NULL DEFAULT now(),
    status varchar(10) NOT NULL DEFAULT 'SUBMITTED',
    decided_at timestamptz,
    reason text,
    line_results jsonb NOT NULL DEFAULT '[]'::jsonb,
    CONSTRAINT ebilling_submissions_status_check CHECK ({_in("status", STATUS)}),
    CONSTRAINT ebilling_submissions_reason_check CHECK (
        status <> 'REJECTED' OR (reason IS NOT NULL AND btrim(reason) <> '')
    ),
    CONSTRAINT ebilling_submissions_decided_check CHECK ((status = 'SUBMITTED') = (decided_at IS NULL)),
    CONSTRAINT ebilling_submissions_decided_at_check CHECK (
        decided_at IS NULL OR decided_at >= submitted_at
    ),
    CONSTRAINT ebilling_submissions_line_results_check CHECK (jsonb_typeof(line_results) = 'array')
)"""

INDEX = (
    "CREATE INDEX ebilling_submissions_firm_invoice_idx "
    "ON ebilling_submissions (firm_id, invoice_id, submitted_at)"
)

GUARD_FUNCTION = """
CREATE FUNCTION aegis_ebilling_submission_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'EBILLING_SUBMISSION_IMMUTABLE: An e-billing '
        || 'submission cannot be changed or deleted. Submit the invoice again instead.';
END
$$
"""


def upgrade() -> None:
    op.execute(CREATE_TABLE)
    op.execute(INDEX)
    op.execute(
        f"CREATE TRIGGER {TABLE}_audit AFTER INSERT OR UPDATE OR DELETE ON {TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION aegis_audit_row('submission_id')"
    )
    op.execute(GUARD_FUNCTION)
    op.execute(
        f"CREATE TRIGGER {TABLE}_guard BEFORE UPDATE OR DELETE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION {FUNCTION}"
    )

    # The application role and row-level security. Submissions are insert-only.
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO aegis_app")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {TABLE}_firm_isolation ON {TABLE} FOR ALL TO aegis_app "
        "USING (firm_id = aegis_current_firm()) WITH CHECK (firm_id = aegis_current_firm())"
    )


def downgrade() -> None:
    op.execute(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
