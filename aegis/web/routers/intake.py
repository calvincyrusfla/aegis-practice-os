"""JSON API for intake under /api/intake (see docs/api-intake.md).

A thin layer over ``aegis.intake.service.IntakeService`` and
``aegis.intake.conflict_service.ConflictService``. The services check permissions and ethical
walls and raise ``AegisError``, which the app's error handlers turn into ``{"code", "message"}``
JSON.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from aegis.errors import NotFound
from aegis.intake.conflict_service import OPEN_STATUSES, ConflictService, HitView, SearchResult
from aegis.intake.service import IntakeService
from aegis.models.intake import ConflictHit, ConflictSearch, Prospect, SignatureRequest
from aegis.models.matters import Matter
from aegis.models.parties import Client
from aegis.models.platform import User
from aegis.web.session import CurrentUser, DbSession

router = APIRouter(prefix="/api/intake")


class ProspectBody(BaseModel):
    kind: str
    name: str
    aliases: list[str] | None = None
    contact_name: str | None = None
    email: str | None = None
    phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None
    practice_area: str | None = None
    matter_title: str | None = None
    responsible_attorney_id: UUID | None = None
    billing_arrangement: str | None = None
    terms: dict[str, Any] | None = None


class ProspectChanges(ProspectBody):
    kind: str | None = None  # type: ignore[assignment]
    name: str | None = None  # type: ignore[assignment]


class PartyBody(BaseModel):
    name: str
    role: str
    aliases: list[str] = []


class ResolveBody(BaseModel):
    resolution: str
    reason: str
    consent_by: str | None = None
    consent_on: date | None = None


class OpenMatterBody(BaseModel):
    wall_user_ids: list[UUID] = []
    wall_reason: str = ""


def _iso(moment: Any) -> str | None:
    return None if moment is None else str(moment.isoformat())


def _names(session: Session, ids: Iterable[UUID | None]) -> dict[UUID, str]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(wanted))).all()
    return {row.user_id: row.full_name for row in rows}


def _prospect_json(session: Session, prospect: Prospect) -> dict[str, Any]:
    names = _names(session, [prospect.responsible_attorney_id])
    return {
        "prospect_id": str(prospect.prospect_id),
        "kind": prospect.kind,
        "name": prospect.name,
        "aliases": list(prospect.aliases or []),
        "contact_name": prospect.contact_name,
        "email": prospect.email,
        "phone": prospect.phone,
        "address_line1": prospect.address_line1,
        "address_line2": prospect.address_line2,
        "city": prospect.city,
        "region": prospect.region,
        "postal_code": prospect.postal_code,
        "country": prospect.country,
        "practice_area": prospect.practice_area,
        "matter_title": prospect.matter_title,
        "responsible_attorney_id": (
            None if prospect.responsible_attorney_id is None else str(prospect.responsible_attorney_id)
        ),
        "responsible_attorney_name": names.get(prospect.responsible_attorney_id)
        if prospect.responsible_attorney_id
        else None,
        "billing_arrangement": prospect.billing_arrangement,
        "terms": prospect.terms or {},
        "status": prospect.status,
        "declined_reason": prospect.declined_reason,
        "opened_matter_id": None if prospect.opened_matter_id is None else str(prospect.opened_matter_id),
        "created_at": _iso(prospect.created_at),
        "updated_at": _iso(prospect.updated_at),
    }


def _hit_clients(session: Session, hit_ids: list[UUID]) -> dict[UUID, tuple[str, int]]:
    """For hits on a client with no matter link: hit id -> (client legal name, open matter count)."""
    if not hit_ids:
        return {}
    open_matters = (
        select(func.count())
        .select_from(Matter)
        .where(Matter.client_id == Client.client_id, Matter.status.in_(OPEN_STATUSES))
        .scalar_subquery()
    )
    rows = session.execute(
        select(ConflictHit.hit_id, Client.legal_name, open_matters.label("open_matters"))
        .join(Client, Client.client_id == ConflictHit.matched_client_id)
        .where(ConflictHit.hit_id.in_(hit_ids), ConflictHit.matched_matter_id.is_(None))
    ).all()
    return {row.hit_id: (row.legal_name, int(row.open_matters)) for row in rows}


def _hits_json(session: Session, hits: list[HitView]) -> list[dict[str, Any]]:
    matter_ids = {h.matter_id for h in hits if h.matter_id is not None}
    matters: dict[UUID, tuple[str, str, str]] = {}
    if matter_ids:
        rows = session.execute(
            select(Matter.matter_id, Matter.matter_number, Matter.title, Client.legal_name)
            .join(Client, Client.client_id == Matter.client_id)
            .where(Matter.matter_id.in_(matter_ids))
        ).all()
        matters = {r.matter_id: (r.matter_number, r.title, r.legal_name) for r in rows}
    clients = _hit_clients(session, [h.hit_id for h in hits if h.matter_id is None and not h.hidden])
    resolvers = _names(session, [h.resolved_by for h in hits])
    out: list[dict[str, Any]] = []
    for hit in hits:
        number, title, client = matters.get(hit.matter_id, (None, None, None)) if hit.matter_id else (
            None,
            None,
            None,
        )
        open_matter_count: int | None = None
        if hit.hit_id in clients:
            client, open_matter_count = clients[hit.hit_id]
        out.append(
            {
                "hit_id": str(hit.hit_id),
                "searched_name": hit.searched_name,
                "matched_name": hit.matched_name,
                "kind": hit.kind,
                "score": float(hit.score),
                "existing_role": hit.existing_role,
                "matter_number": number,
                "matter_title": title,
                "client_name": client,
                "open_matter_count": open_matter_count,
                "hidden": hit.hidden,
                "resolution": hit.resolution,
                "resolution_reason": hit.resolution_reason,
                "consent_by": hit.consent_by,
                "consent_on": None if hit.consent_on is None else hit.consent_on.isoformat(),
                "resolved_by_name": resolvers.get(hit.resolved_by) if hit.resolved_by else None,
                "resolved_at": _iso(hit.resolved_at),
            }
        )
    return out


def _search_json(session: Session, result: SearchResult) -> dict[str, Any]:
    search = session.execute(
        select(ConflictSearch).where(ConflictSearch.search_id == result.search_id)
    ).scalar_one()
    runner = _names(session, [search.run_by]).get(search.run_by)
    return {
        "search_id": str(search.search_id),
        "run_at": _iso(search.run_at),
        "run_by_name": runner,
        "hits": _hits_json(session, result.hits),
    }


def _request(session: Session, user: CurrentUser, prospect_id: UUID) -> SignatureRequest | None:
    IntakeService(session, user).get_prospect(prospect_id)
    return session.execute(
        select(SignatureRequest)
        .where(
            SignatureRequest.subject_id == prospect_id,
            SignatureRequest.firm_id == user.firm_id,
            SignatureRequest.document_kind == "ENGAGEMENT_LETTER",
        )
        .order_by(SignatureRequest.sent_at.desc(), SignatureRequest.request_id.desc())
        .limit(1)
    ).scalar_one_or_none()


# --- prospects ---


@router.get("/prospects")
def list_prospects(session: DbSession, user: CurrentUser, status: str | None = None) -> list[dict[str, Any]]:
    svc = IntakeService(session, user)
    prospects = svc.list_prospects(status)
    names = _names(session, [p.responsible_attorney_id for p in prospects])
    out: list[dict[str, Any]] = []
    for prospect in prospects:
        _, open_hits = svc._open_hits(prospect.prospect_id)
        attorney = prospect.responsible_attorney_id
        out.append(
            {
                "prospect_id": str(prospect.prospect_id),
                "kind": prospect.kind,
                "name": prospect.name,
                "status": prospect.status,
                "practice_area": prospect.practice_area,
                "matter_title": prospect.matter_title,
                "responsible_attorney_name": names.get(attorney) if attorney else None,
                "created_at": _iso(prospect.created_at),
                "open_hits": open_hits,
            }
        )
    return out


@router.post("/prospects")
def create_prospect(body: ProspectBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    details = body.model_dump(exclude_unset=True, exclude={"kind", "name"})
    prospect = IntakeService(session, user).create_prospect(kind=body.kind, name=body.name, **details)
    return _prospect_json(session, prospect)


@router.get("/prospects/{prospect_id}")
def get_prospect(prospect_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    return _prospect_json(session, IntakeService(session, user).get_prospect(prospect_id))


@router.patch("/prospects/{prospect_id}")
def update_prospect(
    prospect_id: UUID, body: ProspectChanges, session: DbSession, user: CurrentUser
) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    return _prospect_json(session, IntakeService(session, user).update_prospect(prospect_id, **changes))


# --- parties ---


def _party_json(party: Any) -> dict[str, Any]:
    return {
        "prospect_party_id": str(party.prospect_party_id),
        "name": party.name,
        "aliases": list(party.aliases or []),
        "role": party.role,
        "created_at": _iso(party.created_at),
    }


@router.get("/prospects/{prospect_id}/parties")
def list_parties(prospect_id: UUID, session: DbSession, user: CurrentUser) -> list[dict[str, Any]]:
    return [_party_json(p) for p in IntakeService(session, user).parties(prospect_id)]


@router.post("/prospects/{prospect_id}/parties")
def add_party(prospect_id: UUID, body: PartyBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    party = IntakeService(session, user).add_party(
        prospect_id, name=body.name, role=body.role, aliases=body.aliases
    )
    return _party_json(party)


@router.delete("/prospects/{prospect_id}/parties/{party_id}")
def remove_party(prospect_id: UUID, party_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    IntakeService(session, user).remove_party(prospect_id, party_id)
    return Response(status_code=204)


# --- conflict search ---


@router.post("/prospects/{prospect_id}/conflict-search")
def run_conflict_search(prospect_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    IntakeService(session, user).get_prospect(prospect_id)
    return _search_json(session, ConflictService(session, user).run_search(prospect_id))


@router.get("/prospects/{prospect_id}/conflict-search")
def latest_conflict_search(prospect_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any] | None:
    IntakeService(session, user).get_prospect(prospect_id)
    result = ConflictService(session, user).latest_search(prospect_id)
    return None if result is None else _search_json(session, result)


@router.post("/hits/{hit_id}/resolve")
def resolve_hit(hit_id: UUID, body: ResolveBody, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    view = ConflictService(session, user).resolve(
        hit_id, body.resolution, body.reason, body.consent_by, body.consent_on
    )
    return _hits_json(session, [view])[0]


# --- engagement letter ---


@router.post("/prospects/{prospect_id}/engagement")
def send_engagement(prospect_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any]:
    sent = IntakeService(session, user).send_engagement(prospect_id)
    return {
        "request_id": str(sent.request_id),
        "signing_url": f"/sign/{sent.token}",
        "outbox_message_id": str(sent.message_id),
    }


@router.get("/prospects/{prospect_id}/engagement")
def get_engagement(prospect_id: UUID, session: DbSession, user: CurrentUser) -> dict[str, Any] | None:
    request = _request(session, user, prospect_id)
    if request is None:
        return None
    return {
        "status": request.status,
        "sent_at": _iso(request.sent_at),
        "completed_at": _iso(request.completed_at),
        "signer_name": request.signer_name,
        "decline_reason": request.decline_reason,
        "signing_url": f"/sign/{request.token}",
    }


@router.get("/prospects/{prospect_id}/engagement.pdf")
def engagement_pdf(prospect_id: UUID, session: DbSession, user: CurrentUser) -> Response:
    request = _request(session, user, prospect_id)
    if request is None:
        raise NotFound("ENGAGEMENT_NOT_FOUND", "No engagement letter has been sent for this prospect.")
    return Response(
        content=bytes(request.document),
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="engagement-letter.pdf"'},
    )


# --- opening the matter ---


@router.post("/prospects/{prospect_id}/open-matter")
def open_matter(
    prospect_id: UUID, session: DbSession, user: CurrentUser, body: OpenMatterBody | None = None
) -> dict[str, Any]:
    options = body or OpenMatterBody()
    opened = IntakeService(session, user).open_matter(
        prospect_id, wall_user_ids=options.wall_user_ids, wall_reason=options.wall_reason
    )
    return {"matter_id": str(opened.matter_id), "matter_number": opened.matter_number}
