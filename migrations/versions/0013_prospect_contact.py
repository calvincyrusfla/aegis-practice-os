"""Prospect contact person: ``prospects.contact_name``, who signs for an organization.

Revision ID: 0013_prospect_contact
Revises: 0012_intake
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_prospect_contact"
down_revision: str | None = "0012_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE prospects ADD COLUMN contact_name varchar(200)")


def downgrade() -> None:
    op.execute("ALTER TABLE prospects DROP COLUMN IF EXISTS contact_name")
