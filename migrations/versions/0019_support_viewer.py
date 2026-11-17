"""Support viewer: a firm user row that stands in for a technician during an approved session (0019).

``users`` gains ``is_support`` (default false) and ``support_technician_id`` (unique, references
``technician_accounts``). A support user exists once per technician, has no roles and is never listed
for people to choose. The check ``is_support = (support_technician_id IS NOT NULL)`` ties the two columns.

Revision ID: 0019_support_viewer
Revises: 0018_branding_technician
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019_support_viewer"
down_revision: str | None = "0018_branding_technician"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN is_support boolean NOT NULL DEFAULT false")
    op.execute(
        "ALTER TABLE users ADD COLUMN support_technician_id uuid "
        "REFERENCES technician_accounts (technician_id) ON DELETE RESTRICT"
    )
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT users_support_technician_id_key UNIQUE (support_technician_id)"
    )
    op.execute(
        "ALTER TABLE users ADD CONSTRAINT users_is_support_check "
        "CHECK (is_support = (support_technician_id IS NOT NULL))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_is_support_check")
    op.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_support_technician_id_key")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS support_technician_id")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS is_support")
