"""JSON API behind Settings -> Reset demo data (docs/api.md, docs/demo-edition.md section 11)."""

from __future__ import annotations

import threading
import time
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from aegis.auth.permissions import Permission
from aegis.demo.generate import DEFAULT_SEED
from aegis.demo.reset import ResetError, reset_quietly
from aegis.tenancy import firm_session
from aegis.web.session import ApiError, CurrentUser, app_engine, app_settings, load_session_user

router = APIRouter(prefix="/api/demo")

RESET_LOCK = threading.Lock()
NOT_DEMO_MESSAGE = "This is only available in the demo edition."

# What the last reset in this process wrote, used when the database holds no demo state table.
_last_state: dict[str, Any] | None = None


class ResetRequest(BaseModel):
    seed: int = DEFAULT_SEED
    anchor: str | None = None


def _require_demo(request: Request) -> None:
    if not app_settings(request).is_demo:
        raise ApiError(404, "NOT_DEMO", NOT_DEMO_MESSAGE)


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _stored_state(request: Request) -> dict[str, Any] | None:
    engine = app_engine(request)
    with engine.connect() as connection:
        if connection.execute(text("SELECT to_regclass('public.demo_state')")).scalar() is None:
            return None
        row = connection.execute(
            text("SELECT seed, anchor_date, generated_at FROM public.demo_state LIMIT 1")
        ).one_or_none()
    if row is None:
        return None
    return {"seed": row.seed, "anchor": _iso(row.anchor_date), "generated_at": _iso(row.generated_at)}


@router.get("/state")
def demo_state(request: Request, user: CurrentUser) -> dict[str, Any]:
    _require_demo(request)
    state = _stored_state(request) or _last_state
    if state is None:
        return {"seed": DEFAULT_SEED, "anchor": None, "generated_at": None}
    return dict(state)


@router.post("/reset")
def demo_reset(request: Request, body: ResetRequest, user: CurrentUser) -> dict[str, Any]:
    global _last_state
    _require_demo(request)
    if Permission.reset_demo not in user.permissions:
        raise ApiError(403, "PERMISSION_DENIED", "You do not have permission to reset the demo data.")
    anchor: date | None = None
    if body.anchor is not None:
        try:
            anchor = date.fromisoformat(body.anchor)
        except ValueError:
            message = "Dates are written YYYY-MM-DD, for example 2026-12-14."
            raise ApiError(400, "INVALID_DATE", message) from None
    if not RESET_LOCK.acquire(blocking=False):
        raise ApiError(409, "RESET_RUNNING", "A reset is already running. Wait for it to finish.")
    try:
        settings = app_settings(request)
        engine = app_engine(request)
        started = time.monotonic()
        # Idle pooled connections would block DROP SCHEMA.
        engine.dispose()
        try:
            summary = reset_quietly(settings, body.seed, anchor)
        except ResetError as exc:
            raise ApiError(500, "RESET_FAILED", str(exc)) from exc
        finally:
            engine.dispose()
        took = round(time.monotonic() - started, 2)
        _last_state = {
            "seed": summary.seed,
            "anchor": summary.anchor.isoformat(),
            "generated_at": datetime.now().astimezone().isoformat(),
        }
        with firm_session(engine, user.firm_id, user.user_id) as session:
            still_valid = load_session_user(session, user.user_id, user.firm_id, settings.is_demo)
    finally:
        RESET_LOCK.release()
    return {
        "seed": summary.seed,
        "anchor": summary.anchor.isoformat(),
        "counts": summary.counts,
        "took_seconds": took,
        "sign_in_again": still_valid is None,
    }
