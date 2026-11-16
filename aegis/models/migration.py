"""Timeslips import tables: one row per import and the uploaded files it was staged from (0010).

A firm has at most one unfinished import (``timeslips_imports_unfinished_idx``). A committed import
and its files are final (``IMPORT_ALREADY_COMMITTED``).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aegis.db import Base
from aegis.models.platform import created_at_col, firm_fk, fk, in_list, updated_at_col, uuid_pk

IMPORT_STATUS = ("STAGED", "DRY_RUN_OK", "DRY_RUN_FAILED", "COMMITTED", "FAILED")
UNFINISHED = ("STAGED", "DRY_RUN_OK", "DRY_RUN_FAILED", "FAILED")


class TimeslipsImport(Base):
    """One attempt to import a Timeslips export, with its issues and tie-out report."""

    __tablename__ = "timeslips_imports"
    __table_args__ = (
        CheckConstraint(in_list("status", IMPORT_STATUS), name="status"),
        CheckConstraint(
            "cutover = (date_trunc('month', cutover) + interval '1 month - 1 day')::date",
            name="cutover",
        ),
        Index(
            "timeslips_imports_unfinished_idx",
            "firm_id",
            unique=True,
            postgresql_where=text(in_list("status", UNFINISHED)),
        ),
        Index("timeslips_imports_firm_id_idx", "firm_id", "created_at"),
    )

    import_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    status: Mapped[str] = mapped_column(String(30), server_default=text("'STAGED'"))
    cutover: Mapped[date] = mapped_column(Date)
    operating_bank_account_id: Mapped[uuid.UUID] = fk("bank_accounts.bank_account_id")
    trust_bank_account_id: Mapped[uuid.UUID | None] = fk("bank_accounts.bank_account_id", nullable=True)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    tieout: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by: Mapped[uuid.UUID] = fk("users.user_id")
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = updated_at_col()
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TimeslipsImportFile(Base):
    """One uploaded file of an import, kept as received."""

    __tablename__ = "timeslips_import_files"
    __table_args__ = (
        UniqueConstraint("import_id", "filename", name="timeslips_import_files_import_id_filename_key"),
        CheckConstraint("size_bytes >= 0", name="size"),
        Index("timeslips_import_files_firm_id_idx", "firm_id"),
    )

    file_id: Mapped[uuid.UUID] = uuid_pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    import_id: Mapped[uuid.UUID] = fk("timeslips_imports.import_id", ondelete="CASCADE")
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(CHAR(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = created_at_col()
