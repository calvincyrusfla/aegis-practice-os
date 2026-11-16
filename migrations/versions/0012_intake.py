"""Matter intake: prospects, their parties, conflict searches and hits, signature requests, outbox.

A conflict hit is resolved once: it needs a reason, a waiver needs the consent, a current-client
conflict cannot be cleared and a resolved hit never goes back to open. A signature request leaves
``SENT`` exactly once. The outbox is insert-only (``OUTBOX_IMMUTABLE``).

Revision ID: 0012_intake
Revises: 0011_trust_import_posting
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_intake"
down_revision: str | None = "0011_trust_import_posting"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Creation order matters: later tables reference earlier ones.
TABLES = (
    "prospects",
    "prospect_parties",
    "conflict_searches",
    "conflict_hits",
    "signature_requests",
    "outbox_messages",
)

# Tables that carry updated_at, kept by aegis_touch_updated_at().
TOUCHED = ("prospects", "conflict_hits", "signature_requests")

# Audited tables and the columns that make up each primary key.
AUDITED = {
    "prospects": ("prospect_id",),
    "prospect_parties": ("prospect_party_id",),
    "conflict_searches": ("search_id",),
    "conflict_hits": ("hit_id",),
    "signature_requests": ("request_id",),
    "outbox_messages": ("message_id",),
}

# Tables whose names are normalized by aegis_set_normalized_name().
NORMALIZED = ("prospects", "prospect_parties")

FUNCTIONS = (
    "aegis_conflict_hit_guard()",
    "aegis_signature_request_guard()",
    "aegis_outbox_guard()",
)

GUARDS = {
    "conflict_hits": ("BEFORE INSERT OR UPDATE", "aegis_conflict_hit_guard()"),
    "signature_requests": ("BEFORE UPDATE", "aegis_signature_request_guard()"),
    "outbox_messages": ("BEFORE UPDATE OR DELETE", "aegis_outbox_guard()"),
}

PROSPECT_KIND = ("PERSON", "ORGANIZATION")
PROSPECT_STATUS = (
    "DRAFT",
    "CONFLICT_CHECK",
    "CLEARED",
    "WAIVED",
    "DECLINED",
    "ENGAGEMENT_SENT",
    "ENGAGED",
    "OPENED",
)
BILLING_ARRANGEMENT = ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID", "PRO_BONO")
PROSPECT_PARTY_ROLE = (
    "ADVERSE_PARTY",
    "OPPOSING_COUNSEL",
    "INSURER",
    "CO_DEFENDANT",
    "WITNESS",
    "JUDGE",
    "RELATED_ENTITY",
)
HIT_KIND = (
    "CURRENT_CLIENT_ADVERSE",
    "FORMER_CLIENT_ADVERSE",
    "ADVERSE_IN_OTHER_MATTER",
    "SAME_PARTY_OTHER_SIDE",
    "NAME_SIMILAR",
)
HIT_RESOLUTION = ("OPEN", "CLEARED", "WAIVED")
DOCUMENT_KIND = ("ENGAGEMENT_LETTER", "CLOSING_STATEMENT", "OTHER")
SIGNATURE_STATUS = ("SENT", "SIGNED", "DECLINED", "VOID")
SIGNATURE_METHOD = ("SIMULATED", "PROVIDER")
OUTBOX_KIND = ("ENGAGEMENT_LETTER", "INVOICE", "REMINDER", "TRUST_NOTICE", "PORTAL_INVITE", "OTHER")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


FIRM = "firm_id uuid NOT NULL REFERENCES firms (firm_id) ON DELETE RESTRICT"
CREATED_BY = "created_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
UPDATED = "updated_at timestamptz NOT NULL DEFAULT now()"

CREATE_TABLES = (
    f"""
CREATE TABLE prospects (
    prospect_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    kind varchar(30) NOT NULL,
    name varchar(200) NOT NULL,
    normalized_name varchar(200) NOT NULL,
    aliases text[] NOT NULL DEFAULT '{{}}',
    email varchar(254),
    phone varchar(40),
    address_line1 varchar(200),
    address_line2 varchar(200),
    city varchar(100),
    region varchar(100),
    postal_code varchar(20),
    country char(2) NOT NULL DEFAULT 'US',
    practice_area varchar(60),
    matter_title varchar(200),
    responsible_attorney_id uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    billing_arrangement varchar(30),
    terms jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    status varchar(30) NOT NULL DEFAULT 'DRAFT',
    declined_reason text,
    opened_matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    {CREATED_BY},
    {CREATED},
    {UPDATED},
    CONSTRAINT prospects_kind_check CHECK ({_in("kind", PROSPECT_KIND)}),
    CONSTRAINT prospects_billing_arrangement_check CHECK ({_in("billing_arrangement", BILLING_ARRANGEMENT)}),
    CONSTRAINT prospects_status_check CHECK ({_in("status", PROSPECT_STATUS)}),
    CONSTRAINT prospects_opened_matter_id_check CHECK ((status = 'OPENED') = (opened_matter_id IS NOT NULL))
)""",
    f"""
