"""Calendar events can be deleted by the application role.

The firm isolation policy on ``calendar_events`` (``FOR ALL``) already covers deletes, and the
audit trigger records each delete with the row as it was.

Revision ID: 0015_calendar_event_delete
Revises: 0014_deadlines
Create Date: 2026-11-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015_calendar_event_delete"
down_revision: str | None = "0014_deadlines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON calendar_events TO aegis_app")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON calendar_events FROM aegis_app")
