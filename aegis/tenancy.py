"""Per-transaction firm and user context for row-level security (convention N3)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session


@contextmanager
def firm_session(engine: Engine | Connection, firm_id: UUID, user_id: UUID | None) -> Iterator[Session]:
    """Yield a session that sees one firm only, acting as ``user_id``.

    The transaction runs as the ``aegis_app`` role with ``app.firm_id`` and ``app.user_id`` set
    for its duration, so row-level security and the audit log know who acts for which firm.
    Commits on success and rolls back on any error. Do not commit inside the block: the
    settings only last until the end of the transaction.
    """
    session = Session(engine)
    try:
        session.execute(text("SET LOCAL ROLE aegis_app"))
        session.execute(text("SELECT set_config('app.firm_id', :value, true)"), {"value": str(firm_id)})
        session.execute(
            text("SELECT set_config('app.user_id', :value, true)"),
            {"value": "" if user_id is None else str(user_id)},
        )
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def current_firm_id(session: Session) -> UUID | None:
    """The firm the session's transaction is limited to, or None if none is set."""
    value = session.execute(text("SELECT aegis_current_firm()")).scalar_one()
    if value is None:
        return None
    return UUID(str(value))