CREATE TABLE prospect_parties (
    prospect_party_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    prospect_id uuid NOT NULL REFERENCES prospects (prospect_id) ON DELETE CASCADE,
    name varchar(200) NOT NULL,
    normalized_name varchar(200) NOT NULL,
    aliases text[] NOT NULL DEFAULT '{{}}',
    role varchar(30) NOT NULL,
    {CREATED},
    CONSTRAINT prospect_parties_role_check CHECK ({_in("role", PROSPECT_PARTY_ROLE)})
)""",
    f"""
CREATE TABLE conflict_searches (
    search_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    prospect_id uuid NOT NULL REFERENCES prospects (prospect_id) ON DELETE RESTRICT,
    terms jsonb NOT NULL DEFAULT '[]'::jsonb,
    run_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    run_at timestamptz NOT NULL DEFAULT now(),
    hit_count integer NOT NULL DEFAULT 0,
    CONSTRAINT conflict_searches_hit_count_check CHECK (hit_count >= 0)
)""",
    f"""
CREATE TABLE conflict_hits (
    hit_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    search_id uuid NOT NULL REFERENCES conflict_searches (search_id) ON DELETE RESTRICT,
    searched_name varchar(200) NOT NULL,
    matched_name varchar(200) NOT NULL,
    matched_party_id uuid REFERENCES parties (party_id) ON DELETE RESTRICT,
    matched_client_id uuid REFERENCES clients (client_id) ON DELETE RESTRICT,
    matched_matter_id uuid REFERENCES matters (matter_id) ON DELETE RESTRICT,
    matched_prospect_id uuid REFERENCES prospects (prospect_id) ON DELETE RESTRICT,
    existing_role varchar(40),
    kind varchar(40) NOT NULL,
    score numeric(4,3) NOT NULL,
    resolution varchar(30) NOT NULL DEFAULT 'OPEN',
    resolution_reason text,
    consent_by text,
    consent_on date,
    resolved_by uuid REFERENCES users (user_id) ON DELETE RESTRICT,
    resolved_at timestamptz,
    {CREATED},
    {UPDATED},
    CONSTRAINT conflict_hits_kind_check CHECK ({_in("kind", HIT_KIND)}),
    CONSTRAINT conflict_hits_score_check CHECK (score >= 0 AND score <= 1),
    CONSTRAINT conflict_hits_resolution_check CHECK ({_in("resolution", HIT_RESOLUTION)})
)""",
    f"""
CREATE TABLE signature_requests (
    request_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    document_kind varchar(30) NOT NULL,
    subject_id uuid NOT NULL,
    title varchar(200) NOT NULL,
    document bytea NOT NULL,
    document_sha256 char(64) NOT NULL,
    signer_name varchar(200) NOT NULL,
    signer_email varchar(254) NOT NULL,
    status varchar(30) NOT NULL DEFAULT 'SENT',
    method varchar(30) NOT NULL DEFAULT 'SIMULATED',
    sent_by uuid NOT NULL REFERENCES users (user_id) ON DELETE RESTRICT,
    sent_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    decline_reason text,
    token varchar(64) NOT NULL,
    {CREATED},
    {UPDATED},
    CONSTRAINT signature_requests_token_key UNIQUE (token),
    CONSTRAINT signature_requests_document_kind_check CHECK ({_in("document_kind", DOCUMENT_KIND)}),
    CONSTRAINT signature_requests_status_check CHECK ({_in("status", SIGNATURE_STATUS)}),
    CONSTRAINT signature_requests_method_check CHECK ({_in("method", SIGNATURE_METHOD)}),
    CONSTRAINT signature_requests_completed_at_check CHECK (
        (completed_at IS NOT NULL) = (status IN ('SIGNED', 'DECLINED'))
    )
)""",
    f"""
