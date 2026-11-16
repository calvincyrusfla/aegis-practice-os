"""Conflict search for a prospect: run it against the firm, keep the hits, resolve them.

Follows docs/intake-rules.md, rules 3 to 5. Candidate names are prefiltered in SQL with
pg_trgm; the pure matching in ``aegis.intake.conflicts`` then decides what is a hit and its kind.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TypeVar
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.intake.conflicts import (
    DEFAULT_THRESHOLD,
    KIND_ORDER,
    Candidate,
    SearchTerm,
    find_hits,
    normalize,
)
from aegis.models.intake import ConflictHit, ConflictSearch, Prospect, ProspectParty
from aegis.models.matters import EthicalWall
from aegis.web.session import SessionUser

__all__ = ["HIDDEN_MATTER", "ConflictService", "HitView", "SearchResult"]

T = TypeVar("T")

HIDDEN_MATTER = "a matter you cannot see"
PREFILTER = 0.45
RESOLUTIONS = ("CLEARED", "WAIVED")
# A client is current while any matter is open in the wide sense, former when every matter is closed.
OPEN_STATUSES = ("OPEN", "PENDING_SETTLEMENT", "STAYED")

_CANDIDATES = text(
    """
WITH cand AS (
    SELECT p.name::text AS name, p.normalized_name::text AS normalized_name, p.party_id,
           NULL::uuid AS client_id, mp.matter_id, NULL::uuid AS prospect_id, mp.role::text AS role,
           m.status::text AS matter_status, false AS is_current_client, false AS is_former_client
    FROM parties p
    LEFT JOIN matter_parties mp ON mp.party_id = p.party_id
    LEFT JOIN matters m ON m.matter_id = mp.matter_id
    WHERE p.firm_id = :firm
  UNION ALL
    SELECT n.name::text, aegis_normalize_name(n.name), NULL::uuid, c.client_id, NULL::uuid, NULL::uuid,
           NULL::text,
           CASE WHEN c.is_current THEN 'OPEN' WHEN c.has_closed THEN 'CLOSED' END,
           c.is_current, (NOT c.is_current AND c.has_closed)
    FROM (
        SELECT cl.client_id, cl.legal_name, cl.display_name,
               EXISTS (SELECT 1 FROM matters mm WHERE mm.client_id = cl.client_id
                       AND mm.status = ANY(CAST(:open_statuses AS text[]))) AS is_current,
               EXISTS (SELECT 1 FROM matters mm WHERE mm.client_id = cl.client_id
                       AND mm.status = 'CLOSED') AS has_closed
        FROM clients cl WHERE cl.firm_id = :firm
    ) c
    CROSS JOIN LATERAL (VALUES (c.legal_name), (c.display_name)) AS n(name)
    WHERE n.name IS NOT NULL
  UNION ALL
    SELECT n.name::text, aegis_normalize_name(n.name), NULL::uuid, NULL::uuid, NULL::uuid, pr.prospect_id,
           NULL::text, NULL::text, false, false
    FROM prospects pr
    CROSS JOIN LATERAL unnest(ARRAY[pr.name::text] || pr.aliases) AS n(name)
    WHERE pr.firm_id = :firm AND pr.prospect_id <> :prospect
  UNION ALL
    SELECT n.name::text, aegis_normalize_name(n.name), NULL::uuid, NULL::uuid, NULL::uuid, pp.prospect_id,
           pp.role::text, NULL::text, false, false
    FROM prospect_parties pp
    CROSS JOIN LATERAL unnest(ARRAY[pp.name::text] || pp.aliases) AS n(name)
    WHERE pp.firm_id = :firm AND pp.prospect_id <> :prospect
)
SELECT * FROM cand
WHERE normalized_name <> ''
  AND EXISTS (
      SELECT 1 FROM unnest(CAST(:terms AS text[])) AS t(term)
      WHERE cand.normalized_name = t.term OR similarity(cand.normalized_name, t.term) >= :pre
  )
