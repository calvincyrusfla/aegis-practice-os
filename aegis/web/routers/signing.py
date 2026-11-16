"""Public signing endpoints (no sign-in; the token in the link is the credential). See docs/api-intake.md.

``GET /sign/{token}`` serves the static signing page; ``/api/sign/{token}`` and below drive it through
``aegis.intake.service.SigningService``. Unknown tokens are 404; a link that was already used (signed,
declined or void) is refused with 409.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from aegis.errors import AegisError
from aegis.intake.service import SigningPage, SigningService
from aegis.web.session import ApiError, app_engine, app_settings

router = APIRouter()

SIGN_PAGE = Path(__file__).resolve().parents[1] / "static" / "sign.html"
_CONFLICT_CODES = frozenset({"SIGNATURE_ALREADY_COMPLETED", "LETTER_NOT_PENDING"})


class SignBody(BaseModel):
    signer_name: str


class DeclineBody(BaseModel):
    reason: str


def _service(request: Request) -> SigningService:
    return SigningService(app_engine(request))


def _refuse_used(error: AegisError) -> ApiError | AegisError:
    if error.code in _CONFLICT_CODES:
        return ApiError(409, error.code, error.message)
    return error


def _json(page: SigningPage, demo: bool) -> dict[str, Any]:
    return {
        "title": page.title,
        "firm_name": page.firm_name,
        "signer_name": page.signer_name,
        "status": page.status,
        "sent_at": page.sent_at.isoformat(),
        "completed_at": None if page.completed_at is None else page.completed_at.isoformat(),
        "demo": demo,
    }


@router.get("/sign/{token}")
def signing_page(token: str) -> Response:
    if not SIGN_PAGE.is_file():
        return PlainTextResponse("The signing page is not available yet.")
    return HTMLResponse(SIGN_PAGE.read_text(encoding="utf-8"))


@router.get("/api/sign/{token}")
def signing_request(token: str, request: Request) -> dict[str, Any]:
    return _json(_service(request).signing_request(token), app_settings(request).is_demo)


@router.get("/api/sign/{token}/document.pdf")
def signing_document(token: str, request: Request) -> Response:
    page = _service(request).signing_request(token)
    return Response(
        content=page.document,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="engagement-letter.pdf"'},
    )


@router.post("/api/sign/{token}/sign")
def sign(token: str, body: SignBody, request: Request) -> dict[str, Any]:
    try:
        page = _service(request).sign(token, body.signer_name)
    except AegisError as error:
        raise _refuse_used(error) from None
    return _json(page, app_settings(request).is_demo)


@router.post("/api/sign/{token}/decline")
def decline(token: str, body: DeclineBody, request: Request) -> dict[str, Any]:
    try:
        page = _service(request).decline(token, body.reason)
    except AegisError as error:
        raise _refuse_used(error) from None
    return _json(page, app_settings(request).is_demo)
