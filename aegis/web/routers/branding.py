"""Public branding routes: the firm's name, colours, logo and icon (see docs/api-branding.md).

No sign-in is needed: the sign-in page and the portal use them before anyone signs in. A single-firm
install has one firm. With several firms, the firm of the staff or portal cookie is used when present,
otherwise the first firm by creation. The logo bytes are never part of the JSON.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from aegis.branding.service import BrandingView, get_branding, stored_image
from aegis.branding.theme import css_for, theme_tokens
from aegis.errors import NotFound
from aegis.portal.auth import PORTAL_COOKIE_NAME, verify_portal_session
from aegis.tenancy import firm_session
from aegis.web.session import COOKIE_NAME, app_engine, app_settings, verify_session

router = APIRouter()


def _cookie_firm(request: Request) -> UUID | None:
    secret = app_settings(request).secret_key
    staff = request.cookies.get(COOKIE_NAME)
    if staff:
        token = verify_session(secret, staff)
        if token is not None:
            return token.firm_id
    portal = request.cookies.get(PORTAL_COOKIE_NAME)
    if portal:
        account = verify_portal_session(secret, portal)
        if account is not None:
            return account.firm_id
    return None


def _firm_id(request: Request) -> UUID:
    engine = app_engine(request)
    wanted = _cookie_firm(request)
    with engine.connect() as connection:
        if wanted is not None:
            found = connection.execute(
                text("SELECT firm_id FROM firms WHERE firm_id = :f"), {"f": wanted}
            ).scalar_one_or_none()
            if found is not None:
                return UUID(str(found))
        first = connection.execute(
            text("SELECT firm_id FROM firms ORDER BY created_at, firm_id LIMIT 1")
        ).scalar_one_or_none()
    if first is None:
        raise NotFound("NOT_FOUND", "No firm has been set up yet.")
    return UUID(str(first))


def _view(request: Request) -> BrandingView:
    firm_id = _firm_id(request)
    with firm_session(app_engine(request), firm_id, None) as session:
        return get_branding(session, firm_id)


@router.get("/api/branding")
def branding_json(request: Request) -> dict[str, Any]:
    return asdict(_view(request))


@router.get("/branding/theme.css")
def theme_css(request: Request) -> Response:
    view = _view(request)
    css = css_for(theme_tokens(view.primary_color, view.accent_color))
    return Response(
        content=css,
        media_type="text/css",
        headers={"Cache-Control": "no-cache", "ETag": f'"{view.version}"'},
    )


def _image(request: Request, which: str) -> Response:
    firm_id = _firm_id(request)
    with firm_session(app_engine(request), firm_id, None) as session:
        stored = stored_image(session, firm_id, which)
    if stored is None:
        raise NotFound("NOT_FOUND", f"This firm has no {which}.")
    data, mime = stored
    return Response(content=data, media_type=mime, headers={"Cache-Control": "no-cache"})


@router.get("/branding/logo")
def logo(request: Request) -> Response:
    return _image(request, "logo")


@router.get("/branding/icon")
def icon(request: Request) -> Response:
    return _image(request, "icon")