"""
)


@dataclass(frozen=True)
class HitView:
    """One hit as a screen shows it. A hit on a matter the user is walled from has no names."""

    hit_id: UUID
    search_id: UUID
    searched_name: str
    matched_name: str
    kind: str
    score: Decimal
    existing_role: str | None
    matter_id: UUID | None
    resolution: str
    resolution_reason: str | None
    consent_by: str | None
    consent_on: date | None
    resolved_by: UUID | None
    resolved_at: datetime | None
    hidden: bool = False


@dataclass(frozen=True)
class SearchResult:
    search_id: UUID
    hits: list[HitView]


class ConflictService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self, action: str) -> None:
        if Permission.manage_conflicts not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _write(self, reason: str, action: Callable[[], T]) -> T:
        """Run ``action`` and flush inside a savepoint with the audit reason set.

        Database guard errors become AegisError; the savepoint keeps the transaction usable.
        """
        with with_reason(self.session, reason):
            try:
                with self.session.begin_nested():
                    result = action()
                    self.session.flush()
            except DBAPIError as exc:
                error = from_db_message(str(exc.orig))
                if error is not None:
                    raise error from None
                raise
        return result

    def _prospect(self, prospect_id: UUID) -> Prospect:
        prospect = self.session.execute(
            select(Prospect).where(Prospect.prospect_id == prospect_id, Prospect.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if prospect is None:
            raise NotFound("PROSPECT_NOT_FOUND", "That prospect does not exist. Reload and try again.")
        return prospect

    def _search(self, search_id: UUID) -> ConflictSearch:
        search = self.session.execute(
            select(ConflictSearch).where(
                ConflictSearch.search_id == search_id, ConflictSearch.firm_id == self.user.firm_id
            )
        ).scalar_one_or_none()
        if search is None:
            raise NotFound("SEARCH_NOT_FOUND", "That conflict search does not exist. Reload and try again.")
        return search

    def _walled_matters(self) -> set[UUID]:
        rows = self.session.execute(
            select(EthicalWall.matter_id).where(EthicalWall.user_id == self.user.user_id)
        ).scalars()
        return set(rows)

    @staticmethod
    def _view(hit: ConflictHit, walled: set[UUID]) -> HitView:
        hidden = hit.matched_matter_id is not None and hit.matched_matter_id in walled
        return HitView(
            hit_id=hit.hit_id,
            search_id=hit.search_id,
            searched_name=hit.searched_name,
            matched_name=HIDDEN_MATTER if hidden else hit.matched_name,
            kind=hit.kind,
            score=hit.score,
            existing_role=None if hidden else hit.existing_role,
            matter_id=None if hidden else hit.matched_matter_id,
            resolution=hit.resolution,
            resolution_reason=hit.resolution_reason,
            consent_by=hit.consent_by,
            consent_on=hit.consent_on,
            resolved_by=hit.resolved_by,
            resolved_at=hit.resolved_at,
            hidden=hidden,
        )

    @staticmethod
    def _terms(prospect: Prospect, parties: list[ProspectParty]) -> list[SearchTerm]:
        """One term per name and alias of the prospect and of each party, without repeats."""
        terms: dict[tuple[str, str, str | None], SearchTerm] = {}

        def add(names: list[str], side: str, role: str | None) -> None:
            for name in names:
                normalized = normalize(name)
                if normalized and (normalized, side, role) not in terms:
                    terms[(normalized, side, role)] = SearchTerm(name, normalized, side, role)

        add([prospect.name, *prospect.aliases], "PROSPECT", None)
        for party in parties:
            side = "ADVERSE" if party.role == "ADVERSE_PARTY" else "OTHER"
            add([party.name, *party.aliases], side, party.role)
        return list(terms.values())

    def _candidates(self, prospect_id: UUID, terms: list[SearchTerm]) -> list[Candidate]:
        rows = self.session.execute(
            _CANDIDATES,
            {
                "firm": self.user.firm_id,
                "prospect": prospect_id,
                "terms": sorted({t.normalized for t in terms}),
                "pre": PREFILTER,
                "open_statuses": list(OPEN_STATUSES),
            },
        ).all()
        return [
            Candidate(
                name=row.name,
                normalized_name=row.normalized_name,
                party_id=row.party_id,
                client_id=row.client_id,
                matter_id=row.matter_id,
                prospect_id=row.prospect_id,
                role=row.role,
                matter_status=row.matter_status,
                is_current_client=row.is_current_client,
                is_former_client=row.is_former_client,
            )
            for row in rows
        ]

    def _hits_of(self, search_id: UUID) -> list[HitView]:
        rows = (
            self.session.execute(
                select(ConflictHit).where(
                    ConflictHit.search_id == search_id, ConflictHit.firm_id == self.user.firm_id
                )
            )
            .scalars()
            .all()
        )
        walled = self._walled_matters()
        ordered = sorted(rows, key=lambda h: (KIND_ORDER.index(h.kind), -h.score, h.searched_name))
        return [self._view(h, walled) for h in ordered]

    def _latest(self, prospect_id: UUID) -> ConflictSearch | None:
        return self.session.execute(
            select(ConflictSearch)
            .where(ConflictSearch.prospect_id == prospect_id, ConflictSearch.firm_id == self.user.firm_id)
            .order_by(ConflictSearch.run_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    # --- searching ---

    def run_search(self, prospect_id: UUID) -> SearchResult:
        """Search every name of the prospect and its parties; store the run and its hits."""
        self._need("run a conflict search")
        prospect = self._prospect(prospect_id)
        if prospect.status not in ("DRAFT", "CONFLICT_CHECK", "CLEARED", "WAIVED"):
            raise AegisError(
                "PROSPECT_NOT_SEARCHABLE",
                "A conflict search can only run before the engagement letter is sent.",
            )
        parties = list(
            self.session.execute(
                select(ProspectParty)
                .where(ProspectParty.prospect_id == prospect_id, ProspectParty.firm_id == self.user.firm_id)
                .order_by(ProspectParty.created_at, ProspectParty.name)
            )
            .scalars()
            .all()
        )
        terms = self._terms(prospect, parties)
        hits = find_hits(terms, self._candidates(prospect_id, terms), DEFAULT_THRESHOLD) if terms else []

        def store() -> UUID:
            search = ConflictSearch(
                firm_id=self.user.firm_id,
                prospect_id=prospect_id,
                terms=[
                    {"name": t.name, "normalized": t.normalized, "side": t.side, "role": t.role}
                    for t in terms
                ],
                run_by=self.user.user_id,
                run_at=datetime.now(UTC),
                hit_count=len(hits),
            )
            self.session.add(search)
            self.session.flush()
            for hit in hits:
                self.session.add(
                    ConflictHit(
                        firm_id=self.user.firm_id,
                        search_id=search.search_id,
                        searched_name=hit.term.name,
                        matched_name=hit.candidate.name,
                        matched_party_id=hit.candidate.party_id,
                        matched_client_id=hit.candidate.client_id,
                        matched_matter_id=hit.candidate.matter_id,
                        matched_prospect_id=hit.candidate.prospect_id,
                        existing_role=hit.candidate.role,
                        kind=hit.kind,
                        score=Decimal(f"{min(max(hit.score, 0.0), 1.0):.3f}"),
                    )
                )
            prospect.status = "CONFLICT_CHECK" if hits else "CLEARED"
            return search.search_id

        search_id = self._write(f"Conflict search for prospect {prospect.name}", store)
        return SearchResult(search_id, self._hits_of(search_id))

    # --- resolving ---

    def resolve(
        self,
        hit_id: UUID,
        resolution: str,
        reason: str,
        consent_by: str | None = None,
        consent_on: date | None = None,
    ) -> HitView:
        """Clear or waive one hit. When the latest search has no open hit left, the prospect moves on."""
        self._need("resolve conflict hits")
        if resolution not in RESOLUTIONS:
            raise AegisError("INVALID_RESOLUTION", "A hit can only be resolved as CLEARED or WAIVED.")
        cleaned = (reason or "").strip()
        if not cleaned:
            raise AegisError("RESOLUTION_REASON_REQUIRED", "Resolving a conflict hit needs a reason.")
        hit = self.session.execute(
            select(ConflictHit).where(ConflictHit.hit_id == hit_id, ConflictHit.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if hit is None:
            raise NotFound("HIT_NOT_FOUND", "That conflict hit does not exist. Reload and try again.")
        if hit.matched_matter_id is not None and hit.matched_matter_id in self._walled_matters():
            raise NotFound("HIT_NOT_FOUND", "That conflict hit does not exist. Reload and try again.")
        if hit.resolution != "OPEN":
            raise AegisError("HIT_ALREADY_RESOLVED", "This conflict hit has already been resolved.")
        search = self._search(hit.search_id)
        prospect = self._prospect(search.prospect_id)

        def apply() -> None:
            hit.resolution = resolution
            hit.resolution_reason = cleaned
            hit.consent_by = (consent_by or "").strip() or None
            hit.consent_on = consent_on
            hit.resolved_by = self.user.user_id
            hit.resolved_at = datetime.now(UTC)
            self.session.flush()
            latest = self._latest(prospect.prospect_id)
            if latest is None or latest.search_id != search.search_id or prospect.status != "CONFLICT_CHECK":
                return
            counts = dict(
                self.session.execute(
                    select(ConflictHit.resolution, func.count())
                    .where(ConflictHit.search_id == search.search_id)
                    .group_by(ConflictHit.resolution)
                )
                .tuples()
                .all()
            )
            if counts.get("OPEN", 0) == 0:
                prospect.status = "WAIVED" if counts.get("WAIVED", 0) else "CLEARED"

        self._write(f"Conflict hit {resolution.lower()} for prospect {prospect.name}", apply)
        return self._view(hit, self._walled_matters())

    # --- reading ---

    def latest_search(self, prospect_id: UUID) -> SearchResult | None:
        """The most recent search of the prospect with its hits, or None when it was never searched."""
        self._need("view conflict searches")
        self._prospect(prospect_id)
        search = self._latest(prospect_id)
        if search is None:
            return None
        return SearchResult(search.search_id, self._hits_of(search.search_id))

    def hits(self, search_id: UUID) -> list[HitView]:
        """The hits of one search, most serious first; walled matters show without names."""
        self._need("view conflict hits")
        self._search(search_id)
        return self._hits_of(search_id)