CREATE TABLE outbox_messages (
    message_id uuid PRIMARY KEY DEFAULT aegis_uuid7(),
    {FIRM},
    kind varchar(40) NOT NULL,
    to_addresses text[] NOT NULL DEFAULT '{{}}',
    cc_addresses text[] NOT NULL DEFAULT '{{}}',
    subject varchar(300) NOT NULL,
    body text NOT NULL,
    attachments jsonb NOT NULL DEFAULT '[]'::jsonb,
    related_kind varchar(40),
    related_id uuid,
    {CREATED_BY},
    {CREATED},
    CONSTRAINT outbox_messages_kind_check CHECK ({_in("kind", OUTBOX_KIND)})
)""",
)

INDEXES = (
    "CREATE INDEX prospects_firm_status_idx ON prospects (firm_id, status)",
    "CREATE INDEX prospects_normalized_name_trgm_idx ON prospects USING gin (normalized_name gin_trgm_ops)",
    "CREATE INDEX prospect_parties_firm_prospect_idx ON prospect_parties (firm_id, prospect_id)",
    "CREATE INDEX prospect_parties_normalized_name_trgm_idx "
    "ON prospect_parties USING gin (normalized_name gin_trgm_ops)",
    "CREATE INDEX conflict_searches_firm_prospect_idx ON conflict_searches (firm_id, prospect_id)",
    "CREATE INDEX conflict_hits_firm_search_idx ON conflict_hits (firm_id, search_id)",
    "CREATE INDEX signature_requests_firm_subject_idx ON signature_requests (firm_id, subject_id)",
    "CREATE INDEX outbox_messages_firm_created_idx ON outbox_messages (firm_id, created_at)",
)

# parties.normalized_name already has a trigram index from 0002.

HIT_GUARD_FUNCTION = """
CREATE FUNCTION aegis_conflict_hit_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.resolution <> 'OPEN' AND NEW.resolution = 'OPEN' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'HIT_ALREADY_RESOLVED: A resolved '
            || 'conflict hit cannot be reopened.';
    END IF;
    IF NEW.resolution <> 'OPEN' THEN
        IF coalesce(btrim(NEW.resolution_reason), '') = '' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'RESOLUTION_REASON_REQUIRED: Resolving a conflict hit needs a reason.';
        END IF;
        IF NEW.resolution = 'WAIVED'
            AND (coalesce(btrim(NEW.consent_by), '') = '' OR NEW.consent_on IS NULL) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001',
                MESSAGE = 'CONSENT_REQUIRED: A waiver needs who consented and the date of consent.';
        END IF;
        IF NEW.resolution = 'CLEARED' AND NEW.kind = 'CURRENT_CLIENT_ADVERSE' THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CLEAR_NOT_ALLOWED: A conflict with '
                || 'a current client cannot be cleared; it needs a waiver or the prospect is declined.';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

SIGNATURE_GUARD_FUNCTION = """
CREATE FUNCTION aegis_signature_request_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'SENT' THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'SIGNATURE_ALREADY_COMPLETED: A '
            || 'signature request that is signed, declined or void cannot be changed.';
    END IF;
    RETURN NEW;
END
$$
"""

OUTBOX_GUARD_FUNCTION = """
CREATE FUNCTION aegis_outbox_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING ERRCODE = 'P0001',
        MESSAGE = 'OUTBOX_IMMUTABLE: Outbox messages cannot be changed or deleted.';
END
$$
"""


def upgrade() -> None:
    for ddl in CREATE_TABLES:
        op.execute(ddl)
    for ddl in INDEXES:
        op.execute(ddl)

    # Triggers: updated_at, normalized names, audit log, and the guards.
    for table in TOUCHED:
        op.execute(
            f"CREATE TRIGGER {table}_touch BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aegis_touch_updated_at()"
        )
    for table in NORMALIZED:
        op.execute(
            f"CREATE TRIGGER {table}_normalize BEFORE INSERT OR UPDATE OF name ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION aegis_set_normalized_name()"
        )
    for table, key_columns in AUDITED.items():
        args = ", ".join(repr(column) for column in key_columns)
        op.execute(
            f"CREATE TRIGGER {table}_audit AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION aegis_audit_row({args})"
        )
    for ddl in (HIT_GUARD_FUNCTION, SIGNATURE_GUARD_FUNCTION, OUTBOX_GUARD_FUNCTION):
        op.execute(ddl)
    for table, (timing, function) in GUARDS.items():
        op.execute(
            f"CREATE TRIGGER {table}_guard {timing} ON {table} "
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
