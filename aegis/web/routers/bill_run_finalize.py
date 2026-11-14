"""JSON API to finalize a bill run under /api/billing."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from aegis.billing.finalize import finalize, invoice_summaries
from aegis.web.session import CurrentUser, DbSession, app_settings

router = APIRouter(prefix="/api/billing")


class FinalizeRequest(BaseModel):
    prebill_ids: list[UUID] | None = None


@router.post("/runs/{run_id}/finalize")
def finalize_run(
    run_id: UUID,
    session: DbSession,
    user: CurrentUser,
    request: Request,
    body: FinalizeRequest | None = None,
) -> dict[str, Any]:
    prebill_ids = None if body is None else body.prebill_ids
    invoice_ids = finalize(session, user, run_id, prebill_ids, app_settings(request).is_demo)
    return {"invoices": invoice_summaries(session, invoice_ids)}
